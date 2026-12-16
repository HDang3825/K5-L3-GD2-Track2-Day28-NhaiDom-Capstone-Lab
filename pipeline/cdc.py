import json
import os
import re
import time
from collections import defaultdict

import pyarrow as pa
from confluent_kafka import Consumer, KafkaError, KafkaException, TopicPartition
from prometheus_client import Counter

from .lake import SOURCE

EVENT_SCHEMA = pa.schema(
    [
        ("topic", pa.string()),
        ("partition_id", pa.int32()),
        ("offset_id", pa.int64()),
        ("key_id", pa.string()),
        ("op", pa.string()),
        ("after_json", pa.string()),
        ("source_ms", pa.int64()),
    ]
)
PREFIXES = dict(zip(SOURCE.values(), ("C", "O", "R")))
rejected = Counter(
    "day28_pipeline_invalid_envelopes_total", "Kafka records quarantined", ["topic"]
)


def decode(msg):
    if msg.value() is None:
        return None
    key = json.loads(msg.key())["id"]
    payload = json.loads(msg.value())
    op = payload["op"]
    if op not in ("r", "c", "u", "d") or not re.fullmatch(
        PREFIXES[msg.topic()] + r"-[0-9]+", key
    ):
        raise ValueError("invalid key or operation")
    after = payload.get("after")
    if op != "d" and (not isinstance(after, dict) or after.get("id") != key):
        raise ValueError("key differs from row")
    return {
        "topic": msg.topic(),
        "partition_id": msg.partition(),
        "offset_id": msg.offset(),
        "key_id": key,
        "op": op,
        "after_json": json.dumps(after),
        "source_ms": payload["source"]["ts_ms"],
    }


def bronze(lake):
    name = "bronze/cdc"
    offsets = defaultdict(int)
    if lake.version(name) >= 0:
        for row in (
            lake.read(name).select(["topic", "partition_id", "offset_id"]).to_pylist()
        ):
            key = row["topic"], row["partition_id"]
            offsets[key] = max(offsets[key], row["offset_id"] + 1)
    cursors = lake.read_json("cursors/kafka.json", {})
    client = Consumer(
        {
            "bootstrap.servers": os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092"),
            "group.id": "day28-lake",
            "enable.auto.commit": False,
            "auto.offset.reset": "error",
        }
    )
    rows = []
    try:
        assignment = []
        ends = {}
        for topic in SOURCE.values():
            metadata = client.list_topics(topic, timeout=10).topics[topic]
            if metadata.error:
                raise KafkaException(metadata.error)
            for part in metadata.partitions:
                low, high = client.get_watermark_offsets(
                    TopicPartition(topic, part), timeout=10
                )
                start = max(offsets[topic, part], cursors.get(f"{topic}/{part}", 0))
                if start < low:
                    raise RuntimeError(f"Kafka retention gap for {topic}/{part}")
                if start < high:
                    assignment.append(TopicPartition(topic, part, start))
                    ends[topic, part] = high
        if assignment:
            client.assign(assignment)
        deadline = time.monotonic() + 45
        while ends and len(rows) < 20000:
            if time.monotonic() > deadline:
                raise TimeoutError("Kafka batch timed out")
            msg = client.poll(1)
            if msg is None:
                continue
            if msg.error():
                if msg.error().code() == KafkaError._PARTITION_EOF:
                    continue
                raise KafkaException(msg.error())
            key = msg.topic(), msg.partition()
            if key not in ends:
                continue
            cursor = f"{key[0]}/{key[1]}"
            try:
                row = decode(msg)
                if row:
                    rows.append(row)
            except (TypeError, KeyError, ValueError) as exc:
                lake.put(
                    f"quarantine/kafka/{cursor}/{msg.offset()}.json",
                    {"error": str(exc), "offset": msg.offset()},
                )
                rejected.labels(msg.topic()).inc()
            cursors[cursor] = msg.offset() + 1
            if cursors[cursor] >= ends[key]:
                del ends[key]
    finally:
        client.close()
    if rows:
        lake.write(name, pa.Table.from_pylist(rows, schema=EVENT_SCHEMA), "append")
    lake.put("cursors/kafka.json", cursors)
    manifest = lake.read_json("manifests/latest.json", {})
    return {
        "rows": len(rows),
        "changed": lake.version(name) > manifest.get("bronze_version", -1),
    }
