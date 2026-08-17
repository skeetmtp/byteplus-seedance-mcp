"""Error types for the Seedance MCP server.

Every error carries a message that is safe to hand straight back to Claude: it
names the offending parameter or file and, where possible, the accepted values.
API keys are scrubbed from all messages via :func:`redact`.
"""

from __future__ import annotations

import re

__all__ = [
    "ArkAPIError",
    "ConfigurationError",
    "DownloadError",
    "MediaValidationError",
    "ParameterValidationError",
    "RateLimitError",
    "SeedanceError",
    "TaskFailedError",
    "WaitTimeoutError",
    "redact",
]

# Matches ModelArk-style keys in free text so a leaked key never reaches a log
# line or an MCP error payload.
_BEARER_RE = re.compile(r"(?i)\b(bearer\s+)([A-Za-z0-9._\-]{8,})")


def redact(text: str, *secrets: str | None) -> str:
    """Remove bearer tokens and any explicitly supplied secrets from ``text``."""
    cleaned = _BEARER_RE.sub(r"\1***REDACTED***", text)
    for secret in secrets:
        if secret and len(secret) >= 8:
            cleaned = cleaned.replace(secret, "***REDACTED***")
    return cleaned


class SeedanceError(Exception):
    """Base class for every error this server raises deliberately."""

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        self.message = message
        self.hint = hint
        super().__init__(f"{message} {hint}".strip() if hint else message)


class ConfigurationError(SeedanceError):
    """Missing or invalid environment configuration."""


class ParameterValidationError(SeedanceError):
    """A tool argument is unsupported by the target model or malformed."""

    def __init__(self, message: str, *, parameter: str | None = None, hint: str | None = None):
        self.parameter = parameter
        super().__init__(message, hint=hint)


class MediaValidationError(SeedanceError):
    """A supplied image/video/audio reference cannot be used."""

    def __init__(self, message: str, *, source: str | None = None, hint: str | None = None):
        self.source = source
        super().__init__(message, hint=hint)


class DownloadError(SeedanceError):
    """A generated video could not be saved to disk."""

    def __init__(self, message: str, *, path: str | None = None, hint: str | None = None):
        self.path = path
        super().__init__(message, hint=hint)


class ArkAPIError(SeedanceError):
    """BytePlus ModelArk returned a non-2xx response."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        code: str | None = None,
        param: str | None = None,
        error_type: str | None = None,
        request_id: str | None = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.param = param
        self.error_type = error_type
        self.request_id = request_id
        detail = f"BytePlus returned HTTP {status_code}"
        if code:
            detail += f" ({code})"
        detail += f": {message}"
        if request_id:
            detail += f" [request_id={request_id}]"
        super().__init__(detail)


class RateLimitError(ArkAPIError):
    """HTTP 429 from ModelArk, with the retry delay when the API supplies one."""

    def __init__(self, message: str, *, retry_after: float | None = None, **kwargs) -> None:
        self.retry_after = retry_after
        if retry_after is not None:
            message = f"{message} Retry after approximately {retry_after:.0f} seconds."
        kwargs.setdefault("status_code", 429)
        super().__init__(message, **kwargs)


class TaskFailedError(SeedanceError):
    """A generation task reached a terminal non-success state."""

    def __init__(
        self,
        task_id: str,
        status: str,
        *,
        code: str | None = None,
        message: str | None = None,
    ) -> None:
        self.task_id = task_id
        self.status = status
        self.code = code
        detail = f"Generation task {task_id} {status}"
        if code or message:
            detail += f": {code or ''} {message or ''}".rstrip()
        super().__init__(detail)


class WaitTimeoutError(SeedanceError):
    """Polling gave up before the task reached a terminal state."""

    def __init__(self, task_id: str, status: str, waited_seconds: float) -> None:
        self.task_id = task_id
        self.status = status
        self.waited_seconds = waited_seconds
        super().__init__(
            f"Timed out after {waited_seconds:.0f}s waiting for task {task_id}; "
            f"it is still '{status}'. The task is still running on BytePlus - "
            f"call seedance_get_video or seedance_wait_for_video again with a longer timeout."
        )
