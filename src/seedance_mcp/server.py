"""MCP tool definitions for BytePlus ModelArk Seedance video generation."""

from __future__ import annotations

import asyncio
import time
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from .capabilities import ALL_STATUSES, TERMINAL_STATUSES, capabilities_for
from .client import ArkClient, download_to_path
from .config import Config
from .errors import DownloadError, SeedanceError, TaskFailedError, WaitTimeoutError
from .media import resolve_output_path
from .models import (
    CancelVideoResult,
    CreateVideoResult,
    DownloadResult,
    ListTasksResult,
    VideoResult,
    to_video_result,
)
from .payload import build_create_payload

mcp = MCPServer(
    name="byteplus-seedance",
    version="0.1.0",
    instructions=(
        "Generates video with BytePlus ModelArk Dreamina Seedance (2.5 by default).\n"
        "Generation is asynchronous: seedance_create_video returns a task ID immediately, "
        "then either poll with seedance_get_video or block with seedance_wait_for_video. "
        "A 10-second clip typically takes a few minutes.\n"
        "Output video URLs expire after 24 hours - surface the URL to the user promptly."
    ),
)

_state: dict[str, Any] = {}
_lock = asyncio.Lock()


async def _get_client() -> tuple[ArkClient, Config]:
    """Resolve config and open the HTTP client on first use.

    Deferred rather than done at import so that a missing API key surfaces as a
    readable tool error instead of the server failing to start.
    """
    async with _lock:
        if "client" not in _state:
            config = Config.from_env()
            _state["config"] = config
            _state["client"] = ArkClient(config)
        return _state["client"], _state["config"]


async def shutdown() -> None:
    client = _state.pop("client", None)
    if client is not None:
        await client.aclose()


def _fail(exc: SeedanceError) -> ToolError:
    """Convert an internal error into an MCP tool error Claude can act on."""
    message = exc.message if not exc.hint else f"{exc.message} {exc.hint}"
    return ToolError(message)


