from __future__ import annotations

import plistlib
import threading
from typing import TYPE_CHECKING

from auto_aws_sso import notify, schedule
from auto_aws_sso.lock import single_instance

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_lock_excludes_second_run(tmp_path: Path) -> None:
    lock = tmp_path / "run.lock"
    with single_instance(lock, wait=0) as first:
        assert first
        result: list[bool] = []

        def other() -> None:
            with single_instance(lock, wait=0) as second:
                result.append(second)

        thread = threading.Thread(target=other)
        thread.start()
        thread.join()
        assert result == [False]
    with single_instance(lock, wait=0) as again:
        assert again


def test_plist_runs_hourly_and_on_wake(tmp_path: Path) -> None:
    data = plistlib.loads(schedule.build_plist(["/bin/auto-aws-sso", "-p", "x"], "/usr/bin:/bin", tmp_path / "l"))
    assert data["Label"] == schedule.LABEL
    assert data["StartCalendarInterval"] == {"Minute": 0}
    assert "StartInterval" not in data  # skipped during sleep, unlike calendar intervals
    assert data["ProgramArguments"] == ["/bin/auto-aws-sso", "-p", "x"]
    assert data["EnvironmentVariables"]["PATH"] == "/usr/bin:/bin"


def test_scheduled_run_never_opens_a_window() -> None:
    args = schedule.scheduled_arguments("prod", 30)
    assert "--no-fallback" in args
    assert "--notify" in args
    assert args[args.index("--profile") + 1] == "prod"


def test_macos_notification_escapes_quotes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("auto_aws_sso.notify.platform.system", lambda: "Darwin")
    monkeypatch.setattr("auto_aws_sso.notify.shutil.which", lambda tool: f"/usr/bin/{tool}")
    command = notify.notification_command('Say "hi"', "back\\slash")
    assert command is not None
    assert command[:2] == ["osascript", "-e"]
    assert '"Say \\"hi\\""' in command[2]
    assert '"back\\\\slash"' in command[2]


def test_no_notifier_available(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("auto_aws_sso.notify.platform.system", lambda: "Linux")
    monkeypatch.setattr("auto_aws_sso.notify.shutil.which", lambda _: None)
    assert notify.notification_command("t", "m") is None
