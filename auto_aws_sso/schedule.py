"""Run auto-aws-sso every hour: a launchd agent on macOS (runs after wake, unlike cron), a cron hint elsewhere."""

from __future__ import annotations

import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

LABEL_PREFIX = "io.github.nikhilbadyal.auto-aws-sso"
LAUNCH_AGENTS = Path.home() / "Library" / "LaunchAgents"
LOG_DIR = Path.home() / ".cache" / "auto-aws-sso"
# 1.0.5 and 1.0.6 installed a single agent under this name; it is replaced by per-profile agents.
LEGACY_PLIST = LAUNCH_AGENTS / f"{LABEL_PREFIX}.plist"
BASE_PATH = ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]


def label_for(profile: str) -> str:
    return f"{LABEL_PREFIX}.{re.sub(r'[^A-Za-z0-9._-]', '_', profile)}"


def plist_path(profile: str) -> Path:
    return LAUNCH_AGENTS / f"{label_for(profile)}.plist"


def log_path(profile: str) -> Path:
    return LOG_DIR / f"schedule-{label_for(profile).removeprefix(LABEL_PREFIX + '.')}.log"


def _executable() -> str:
    found = shutil.which("auto-aws-sso")
    return str(Path(found).absolute()) if found else str(Path(sys.argv[0]).absolute())


def scheduled_arguments(profile: str, timeout: int) -> list[str]:
    return [_executable(), "--profile", profile, "--no-fallback", "--notify", "--timeout", str(timeout)]


def _path_env() -> str:
    dirs: list[str] = []
    for tool in ("auto-aws-sso", "aws"):
        found = shutil.which(tool)
        if found:
            dirs.append(str(Path(found).parent))
    return ":".join(dict.fromkeys([*dirs, *BASE_PATH]))


def build_plist(label: str, arguments: list[str], path_env: str, log_file: Path) -> bytes:
    return plistlib.dumps(
        {
            "Label": label,
            "ProgramArguments": arguments,
            # Calendar intervals missed while asleep run on wake; StartInterval ones are skipped.
            "StartCalendarInterval": {"Minute": 0},
            "RunAtLoad": True,
            "EnvironmentVariables": {"PATH": path_env},
            "StandardOutPath": str(log_file),
            "StandardErrorPath": str(log_file),
        },
    )


def _launchctl(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=False)  # noqa: S603, S607


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _remove_agent(plist: Path) -> bool:
    if not plist.exists():
        return False
    _launchctl("bootout", _domain(), str(plist))
    plist.unlink()
    return True


def install(profile: str, timeout: int) -> bool:
    arguments = scheduled_arguments(profile, timeout)
    log_file = log_path(profile)
    if platform.system() != "Darwin":
        print("Automatic scheduling is only built in on macOS. Add this line with `crontab -e` instead:")
        print(f"0 * * * * {' '.join(arguments)} >> {log_file} 2>&1")
        return True
    if _remove_agent(LEGACY_PLIST):
        print(f"Removed the old single-profile schedule ({LEGACY_PLIST.name}).")
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    LAUNCH_AGENTS.mkdir(parents=True, exist_ok=True)
    plist = plist_path(profile)
    _remove_agent(plist)
    plist.write_bytes(build_plist(label_for(profile), arguments, _path_env(), log_file))
    result = _launchctl("bootstrap", _domain(), str(plist))
    if result.returncode != 0:
        print(f"launchctl bootstrap failed: {result.stderr.strip()}")
        return False
    print(f"Scheduled hourly runs for profile `{profile}` (and on wake if a run was missed while asleep).")
    print(f"Agent: {plist}\nLog: {log_file}")
    return True


def uninstall(profile: str) -> bool:
    if platform.system() != "Darwin":
        print("Nothing to uninstall: remove the auto-aws-sso line with `crontab -e`.")
        return True
    removed = False
    if _remove_agent(plist_path(profile)):
        print(f"Removed the hourly schedule for profile `{profile}`.")
        removed = True
    if _remove_agent(LEGACY_PLIST):
        print(f"Removed the old single-profile schedule ({LEGACY_PLIST.name}).")
        removed = True
    if not removed:
        print(f"No schedule installed for profile `{profile}`.")
    return True


def installed_profiles() -> list[str]:
    """Profiles with an installed schedule (as encoded in their agent names)."""
    if not LAUNCH_AGENTS.is_dir():
        return []
    prefix = f"{LABEL_PREFIX}."
    return sorted(p.name.removeprefix(prefix).removesuffix(".plist") for p in LAUNCH_AGENTS.glob(f"{prefix}*.plist"))