@mcp.tool(
    name="seedance_create_video",
    title="Create a Seedance video generation task",
    description=(
        "Start a Seedance video generation task on BytePlus ModelArk and return its task ID. "
        "Generation is ASYNCHRONOUS and takes minutes: this tool returns immediately without a "
        "video. Follow it with seedance_wait_for_video (blocks until the video is ready - use "
        "this when the user just wants the video) or seedance_get_video (single status check).\n"
        "\n"
        "Choose exactly ONE input shape; BytePlus rejects mixtures:\n"
        "  1. text-to-video: prompt only.\n"
        "  2. image-to-video: first_frame (+ optional last_frame) - the output starts (and ends) "
        "on those exact frames.\n"
        "  3. omni reference-to-video: image_references / video_references / audio_references - "
        "the model borrows subjects, style, motion or sound from them. Seedance 2.5 accepts up "
        "to 30 images, 10 videos and 10 audio clips, and can run on audio alone. Refer to them "
        "in the prompt as '@Image 1', '@Video 2' etc.\n"
        "first_frame/last_frame cannot be combined with the *_references parameters.\n"
        "\n"
        "Media may be a local file path, a public https:// URL, or an asset://<ID>. Local images "
        "(jpeg, png, webp, bmp, tiff, gif, heic, heif; max 30 MB) and local audio (wav, mp3; max "
        "15 MB) are inlined automatically. Local VIDEO files cannot be uploaded - BytePlus takes "
        "reference video only as a public URL, so host it first.\n"
        "\n"
        "Seedance 2.5 supports resolution 480p/720p/1080p, ratio 16:9/4:3/1:1/3:4/9:16/21:9/"
        "adaptive, and duration 4-30 seconds (or -1 to let the model choose). It does NOT support "
        "seed or camera_fixed - describe camera moves in the prompt instead."
    ),
)
async def seedance_create_video(
    prompt: Annotated[
        str | None,
        Field(
            description=(
                "What to generate: subject, action, setting, camera movement, lighting, mood. "
                "Put spoken dialogue in double quotes to drive the generated audio. Keep it "
                "under ~1000 English words. Required unless media references are supplied."
            )
        ),
    ] = None,
    first_frame: Annotated[
        str | None,
        Field(
            description=(
                "Image the video must start on (local path, https:// URL, or asset://<ID>). "
                "Mutually exclusive with the *_references parameters."
            )
        ),
    ] = None,
    last_frame: Annotated[
        str | None,
        Field(description="Image the video must end on. Requires first_frame."),
    ] = None,
    image_references: Annotated[
        list[str] | None,
        Field(
            description=(
                "Reference images for an omni reference-to-video task (subject, character or "
                "style guidance). Seedance 2.5: up to 30. Cite them in the prompt as '@Image 1'."
            )
        ),
    ] = None,
    video_references: Annotated[
        list[str] | None,
        Field(
            description=(
                "Reference videos, as public https:// URLs or asset://<ID> only (local video "
                "files cannot be uploaded). Seedance 2.5: up to 10, each 2-30s, 30s total. "
                "Cite them in the prompt as '@Video 1'."
            )
        ),
    ] = None,
    audio_references: Annotated[
        list[str] | None,
        Field(
            description=(
                "Reference audio (wav/mp3) to drive speech, music or timing. Seedance 2.5: up "
                "to 10, each 2-30s, 30s total, and audio-only input is allowed."
            )
        ),
    ] = None,
    duration: Annotated[
        int | None,
        Field(
            description=(
                "Output length in seconds. Seedance 2.5: 4-30, or -1 to let the model pick. "
                "Omit to use the model default."
            )
        ),
    ] = None,
    resolution: Annotated[
        str | None,
        Field(description="'480p', '720p' or '1080p' on Seedance 2.5. Default 720p."),
    ] = None,
    ratio: Annotated[
        str | None,
        Field(
            description=(
                "Aspect ratio: '16:9', '4:3', '1:1', '3:4', '9:16', '21:9' or 'adaptive'. "
                "Default 'adaptive'. Must be 'adaptive' for first_frame/last_frame tasks and "
                "for video edit/extend tasks."
            )
        ),
    ] = None,
    generate_audio: Annotated[
        bool | None,
        Field(
            description=(
                "Whether the output carries synchronised sound (voices, effects, music). "
                "Defaults to true on Seedance 2.5; pass false for a silent video."
            )
        ),
    ] = None,
    watermark: Annotated[
        bool | None,
        Field(description="Add an 'AI Generated' watermark in the lower-right corner."),
    ] = None,
    return_last_frame: Annotated[
        bool | None,
        Field(
            description=(
                "Also return the final frame as a PNG, so it can seed the next clip's "
                "first_frame for a continuous sequence."
            )
        ),
    ] = None,
    omni_reference_task_type: Annotated[
        str | None,
        Field(
            description=(
                "Seedance 2.5 only, and only with reference media. 'edit' to modify a reference "
                "video (requires ratio 'adaptive' and duration -1), 'extend' to continue one "
                "(requires ratio 'adaptive'), or 'auto'. Setting it moves validation to submit "
                "time instead of failing asynchronously mid-generation."
            )
        ),
    ] = None,
    seed: Annotated[
        int | None,
        Field(
            description=(
                "Randomness seed, -1 to 2147483647. Supported by Seedance 1.5 pro and 1.0 pro "
                "only - NOT by Seedance 2.5."
            )
        ),
    ] = None,
    camera_fixed: Annotated[
        bool | None,
        Field(
            description=(
                "Lock the camera. Supported by Seedance 1.5 pro and 1.0 pro only - NOT by "
                "Seedance 2.5, where camera behaviour belongs in the prompt."
            )
        ),
    ] = None,
    model: Annotated[
        str | None,
        Field(
            description=(
                "Override the configured model ID or endpoint ID for this call, e.g. "
                "'dreamina-seedance-2-5-260628'. Omit to use the server default."
            )
        ),
    ] = None,
    service_tier: Annotated[
        str | None,
        Field(description="'default' for online inference, or 'flex' for cheaper offline runs."),
    ] = None,
    callback_url: Annotated[
        str | None,
        Field(description="HTTPS endpoint BytePlus POSTs to when the task status changes."),
    ] = None,
) -> CreateVideoResult:
    client, config = await _get_client()
    model_id = (model or config.model_id).strip()
    try:
        caps = capabilities_for(model_id, config.model_profile)
    except KeyError as exc:
        raise ToolError(str(exc)) from exc

    try:
        body, echo = build_create_payload(
            caps=caps,
            model=model_id,
            prompt=prompt,
            image_references=image_references,
            first_frame=first_frame,
            last_frame=last_frame,
            video_references=video_references,
            audio_references=audio_references,
            duration=duration,
            resolution=resolution,
            ratio=ratio,
            generate_audio=generate_audio,
            watermark=watermark,
            return_last_frame=return_last_frame,
            omni_reference_task_type=omni_reference_task_type,
            seed=seed,
            camera_fixed=camera_fixed,
            callback_url=callback_url,
            service_tier=service_tier,
            allow_insecure_http=config.allow_insecure_http,
            max_request_bytes=config.max_request_bytes,
        )
        task_id = await client.create_task(body)
    except SeedanceError as exc:
        raise _fail(exc) from exc

    return CreateVideoResult(
        task_id=task_id,
        status="queued",
        model=model_id,
        request=echo,
        next_step=(
            f"Generation is running on BytePlus. Call seedance_wait_for_video with "
            f"task_id='{task_id}' to block until the video is ready, or seedance_get_video "
            f"for a single status check. The output URL expires 24 hours after completion."
        ),
    )


