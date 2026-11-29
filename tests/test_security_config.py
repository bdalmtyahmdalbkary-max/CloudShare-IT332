"""Configuration and secret hygiene.

These tests pin the rules that decide whether a deployment is allowed to start.
They are the guard against shipping the documented placeholder token, which
would make every /internal/* endpoint callable inside the Docker network.
"""

import pytest

from app.config import MIN_TOKEN_LENGTH, Config

from conftest import make_config


def _production(**overrides):
    """A production config that is otherwise fully valid."""
    base = {
        "ENVIRONMENT": "production",
        "S3_BUCKET": "cloudshare-bucket",
        "PEERS": ["node2"],
        "PEER_PRIORITIES": {"node2": 20},
        "INTERNAL_TOKEN": "a" * 40,
    }
    base.update(overrides)
    return make_config(**base)


def test_valid_production_config_has_no_problems():
    assert _production().validate() == []


@pytest.mark.parametrize(
    "token",
    ["", "change-me", "change-me-to-a-long-random-string", "secret", "changeme"],
)
def test_placeholder_token_is_rejected_in_production(token):
    problems = _production(INTERNAL_TOKEN=token).validate()
    assert any("INTERNAL_TOKEN" in problem for problem in problems), problems


def test_short_token_is_rejected_in_production():
    problems = _production(INTERNAL_TOKEN="a" * (MIN_TOKEN_LENGTH - 1)).validate()
    assert any("INTERNAL_TOKEN" in problem for problem in problems)


def test_weak_token_is_allowed_in_development():
    """Local runs and the suite use short tokens on a loopback interface."""
    config = make_config(ENVIRONMENT="development", INTERNAL_TOKEN="test-token")
    assert not any("INTERNAL_TOKEN" in problem for problem in config.validate())


def test_token_is_not_treated_as_weak_boundary():
    assert _production(INTERNAL_TOKEN="b" * MIN_TOKEN_LENGTH).token_is_weak() is False


@pytest.mark.parametrize(
    "bucket",
    ["", "CloudShare-Bucket", "cloudshare_bucket", "192.168.1.10", "ab"],
)
def test_unusable_bucket_name_is_reported(bucket):
    problems = _production(S3_BUCKET=bucket).validate()
    assert any("S3_BUCKET" in problem for problem in problems), problems


def test_peers_without_priorities_are_reported():
    problems = _production(PEER_PRIORITIES={}).validate()
    assert any("PEER_PRIORITIES" in problem for problem in problems)


def test_peer_missing_from_priorities_is_reported():
    problems = _production(PEER_PRIORITIES={"node3": 30}).validate()
    assert any("node2" in problem for problem in problems)


def test_production_app_refuses_to_start_when_config_is_invalid():
    """create_app must raise, not boot a node that would expose internal routes."""
    from app import create_app

    with pytest.raises(RuntimeError) as exc:
        create_app(_production(INTERNAL_TOKEN="change-me-to-a-long-random-string"))
    assert "Refusing to start in production" in str(exc.value)


def test_development_app_still_starts_with_warnings(s3_stub):
    from app import create_app

    application = create_app(make_config(ENVIRONMENT="development", INTERNAL_TOKEN="test-token"))
    assert application.config["CONFIG_PROBLEMS"] == []


def test_no_credential_material_in_source():
    """A regression guard for the "no access keys in code" requirement.

    Scans only shipping source (app, scripts, wsgi) — the test files themselves
    contain the marker strings on purpose, so they are excluded. The markers are
    assembled at runtime for the same reason.
    """
    from pathlib import Path

    access_key_marker = "AK" + "IA"
    secret_marker = "aws_secret" + "_access_key"

    root = Path(__file__).resolve().parents[1]
    targets = [root / "app", root / "scripts", root / "wsgi.py"]

    offenders = []
    for target in targets:
        paths = [target] if target.is_file() else list(target.rglob("*.py"))
        for path in paths:
            if "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            if access_key_marker in text or secret_marker in text:
                offenders.append(str(path.relative_to(root)))
    assert offenders == [], f"credential material found in {offenders}"