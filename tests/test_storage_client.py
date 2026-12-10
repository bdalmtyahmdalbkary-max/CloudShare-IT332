"""Storage-port behaviour that does not need AWS: client wiring, listing, validation.

The real-object path (PUT → head_object → list) is proven separately against an
S3-compatible endpoint by ``scripts/verify_storage.py``; these tests pin the
configuration and sorting logic that the demo depends on.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from app.services.s3_service import (
    REASON_BUCKET_MISSING,
    S3Service,
    StorageUnavailable,
    build_client,
)
from tests.conftest import make_config


def _fake_client(objects=None, error=None):
    client = MagicMock()

    def list_objects_v2(**kwargs):
        if error:
            raise error
        return {"Contents": objects or []}

    client.list_objects_v2.side_effect = list_objects_v2
    client.generate_presigned_url.return_value = "https://example.invalid/object"
    return client


def test_custom_endpoint_is_used_with_path_addressing():
    config = make_config(S3_ENDPOINT_URL="http://127.0.0.1:9000")
    client = build_client(config)

    assert client.meta.endpoint_url == "http://127.0.0.1:9000"
    assert client.meta.config.s3["addressing_style"] == "path"


def test_no_endpoint_means_real_aws():
    config = make_config(S3_ENDPOINT_URL="")
    client = build_client(config)

    assert "amazonaws.com" in client.meta.endpoint_url


def test_malformed_endpoint_is_a_config_problem():
    config = make_config(S3_ENDPOINT_URL="127.0.0.1:9000")
    problems = config.validate()
    assert any("S3_ENDPOINT_URL" in problem for problem in problems)


def test_valid_endpoint_is_not_a_config_problem():
    config = make_config(S3_ENDPOINT_URL="https://s3.lab.internal")
    assert not [p for p in config.validate() if "S3_ENDPOINT_URL" in p]


def test_list_objects_sorts_newest_first_and_presigns():
    now = datetime.now(timezone.utc)
    client = _fake_client(
        objects=[
            {"Key": "uploads/old.txt", "Size": 10, "ETag": '"a"', "LastModified": now - timedelta(hours=2)},
            {"Key": "uploads/new.txt", "Size": 20, "ETag": '"b"', "LastModified": now},
        ]
    )
    service = S3Service(make_config(), client=client)

    objects = service.list_objects(limit=10)

    assert [item["key"] for item in objects] == ["uploads/new.txt", "uploads/old.txt"]
    assert objects[0]["size_bytes"] == 20
    assert objects[0]["etag"] == "b"
    assert objects[0]["download_url"] == "https://example.invalid/object"


def test_list_objects_uses_the_application_prefix():
    client = _fake_client(objects=[])
    service = S3Service(make_config(S3_PREFIX="incoming/"), client=client)

    service.list_objects()

    _, kwargs = client.list_objects_v2.call_args
    assert kwargs["Prefix"] == "incoming/"
    assert kwargs["Bucket"] == "cloudshare-bucket"


def test_list_objects_maps_storage_failure():
    from botocore.exceptions import EndpointConnectionError

    error = EndpointConnectionError(endpoint_url="http://127.0.0.1:9000")
    service = S3Service(make_config(), client=_fake_client(error=error))

    with pytest.raises(StorageUnavailable) as raised:
        service.list_objects()
    assert raised.value.reason == "connectivity"


def test_list_objects_refuses_an_unconfigured_bucket():
    service = S3Service(make_config(S3_BUCKET=""), client=_fake_client())

    with pytest.raises(StorageUnavailable) as raised:
        service.list_objects()
    assert raised.value.reason == REASON_BUCKET_MISSING


def test_missing_presign_does_not_hide_a_listed_object():
    """A stored object must still be listed when only the link fails."""
    client = _fake_client(
        objects=[
            {
                "Key": "uploads/x.txt",
                "Size": 1,
                "ETag": '"c"',
                "LastModified": datetime.now(timezone.utc),
            }
        ]
    )
    client.generate_presigned_url.side_effect = RuntimeError("cannot sign")
    service = S3Service(make_config(), client=client)

    objects = service.list_objects()

    assert objects[0]["key"] == "uploads/x.txt"
    assert objects[0]["download_url"] is None


def test_health_reports_custom_endpoint_without_sts():
    client = MagicMock()
    service = S3Service(make_config(S3_ENDPOINT_URL="http://127.0.0.1:9000"), client=client)

    health = service.health()

    assert health["connected"] is True
    assert health["endpoint"] == "http://127.0.0.1:9000"
    assert health["credential_source"] == "custom-endpoint"


def test_health_reports_missing_bucket():
    service = S3Service(make_config(S3_BUCKET=""), client=MagicMock())
    health = service.health()

    assert health["connected"] is False
    assert health["reason"] == REASON_BUCKET_MISSING