@mcp.tool(
    name="seedance_get_video",
    title="Check a Seedance task",
    description=(
        "Check a Seedance generation task once and return its current state. Use this for a "
        "quick status poll; if the user is waiting for the finished video, use "
        "seedance_wait_for_video instead of calling this in a loop.\n"
        "Status is one of queued, running, succeeded, failed, cancelled, expired. On success "
        "the result carries video_url (valid 24 hours), plus the resolution, aspect ratio, "
        "duration and frame rate BytePlus actually produced. On failure it carries error_code "
        "and error_message. Task records are kept for 7 days."
    ),
)
async def seedance_get_video(
    task_id: Annotated[
        str,
        Field(description="Task ID from seedance_create_video, e.g. 'cgt-20260817...'."),
    ],
) -> VideoResult:
    client, _ = await _get_client()
    try:
        task = await client.get_task(task_id.strip())
    except SeedanceError as exc:
        raise _fail(exc) from exc
    return to_video_result(task, note=_note_for(task.status))


@mcp.tool(
    name="seedance_wait_for_video",
    title="Wait for a Seedance video to finish",
    description=(
        "Poll a Seedance task until it succeeds, fails, or the timeout elapses, then return the "
        "final result including the video URL. Call this right after seedance_create_video "
        "whenever the user wants the finished video rather than a task ID.\n"
        "Polling backs off automatically. A 5-10 second clip usually lands within a few minutes; "
        "long or 1080p jobs take longer, so raise timeout_seconds for those. A timeout does not "
        "cancel anything - the task keeps running and can be waited on again."
    ),
)
async def seedance_wait_for_video(
    task_id: Annotated[str, Field(description="Task ID from seedance_create_video.")],
    timeout_seconds: Annotated[
        float,
        Field(
            description="Give up after this many seconds. Default 900 (15 minutes).",
            ge=10,
            le=7200,
        ),
    ] = 900.0,
    poll_interval_seconds: Annotated[
        float,
        Field(description="Initial delay between checks; it backs off from here.", ge=1, le=120),
    ] = 5.0,
    raise_on_failure: Annotated[
        bool,
        Field(
            description=(
                "Raise an error when the task ends in failed/cancelled/expired. Set false to "
                "get the failure details as a normal result instead."
            )
        ),
    ] = True,
) -> VideoResult:
    client, config = await _get_client()
    tid = task_id.strip()
    started = time.monotonic()
    delay = max(1.0, poll_interval_seconds)
    polls = 0
    status = "unknown"

    while True:
        try:
            task = await client.get_task(tid)
        except SeedanceError as exc:
            raise _fail(exc) from exc
        polls += 1
        status = task.status or "unknown"
        elapsed = time.monotonic() - started

        if status in TERMINAL_STATUSES:
            result = to_video_result(
                task,
                waited_seconds=round(elapsed, 1),
                polls=polls,
                note=_note_for(status),
            )
            if status != "succeeded" and raise_on_failure:
                err = task.error
                raise _fail(
                    TaskFailedError(
                        tid,
                        status,
                        code=err.code if err else None,
                        message=err.message if err else None,
                    )
                )
            return result

        if elapsed + delay > timeout_seconds:
            if raise_on_failure:
                raise _fail(WaitTimeoutError(tid, status, elapsed))
            return to_video_result(
                task,
                waited_seconds=round(elapsed, 1),
                polls=polls,
                note=(
                    f"Timed out after {elapsed:.0f}s; task is still '{status}' and continues "
                    "running on BytePlus."
                ),
            )

        await asyncio.sleep(delay)
        # Gentle backoff keeps early checks responsive without hammering the API.
        delay = min(delay * 1.5, config.max_poll_interval)


