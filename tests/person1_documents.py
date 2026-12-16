"""Verify document ingestion and role-filtered retrieval on a seeded test stack."""

import os
import uuid
from datetime import UTC, datetime

import requests


def verify():
    def request(method, url, **kwargs):
        response = requests.request(method, url, timeout=240, **kwargs)
        response.raise_for_status()
        return response.json()

    base = os.environ["PIPELINE_URL"]
    token = {"Authorization": "Bearer " + os.environ["PIPELINE_TOKEN"]}
    run = {"airflow_run_id": str(uuid.uuid4())}
    for name in ("docs_bronze", "docs_silver", "docs_contract", "docs_embed"):
        result = request("POST", base + "/steps/" + name, headers=token, json=run)
    print("Indexed documents:", result["rows"])
    assert result["rows"] >= 40
    replay = request("POST", base + "/steps/docs_bronze", headers=token, json=run)
    assert replay["changed"] is False
    question = "Ai được phê duyệt nâng hạn mức tín dụng?"
    response = request(
        "POST",
        os.environ["LITELLM_URL"] + "/v1/embeddings",
        headers={"Authorization": "Bearer " + os.environ["LITELLM_EMBED_KEY"]},
        json={"model": "embed", "input": [question]},
    )
    vector = response["data"][0]["embedding"]
    assert len(vector) == 384
    collection = os.environ["QDRANT_URL"] + "/collections/docs"
    key = {"api-key": os.environ["QDRANT_API_KEY"]}
    hits = request(
        "POST",
        collection + "/points/query",
        headers=key,
        json={
            "query": vector,
            "limit": 5,
            "with_payload": True,
            "filter": {"must": [{"key": "min_role", "match": {"any": ["viewer"]}}]},
        },
    )["result"]["points"]
    ids = [p["payload"]["doc_id"] for p in hits]
    assert all(p["payload"]["min_role"] == "viewer" for p in hits)
    assert any(i.startswith("DOC-CREDIT-") for i in ids), ids
    print("LiteLLM alias embed: 384 dimensions. Qdrant viewer query:", question)
    print("Top five:", ", ".join(ids))
    print("Verified at", datetime.now(UTC).isoformat())


if __name__ == "__main__":
    verify()
