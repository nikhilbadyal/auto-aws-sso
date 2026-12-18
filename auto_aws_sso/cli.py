from __future__ import annotations

import hashlib
import http.client as httplib
import json
import logging
import re
import subprocess
import sys
from configparser import ConfigParser, NoOptionError, NoSectionError
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import click
from dateutil.parser import parse
from dateutil.tz import UTC, tzlocal

from auto_aws_sso.authorize_sso import authorize_sso
from auto_aws_sso.constant import default_profile
from auto_aws_sso.exception import AWSConfigNotFoundError, SectionNotFoundError

if TYPE_CHECKING:
    from collections.abc import Callable

    from mypy_extensions import NamedArg

AWS_CONFIG_PATH = f"{Path.home()}/.aws/config"
AWS_SSO_CACHE_PATH = f"{Path.home()}/.aws/sso/cache"
logger = logging.getLogger(__name__)


def _load_json(path: str) -> dict[str, Any]:
    try:
        with Path(path).open() as f:
            return dict(json.load(f))
    except (OSError, json.JSONDecodeError):
        msg = f"Failed to load JSON from {path}"
        logger.exception(msg)
        return {}


def _read_config(path: str) -> ConfigParser:
    config = ConfigParser()
    config.read(path)
    return config


def _add_prefix(name: str) -> str:
    return f"profile {name}" if name != "default" else "default"


def _get_aws_profile(profile_name: str, session: str) -> dict[str, str]:
    if not Path(AWS_CONFIG_PATH).exists():
        raise AWSConfigNotFoundError
    config = _read_config(AWS_CONFIG_PATH)
    profile_to_refresh = _add_prefix(profile_name)
    try:
        sso_start_url = config.get(profile_to_refresh, "sso_start_url")
    except (NoSectionError, NoOptionError):
        try:
            sso_start_url = config.get(f"sso-session {session}", "sso_start_url")
        except NoSectionError as e:
            msg = f"Session `{session}` not found to extract sso_start_url in `{AWS_CONFIG_PATH}`."
            raise SectionNotFoundError(msg) from e

    try:
        config.set(profile_to_refresh, "sso_start_url", sso_start_url)
        profile_opts = config.items(profile_to_refresh)
    except NoSectionError as e:
        msg = f"Profile `{profile_to_refresh}` not found in `{AWS_CONFIG_PATH}`."
        raise SectionNotFoundError(msg) from e
    return dict(profile_opts)


def is_sso_expired(profile: dict[str, str]) -> bool:
    try:
        cache = hashlib.sha1(profile["sso_session"].encode("utf-8")).hexdigest()  # noqa: S324
    except KeyError:
        cache = hashlib.sha1(profile["sso_start_url"].encode("utf-8")).hexdigest()  # noqa: S324

    sso_cache_file = f"{AWS_SSO_CACHE_PATH}/{cache}.json"
    expired = True
    try:

        if not Path(sso_cache_file).is_file():
            print("Current cached SSO login is invalid/missing.")
        else:
            data = _load_json(sso_cache_file)
            now = datetime.now().astimezone(UTC)
            expires_at = parse(data["expiresAt"]).astimezone(UTC)

            if now < expires_at:
                expired = False

            print(
                f"Found credentials valid till {expires_at.astimezone(tzlocal()).strftime('%Y-%m-%d %I:%M:%S %p %Z')}",
            )
    except Exception:
        return expired
    else:
        return expired


def have_internet() -> bool:
    conn = httplib.HTTPSConnection("8.8.8.8", timeout=5)
    try:
        conn.request("HEAD", "/")

    except Exception:
        return False
    else:
        return True
    finally:
        conn.close()


USER_CODE_PATTERN = re.compile(r"^[A-Z0-9]{4}-[A-Z0-9]{4}$")


def _is_pkce_url(url: str) -> bool:
    return "code_challenge=" in url or "response_type=code" in url


def _is_classic_device_url(url: str) -> bool:
    return "/device" in url or "device.sso." in url


def _read_login_url(process: subprocess.Popen[str]) -> str | None:
    """Read `aws sso login` output until it prints the URL to open.

    The PKCE flow prints a single authorize URL. The device-code flow prints a URL, then the user code, then a URL
    that autofills the code, which is the one we want.
    """
    if process.stdout is None:
        msg = "No stdout available."
        raise ValueError(msg)
    first_url: str | None = None
    code_seen = False
    for line in process.stdout:
        text = line.strip()
        url_match = re.search(r"https://\S+", text)
        if url_match:
            url = url_match.group(0)
            if code_seen or _is_pkce_url(url) or "user_code=" in url:
                return url
            first_url = first_url or url
        elif first_url and USER_CODE_PATTERN.match(text):
            code_seen = True
            if _is_classic_device_url(first_url):
                separator = "&" if "?" in first_url else "?"
                return f"{first_url}{separator}user_code={text}"
    return first_url


def run_aws_sso_login(
    callback: Callable[[str, NamedArg(bool, "headless")], bool],
    profile_to_refresh: str,
    *,
    headless: bool,
) -> bool:
    print(f"Refreshing {profile_to_refresh}")
    with subprocess.Popen(  # noqa: S603
        ["aws", "sso", "login", "--no-browser", "--profile", profile_to_refresh],  # noqa: S607
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as process:
        url = _read_login_url(process)
        if url is None:
            print("Could not find a login URL in `aws sso login` output.")
        else:
            print(f"URL: {url}")
            # noinspection PyArgumentList
            if not callback(url, headless=headless):
                process.terminate()

        stdout, stderr = process.communicate()
        if stdout.strip():
            print(stdout.strip())
        if stderr.strip():
            print(f"Error: {stderr.strip()}")
        return process.returncode == 0


@click.command(context_settings={"show_default": True})
@click.option(
    "--no-headless",
    "-nh",
    is_flag=True,
    default=False,
    help="Run in non-headless mode.",
)
@click.option(
    "--profile",
    "-p",
    default=default_profile,
    help="Profile to use.",
)
@click.option(
    "--force",
    "-f",
    is_flag=True,
    default=False,
    help="Force refresh even if credentials are valid.",
)
@click.option(
    "--session",
    "-s",
    required=True,
    help="Session to use.",
)
def cli(no_headless: bool, profile: str, force: bool, session: str) -> None:  # noqa: FBT001
    """A tool to automate AWS SSO login."""
    try:
        profile_opts = _get_aws_profile(profile, session)
        if have_internet():
            if force or is_sso_expired(profile_opts):
                if force:
                    print("Forcing Refresh.")
                else:
                    print("SSO Expired.")
                # noinspection PyTypeChecker
                if run_aws_sso_login(authorize_sso, headless=(not no_headless), profile_to_refresh=profile):
                    print("SSO login completed.")
                else:
                    print("SSO login failed.")
                    sys.exit(1)
            else:
                print("SSO not expired.")
        else:
            print("Internet not available.")
    except AWSConfigNotFoundError:
        print(f"AWS Config file not found in `{AWS_CONFIG_PATH}`.")
        sys.exit(-1)
    except SectionNotFoundError as e:
        print(e)
        sys.exit(-1)
    except BrokenPipeError:
        logger.warning("Broken pipe error encountered; exiting gracefully.")
        sys.exit(0)


if __name__ == "__main__":
    cli()
