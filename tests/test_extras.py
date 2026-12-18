from __future__ import annotations

import plistlib
import subprocess
import threading
from typing import TYPE_CHECKING

import pytest

from auto_aws_sso import notify, schedule
from auto_aws_sso.lock import single_instance

if TYPE_CHECKING:
    from pathlib import Path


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
    data = plistlib.loads(
        schedule.build_plist(
            schedule.label_for("x"),
            ["/bin/auto-aws-sso", "-p", "x"],
            "/usr/bin:/bin",
            tmp_path / "l",
        ),
    )
    assert data["Label"] == "io.github.nikhilbadyal.auto-aws-sso.x"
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


@pytest.fixture
def launch_agents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Point the scheduler at a temporary LaunchAgents dir and record launchctl calls instead of running them."""
    agents = tmp_path / "LaunchAgents"
    monkeypatch.setattr(schedule, "LAUNCH_AGENTS", agents)
    monkeypatch.setattr(schedule, "LEGACY_PLIST", agents / f"{schedule.LABEL_PREFIX}.plist")
    monkeypatch.setattr(schedule, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr("auto_aws_sso.schedule.platform.system", lambda: "Darwin")
    calls: list[tuple[str, ...]] = []

    def fake_launchctl(*args: str) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(schedule, "_launchctl", fake_launchctl)
    return calls


def test_profiles_get_separate_agents(launch_agents: list[tuple[str, ...]]) -> None:
    assert schedule.install("prod", 30)
    assert schedule.install("non-prod", 30)
    assert schedule.installed_profiles() == ["non-prod", "prod"]
    assert schedule.log_path("prod") != schedule.log_path("non-prod")
    assert [c[0] for c in launch_agents].count("bootstrap") == 2

    assert schedule.uninstall("prod")
    assert schedule.installed_profiles() == ["non-prod"]


def test_install_replaces_legacy_single_agent(launch_agents: list[tuple[str, ...]]) -> None:
    schedule.LAUNCH_AGENTS.mkdir(parents=True)
    schedule.LEGACY_PLIST.write_bytes(b"old")
    assert schedule.install("prod", 30)
    assert not schedule.LEGACY_PLIST.exists()
    assert ("bootout", launch_agents[0][1], str(schedule.LEGACY_PLIST)) in launch_agents
    assert schedule.installed_profiles() == ["prod"]


def test_odd_profile_names_make_valid_labels() -> None:
    assert schedule.label_for("team/prod admin") == "io.github.nikhilbadyal.auto-aws-sso.team_prod_admin"
