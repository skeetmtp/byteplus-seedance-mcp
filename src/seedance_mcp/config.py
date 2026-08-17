"""Environment-driven configuration.

The API key is read from the environment only; it is never logged, never put in
an exception message, and ``repr()`` of :class:`Config` masks it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

from .errors import ConfigurationError

# Verified against the current BytePlus ModelArk video-generation API reference
# (docs.byteplus.com/en/docs/ModelArk/1520757): every video task endpoint lives
# under this prefix.
DEFAULT_BASE_URL = "https://ark.ap-southeast.bytepluses.com/api/v3"

# Dreamina Seedance 2.5, dated release. Note the "dreamina-" prefix, which the
# 1.x model IDs do not carry.
DEFAULT_MODEL_ID = "dreamina-seedance-2-5-260628"

_TRUE = {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be a number, got {raw!r}.") from exc


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer, got {raw!r}.") from exc


@dataclass(frozen=True)
class Config:
    """Resolved server configuration."""

    api_key: str = field(repr=False)
    base_url: str = DEFAULT_BASE_URL
    model_id: str = DEFAULT_MODEL_ID
    #: Forces a capability profile when ``model_id`` is an endpoint ID (``ep-...``)
    #: whose underlying model cannot be inferred from its name.
    model_profile: str | None = None
    connect_timeout: float = 10.0
    request_timeout: float = 120.0
    max_retries: int = 3
    #: ModelArk rejects request bodies above 64 MB, which caps inline Base64 media.
    max_request_bytes: int = 64 * 1024 * 1024
    default_wait_timeout: float = 900.0
    poll_interval: float = 5.0
    max_poll_interval: float = 20.0
    allow_insecure_http: bool = False

    def __repr__(self) -> str:  # pragma: no cover - trivial
        return (
            f"Config(base_url={self.base_url!r}, model_id={self.model_id!r}, "
            f"api_key='***REDACTED***')"
        )

    @classmethod
    def from_env(cls) -> Config:
        """Build a config from the process environment, loading ``.env`` if present."""
        load_dotenv(override=False)

        api_key = (os.environ.get("BYTEPLUS_API_KEY") or "").strip()
        if not api_key:
            raise ConfigurationError(
                "BYTEPLUS_API_KEY is not set.",
                hint=(
                    "Create an API key in the BytePlus ModelArk console and export it, "
                    "or add it to the .env file next to this project (see .env.example)."
                ),
            )

        base_url = (os.environ.get("BYTEPLUS_BASE_URL") or DEFAULT_BASE_URL).strip().rstrip("/")
        if not base_url.startswith(("http://", "https://")):
            raise ConfigurationError(
                f"BYTEPLUS_BASE_URL must start with http:// or https://, got {base_url!r}."
            )

        model_id = (os.environ.get("SEEDANCE_MODEL_ID") or DEFAULT_MODEL_ID).strip()
        if not model_id:
            raise ConfigurationError("SEEDANCE_MODEL_ID is set but empty.")

        profile = (os.environ.get("SEEDANCE_MODEL_PROFILE") or "").strip() or None

        return cls(
            api_key=api_key,
            base_url=base_url,
            model_id=model_id,
            model_profile=profile,
            connect_timeout=_env_float("SEEDANCE_CONNECT_TIMEOUT", 10.0),
            request_timeout=_env_float("SEEDANCE_REQUEST_TIMEOUT", 120.0),
            max_retries=_env_int("SEEDANCE_MAX_RETRIES", 3),
            default_wait_timeout=_env_float("SEEDANCE_WAIT_TIMEOUT", 900.0),
            poll_interval=_env_float("SEEDANCE_POLL_INTERVAL", 5.0),
            max_poll_interval=_env_float("SEEDANCE_MAX_POLL_INTERVAL", 20.0),
            allow_insecure_http=(
                os.environ.get("SEEDANCE_ALLOW_INSECURE_HTTP", "").lower() in _TRUE
            ),
        )
