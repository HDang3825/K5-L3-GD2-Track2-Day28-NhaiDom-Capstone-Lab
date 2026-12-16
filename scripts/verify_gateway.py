"""Chạy bên trong container litellm, xem verify-gateway.sh."""
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
BASE = "http://127.0.0.1:4000"
AGENT = os.environ["AGENT_LITELLM_KEY"]
KNOWLEDGE = os.environ["KNOWLEDGE_LITELLM_KEY"]
MASTER = os.environ["LITELLM_MASTER_KEY"]
failures = 0


def check(name, ok, detail=""):
    global failures
    failures += not ok
    print(f"{'ĐẠT' if ok else 'RỚT'}  {name}" + (f" ({detail})" if detail else ""), flush=True)


def call(path, key, body=None):
    request = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=150) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        text = error.read().decode(errors="replace")
        try:
            return error.code, json.loads(text)
        except ValueError:
            return error.code, {"raw": text}


def key_info(key):
    return call("/key/info?" + urllib.parse.urlencode({"key": key}), MASTER)[1]["info"]


def spend_rows(key):
    """Các lượt gọi thành công trong spend log của một key (lượt lỗi cũng có dòng riêng)."""
    status, rows = call("/spend/logs?" + urllib.parse.urlencode({"api_key": key}), MASTER)
    return [r for r in rows if r.get("status") == "success"] if status == 200 and isinstance(rows, list) else []


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b)) / (math.hypot(*a) * math.hypot(*b))


spend_before = key_info(AGENT)["spend"]
embed_rows_before = len(spend_rows(KNOWLEDGE))

print("== Xác thực và virtual key")
question = [{"role": "user", "content": "xin chào"}]
check("key sai bị từ chối", call("/v1/chat/completions", "sk-sai", {"model": "llm", "messages": question})[0] == 401)
status, _ = call("/v1/chat/completions", KNOWLEDGE, {"model": "llm", "messages": question})
check("key mcp-knowledge không gọi được llm", status in (401, 403), status)
status, _ = call("/v1/embeddings", AGENT, {"model": "embed", "input": ["x"]})
check("key agent-api không gọi được embed", status in (401, 403), status)
for name, key, budget in (("agent-api", AGENT, 1.0), ("mcp-knowledge", KNOWLEDGE, 0.1)):
    found = key_info(key)["max_budget"]
    check(f"ngân sách {name}", found == budget, f"{found} USD")

print("== Embedding")
status, body = call("/v1/embeddings", KNOWLEDGE, {"model": "embed", "input": [
    "Ai được phê duyệt hạn mức tín dụng?",
    "Thẩm quyền duyệt nâng hạn mức công nợ cho khách hàng",
    "Lịch bảo trì máy in tại văn phòng",
]})
if status == 200:
    vectors = [row["embedding"] for row in body["data"]]
    check("vector 384 chiều", {len(v) for v in vectors} == {384}, len(vectors[0]))
    near, far = cosine(vectors[0], vectors[1]), cosine(vectors[0], vectors[2])
    check("câu cùng nghĩa gần hơn câu khác nghĩa", near > far, f"{near:.3f} > {far:.3f}")
    long_text = "Điều kiện nâng hạn mức tín dụng cho khách hàng doanh nghiệp. "
    status, body = call("/v1/embeddings", KNOWLEDGE, {"model": "embed", "input": [long_text * 30]})
    tokens = body["usage"]["prompt_tokens"] if status == 200 else 0
    ok = status == 200 and 128 < tokens <= 512 and cosine(vectors[1], body["data"][0]["embedding"]) > far
    check("đoạn dài hơn 128 token vẫn cho vector hợp lệ", ok, f"HTTP {status}, {tokens} token")
else:
    check("gọi embed", False, f"HTTP {status}: {str(body)[:300]}")

print("== Chat qua alias llm")
status, body = call("/v1/chat/completions", AGENT, {
    "model": "llm", "max_tokens": 1000,
    "messages": [{"role": "user", "content": "Trả lời bằng một câu tiếng Việt: thủ đô của Việt Nam là gì?"}],
})
answer = body["choices"][0]["message"]["content"] if status == 200 else f"HTTP {status}: {str(body)[:400]}"
check("trả lời tiếng Việt", status == 200 and "Hà Nội" in (answer or ""), answer)

status, body = call("/v1/chat/completions", AGENT, {
    "model": "llm", "max_tokens": 1000,
    "messages": [{"role": "user", "content": "Hạn mức tín dụng của khách C-1234 là bao nhiêu?"}],
    "tools": [{"type": "function", "function": {
        "name": "read_crm", "description": "Đọc hồ sơ khách hàng trong CRM theo mã khách.",
        "parameters": {"type": "object", "properties": {"account_id": {"type": "string"}}, "required": ["account_id"]},
    }}],
})
calls = (body["choices"][0]["message"].get("tool_calls") or []) if status == 200 else []
detail = f"{calls[0]['function']['name']} {calls[0]['function']['arguments']}" if calls else f"HTTP {status}: {str(body)[:300]}"
check("gọi tool đúng tham số", bool(calls) and json.loads(calls[0]["function"]["arguments"]) == {"account_id": "C-1234"}, detail)

print("== Chi phí và metrics")
# LiteLLM ghi spend theo lô, có thể trễ khoảng một phút.
deadline = time.time() + 120
while time.time() < deadline:
    spend, embed_rows = key_info(AGENT)["spend"], len(spend_rows(KNOWLEDGE))
    if spend > spend_before and embed_rows > embed_rows_before:
        break
    time.sleep(5)
check("spend của agent-api tăng sau lượt chat", spend > spend_before, f"{spend_before:.6f} -> {spend:.6f} USD")
check("lượt embedding được ghi vào spend log", embed_rows > embed_rows_before, f"{embed_rows_before} -> {embed_rows} dòng")
with urllib.request.urlopen(BASE + "/metrics/", timeout=10) as response:
    metrics = response.read().decode()
series = sum(line.startswith("litellm_") for line in metrics.splitlines())
check("/metrics/ có chuỗi litellm_*", series > 0, f"{series} chuỗi")
check("metrics không chứa key", not any(k in metrics for k in (AGENT, KNOWLEDGE, MASTER)))

sys.exit(1 if failures else 0)
