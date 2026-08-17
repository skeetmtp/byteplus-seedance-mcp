from __future__ import annotations

import httpx
import pytest
import respx

from seedance_mcp.client import ArkClient
from seedance_mcp.errors import ArkAPIError, RateLimitError

TASKS = "https://ark.ap-southeast.bytepluses.com/api/v3/contents/generations/tasks"


@pytest.fixture
async def client(config):
    async with ArkClient(config) as c:
        yield c


@respx.mock
async def test_create_task_sends_bearer_auth_and_returns_id(client, config):
    route = respx.post(TASKS).mock(return_value=httpx.Response(200, json={"id": "cgt-123"}))
    task_id = await client.create_task({"model": "m", "content": []})
    assert task_id == "cgt-123"
    request = route.calls[0].request
    assert request.headers["authorization"] == f"Bearer {config.api_key}"
    assert request.headers["content-type"] == "application/json"


@respx.mock
async def test_get_task_parses_success_payload(client):
    respx.get(f"{TASKS}/cgt-1").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "cgt-1",
                "model": "dreamina-seedance-2-5-260628",
                "status": "succeeded",
                "content": {"video_url": "https://tos.example/v.mp4"},
                "duration": 10,
                "resolution": "1080p",
                "ratio": "16:9",
                "framespersecond": 24,
                "usage": {"completion_tokens": 100, "total_tokens": 100},
                "some_new_field": "kept",
            },
        )
    )
    task = await client.get_task("cgt-1")
    assert task.status == "succeeded"
    assert task.content.video_url == "https://tos.example/v.mp4"
    assert task.usage.total_tokens == 100
    # Unknown fields survive rather than breaking validation.
    assert task.model_extra["some_new_field"] == "kept"


@respx.mock
async def test_list_tasks_sends_documented_query_params(client):
    route = respx.get(TASKS).mock(
        return_value=httpx.Response(200, json={"items": [{"id": "cgt-1"}], "total": 1})
    )
    tasks, total = await client.list_tasks(page_num=2, page_size=5, status="succeeded")
    assert [t.id for t in tasks] == ["cgt-1"]
    assert total == 1
    params = route.calls[0].request.url.params
    assert params["page_num"] == "2"
    assert params["page_size"] == "5"
    assert params["filter.status"] == "succeeded"


@respx.mock
async def test_delete_task_issues_delete(client):
    route = respx.delete(f"{TASKS}/cgt-1").mock(return_value=httpx.Response(200, json={}))
    await client.delete_task("cgt-1")
    assert route.called


@respx.mock
async def test_byteplus_error_envelope_is_parsed(client):
    respx.post(TASKS).mock(
        return_value=httpx.Response(
            400,
            json={
                "error": {
                    "code": "InvalidParameter",
                    "message": "duration is invalid",
                    "param": "duration",
                    "type": "BadRequest",
                }
            },
            headers={"x-request-id": "req-9"},
        )
    )
    with pytest.raises(ArkAPIError) as exc:
        await client.create_task({})
    err = exc.value
    assert err.status_code == 400
    assert err.code == "InvalidParameter"
    assert err.param == "duration"
    assert err.request_id == "req-9"
    assert "duration is invalid" in str(err)


@respx.mock
async def test_rate_limit_reports_retry_after(client):
    respx.get(f"{TASKS}/cgt-1").mock(
        return_value=httpx.Response(
            429,
            json={"error": {"code": "RateLimitExceeded", "message": "too many requests"}},
            headers={"retry-after": "7"},
        )
    )
    with pytest.raises(RateLimitError) as exc:
        await client.get_task("cgt-1")
    assert exc.value.retry_after == 7
    assert "HTTP 429" in str(exc.value)
    assert "Retry after approximately 7 seconds" in str(exc.value)


@respx.mock
async def test_retries_then_succeeds_on_429(client):
    route = respx.get(f"{TASKS}/cgt-1").mock(
        side_effect=[
            httpx.Response(429, headers={"retry-after": "0"}, json={}),
            httpx.Response(200, json={"id": "cgt-1", "status": "running"}),
        ]
    )
    task = await client.get_task("cgt-1")
    assert task.status == "running"
    assert route.call_count == 2


@respx.mock
async def test_retries_5xx_on_idempotent_get(client):
    route = respx.get(f"{TASKS}/cgt-1").mock(
        side_effect=[
            httpx.Response(503, json={}),
            httpx.Response(200, json={"id": "cgt-1", "status": "queued"}),
        ]
    )
    assert (await client.get_task("cgt-1")).status == "queued"
    assert route.call_count == 2


@respx.mock
async def test_does_not_retry_5xx_on_create_to_avoid_duplicate_tasks(client):
    route = respx.post(TASKS).mock(return_value=httpx.Response(500, json={}))
    with pytest.raises(ArkAPIError):
        await client.create_task({})
    assert route.call_count == 1


@respx.mock
async def test_gives_up_after_max_retries(client, config):
    route = respx.get(f"{TASKS}/cgt-1").mock(
        return_value=httpx.Response(503, json={"error": {"message": "unavailable"}})
    )
    with pytest.raises(ArkAPIError):
        await client.get_task("cgt-1")
    assert route.call_count == config.max_retries + 1


@respx.mock
async def test_connect_errors_are_retried(client):
    route = respx.get(f"{TASKS}/cgt-1").mock(
        side_effect=[
            httpx.ConnectError("boom"),
            httpx.Response(200, json={"id": "cgt-1", "status": "queued"}),
        ]
    )
    assert (await client.get_task("cgt-1")).id == "cgt-1"
    assert route.call_count == 2


@respx.mock
async def test_post_timeout_warns_the_task_may_exist(client):
    respx.post(TASKS).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(ArkAPIError) as exc:
        await client.create_task({})
    assert "seedance_list_tasks" in str(exc.value)


@respx.mock
async def test_api_key_never_leaks_into_error_messages(client, config):
    respx.get(f"{TASKS}/cgt-1").mock(
        return_value=httpx.Response(
            401,
            json={
                "error": {
                    "message": f"invalid credential Bearer {config.api_key} for account",
                    "code": "AuthenticationError",
                }
            },
        )
    )
    with pytest.raises(ArkAPIError) as exc:
        await client.get_task("cgt-1")
    text = str(exc.value)
    assert config.api_key not in text
    assert "REDACTED" in text
    assert "BYTEPLUS_API_KEY" in text


@respx.mock
async def test_html_error_body_is_truncated(client):
    respx.get(f"{TASKS}/cgt-1").mock(
        return_value=httpx.Response(400, text="<html>" + "x" * 5000 + "</html>")
    )
    with pytest.raises(ArkAPIError) as exc:
        await client.get_task("cgt-1")
    assert len(str(exc.value)) < 700


@respx.mock
async def test_missing_id_in_create_response_is_an_error(client):
    respx.post(TASKS).mock(return_value=httpx.Response(200, json={"unexpected": True}))
    with pytest.raises(ArkAPIError) as exc:
        await client.create_task({})
    assert "did not contain a task id" in str(exc.value)


@respx.mock
async def test_404_points_at_task_id_and_region(client):
    respx.get(f"{TASKS}/nope").mock(
        return_value=httpx.Response(404, json={"error": {"message": "not found"}})
    )
    with pytest.raises(ArkAPIError) as exc:
        await client.get_task("nope")
    assert "BYTEPLUS_BASE_URL" in str(exc.value)
