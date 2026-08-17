from __future__ import annotations

import httpx
import pytest
import respx
from mcp.server.mcpserver.exceptions import ToolError

from seedance_mcp import server as srv

TASKS = "https://ark.ap-southeast.bytepluses.com/api/v3/contents/generations/tasks"

EXPECTED_TOOLS = {
    "seedance_create_video",
    "seedance_get_video",
    "seedance_wait_for_video",
    "seedance_download_video",
    "seedance_cancel_video",
    "seedance_list_tasks",
}


# The `wired` fixture in conftest.py points the server at a test client.

# -- tool registration -----------------------------------------------------


async def test_all_tools_are_exposed():
    tools = await srv.mcp.list_tools()
    assert {t.name for t in tools} == EXPECTED_TOOLS


async def test_tool_descriptions_guide_the_model():
    tools = {t.name: t for t in await srv.mcp.list_tools()}

    create = tools["seedance_create_video"].description
    assert "ASYNCHRONOUS" in create
    assert "seedance_wait_for_video" in create
    assert "mutually exclusive" in create.lower() or "cannot be combined" in create
    assert "Local VIDEO files cannot be uploaded" in create

    wait = tools["seedance_wait_for_video"].description
    assert "until it succeeds" in wait or "until it succeeds, fails" in wait


async def test_create_tool_exposes_typed_parameters():
    tools = {t.name: t for t in await srv.mcp.list_tools()}
    schema = tools["seedance_create_video"].input_schema
    props = schema["properties"]
    for name in (
        "prompt",
        "first_frame",
        "last_frame",
        "image_references",
        "video_references",
        "audio_references",
        "duration",
        "resolution",
        "ratio",
        "generate_audio",
        "watermark",
        "return_last_frame",
        "omni_reference_task_type",
        "seed",
        "camera_fixed",
        "model",
    ):
        assert name in props, name
    # No free-form JSON blob for Claude to assemble.
    assert schema.get("required", []) == []
    assert props["image_references"]["anyOf"][0]["type"] == "array"


# -- create ----------------------------------------------------------------


@respx.mock
async def test_create_video_returns_structured_task():
    route = respx.post(TASKS).mock(return_value=httpx.Response(200, json={"id": "cgt-abc"}))
    result = await srv.seedance_create_video(
        prompt="A cinematic drone shot over Paris at night",
        duration=10,
        resolution="1080p",
    )
    assert result.task_id == "cgt-abc"
    assert result.model == "dreamina-seedance-2-5-260628"
    assert result.request.task_type == "text_to_video"
    assert result.request.duration == 10
    assert "seedance_wait_for_video" in result.next_step

    sent = route.calls[0].request.read().decode()
    assert '"model":"dreamina-seedance-2-5-260628"' in sent.replace(" ", "")


@respx.mock
async def test_create_video_with_local_reference_image(png):
    route = respx.post(TASKS).mock(return_value=httpx.Response(200, json={"id": "cgt-img"}))
    result = await srv.seedance_create_video(prompt="slow cinematic push-in", first_frame=str(png))
    assert result.request.task_type == "first_frame"
    assert result.request.inlined_files == ["image"]
    body = route.calls[0].request.read().decode()
    assert "data:image/png;base64," in body


async def test_create_video_rejects_unsupported_resolution():
    with pytest.raises(Exception) as exc:
        await srv.seedance_create_video(prompt="x", resolution="4k")
    assert "480p, 720p, 1080p" in str(exc.value)


async def test_create_video_rejects_missing_file():
    with pytest.raises(Exception) as exc:
        await srv.seedance_create_video(prompt="x", first_frame="./assets/person.png")
    assert "does not exist: ./assets/person.png" in str(exc.value)


@respx.mock
async def test_model_override_switches_validation_rules():
    respx.post(TASKS).mock(return_value=httpx.Response(200, json={"id": "cgt-1"}))
    result = await srv.seedance_create_video(prompt="x", seed=7, model="seedance-1-5-pro-251215")
    assert result.request.seed == 7
    # ...while the default 2.5 model still refuses it.
    with pytest.raises(ToolError, match="does not support the seed parameter"):
        await srv.seedance_create_video(prompt="x", seed=7)


