"""Run with a fresh, disposable seeded stack and its DAGs paused."""

import os
import time
import uuid
from datetime import UTC, datetime

import psycopg
import requests


def verify():
    url = os.environ["PIPELINE_URL"]
    headers = {"Authorization": "Bearer " + os.environ["PIPELINE_TOKEN"]}
    run = str(uuid.uuid4())

    def get(path):
        res = requests.get(url + path, headers=headers, timeout=60)
        res.raise_for_status()
        return res.json()

    def step(name, status=200):
        res = requests.post(
            url + "/steps/" + name,
            headers=headers,
            json={"airflow_run_id": run},
            timeout=300,
        )
        assert res.status_code == status, (name, res.status_code, res.text[:300])
        return res.json()

    def sync():
        for _ in range(40):
            # An unpublished batch also marks Bronze changed on an idle retry.
            if step("bronze")["rows"] > 0:
                return
            time.sleep(1)
        raise AssertionError("CDC event did not arrive")

    def publish():
        for name in ("silver", "contract", "gold", "publish"):
            step(name)
        return get("/publication")["gold_version"]

    connect = os.environ["CONNECT_URL"]
    for _ in range(90):
        status = requests.get(connect + "/connectors/day28-cdc/status", timeout=10)
        if (
            status.ok
            and status.json()["tasks"]
            and status.json()["tasks"][0]["state"] == "RUNNING"
        ):
            break
        time.sleep(1)
    status.raise_for_status()
    assert (
        status.json()["connector"]["state"] == "RUNNING"
        and status.json()["tasks"][0]["state"] == "RUNNING"
    )
    with psycopg.connect(os.environ["SEED_DSN"], autocommit=True) as db:
        counts = [
            db.execute("SELECT count(*) FROM " + table).fetchone()[0]
            for table in ("crm.accounts", "erp.orders", "erp.credit_requests")
        ]
        for _ in range(90):
            step("bronze")
            if get("/tables").get("bronze/cdc", {}).get("rows") == sum(counts):
                break
            time.sleep(1)
        assert get("/tables")["bronze/cdc"]["rows"] == sum(counts)
        initial = publish()
        print(
            "Snapshot RUNNING.",
            counts,
            "rows in PostgreSQL;",
            sum(counts),
            "Kafka events in Bronze.",
        )
        assert step("bronze")["changed"] is False and step("bronze")["changed"] is False
        assert get("/tables")["bronze/cdc"]["rows"] == sum(counts)
        print("Two idle Bronze runs: unchanged row count.")
        aid = "C-" + str(uuid.uuid4().int % 10**12)
        db.execute(
            "INSERT INTO crm.accounts VALUES (%s,'Kiểm thử CDC','Hà Nội','sme','active',90000000,now())",
            (aid,),
        )
        sync()
        created = publish()
        assert get("/facts/" + aid)["credit_vnd"] == 90000000
        db.execute("UPDATE crm.accounts SET credit_vnd=101000000 WHERE id=%s", (aid,))
        sync()
        updated = publish()
        assert get("/facts/" + aid)["credit_vnd"] == 101000000 and updated > created
        db.execute("UPDATE crm.accounts SET credit_vnd=401000000 WHERE id=%s", (aid,))
        sync()
        step("silver")
        assert step("contract", 422)["detail"]["failed"]["segment_cap"] == 1
        assert (
            get("/publication")["gold_version"] == updated
            and get("/facts/" + aid)["credit_vnd"] == 101000000
        )
        db.execute("UPDATE crm.accounts SET credit_vnd=102000000 WHERE id=%s", (aid,))
        sync()
        repaired = publish()
        assert repaired > updated
        db.execute("DELETE FROM crm.accounts WHERE id=%s", (aid,))
        sync()
        deleted = publish()
        assert (
            requests.get(url + "/facts/" + aid, headers=headers, timeout=10).status_code
            == 404
        )
        assert db.execute(
            "SELECT count(*) FROM serving.account_features WHERE id=%s", (aid,)
        ).fetchone() == (0,)
        assert any(
            e["eventType"] == "FAIL" for e in get("/lineage/events?limit=150")["events"]
        )
        print(
            "Gold versions (initial, insert, update, repair, delete):",
            initial,
            created,
            updated,
            repaired,
            deleted,
        )
        print(
            "Over-cap event: HTTP 422; previous facts and published version retained; failed lineage found."
        )
    print("Verified at", datetime.now(UTC).isoformat())


if __name__ == "__main__":
    verify()
