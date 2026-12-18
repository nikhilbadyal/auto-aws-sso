import os
from pathlib import Path

from selenium import webdriver
from selenium.common import TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as ec
from selenium.webdriver.support.ui import WebDriverWait

from auto_aws_sso.constant import project_selenium_dir

# Older AWS CLI versions use the device-code flow, which ends on an AWS page saying "Request approved".
# Newer versions (v2.22+) use the PKCE auth-code flow, which redirects to a local callback server
# started by the CLI (http://127.0.0.1:<port>/oauth/callback) that renders a success page.
SUCCESS_TEXTS = ("Request approved", "credentials have been shared successfully")
LOCAL_CALLBACK_PREFIXES = ("http://127.0.0.1", "http://localhost")
ALLOW_BUTTON_XPATH = (
    "//button[@data-testid='allow-access-button' or normalize-space()='Allow access' or normalize-space()='Allow']"
)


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
        body = driver.find_element(By.TAG_NAME, "body").text
    except Exception:
        return False
    return any(text in body for text in SUCCESS_TEXTS)


def authorize_sso(url: str, *, headless: bool) -> bool:
    """Approve the SSO request in Chrome. Returns True if the login flow completed."""
    print(f"Running in headless - {headless}")
    driver = build_driver(headless=headless)
    page_load_timeout = 30 if headless else 500

    try:
        driver.get(url)
        print("Waiting for the page to load")

        # The allow page is skipped when access was already granted, so only wait briefly for it.
        try:
            allow_button = WebDriverWait(driver, 10).until(
                ec.element_to_be_clickable((By.XPATH, ALLOW_BUTTON_XPATH)),
            )
            print("Clicking on the allow button")
            allow_button.click()
        except TimeoutException:
            print("Allow button not found, assuming page will load directly")

        print("Waiting for the confirmation page to load")
        WebDriverWait(driver, page_load_timeout).until(_login_finished)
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
