import os

import requests


def main():
    url = os.getenv("CONNECT_URL", "http://connect:8083")
    config = {
        "connector.class": "io.debezium.connector.postgresql.PostgresConnector",
        "database.hostname": os.getenv("PGHOST", "postgres"),
        "database.port": os.getenv("PGPORT", "5432"),
        "database.user": "cdc",
        "database.password": os.environ["CDC_PASSWORD"],
        "database.dbname": "capstone",
        "plugin.name": "pgoutput",
        "topic.prefix": "vin",
        "publication.name": "day28_publication",
        "publication.autocreate.mode": "disabled",
        "slot.name": "day28_cdc",
        "snapshot.mode": "initial",
        "table.include.list": "crm.accounts,erp.orders,erp.credit_requests",
        "key.converter": "org.apache.kafka.connect.json.JsonConverter",
        "value.converter": "org.apache.kafka.connect.json.JsonConverter",
        "key.converter.schemas.enable": "false",
        "value.converter.schemas.enable": "false",
    }
    requests.put(
        f"{url}/connectors/day28-cdc/config", json=config, timeout=60
    ).raise_for_status()


if __name__ == "__main__":
    main()
