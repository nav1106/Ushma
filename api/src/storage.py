"""
storage.py
----------
The API never talks to S3 directly; it goes through this tiny interface:

    read_text(key)    -> the file's contents as a string (raises NotFound)
    list_keys(prefix) -> sorted list of keys starting with prefix

Two implementations:
  S3Storage     what runs in AWS (DATA_BACKEND=s3, needs BUCKET_NAME)
  LocalStorage  a plain folder laid out exactly like the bucket
                (DATA_BACKEND=local, LOCAL_DATA_DIR=./local_data), so you can
                build and test the user interface on your laptop without AWS.
"""

import json
import os
from decimal import Decimal


def plain(value):
    """DynamoDB returns Decimal; JSON wants int/float."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return value


class NotFound(Exception):
    """The requested key does not exist."""


class S3Storage:
    def __init__(self, bucket: str):
        import boto3  # imported here so local development doesn't need boto3

        self.bucket = bucket
        self.client = boto3.client("s3")

    def read_text(self, key: str) -> str:
        from botocore.exceptions import ClientError

        try:
            obj = self.client.get_object(Bucket=self.bucket, Key=key)
        except ClientError as e:
            # A missing key only comes back as NoSuchKey if the caller also has
            # s3:ListBucket; without it S3 says AccessDenied. That case is NOT
            # treated as "missing" -- it propagates as a real error.
            if e.response["Error"]["Code"] in ("NoSuchKey", "404", "NotFound"):
                raise NotFound(key) from e
            raise
        return obj["Body"].read().decode("utf-8")

    def latest_scores(self, region: str, horizon: int):
        """Newest score item for one region and horizon from DynamoDB, or None.
        Needs the TABLE_NAME environment variable; without it there are no scores."""
        table_name = os.environ.get("TABLE_NAME")
        if not table_name:
            return None
        import boto3
        from boto3.dynamodb.conditions import Key

        if getattr(self, "_table", None) is None:
            self._table = boto3.resource("dynamodb").Table(table_name)
        resp = self._table.query(KeyConditionExpression=Key("pk").eq(f"{region}#h{horizon}"),
                                 ScanIndexForward=False, Limit=1)
        items = resp.get("Items", [])
        return plain(items[0]) if items else None

    def write_text(self, key: str, text: str) -> None:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=text.encode("utf-8"),
                               ContentType="application/json")

    def list_keys(self, prefix: str) -> list[str]:
        keys = []
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            keys.extend(o["Key"] for o in page.get("Contents", []))
        return sorted(keys)


class LocalStorage:
    def __init__(self, root: str):
        self.root = root

    def _path(self, key: str) -> str:
        return os.path.join(self.root, *key.split("/"))

    def read_text(self, key: str) -> str:
        path = self._path(key)
        if not os.path.isfile(path):
            raise NotFound(key)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def write_text(self, key: str, text: str) -> None:
        path = self._path(key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def latest_scores(self, region: str, horizon: int):
        """Local development: scores/{region}_h{horizon}.json, laid out like the DynamoDB item."""
        try:
            return json.loads(self.read_text(f"scores/{region}_h{horizon}.json"))
        except NotFound:
            return None

    def list_keys(self, prefix: str) -> list[str]:
        keys = []
        for folder, _, files in os.walk(self.root):
            for name in files:
                full = os.path.join(folder, name)
                key = os.path.relpath(full, self.root).replace(os.sep, "/")
                if key.startswith(prefix):
                    keys.append(key)
        return sorted(keys)


def make_storage():
    if os.environ.get("DATA_BACKEND", "s3") == "local":
        return LocalStorage(os.environ.get("LOCAL_DATA_DIR", "./local_data"))
    return S3Storage(os.environ["BUCKET_NAME"])
