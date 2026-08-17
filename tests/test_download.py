from __future__ import annotations

import httpx
import pytest
import respx
from mcp.server.mcpserver.exceptions import ToolError

from seedance_mcp import server as srv
from seedance_mcp.client import download_to_path
from seedance_mcp.errors import DownloadError
from seedance_mcp.media import resolve_output_path

TASKS = "https://ark.ap-southeast.bytepluses.com/api/v3/contents/generations/tasks"
CDN = "https://ark-acg-ap-southeast-1.tos-ap-southeast-1.volces.com"
VIDEO_URL = f"{CDN}/dreamina-seedance-2-5/cgt-1.mp4?X-Tos-Signature=abc&X-Tos-Expires=86400"
FRAME_URL = f"{CDN}/dreamina-seedance-2-5/cgt-1.png?X-Tos-Signature=abc"
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x11" * 4096


def succeeded_task(**extra):
    return {
        "id": "cgt-1",
        "status": "succeeded",
        "model": "dreamina-seedance-2-5-260628",
        "content": {"video_url": VIDEO_URL, **extra.pop("content", {})},
        "duration": 4,
        "resolution": "480p",
        **extra,
    }


# -- host allowlist --------------------------------------------------------


async def test_refuses_non_byteplus_host(tmp_path):
    with pytest.raises(DownloadError) as exc:
        await download_to_path("https://evil.example.com/x.mp4", tmp_path / "a.mp4")
    assert "only fetches BytePlus-hosted" in str(exc.value)


async def test_refuses_plaintext_http(tmp_path):
    with pytest.raises(DownloadError) as exc:
        await download_to_path(f"http{CDN[5:]}/x.mp4", tmp_path / "a.mp4")
    assert "https" in str(exc.value)


@respx.mock
async def test_accepts_bytepluses_host(tmp_path):
    url = "https://ark-content.tos-ap-southeast-1.bytepluses.com/v.mp4"
    respx.get(url).mock(return_value=httpx.Response(200, content=MP4))
    assert await download_to_path(url, tmp_path / "a.mp4") == len(MP4)


# -- streaming behaviour ---------------------------------------------------


@respx.mock
async def test_no_authorization_header_is_sent_to_storage(tmp_path):
    route = respx.get(VIDEO_URL).mock(return_value=httpx.Response(200, content=MP4))
    await download_to_path(VIDEO_URL, tmp_path / "a.mp4")
    # The pre-signed URL needs no auth; sending the ModelArk key here would leak it.
    assert "authorization" not in route.calls[0].request.headers


@respx.mock
async def test_expired_url_explains_the_24_hour_window(tmp_path):
    respx.get(VIDEO_URL).mock(return_value=httpx.Response(403, text="expired"))
    with pytest.raises(DownloadError) as exc:
        await download_to_path(VIDEO_URL, tmp_path / "a.mp4")
    assert "24 hours" in str(exc.value)
    assert "100" in str(exc.value)


@respx.mock
async def test_partial_file_is_cleaned_up_on_failure(tmp_path):
    respx.get(VIDEO_URL).mock(side_effect=httpx.ReadError("dropped"))
    target = tmp_path / "a.mp4"
    with pytest.raises(DownloadError):
        await download_to_path(VIDEO_URL, target)
    assert not target.exists()
    assert list(tmp_path.iterdir()) == []


@respx.mock
async def test_size_cap_aborts_and_leaves_no_file(tmp_path):
    respx.get(VIDEO_URL).mock(return_value=httpx.Response(200, content=MP4))
    target = tmp_path / "a.mp4"
    with pytest.raises(DownloadError) as exc:
        await download_to_path(VIDEO_URL, target, max_bytes=100)
    assert "cap" in str(exc.value)
    assert not target.exists()


@respx.mock
async def test_declared_content_length_over_cap_is_refused(tmp_path):
    respx.get(VIDEO_URL).mock(
        return_value=httpx.Response(200, content=MP4, headers={"content-length": str(len(MP4))})
    )
    with pytest.raises(DownloadError) as exc:
        await download_to_path(VIDEO_URL, tmp_path / "a.mp4", max_bytes=10)
    assert "over the" in str(exc.value)


@respx.mock
async def test_empty_body_rejected(tmp_path):
    respx.get(VIDEO_URL).mock(return_value=httpx.Response(200, content=b""))
    with pytest.raises(DownloadError) as exc:
        await download_to_path(VIDEO_URL, tmp_path / "a.mp4")
    assert "empty file" in str(exc.value)


# -- output path resolution ------------------------------------------------


