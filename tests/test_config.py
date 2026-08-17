from __future__ import annotations

import pytest

from seedance_mcp import config as config_module
from seedance_mcp.config import DEFAULT_BASE_URL, DEFAULT_MODEL_ID, Config
from seedance_mcp.errors import ConfigurationError

ENV_VARS = (
    "BYTEPLUS_API_KEY",
    "BYTEPLUS_BASE_URL",
    "SEEDANCE_MODEL_ID",
    "SEEDANCE_MODEL_PROFILE",
    "SEEDANCE_MAX_RETRIES",
    "SEEDANCE_REQUEST_TIMEOUT",
    "SEEDANCE_CONNECT_TIMEOUT",
    "SEEDANCE_WAIT_TIMEOUT",
    "SEEDANCE_POLL_INTERVAL",
    "SEEDANCE_MAX_POLL_INTERVAL",
    "SEEDANCE_ALLOW_INSECURE_HTTP",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    # Neutralise dotenv entirely. Without this the developer's own .env in the
    # project root leaks a real API key into these tests and the missing-key
    # case silently stops being exercised.
    monkeypatch.setattr(config_module, "load_dotenv", lambda *a, **k: False)


def test_defaults_match_the_documented_api(monkeypatch):
    monkeypatch.setenv("BYTEPLUS_API_KEY", "secret-key-123456")
    config = Config.from_env()
    assert config.base_url == DEFAULT_BASE_URL == "https://ark.ap-southeast.bytepluses.com/api/v3"
    assert config.model_id == DEFAULT_MODEL_ID == "dreamina-seedance-2-5-260628"


def test_missing_api_key_explains_how_to_fix_it():
    with pytest.raises(ConfigurationError) as exc:
        Config.from_env()
    assert "BYTEPLUS_API_KEY is not set" in str(exc.value)
    assert ".env" in str(exc.value)


def test_overrides_are_honoured(monkeypatch):
    monkeypatch.setenv("BYTEPLUS_API_KEY", "k" * 12)
    monkeypatch.setenv("BYTEPLUS_BASE_URL", "https://ark.example.com/api/v3/")
    monkeypatch.setenv("SEEDANCE_MODEL_ID", "ep-20260101-abcdef")
    monkeypatch.setenv("SEEDANCE_MODEL_PROFILE", "seedance-2.0")
    monkeypatch.setenv("SEEDANCE_MAX_RETRIES", "5")
    config = Config.from_env()
    assert config.base_url == "https://ark.example.com/api/v3"  # trailing slash trimmed
    assert config.model_id == "ep-20260101-abcdef"
    assert config.model_profile == "seedance-2.0"
    assert config.max_retries == 5


def test_bad_base_url_rejected(monkeypatch):
    monkeypatch.setenv("BYTEPLUS_API_KEY", "k" * 12)
    monkeypatch.setenv("BYTEPLUS_BASE_URL", "ark.example.com")
    with pytest.raises(ConfigurationError) as exc:
        Config.from_env()
    assert "must start with http" in str(exc.value)


def test_non_numeric_tuning_value_rejected(monkeypatch):
    monkeypatch.setenv("BYTEPLUS_API_KEY", "k" * 12)
    monkeypatch.setenv("SEEDANCE_REQUEST_TIMEOUT", "soon")
    with pytest.raises(ConfigurationError) as exc:
        Config.from_env()
    assert "must be a number" in str(exc.value)


def test_repr_masks_the_api_key():
    config = Config(api_key="super-secret-key-value")
    text = repr(config)
    assert "super-secret-key-value" not in text
    assert "REDACTED" in text


def test_api_key_absent_from_dataclass_repr_fields():
    config = Config(api_key="super-secret-key-value")
    assert "super-secret-key-value" not in str(config)
