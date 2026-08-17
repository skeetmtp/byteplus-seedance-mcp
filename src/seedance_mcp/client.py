"""Async HTTP client for the BytePlus ModelArk video-generation API.

Endpoints (verified against docs.byteplus.com/en/docs/ModelArk/1520757,
/1521309, /1521720 and /Querying_a_list_of_video_generation_tasks)::

    POST   {base}/contents/generations/tasks
    GET    {base}/contents/generations/tasks/{id}
    GET    {base}/contents/generations/tasks?page_num=..&page_size=..
    DELETE {base}/contents/generations/tasks/{id}

Auth is ``Authorization: Bearer <API key>``.
"""

from __future__ import annotations

import asyncio
import random
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from .config import Config
from .errors import ArkAPIError, DownloadError, RateLimitError, redact
from .models import ArkTask

TASKS_PATH = "/contents/generations/tasks"

_RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
_IDEMPOTENT = {"GET", "DELETE"}

#: Generated media is served from BytePlus object storage. Restricting downloads
#: to these hosts keeps this a Seedance-output fetcher rather than a general
#: URL downloader that a crafted prompt could aim anywhere.
ALLOWED_DOWNLOAD_HOSTS = (".volces.com", ".bytepluses.com", ".byteplus.com")

#: Hard ceiling on a single download. A 30s 1080p clip is far below this.
MAX_DOWNLOAD_BYTES = 2 * 1024 * 1024 * 1024

_CHUNK = 1024 * 256


class ArkClient:
    """Thin, typed wrapper over the four video-task endpoints."""

    def __init__(self, config: Config, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._config = config
        self._client = httpx.AsyncClient(
            base_url=config.base_url,
            timeout=httpx.Timeout(config.request_timeout, connect=config.connect_timeout),
            headers={
                "Authorization": f"Bearer {config.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "seedance-mcp/0.1.0",
            },
            transport=transport,
            follow_redirects=False,
        )

    async def __aenter__(self) -> ArkClient:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    # -- endpoints ---------------------------------------------------------

    async def create_task(self, payload: dict[str, Any]) -> str:
        """Submit a generation task and return its task ID."""
        data = await self._request("POST", TASKS_PATH, json=payload)
        task_id = data.get("id")
        if not task_id:
            raise ArkAPIError(
                "response did not contain a task id",
                status_code=200,
                request_id=data.get("request_id"),
            )
        return str(task_id)

    async def get_task(self, task_id: str) -> ArkTask:
        data = await self._request("GET", f"{TASKS_PATH}/{task_id}")
        return ArkTask.model_validate(data)

    async def list_tasks(
        self,
        *,
        page_num: int = 1,
        page_size: int = 20,
        status: str | None = None,
        model: str | None = None,
        task_ids: list[str] | None = None,
    ) -> tuple[list[ArkTask], int | None]:
        params: dict[str, Any] = {"page_num": page_num, "page_size": page_size}
        if status:
            params["filter.status"] = status
        if model:
            params["filter.model"] = model
        if task_ids:
            params["filter.task_ids"] = task_ids
        data = await self._request("GET", TASKS_PATH, params=params)
        items = [ArkTask.model_validate(item) for item in data.get("items") or []]
        total = data.get("total")
        return items, int(total) if isinstance(total, int) else None

    async def delete_task(self, task_id: str) -> None:
        """Cancel a queued task, or delete the record of a finished one."""
        await self._request("DELETE", f"{TASKS_PATH}/{task_id}")

    # -- transport ---------------------------------------------------------

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        attempt = 0
        last_error: Exception | None = None

        while attempt <= self._config.max_retries:
            try:
                response = await self._client.request(method, path, **kwargs)
            except httpx.ConnectError as exc:
                # Never reached the server, so retrying cannot duplicate work.
                last_error = exc
            except httpx.TimeoutException as exc:
                last_error = exc
                if method not in _IDEMPOTENT:
                    # A POST may already have created a task server-side.
                    raise ArkAPIError(
                        f"request timed out after {self._config.request_timeout:.0f}s; "
                        "the task may still have been created - call seedance_list_tasks "
                        "to check before resubmitting",
                        status_code=504,
                    ) from exc
            except httpx.HTTPError as exc:
                raise ArkAPIError(
                    redact(f"network error talking to BytePlus: {exc}", self._config.api_key),
                    status_code=0,
                ) from exc
            else:
                if response.is_success:
                    return self._decode(response)

                retryable = response.status_code in _RETRYABLE_STATUS and (
                    method in _IDEMPOTENT or response.status_code in {408, 429}
                )
                if not retryable or attempt == self._config.max_retries:
                    raise self._to_error(response)
                last_error = self._to_error(response)
                await asyncio.sleep(self._backoff(attempt, response))
                attempt += 1
                continue

            if attempt == self._config.max_retries:
                break
            await asyncio.sleep(self._backoff(attempt, None))
            attempt += 1

        if isinstance(last_error, ArkAPIError):
            raise last_error
        raise ArkAPIError(
            redact(
                f"could not reach BytePlus after {self._config.max_retries + 1} attempts: "
                f"{last_error}",
                self._config.api_key,
            ),
            status_code=0,
        )

    def _backoff(self, attempt: int, response: httpx.Response | None) -> float:
        if response is not None:
            retry_after = _parse_retry_after(response)
            if retry_after is not None:
                return min(retry_after, 60.0)
        # Exponential with full jitter, capped so a poll loop stays responsive.
        return min(2.0**attempt, 16.0) * (0.5 + random.random() / 2)

    def _decode(self, response: httpx.Response) -> dict[str, Any]:
        if not response.content:
            return {}
        try:
            data = response.json()
        except ValueError as exc:
            raise ArkAPIError(
                "BytePlus returned a non-JSON response body",
                status_code=response.status_code,
                request_id=response.headers.get("x-request-id"),
            ) from exc
        return data if isinstance(data, dict) else {"data": data}

    def _to_error(self, response: httpx.Response) -> ArkAPIError:
        code = param = error_type = None
        message = ""
        try:
            body = response.json()
        except ValueError:
            body = None
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict):
                code = err.get("code")
                message = str(err.get("message") or "")
                param = err.get("param")
                error_type = err.get("type")
            else:
                code = body.get("code")
                message = str(body.get("message") or "")
        if not message:
            # Truncate: an HTML error page should not flood the tool result.
            message = (response.text or response.reason_phrase or "no details").strip()[:500]
        message = redact(message, self._config.api_key)

        request_id = response.headers.get("x-request-id") or response.headers.get("x-tt-logid")
        common = {
            "code": code,
            "param": param,
            "error_type": error_type,
            "request_id": request_id,
        }
        if response.status_code == 429:
            return RateLimitError(message, retry_after=_parse_retry_after(response), **common)
        if response.status_code == 401:
            return ArkAPIError(
                f"{message} Check that BYTEPLUS_API_KEY is a valid ModelArk API key.",
                status_code=401,
                **common,
            )
        if response.status_code == 404:
            return ArkAPIError(
                f"{message} Check the task ID, and that BYTEPLUS_BASE_URL points at the "
                "region where the task was created.",
                status_code=404,
                **common,
            )
        return ArkAPIError(message, status_code=response.status_code, **common)


