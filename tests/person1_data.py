"""Component regression test using local Delta and a disposable PostgreSQL database."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import psycopg
import pyarrow as pa

from pipeline import api, steps
from pipeline.cdc import EVENT_SCHEMA
from pipeline.lake import SOURCE, Lake
from pipeline.seed import generate


class LocalLake(Lake):
    def __init__(self, root):
        self.root = root
        self.options = {}

    def uri(self, name):
        return str(self.root / name)

    def read_json(self, key, default=None):
        path = self.root / key
        return json.loads(path.read_bytes()) if path.exists() else default

    def put(self, key, value):
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf8")


def check(root):
    lake = LocalLake(root / "lake")
    fixture = root / "seed"
    command = [sys.executable, "-m", "pipeline.seed", "--out", str(fixture)]
    first = subprocess.check_output(command)
    second = subprocess.check_output(command + ["--load"])
    assert first == second
    print(first.decode().strip())
    data = generate(28)
    assert data["accounts"] != generate(29)["accounts"]
    print("Independent fixture runs: byte checksums match; seed 29 changes accounts.")
    with psycopg.connect(os.environ["SEED_DSN"]) as db:
        for table, expected in zip(
            ("crm.accounts", "erp.orders", "erp.credit_requests"), (200, 2000, 300)
        ):
            assert db.execute("SELECT count(*) FROM " + table).fetchone()[0] == expected
        assert (
            db.execute(
                "SELECT count(*) FROM pg_publication_tables WHERE pubname='day28_publication'"
            ).fetchone()[0]
            == 3
        )
    print(
        "Fresh PostgreSQL: 200 accounts, 2000 orders, 300 requests, 3 publication tables."
    )
    offset = 0

    def append(events):
        nonlocal offset
        rows = []
        for table, op, row in events:
            rows.append(
                {
                    "topic": SOURCE[table],
                    "partition_id": 0,
                    "offset_id": offset,
                    "key_id": row["id"],
                    "op": op,
                    "after_json": json.dumps(row),
                    "source_ms": 1700000000000,
                }
            )
            offset += 1
        lake.write(
            "bronze/cdc", pa.Table.from_pylist(rows, schema=EVENT_SCHEMA), "append"
        )

    append((name, "r", row) for name in SOURCE for row in data[name])

    def process():
        steps.silver(lake)
        steps.contract(lake)
        steps.gold(lake)
        return steps.publish(lake)

    initial = process()
    assert process()["changed"] is False
    account = dict(data["accounts"][0])
    account["credit_vnd"] = 123000000
    append([("accounts", "u", account)])
    new = process()
    assert new["gold_version"] > initial["gold_version"]
    with patch.object(api, "Lake", return_value=lake):
        facts = api.fact(account["id"])
        expected = sum(
            r["amount_vnd"]
            for r in data["orders"]
            if r["account_id"] == account["id"] and r["status"] in ("confirmed", "paid")
        )
        assert (
            facts["credit_vnd"] == 123000000
            and facts["confirmed_total_vnd"] == expected
        )
        with psycopg.connect(os.environ["INGEST_DSN"]) as db:
            assert db.execute(
                "SELECT confirmed_total_vnd,gold_version FROM serving.account_features WHERE id=%s",
                (account["id"],),
            ).fetchone() == (expected, new["gold_version"])
        append([("accounts", "u", dict(account, credit_vnd=11000000000))])
        steps.silver(lake)
        try:
            steps.contract(lake)
        except steps.ContractFailure as err:
            assert err.failed == {"segment_cap": 1}
        else:
            raise AssertionError("expected a contract failure")
        assert api.publication() == {k: v for k, v in new.items() if k != "rows"}
        assert (lake.root / "quarantine/contracts").is_dir()
        append([("accounts", "u", dict(account, credit_vnd=120000000))])
        recovered = process()
        assert recovered["gold_version"] > new["gold_version"]
        children = [
            (table, "d", r)
            for table in ("orders", "credit_requests")
            for r in data[table]
            if r["account_id"] == account["id"]
        ]
        append(children + [("accounts", "d", account)])
        final = process()
        assert account["id"] not in lake.read("gold/account_facts")["id"].to_pylist()
        assert len(lake.read("gold/account_facts")) == 199
        print(
            f"Local Delta + PostgreSQL: publish {initial['gold_version']} -> update {new['gold_version']} -> blocked -> repair {recovered['gold_version']} -> delete {final['gold_version']}. Serving and facts agree."
        )
    os.environ["DOCUMENTS_PATH"] = str(fixture / "documents.json")
    steps.docs_bronze(lake)
    steps.docs_silver(lake)
    steps.contract(lake, True)
    assert len(lake.read("silver/documents")) == 56
    print(
        "Document Delta: 56 valid documents; 6 document checks and 20 source checks exercised."
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        check(Path(directory))
