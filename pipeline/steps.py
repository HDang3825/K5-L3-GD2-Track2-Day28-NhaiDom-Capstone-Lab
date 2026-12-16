import hashlib
import json
import os
import uuid
from datetime import datetime
from pathlib import Path

import duckdb
import psycopg
import pyarrow as pa
import requests
import yaml

from .lake import SOURCE, now, schema

BASE = Path(__file__).parent


class ContractFailure(Exception):
    def __init__(self, failed):
        self.failed = failed


def silver(lake):
    events = lake.read("bronze/cdc")
    with duckdb.connect() as db:
        db.register("events", events)
        count = 0
        for name, topic in SOURCE.items():
            latest = db.execute(
                """SELECT after_json FROM (
                SELECT *,row_number() OVER(PARTITION BY key_id ORDER BY offset_id DESC) AS n
                FROM events WHERE topic=?) WHERE n=1 AND op!='d' ORDER BY key_id""",
                [topic],
            ).fetchall()
            data = pa.Table.from_pylist(
                [json.loads(row[0]) for row in latest], schema=schema(name)
            )
            lake.write("silver/" + name, data)
            count += len(data)
    lake.put(
        "stages/silver.json",
        {"bronze_version": lake.version("bronze/cdc"), "versions": versions(lake)},
    )
    return {"rows": count}


def versions(lake, docs=False):
    return {
        name: lake.version("silver/" + name)
        for name in (["documents"] if docs else SOURCE)
    }


def require(lake, key, expected):
    if lake.read_json("stages/" + key + ".json") != expected:
        raise RuntimeError("Upstream stage incomplete: " + key)


def snapshot(lake):
    return {"bronze_version": lake.version("bronze/cdc"), "versions": versions(lake)}


def contract(lake, docs=False):
    checked = versions(lake, docs)
    if not docs:
        require(lake, "silver", snapshot(lake))
    rules = yaml.safe_load((BASE / "contract.yaml").read_text())[
        "documents" if docs else "checks"
    ]
    with duckdb.connect() as db:
        for name, version in checked.items():
            db.register(name, lake.read("silver/" + name, version))
        counts = {key: db.execute(sql).fetchone()[0] for key, sql in rules.items()}
    failed = {k: v for k, v in counts.items() if v}
    report = {"versions": checked, "checks": counts, "at": now()}
    key = uuid.uuid4().hex + ".json"
    lake.put("contracts/" + key, report)
    if failed:
        lake.put("quarantine/contracts/" + key, report)
        raise ContractFailure(failed)
    lake.put("stages/" + ("docs_contract" if docs else "contract") + ".json", checked)
    return {"checks": len(counts), "rows": sum(counts.values())}


def gold(lake):
    source = snapshot(lake)
    require(lake, "silver", source)
    require(lake, "contract", source["versions"])
    with duckdb.connect() as db:
        for name, v in source["versions"].items():
            db.register(name, lake.read("silver/" + name, v))
        facts = db.execute((BASE / "facts.sql").read_text()).fetch_arrow_table()
        db.register("facts", facts)
        regions = db.execute("""SELECT region,count(*) AS accounts,
            sum(confirmed_total_vnd)::BIGINT AS confirmed_total_vnd,
            sum(confirmed_orders)::BIGINT AS confirmed_orders,sum(open_requests)::BIGINT AS open_requests
            FROM facts GROUP BY region ORDER BY region""").fetch_arrow_table()
    fact_version = lake.write("gold/account_facts", facts)
    region_version = lake.write("gold/region_summary", regions)
    lake.put(
        "stages/gold.json",
        dict(source, gold_version=fact_version, region_version=region_version),
    )
    return {"rows": len(facts) + len(regions), "gold_version": fact_version}


def publish(lake):
    stage = lake.read_json("stages/gold.json", {})
    source = snapshot(lake)
    require(lake, "silver", source)
    require(lake, "contract", source["versions"])
    if any(stage.get(k) != v for k, v in source.items()):
        raise RuntimeError("Gold snapshot incomplete")
    current = lake.read_json("manifests/latest.json", {})
    if all(current.get(k) == v for k, v in stage.items()):
        return {"changed": False, "gold_version": stage["gold_version"]}
    facts = lake.read("gold/account_facts", stage["gold_version"])
    with psycopg.connect(os.environ["INGEST_DSN"]) as conn:
        conn.execute("DELETE FROM serving.account_features")
        with conn.cursor() as cur:
            columns = facts.column_names + ["gold_version"]
            cur.executemany(
                f"INSERT INTO serving.account_features ({','.join(columns)}) VALUES ({','.join(['%s'] * len(columns))})",
                [
                    tuple(row[k] for k in facts.column_names) + (stage["gold_version"],)
                    for row in facts.to_pylist()
                ],
            )
    stamp = now()
    source_ms = max(lake.read("bronze/cdc")["source_ms"].to_pylist())
    manifest = dict(
        stage,
        published_at=stamp,
        cdc_delay=max(0, datetime.fromisoformat(stamp).timestamp() - source_ms / 1000),
    )
    lake.put("manifests/latest.json", manifest)
    return {"rows": len(facts), **manifest}


