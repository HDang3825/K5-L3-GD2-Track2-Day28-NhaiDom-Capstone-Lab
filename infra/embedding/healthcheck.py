"""Khỏe nghĩa là suy luận được. /health của vLLM trả 200 trước khi lượt đầu (chậm) chạy xong."""
import json
import urllib.request

request = urllib.request.Request(
    "http://127.0.0.1:8000/v1/embeddings",
    data=json.dumps({"model": "embed", "input": ["kiểm tra"]}).encode(),
    headers={"Content-Type": "application/json"},
)
with urllib.request.urlopen(request, timeout=25) as response:
    assert len(json.load(response)["data"][0]["embedding"]) == 384
