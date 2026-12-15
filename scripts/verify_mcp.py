"""Chạy bên trong container mcp-knowledge, xem verify-mcp.sh."""
import asyncio
import json
import os
import sys
import time
import warnings

import httpx
import jwt

from day28_auth import TOOL_ROLES, issue

sys.stdout.reconfigure(encoding="utf-8")
warnings.filterwarnings("ignore", module="jwt")  # cố ý ký HS512 bằng khóa ngắn
SECRET = os.environ["JWT_SECRET"]
KEY = os.environ["IDEMPOTENCY_KEY"]
DIRECT = {name: f"http://mcp-{name}:8000/mcp" for name in ("data", "knowledge", "actions")}
TOOLS = {
    "data": {"describe_dataset", "read_crm", "read_erp", "query_gold", "get_lineage"},
    "knowledge": {"search_documents", "get_document"},
    "actions": {"create_credit_request"},
}
ACCOUNT = "C-999001"
REQUEST = {"account_id": ACCOUNT, "requested_vnd": 350_000_000, "reason": "Kiểm thử ghi một lần", "idempotency_key": KEY}
failures = 0


def check(name, ok, detail=""):
    global failures
    failures += not ok
    print(f"{'ĐẠT' if ok else 'RỚT'}  {name}" + (f" ({detail})" if detail != "" else ""), flush=True)


