"""Cấp virtual key cho từng service. Chạy lại an toàn: giữ spend, đồng bộ quyền và ngân sách.

Giá trị key do `make env` sinh trong .env, nên service dùng được ngay mà không cần chép tay.
"""
import json
import os
import urllib.error
import urllib.request

BASE = os.environ["LITELLM_URL"]
MASTER = os.environ["LITELLM_MASTER_KEY"]

# alias -> (biến chứa key, model được gọi, ngân sách USD, MCP server được gọi)
KEYS = {
    "agent-api": ("AGENT_LITELLM_KEY", ["llm"], 1.0, ["mcp_data", "mcp_knowledge", "mcp_actions"]),
    "research-agent": ("RESEARCH_LITELLM_KEY", ["llm"], 0.5, ["mcp_knowledge"]),
    "mcp-knowledge": ("KNOWLEDGE_LITELLM_KEY", ["embed"], 0.1, []),
    "pipeline": ("PIPELINE_LITELLM_KEY", ["embed"], 0.1, []),
}


def call(path: str, body: dict) -> int:
    request = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {MASTER}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return 404
        # Không in body: phản hồi lỗi của LiteLLM có thể nhắc lại key.
        raise SystemExit(f"litellm-init: {path} trả HTTP {error.code}") from None


for alias, (variable, models, budget, mcp_servers) in KEYS.items():
    key = os.environ[variable]
    settings = {
        "key": key,
        "key_alias": alias,
        "models": models,
        "max_budget": budget,
        "object_permission": {"mcp_servers": mcp_servers},
    }
    # Không dò bằng /key/info: endpoint đó vẫn trả 200 cho key đã xóa.
    if call("/key/update", settings) == 404:
        # Key trong .env đã đổi: thu hồi key cũ cùng alias trước khi tạo key mới.
        call("/key/delete", {"key_aliases": [alias]})
        if call("/key/generate", settings) != 200:
            raise SystemExit(f"litellm-init: không tạo được key cho {alias}")
        action = "tạo mới"
    else:
        action = "đồng bộ"
    print(f"litellm-init: {alias}: {action}, model={models}, ngân sách={budget} USD, mcp={mcp_servers}")
