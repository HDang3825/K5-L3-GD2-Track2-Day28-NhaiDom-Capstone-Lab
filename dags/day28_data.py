import os
from datetime import UTC, datetime, timedelta

import requests
from airflow import DAG
from airflow.exceptions import AirflowFailException
from airflow.operators.python import PythonOperator, ShortCircuitOperator


def step(name, run_id):
    url = os.getenv("PIPELINE_URL", "http://pipeline:8000")
    res = requests.post(
        f"{url}/steps/{name}",
        json={"airflow_run_id": run_id},
        headers={"Authorization": "Bearer " + os.environ["PIPELINE_TOKEN"]},
        timeout=300,
    )
    if res.status_code == 422:
        raise AirflowFailException(res.text)
    res.raise_for_status()
    return res.json()["changed"]


def make_dag(name, interval, tasks):
    with DAG(
        name,
        start_date=datetime(2025, 1, 1, tzinfo=UTC),
        schedule=interval,
        catchup=False,
        max_active_runs=1,
        default_args={"retries": 2, "retry_delay": timedelta(seconds=10)},
    ) as dag:
        previous = None
        for task_id, action in tasks:
            operator = ShortCircuitOperator if previous is None else PythonOperator
            task = operator(
                task_id=task_id,
                python_callable=step,
                op_kwargs={"name": action, "run_id": "{{ run_id }}"},
            )
            if previous is not None:
                previous >> task
            previous = task
    return dag


cdc = make_dag(
    "day28_cdc",
    "* * * * *",
    [
        ("cdc_to_bronze", "bronze"),
        ("bronze_to_silver", "silver"),
        ("contract_check", "contract"),
        ("silver_to_gold", "gold"),
        ("publish", "publish"),
    ],
)
documents = make_dag(
    "day28_documents",
    "*/10 * * * *",
    [
        (name, name)
        for name in ("docs_bronze", "docs_silver", "docs_contract", "docs_embed")
    ],
)
