from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from auto_aws_sso import cli

if TYPE_CHECKING:
    from pathlib import Path

CONFIG = """
[profile modern]
region = eu-central-1
sso_session = corp
sso_account_id = 111111111111
sso_role_name = Dev

[profile legacy]
sso_start_url = https://legacy.awsapps.com/start
sso_region = us-east-1
sso_account_id = 222222222222
sso_role_name = Dev

[profile plain]
region = us-east-1

[profile percent]
sso_session = corp
note = 100% literal

[sso-session corp]
sso_start_url = https://corp.awsapps.com/start
sso_region = ap-southeast-1
"""


@pytest.fixture
def aws_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config = tmp_path / "config"
    config.write_text(CONFIG)
    cache = tmp_path / "sso" / "cache"
    cache.mkdir(parents=True)
    monkeypatch.setattr(cli, "AWS_CONFIG_PATH", str(config))
    monkeypatch.setattr(cli, "AWS_SSO_CACHE_PATH", str(cache))
    return tmp_path
