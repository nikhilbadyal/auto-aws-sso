# auto-aws-sso

A CLI tool to automate AWS IAM Identity Center (SSO) login for the AWS CLI. It runs `aws sso login --no-browser`,
opens the login URL in Chrome (headless by default) with a saved browser profile, clicks through the approval pages
and waits for AWS to confirm.

Works with both login flows of AWS CLI v2:

- the default authorization-code (PKCE) flow (AWS CLI 2.22.0+)
- the device-code flow (older CLI versions, or `--use-device-code`)

## Prerequisites

- [AWS CLI v2](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) in your `PATH`
- An SSO profile in `~/.aws/config` (see `aws configure sso`)
- Python 3.10+
- Google Chrome. If it is not installed, Selenium downloads a copy automatically on first run.

## Install

```
pipx install auto-aws-sso
```

## Usage

### 1. First run: sign in once with a visible browser

This saves your identity provider's session (e.g. Okta, Microsoft Entra, Google) in a dedicated Chrome profile at
`~/.cache/auto-aws-sso/user_data`.

```
auto-aws-sso --profile my-profile --no-headless
```

### 2. After that: run headless

```
auto-aws-sso --profile my-profile
```

If your credentials are still valid it does nothing. When the access token has expired it first tries a silent
refresh through the AWS CLI, and only opens Chrome if that fails. If a headless login does not finish (for example
because your identity provider wants you to sign in again), it retries with a visible browser.

### Options

| Option | Default | Description |
| --- | --- | --- |
| `-p`, `--profile` | `AWS_DEFAULT_PROFILE`, `AWS_PROFILE` or `default` | Profile to log in with |
| `-s`, `--session` | the profile's `sso_session` | `sso-session` to use |
| `-f`, `--force` | off | Log in even if credentials are still valid |
| `-nh`, `--no-headless` | off | Show the browser window |
| `--fallback` / `--no-fallback` | on | Retry with a visible browser if a headless login does not finish |
| `-t`, `--timeout` | 30 | Seconds to wait for a headless login |

### Environment variables

| Variable | Description |
| --- | --- |
| `CHROME_BINARY` | Path to the Chrome binary to use |
| `CUSTOM_USER_AGENT` | User agent for Chrome (some identity providers block the headless default) |

## Troubleshooting

- **Times out on your identity provider's sign-in page**: your saved session expired. Run once with `--no-headless`
  (or keep `--fallback` on).
- **"Could not start Chrome"**: another Chrome is using the profile directory, often left over from a crash. Close it
  or delete `~/.cache/auto-aws-sso/user_data/SingletonLock`.
- **"Cannot reach AWS IAM Identity Center"**: check your internet connection or VPN.
