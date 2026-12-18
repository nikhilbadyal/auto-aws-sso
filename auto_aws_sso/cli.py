from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import socket
import subprocess
import sys
from configparser import ConfigParser
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

import click
from dateutil.parser import parse
from dateutil.tz import UTC, tzlocal

from auto_aws_sso import schedule
from auto_aws_sso.authorize_sso import DEFAULT_HEADLESS_TIMEOUT, authorize_sso
from auto_aws_sso.constant import default_profile
from auto_aws_sso.exception import AWSConfigNotFoundError, SectionNotFoundError
from auto_aws_sso.lock import single_instance
from auto_aws_sso.notify import notify

if TYPE_CHECKING:
    from collections.abc import Callable

AWS_CONFIG_PATH = f"{Path.home()}/.aws/config"
AWS_SSO_CACHE_PATH = f"{Path.home()}/.aws/sso/cache"
STS_CHECK_TIMEOUT = 60
LOCK_PATH = Path.home() / ".cache" / "auto-aws-sso" / "run.lock"
LOCK_WAIT_SECONDS = 600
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
    config = ConfigParser(interpolation=None)
    config.read(path)
    return config


def _add_prefix(name: str) -> str:
    return f"profile {name}" if name != "default" else "default"


def _get_aws_profile(profile_name: str, session: str | None = None) -> dict[str, str]:
    """Return the profile's options, merged with its `sso-session` section if it uses one.

    The session comes from `--session` if given, else from the profile's own `sso_session` setting.
    Legacy profiles that set `sso_start_url` directly need no session.
    """
    if not Path(AWS_CONFIG_PATH).exists():
        raise AWSConfigNotFoundError
    config = _read_config(AWS_CONFIG_PATH)
    section = _add_prefix(profile_name)
    if not config.has_section(section):
        msg = f"Profile `{profile_name}` not found in `{AWS_CONFIG_PATH}`."
        raise SectionNotFoundError(msg)
    profile_opts = dict(config.items(section))

    session = session or profile_opts.get("sso_session")
    if "sso_start_url" not in profile_opts:
        if not session:
            msg = f"Profile `{profile_name}` has no `sso_session` or `sso_start_url`, so it is not an SSO profile."
            raise SectionNotFoundError(msg)
        session_section = f"sso-session {session}"
        if not config.has_section(session_section):
            msg = f"Session `{session}` not found in `{AWS_CONFIG_PATH}`."
            raise SectionNotFoundError(msg)
        session_opts = dict(config.items(session_section))
        if "sso_start_url" not in session_opts:
            msg = f"Session `{session}` has no `sso_start_url` in `{AWS_CONFIG_PATH}`."
            raise SectionNotFoundError(msg)
        profile_opts = {**session_opts, **profile_opts, "sso_session": session}
    return profile_opts


def _sso_cache_file(profile: dict[str, str]) -> Path:
    # The CLI names the token cache after the session name, or after the start URL for legacy profiles.
    key = profile.get("sso_session") or profile["sso_start_url"]
    return Path(AWS_SSO_CACHE_PATH) / f"{hashlib.sha1(key.encode('utf-8')).hexdigest()}.json"  # noqa: S324


def _token_expiry(profile: dict[str, str]) -> datetime | None:
    cache_file = _sso_cache_file(profile)
    if not cache_file.is_file():
        return None
    try:
        return parse(_load_json(str(cache_file))["expiresAt"]).astimezone(UTC)
    except (KeyError, ValueError, TypeError):
        return None


def _format_time(value: datetime) -> str:
    return value.astimezone(tzlocal()).strftime("%Y-%m-%d %I:%M:%S %p %Z")