@mcp.tool(
    name="seedance_download_video",
    title="Download a finished Seedance video",
    description=(
        "Save a finished Seedance video to a local file. Use this whenever the user wants to keep "
        "the video rather than just see a link: output URLs expire 24 hours after the task "
        "completes and allow only 100 downloads, and BytePlus cannot re-issue them.\n"
        "Pass the task_id - the tool looks up the current URL itself, so it works on any task "
        "that succeeded within the last 24 hours. The task must be in 'succeeded' state.\n"
        "Without output_path the file is written to the current directory as <task_id>.mp4. An "
        "existing file is never overwritten unless overwrite is true. Set include_last_frame to "
        "also save the closing PNG, which is only available if the task was created with "
        "return_last_frame."
    ),
)
async def seedance_download_video(
    task_id: Annotated[
        str,
        Field(description="ID of a succeeded task, e.g. 'cgt-20260818061514-8t2lv'."),
    ],
    output_path: Annotated[
        str | None,
        Field(
            description=(
                "Where to save it: a file path, or an existing directory to save "
                "<task_id>.mp4 inside. Defaults to the current directory."
            )
        ),
    ] = None,
    overwrite: Annotated[bool, Field(description="Replace the file if it already exists.")] = False,
    include_last_frame: Annotated[
        bool,
        Field(
            description=(
                "Also save the last-frame PNG, if the task was created with return_last_frame."
            )
        ),
    ] = False,
) -> DownloadResult:
    client, config = await _get_client()
    tid = task_id.strip()

    try:
        task = await client.get_task(tid)
    except SeedanceError as exc:
        raise _fail(exc) from exc

    status = task.status or "unknown"
    if status != "succeeded":
        err = task.error
        detail = f" ({err.code}: {err.message})" if err and err.code else ""
        raise ToolError(
            f"Task {tid} is '{status}', so there is no video to download{detail}. "
            + (
                "Call seedance_wait_for_video first."
                if status in {"queued", "running"}
                else "Create a new task."
            )
        )

    url = (task.content.video_url if task.content else None) or ""
    if not url:
        raise ToolError(
            f"Task {tid} succeeded but returned no video_url. It may have aged out - "
            "BytePlus keeps output URLs for 24 hours."
        )

    try:
        destination = resolve_output_path(
            output_path, default_stem=tid, url=url, overwrite=overwrite
        )
        written = await download_to_path(
            url,
            destination,
            connect_timeout=config.connect_timeout,
            read_timeout=max(config.request_timeout, 300.0),
        )
    except SeedanceError as exc:
        raise _fail(exc) from exc

    last_frame_path: str | None = None
    frame_url = task.content.last_frame_url if task.content else None
    if include_last_frame:
        if not frame_url:
            raise ToolError(
                f"Task {tid} has no last-frame image. The video was saved to {destination}, but "
                "return_last_frame must be set when the task is created for the PNG to exist."
            )
        frame_target = destination.with_name(f"{destination.stem}-last-frame.png")
        try:
            if frame_target.exists() and not overwrite:
                raise DownloadError(
                    f"File already exists: {frame_target}",
                    hint="Pass overwrite=true to replace it.",
                )
            await download_to_path(
                frame_url,
                frame_target,
                connect_timeout=config.connect_timeout,
                read_timeout=max(config.request_timeout, 300.0),
            )
        except SeedanceError as exc:
            raise _fail(exc) from exc
        last_frame_path = str(frame_target)

    return DownloadResult(
        task_id=tid,
        file_path=str(destination),
        bytes_written=written,
        size_mb=round(written / 1e6, 2),
        last_frame_path=last_frame_path,
        source=url.split("?", 1)[0],
        duration_seconds=task.duration,
        resolution=task.resolution,
        note="Saved locally, so the 24-hour URL expiry no longer matters for this video.",
    )


