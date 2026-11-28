"""Write immutable public WebP objects to the shared Qiniu S3 namespace."""

import re
from pathlib import PurePosixPath
from typing import ClassVar
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from .cdn import CdnDeferred, CdnFailure, DeliveryUnknown, HttpUploadAdapter, UploadResult

MISSING_OBJECT = {"404", "NotFound", "NoSuchKey"}
CONDITIONAL_CONFLICT = {"409", "412", "ConditionalRequestConflict", "PreconditionFailed"}


class QiniuS3Adapter(HttpUploadAdapter):
    capabilities: ClassVar[dict] = {
        "exact_webp": True,
        "idempotent": True,
        "lookup": True,
        "delete": False,
    }

    def __init__(self, config, client=None):
        super().__init__(config)
        self.bucket = config["bucket"]
        self.prefix = config["prefix"]
        self.client = (
            client
            if client is not None
            else boto3.client(
                "s3",
                region_name=config["region"],
                endpoint_url=config["endpoint_url"],
                aws_access_key_id=config["access_key"],
                aws_secret_access_key=config["secret_key"],
                config=Config(
                    signature_version="s3v4",
                    s3={"addressing_style": "path"},
                    connect_timeout=config["timeout_seconds"],
                    read_timeout=config["timeout_seconds"],
                    retries={"total_max_attempts": 1},
                    request_checksum_calculation="when_required",
                    response_checksum_validation="when_required",
                ),
            )
        )

    def _head(self, key):
        try:
            return self.client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in MISSING_OBJECT:
                return None
            status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status in {400, 401, 403, 404}:
                raise CdnFailure("S3 rejected the object lookup") from None
            raise DeliveryUnknown("S3 object lookup could not be confirmed") from None
        except BotoCoreError:
            raise DeliveryUnknown("S3 object lookup could not be confirmed") from None

    def probe_bucket(self):
        """Check the configured Bucket without reading or modifying objects."""
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except (BotoCoreError, ClientError):
            return False
        return True

    def _put(self, key, body, mime, metadata):
        options = {"IfNoneMatch": "*"} if self.config.get("conditional_writes", False) else {}
        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=body,
                ContentType=mime,
                Metadata=metadata,
                **options,
            )
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code")
            status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if options and code in CONDITIONAL_CONFLICT:
                # A competing writer may have won. The caller must read the winner back.
                return
            if status in {400, 401, 403, 404, 405, 413, 415, 422}:
                raise CdnFailure("S3 rejected the object write") from None
            raise DeliveryUnknown("S3 object write could not be confirmed") from None
        except BotoCoreError:
            raise DeliveryUnknown("S3 object write could not be confirmed") from None

    def _index_key(self, sha256):
        if not re.fullmatch(r"[a-f0-9]{64}", sha256):
            raise CdnFailure("Invalid public asset hash")
        return f"{self.prefix}/_index/{sha256}"

    def _canonical_key(self, index, record):
        metadata = index.get("Metadata") or {}
        key = metadata.get("object-key", "")
        pattern = (
            re.escape(self.prefix)
            + r"/(?:looks|models|products)/[A-Za-z0-9_-]{1,160}--r[0-9a-f]{32}\.webp"
        )
        if metadata.get("sha256") != record["sha256"] or not re.fullmatch(pattern, key):
            raise CdnFailure("S3 index does not point to a valid public image")
        return key

    def _new_key(self, record):
        asset_id = record["asset_id"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", asset_id):
            raise CdnFailure("Invalid public asset identity")
        file = PurePosixPath(record["file"])
        if file.is_relative_to("assets/products"):
            category = "products"
        elif file.is_relative_to("assets/model-bases"):
            category = "models"
        else:
            category = "looks"
        return f"{self.prefix}/{category}/{asset_id}--r{uuid4().hex}.webp"

    def _stored_image(self, key, record):
        obj = self._head(key)
        if obj is None:
            return None
        if (
            (obj.get("Metadata") or {}).get("sha256") != record["sha256"]
            or obj.get("ContentLength") != record["bytes"]
            or obj.get("ContentType") != "image/webp"
        ):
            raise CdnFailure("S3 image metadata does not match the public asset")
        return UploadResult(key, f"{self.config['cdn_base_url'].rstrip('/')}/{key}")

    def lookup(self, record):
        index = self._head(self._index_key(record["sha256"]))
        if index is None:
            return None
        return self._stored_image(self._canonical_key(index, record), record)

    def upload(self, record, payload):
        index_key = self._index_key(record["sha256"])
        index = self._head(index_key)
        writer = self.config.get("writer", False)
        if index is None and writer:
            # Claim the name before writing bytes so a lost response is recoverable by hash.
            self._put(
                index_key,
                b"\n",
                "application/octet-stream",
                {
                    "sha256": record["sha256"],
                    "object-key": self._new_key(record),
                },
            )
            index = self._head(index_key)
            if index is None:
                raise DeliveryUnknown("S3 image index could not be confirmed")
        if index is None:
            raise CdnDeferred("Waiting for the shared Bucket writer to upload this image")

        key = self._canonical_key(index, record)
        result = self._stored_image(key, record)
        if result is not None:
            return result
        if not writer:
            raise CdnDeferred("Waiting for the shared Bucket writer to upload this image")

        self._put(key, payload, "image/webp", {"sha256": record["sha256"]})
        result = self._stored_image(key, record)
        if result is None:
            raise DeliveryUnknown("S3 image write could not be confirmed")
        return result
