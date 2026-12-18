import os
from pathlib import Path

from selenium import webdriver
from selenium.common import StaleElementReferenceException, TimeoutException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from auto_aws_sso.constant import project_selenium_dir

# Older AWS CLI versions use the device-code flow, which ends on an AWS page saying "Request approved".
# Newer versions (v2.22+) use the PKCE auth-code flow, which redirects to a local callback server
# started by the CLI (http://127.0.0.1:<port>/oauth/callback) that renders a success page.
SUCCESS_TEXTS = ("request approved", "credentials have been shared successfully")
LOCAL_CALLBACK_PREFIXES = ("http://127.0.0.1", "http://localhost")
# Buttons to click through, in the order AWS shows them. The device-code flow shows an "Authorization requested"
# page ("Confirm and continue") before "Allow access"; either page is skipped when it is not needed.
BUTTON_XPATHS = {
    "confirm": "//button[@data-testid='confirm-device-code-button' or normalize-space()='Confirm and continue']",
    "allow": (
        "//button[@data-testid='allow-access-button' or normalize-space()='Allow access' or normalize-space()='Allow']"
    ),
}


def build_driver(*, headless: bool) -> webdriver.Chrome:
    options = webdriver.ChromeOptions()
    if os.getenv("CHROME_BINARY"):
        options.binary_location = os.getenv("CHROME_BINARY", "")
    _user_data_dir = Path.home() / project_selenium_dir
    options.add_argument(f"--user-data-dir={_user_data_dir}")
    if headless:
        options.add_argument("--headless=new")

    if os.getenv("CUSTOM_USER_AGENT"):
        user_agent = os.getenv("CUSTOM_USER_AGENT", "")
        options.add_argument(f"--user-agent={user_agent}")

    return webdriver.Chrome(options=options)


def _login_finished(driver: webdriver.Chrome) -> bool:
    if driver.current_url.startswith(LOCAL_CALLBACK_PREFIXES):
        return True
    try:
        body = driver.find_element(By.TAG_NAME, "body").text.lower()
    except Exception:
        return False
    return any(text in body for text in SUCCESS_TEXTS)


class _ClickThrough:
    """Wait condition that clicks each known button once as it appears, until the login has finished."""

    def __init__(self) -> None:
        self.clicked: set[str] = set()

    def __call__(self, driver: webdriver.Chrome) -> bool:
        if _login_finished(driver):
            return True
        for name, xpath in BUTTON_XPATHS.items():
            if name in self.clicked:
                continue
            for button in driver.find_elements(By.XPATH, xpath):
                if button.is_displayed() and button.is_enabled():
                    print(f"Clicking on the {name} button")
                    button.click()
                    self.clicked.add(name)
                    return False
        return False


def authorize_sso(url: str, *, headless: bool) -> bool:
    """Approve the SSO request in Chrome. Returns True if the login flow completed."""
    print(f"Running in headless - {headless}")
    driver = build_driver(headless=headless)
    page_load_timeout = 30 if headless else 500

    try:
        driver.get(url)
        print("Waiting for the SSO approval to complete")
        WebDriverWait(
            driver,
            page_load_timeout,
            ignored_exceptions=(StaleElementReferenceException, WebDriverException),
        ).until(_ClickThrough())
        print("Done")
    except TimeoutException:
        print(f"Timed out waiting for SSO approval. Last page: {driver.current_url}")
        if headless:
            print("You may need to sign in again. Run once with `--no-headless` to refresh the saved browser session.")
        return False
    except Exception as e:
        print(f"An error occurred: {e}")
        return False
    else:
        return True
    finally:
        driver.quit()
