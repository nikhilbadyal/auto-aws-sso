"""Run auto-aws-sso every hour: a launchd agent on macOS (runs after wake, unlike cron), a cron hint elsewhere."""

from __future__ import annotations

import os
import platform
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

LABEL = "io.github.nikhilbadyal.auto-aws-sso"
PLIST_PATH = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
LOG_PATH = Path.home() / ".cache" / "auto-aws-sso" / "schedule.log"
BASE_PATH = ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]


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


def build_plist(arguments: list[str], path_env: str, log_path: Path) -> bytes:
    return plistlib.dumps(
        {
            "Label": LABEL,
            "ProgramArguments": arguments,
            # Calendar intervals missed while asleep run on wake; StartInterval ones are skipped.
            "StartCalendarInterval": {"Minute": 0},
            "RunAtLoad": True,
            "EnvironmentVariables": {"PATH": path_env},
            "StandardOutPath": str(log_path),
            "StandardErrorPath": str(log_path),
        },
    )


def _launchctl(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=False)  # noqa: S603, S607


def install(profile: str, timeout: int) -> bool:
    arguments = scheduled_arguments(profile, timeout)
    if platform.system() != "Darwin":
        print("Automatic scheduling is only built in on macOS. Add this line with `crontab -e` instead:")
        print(f"0 * * * * {' '.join(arguments)} >> {LOG_PATH} 2>&1")
        return True
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    PLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
    domain = f"gui/{os.getuid()}"
    _launchctl("bootout", domain, str(PLIST_PATH))
    PLIST_PATH.write_bytes(build_plist(arguments, _path_env(), LOG_PATH))
    result = _launchctl("bootstrap", domain, str(PLIST_PATH))
    if result.returncode != 0:
        print(f"launchctl bootstrap failed: {result.stderr.strip()}")
        return False
    print(f"Scheduled hourly runs for profile `{profile}` (and on wake if a run was missed while asleep).")
    print(f"Agent: {PLIST_PATH}\nLog: {LOG_PATH}")
    return True


def uninstall() -> bool:
    if platform.system() != "Darwin":
        print("Nothing to uninstall: remove the auto-aws-sso line with `crontab -e`.")
        return True
    if not PLIST_PATH.exists():
        print("No schedule installed.")
        return True
    _launchctl("bootout", f"gui/{os.getuid()}", str(PLIST_PATH))
    PLIST_PATH.unlink()
    print("Removed the hourly schedule.")
    return True
