"""Local scripted Agent API demo with mock data and no external services."""

import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from agent_api.auth import AuthSettings
from agent_api.integrations import IntegrationError
from agent_api.main import create_app as create_agent_app
from agent_api.workflow import mentioned_amounts

MOCK_ACCOUNTS = {
    "C-9001": {
        "id": "C-9001", "display_name": "Văn phòng Hướng Dương (mock)",
        "region": "Miền Nam", "segment": "sme", "credit_vnd": 100_000_000,
    },
    "C-9002": {
        "id": "C-9002", "display_name": "Thiết bị Hải Âu (mock)",
        "region": "Miền Trung", "segment": "mid", "credit_vnd": 600_000_000,
    },
}
MOCK_POLICY = {
    "id": "DOC-CREDIT-MOCK", "title": "Chính sách tín dụng mẫu",
    "content": "Dữ liệu mock: trần SME 400 triệu, mid 2 tỷ, enterprise 10 tỷ VND.",
}
ACCOUNT_PATTERN = re.compile(r"\bC-\d+\b", re.IGNORECASE)


class MockServices:
    def __init__(self, db: Path):
        self.db = db

    async def definitions(self) -> list[dict]:
        return []

    async def sandbox(self, method: str, path: str, args: dict | None = None):
        raise IntegrationError("Chế độ mock không chạy Python. Sandbox thật cần Docker Engine.")

    async def call(self, name: str, args: dict):
        account_id = args.get("account_id")
        if name == "describe_dataset":
            return {"dataset": "local mock", "accounts": list(MOCK_ACCOUNTS)}
        if name == "read_crm":
            if account_id is None:
                return list(MOCK_ACCOUNTS.values())
            if account_id not in MOCK_ACCOUNTS:
                raise IntegrationError("Không tìm thấy khách trong dữ liệu mock")
            return MOCK_ACCOUNTS[account_id]
        if name == "read_erp":
            if args.get("kind") == "credit_requests":
                with closing(sqlite3.connect(self.db)) as db:
                    db.row_factory = sqlite3.Row
                    rows = db.execute(
                        "SELECT request_id, account_id, requested_vnd, reason, status "
                        "FROM mock_credit_requests WHERE account_id = ? ORDER BY request_id",
                        (account_id,),
                    ).fetchall()
                return [dict(row) for row in rows]
            return []
        if name in {"search_documents", "get_document", "ask_research_agent"}:
            return MOCK_POLICY
        if name == "create_credit_request":
            if account_id not in MOCK_ACCOUNTS:
                raise IntegrationError("Không tìm thấy khách trong dữ liệu mock")
            key = args["idempotency_key"]
            request_id = f"R-{int(key[:16], 16)}"
            with closing(sqlite3.connect(self.db)) as db, db:
                cursor = db.execute(
                    "INSERT INTO mock_credit_requests VALUES (?, ?, ?, ?, ?, 'submitted') "
                    "ON CONFLICT(idempotency_key) DO NOTHING",
                    (key, request_id, account_id, args["requested_vnd"], args["reason"]),
                )
                created = cursor.rowcount == 1
            return {
                "request_id": request_id, "status": "submitted",
                "created": created, "idempotent_replay": not created,
            }
        if name == "run_python":
            return await self.sandbox("POST", "/run", args)
        raise IntegrationError(f"Chế độ mock chưa có dữ liệu cho {name}")


class ScriptedMockModel:
    def bind_tools(self, definitions):
        return self

    async def ainvoke(self, messages):
        last = messages[-1]
        if isinstance(last, ToolMessage):
            result = json.loads(last.content)
            if isinstance(result, dict) and "error" in result:
                answer = result["error"]
            elif last.name == "read_crm":
                answer = (
                    f"{result['display_name']}, mã {result['id']}, vùng {result['region']}, "
                    f"hạn mức {result['credit_vnd']:,} VND."
                )
            elif last.name in {"search_documents", "ask_research_agent"}:
                answer = f"{result['content']} [{result['id']}]"
            elif last.name == "create_credit_request" and "request_id" in result:
                answer = f"Yêu cầu {result['request_id']} có trạng thái {result['status']}."
            elif last.name == "create_credit_request":
                answer = result["message"]
            else:
                answer = json.dumps(result, ensure_ascii=False)
            return AIMessage(content=f"[MOCK] {answer}")

        prompt = last.text
        lowered = prompt.casefold()
        current = ACCOUNT_PATTERN.search(prompt)
        account_id = current.group().upper() if current else None
        if not account_id:
            for message in reversed(messages[:-1]):
                if isinstance(message, HumanMessage):
                    previous = ACCOUNT_PATTERN.search(message.text)
                    if previous:
                        account_id = previous.group().upper()
                        break

        if "tạo yêu cầu" in lowered and current:
            detail = re.search(r"lý do\s*:?\s*(.+)$", prompt, flags=re.IGNORECASE)
            amounts = mentioned_amounts(prompt[:detail.start()]) if detail else set()
            if len(amounts) == 1 and detail:
                return self.tool("create_credit_request", {
                    "account_id": account_id,
                    "requested_vnd": int(next(iter(amounts))),
                    "reason": detail.group(1),
                })
        if account_id and ("đơn hàng" in lowered or "erp" in lowered):
            return self.tool("read_erp", {"account_id": account_id, "kind": "orders"})
        if "research" in lowered:
            return self.tool("ask_research_agent", {"question": prompt})
        if "chính sách" in lowered or "phân khúc" in lowered:
            return self.tool("search_documents", {"query": prompt, "top_k": 1})
        if account_id and "hạn mức" in lowered:
            return self.tool("read_crm", {"account_id": account_id})
        return AIMessage(content=(
            "[MOCK] Hãy thử hỏi hạn mức của C-9001, hỏi chính sách tín dụng "
            "hoặc tạo yêu cầu có mã khách, số tiền và lý do."
        ))

    @staticmethod
    def tool(name: str, args: dict) -> AIMessage:
        return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": "mock-tool"}])


def create_app(db: Path | None = None):
    db = db or Path(__file__).resolve().parents[1] / ".work" / "day28-mock.sqlite3"
    db.parent.mkdir(exist_ok=True)
    with closing(sqlite3.connect(db)) as connection, connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS mock_credit_requests (
                idempotency_key TEXT PRIMARY KEY,
                request_id TEXT NOT NULL UNIQUE,
                account_id TEXT NOT NULL,
                requested_vnd INTEGER NOT NULL,
                reason TEXT NOT NULL,
                status TEXT NOT NULL
            )
        """)
    app = create_agent_app(
        checkpoints=lambda: AsyncSqliteSaver.from_conn_string(str(db)),
        services=lambda token: MockServices(db),
        model=ScriptedMockModel(),
        auth_settings=AuthSettings(
            jwt_secret=os.environ.get("MOCK_JWT_SECRET", "local-mock-do-not-use-in-production"),
            viewer_password=os.environ.get("MOCK_VIEWER_PASSWORD", "mock-viewer"),
            analyst_password=os.environ.get("MOCK_ANALYST_PASSWORD", "mock-analyst"),
        ),
        telemetry_factory=lambda: None,
    )

    @app.middleware("http")
    async def mark_mock_response(request, call_next):
        response = await call_next(request)
        response.headers["X-Day28-Mode"] = "mock"
        return response

    return app