def check_download_host(url: str) -> None:
    """Reject anything that is not BytePlus-hosted generated media."""
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise DownloadError(
            f"Refusing to download over {parts.scheme or 'an unknown scheme'}://; "
            "generated media is always served over https.",
        )
    host = (parts.hostname or "").lower()
    if not any(
        host == suffix.lstrip(".") or host.endswith(suffix) for suffix in ALLOWED_DOWNLOAD_HOSTS
    ):
        raise DownloadError(
            f"Refusing to download from {host or 'an empty host'}: this tool only fetches "
            "BytePlus-hosted Seedance output.",
            hint=f"Allowed hosts end in: {', '.join(ALLOWED_DOWNLOAD_HOSTS)}.",
        )


async def download_to_path(
    url: str,
    destination: Path,
    *,
    connect_timeout: float = 10.0,
    read_timeout: float = 300.0,
    max_bytes: int = MAX_DOWNLOAD_BYTES,
) -> int:
    """Stream ``url`` to ``destination`` and return the number of bytes written.

    Deliberately uses its own unauthenticated client: the output URL is already
    pre-signed, and sending the ModelArk bearer token to an object-storage host
    would leak the API key to a third party.
    """
    check_download_host(url)

    # Write to a sibling temp file and rename, so an interrupted download never
    # leaves a truncated file that looks like a finished video.
    partial = destination.with_name(destination.name + ".partial")
    written = 0
    timeout = httpx.Timeout(read_timeout, connect=connect_timeout)

    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            async with client.stream("GET", url) as response:
                if response.status_code == 403:
                    raise DownloadError(
                        "BytePlus rejected the download URL (HTTP 403). Generated video URLs "
                        "expire 24 hours after the task completes and allow at most 100 "
                        "downloads.",
                        hint="Re-run the generation; expired URLs cannot be re-issued.",
                    )
                if not response.is_success:
                    raise DownloadError(
                        f"Download failed with HTTP {response.status_code}.",
                    )

                declared = response.headers.get("content-length")
                if declared and declared.isdigit() and int(declared) > max_bytes:
                    raise DownloadError(
                        f"Refusing to download {int(declared) / 1e6:.0f} MB, over the "
                        f"{max_bytes / 1e9:.0f} GB cap.",
                    )

                with partial.open("wb") as handle:
                    async for chunk in response.aiter_bytes(_CHUNK):
                        written += len(chunk)
                        if written > max_bytes:
                            raise DownloadError(
                                f"Download exceeded the {max_bytes / 1e9:.0f} GB cap; aborted.",
                            )
                        handle.write(chunk)
    except httpx.HTTPError as exc:
        partial.unlink(missing_ok=True)
        raise DownloadError(f"Network error while downloading: {exc}") from exc
    except BaseException:
        partial.unlink(missing_ok=True)
        raise

    if written == 0:
        partial.unlink(missing_ok=True)
        raise DownloadError("BytePlus returned an empty file.")

    partial.replace(destination)
    return written


def _parse_retry_after(response: httpx.Response) -> float | None:
    raw = response.headers.get("retry-after") or response.headers.get("x-ratelimit-reset")
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if value >= 0 else None
