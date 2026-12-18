"""Desktop notifications, so failures of scheduled runs are not silent."""

from __future__ import annotations

import contextlib
import platform
import shutil
import subprocess


def _applescript_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def notification_command(title: str, message: str) -> list[str] | None:
    """Return the command that shows a notification on this OS, or None if there is no way to."""
    if platform.system() == "Darwin" and shutil.which("osascript"):
        script = (
            f"display notification {_applescript_string(message)} "
            f'with title {_applescript_string(title)} sound name "Basso"'
        )
        return ["osascript", "-e", script]
    if shutil.which("notify-send"):
        return ["notify-send", title, message]
    return None


def notify(title: str, message: str) -> None:
    command = notification_command(title, message)
    if command is None:
        return
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run(command, check=False, capture_output=True, timeout=10)  # noqa: S603
