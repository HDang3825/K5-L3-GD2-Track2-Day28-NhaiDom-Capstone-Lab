import hmac
import os
import uuid
from datetime import datetime
from threading import Lock

import pyarrow.compute as pc
from fastapi import Depends, FastAPI, Header, HTTPException, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, generate_latest
from pydantic import BaseModel, Field

from . import steps
from .cdc import bronze
from .lake import SOURCE, Lake, now

app = FastAPI()
writer = Lock()
actions = {
    "bronze": bronze,
    "silver": steps.silver,
    "contract": steps.contract,
    "gold": steps.gold,
    "publish": steps.publish,
    "docs_bronze": steps.docs_bronze,
    "docs_silver": steps.docs_silver,
    "docs_contract": lambda lake: steps.contract(lake, True),
    "docs_embed": steps.docs_embed,
}
counter = Counter(
    "day28_pipeline_steps_total", "Pipeline step attempts", ["step", "outcome"]
)
gauges = {
    k: Gauge("day28_pipeline_" + k, k)
    for k in ("gold_version", "published_seconds", "cdc_delay_seconds")
}


def authorize(authorization: str = Header(default="")):
    if not hmac.compare_digest(
        authorization.encode(), ("Bearer " + os.environ["PIPELINE_TOKEN"]).encode()
    ):
        raise HTTPException(401, "Invalid pipeline token")


auth = [Depends(authorize)]


class Run(BaseModel):
    airflow_run_id: str = Field(min_length=1, max_length=250)


def event(lake, step, run_id, attempt, kind, rows):
    stamp = now()
    namespace = "vin-day28"
    targets = {
        "bronze": ["bronze/cdc"],
        "silver": ["silver/" + s for s in SOURCE],
        "contract": ["contracts"],
        "gold": ["gold/account_facts", "gold/region_summary"],
        "publish": ["serving.account_features"],
        "docs_bronze": ["bronze/documents"],
        "docs_silver": ["silver/documents"],
        "docs_contract": ["contracts"],
        "docs_embed": ["qdrant.docs"],
    }
    silver_tables = ["silver/" + name for name in SOURCE]
    sources = {
        "bronze": list(SOURCE.values()),
        "silver": ["bronze/cdc"],
        "contract": silver_tables,
        "gold": silver_tables,
        "publish": targets["gold"],
        "docs_bronze": ["documents.json"],
        "docs_silver": ["bronze/documents"],
        "docs_contract": ["silver/documents"],
        "docs_embed": ["silver/documents"],
    }
    lake.put(
        f"lineage/{stamp[:10].replace('-', '')}/{stamp.replace(':', '-')}-{attempt}.json",
        {
            "eventType": kind,
            "eventTime": stamp,
            "producer": "urn:vin-day28:pipeline",
            "schemaURL": "https://openlineage.io/spec/2-0-2/OpenLineage.json",
            "run": {"runId": attempt},
            "job": {"namespace": namespace, "name": step},
            "airflow_run_id": run_id,
            "inputs": [
                {"namespace": namespace, "name": name} for name in sources[step]
            ],
            "outputs": [
                {"namespace": namespace, "name": name} for name in targets[step]
            ],
            "rowCount": rows,
        },
    )


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/steps/{step}", dependencies=auth)
def execute(step: str, run: Run):
    if step not in actions:
        raise HTTPException(404, "Unknown step")
    with writer:
        lake = Lake()
        attempt = str(uuid.uuid4())
        event(lake, step, run.airflow_run_id, attempt, "START", 0)
        try:
            result = actions[step](lake)
        except Exception as exc:
            event(lake, step, run.airflow_run_id, attempt, "FAIL", 0)
            counter.labels(step, "error").inc()
            if isinstance(exc, steps.ContractFailure):
                raise HTTPException(422, {"failed": exc.failed}) from exc
            raise
        event(
            lake, step, run.airflow_run_id, attempt, "COMPLETE", result.get("rows", 0)
        )
        counter.labels(step, "ok").inc()
        return {"changed": True, **result}


def published(lake):
    manifest = lake.read_json("manifests/latest.json")
    if manifest is None:
        raise HTTPException(404, "No published Gold version")
    return manifest


@app.get("/publication", dependencies=auth)
def publication():
    return published(Lake())


@app.get("/facts/{account_id}", dependencies=auth)
def fact(account_id: str):
    lake = Lake()
    version = published(lake)["gold_version"]
    facts = lake.read("gold/account_facts", version)
    rows = facts.filter(pc.equal(facts["id"], account_id)).to_pylist()
    if not rows:
        raise HTTPException(404, "Account not found")
    return dict(rows[0], gold_version=version)


@app.get("/gold/region_summary", dependencies=auth)
def regions():
    lake = Lake()
    manifest = published(lake)
    return {
        "gold_version": manifest["gold_version"],
        "rows": lake.read(
            "gold/region_summary", manifest["region_version"]
        ).to_pylist(),
    }


@app.get("/tables", dependencies=auth)
def tables():
    lake = Lake()
    result = {}
    names = [
        "bronze/cdc",
        "bronze/documents",
        "gold/account_facts",
        "gold/region_summary",
    ] + ["silver/" + s for s in (*SOURCE, "documents")]
    for name in names:
        version = lake.version(name)
        if version >= 0:
            result[name] = {"version": version, "rows": len(lake.read(name, version))}
    return result


@app.get("/lineage/events", dependencies=auth)
def lineage(limit: int = 20):
    lake = Lake()
    keys = sorted(lake.keys("lineage/"), reverse=True)[: max(0, min(limit, 200))]
    return {"events": [lake.read_json(key) for key in keys]}


@app.get("/metrics", dependencies=auth)
def metrics():
    manifest = Lake().read_json("manifests/latest.json")
    if manifest:
        gauges["gold_version"].set(manifest["gold_version"])
        gauges["published_seconds"].set(
            datetime.fromisoformat(manifest["published_at"]).timestamp()
        )
        gauges["cdc_delay_seconds"].set(manifest["cdc_delay"])
    return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})
