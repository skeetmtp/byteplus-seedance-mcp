"""Per-model constraint table, transcribed from the official BytePlus docs.

Kept in its own module (rather than inlined in :mod:`server`) because it is
verified documentation data with its own tests: every value below comes from the
current "Create a video generation task" reference and the Seedance 2.5 tutorial
(docs.byteplus.com/en/docs/ModelArk/1520757 and .../2607688).

The table lets the server reject unsupported values locally, with a message that
names the accepted ones, instead of round-tripping to the API for a generic error.
"""

from __future__ import annotations

from dataclasses import dataclass

# Every aspect ratio the video-generation API accepts, for any model.
ALL_RATIOS: tuple[str, ...] = ("16:9", "4:3", "1:1", "3:4", "9:16", "21:9", "adaptive")

#: Seedance 2.5 only. Guides task classification for omni reference-to-video
#: tasks so constraint violations surface synchronously at submit time.
OMNI_TASK_TYPES: tuple[str, ...] = ("auto", "edit", "extend")

TERMINAL_STATUSES: frozenset[str] = frozenset({"succeeded", "failed", "cancelled", "expired"})
ALL_STATUSES: tuple[str, ...] = ("queued", "running", "succeeded", "failed", "cancelled", "expired")


@dataclass(frozen=True)
class ModelCapabilities:
    """What one Seedance model family accepts."""

    profile: str
    label: str
    resolutions: tuple[str, ...]
    default_resolution: str
    ratios: tuple[str, ...]
    default_ratio: str
    min_duration: int
    max_duration: int
    #: ``duration: -1`` lets the model pick the optimal length.
    allows_auto_duration: bool
    max_reference_images: int
    max_reference_videos: int
    max_reference_audios: int
    #: Combined length of all reference videos / audio clips, in seconds.
    max_reference_media_seconds: int
    supports_first_frame: bool
    supports_last_frame: bool
    supports_audio_only: bool
    supports_generate_audio: bool
    supports_seed: bool
    supports_camera_fixed: bool
    supports_frames: bool
    supports_omni_task_type: bool
    #: ``None`` means "unknown model, let the API validate" (endpoint IDs).
    strict: bool = True

    def duration_help(self) -> str:
        parts = [f"{self.min_duration}-{self.max_duration}"]
        if self.allows_auto_duration:
            parts.append("-1 (model picks the optimal length)")
        return " or ".join(parts)


SEEDANCE_2_5 = ModelCapabilities(
    profile="seedance-2.5",
    label="Dreamina Seedance 2.5",
    resolutions=("480p", "720p", "1080p"),
    default_resolution="720p",
    ratios=ALL_RATIOS,
    default_ratio="adaptive",
    min_duration=4,
    max_duration=30,
    allows_auto_duration=True,
    max_reference_images=30,
    max_reference_videos=10,
    max_reference_audios=10,
    max_reference_media_seconds=30,
    supports_first_frame=True,
    supports_last_frame=True,
    supports_audio_only=True,
    supports_generate_audio=True,
    # Verified: the current reference lists seed / camera_fixed / frames as
    # supported by Seedance 1.5 pro and 1.0 pro only. 2.5 is not listed.
    supports_seed=False,
    supports_camera_fixed=False,
    supports_frames=False,
    supports_omni_task_type=True,
)

SEEDANCE_2_0 = ModelCapabilities(
    profile="seedance-2.0",
    label="Dreamina Seedance 2.0",
    resolutions=("480p", "720p", "1080p", "4k"),
    default_resolution="720p",
    ratios=ALL_RATIOS,
    default_ratio="adaptive",
    min_duration=4,
    max_duration=15,
    allows_auto_duration=True,
    max_reference_images=9,
    max_reference_videos=3,
    max_reference_audios=3,
    max_reference_media_seconds=15,
    supports_first_frame=True,
    supports_last_frame=True,
    supports_audio_only=False,
    supports_generate_audio=True,
    supports_seed=False,
    supports_camera_fixed=False,
    supports_frames=False,
    supports_omni_task_type=False,
)

SEEDANCE_2_0_FAST = ModelCapabilities(
    **{
        **SEEDANCE_2_0.__dict__,
        "profile": "seedance-2.0-fast",
        "label": "Dreamina Seedance 2.0 fast",
        "resolutions": ("480p", "720p"),
    }
)

