"""Turning user-supplied media references into something ModelArk accepts.

The API takes three forms of media source, and they differ by media type
(verified against docs.byteplus.com/en/docs/ModelArk/1520757):

* **Images** - public URL, ``data:image/<fmt>;base64,...``, or ``asset://<id>``.
* **Audio**  - public URL, ``data:audio/<fmt>;base64,...``, or ``asset://<id>``.
* **Video**  - public URL or ``asset://<id>`` **only**. There is no Base64 form,
  so a local video file cannot be submitted without hosting it first.

Local files are therefore inlined as Base64 data URIs for images and audio, and
rejected with an explanatory error for video.

Security: only paths passed explicitly to a tool are ever opened, the extension
allowlist below is enforced before any read, and the filesystem is never scanned.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .errors import MediaValidationError

MediaKind = Literal["image", "video", "audio"]

# Documented per-file limits.
MAX_IMAGE_BYTES = 30 * 1024 * 1024
MAX_AUDIO_BYTES = 15 * 1024 * 1024
MAX_VIDEO_BYTES = 200 * 1024 * 1024

# Extension -> MIME subtype as ModelArk expects it inside the data URI. The
# subtype must be lowercase.
IMAGE_TYPES: dict[str, str] = {
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".png": "png",
    ".webp": "webp",
    ".bmp": "bmp",
    ".tif": "tiff",
    ".tiff": "tiff",
    ".gif": "gif",
    # Accepted by Seedance 1.5 pro and later, which includes 2.5.
    ".heic": "heic",
    ".heif": "heif",
}
# The docs specify data:audio/<audio format>, where <audio format> is the
# documented format name ("wav", "mp3") rather than the IANA subtype.
AUDIO_TYPES: dict[str, str] = {".wav": "wav", ".mp3": "mp3"}
VIDEO_TYPES: dict[str, str] = {".mp4": "mp4", ".mov": "quicktime"}

_TYPES: dict[MediaKind, dict[str, str]] = {
    "image": IMAGE_TYPES,
    "audio": AUDIO_TYPES,
    "video": VIDEO_TYPES,
}
_LIMITS: dict[MediaKind, int] = {
    "image": MAX_IMAGE_BYTES,
    "audio": MAX_AUDIO_BYTES,
    "video": MAX_VIDEO_BYTES,
}
# Base64 inflates payloads by 4/3 plus the data-URI preamble.
_BASE64_OVERHEAD = 4 / 3


@dataclass(frozen=True)
class ResolvedMedia:
    """A media reference in the form the API accepts."""

    url: str
    kind: MediaKind
    #: Where it came from: ``url``, ``asset``, ``data-uri`` or ``local-file``.
    origin: str
    #: Bytes read from disk, for request-size accounting. Zero for remote refs.
    inline_bytes: int = 0

    @property
    def is_inline(self) -> bool:
        return self.origin in {"local-file", "data-uri"}


def _supported_extensions(kind: MediaKind) -> str:
    return ", ".join(sorted(_TYPES[kind]))


def resolve_media(
    reference: str, kind: MediaKind, *, allow_insecure_http: bool = False
) -> ResolvedMedia:
    """Normalise one media reference into a value the API accepts.

    ``reference`` may be an ``https://`` URL, an ``asset://<id>`` URI, an
    existing ``data:`` URI, or a path to a local file.
    """
    ref = (reference or "").strip()
    if not ref:
        raise MediaValidationError(f"Empty {kind} reference supplied.")

    if ref.startswith("asset://"):
        if len(ref) <= len("asset://"):
            raise MediaValidationError(
                f"Malformed asset URI {ref!r}. Expected asset://<ASSET_ID>.", source=ref
            )
        return ResolvedMedia(url=ref, kind=kind, origin="asset")

    if ref.startswith("data:"):
        return ResolvedMedia(url=ref, kind=kind, origin="data-uri", inline_bytes=len(ref))

    if ref.startswith("https://"):
        return ResolvedMedia(url=ref, kind=kind, origin="url")

    if ref.startswith("http://"):
        if not allow_insecure_http:
            raise MediaValidationError(
                f"Refusing to send the plaintext http:// {kind} URL {ref!r} to BytePlus.",
                source=ref,
                hint="Use an https:// URL, or set SEEDANCE_ALLOW_INSECURE_HTTP=true to override.",
            )
        return ResolvedMedia(url=ref, kind=kind, origin="url")

    if "://" in ref:
        scheme = ref.split("://", 1)[0]
        raise MediaValidationError(
            f"Unsupported URL scheme {scheme!r} for {kind} reference {ref!r}.",
            source=ref,
            hint="Supported forms: https:// URL, asset://<ID>, data: URI, or a local file path.",
        )

    return _resolve_local_file(ref, kind)


def _resolve_local_file(reference: str, kind: MediaKind) -> ResolvedMedia:
    path = Path(reference).expanduser()
    try:
        resolved = path.resolve(strict=False)
    except OSError as exc:  # pragma: no cover - platform dependent
        raise MediaValidationError(
            f"Cannot resolve path {reference!r}: {exc}", source=reference
        ) from exc

    if not resolved.exists():
        raise MediaValidationError(
            f"Reference {kind} does not exist: {reference}",
            source=reference,
            hint=f"Resolved to {resolved}. Pass a path relative to the working directory, "
            "an absolute path, or a public https:// URL.",
        )
    if not resolved.is_file():
        raise MediaValidationError(
            f"Reference {kind} is not a regular file: {reference}", source=reference
        )

    suffix = resolved.suffix.lower()
    table = _TYPES[kind]
    if suffix not in table:
        raise MediaValidationError(
            f"Unsupported {kind} file type {suffix or '(no extension)'!r} for {reference}.",
            source=reference,
            hint=f"Supported {kind} extensions: {_supported_extensions(kind)}.",
        )

    size = resolved.stat().st_size
    if size == 0:
        raise MediaValidationError(f"Reference {kind} is empty: {reference}", source=reference)

    limit = _LIMITS[kind]
    if size > limit:
        raise MediaValidationError(
            f"Reference {kind} {reference} is {size / 1e6:.1f} MB, over the "
            f"{limit / 1e6:.0f} MB limit BytePlus accepts for a single {kind}.",
            source=reference,
        )

    if kind == "video":
        raise MediaValidationError(
            f"Local video files cannot be uploaded to BytePlus: {reference}",
            source=reference,
            hint=(
                "The video-generation API accepts a reference video only as a publicly "
                "reachable URL or an asset://<ID> from the ModelArk digital-character "
                "library - it has no Base64 form, unlike images and audio. Host the file "
                "(for example in a BytePlus TOS bucket) and pass its public URL instead."
            ),
        )

    data = resolved.read_bytes()
    encoded = base64.b64encode(data).decode("ascii")
    return ResolvedMedia(
        url=f"data:{'image' if kind == 'image' else 'audio'}/{table[suffix]};base64,{encoded}",
        kind=kind,
        origin="local-file",
        inline_bytes=len(encoded),
    )


def resolve_output_path(
    output_path: str | None,
    *,
    default_stem: str,
    url: str,
    overwrite: bool,
    default_suffix: str = ".mp4",
) -> Path:
    """Work out where to save a downloaded video, refusing to clobber by default."""
    from urllib.parse import urlsplit

    from .errors import DownloadError

    url_suffix = Path(urlsplit(url).path).suffix.lower()
    suffix = url_suffix if url_suffix in VIDEO_TYPES else default_suffix

    if output_path is None:
        target = Path.cwd() / f"{default_stem}{suffix}"
    else:
        if "\x00" in output_path:
            raise DownloadError("Output path contains a null byte.", path=output_path)
        candidate = Path(output_path).expanduser()
        if candidate.is_dir():
            target = candidate / f"{default_stem}{suffix}"
        elif not candidate.suffix:
            target = candidate.with_name(candidate.name + suffix)
        else:
            target = candidate

    target = target.resolve(strict=False)

    parent = target.parent
    if not parent.exists():
        raise DownloadError(
            f"Directory does not exist: {parent}",
            path=str(target),
            hint="Create it first, or pass an output_path inside an existing directory.",
        )
    if not parent.is_dir():
        raise DownloadError(f"Not a directory: {parent}", path=str(target))
    if target.exists() and not overwrite:
        raise DownloadError(
            f"File already exists: {target}",
            path=str(target),
            hint="Pass overwrite=true to replace it, or choose a different output_path.",
        )
    if target.exists() and not target.is_file():
        raise DownloadError(f"Output path is not a regular file: {target}", path=str(target))
    return target


def check_request_size(items: list[ResolvedMedia], max_bytes: int) -> None:
    """Guard the documented 64 MB request-body ceiling before sending."""
    inline = sum(item.inline_bytes for item in items)
    # Leave headroom for the prompt and JSON scaffolding.
    if inline > max_bytes * 0.95:
        raise MediaValidationError(
            f"Inlined media totals {inline / 1e6:.1f} MB, which exceeds the "
            f"{max_bytes / 1e6:.0f} MB request-body limit BytePlus enforces.",
            hint=(
                "Upload the largest files somewhere publicly reachable and pass https:// "
                "URLs instead of local paths - BytePlus explicitly advises against Base64 "
                "for large files."
            ),
        )


def estimate_encoded_size(byte_count: int) -> int:
    """Base64 size of ``byte_count`` raw bytes, for size planning."""
    return int(byte_count * _BASE64_OVERHEAD) + 64
