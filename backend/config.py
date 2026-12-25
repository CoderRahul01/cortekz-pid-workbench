"""Claude credentials, read from the environment only."""
import os
from dataclasses import dataclass, field

import anthropic

VISION_MODEL = "claude-sonnet-5-5"  # sheet planner and tile extraction
FAST_MODEL = "claude-haiku-5-5"  # audit, judge and chat
DEFAULT_BASE_URL = "https://api.anthropic.com"


class ConfigError(RuntimeError):
    """Credentials are missing or contradictory; the message says how to fix it."""


@dataclass(frozen=True)
class Credentials:
    base_url: str
    auth_token: str | None = field(default=None, repr=False)
    api_key: str | None = field(default=None, repr=False)

    @property
    def uses_gateway(self) -> bool:
        return self.base_url != DEFAULT_BASE_URL


def load_credentials() -> Credentials:
    """ANTHROPIC_AUTH_TOKEN wins; ANTHROPIC_API_KEY is the fallback. Blank means unset."""

    def read(name: str) -> str | None:
        return os.environ.get(name, "").strip() or None

    token, key = read("ANTHROPIC_AUTH_TOKEN"), read("ANTHROPIC_API_KEY")
    base_url = (read("ANTHROPIC_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
    if not (token or key):
        raise ConfigError("No key found. Add one to .env (see .env.example), then run ./run.sh check")
    if token and base_url == DEFAULT_BASE_URL:
        raise ConfigError(
            "ANTHROPIC_AUTH_TOKEN is set but ANTHROPIC_BASE_URL is empty. Add the gateway address, "
            "or for your own Anthropic key use ANTHROPIC_API_KEY instead."
        )
    return Credentials(base_url, auth_token=token, api_key=None if token else key)


def make_client(creds: Credentials) -> anthropic.AsyncAnthropic:
    # The SDK also reads these variables itself, so drop the unused or blank ones:
    # otherwise it could send both credentials, or treat "" as a real value.
    if not creds.api_key:
        os.environ.pop("ANTHROPIC_API_KEY", None)
    if not creds.auth_token:
        os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)
    return anthropic.AsyncAnthropic(
        base_url=creds.base_url, auth_token=creds.auth_token, api_key=creds.api_key
    )
