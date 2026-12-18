from __future__ import annotations

import io
import os
import sys
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from auto_aws_sso import cli
from auto_aws_sso.cli import _read_login_url

if TYPE_CHECKING:
    from pathlib import Path

PKCE = """Browser will not be automatically opened.
Please visit the following URL:

https://oidc.ap-southeast-1.amazonaws.com/authorize?response_type=code&client_id=x&code_challenge=y
"""

DEVICE_SIGNIN_AWS = """Browser will not be automatically opened.
Please visit the following URL:

https://ap-southeast-1.signin.aws/platform/authorize?request_uri=FIRST&identitystore_id=d-1

Then enter the code:

ABCD-EFGH

Alternatively, you may visit the following URL which will autofill the code upon loading:
https://ap-southeast-1.signin.aws/platform/authorize?request_uri=AUTOFILL&identitystore_id=d-1
"""

DEVICE_AWSAPPS = """Please visit the following URL:

https://abc123.awsapps.com/start/#/device

Then enter the code:

ABCD-EFGH

Alternatively, you may visit the following URL which will autofill the code upon loading:
https://abc123.awsapps.com/start/#/device?user_code=ABCD-EFGH
"""

DEVICE_NO_AUTOFILL = """Please visit:
https://device.sso.us-east-1.amazonaws.com/

Then enter the code:

WXYZ-1234
"""


def _process(output: str) -> SimpleNamespace:
    return SimpleNamespace(stdout=io.StringIO(output))


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        (PKCE, "https://oidc.ap-southeast-1.amazonaws.com/authorize?response_type=code&client_id=x&code_challenge=y"),
        (
            DEVICE_SIGNIN_AWS,
            "https://ap-southeast-1.signin.aws/platform/authorize?request_uri=AUTOFILL&identitystore_id=d-1",
        ),
        (DEVICE_AWSAPPS, "https://abc123.awsapps.com/start/#/device?user_code=ABCD-EFGH"),
        (DEVICE_NO_AUTOFILL, "https://device.sso.us-east-1.amazonaws.com/?user_code=WXYZ-1234"),
        ("Error: something went wrong\n", None),
    ],
    ids=["pkce", "device-signin-aws", "device-awsapps", "device-no-autofill", "no-url"],
)
def test_read_login_url(output: str, expected: str | None) -> None:
    assert _read_login_url(_process(output)) == expected  # type: ignore[arg-type]


def test_pkce_url_returned_without_reading_further() -> None:
    # The PKCE flow prints one URL and then blocks, so we must not wait for more output.
    stream = io.StringIO(PKCE + "this line must not be consumed\n")
    _read_login_url(SimpleNamespace(stdout=stream))  # type: ignore[arg-type]
    assert stream.readline() == "this line must not be consumed\n"



def test_aws_login_is_stopped_when_browser_step_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: an exception in the browser step used to leave `aws sso login` waiting forever."""
    fake_aws = tmp_path / "aws"
    fake_aws.write_text(
        f"#!{sys.executable}\n"
        "import time\n"
        "print('https://oidc.us-east-1.amazonaws.com/authorize?response_type=code&code_challenge=x', flush=True)\n"
        "time.sleep(600)\n",
    )
    fake_aws.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    def broken_browser(url: str, *, headless: bool) -> bool:
        msg = "chrome exploded"
        raise RuntimeError(msg)

    started = time.monotonic()
    with pytest.raises(RuntimeError, match="chrome exploded"):
        cli.run_aws_sso_login(broken_browser, "any", headless=True)
    assert time.monotonic() - started < 30
