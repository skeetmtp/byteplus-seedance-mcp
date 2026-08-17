from __future__ import annotations

import pytest

from seedance_mcp.errors import MediaValidationError
from seedance_mcp.media import check_request_size, resolve_media


def test_local_png_is_inlined_as_data_uri(png):
    media = resolve_media(str(png), "image")
    assert media.origin == "local-file"
    assert media.url.startswith("data:image/png;base64,")
    assert media.inline_bytes > 0


def test_jpg_maps_to_jpeg_subtype(tmp_path):
    path = tmp_path / "shot.JPG"
    path.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 32)
    assert resolve_media(str(path), "image").url.startswith("data:image/jpeg;base64,")


def test_local_wav_is_inlined(wav):
    assert resolve_media(str(wav), "audio").url.startswith("data:audio/wav;base64,")


def test_https_url_passes_through():
    media = resolve_media("https://example.com/a.png", "image")
    assert media.origin == "url"
    assert media.inline_bytes == 0


def test_asset_uri_passes_through():
    assert resolve_media("asset://abc123", "video").origin == "asset"


def test_existing_data_uri_passes_through():
    media = resolve_media("data:image/png;base64,AAAA", "image")
    assert media.origin == "data-uri"


def test_missing_file_names_the_path():
    with pytest.raises(MediaValidationError) as exc:
        resolve_media("./assets/person.png", "image")
    assert "does not exist: ./assets/person.png" in str(exc.value)


def test_unsupported_extension_lists_supported_ones(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("hello")
    with pytest.raises(MediaValidationError) as exc:
        resolve_media(str(path), "image")
    message = str(exc.value)
    assert "Unsupported image file type" in message
    assert ".png" in message


def test_sensitive_path_without_media_extension_is_refused_before_reading():
    with pytest.raises(MediaValidationError) as exc:
        resolve_media("/etc/passwd", "image")
    # Rejected on the extension allowlist, so the file is never opened.
    assert "Unsupported image file type" in str(exc.value)


def test_local_video_explains_it_must_be_hosted(mp4):
    with pytest.raises(MediaValidationError) as exc:
        resolve_media(str(mp4), "video")
    message = str(exc.value)
    assert "Local video files cannot be uploaded" in message
    assert "public" in message.lower()


def test_plaintext_http_refused_by_default():
    with pytest.raises(MediaValidationError) as exc:
        resolve_media("http://example.com/a.png", "image")
    assert "SEEDANCE_ALLOW_INSECURE_HTTP" in str(exc.value)


def test_plaintext_http_allowed_with_override():
    assert resolve_media("http://x/a.png", "image", allow_insecure_http=True).origin == "url"


def test_unknown_scheme_rejected():
    with pytest.raises(MediaValidationError) as exc:
        resolve_media("file:///etc/shadow", "image")
    assert "Unsupported URL scheme" in str(exc.value)


def test_empty_file_rejected(tmp_path):
    path = tmp_path / "empty.png"
    path.write_bytes(b"")
    with pytest.raises(MediaValidationError):
        resolve_media(str(path), "image")


def test_oversized_image_rejected(tmp_path, monkeypatch):
    import seedance_mcp.media as media_mod

    monkeypatch.setitem(media_mod._LIMITS, "image", 10)
    path = tmp_path / "big.png"
    path.write_bytes(b"\x00" * 64)
    with pytest.raises(MediaValidationError) as exc:
        resolve_media(str(path), "image")
    assert "over the" in str(exc.value)


def test_request_size_guard(png):
    media = resolve_media(str(png), "image")
    with pytest.raises(MediaValidationError) as exc:
        check_request_size([media], max_bytes=1)
    assert "request-body limit" in str(exc.value)