@mcp.tool(
    name="seedance_cancel_video",
    title="Cancel or delete a Seedance task",
    description=(
        "Cancel a Seedance task that is still queued, or delete the record of one that already "
        "finished. BytePlus maps both to a single DELETE call.\n"
        "Only queued tasks can actually be cancelled - a task already running cannot be stopped, "
        "and the call will fail. Cancelled tasks are purged after 24 hours."
    ),
)
async def seedance_cancel_video(
    task_id: Annotated[str, Field(description="Task ID to cancel or delete.")],
) -> CancelVideoResult:
    client, _ = await _get_client()
    tid = task_id.strip()
    try:
        await client.delete_task(tid)
    except SeedanceError as exc:
        raise _fail(exc) from exc
    return CancelVideoResult(
        task_id=tid,
        cancelled=True,
        note=(
            "BytePlus accepted the request. A queued task is now 'cancelled'; a task that had "
            "already finished has had its record deleted. Tasks already running cannot be "
            "cancelled."
        ),
    )


@mcp.tool(
    name="seedance_list_tasks",
    title="List recent Seedance tasks",
    description=(
        "List recent Seedance generation tasks for this account, newest first, optionally "
        "filtered by status or model. Useful to recover a task ID that was lost, to check what "
        "is still queued, or to re-fetch a video URL for a task that finished within the last "
        "24 hours. BytePlus keeps task records for 7 days."
    ),
)
async def seedance_list_tasks(
    status: Annotated[
        str | None,
        Field(
            description=(
                "Filter by state: queued, running, succeeded, failed, cancelled or expired."
            )
        ),
    ] = None,
    model: Annotated[
        str | None,
        Field(description="Filter by model ID or endpoint ID."),
    ] = None,
    page_num: Annotated[int, Field(description="1-based page number.", ge=1)] = 1,
    page_size: Annotated[int, Field(description="Results per page.", ge=1, le=100)] = 20,
) -> ListTasksResult:
    client, _ = await _get_client()
    if status is not None and status not in ALL_STATUSES:
        raise ToolError(
            f"Unsupported status filter {status!r}. Supported values are: "
            f"{', '.join(ALL_STATUSES)}."
        )
    try:
        tasks, total = await client.list_tasks(
            page_num=page_num, page_size=page_size, status=status, model=model
        )
    except SeedanceError as exc:
        raise _fail(exc) from exc
    return ListTasksResult(
        total=total,
        page_num=page_num,
        page_size=page_size,
        tasks=[to_video_result(t) for t in tasks],
    )


def _note_for(status: str | None) -> str | None:
    if status == "succeeded":
        return "video_url is valid for 24 hours - download or surface it now."
    if status in {"queued", "running"}:
        return "Still generating. Call seedance_wait_for_video to block until it finishes."
    if status == "expired":
        return (
            "The task exceeded its expiration window (execution_expires_after) and was "
            "terminated before finishing."
        )
    return None
