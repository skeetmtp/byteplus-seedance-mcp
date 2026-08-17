"""Request serialization checked against the documented BytePlus schema."""

from __future__ import annotations

import pytest

from seedance_mcp.capabilities import (
    SEEDANCE_1_0_PRO,
    SEEDANCE_1_5_PRO,
    SEEDANCE_2_0,
    SEEDANCE_2_5,
    capabilities_for,
)
from seedance_mcp.errors import ParameterValidationError
from seedance_mcp.payload import build_create_payload

MODEL = "dreamina-seedance-2-5-260628"


def build(**kwargs):
    kwargs.setdefault("caps", SEEDANCE_2_5)
    kwargs.setdefault("model", MODEL)
    return build_create_payload(**kwargs)


# -- model resolution ------------------------------------------------------


@pytest.mark.parametrize(
    ("model_id", "expected"),
    [
        ("dreamina-seedance-2-5-260628", SEEDANCE_2_5),
        ("seedance-2-5", SEEDANCE_2_5),
        ("seedance-2-0-260128", SEEDANCE_2_0),
        ("seedance-1-5-pro-251215", SEEDANCE_1_5_PRO),
        ("seedance-1-0-pro-250528", SEEDANCE_1_0_PRO),
    ],
)
def test_capabilities_resolve_by_prefix(model_id, expected):
    assert capabilities_for(model_id).profile == expected.profile


def test_unknown_model_falls_back_to_permissive():
    caps = capabilities_for("ep-20260817-abcdef")
    assert caps.strict is False


def test_profile_override_wins():
    assert capabilities_for("ep-123", "seedance-2.0").profile == "seedance-2.0"


def test_bad_profile_override_lists_valid_values():
    with pytest.raises(KeyError) as exc:
        capabilities_for("ep-123", "seedance-9")
    assert "seedance-2.5" in str(exc.value)


# -- serialization ---------------------------------------------------------


def test_text_to_video_matches_documented_shape():
    body, echo = build(prompt="A cinematic drone shot over Paris at night", duration=10)
    assert body == {
        "model": MODEL,
        "content": [
            {"type": "text", "text": "A cinematic drone shot over Paris at night"},
        ],
        "duration": 10,
    }
    assert echo.task_type == "text_to_video"


def test_first_and_last_frame_roles(png):
    body, echo = build(prompt="push in", first_frame=str(png), last_frame=str(png))
    parts = body["content"]
    assert parts[0]["type"] == "text"
    assert parts[1]["type"] == "image_url"
    assert parts[1]["role"] == "first_frame"
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert parts[2]["role"] == "last_frame"
    assert echo.task_type == "first_last_frame"


def test_omni_reference_roles(png, wav):
    body, echo = build(
        prompt="@Image 1 dances to @Audio 1",
        image_references=[str(png)],
        video_references=["https://cdn.example.com/clip.mp4"],
        audio_references=[str(wav)],
    )
    roles = [p.get("role") for p in body["content"] if p["type"] != "text"]
    assert roles == ["reference_image", "reference_video", "reference_audio"]
    types = [p["type"] for p in body["content"]]
    assert types == ["text", "image_url", "video_url", "audio_url"]
    assert echo.task_type == "omni_reference"
    assert (echo.reference_images, echo.reference_videos, echo.reference_audios) == (1, 1, 1)


def test_only_explicit_parameters_are_sent():
    body, _ = build(prompt="hi", resolution="1080p", generate_audio=False)
    assert set(body) == {"model", "content", "resolution", "generate_audio"}


def test_optional_scalars_serialize():
    body, _ = build(
        prompt="hi",
        ratio="21:9",
        watermark=True,
        return_last_frame=True,
        service_tier="flex",
        callback_url="https://example.com/hook",
    )
    assert body["ratio"] == "21:9"
    assert body["watermark"] is True
    assert body["return_last_frame"] is True
    assert body["service_tier"] == "flex"
    assert body["callback_url"] == "https://example.com/hook"


def test_audio_only_input_allowed_on_2_5(wav):
    body, echo = build(audio_references=[str(wav)])
    assert echo.task_type == "omni_reference"
    assert body["content"][0]["type"] == "audio_url"


# -- validation ------------------------------------------------------------


def test_audio_only_rejected_on_2_0(wav):
    with pytest.raises(ParameterValidationError) as exc:
        build(caps=SEEDANCE_2_0, audio_references=[str(wav)])
    assert "audio-only" in str(exc.value)


def test_frames_and_references_are_mutually_exclusive(png):
    with pytest.raises(ParameterValidationError) as exc:
        build(first_frame=str(png), image_references=[str(png)])
    assert "mutually exclusive" in str(exc.value)


def test_last_frame_requires_first_frame(png):
    with pytest.raises(ParameterValidationError) as exc:
        build(last_frame=str(png))
    assert "requires first_frame" in str(exc.value)


