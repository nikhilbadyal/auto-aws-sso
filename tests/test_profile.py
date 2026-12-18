from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

import pytest

from auto_aws_sso import cli
from auto_aws_sso.exception import AWSConfigNotFoundError, SectionNotFoundError

if TYPE_CHECKING:
    from pathlib import Path


def test_session_read_from_profile(aws_home: Path) -> None:
    opts = cli._get_aws_profile("modern")
    assert opts["sso_session"] == "corp"
    assert opts["sso_start_url"] == "https://corp.awsapps.com/start"
    assert opts["sso_region"] == "ap-southeast-1"
    assert opts["region"] == "eu-central-1"  # profile values win over session values


def test_explicit_session_overrides(aws_home: Path) -> None:
    with pytest.raises(SectionNotFoundError, match="Session `other` not found"):
        cli._get_aws_profile("modern", "other")


def test_legacy_profile_needs_no_session(aws_home: Path) -> None:
    opts = cli._get_aws_profile("legacy")
    assert opts["sso_start_url"] == "https://legacy.awsapps.com/start"
    assert "sso_session" not in opts


def test_percent_sign_in_config_is_literal(aws_home: Path) -> None:
    assert cli._get_aws_profile("percent")["note"] == "100% literal"


@pytest.mark.parametrize(
    ("profile", "message"),
    [("missing", "Profile `missing` not found"), ("plain", "not an SSO profile")],
)
def test_bad_profiles(aws_home: Path, profile: str, message: str) -> None:
    with pytest.raises(SectionNotFoundError, match=message):
        cli._get_aws_profile(profile)


def test_missing_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "AWS_CONFIG_PATH", str(tmp_path / "nope"))
    with pytest.raises(AWSConfigNotFoundError):
        cli._get_aws_profile("modern")


def test_cache_file_naming(aws_home: Path) -> None:
    modern = cli._sso_cache_file(cli._get_aws_profile("modern"))
    legacy = cli._sso_cache_file(cli._get_aws_profile("legacy"))
    assert modern.name == hashlib.sha1(b"corp").hexdigest() + ".json"  # noqa: S324
    assert legacy.name == hashlib.sha1(b"https://legacy.awsapps.com/start").hexdigest() + ".json"  # noqa: S324


def _write_token(aws_home: Path, expires_in: timedelta) -> Path:
    path = aws_home / "sso" / "cache" / (hashlib.sha1(b"corp").hexdigest() + ".json")  # noqa: S324
    expires = (datetime.now(timezone.utc) + expires_in).strftime("%Y-%m-%dT%H:%M:%SZ")
    path.write_text(json.dumps({"expiresAt": expires}))
    return path


def test_valid_token_is_not_expired(aws_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write_token(aws_home, timedelta(minutes=30))
    monkeypatch.setattr(cli, "_credentials_work", lambda _: pytest.fail("must not call AWS"))
    assert cli.is_sso_expired("modern", cli._get_aws_profile("modern")) is False


def test_missing_token_is_expired(aws_home: Path) -> None:
    assert cli.is_sso_expired("modern", cli._get_aws_profile("modern")) is True


@pytest.mark.parametrize(("credentials_work", "expired"), [(True, False), (False, True)])
def test_expired_token_tries_silent_refresh(
    aws_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    credentials_work: bool,  # noqa: FBT001
    expired: bool,  # noqa: FBT001
) -> None:
    _write_token(aws_home, timedelta(minutes=-5))
    monkeypatch.setattr(cli, "_credentials_work", lambda _: credentials_work)
    assert cli.is_sso_expired("modern", cli._get_aws_profile("modern")) is expired


def test_corrupt_token_is_expired(aws_home: Path) -> None:
    _write_token(aws_home, timedelta(minutes=30)).write_text("{not json")
    assert cli.is_sso_expired("modern", cli._get_aws_profile("modern")) is True
