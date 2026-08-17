"""Validation and request-body construction for a video generation task.

Kept apart from :mod:`server` so the wire format can be tested directly against
the documented schema without going through MCP.
"""

from __future__ import annotations

from typing import Any

from .capabilities import OMNI_TASK_TYPES, ModelCapabilities
from .errors import ParameterValidationError
from .media import ResolvedMedia, check_request_size, resolve_media
from .models import SubmittedRequest

TaskType = str  # text_to_video | first_frame | first_last_frame | omni_reference


def _reject(parameter: str, value: Any, allowed: tuple[str, ...] | str, model_label: str) -> None:
    allowed_text = allowed if isinstance(allowed, str) else ", ".join(allowed)
    raise ParameterValidationError(
        f"Seedance API rejected {parameter} {value!r} for {model_label}. "
        f"Supported values are: {allowed_text}.",
        parameter=parameter,
    )


def build_create_payload(
    *,
    caps: ModelCapabilities,
    model: str,
    prompt: str | None = None,
    image_references: list[str] | None = None,
    first_frame: str | None = None,
    last_frame: str | None = None,
    video_references: list[str] | None = None,
    audio_references: list[str] | None = None,
    duration: int | None = None,
    resolution: str | None = None,
    ratio: str | None = None,
    generate_audio: bool | None = None,
    watermark: bool | None = None,
    return_last_frame: bool | None = None,
    omni_reference_task_type: str | None = None,
    seed: int | None = None,
    camera_fixed: bool | None = None,
    callback_url: str | None = None,
    service_tier: str | None = None,
    priority: int | None = None,
    execution_expires_after: int | None = None,
    safety_identifier: str | None = None,
    allow_insecure_http: bool = False,
    max_request_bytes: int = 64 * 1024 * 1024,
) -> tuple[dict[str, Any], SubmittedRequest]:
    """Validate the tool arguments and return ``(request_body, echo)``."""
    images = [ref for ref in (image_references or []) if ref and ref.strip()]
    videos = [ref for ref in (video_references or []) if ref and ref.strip()]
    audios = [ref for ref in (audio_references or []) if ref and ref.strip()]
    prompt = (prompt or "").strip() or None

    task_type = _classify(
        prompt=prompt,
        images=images,
        videos=videos,
        audios=audios,
        first_frame=first_frame,
        last_frame=last_frame,
        caps=caps,
    )

    _check_counts(caps, images, videos, audios, task_type)
    _check_output_params(
        caps=caps,
        task_type=task_type,
        duration=duration,
        resolution=resolution,
        ratio=ratio,
        generate_audio=generate_audio,
        seed=seed,
        camera_fixed=camera_fixed,
        omni_reference_task_type=omni_reference_task_type,
    )

    resolved: list[ResolvedMedia] = []
    content: list[dict[str, Any]] = []

    if prompt:
        content.append({"type": "text", "text": prompt})

    def add(reference: str, kind: str, role: str | None) -> None:
        media = resolve_media(reference, kind, allow_insecure_http=allow_insecure_http)  # type: ignore[arg-type]
        resolved.append(media)
        key = f"{kind}_url"
        part: dict[str, Any] = {"type": key, key: {"url": media.url}}
        if role:
            part["role"] = role
        content.append(part)

    if first_frame:
        add(first_frame, "image", "first_frame")
    if last_frame:
        add(last_frame, "image", "last_frame")
    for ref in images:
        add(ref, "image", "reference_image")
    for ref in videos:
        add(ref, "video", "reference_video")
    for ref in audios:
        add(ref, "audio", "reference_audio")

    check_request_size(resolved, max_request_bytes)

    body: dict[str, Any] = {"model": model, "content": content}
    for key, value in (
        ("duration", duration),
        ("resolution", resolution),
        ("ratio", ratio),
        ("generate_audio", generate_audio),
        ("watermark", watermark),
        ("return_last_frame", return_last_frame),
        ("omni_reference_task_type", omni_reference_task_type),
        ("seed", seed),
        ("camera_fixed", camera_fixed),
        ("callback_url", callback_url),
        ("service_tier", service_tier),
        ("priority", priority),
        ("execution_expires_after", execution_expires_after),
        ("safety_identifier", safety_identifier),
    ):
        if value is not None:
            body[key] = value

    echo = SubmittedRequest(
        model=model,
        prompt=prompt,
        resolution=resolution,
        ratio=ratio,
        duration=duration,
        generate_audio=generate_audio,
        watermark=watermark,
        seed=seed,
        camera_fixed=camera_fixed,
        omni_reference_task_type=omni_reference_task_type,
        return_last_frame=return_last_frame,
        service_tier=service_tier,
        task_type=task_type,
        reference_images=len(images),
        reference_videos=len(videos),
        reference_audios=len(audios),
        inlined_files=[m.kind for m in resolved if m.origin == "local-file"],
    )
    return body, echo


