"""Typed request/response models.

``ArkTask`` mirrors the response of "Retrieve a video generation task"; the
``*Result`` models are what the MCP tools hand back to Claude as structured
content. Unknown fields are preserved rather than dropped, so a new BytePlus
response field does not break the server.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# "model" is inside pydantic's default protected namespace; the API uses it.
_ARK = ConfigDict(extra="allow", protected_namespaces=())


class ArkTaskContent(BaseModel):
    model_config = _ARK

    video_url: str | None = None
    last_frame_url: str | None = None


class ArkTaskError(BaseModel):
    model_config = _ARK

    code: str | None = None
    message: str | None = None


class ArkTaskUsage(BaseModel):
    model_config = _ARK

    completion_tokens: int | None = None
    total_tokens: int | None = None


class ArkTask(BaseModel):
    """A video generation task as returned by ModelArk."""

    model_config = _ARK

    id: str
    model: str | None = None
    status: str | None = None
    content: ArkTaskContent | None = None
    error: ArkTaskError | None = None
    created_at: int | None = None
    updated_at: int | None = None
    duration: int | None = None
    frames: int | None = None
    framespersecond: int | None = None
    ratio: str | None = None
    resolution: str | None = None
    seed: int | None = None
    generate_audio: bool | None = None
    service_tier: str | None = None
    priority: int | None = None
    execution_expires_after: int | None = None
    usage: ArkTaskUsage | None = None


class SubmittedRequest(BaseModel):
    """Echo of the parameters actually sent, so Claude can report them back."""

    model_config = ConfigDict(protected_namespaces=())

    model: str
    prompt: str | None = None
    resolution: str | None = None
    ratio: str | None = None
    duration: int | None = None
    generate_audio: bool | None = None
    watermark: bool | None = None
    seed: int | None = None
    camera_fixed: bool | None = None
    omni_reference_task_type: str | None = None
    return_last_frame: bool | None = None
    service_tier: str | None = None
    task_type: str = Field(
        description=(
            "Task shape inferred from the supplied media: text_to_video, "
            "first_frame, first_last_frame, or omni_reference."
        )
    )
    reference_images: int = 0
    reference_videos: int = 0
    reference_audios: int = 0
    inlined_files: list[str] = Field(default_factory=list)


class CreateVideoResult(BaseModel):
    """Return type of ``seedance_create_video``."""

    model_config = ConfigDict(protected_namespaces=())

    task_id: str
    status: str = Field(description="Task state at submission time; always pending server-side.")
    model: str
    request: SubmittedRequest
    next_step: str


class VideoResult(BaseModel):
    """Return type of ``seedance_get_video`` and ``seedance_wait_for_video``."""

    model_config = ConfigDict(protected_namespaces=())

    task_id: str
    status: Literal["queued", "running", "succeeded", "failed", "cancelled", "expired", "unknown"]
    is_terminal: bool
    model: str | None = None
    video_url: str | None = Field(
        default=None, description="Valid for 24 hours; Seedance 2.5 URLs allow 100 downloads."
    )
    last_frame_url: str | None = None
    duration_seconds: int | None = None
    resolution: str | None = None
    ratio: str | None = None
    fps: int | None = None
    frames: int | None = None
    generate_audio: bool | None = None
    seed: int | None = None
    created_at: int | None = None
    updated_at: int | None = None
    total_tokens: int | None = None
    error_code: str | None = None
    error_message: str | None = None
    #: Present on wait results.
    waited_seconds: float | None = None
    polls: int | None = None
    note: str | None = None


class ListTasksResult(BaseModel):
    """Return type of ``seedance_list_tasks``."""

    total: int | None = None
    page_num: int
    page_size: int
    tasks: list[VideoResult]


class DownloadResult(BaseModel):
    """Return type of ``seedance_download_video``."""

    task_id: str | None = None
    file_path: str = Field(description="Absolute path of the saved video.")
    bytes_written: int
    size_mb: float
    last_frame_path: str | None = None
    #: Source URL with its signature query string stripped, for readability.
    source: str
    duration_seconds: int | None = None
    resolution: str | None = None
    note: str | None = None


class CancelVideoResult(BaseModel):
    """Return type of ``seedance_cancel_video``."""

    task_id: str
    cancelled: bool
    note: str


def to_video_result(task: ArkTask, **extra: Any) -> VideoResult:
    """Flatten an :class:`ArkTask` into the shape returned to Claude."""
    from .capabilities import TERMINAL_STATUSES

    status = task.status if task.status in {*TERMINAL_STATUSES, "queued", "running"} else "unknown"
    content = task.content or ArkTaskContent()
    err = task.error or ArkTaskError()
    return VideoResult(
        task_id=task.id,
        status=status,  # type: ignore[arg-type]
        is_terminal=status in TERMINAL_STATUSES,
        model=task.model,
        video_url=content.video_url,
        last_frame_url=content.last_frame_url,
        duration_seconds=task.duration,
        resolution=task.resolution,
        ratio=task.ratio,
        fps=task.framespersecond,
        frames=task.frames,
        generate_audio=task.generate_audio,
        seed=task.seed,
        created_at=task.created_at,
        updated_at=task.updated_at,
        total_tokens=task.usage.total_tokens if task.usage else None,
        error_code=err.code,
        error_message=err.message,
        **extra,
    )
