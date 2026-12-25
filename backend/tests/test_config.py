import pytest

from backend.config import DEFAULT_BASE_URL, ConfigError, load_credentials, make_client

NAMES = ("ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")


@pytest.fixture
def env(monkeypatch):
    def set_env(base="", token="", key=""):
        for name, value in zip(NAMES, (base, token, key)):
            monkeypatch.setenv(name, value)

    return set_env


def test_own_key_with_blank_gateway_values(env):
    env(key="k")
    creds = load_credentials()
    assert (creds.base_url, creds.api_key, creds.auth_token) == (DEFAULT_BASE_URL, "k", None)
    client = make_client(creds)
    assert str(client.base_url).rstrip("/") == DEFAULT_BASE_URL
    assert client.auth_token is None


def test_gateway_token_wins_and_is_the_only_credential_sent(env):
    env(base="https://gw.example/", token="t", key="k")
    creds = load_credentials()
    assert creds.uses_gateway and creds.auth_token == "t"
    assert make_client(creds).api_key is None


def test_missing_key(env):
    env()
    with pytest.raises(ConfigError, match="No key"):
        load_credentials()


def test_token_without_gateway_address(env):
    env(token="t")
    with pytest.raises(ConfigError, match="BASE_URL"):
        load_credentials()


def test_secrets_never_appear_in_repr(env):
    env(key="very-secret")
    assert "very-secret" not in repr(load_credentials())