def _classify(
    *,
    prompt: str | None,
    images: list[str],
    videos: list[str],
    audios: list[str],
    first_frame: str | None,
    last_frame: str | None,
    caps: ModelCapabilities,
) -> TaskType:
    frames_given = bool(first_frame or last_frame)
    refs_given = bool(images or videos or audios)

    if frames_given and refs_given:
        raise ParameterValidationError(
            "first_frame/last_frame and reference media (image_references, "
            "video_references, audio_references) are mutually exclusive: BytePlus treats "
            "image-to-video and omni reference-to-video as different task types and "
            "rejects a mix.",
            hint=(
                "To anchor an omni reference task on a specific opening image, pass it in "
                "image_references and describe it in the prompt (for example "
                "'open on @Image 1'). For an exact first frame, use first_frame alone."
            ),
        )

    if last_frame and not first_frame:
        raise ParameterValidationError(
            "last_frame requires first_frame: the API needs both images for a "
            "first-and-last-frame task.",
            parameter="last_frame",
        )

    if frames_given:
        if last_frame:
            if not caps.supports_last_frame:
                raise ParameterValidationError(
                    f"{caps.label} does not support last_frame (first-and-last-frame generation).",
                    parameter="last_frame",
                )
            return "first_last_frame"
        if not caps.supports_first_frame:
            raise ParameterValidationError(
                f"{caps.label} does not support image-to-video.", parameter="first_frame"
            )
        return "first_frame"

    if refs_given:
        if not images and not videos and audios and not caps.supports_audio_only:
            raise ParameterValidationError(
                f"{caps.label} does not accept audio-only input; include at least one "
                "reference image or reference video alongside the audio.",
                parameter="audio_references",
            )
        return "omni_reference"

    if not prompt:
        raise ParameterValidationError(
            "Nothing to generate from: supply a prompt, or a first_frame image, or at "
            "least one reference image/video/audio.",
            parameter="prompt",
        )
    return "text_to_video"


def _check_counts(
    caps: ModelCapabilities,
    images: list[str],
    videos: list[str],
    audios: list[str],
    task_type: TaskType,
) -> None:
    if task_type != "omni_reference":
        return
    for name, refs, limit in (
        ("image_references", images, caps.max_reference_images),
        ("video_references", videos, caps.max_reference_videos),
        ("audio_references", audios, caps.max_reference_audios),
    ):
        if refs and limit == 0:
            raise ParameterValidationError(f"{caps.label} does not support {name}.", parameter=name)
        if len(refs) > limit:
            raise ParameterValidationError(
                f"{caps.label} accepts at most {limit} {name}, got {len(refs)}.",
                parameter=name,
            )


def _check_output_params(
    *,
    caps: ModelCapabilities,
    task_type: TaskType,
    duration: int | None,
    resolution: str | None,
    ratio: str | None,
    generate_audio: bool | None,
    seed: int | None,
    camera_fixed: bool | None,
    omni_reference_task_type: str | None,
) -> None:
    if resolution is not None and resolution not in caps.resolutions:
        _reject("resolution", resolution, caps.resolutions, caps.label)

    if ratio is not None and ratio not in caps.ratios:
        _reject("ratio", ratio, caps.ratios, caps.label)

    if duration is not None:
        if duration == -1:
            if not caps.allows_auto_duration:
                raise ParameterValidationError(
                    f"{caps.label} does not support duration -1 (automatic length). "
                    f"Supported durations: {caps.min_duration}-{caps.max_duration} seconds.",
                    parameter="duration",
                )
        elif not caps.min_duration <= duration <= caps.max_duration:
            raise ParameterValidationError(
                f"Seedance API rejected duration {duration} for {caps.label}. "
                f"Supported values are: {caps.duration_help()} seconds.",
                parameter="duration",
            )

    if generate_audio is not None and not caps.supports_generate_audio and caps.strict:
        raise ParameterValidationError(
            f"{caps.label} cannot generate audio; omit generate_audio.",
            parameter="generate_audio",
        )

    if seed is not None:
        if not caps.supports_seed:
            raise ParameterValidationError(
                f"{caps.label} does not support the seed parameter. The current BytePlus "
                "reference lists seed as supported by Seedance 1.5 pro, 1.0 pro and "
                "1.0 pro fast only.",
                parameter="seed",
            )
        if not -1 <= seed <= 2147483647:
            raise ParameterValidationError(
                f"seed must be in [-1, 2147483647], got {seed}.", parameter="seed"
            )

    if camera_fixed is not None and not caps.supports_camera_fixed:
        raise ParameterValidationError(
            f"{caps.label} does not support camera_fixed. The current BytePlus reference "
            "lists it for Seedance 1.5 pro, 1.0 pro and 1.0 pro fast only; on 2.x models, "
            "express camera behaviour in the prompt instead (for example 'locked-off "
            "static shot').",
            parameter="camera_fixed",
        )

    if omni_reference_task_type is not None:
        if not caps.supports_omni_task_type:
            raise ParameterValidationError(
                f"{caps.label} does not support omni_reference_task_type; it is a "
                "Seedance 2.5 parameter.",
                parameter="omni_reference_task_type",
            )
        if omni_reference_task_type not in OMNI_TASK_TYPES:
            _reject(
                "omni_reference_task_type", omni_reference_task_type, OMNI_TASK_TYPES, caps.label
            )
        if task_type != "omni_reference":
            raise ParameterValidationError(
                "omni_reference_task_type only applies to omni reference-to-video tasks, "
                "which need at least one image_references/video_references/audio_references "
                "entry.",
                parameter="omni_reference_task_type",
            )
        if omni_reference_task_type in {"edit", "extend"} and ratio not in (None, "adaptive"):
            raise ParameterValidationError(
                f"Video {omni_reference_task_type} tasks require ratio 'adaptive'; the "
                "output keeps the source video's aspect ratio.",
                parameter="ratio",
            )
        if omni_reference_task_type == "edit" and duration not in (None, -1):
            raise ParameterValidationError(
                "Video editing tasks require duration -1; the output keeps the source "
                "video's duration.",
                parameter="duration",
            )

    # Seedance 2.5 forces adaptive framing when the output must match an input image.
    if (
        caps.supports_omni_task_type
        and task_type in {"first_frame", "first_last_frame"}
        and ratio not in (None, "adaptive")
    ):
        raise ParameterValidationError(
            f"{caps.label} requires ratio 'adaptive' for first-frame / first-and-last-frame "
            "tasks; the output keeps the first frame's aspect ratio.",
            parameter="ratio",
        )
