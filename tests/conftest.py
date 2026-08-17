from __future__ import annotations

import base64

import pytest

from seedance_mcp.config import Config

# 1x1 PNG.
PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
WAV_BYTES = b"RIFF$\x00\x00\x00WAVEfmt " + b"\x00" * 24


@pytest.fixture
def config() -> Config:
    return Config(
        api_key="test-key-abcdef123456",
        base_url="https://ark.ap-southeast.bytepluses.com/api/v3",
        model_id="dreamina-seedance-2-5-260628",
        max_retries=2,
        poll_interval=0.01,
        max_poll_interval=0.02,
    )


@pytest.fixture(autouse=True)
async def wired(config):
    """Point the server's lazy client singleton at a test-configured client."""
    from seedance_mcp import server as srv
    from seedance_mcp.client import ArkClient

    client = ArkClient(config)
    srv._state["config"] = config
    srv._state["client"] = client
    yield
    srv._state.clear()
    await client.aclose()


@pytest.fixture
def png(tmp_path):
    path = tmp_path / "reference.png"
    path.write_bytes(PNG_BYTES)
    return path


@pytest.fixture
def wav(tmp_path):
    path = tmp_path / "music.wav"
    path.write_bytes(WAV_BYTES)
    return path


@pytest.fixture
def mp4(tmp_path):
    path = tmp_path / "source.mp4"
    path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
    return path
