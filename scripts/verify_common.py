"""Dùng chung cho verify_mcp.py và verify_a2a.py: được nối vào đầu script rồi đưa qua stdin."""
import os
import sys

import httpx

sys.stdout.reconfigure(encoding="utf-8")
failures = 0


def check(name, ok, detail=""):
    global failures
    failures += not ok
    print(f"{'ĐẠT' if ok else 'RỚT'}  {name}" + (f" ({detail})" if detail != "" else ""), flush=True)


def finish():
    sys.exit(1 if failures else 0)


async def seed_documents(http, documents):
    """Nạp tài liệu thử (doc_id, min_role, category, title, content) bằng embedding thật. Trả hàm dọn."""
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