def test_nothing_to_generate_from():
    with pytest.raises(ParameterValidationError) as exc:
        build()
    assert "Nothing to generate from" in str(exc.value)


def test_invalid_resolution_lists_supported_values():
    with pytest.raises(ParameterValidationError) as exc:
        build(prompt="x", resolution="4k")
    message = str(exc.value)
    assert "rejected resolution '4k'" in message
    assert "480p, 720p, 1080p" in message


def test_4k_is_valid_on_seedance_2_0():
    body, _ = build(caps=SEEDANCE_2_0, prompt="x", resolution="4k")
    assert body["resolution"] == "4k"


def test_invalid_ratio_lists_supported_values():
    with pytest.raises(ParameterValidationError) as exc:
        build(prompt="x", ratio="2:1")
    assert "16:9" in str(exc.value)


@pytest.mark.parametrize("duration", [3, 31, 0])
def test_out_of_range_duration_rejected(duration):
    with pytest.raises(ParameterValidationError) as exc:
        build(prompt="x", duration=duration)
    assert "4-30" in str(exc.value)


def test_auto_duration_allowed_on_2_5():
    body, _ = build(prompt="x", duration=-1)
    assert body["duration"] == -1


def test_auto_duration_rejected_on_1_0_pro():
    with pytest.raises(ParameterValidationError):
        build(caps=SEEDANCE_1_0_PRO, model="seedance-1-0-pro-250528", prompt="x", duration=-1)


def test_seed_rejected_on_2_5():
    with pytest.raises(ParameterValidationError) as exc:
        build(prompt="x", seed=42)
    assert "does not support the seed parameter" in str(exc.value)


def test_seed_accepted_on_1_5_pro():
    body, _ = build(caps=SEEDANCE_1_5_PRO, model="seedance-1-5-pro-251215", prompt="x", seed=42)
    assert body["seed"] == 42


def test_camera_fixed_rejected_on_2_5():
    with pytest.raises(ParameterValidationError) as exc:
        build(prompt="x", camera_fixed=True)
    assert "camera_fixed" in str(exc.value)


def test_too_many_reference_images(png):
    with pytest.raises(ParameterValidationError) as exc:
        build(prompt="x", image_references=[str(png)] * 31)
    assert "at most 30" in str(exc.value)


def test_reference_images_rejected_on_1_5_pro(png):
    with pytest.raises(ParameterValidationError) as exc:
        build(caps=SEEDANCE_1_5_PRO, model="seedance-1-5-pro", image_references=[str(png)])
    assert "does not support image_references" in str(exc.value)


def test_edit_task_requires_adaptive_ratio_and_auto_duration():
    kwargs = dict(
        prompt="remove the background music from @Video 1",
        video_references=["https://cdn.example.com/a.mp4"],
        omni_reference_task_type="edit",
    )
    with pytest.raises(ParameterValidationError) as exc:
        build(**kwargs, ratio="16:9")
    assert "adaptive" in str(exc.value)

    with pytest.raises(ParameterValidationError) as exc:
        build(**kwargs, duration=10)
    assert "duration -1" in str(exc.value)

    body, _ = build(**kwargs, ratio="adaptive", duration=-1)
    assert body["omni_reference_task_type"] == "edit"


def test_extend_task_requires_adaptive_ratio_only():
    body, _ = build(
        prompt="continue @Video 1",
        video_references=["https://cdn.example.com/a.mp4"],
        omni_reference_task_type="extend",
        duration=8,
    )
    assert body["duration"] == 8


def test_omni_task_type_needs_reference_media():
    with pytest.raises(ParameterValidationError) as exc:
        build(prompt="x", omni_reference_task_type="auto")
    assert "only applies to omni reference-to-video" in str(exc.value)


def test_omni_task_type_rejected_on_older_models():
    with pytest.raises(ParameterValidationError) as exc:
        build(caps=SEEDANCE_2_0, prompt="x", omni_reference_task_type="auto")
    assert "Seedance 2.5 parameter" in str(exc.value)


def test_invalid_omni_task_type_value():
    with pytest.raises(ParameterValidationError) as exc:
        build(
            prompt="x",
            video_references=["https://cdn.example.com/a.mp4"],
            omni_reference_task_type="remix",
        )
    assert "auto, edit, extend" in str(exc.value)


def test_first_frame_task_requires_adaptive_ratio_on_2_5(png):
    with pytest.raises(ParameterValidationError) as exc:
        build(first_frame=str(png), ratio="9:16")
    assert "adaptive" in str(exc.value)


def test_local_video_reference_is_rejected_with_guidance(mp4):
    with pytest.raises(Exception) as exc:
        build(prompt="x", video_references=[str(mp4)])
    assert "cannot be uploaded" in str(exc.value)