def test_default_path_uses_task_id_and_url_suffix(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = resolve_output_path(None, default_stem="cgt-1", url=VIDEO_URL, overwrite=False)
    assert path == (tmp_path / "cgt-1.mp4").resolve()


def test_mov_suffix_is_taken_from_the_url(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = resolve_output_path(None, default_stem="cgt-1", url=f"{CDN}/a.mov?x=1", overwrite=False)
    assert path.suffix == ".mov"


def test_directory_target_gets_task_id_filename(tmp_path):
    path = resolve_output_path(str(tmp_path), default_stem="cgt-1", url=VIDEO_URL, overwrite=False)
    assert path == (tmp_path / "cgt-1.mp4").resolve()


def test_extensionless_path_gains_a_suffix(tmp_path):
    path = resolve_output_path(
        str(tmp_path / "clip"), default_stem="cgt-1", url=VIDEO_URL, overwrite=False
    )
    assert path.name == "clip.mp4"


def test_existing_file_refused_without_overwrite(tmp_path):
    target = tmp_path / "clip.mp4"
    target.write_bytes(b"old")
    with pytest.raises(DownloadError) as exc:
        resolve_output_path(str(target), default_stem="cgt-1", url=VIDEO_URL, overwrite=False)
    assert "already exists" in str(exc.value)
    assert "overwrite=true" in str(exc.value)


def test_existing_file_allowed_with_overwrite(tmp_path):
    target = tmp_path / "clip.mp4"
    target.write_bytes(b"old")
    assert (
        resolve_output_path(str(target), default_stem="cgt-1", url=VIDEO_URL, overwrite=True)
        == target.resolve()
    )


def test_missing_directory_is_named(tmp_path):
    with pytest.raises(DownloadError) as exc:
        resolve_output_path(
            str(tmp_path / "nope" / "clip.mp4"),
            default_stem="cgt-1",
            url=VIDEO_URL,
            overwrite=False,
        )
    assert "Directory does not exist" in str(exc.value)


def test_null_byte_in_path_rejected(tmp_path):
    with pytest.raises(DownloadError):
        resolve_output_path("bad\x00name.mp4", default_stem="c", url=VIDEO_URL, overwrite=False)


# -- the tool --------------------------------------------------------------


@respx.mock
async def test_download_tool_saves_the_video(tmp_path):
    respx.get(f"{TASKS}/cgt-1").mock(return_value=httpx.Response(200, json=succeeded_task()))
    respx.get(VIDEO_URL).mock(return_value=httpx.Response(200, content=MP4))

    result = await srv.seedance_download_video("cgt-1", output_path=str(tmp_path))

    saved = tmp_path / "cgt-1.mp4"
    assert saved.read_bytes() == MP4
    assert result.file_path == str(saved.resolve())
    assert result.bytes_written == len(MP4)
    assert result.duration_seconds == 4
    assert result.resolution == "480p"
    # The signing query string is stripped from the echoed source.
    assert "X-Tos-Signature" not in result.source


@respx.mock
async def test_download_tool_saves_last_frame_too(tmp_path):
    respx.get(f"{TASKS}/cgt-1").mock(
        return_value=httpx.Response(200, json=succeeded_task(content={"last_frame_url": FRAME_URL}))
    )
    respx.get(VIDEO_URL).mock(return_value=httpx.Response(200, content=MP4))
    respx.get(FRAME_URL).mock(return_value=httpx.Response(200, content=b"\x89PNG" + b"\x00" * 64))

    result = await srv.seedance_download_video(
        "cgt-1", output_path=str(tmp_path), include_last_frame=True
    )
    assert result.last_frame_path == str((tmp_path / "cgt-1-last-frame.png").resolve())
    assert (tmp_path / "cgt-1-last-frame.png").exists()


@respx.mock
async def test_download_tool_explains_a_missing_last_frame(tmp_path):
    respx.get(f"{TASKS}/cgt-1").mock(return_value=httpx.Response(200, json=succeeded_task()))
    respx.get(VIDEO_URL).mock(return_value=httpx.Response(200, content=MP4))
    with pytest.raises(ToolError) as exc:
        await srv.seedance_download_video(
            "cgt-1", output_path=str(tmp_path), include_last_frame=True
        )
    assert "return_last_frame" in str(exc.value)


@respx.mock
async def test_download_tool_refuses_a_running_task(tmp_path):
    respx.get(f"{TASKS}/cgt-1").mock(
        return_value=httpx.Response(200, json={"id": "cgt-1", "status": "running"})
    )
    with pytest.raises(ToolError) as exc:
        await srv.seedance_download_video("cgt-1", output_path=str(tmp_path))
    assert "seedance_wait_for_video" in str(exc.value)


@respx.mock
async def test_download_tool_reports_a_failed_task_reason(tmp_path):
    respx.get(f"{TASKS}/cgt-1").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "cgt-1",
                "status": "failed",
                "error": {"code": "InternalError", "message": "render crashed"},
            },
        )
    )
    with pytest.raises(ToolError) as exc:
        await srv.seedance_download_video("cgt-1", output_path=str(tmp_path))
    assert "InternalError" in str(exc.value)


@respx.mock
async def test_download_tool_handles_a_missing_url(tmp_path):
    respx.get(f"{TASKS}/cgt-1").mock(
        return_value=httpx.Response(200, json={"id": "cgt-1", "status": "succeeded"})
    )
    with pytest.raises(ToolError) as exc:
        await srv.seedance_download_video("cgt-1", output_path=str(tmp_path))
    assert "no video_url" in str(exc.value)
