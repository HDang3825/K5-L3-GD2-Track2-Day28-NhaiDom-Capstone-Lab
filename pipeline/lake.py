import json
import os
from datetime import UTC, datetime

import boto3
import pyarrow as pa
from botocore.exceptions import ClientError
from deltalake import DeltaTable, write_deltalake
from deltalake.exceptions import TableNotFoundError


def now():
    return datetime.now(UTC).isoformat()


class Lake:
    def __init__(self):
        self.bucket = os.getenv("LAKE_BUCKET", "lake")
        endpoint = os.getenv("AWS_ENDPOINT_URL", "http://minio:9000")
        self.s3 = boto3.client("s3", endpoint_url=endpoint)
        self.options = {
            key: os.environ[key]
            for key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")
        }
        self.options.update(
            AWS_ENDPOINT_URL=endpoint,
            AWS_REGION=os.getenv("AWS_DEFAULT_REGION", "us-east-1"),
            AWS_ALLOW_HTTP="true",
            AWS_S3_ALLOW_UNSAFE_RENAME="true",
        )

    def read_json(self, key, default=None):
        try:
            body = self.s3.get_object(Bucket=self.bucket, Key=key)["Body"]
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "NoSuchKey":
                return default
            raise
        return json.loads(body.read())

    def put(self, key, value):
        self.s3.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=json.dumps(value, ensure_ascii=False).encode(),
        )

    def keys(self, prefix):
        pages = self.s3.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=prefix
        )
        return (entry["Key"] for page in pages for entry in page.get("Contents", []))

    def uri(self, name):
        return f"s3://{self.bucket}/{name}"

    def table(self, name, version=None):
        return DeltaTable(self.uri(name), version=version, storage_options=self.options)

    def version(self, name):
        try:
            return self.table(name).version()
        except TableNotFoundError:
            return -1

    def read(self, name, version=None):
        return self.table(name, version).to_pyarrow_table()

    def write(self, name, data, mode="overwrite"):
        # The API owns the only Delta writer. Skip identical materializations on retry.
        if (
            mode == "overwrite"
            and self.version(name) >= 0
            and self.read(name).equals(data)
        ):
            return self.version(name)
        write_deltalake(self.uri(name), data, mode=mode, storage_options=self.options)
        return self.version(name)


SOURCE = {
    "accounts": "vin.crm.accounts",
    "orders": "vin.erp.orders",
    "credit_requests": "vin.erp.credit_requests",
}
FIELDS = {
    "accounts": "id display_name region segment status credit_vnd updated_at",
    "orders": "id account_id amount_vnd status updated_at",
    "credit_requests": "id account_id requested_vnd reason status idempotency_key updated_at",
    "documents": "id title category min_role content",
}


def schema(name):
    return pa.schema(
        [
            (key, pa.int64() if key.endswith("_vnd") else pa.string())
            for key in FIELDS[name].split()
        ]
    )
