from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from threading import Barrier, Lock

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from backend.cdn import CdnDeferred, CdnFailure, DeliveryUnknown
from backend.qiniu_s3 import QiniuS3Adapter


def s3_error(code):
    return ClientError(
        {"Error": {"Code": str(code)}, "ResponseMetadata": {"HTTPStatusCode": code}},
        "MemoryS3",
    )


class MemoryS3:
    def __init__(self, synchronize_claim=False):
        self.objects = {}
        self.lock = Lock()
        self.claim = Barrier(2, timeout=5) if synchronize_claim else None
        self.image_writes = 0
        self.lose_image_response = False

    def head_object(self, *, Bucket, Key):
        with self.lock:
            obj = self.objects.get((Bucket, Key))
        if obj is not None:
            return obj
        if self.claim is not None and "/_index/" in Key:
            self.claim.wait()
        raise s3_error(404)

    def put_object(self, *, Bucket, Key, Body, ContentType, Metadata, IfNoneMatch=None):
        with self.lock:
            if IfNoneMatch == "*" and (Bucket, Key) in self.objects:
                raise s3_error(412)
            self.objects[(Bucket, Key)] = {
                "ContentLength": len(Body),
                "ContentType": ContentType,
                "Metadata": Metadata,
            }
            if ContentType == "image/webp":
                self.image_writes += 1
                if self.lose_image_response:
                    raise EndpointConnectionError(endpoint_url="https://example.invalid")


def adapter(client, *, writer=False, conditional_writes=False):
    return QiniuS3Adapter(
        {
            "bucket": "yixu",
            "prefix": "image",
            "cdn_base_url": "https://media.example.com",
            "writer": writer,
            "conditional_writes": conditional_writes,
        },
        client=client,
    )


def asset(asset_id, payload, file="assets/products/look-248/example.webp"):
    return {
        "asset_id": asset_id,
        "file": file,
        "sha256": sha256(payload).hexdigest(),
        "bytes": len(payload),
    }


def test_concurrent_environments_use_one_immutable_semantic_key():
    client = MemoryS3(synchronize_claim=True)
    first = adapter(client, writer=True, conditional_writes=True)
    second = adapter(client, writer=True, conditional_writes=True)
    payload = b"shared content"
    record = asset("product-blazer-front", payload)
    alias = asset("product-blazer-detail", payload)
    with ThreadPoolExecutor(max_workers=2) as executor:
        left = executor.submit(first.upload, record, payload)
        right = executor.submit(second.upload, alias, payload)
        selected = left.result()
        assert selected == right.result()

    assert selected.remote_id.startswith("image/products/product-blazer-")
    assert record["sha256"] not in selected.remote_id
    assert selected.url == f"https://media.example.com/{selected.remote_id}"
    assert client.image_writes == 1
    assert len(client.objects) == 2
    assert client.objects[("yixu", selected.remote_id)]["Metadata"] == {"sha256": record["sha256"]}


def test_read_only_environment_waits_and_reuses_shared_image():
    client = MemoryS3()
    reader = adapter(client)
    writer = adapter(client, writer=True)
    payload = b"first image"
    record = asset("look-248", payload, "images-v2/look-248.webp")
    with pytest.raises(CdnDeferred):
        reader.upload(record, payload)
    assert client.objects == {}

    selected = writer.upload(record, payload)
    assert reader.upload(record, payload) == selected
    assert reader.lookup(record) == selected
    assert selected.remote_id.startswith("image/looks/look-248--r")
    assert client.image_writes == 1

    revised = b"revised image"
    revised_asset = asset(record["asset_id"], revised, record["file"])
    replacement = writer.upload(revised_asset, revised)
    assert replacement.remote_id != selected.remote_id
    assert reader.lookup(record) == selected
    assert client.image_writes == 2


def test_s3_head_recovers_a_lost_reply_and_rejects_conflicting_metadata():
    client = MemoryS3()
    writer = adapter(client, writer=True)
    client.lose_image_response = True
    payload = b"photo"
    record = asset("product-246-photo", payload)
    with pytest.raises(DeliveryUnknown):
        writer.upload(record, payload)

    selected = writer.lookup(record)
    assert selected is not None
    assert writer.upload(record, payload) == selected
    assert client.image_writes == 1

    client.objects[("yixu", selected.remote_id)]["Metadata"] = {"sha256": "incorrect"}
    with pytest.raises(CdnFailure):
        writer.upload(record, payload)
    assert client.image_writes == 1


@pytest.mark.parametrize(
    "error", [None, s3_error(403), EndpointConnectionError(endpoint_url="https://example.invalid")]
)
def test_bucket_probe_uses_only_head_bucket_and_redacts_errors(error):
    class ProbeClient:
        def head_bucket(self, *, Bucket):
            assert Bucket == "yixu"
            if error:
                raise error

    assert adapter(ProbeClient()).probe_bucket() is (error is None)