def _credentials_work(profile_name: str) -> bool:
    """Ask AWS directly. The CLI silently renews an expired access token with the cached refresh token."""
    try:
        result = subprocess.run(  # noqa: S603
            ["aws", "sts", "get-caller-identity", "--profile", profile_name],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=STS_CHECK_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False
    return result.returncode == 0


def is_sso_expired(profile_name: str, profile: dict[str, str]) -> bool:
    expires_at = _token_expiry(profile)
    if expires_at is None:
        print("Cached SSO login is missing or unreadable.")
        return True
    if datetime.now().astimezone(UTC) < expires_at:
        print(f"Found credentials valid till {_format_time(expires_at)}")
        return False

    print(f"Access token expired at {_format_time(expires_at)}, trying a silent refresh.")
    if _credentials_work(profile_name):
        renewed = _token_expiry(profile)
        if renewed and renewed > expires_at:
            print(f"Refreshed silently, valid till {_format_time(renewed)}")
        else:
            print("Credentials still work.")
        return False
    return True


def can_reach_sso(profile: dict[str, str]) -> bool:
    """Check that the IAM Identity Center sign-in endpoint is reachable (not just "the internet")."""
    region = profile.get("sso_region") or profile.get("region") or "us-east-1"
    try:
        with socket.create_connection((f"oidc.{region}.amazonaws.com", 443), timeout=5):
            return True
    except OSError:
        return False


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
    callback: Callable[..., bool],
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
            approved = False
            try:
                approved = callback(url, headless=headless)
            finally:
                # Never leave `aws sso login` waiting for a browser that is not coming: it would block forever.
                if not approved:
                    process.terminate()

        stdout, stderr = process.communicate()
        if stdout.strip():
            print(stdout.strip())
        if stderr.strip():
            print(f"Error: {stderr.strip()}")
        return process.returncode == 0


def login(profile: str, *, headless: bool, fallback: bool, timeout: int) -> bool:
    callback = partial(authorize_sso, timeout=timeout)
    if run_aws_sso_login(callback, profile_to_refresh=profile, headless=headless):
        return True
    if headless and fallback:
        print("Headless login did not finish, so opening a visible browser to sign in.")
        return run_aws_sso_login(callback, profile_to_refresh=profile, headless=False)
    return False


def _run(  # noqa: PLR0913
    profile: str,
    profile_opts: dict[str, str],
    *,
    force: bool,
    headless: bool,
    fallback: bool,
    timeout: int,
    notify_on_failure: bool,
) -> int:
    if not can_reach_sso(profile_opts):
        print("Cannot reach AWS IAM Identity Center. Check your internet connection or VPN.")
        return 0
    if not force and not is_sso_expired(profile, profile_opts):
        print("SSO not expired.")
        return 0
    print("Forcing Refresh." if force else "SSO Expired.")
    if login(profile, headless=headless, fallback=fallback, timeout=timeout):
        print("SSO login completed.")
        return 0
    print("SSO login failed.")
    if notify_on_failure:
        notify("AWS SSO sign-in needed", f"Run: auto-aws-sso -p {profile} --no-headless")
    return 1


@click.command(context_settings={"show_default": True})
@click.option(
    "--no-headless",
    "-nh",
    is_flag=True,
    default=False,
    help="Show the browser window.",
)
@click.option(
    "--profile",
    "-p",
    default=default_profile,
    help="Profile to log in with (defaults to AWS_DEFAULT_PROFILE or AWS_PROFILE).",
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
    default=None,
    help="sso-session to use. Defaults to the profile's `sso_session`.",
)
@click.option(
    "--fallback/--no-fallback",
    default=True,
    help="If a headless login does not finish (e.g. you must sign in again), retry with a visible browser.",
)
@click.option(
    "--timeout",
    "-t",
    default=DEFAULT_HEADLESS_TIMEOUT,
    type=click.IntRange(min=5),
    help="Seconds to wait for a headless login to finish.",
)
@click.option(
    "--notify",
    "notify_on_failure",
    is_flag=True,
    default=False,
    help="Show a desktop notification if the login fails (useful for scheduled runs).",
)
@click.option(
    "--install-schedule",
    is_flag=True,
    default=False,
    help="Run every hour in the background for this profile (macOS launchd; runs on wake if a run was missed). "
    "Repeat with other profiles to schedule several.",
)
@click.option(
    "--uninstall-schedule",
    is_flag=True,
    default=False,
    help="Remove this profile's hourly background schedule.",
)
@click.option(
    "--list-schedules",
    is_flag=True,
    default=False,
    help="List profiles with an installed background schedule.",
)
def cli(  # noqa: PLR0913, PLR0917
    no_headless: bool,  # noqa: FBT001
    profile: str,
    force: bool,  # noqa: FBT001
    session: str | None,
    fallback: bool,  # noqa: FBT001
    timeout: int,
    notify_on_failure: bool,  # noqa: FBT001
    install_schedule: bool,  # noqa: FBT001
    uninstall_schedule: bool,  # noqa: FBT001
    list_schedules: bool,  # noqa: FBT001
) -> None:
    """A tool to automate AWS SSO login."""
    if not sys.stdout.isatty():  # scheduled runs write to a log: stamp each run
        print(f"--- {datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')}")
    if list_schedules:
        profiles = schedule.installed_profiles()
        print("\n".join(profiles) if profiles else "No schedules installed.")
        sys.exit(0)
    if uninstall_schedule:
        sys.exit(0 if schedule.uninstall(profile) else 1)
    if shutil.which("aws") is None:
        print("AWS CLI (`aws`) not found in PATH. Install AWS CLI v2 first.")
        sys.exit(1)
    try:
        profile_opts = _get_aws_profile(profile, session)
        if install_schedule:
            sys.exit(0 if schedule.install(profile, timeout) else 1)
        with single_instance(LOCK_PATH, wait=LOCK_WAIT_SECONDS) as acquired:
            if not acquired:
                print("Another auto-aws-sso run is still going. Try again later.")
                sys.exit(1)
            code = _run(
                profile,
                profile_opts,
                force=force,
                headless=not no_headless,
                fallback=fallback,
                timeout=timeout,
                notify_on_failure=notify_on_failure,
            )
        sys.exit(code)
    except AWSConfigNotFoundError:
        print(f"AWS Config file not found in `{AWS_CONFIG_PATH}`.")
        sys.exit(1)
    except SectionNotFoundError as e:
        print(e)
        sys.exit(1)
    except BrokenPipeError:
        logger.warning("Broken pipe error encountered; exiting gracefully.")
        sys.exit(0)


if __name__ == "__main__":
    cli()