async def rpc(http, url, headers, method, params=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    headers = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18", **headers}
    response = await http.post(url, json=body, headers=headers)
    if response.headers.get("content-type", "").startswith("text/event-stream"):
        data = [line[5:] for line in response.text.splitlines() if line.startswith("data:")]
        return response.status_code, json.loads(data[-1])
    try:
        return response.status_code, response.json()
    except ValueError:
        return response.status_code, {"raw": response.text[:300]}


def bearer(role, sub="kiem-thu"):
    return {"Authorization": f"Bearer {issue(sub, role, 300)}"}


async def call(http, server, role, tool, args):
    """Gọi thẳng MCP server. Trả (lỗi?, nội dung)."""
    _, body = await rpc(http, DIRECT[server], bearer(role), "tools/call", {"name": tool, "arguments": args})
    result = body.get("result")
    if result is None:
        return True, str(body)
    if result.get("isError"):
        # SDK đặt tiền tố này trước mọi thông báo lỗi của tool.
        return True, result["content"][0]["text"].removeprefix(f"Error executing tool {tool}: ")
    return False, result["structuredContent"]


def gateway_headers(key, role):
    token = f"Bearer {issue('kiem-thu', role, 300)}"
    return {"Authorization": f"Bearer {key}", **{f"x-mcp-mcp_{s}-authorization": token for s in DIRECT}}


async def seed_documents(http):
    """Nạp ba tài liệu thử bằng embedding thật. Trả hàm dọn."""
    documents = [
        ("DOC-KIEMTHU-01", "viewer", "credit", "Điều kiện nâng hạn mức tín dụng", "Khách cần ít nhất ba đơn đã thanh toán trong 90 ngày."),
        ("DOC-KIEMTHU-02", "analyst", "credit", "Quy trình nội bộ thẩm định tín dụng", "Chỉ chuyên viên phân tích được xem bước thẩm định hạn mức."),
        ("DOC-KIEMTHU-03", "admin", "credit", "Ngưỡng phê duyệt hạn mức của ban giám đốc", "Hạn mức đặc biệt do ban giám đốc quyết định."),
    ]
    ids = [999_000_001 + i for i in range(len(documents))]
    reply = await http.post(
        os.environ["LITELLM_URL"] + "/v1/embeddings",
        headers={"Authorization": f"Bearer {os.environ['LITELLM_KEY']}"},
        json={"model": "embed", "input": [f"{d[3]}. {d[4]}" for d in documents]},
    )
    reply.raise_for_status()
    qdrant = httpx.AsyncClient(base_url=os.environ["QDRANT_URL"], headers={"api-key": os.environ["QDRANT_API_KEY"]}, timeout=30)
    created = (await qdrant.get("/collections/docs")).status_code == 404
    if created:
        (await qdrant.put("/collections/docs", json={"vectors": {"size": 384, "distance": "Cosine"}})).raise_for_status()
    points = [
        {"id": i, "vector": row["embedding"],
         "payload": dict(zip(("doc_id", "min_role", "category", "title", "content"), doc))}
        for i, row, doc in zip(ids, reply.json()["data"], documents)
    ]
    (await qdrant.put("/collections/docs/points?wait=true", json={"points": points})).raise_for_status()

    async def cleanup():
        if created:
            await qdrant.delete("/collections/docs")
        else:
            await qdrant.post("/collections/docs/points/delete?wait=true", json={"points": ids})
        await qdrant.aclose()

    return cleanup


async def check_tokens(http):
    print("== JWT (gọi thẳng, từng server)")
    now = int(time.time())
    good = {"iss": "vin-day28", "sub": "x", "role": "admin", "iat": now, "exp": now + 300}
    bad = {
        "không có token": None,
        "sai khóa ký": jwt.encode(good, "k" * 40, algorithm="HS256"),
        "alg=none": jwt.encode(good, None, algorithm="none"),
        "thuật toán HS512": jwt.encode(good, SECRET, algorithm="HS512"),
        "hết hạn": jwt.encode({**good, "exp": now - 5}, SECRET, algorithm="HS256"),
        "sai issuer": jwt.encode({**good, "iss": "khac"}, SECRET, algorithm="HS256"),
        "thiếu exp": jwt.encode({k: v for k, v in good.items() if k != "exp"}, SECRET, algorithm="HS256"),
        "thiếu role": jwt.encode({k: v for k, v in good.items() if k != "role"}, SECRET, algorithm="HS256"),
    }
    for label, token in bad.items():
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        statuses = {(await rpc(http, url, headers, "tools/list"))[0] for url in DIRECT.values()}
        check(f"{label} -> 401", statuses == {401}, sorted(statuses))
    unknown = jwt.encode({**good, "role": "root"}, SECRET, algorithm="HS256")
    statuses = {(await rpc(http, url, {"Authorization": f"Bearer {unknown}"}, "tools/list"))[0] for url in DIRECT.values()}
    check("vai trò lạ -> 403", statuses == {403}, sorted(statuses))


async def check_matrix(http):
    print("== Ma trận quyền (gọi thẳng, mọi vai trò x mọi tool)")
    arguments = {
        "read_crm": {"account_id": ACCOUNT}, "read_erp": {"account_id": ACCOUNT}, "query_gold": {"account_id": ACCOUNT},
        "search_documents": {"query": "hạn mức"}, "get_document": {"doc_id": "DOC-KIEMTHU-01"},
        # Khách không tồn tại: vai trò đủ quyền nhận NOT_FOUND, không ghi gì.
        "create_credit_request": {**REQUEST, "account_id": "C-999099", "idempotency_key": KEY + "-matrix"},
    }
    for server, tools in TOOLS.items():
        listed = (await rpc(http, DIRECT[server], bearer("viewer"), "tools/list"))[1]["result"]["tools"]
        check(f"mcp-{server} liệt kê đủ tool", {t["name"] for t in listed} == tools, len(listed))
        for tool in sorted(tools):
            wrong = []
            for role in ("viewer", "analyst", "admin", "research"):
                error, content = await call(http, server, role, tool, arguments.get(tool, {}))
                denied = error and str(content).startswith("FORBIDDEN")
                if denied != (role not in TOOL_ROLES[tool]):
                    wrong.append(f"{role}: {content}")
            check(f"{tool}: cho phép {'/'.join(sorted(TOOL_ROLES[tool]))}", not wrong, wrong or "")


async def check_data(http):
    print(f"== mcp-data (pipeline {os.environ['PIPELINE_KIND']})")
    _, crm = await call(http, "data", "viewer", "read_crm", {"account_id": ACCOUNT})
    check("read_crm khớp dữ liệu nguồn", crm["rows"][0]["credit_vnd"] == 300_000_000 and crm["total_matching"] == 1)
    _, crm = await call(http, "data", "viewer", "read_crm", {"region": "Vùng kiểm thử", "limit": 1})
    check("limit và total_matching", (crm["returned"], crm["total_matching"]) == (1, 2))
    _, erp = await call(http, "data", "analyst", "read_erp", {"account_id": ACCOUNT, "status": "paid"})
    check("read_erp lọc theo status", [r["id"] for r in erp["rows"]] == ["O-999002"])
    error, content = await call(http, "data", "analyst", "read_erp", {"kind": "orders", "status": "approved"})
    check("status sai loại bị từ chối rõ ràng", error and content.startswith("INVALID_ARGUMENT"))
    error, _ = await call(http, "data", "viewer", "read_crm", {"account_id": "C-1' OR '1'='1"})
    check("mã khách sai dạng bị chặn", error)
    error, gold = await call(http, "data", "viewer", "query_gold", {"account_id": ACCOUNT})
    check("query_gold kèm gold_version", not error and gold.get("gold_version") is not None, gold if error else gold["gold_version"])
    error, lineage = await call(http, "data", "viewer", "get_lineage", {"limit": 2})
    check("get_lineage tôn trọng limit", not error and len(lineage["events"]) <= 2 and "gold_version" in lineage["publication"])


async def check_knowledge(http):
    print("== mcp-knowledge (embedding thật, lọc trong Qdrant)")
    expected = {"viewer": {"01"}, "analyst": {"01", "02"}, "research": {"01", "02"}, "admin": {"01", "02", "03"}}
    for role, suffixes in expected.items():
        _, found = await call(http, "knowledge", role, "search_documents", {"query": "thẩm định và phê duyệt hạn mức tín dụng", "top_k": 10})
        seen = {d["doc_id"][-2:] for d in found["documents"] if d["doc_id"].startswith("DOC-KIEMTHU-")}
        check(f"{role} chỉ thấy tài liệu được phép", seen == suffixes, sorted(seen))
    hidden = await call(http, "knowledge", "viewer", "get_document", {"doc_id": "DOC-KIEMTHU-02"})
    missing = await call(http, "knowledge", "viewer", "get_document", {"doc_id": "DOC-KIEMTHU-98"})
    check("tài liệu cấm và tài liệu không tồn tại trả cùng thông báo", hidden[0] and hidden == missing)
    _, found = await call(http, "knowledge", "analyst", "search_documents", {"query": "hạn mức", "category": "ops"})
    check("lọc theo category", all(d["category"] == "ops" for d in found["documents"]))


async def check_actions(http):
    print("== mcp-actions")
    error, content = await call(http, "actions", "viewer", "create_credit_request", REQUEST)
    check("viewer không tạo được yêu cầu", error and content.startswith("FORBIDDEN"))
    # Mười lượt song song cùng key: đúng một lượt tạo dòng, tất cả nhận cùng mã.
    results = await asyncio.gather(*(call(http, "actions", "analyst", "create_credit_request", REQUEST) for _ in range(10)))
    good = [content for error, content in results if not error]
    check("10 lượt song song cùng key đều thành công", len(good) == 10, [c for e, c in results if e] or "")
    check("đúng một lượt tạo mới, cùng một mã", sum(c["created"] for c in good) == 1 and len({c["request_id"] for c in good}) == 1,
          good[0]["request_id"] if good else "")
    error, content = await call(http, "actions", "analyst", "create_credit_request", {**REQUEST, "requested_vnd": 1_000_000})
    check("cùng key nhưng khác số tiền -> CONFLICT", error and content.startswith("CONFLICT"))
    for label, change in {
        "số tiền 0": {"requested_vnd": 0}, "số tiền âm": {"requested_vnd": -1}, "vượt 5 tỷ": {"requested_vnd": 5_000_000_001},
        "key ngắn": {"idempotency_key": "ngan"}, "mã khách sai dạng": {"account_id": "N/A"},
        "khách không tồn tại": {"account_id": "C-999099"},
    }.items():
        error, content = await call(http, "actions", "analyst", "create_credit_request", {**REQUEST, "idempotency_key": KEY + "-sai", **change})
        expected = "NOT_FOUND" if label == "khách không tồn tại" else next(iter(change))
        check(f"{label} bị từ chối", error and expected in content, "" if expected in str(content) else content)


async def check_gateway(http):
    print("== Qua LiteLLM /mcp")
    url = os.environ["LITELLM_URL"] + "/mcp"
    agent, research = os.environ["AGENT_LITELLM_KEY"], os.environ["RESEARCH_LITELLM_KEY"]
    names = {f"mcp_{server}-{tool}" for server, tools in TOOLS.items() for tool in tools}

    status, body = await rpc(http, url, gateway_headers(agent, "analyst"), "tools/list")
    listed = {t["name"] for t in body.get("result", {}).get("tools", [])}
    check("agent-api thấy đủ 8 tool", listed == names, f"HTTP {status}, {len(listed)} tool" + ("" if listed else f" {str(body)[:300]}"))
    status, body = await rpc(http, url, gateway_headers(research, "research"), "tools/list")
    listed = {t["name"] for t in body.get("result", {}).get("tools", [])}
    check("research-agent chỉ thấy mcp_knowledge", listed == {n for n in names if n.startswith("mcp_knowledge-")}, len(listed))

    async def through(role, tool, args, headers=None):
        _, reply = await rpc(http, url, headers or gateway_headers(agent, role), "tools/call", {"name": tool, "arguments": args})
        result = reply.get("result") or {}
        return bool(result.get("isError")) or "error" in reply, str(result or reply)

    error, text = await through("viewer", "mcp_data-read_crm", {"account_id": ACCOUNT})
    check("JWT viewer được chuyển tiếp, read_crm chạy", not error and "Công ty Kiểm Thử A" in text, text[:300] if error else "")
    error, text = await through("viewer", "mcp_data-read_erp", {"account_id": ACCOUNT})
    check("viewer gọi read_erp bị MCP server từ chối", error and "FORBIDDEN" in text and "O-9990" not in text, "" if "FORBIDDEN" in text else text[:300])
    error, text = await through("analyst", "mcp_data-read_erp", {"account_id": ACCOUNT})
    check("analyst gọi read_erp được", not error and "O-999001" in text, text[:300] if error else "")
    error, text = await through("", "mcp_data-read_crm", {"account_id": ACCOUNT}, {"Authorization": f"Bearer {agent}"})
    check("có key LiteLLM nhưng thiếu JWT người dùng thì bị chặn", error and "Kiểm Thử" not in text)
    status, _ = await rpc(http, url, gateway_headers("sk-sai", "admin"), "tools/list")
    check("key LiteLLM sai -> 401", status == 401, status)


async def check_metrics(http):
    print("== Metrics")
    for server in DIRECT:
        text = (await http.get(f"http://mcp-{server}:8000/metrics")).text
        check(f"mcp-{server} có day28_mcp_tool_calls_total", f'day28_mcp_tool_calls_total{{outcome="ok",server="{server}"' in text)
    text = (await http.get("http://mcp-data:8000/metrics")).text
    check("đếm lượt từ chối theo tool và vai trò", 'day28_mcp_tool_denied_total{role="viewer",tool="read_erp"}' in text)


async def main():
    async with httpx.AsyncClient(timeout=60) as http:
        cleanup = await seed_documents(http)
        try:
            for step in (check_tokens, check_matrix, check_data, check_knowledge, check_actions, check_gateway, check_metrics):
                await step(http)
        finally:
            await cleanup()
    sys.exit(1 if failures else 0)


asyncio.run(main())
