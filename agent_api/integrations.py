import asyncio
import json
import os
from dataclasses import dataclass, field
from uuid import uuid4

import httpx

from .policy import ALL_TOOLS, CreditRequest

MCP_SERVERS = ("mcp_data", "mcp_knowledge", "mcp_actions")


class IntegrationError(Exception):
    pass


class ToolForbidden(IntegrationError):
    pass


@dataclass
class ToolServices:
    user_token: str = field(repr=False)
    remote_tools: dict[str, tuple[str, dict]] | None = field(default=None, init=False)

    @staticmethod
    def setting(name: str) -> str:
        value = os.environ.get(name)
        if not value:
            raise IntegrationError(f"Thiếu cấu hình {name}")
        return value

    async def gateway(self, method: str, params: dict) -> dict:
        url = self.setting("LITELLM_URL").rstrip("/") + "/mcp"
        headers = {
            "Authorization": f"Bearer {self.setting('LITELLM_KEY')}",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-06-18",
            **{f"x-mcp-{server}-authorization": f"Bearer {self.user_token}" for server in MCP_SERVERS},
        }
        request_id = uuid4().hex
        body = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                response = await client.post(url, headers=headers, json=body)
                if response.status_code == 403:
                    raise ToolForbidden("LiteLLM từ chối quyền gọi MCP")
                response.raise_for_status()
            if response.headers.get("content-type", "").startswith("text/event-stream"):
                messages = (
                    json.loads(line[5:]) for line in response.text.splitlines()
                    if line.startswith("data:") and line[5:].strip()
                )
                reply = next((message for message in messages if message.get("id") == request_id), {})
            else:
                reply = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise IntegrationError(f"Không gọi được LiteLLM MCP ({method})") from exc
        if not isinstance(reply.get("result"), dict):
            raise IntegrationError(f"LiteLLM trả lỗi MCP ({method})")
        return reply["result"]

    async def discover(self) -> dict[str, tuple[str, dict]]:
        if self.remote_tools is not None:
            return self.remote_tools
        tools = {}
        params = {}
        while True:
            result = await self.gateway("tools/list", params)
            for item in result["tools"]:
                prefix, _, short = item["name"].partition("-")
                if prefix not in MCP_SERVERS or short not in ALL_TOOLS:
                    continue
                if short in tools:
                    raise IntegrationError(f"Trùng tên công cụ MCP {short}")
                tools[short] = (item["name"], {
                    "name": short,
                    "description": item.get("description") or short,
                    "parameters": item["inputSchema"],
                })
            cursor = result.get("nextCursor")
            if not cursor:
                break
            params = {"cursor": cursor}
        self.remote_tools = tools
        return tools

    async def definitions(self) -> list[dict]:
        definitions = []
        for name, (_, definition) in (await self.discover()).items():
            if name == "create_credit_request":
                definition = {
                    **definition,
                    "parameters": CreditRequest.model_json_schema(),
                }
            definitions.append(definition)
        definitions.extend([
            {
                "name": "run_python",
                "description": "Chạy Python trong sandbox để tính toán. In kết quả bằng print.",
                "parameters": {
                    "type": "object",
                    "properties": {"code": {"type": "string", "maxLength": 8000}},
                    "required": ["code"],
                },
            },
            {
                "name": "ask_research_agent",
                "description": "Nhờ research agent tìm chính sách và nguồn qua A2A.",
                "parameters": {
                    "type": "object",
                    "properties": {"question": {"type": "string"}},
                    "required": ["question"],
                },
            },
        ])
        return [{"type": "function", "function": definition} for definition in definitions]

    async def call(self, name: str, args: dict):
        if name == "run_python":
            return await self.sandbox("POST", "/run", args)
        if name == "ask_research_agent":
            return await self.research(args)
        tools = await self.discover()
        if name not in tools:
            raise IntegrationError(f"Công cụ {name} chưa có trên gateway")
        result = await self.gateway("tools/call", {"name": tools[name][0], "arguments": args})
        content = [item["text"] for item in result.get("content", []) if item.get("type") == "text"]
        if result.get("isError"):
            if any("FORBIDDEN:" in text for text in content):
                raise ToolForbidden(f"MCP từ chối quyền gọi {name}")
            raise IntegrationError(f"MCP báo lỗi khi gọi {name}")
        if result.get("structuredContent") is not None:
            return result["structuredContent"]
        if len(content) == 1:
            try:
                return json.loads(content[0])
            except json.JSONDecodeError:
                return content[0]
        return content

    async def sandbox(self, method: str, path: str, args: dict | None = None):
        url = self.setting("SANDBOX_URL").rstrip("/") + path
        headers = {"Authorization": f"Bearer {self.setting('SANDBOX_TOKEN')}"}
        try:
            async with httpx.AsyncClient(timeout=25) as client:
                response = await client.request(method, url, headers=headers, json=args)
                response.raise_for_status()
                return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise IntegrationError("Không nhận được kết quả từ sandbox-runner") from exc

    async def research(self, args: dict):
        question = args.get("question")
        if not isinstance(question, str) or not question.strip():
            raise IntegrationError("Câu hỏi nghiên cứu phải có nội dung")
        url = self.setting("RESEARCH_AGENT_URL")
        headers = {
            "Authorization": f"Bearer {self.setting('A2A_TOKEN')}",
            "A2A-Version": "1.0",
        }
        body = {
            "jsonrpc": "2.0",
            "id": uuid4().hex,
            "method": "SendMessage",
            "params": {"message": {
                "messageId": str(uuid4()), "role": "ROLE_USER", "parts": [{"text": question}],
            }},
        }
        try:
            async with asyncio.timeout(115), httpx.AsyncClient(timeout=110) as client:
                response = await client.post(url, headers=headers, json=body)
                response.raise_for_status()
                task = response.json()["result"]["task"]
        except (httpx.HTTPError, ValueError, KeyError, TimeoutError) as exc:
            raise IntegrationError("Không nhận được kết quả từ research agent") from exc
        if task.get("status", {}).get("state") != "TASK_STATE_COMPLETED":
            raise IntegrationError("Research agent không hoàn thành tác vụ")
        artifacts = {item["name"]: item.get("parts", []) for item in task.get("artifacts", [])}
        answer = "\n".join(part["text"] for part in artifacts.get("answer", []) if "text" in part)
        sources = [
            doc_id for part in artifacts.get("sources", [])
            for doc_id in part.get("data", {}).get("doc_ids", [])
        ]
        if not answer:
            raise IntegrationError("Research agent không trả câu trả lời")
        return {"answer": answer, "sources": sources}