# -- get / wait ------------------------------------------------------------


@respx.mock
async def test_get_video_flattens_the_task():
    respx.get(f"{TASKS}/cgt-1").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "cgt-1",
                "status": "succeeded",
                "model": "dreamina-seedance-2-5-260628",
                "content": {"video_url": "https://tos.example/v.mp4"},
                "duration": 10,
                "resolution": "1080p",
                "framespersecond": 24,
            },
        )
    )
    result = await srv.seedance_get_video("cgt-1")
    assert result.status == "succeeded"
    assert result.is_terminal is True
    assert result.video_url == "https://tos.example/v.mp4"
    assert result.duration_seconds == 10
    assert result.fps == 24
    assert "24 hours" in result.note


@respx.mock
async def test_wait_polls_until_success():
    respx.get(f"{TASKS}/cgt-1").mock(
        side_effect=[
            httpx.Response(200, json={"id": "cgt-1", "status": "queued"}),
            httpx.Response(200, json={"id": "cgt-1", "status": "running"}),
            httpx.Response(
                200,
                json={
                    "id": "cgt-1",
                    "status": "succeeded",
                    "content": {"video_url": "https://tos.example/v.mp4"},
                },
            ),
        ]
    )
    result = await srv.seedance_wait_for_video("cgt-1", timeout_seconds=30, poll_interval_seconds=1)
    assert result.status == "succeeded"
    assert result.polls == 3
    assert result.video_url


@respx.mock
async def test_wait_raises_with_byteplus_failure_detail():
    respx.get(f"{TASKS}/cgt-1").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "cgt-1",
                "status": "failed",
                "error": {
                    "code": "InvalidParameter.TaskTypeConstraint",
                    "message": "ratio must be adaptive for video editing",
                },
            },
        )
    )
    with pytest.raises(Exception) as exc:
        await srv.seedance_wait_for_video("cgt-1", timeout_seconds=30, poll_interval_seconds=1)
    message = str(exc.value)
    assert "cgt-1 failed" in message
    assert "InvalidParameter.TaskTypeConstraint" in message


@respx.mock
async def test_wait_can_return_failure_instead_of_raising():
    respx.get(f"{TASKS}/cgt-1").mock(
        return_value=httpx.Response(
            200,
            json={"id": "cgt-1", "status": "failed", "error": {"code": "X", "message": "y"}},
        )
    )
    result = await srv.seedance_wait_for_video(
        "cgt-1", timeout_seconds=30, poll_interval_seconds=1, raise_on_failure=False
    )
    assert result.status == "failed"
    assert result.error_code == "X"


@respx.mock
async def test_wait_timeout_explains_the_task_survives():
    respx.get(f"{TASKS}/cgt-1").mock(
        return_value=httpx.Response(200, json={"id": "cgt-1", "status": "running"})
    )
    with pytest.raises(Exception) as exc:
        await srv.seedance_wait_for_video("cgt-1", timeout_seconds=10, poll_interval_seconds=11)
    assert "still running on BytePlus" in str(exc.value)


# -- cancel / list ---------------------------------------------------------


@respx.mock
async def test_cancel_video():
    route = respx.delete(f"{TASKS}/cgt-1").mock(return_value=httpx.Response(200, json={}))
    result = await srv.seedance_cancel_video("cgt-1")
    assert route.called
    assert result.cancelled is True
    assert "queued" in result.note


@respx.mock
async def test_list_tasks():
    respx.get(TASKS).mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {"id": "cgt-1", "status": "succeeded", "content": {"video_url": "https://a"}},
                    {"id": "cgt-2", "status": "running"},
                ],
                "total": 2,
            },
        )
    )
    result = await srv.seedance_list_tasks(status="succeeded")
    assert result.total == 2
    assert [t.task_id for t in result.tasks] == ["cgt-1", "cgt-2"]
    assert result.tasks[0].video_url == "https://a"


async def test_list_tasks_rejects_bad_status():
    with pytest.raises(Exception) as exc:
        await srv.seedance_list_tasks(status="done")
    assert "queued, running, succeeded" in str(exc.value)