SEEDANCE_2_0_MINI = ModelCapabilities(
    **{
        **SEEDANCE_2_0.__dict__,
        "profile": "seedance-2.0-mini",
        "label": "Dreamina Seedance 2.0 mini",
        "resolutions": ("480p", "720p"),
    }
)

SEEDANCE_1_5_PRO = ModelCapabilities(
    profile="seedance-1.5-pro",
    label="Dreamina Seedance 1.5 pro",
    resolutions=("480p", "720p", "1080p"),
    default_resolution="720p",
    ratios=ALL_RATIOS,
    default_ratio="adaptive",
    min_duration=4,
    max_duration=12,
    allows_auto_duration=True,
    max_reference_images=0,
    max_reference_videos=0,
    max_reference_audios=0,
    max_reference_media_seconds=0,
    supports_first_frame=True,
    supports_last_frame=True,
    supports_audio_only=False,
    supports_generate_audio=True,
    supports_seed=True,
    supports_camera_fixed=True,
    supports_frames=False,
    supports_omni_task_type=False,
)

SEEDANCE_1_0_PRO = ModelCapabilities(
    profile="seedance-1.0-pro",
    label="Dreamina Seedance 1.0 pro",
    resolutions=("480p", "720p", "1080p"),
    default_resolution="1080p",
    ratios=ALL_RATIOS,
    default_ratio="16:9",
    min_duration=2,
    max_duration=12,
    allows_auto_duration=False,
    max_reference_images=0,
    max_reference_videos=0,
    max_reference_audios=0,
    max_reference_media_seconds=0,
    supports_first_frame=True,
    supports_last_frame=True,
    supports_audio_only=False,
    supports_generate_audio=False,
    supports_seed=True,
    supports_camera_fixed=True,
    supports_frames=True,
    supports_omni_task_type=False,
)

SEEDANCE_1_0_PRO_FAST = ModelCapabilities(
    **{
        **SEEDANCE_1_0_PRO.__dict__,
        "profile": "seedance-1.0-pro-fast",
        "label": "Dreamina Seedance 1.0 pro fast",
        "supports_last_frame": False,
    }
)

#: Used when the configured model is an endpoint ID (``ep-...``) or an
#: unrecognised name: accept anything locally and let ModelArk validate.
PERMISSIVE = ModelCapabilities(
    **{
        **SEEDANCE_2_5.__dict__,
        "profile": "unknown",
        "label": "unrecognised model or endpoint ID",
        "supports_seed": True,
        "supports_camera_fixed": True,
        "supports_frames": True,
        "strict": False,
    }
)

PROFILES: dict[str, ModelCapabilities] = {
    p.profile: p
    for p in (
        SEEDANCE_2_5,
        SEEDANCE_2_0,
        SEEDANCE_2_0_FAST,
        SEEDANCE_2_0_MINI,
        SEEDANCE_1_5_PRO,
        SEEDANCE_1_0_PRO,
        SEEDANCE_1_0_PRO_FAST,
    )
}


def capabilities_for(model_id: str, profile_override: str | None = None) -> ModelCapabilities:
    """Resolve the constraint set for ``model_id``.

    Matching is by name prefix, so both the dated ID
    (``dreamina-seedance-2-5-260628``) and any future dated release of the same
    family resolve to the same profile.
    """
    if profile_override:
        try:
            return PROFILES[profile_override]
        except KeyError:
            valid = ", ".join(sorted(PROFILES))
            raise KeyError(
                f"Unknown SEEDANCE_MODEL_PROFILE {profile_override!r}. Valid values: {valid}."
            ) from None

    name = model_id.strip().lower()
    # Seedance 2.5 ships under the "dreamina-" prefix; strip it before matching.
    stem = name.removeprefix("dreamina-")

    if stem.startswith("seedance-2-5"):
        return SEEDANCE_2_5
    if stem.startswith("seedance-2-0-fast"):
        return SEEDANCE_2_0_FAST
    if stem.startswith("seedance-2-0-mini"):
        return SEEDANCE_2_0_MINI
    if stem.startswith("seedance-2-0"):
        return SEEDANCE_2_0
    if stem.startswith("seedance-1-5-pro"):
        return SEEDANCE_1_5_PRO
    if stem.startswith("seedance-1-0-pro-fast"):
        return SEEDANCE_1_0_PRO_FAST
    if stem.startswith("seedance-1-0-pro"):
        return SEEDANCE_1_0_PRO
    return PERMISSIVE
