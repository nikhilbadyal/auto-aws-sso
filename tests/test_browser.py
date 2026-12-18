from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from auto_aws_sso import authorize_sso as browser


@dataclass
class FakeButton:
    page: FakeDriver
    next_page: str

    def is_displayed(self) -> bool:
        return True

    def is_enabled(self) -> bool:
        return True

    def click(self) -> None:
        self.page.go(self.next_page)


@dataclass
class FakeBody:
    text: str


@dataclass
class FakeDriver:
    """Pages: name -> (body text, {button xpath key: next page})."""

    pages: dict[str, tuple[str, dict[str, str]]]
    current: str
    current_url: str = "https://ap-southeast-1.signin.aws/platform/login"
    visited: list[str] = field(default_factory=list)

    def go(self, page: str) -> None:
        self.visited.append(page)
        self.current = page
        if page == "callback":
            self.current_url = "http://127.0.0.1:53188/oauth/callback?code=x"

    def find_element(self, *_: object) -> FakeBody:
        return FakeBody(self.pages[self.current][0])

    def find_elements(self, _by: object, xpath: str) -> list[FakeButton]:
        buttons = self.pages[self.current][1]
        return [FakeButton(self, nxt) for key, nxt in buttons.items() if browser.BUTTON_XPATHS[key] == xpath]


def _run(driver: FakeDriver, max_polls: int = 10) -> bool:
    step = browser._ClickThrough()
    return any(step(driver) for _ in range(max_polls))  # type: ignore[arg-type]


def test_device_flow_confirm_then_allow() -> None:
    driver = FakeDriver(
        pages={
            "authorization": ("Authorization requested", {"confirm": "allow"}),
            "allow": ("Allow access to your data?", {"allow": "done"}),
            "done": ("Request Approved\nYou can now close this tab.", {}),
        },
        current="authorization",
    )
    assert _run(driver)
    assert driver.visited == ["allow", "done"]


def test_pkce_flow_finishes_on_local_callback() -> None:
    driver = FakeDriver(
        pages={"allow": ("Allow access?", {"allow": "callback"}), "callback": ("", {})},
        current="allow",
    )
    assert _run(driver)


def test_already_approved_needs_no_clicks() -> None:
    driver = FakeDriver(pages={"done": ("Your credentials have been shared successfully", {})}, current="done")
    assert _run(driver)
    assert driver.visited == []


def test_sign_in_page_never_finishes() -> None:
    driver = FakeDriver(pages={"login": ("Sign in to your account", {})}, current="login")
    assert not _run(driver)


@pytest.mark.parametrize("text", ["Request approved", "REQUEST APPROVED", "credentials have been shared successfully"])
def test_success_texts(text: str) -> None:
    driver = FakeDriver(pages={"p": (text, {})}, current="p")
    assert browser._login_finished(driver)  # type: ignore[arg-type]