def docs_bronze(lake):
    rows = json.loads(Path(os.environ["DOCUMENTS_PATH"]).read_bytes())
    raw = json.dumps(rows, ensure_ascii=False, sort_keys=True)
    encoder = os.getenv("EMBEDDING_REVISION", "")
    revision_input = f"{encoder}\n{raw}" if encoder else raw
    digest = hashlib.sha256(revision_input.encode()).hexdigest()
    name = "bronze/documents"
    known = lake.read(name)["revision"].to_pylist() if lake.version(name) >= 0 else []
    if digest not in known:
        lake.write(name, pa.table({"revision": [digest], "snapshot": [raw]}), "append")
    lake.put("stages/docs_source.json", digest)
    return {
        "changed": digest != lake.read_json("stages/docs_indexed.json"),
        "rows": len(rows),
    }


def docs_silver(lake):
    digest = lake.read_json("stages/docs_source.json")
    snapshots = lake.read("bronze/documents").to_pylist()
    raw = next(r["snapshot"] for r in snapshots if r["revision"] == digest)
    docs = pa.Table.from_pylist(json.loads(raw), schema=schema("documents"))
    lake.write("silver/documents", docs)
    lake.put(
        "stages/docs_silver.json",
        {"revision": digest, "versions": versions(lake, True)},
    )
    return {"rows": len(docs)}


def docs_embed(lake):
    digest = lake.read_json("stages/docs_source.json")
    ver = versions(lake, True)
    require(lake, "docs_silver", {"revision": digest, "versions": ver})
    require(lake, "docs_contract", ver)
    docs = lake.read("silver/documents").to_pylist()
    # A failed batch may have changed Qdrant. Even a source rollback must resync it.
    lake.put("stages/docs_indexed.json", None)
    url = os.getenv("QDRANT_URL", "http://qdrant:6333") + "/collections/docs"
    headers = {"api-key": os.environ["QDRANT_API_KEY"]}

    def q(method, path="", body=None):
        response = requests.request(
            method, url + path, headers=headers, json=body, timeout=40
        )
        response.raise_for_status()
        return response.json()["result"]

    probe = requests.get(url, headers=headers, timeout=15)
    if probe.status_code == 404:
        q("PUT", body={"vectors": {"size": 384, "distance": "Cosine"}})
    else:
        probe.raise_for_status()
        vectors = probe.json()["result"]["config"]["params"]["vectors"]
        if vectors["size"] != 384 or vectors["distance"] != "Cosine":
            raise ValueError("Incompatible Qdrant collection")
    for field in ("doc_id", "category", "min_role"):
        q("PUT", "/index?wait=true", {"field_name": field, "field_schema": "keyword"})
    active = set()
    for i in range(0, len(docs), 16):
        batch = docs[i : i + 16]
        response = requests.post(
            os.getenv("LITELLM_URL", "http://litellm:4000") + "/v1/embeddings",
            headers={"Authorization": "Bearer " + os.environ["LITELLM_EMBED_KEY"]},
            json={
                "model": "embed",
                "input": [r["title"] + "\n" + r["content"] for r in batch],
            },
            timeout=120,
        )
        response.raise_for_status()
        items = sorted(response.json()["data"], key=lambda x: x["index"])
        if [x["index"] for x in items] != list(range(len(batch))) or any(
            len(x["embedding"]) != 384 for x in items
        ):
            raise ValueError("Invalid embedding batch")
        points = []
        for row, item in zip(batch, items):
            key = str(uuid.uuid5(uuid.NAMESPACE_URL, "vin-day28/docs/" + row["id"]))
            active.add(key)
            points.append(
                {
                    "id": key,
                    "vector": item["embedding"],
                    "payload": dict(row, doc_id=row["id"]),
                }
            )
        q("PUT", "/points?wait=true", {"points": points})
    offset = None
    stale = []
    while True:
        page = q(
            "POST",
            "/points/scroll",
            {
                "limit": 128,
                "offset": offset,
                "with_payload": False,
                "with_vector": False,
            },
        )
        stale.extend(p["id"] for p in page["points"] if p["id"] not in active)
        offset = page["next_page_offset"]
        if offset is None:
            break
    if stale:
        q("POST", "/points/delete?wait=true", {"points": stale})
    lake.put("stages/docs_indexed.json", digest)
    return {"rows": len(docs), "removed": len(stale)}
