from __future__ import annotations

import contextlib
import json
import math
import re
import uuid
from dataclasses import dataclass, field, fields
from enum import Enum
from pathlib import Path
from typing import Any, ClassVar, Literal

from .cutting import CutPlan
from .encoding_policy import (
    AMF_ENCODERS as AMF_ENCODERS,
)
from .encoding_policy import (
    AUTO_ENCODERS as AUTO_ENCODERS,
)
from .encoding_policy import (
    CPU_ENCODERS as CPU_ENCODERS,
)
from .encoding_policy import (
    ENCODER_AUTO as ENCODER_AUTO,
)
from .encoding_policy import (
    ENCODER_AUTO_COMPRESSION as ENCODER_AUTO_COMPRESSION,
)
from .encoding_policy import (
    ENCODER_AUTO_FAST as ENCODER_AUTO_FAST,
)
from .encoding_policy import (
    FPS_MODE_CUSTOM as FPS_MODE_CUSTOM,
)
from .encoding_policy import (
    FPS_MODE_LIMIT as FPS_MODE_LIMIT,
)
from .encoding_policy import (
    FPS_MODE_SOURCE as FPS_MODE_SOURCE,
)
from .encoding_policy import (
    NVENC_ENCODERS as NVENC_ENCODERS,
)
from .encoding_policy import (
    QUALITY_RC_METHODS,
    native_preset_for_encoder,
    normalize_legacy_rc_matrix,
    stored_rate_control_method,
    validate_preset_for_encoder,
    validate_rc_method_for_encoder,
    validate_tune_for_encoder,
)
from .encoding_policy import (
    RC_EXPLICIT_BITRATE as RC_EXPLICIT_BITRATE,
)
from .encoding_policy import (
    RC_TARGET_SIZE as RC_TARGET_SIZE,
)
from .encoding_policy import (
    RCM_CBR as RCM_CBR,
)
from .encoding_policy import (
    RCM_CQ as RCM_CQ,
)
from .encoding_policy import (
    RCM_CQP as RCM_CQP,
)
from .encoding_policy import (
    RCM_CRF as RCM_CRF,
)
from .encoding_policy import (
    RCM_VBR as RCM_VBR,
)
from .encoding_policy import (
    RES_MODE_CUSTOM as RES_MODE_CUSTOM,
)
from .encoding_policy import (
    RES_MODE_LIMIT as RES_MODE_LIMIT,
)
from .encoding_policy import (
    RES_MODE_SHORT_SIDE as RES_MODE_SHORT_SIDE,
)
from .encoding_policy import (
    RES_MODE_SOURCE as RES_MODE_SOURCE,
)
from .encoding_policy import (
    SCALER_BICUBIC as SCALER_BICUBIC,
)
from .encoding_policy import (
    SCALER_BILINEAR as SCALER_BILINEAR,
)
from .encoding_policy import (
    SCALER_LANCZOS as SCALER_LANCZOS,
)
from .encoding_policy import (
    SCALER_NEIGHBOR as SCALER_NEIGHBOR,
)
from .encoding_policy import (
    SCALER_POINT as SCALER_POINT,
)
from .encoding_policy import (
    VALID_FPS_MODES as VALID_FPS_MODES,
)
from .encoding_policy import (
    VALID_PRESETS as VALID_PRESETS,
)
from .encoding_policy import (
    VALID_RC_METHODS as VALID_RC_METHODS,
)
from .encoding_policy import (
    VALID_RC_MODES as VALID_RC_MODES,
)
from .encoding_policy import (
    VALID_RES_MODES as VALID_RES_MODES,
)
from .encoding_policy import (
    VALID_SCALERS as VALID_SCALERS,
)
from .encoding_policy import (
    VALID_VIDEO_ENCODER_CHOICES as VALID_VIDEO_ENCODER_CHOICES,
)
from .encoding_policy import (
    VALID_WORKFLOWS as VALID_WORKFLOWS,
)
from .encoding_policy import (
    WORKFLOW_COMPRESSION as WORKFLOW_COMPRESSION,
)
from .encoding_policy import (
    WORKFLOW_UPSCALE as WORKFLOW_UPSCALE,
)
from .encoding_policy import (
    X264_TUNES as X264_TUNES,
)
from .encoding_policy import (
    X265_TUNES as X265_TUNES,
)
from .encoding_policy import (
    normalize_scaler as normalize_scaler,
)
from .encoding_policy import (
    validate_rate_control_matrix as validate_rate_control_matrix,
)
from .export_preferences import DEFAULT_OUTPUT_SUBFOLDER, OUTPUT_LOCATION_SOURCE
from .frame_blending import FrameBlending
from .gif import GifSettings
from .lut import LutSettings
from .motionade import MotionadeSettings
from .progress import EncodeProgress as EncodeProgress
from .progress import EncodeStage as EncodeStage
from .transforms import (
    CROP_ASPECT_1_1 as CROP_ASPECT_1_1,
)
from .transforms import (
    CROP_ASPECT_4_3 as CROP_ASPECT_4_3,
)
from .transforms import (
    CROP_ASPECT_9_16 as CROP_ASPECT_9_16,
)
from .transforms import (
    CROP_ASPECT_16_9 as CROP_ASPECT_16_9,
)
from .transforms import (
    CROP_ASPECT_FREE as CROP_ASPECT_FREE,
)
from .transforms import (
    CROP_ASPECT_RATIOS as CROP_ASPECT_RATIOS,
)
from .transforms import (
    SIZING_MODE_FILL as SIZING_MODE_FILL,
)
from .transforms import (
    SIZING_MODE_FIT as SIZING_MODE_FIT,
)
from .transforms import (
    SIZING_MODE_STRETCH as SIZING_MODE_STRETCH,
)
from .transforms import (
    CropRect as CropRect,
)
from .transforms import (
    OutputGeometry as OutputGeometry,
)
from .transforms import (
    ProfileTransformIntent as ProfileTransformIntent,
)
from .transforms import (
    TransformGeometry as TransformGeometry,
)
from .transforms import (
    VideoTransform as VideoTransform,
)
from .transforms import (
    calculate_transform_geometry as calculate_transform_geometry,
)
from .transforms import (
    crop_for_aspect as crop_for_aspect,
)
from .transforms import (
    fill_crop_dimensions as fill_crop_dimensions,
)
from .transforms import (
    fit_output_dimensions as fit_output_dimensions,
)
from .transforms import (
    oriented_dimensions as oriented_dimensions,
)
from .transforms import (
    short_side_dimensions as short_side_dimensions,
)
from .ui_preferences import DEFAULT_CUT_SUFFIX, START_TASK_LAST

PROFILE_ID_DISCORD_FREE = "discord-free"
PROFILE_ID_DISCORD_NITRO_BASIC = "discord-50mb"
PROFILE_ID_DISCORD_NITRO = "discord-500mb"
PROFILE_ID_1440P_UPSCALE = "1440p-upscale"
PROFILE_ID_4K_UPSCALE = "4k-upscale"

BUILTIN_PROFILE_IDS: frozenset[str] = frozenset(
    {
        PROFILE_ID_DISCORD_FREE,
        PROFILE_ID_DISCORD_NITRO_BASIC,
        PROFILE_ID_DISCORD_NITRO,
        PROFILE_ID_1440P_UPSCALE,
        PROFILE_ID_4K_UPSCALE,
    }
)
# the profiles made for sending to Discord, which shares its own plays-everywhere advice

DISCORD_FREE_LIMIT = 20 * 1024 * 1024
DISCORD_NITRO_BASIC_LIMIT = 50 * 1024 * 1024
# Discord raised Nitro from 500 MB to 1 GB in October 2026 (its Nitro page lists "1 GB uploads")
DISCORD_NITRO_LIMIT = 1024 * 1024 * 1024
MIN_TARGET_SIZE_BYTES = 2 * 1024 * 1024
MIN_SEGMENT_DURATION = 0.05

PROFILE_SCHEMA_VERSION = 7
# a Quality export's peak bitrate, in bits per second; 0 means no limit
MAX_BITRATE_MIN = 100_000
MAX_BITRATE_MAX = 1_000_000_000
KEYFRAME_SECONDS_MAX = 60
# version 7 sizes the built-in Upscale profiles by their short side and makes the built-in
# profiles scale smoothly
SCHEMA_SMOOTH_SHORT_SIDE = 7


def normalize_profile_id(profile_id: str) -> str:
    # old commands, saved profiles, and Send To shortcuts keep resolving to one preset
    return PROFILE_ID_DISCORD_FREE if profile_id == "discord-10mb" else profile_id


def migrate_profile_ids(
    data: dict[str, Any], collisions: dict[str, str] | None = None
) -> dict[str, Any]:
    migrated = dict(data)
    replacements = collisions or {}
    for key in (
        "default_profile_id",
        "last_compress_profile_id",
        "last_upscale_profile_id",
        "last_motionade_profile_id",
    ):
        value = migrated.get(key)
        if isinstance(value, str):
            migrated[key] = replacements.get(value, normalize_profile_id(value))
    for key in ("pinned_profile_ids", "hidden_profile_ids"):
        value = migrated.get(key)
        if isinstance(value, list):
            ids = [
                replacements.get(item, normalize_profile_id(item))
                if isinstance(item, str)
                else item
                for item in value
            ]
            migrated[key] = [item for index, item in enumerate(ids) if item not in ids[:index]]
    return migrated


# SMPTE ST 2084 (PQ) and ARIB STD-B67 (HLG), in ffprobe's names
HDR_TRANSFERS = frozenset({"smpte2084", "arib-std-b67"})
# subtitles stored as text, which FFmpeg can rewrite as MP4's mov_text; picture-based ones
# such as Blu-ray PGS or DVD subtitles can't be
TEXT_SUBTITLE_CODECS = frozenset({"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"})


class QueueState(Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    # brought back after Tuck closed mid-batch; it waits outside the queue until resumed
    PAUSED = "paused"


@dataclass(frozen=True)
class AudioStreamInfo:
    """One sound track of a video, as the reader described it."""

    codec: str = ""
    channels: int = 0
    sample_rate: int = 0
    # the name the recorder gave the track ("Mic", "Game"), or "" when it gave none
    title: str = ""


@dataclass
class VideoInfo:
    path: str
    duration: float
    width: int
    height: int
    fps: float
    video_codec: str
    audio_codec: str = ""
    audio_channels: int = 0
    audio_sample_rate: int = 0
    audio_bitrate: int = 0
    file_size: int = 0
    bitrate: int = 0
    has_audio: bool = False
    coded_width: int = 0
    coded_height: int = 0
    display_rotation: int = 0
    variable_frame_rate: bool | None = None
    sample_aspect_ratio: str = "1:1"
    pixel_format: str = ""
    color_transfer: str = "unknown"
    color_space: str = "unknown"
    color_primaries: str = "unknown"
    color_range: str = "unknown"
    # 0 when the reader didn't report it
    average_fps: float = 0.0
    audio_stream_count: int = 0
    # codec of each audio track, in file order; empty when the reader didn't list them
    audio_codecs: list[str] = field(default_factory=list)
    # codec of each subtitle track, in file order
    subtitle_codecs: list[str] = field(default_factory=list)
    # every sound track in file order, for the video info view
    audio_streams: list[AudioStreamInfo] = field(default_factory=list)

    @property
    def text_subtitle_track(self) -> int | None:
        """The first subtitle track stored as text, counted among the subtitle tracks only."""
        for index, codec in enumerate(self.subtitle_codecs):
            if codec in TEXT_SUBTITLE_CODECS:
                return index
        return None

    @property
    def is_hdr(self) -> bool:
        """PQ or HLG pictures, which look washed out when tagged and played as SDR."""
        return self.color_transfer in HDR_TRANSFERS

    @property
    def decision_fps(self) -> float:
        """The frame rate to compare against limits.

        A variable-rate video's nominal rate can be a timebase-sized number far above the pictures
        it really holds, so its average rate is the honest one.
        """
        if self.variable_frame_rate and self.average_fps > 0:
            return self.average_fps
        return self.fps

    @property
    def resolution_str(self) -> str:
        return f"{self.width}x{self.height}"

    @property
    def duration_str(self) -> str:
        m, s = divmod(int(self.duration), 60)
        h, m = divmod(m, 60)
        if h:
            return f"{h}:{m:02d}:{s:02d}"
        return f"{m}:{s:02d}"


@dataclass(frozen=True)
class AudioInfo:
    path: str
    duration: float
    codec: str
    channels: int = 0
    sample_rate: int = 0
    bitrate: int = 0
    file_size: int = 0


@dataclass(frozen=True)
class Segment:
    start: float
    end: float
    timeline_start: float | None = None

    @property
    def duration(self) -> float:
        return float(self.end - self.start)

    def validate(self, source_duration: float | None = None) -> None:
        if self.timeline_start is not None and (
            isinstance(self.timeline_start, bool)
            or not isinstance(self.timeline_start, (int, float))
            or not math.isfinite(self.timeline_start)
            or self.timeline_start < 0
        ):
            raise ValueError("segment timeline_start must be a finite nonnegative number")
        if isinstance(self.start, bool) or not isinstance(self.start, (int, float)):
            raise ValueError("segment start must be a number")
        if isinstance(self.end, bool) or not isinstance(self.end, (int, float)):
            raise ValueError("segment end must be a number")
        if not math.isfinite(float(self.start)):
            raise ValueError("segment start must be finite")
        if not math.isfinite(float(self.end)):
            raise ValueError("segment end must be finite")
        if self.start < 0:
            raise ValueError("segment start must be >= 0")
        if self.end <= self.start:
            raise ValueError("segment end must be greater than segment start")
        if self.timeline_start is not None and not math.isfinite(
            self.timeline_start + self.duration
        ):
            raise ValueError("segment timeline_start plus duration must be finite")
        if self.duration < MIN_SEGMENT_DURATION - 1e-9:
            raise ValueError(
                f"segment is too short ({self.duration:.3f}s). "
                f"Select at least {MIN_SEGMENT_DURATION:.2f} seconds."
            )
        if source_duration is not None:
            if not math.isfinite(source_duration) or source_duration <= 0:
                raise ValueError(f"source duration must be positive and finite ({source_duration})")
            if self.start >= source_duration:
                raise ValueError(
                    f"segment start ({self.start:.3f}s) must be less than source duration "
                    f"({source_duration:.3f}s)"
                )
            if self.end > source_duration + 1e-6:
                raise ValueError(
                    f"segment end ({self.end:.3f}s) exceeds source duration "
                    f"({source_duration:.3f}s)"
                )

    def to_dict(self) -> dict[str, float]:
        result = {"start": float(self.start), "end": float(self.end)}
        if self.timeline_start is not None:
            result["timeline_start"] = float(self.timeline_start)
        return result

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Segment:
        if not isinstance(data, dict):
            raise ValueError("segment must be an object")
        if set(data) not in ({"start", "end"}, {"start", "end", "timeline_start"}):
            raise ValueError("segment must contain start and end with optional timeline_start")
        start = data["start"]
        end = data["end"]
        if "timeline_start" in data and data["timeline_start"] is None:
            raise ValueError("segment timeline_start must be a finite nonnegative number")
        segment = cls(start=start, end=end, timeline_start=data.get("timeline_start"))
        segment.validate()
        return segment


# more muted stretches on one track than anyone makes by hand, so a request stays bounded
MAX_MUTE_RANGES = 256


@dataclass(frozen=True)
class MuteRange:
    """A stretch of one audio track that plays silent. Source tracks count it in the source's
    own time, so it stays on the same sound when segments are cut or moved; added tracks count
    it in the track's time, like their clips."""

    start: float
    end: float

    def validate(self) -> None:
        for name in ("start", "end"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"mute range {name} must be a number")
            if not math.isfinite(float(value)):
                raise ValueError(f"mute range {name} must be finite")
        if self.start < 0:
            raise ValueError("mute range start must be >= 0")
        if self.end <= self.start:
            raise ValueError("mute range end must be after its start")

    def to_dict(self) -> dict[str, float]:
        return {"start": float(self.start), "end": float(self.end)}

    @classmethod
    def from_dict(cls, data: object) -> MuteRange:
        if not isinstance(data, dict) or set(data) != {"start", "end"}:
            raise ValueError("mute range must be an object with start and end")
        mute = cls(start=data["start"], end=data["end"])
        mute.validate()
        return mute


def parse_mute_ranges(value: object) -> tuple[MuteRange, ...]:
    if not isinstance(value, (list, tuple)):
        raise ValueError("mute_ranges must be an array")
    if len(value) > MAX_MUTE_RANGES:
        raise ValueError("mute_ranges has too many ranges")
    return tuple(
        item if isinstance(item, MuteRange) else MuteRange.from_dict(item) for item in value
    )


def _validate_mute_ranges(value: object) -> None:
    if not isinstance(value, tuple) or not all(isinstance(item, MuteRange) for item in value):
        raise ValueError("mute_ranges must be mute ranges")
    if len(value) > MAX_MUTE_RANGES:
        raise ValueError("mute_ranges has too many ranges")
    for item in value:
        item.validate()


@dataclass(frozen=True)
class AudioClip:
    source: str
    timeline_start: float
    source_in: float
    source_out: float
    timeline_duration: float
    gain_db: float = 0.0
    fade_in: float = 0.0
    fade_out: float = 0.0
    loop: bool = False
    muted: bool = False

    @property
    def timeline_end(self) -> float:
        return float(self.timeline_start + self.timeline_duration)

    @property
    def source_duration(self) -> float:
        return float(self.source_out - self.source_in)

    def validate(
        self,
        timeline_duration: float | None = None,
        source_duration: float | None = None,
    ) -> None:
        if not isinstance(self.source, str) or not self.source:
            raise ValueError("audio clip source must be a non-empty string")
        for name in (
            "timeline_start",
            "source_in",
            "source_out",
            "timeline_duration",
            "gain_db",
            "fade_in",
            "fade_out",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"audio clip {name} must be a number")
            if not math.isfinite(float(value)):
                raise ValueError(f"audio clip {name} must be finite")
        if not isinstance(self.loop, bool):
            raise ValueError("audio clip loop must be a boolean")
        if not isinstance(self.muted, bool):
            raise ValueError("audio clip muted must be a boolean")
        if self.timeline_start < 0:
            raise ValueError("audio clip timeline_start must be >= 0")
        if self.source_in < 0:
            raise ValueError("audio clip source_in must be >= 0")
        if self.source_out <= self.source_in:
            raise ValueError("audio clip source_out must be greater than source_in")
        if self.timeline_duration < MIN_SEGMENT_DURATION - 1e-9:
            raise ValueError(f"audio clip must be at least {MIN_SEGMENT_DURATION:.2f} seconds")
        if not self.loop and self.timeline_duration > self.source_duration + 1e-6:
            raise ValueError("audio clip duration exceeds its selected source range")
        if self.gain_db < -60 or self.gain_db > 12:
            raise ValueError("audio clip gain_db must be between -60 and 12")
        if self.fade_in < 0 or self.fade_out < 0:
            raise ValueError("audio clip fades must be >= 0")
        if self.fade_in + self.fade_out > self.timeline_duration + 1e-6:
            raise ValueError("audio clip fades cannot exceed the clip duration")
        if timeline_duration is not None and self.timeline_end > timeline_duration + 1e-6:
            raise ValueError("audio clip exceeds the output timeline duration")
        if source_duration is not None and self.source_out > source_duration + 1e-6:
            raise ValueError("audio clip source_out exceeds the audio source duration")

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "timeline_start": float(self.timeline_start),
            "source_in": float(self.source_in),
            "source_out": float(self.source_out),
            "timeline_duration": float(self.timeline_duration),
            "gain_db": float(self.gain_db),
            "fade_in": float(self.fade_in),
            "fade_out": float(self.fade_out),
            "loop": self.loop,
            "muted": self.muted,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AudioClip:
        if not isinstance(data, dict):
            raise ValueError("audio clip must be an object")
        required = {"source", "timeline_start", "source_in", "source_out"}
        missing = required - set(data)
        if missing:
            raise ValueError(f"audio clip is missing {sorted(missing)[0]}")
        allowed = required | {
            "timeline_duration",
            "gain_db",
            "fade_in",
            "fade_out",
            "loop",
            "muted",
        }
        unknown = set(data) - allowed
        if unknown:
            raise ValueError(f"unknown audio clip field: {sorted(unknown)[0]}")
        selected_duration = float(data["source_out"] - data["source_in"])
        clip = cls(
            source=data["source"],
            timeline_start=data["timeline_start"],
            source_in=data["source_in"],
            source_out=data["source_out"],
            timeline_duration=data.get("timeline_duration", selected_duration),
            gain_db=data.get("gain_db", 0.0),
            fade_in=data.get("fade_in", 0.0),
            fade_out=data.get("fade_out", 0.0),
            loop=data.get("loop", False),
            muted=data.get("muted", False),
        )
        clip.validate()
        return clip


@dataclass(frozen=True)
class AudioTrack:
    track_id: str
    name: str
    clips: list[AudioClip] = field(default_factory=list)
    gain_db: float = 0.0
    muted: bool = False
    mute_ranges: tuple[MuteRange, ...] = ()

    def validate(
        self,
        timeline_duration: float | None = None,
        source_durations: dict[str, float] | None = None,
    ) -> None:
        if not isinstance(self.track_id, str) or not self.track_id:
            raise ValueError("audio track track_id must be a non-empty string")
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("audio track name must be a non-empty string")
        if isinstance(self.gain_db, bool) or not isinstance(self.gain_db, (int, float)):
            raise ValueError("audio track gain_db must be a number")
        if not math.isfinite(float(self.gain_db)) or self.gain_db < -60 or self.gain_db > 12:
            raise ValueError("audio track gain_db must be between -60 and 12")
        if not isinstance(self.muted, bool):
            raise ValueError("audio track muted must be a boolean")
        _validate_mute_ranges(self.mute_ranges)
        previous_end = 0.0
        for index, clip in enumerate(self.clips):
            if not isinstance(clip, AudioClip):
                raise ValueError(f"audio track clips[{index}] must be an AudioClip")
            source_duration = (
                source_durations.get(clip.source) if source_durations is not None else None
            )
            clip.validate(timeline_duration, source_duration)
            if clip.timeline_start < previous_end - 1e-6:
                raise ValueError("audio clips on the same track must not overlap")
            previous_end = clip.timeline_end

    def to_dict(self) -> dict[str, Any]:
        return {
            "track_id": self.track_id,
            "name": self.name,
            "gain_db": float(self.gain_db),
            "muted": self.muted,
            "clips": [clip.to_dict() for clip in self.clips],
            "mute_ranges": [mute.to_dict() for mute in self.mute_ranges],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AudioTrack:
        if not isinstance(data, dict):
            raise ValueError("audio track must be an object")
        allowed = {"track_id", "name", "gain_db", "muted", "clips", "mute_ranges"}
        unknown = set(data) - allowed
        if unknown:
            raise ValueError(f"unknown audio track field: {sorted(unknown)[0]}")
        raw_clips = data.get("clips", [])
        if not isinstance(raw_clips, list):
            raise ValueError("audio track clips must be an array")
        track = cls(
            track_id=data.get("track_id", ""),
            name=data.get("name", ""),
            gain_db=data.get("gain_db", 0.0),
            muted=data.get("muted", False),
            clips=[AudioClip.from_dict(item) for item in raw_clips],
            mute_ranges=parse_mute_ranges(data.get("mute_ranges", [])),
        )
        track.validate()
        return track


def _validate_gain_db(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    if not math.isfinite(float(value)) or value < -60 or value > 12:
        raise ValueError(f"{name} must be between -60 and 12")


# more tracks than any recording has, so a request can't ask for unbounded work
MAX_SOURCE_AUDIO_TRACKS = 64


@dataclass(frozen=True)
class SourceTrackSetting:
    """Mute, volume and muted stretches of one of the source's audio tracks after the first"""

    muted: bool = False
    gain_db: float = 0.0
    mute_ranges: tuple[MuteRange, ...] = ()

    @classmethod
    def from_dict(cls, data: object) -> SourceTrackSetting:
        if not isinstance(data, dict):
            raise ValueError("source audio track settings must be objects")
        unknown = set(data) - {"muted", "gain_db", "mute_ranges"}
        if unknown:
            raise ValueError(f"unknown source audio track field: {sorted(unknown)[0]}")
        muted = data.get("muted", False)
        if not isinstance(muted, bool):
            raise ValueError("source audio track muted must be a boolean")
        gain_db = data.get("gain_db", 0.0)
        _validate_gain_db("source audio track gain_db", gain_db)
        return cls(
            muted=muted,
            gain_db=float(gain_db),
            mute_ranges=parse_mute_ranges(data.get("mute_ranges", [])),
        )


@dataclass(frozen=True)
class SourceAudioTrack:
    """A source audio track the export keeps, by its place among the source's audio tracks"""

    index: int
    gain_db: float = 0.0
    mute_ranges: tuple[MuteRange, ...] = ()

    @classmethod
    def from_dict(cls, data: object) -> SourceAudioTrack:
        if not isinstance(data, dict):
            raise ValueError("source_audio_tracks items must be objects")
        index = data.get("index")
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            raise ValueError("source audio track index must be a whole number >= 0")
        gain_db = data.get("gain_db", 0.0)
        _validate_gain_db("source audio track gain_db", gain_db)
        return cls(
            index=index,
            gain_db=float(gain_db),
            mute_ranges=parse_mute_ranges(data.get("mute_ranges", [])),
        )


def validate_audio_tracks(
    tracks: list[AudioTrack],
    timeline_duration: float | None = None,
    source_durations: dict[str, float] | None = None,
) -> None:
    seen: set[str] = set()
    for index, track in enumerate(tracks):
        if not isinstance(track, AudioTrack):
            raise ValueError(f"audio_tracks[{index}] must be an AudioTrack")
        if track.track_id in seen:
            raise ValueError(f"duplicate audio track id: {track.track_id}")
        seen.add(track.track_id)
        track.validate(timeline_duration, source_durations)


@dataclass(frozen=True)
class TimelineAudioPiece:
    source_start: float
    source_end: float
    output_start: float

    @property
    def duration(self) -> float:
        return float(self.source_end - self.source_start)


def audio_independent_from_pieces(
    pieces: list[TimelineAudioPiece],
    segments: list[Segment],
) -> bool:
    if not pieces or len(pieces) != len(segments):
        return True
    return any(
        abs(piece.source_start - segments[index].start) > 1e-6
        or abs(piece.source_end - segments[index].end) > 1e-6
        for index, piece in enumerate(pieces)
    )


def map_source_range_to_output(
    video_segments: list[Segment],
    source_start: float,
    source_end: float,
) -> list[TimelineAudioPiece]:
    pieces: list[TimelineAudioPiece] = []
    output_cursor = 0.0
    for video in video_segments:
        if video.timeline_start is not None:
            output_cursor = video.timeline_start
        start = max(float(video.start), float(source_start))
        end = min(float(video.end), float(source_end))
        if end - start >= MIN_SEGMENT_DURATION - 1e-9:
            pieces.append(
                TimelineAudioPiece(
                    source_start=start,
                    source_end=end,
                    output_start=output_cursor + (start - float(video.start)),
                )
            )
        output_cursor += float(video.duration)
    return pieces


def source_audio_output_pieces(
    video_segments: list[Segment],
    audio_segments: list[Segment] | None,
) -> list[TimelineAudioPiece]:
    if audio_segments is None:
        cursor = 0.0
        result = []
        for video in video_segments:
            start = video.timeline_start if video.timeline_start is not None else cursor
            result.append(TimelineAudioPiece(video.start, video.end, start))
            cursor += video.duration
        return result
    kept = audio_segments
    pieces: list[TimelineAudioPiece] = []
    for audio in kept:
        if audio.timeline_start is None:
            pieces.extend(map_source_range_to_output(video_segments, audio.start, audio.end))
            continue
        for video in video_segments:
            if video.timeline_start is None:
                raise ValueError("Placed source audio requires placed video segments")
            start = max(audio.timeline_start, video.timeline_start)
            end = min(audio.timeline_start + audio.duration, video.timeline_start + video.duration)
            if end - start >= MIN_SEGMENT_DURATION - 1e-9:
                source_start = audio.start + start - audio.timeline_start
                pieces.append(TimelineAudioPiece(source_start, source_start + end - start, start))
    pieces.sort(key=lambda piece: (piece.output_start, piece.source_start))
    return pieces


def validate_segments(
    segments: list[Segment],
    source_duration: float | None = None,
) -> None:
    if not segments:
        raise ValueError("segments must contain at least one segment")
    previous: Segment | None = None
    for index, segment in enumerate(segments):
        if not isinstance(segment, Segment):
            raise ValueError(f"segments[{index}] must be a Segment")
        segment.validate(source_duration)
        if previous is not None:
            if (segment.timeline_start is None) != (previous.timeline_start is None):
                raise ValueError("segments must all include timeline_start or all omit it")
            start = segment.timeline_start if segment.timeline_start is not None else segment.start
            previous_start = (
                previous.timeline_start if previous.timeline_start is not None else previous.start
            )
            previous_end = previous_start + previous.duration
            if start < previous_start:
                raise ValueError("segments must be ordered chronologically")
            if start < previous_end - 1e-6:
                raise ValueError(
                    f"segments must not overlap (segment {index} starts at "
                    f"{start:.3f}s before the previous segment ends at "
                    f"{previous_end:.3f}s)"
                )
        previous = segment


def segment_timeline_duration(segments: list[Segment]) -> float:
    if segments and segments[-1].timeline_start is not None:
        return float(segments[-1].timeline_start + segments[-1].duration)
    return float(sum(segment.duration for segment in segments))


def positioned_frame_ranges(segments: list[Segment], fps: float) -> list[tuple[int, int]]:
    ranges = []
    for segment in segments:
        if segment.timeline_start is None:
            raise ValueError("Placed video requires timeline_start on every segment")
        # shared edges must round once on the project grid, rather than once per clip
        first = math.ceil(segment.timeline_start * fps - 1e-8)
        end = math.ceil((segment.timeline_start + segment.duration) * fps - 1e-8)
        ranges.append((first, end - first))
    return ranges


class PlanValidationError(ValueError):
    def __init__(
        self, field: Literal["lut", "frame_blending", "target_size", "motionade"], message: str
    ) -> None:
        super().__init__(message)
        self.field = field


@dataclass
class PlanRequest:
    source: str = ""
    profile_id: str = ""

    target_size_bytes: int | None = None

    resolution_mode: str | None = None
    custom_width: int | None = None
    custom_height: int | None = None
    short_side: int | None = None

    fps_mode: str | None = None
    custom_fps: float | None = None
    lut: LutSettings | None = None
    frame_blending: FrameBlending | None = None

    rate_control: str | None = None
    explicit_bitrate: int | None = None

    audio_bitrate: int | None = None
    keep_audio: bool | None = None
    audio_enabled: bool | None = None
    source_audio_muted: bool | None = None
    source_audio_gain_db: float | None = None
    source_audio_segments: list[Segment] | None = None
    # the source's second audio track onwards; source_audio_muted and _gain_db cover the first
    source_audio_extra_tracks: list[SourceTrackSetting] | None = None
    # the stretches of the source's first audio track that play silent
    source_audio_mute_ranges: list[MuteRange] | None = None
    audio_tracks: list[AudioTrack] | None = None
    # write every kept source audio track as one mixed track rather than one track each
    mix_audio_tracks: bool | None = None
    even_out_loudness: bool | None = None

    scaler: str | None = None

    video_encoder: str | None = None
    crf: int | None = None
    cq: int | None = None
    tune: str | None = None

    two_pass: bool | None = None
    preset: str | None = None

    workflow: str | None = None
    rate_control_method: str | None = None
    qp: int | None = None
    max_bitrate: int | None = None
    ten_bit: bool | None = None
    keyframe_seconds: float | None = None

    trim_start: float | None = None
    trim_end: float | None = None
    segments: list[Segment] | None = None
    # export only this segment (counted from one), as a file of its own
    segment_part: int | None = None
    transform: VideoTransform | None = None
    # Motionade's stages, for a Motionade export
    motionade: MotionadeSettings | None = None

    def validate(self) -> None:
        if self.resolution_mode is not None and self.resolution_mode not in VALID_RES_MODES:
            raise ValueError(f"Invalid resolution_mode: {self.resolution_mode!r}")
        if self.lut is not None and not isinstance(self.lut, LutSettings):
            raise ValueError("lut must be LUT settings")
        if self.frame_blending is not None and not isinstance(self.frame_blending, FrameBlending):
            raise ValueError("frame_blending must be FrameBlending settings")
        if self.fps_mode is not None and self.fps_mode not in VALID_FPS_MODES:
            raise ValueError(f"Invalid fps_mode: {self.fps_mode!r}")
        if self.rate_control is not None and self.rate_control not in VALID_RC_MODES:
            raise ValueError(f"Invalid rate_control: {self.rate_control!r}")
        if self.workflow is not None and self.workflow not in VALID_WORKFLOWS:
            raise ValueError(f"Invalid workflow: {self.workflow!r}")
        if (
            self.rate_control_method is not None
            and self.rate_control_method not in VALID_RC_METHODS
        ):
            raise ValueError(f"Invalid rate_control_method: {self.rate_control_method!r}")
        if self.rate_control_method == RCM_CQP:
            raise ValueError("CQP is a legacy profile setting; use CQ instead.")

        if self.resolution_mode == RES_MODE_CUSTOM:
            if self.custom_width is not None and self.custom_width < 2:
                raise ValueError("custom_width must be >= 2")
            if self.custom_height is not None and self.custom_height < 2:
                raise ValueError("custom_height must be >= 2")
        if self.short_side is not None and self.short_side < 2:
            raise ValueError("short_side must be >= 2")
        if (
            self.fps_mode == FPS_MODE_CUSTOM
            and self.custom_fps is not None
            and self.custom_fps <= 0
        ):
            raise ValueError("custom_fps must be > 0")

        if (
            self.rate_control == RC_EXPLICIT_BITRATE
            and self.explicit_bitrate is not None
            and self.explicit_bitrate < 1000
        ):
            raise ValueError("explicit_bitrate must be >= 1000 bps")

        if self.target_size_bytes is not None and self.target_size_bytes < MIN_TARGET_SIZE_BYTES:
            raise ValueError("target_size_bytes must be at least 2 MB")

        if self.scaler is not None:
            try:
                normalize_scaler(self.scaler)
            except ValueError:
                raise ValueError(f"Invalid scaler: {self.scaler!r}") from None

        if self.video_encoder is not None and self.video_encoder not in VALID_VIDEO_ENCODER_CHOICES:
            raise ValueError(f"video_encoder must be one of {sorted(VALID_VIDEO_ENCODER_CHOICES)}")

        if self.crf is not None and (self.crf < 0 or self.crf > 51):
            raise ValueError("crf must be between 0 and 51")
        if self.max_bitrate is not None:
            validate_max_bitrate(self.max_bitrate)
        if self.keyframe_seconds is not None:
            validate_keyframe_seconds(self.keyframe_seconds)

        if self.cq is not None and (self.cq < 0 or self.cq > 51):
            raise ValueError("cq must be between 0 and 51")

        if self.qp is not None and (self.qp < 0 or self.qp > 51):
            raise ValueError("qp must be between 0 and 51")

        if self.tune is not None:
            validate_tune_for_encoder(self.tune, self.video_encoder)

        if self.two_pass is not None and not isinstance(self.two_pass, bool):
            raise ValueError("two_pass must be a boolean")

        if self.preset is not None and self.preset not in VALID_PRESETS:
            raise ValueError(f"preset must be one of {sorted(VALID_PRESETS)}")

        if self.transform is not None and not isinstance(self.transform, VideoTransform):
            raise ValueError("transform must be a VideoTransform or None")

        if self.segments is not None and (self.trim_start is not None or self.trim_end is not None):
            raise ValueError("segments cannot be combined with trim_start or trim_end")
        if self.segments is not None:
            validate_segments(self.segments)
        if self.motionade is not None:
            if not isinstance(self.motionade, MotionadeSettings):
                raise ValueError("motionade must be Motionade settings")
            if self.workflow is not None and self.workflow != WORKFLOW_COMPRESSION:
                raise ValueError("Motionade exports with Compress's size and quality")
            if self.frame_blending is not None and self.frame_blending.enabled:
                raise ValueError("Motionade blends frames in its own Frame blending stage")
        if self.segment_part is not None:
            if isinstance(self.segment_part, bool) or not isinstance(self.segment_part, int):
                raise ValueError("segment_part must be a whole number")
            if not self.segments or not 1 <= self.segment_part <= len(self.segments):
                raise ValueError("segment_part must name one of the segments")
        if self.source_audio_segments is not None:
            if not isinstance(self.source_audio_segments, list):
                raise ValueError("source_audio_segments must be an array")
            if self.source_audio_segments:
                validate_segments(self.source_audio_segments)

        for name in (
            "audio_enabled",
            "source_audio_muted",
            "mix_audio_tracks",
            "even_out_loudness",
        ):
            value = getattr(self, name)
            if value is not None and not isinstance(value, bool):
                raise ValueError(f"{name} must be a boolean")
        if self.source_audio_gain_db is not None:
            if isinstance(self.source_audio_gain_db, bool) or not isinstance(
                self.source_audio_gain_db, (int, float)
            ):
                raise ValueError("source_audio_gain_db must be a number")
            if (
                not math.isfinite(float(self.source_audio_gain_db))
                or self.source_audio_gain_db < -60
                or self.source_audio_gain_db > 12
            ):
                raise ValueError("source_audio_gain_db must be between -60 and 12")
        if self.source_audio_extra_tracks is not None:
            if not isinstance(self.source_audio_extra_tracks, list):
                raise ValueError("source_audio_extra_tracks must be an array")
            if len(self.source_audio_extra_tracks) > MAX_SOURCE_AUDIO_TRACKS:
                raise ValueError("source_audio_extra_tracks has too many tracks")
            if not all(
                isinstance(item, SourceTrackSetting) for item in self.source_audio_extra_tracks
            ):
                raise ValueError("source_audio_extra_tracks items must be track settings")
            for item in self.source_audio_extra_tracks:
                _validate_mute_ranges(item.mute_ranges)
        if self.source_audio_mute_ranges is not None:
            if not isinstance(self.source_audio_mute_ranges, list):
                raise ValueError("source_audio_mute_ranges must be an array")
            _validate_mute_ranges(tuple(self.source_audio_mute_ranges))
        if self.audio_tracks is not None:
            if not isinstance(self.audio_tracks, list):
                raise ValueError("audio_tracks must be an array")
            validate_audio_tracks(self.audio_tracks)

        if self.trim_start is not None:
            if isinstance(self.trim_start, bool) or not isinstance(self.trim_start, (int, float)):
                raise ValueError("trim_start must be a number")
            if not math.isfinite(float(self.trim_start)):
                raise ValueError("trim_start must be finite")
            if self.trim_start < 0:
                raise ValueError("trim_start must be >= 0")
        if self.trim_end is not None:
            if isinstance(self.trim_end, bool) or not isinstance(self.trim_end, (int, float)):
                raise ValueError("trim_end must be a number")
            if not math.isfinite(float(self.trim_end)):
                raise ValueError("trim_end must be finite")
            if self.trim_end <= 0:
                raise ValueError("trim_end must be > 0")
        if (
            self.trim_start is not None
            and self.trim_end is not None
            and self.trim_end <= self.trim_start
        ):
            raise ValueError("trim_end must be greater than trim_start")

        if (
            self.workflow is not None
            and self.rate_control is not None
            and self.rate_control_method is not None
            and self.video_encoder is not None
            and self.two_pass is not None
        ):
            validate_rate_control_matrix(
                self.workflow,
                self.rate_control,
                self.rate_control_method,
                self.video_encoder,
                self.two_pass,
            )


@dataclass
class EncodePlan:
    source: str
    output: str
    target_width: int = 0
    target_height: int = 0
    target_fps: float = 0.0
    lut: LutSettings = field(default_factory=LutSettings)
    frame_blending: FrameBlending = field(default_factory=FrameBlending)
    video_bitrate: int = 0
    original_video_bitrate: int = 0
    # the most video bitrate worth spending on this source (its own, with room for its codec
    # and a larger picture), so a size retry never grows it past that; 0 sets no limit
    max_video_bitrate: int = 0
    resolution_mode: str = RES_MODE_SOURCE
    fps_mode: str = FPS_MODE_SOURCE
    rate_control: str = RC_TARGET_SIZE
    apply_scale: bool = False
    apply_fps_filter: bool = False
    scaler: str = SCALER_NEIGHBOR
    audio_bitrate: int = 0
    audio_channels: int = 2
    audio_sample_rate: int = 44100
    copy_audio: bool = False
    audio_enabled: bool = True
    source_audio_muted: bool = False
    source_audio_gain_db: float = 0.0
    source_audio_segments: list[Segment] | None = None
    # the source audio tracks the export keeps, each with its own volume; added audio is
    # mixed into the first. None is a plan from before tracks were chosen, which keeps the
    # first one only
    source_audio_tracks: list[SourceAudioTrack] | None = None
    audio_tracks: list[AudioTrack] = field(default_factory=list)
    # the kept tracks are written as one mixed track; a plan from before the choice existed
    # wrote each as its own, so that stays the default here and the planner asks for the mix
    mix_audio_tracks: bool = False
    even_out_loudness: bool = False
    two_pass: bool = True
    preset: str = "medium"
    crf: int = 23
    video_encoder: str = "libx264"
    tune: str = ""
    estimated_size: int = 0
    target_size: int = 0
    explicit_bitrate: int = 0
    lut_filter_path: str = ""
    source_info: VideoInfo | None = None
    # seconds to the first keyframe of a source cut without starting on one; the export shows
    # that keyframe's picture in place of the ones before it, which can't be decoded
    clean_start: float = 0.0
    profile_id: str = ""
    workflow: str = WORKFLOW_COMPRESSION
    rate_control_method: str = RCM_CBR
    cq: int = 23
    qp: int = 23
    trim_start: float = 0.0
    trim_end: float = 0.0
    segments: list[Segment] = field(default_factory=list)
    # the timeline segment this export holds alone, counted from one; None is the whole timeline
    segment_part: int | None = None
    transform: VideoTransform = field(default_factory=VideoTransform)
    keep_file_dates: bool = False
    replace_existing: bool = False
    # a Motionade export writes its settings into the file's comment
    motionade_settings_in_file: bool = False
    # the most a Quality export may spend at any moment, in bits per second; 0 sets no cap.
    # A size or bitrate goal already sets its own, so the planner leaves this 0 for those
    bitrate_cap: int = 0
    ten_bit: bool = False
    # 0 keeps the encoder's own keyframe spacing
    keyframe_seconds: float = 0.0
    # the planner only sets this when FFmpeg has the filters to do it
    tone_map_hdr: bool = False
    # plain sentences about what this export will change or leave out
    warnings: list[str] = field(default_factory=list)
    # set for Save as GIF: the picture of this plan is written as a GIF with these settings
    gif: GifSettings | None = None
    # set for a Motionade export: its stages make the pictures the encoder gets
    motionade: MotionadeSettings | None = None

    @property
    def effective_segments(self) -> list[Segment]:
        if self.segments:
            return list(self.segments)
        if self.trim_end > self.trim_start:
            return [Segment(float(self.trim_start), float(self.trim_end))]
        if self.source_info is not None and self.source_info.duration > 0:
            return [Segment(0.0, float(self.source_info.duration))]
        return []

    @property
    def effective_duration(self) -> float:
        return segment_timeline_duration(self.effective_segments)

    @property
    def selected_duration(self) -> float:
        return float(sum(segment.duration for segment in self.effective_segments))

    @property
    def trim_duration(self) -> float:
        """Legacy name for the selected duration"""

        return self.effective_duration

    @property
    def segment_count(self) -> int:
        return len(self.effective_segments)

    @property
    def aims_for_size(self) -> bool:
        """Whether the encode works to target_size: Compress with the Size goal."""
        return (
            self.workflow == WORKFLOW_COMPRESSION
            and self.rate_control_method not in QUALITY_RC_METHODS
            and self.target_size > 0
        )

    @property
    def has_trim(self) -> bool:
        segments = self.effective_segments
        if len(segments) != 1:
            return bool(segments)
        segment = segments[0]
        if segment.start > 0.001:
            return True
        full = float(self.source_info.duration) if self.source_info is not None else 0.0
        return bool(full > 0 and segment.end < full - 0.001)

    @property
    def kept_source_tracks(self) -> list[SourceAudioTrack]:
        if self.source_audio_tracks is not None:
            return list(self.source_audio_tracks)
        if self.source_audio_muted:
            return []
        return [SourceAudioTrack(0, self.source_audio_gain_db)]

    @property
    def output_audio_track_count(self) -> int:
        """How many audio tracks the export writes when it writes any"""
        if self.mix_audio_tracks:
            return 1
        return max(1, len(self.kept_source_tracks))

    @property
    def total_audio_bitrate(self) -> int:
        """audio_bitrate is per track, and each written audio track is encoded at it"""
        return self.audio_bitrate * self.output_audio_track_count

    def to_dict(self) -> dict[str, Any]:
        import dataclasses

        d = dataclasses.asdict(self)
        d["segments"] = [segment.to_dict() for segment in self.segments]
        if self.source_audio_segments is not None:
            d["source_audio_segments"] = [
                segment.to_dict() for segment in self.source_audio_segments
            ]
        if self.source_info is not None:
            d["source_info"] = dataclasses.asdict(self.source_info)
        else:
            d["source_info"] = None
        d["motionade"] = self.motionade.to_dict() if self.motionade is not None else None
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EncodePlan:
        data = dict(data)
        data["lut"] = LutSettings.from_dict(data.get("lut", {}))
        data["frame_blending"] = FrameBlending.from_dict(data.get("frame_blending", {}))
        info = data.pop("source_info", None)
        transform_data = data.pop("transform", None)
        segments_data = data.pop("segments", None)
        source_audio_segments_data = data.pop("source_audio_segments", None)
        source_audio_tracks_data = data.pop("source_audio_tracks", None)
        audio_tracks_data = data.pop("audio_tracks", None)
        gif_data = data.pop("gif", None)
        motionade_data = data.pop("motionade", None)
        for field_name, default in [
            ("resolution_mode", RES_MODE_SOURCE),
            ("fps_mode", FPS_MODE_SOURCE),
            ("rate_control", RC_TARGET_SIZE),
            ("apply_scale", False),
            ("apply_fps_filter", False),
            ("explicit_bitrate", 0),
            ("copy_audio", False),
            ("audio_enabled", True),
            ("source_audio_muted", False),
            ("source_audio_gain_db", 0.0),
            ("scaler", SCALER_NEIGHBOR),
            ("workflow", WORKFLOW_COMPRESSION),
            ("rate_control_method", RCM_CBR),
            ("cq", 23),
            ("qp", 23),
            ("trim_start", 0.0),
            ("trim_end", 0.0),
        ]:
            if field_name not in data:
                data[field_name] = default
        plan = cls(**{k: v for k, v in data.items() if k in _fields_for(cls)})
        if gif_data is not None:
            plan.gif = GifSettings.from_dict(gif_data)
        if motionade_data is not None:
            plan.motionade = MotionadeSettings.from_dict(motionade_data)
        if transform_data is not None:
            if not isinstance(transform_data, dict):
                raise ValueError("transform must be an object or null")
            plan.transform = VideoTransform.from_dict(transform_data)
        if info and isinstance(info, dict):
            plan.source_info = VideoInfo(
                **{k: v for k, v in info.items() if k in _fields_for(VideoInfo)}
            )
            streams = info.get("audio_streams")
            plan.source_info.audio_streams = [
                AudioStreamInfo(
                    **{k: v for k, v in item.items() if k in _fields_for(AudioStreamInfo)}
                )
                for item in (streams if isinstance(streams, list) else [])
                if isinstance(item, dict)
            ]
        if segments_data is not None:
            if not isinstance(segments_data, list):
                raise ValueError("segments must be an array")
            plan.segments = [Segment.from_dict(item) for item in segments_data]
            if plan.segments:
                validate_segments(
                    plan.segments,
                    float(plan.source_info.duration) if plan.source_info is not None else None,
                )
            if len(plan.segments) == 1:
                plan.trim_start = float(plan.segments[0].start)
                plan.trim_end = float(plan.segments[0].end)
            elif len(plan.segments) > 1:
                plan.trim_start = 0.0
                plan.trim_end = 0.0
        if not plan.segments and plan.source_info is not None:
            # Load legacy trim fields as one segment
            legacy_start = float(plan.trim_start or 0.0)
            legacy_end = float(plan.trim_end or plan.source_info.duration)
            plan.segments = [Segment(legacy_start, legacy_end)]
            validate_segments(plan.segments, float(plan.source_info.duration))
        if source_audio_segments_data is not None:
            if not isinstance(source_audio_segments_data, list):
                raise ValueError("source_audio_segments must be an array")
            plan.source_audio_segments = [
                Segment.from_dict(item) for item in source_audio_segments_data
            ]
            if plan.source_audio_segments:
                validate_segments(
                    plan.source_audio_segments,
                    float(plan.source_info.duration) if plan.source_info is not None else None,
                )
        if source_audio_tracks_data is not None:
            if not isinstance(source_audio_tracks_data, list):
                raise ValueError("source_audio_tracks must be an array")
            plan.source_audio_tracks = [
                SourceAudioTrack.from_dict(item) for item in source_audio_tracks_data
            ]
        if audio_tracks_data is not None:
            if not isinstance(audio_tracks_data, list):
                raise ValueError("audio_tracks must be an array")
            plan.audio_tracks = [AudioTrack.from_dict(item) for item in audio_tracks_data]
            source_limit = (
                max(
                    plan.effective_duration,
                    float(plan.source_info.duration) if plan.source_info is not None else 0.0,
                )
                if plan.segments and plan.segments[0].timeline_start is not None
                else (
                    float(plan.source_info.duration)
                    if plan.source_info is not None and plan.source_info.duration > 0
                    else plan.effective_duration or None
                )
            )
            validate_audio_tracks(plan.audio_tracks, source_limit)
        return plan


@dataclass
class Profile:
    name: str
    target_size_bytes: int = DISCORD_NITRO_BASIC_LIMIT

    resolution_mode: str = RES_MODE_SOURCE
    max_width: int = 1920
    max_height: int = 1080
    custom_width: int = 1920
    custom_height: int = 1080
    short_side: int = 1080

    fps_mode: str = FPS_MODE_SOURCE
    max_fps: float = 30.0
    custom_fps: float = 30.0
    lut: LutSettings = field(default_factory=LutSettings)
    frame_blending: FrameBlending = field(default_factory=FrameBlending)

    rate_control: str = RC_TARGET_SIZE
    explicit_bitrate: int = 0

    scaler: str = SCALER_LANCZOS

    audio_bitrate: int = 128_000
    audio_channels: int = 2
    audio_sample_rate: int = 44100
    keep_audio: bool = False

    preset: str = "medium"
    two_pass: bool = True

    video_encoder: str = "libx264"
    crf: int = 23
    tune: str = ""

    workflow: str = WORKFLOW_COMPRESSION
    rate_control_method: str = RCM_CBR
    cq: int = 23
    qp: int = 23
    max_bitrate: int = 0
    ten_bit: bool = False
    # 0 keeps the encoder's own keyframe spacing
    keyframe_seconds: float = 0.0

    transform_intent: ProfileTransformIntent | None = None
    # set for a Motionade profile, which is saved in its own file so an older Tuck never reads it
    motionade: MotionadeSettings | None = None

    profile_id: str | None = None
    schema_version: int = PROFILE_SCHEMA_VERSION

    _ID_RE: ClassVar = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

    def __post_init__(self) -> None:
        if not isinstance(self.lut, LutSettings):
            raise ValueError("lut must be LUT settings")
        if not isinstance(self.frame_blending, FrameBlending):
            raise ValueError("frame_blending must be FrameBlending settings")
        if self.profile_id is None:
            self.profile_id = uuid.uuid4().hex[:12]
        elif not self.profile_id:
            raise ValueError("profile_id must be non-empty string, or None to auto-generate")
        if not self._ID_RE.match(self.profile_id):
            msg = f"Invalid profile_id {self.profile_id!r}: must match {self._ID_RE.pattern}"
            raise ValueError(msg)
        self.profile_id = normalize_profile_id(self.profile_id)
        if self.schema_version < 1:
            self.schema_version = PROFILE_SCHEMA_VERSION
        if self.transform_intent is not None and not isinstance(
            self.transform_intent, ProfileTransformIntent
        ):
            raise ValueError("transform_intent must be a ProfileTransformIntent or None")
        if self.motionade is not None:
            if not isinstance(self.motionade, MotionadeSettings):
                raise ValueError("motionade must be Motionade settings or None")
            if self.workflow != WORKFLOW_COMPRESSION:
                raise ValueError("Motionade exports with Compress's size and quality")
            if self.frame_blending.enabled:
                raise ValueError("Motionade blends frames in its own Frame blending stage")

    def to_dict(self) -> dict[str, Any]:
        data = {
            "profile_id": self.profile_id,
            "name": self.name,
            "target_size_bytes": self.target_size_bytes,
            "resolution_mode": self.resolution_mode,
            "max_width": self.max_width,
            "max_height": self.max_height,
            "custom_width": self.custom_width,
            "custom_height": self.custom_height,
            "short_side": self.short_side,
            "fps_mode": self.fps_mode,
            "max_fps": self.max_fps,
            "custom_fps": self.custom_fps,
            "lut": self.lut.to_dict(),
            "frame_blending": self.frame_blending.to_dict(),
            "rate_control": self.rate_control,
            "explicit_bitrate": self.explicit_bitrate,
            "scaler": self.scaler,
            "audio_bitrate": self.audio_bitrate,
            "audio_channels": self.audio_channels,
            "audio_sample_rate": self.audio_sample_rate,
            "keep_audio": self.keep_audio,
            "preset": self.preset,
            "two_pass": self.two_pass,
            "video_encoder": self.video_encoder,
            "crf": self.crf,
            "tune": self.tune,
            "workflow": self.workflow,
            "rate_control_method": self.rate_control_method,
            "cq": self.cq,
            "qp": self.qp,
            "schema_version": self.schema_version,
        }
        # written only when set, so a profile that doesn't use them still loads in Tuck 0.7.1,
        # which refuses fields it doesn't know
        if self.max_bitrate:
            data["max_bitrate"] = self.max_bitrate
        if self.ten_bit:
            data["ten_bit"] = True
        if self.keyframe_seconds:
            data["keyframe_seconds"] = self.keyframe_seconds
        if self.transform_intent is not None:
            data["transform_intent"] = self.transform_intent.to_dict()
        if self.motionade is not None:
            data["motionade"] = self.motionade.to_dict()
        return data

    @property
    def is_motionade(self) -> bool:
        return self.motionade is not None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Profile:
        defaults_v3: dict[str, Any] = {
            "resolution_mode": RES_MODE_LIMIT,
            "custom_width": data.get("max_width", 1920),
            "custom_height": data.get("max_height", 1080),
            "fps_mode": FPS_MODE_LIMIT,
            "custom_fps": data.get("max_fps", 30.0),
            "keep_audio": False,
            "rate_control": RC_TARGET_SIZE,
            "explicit_bitrate": 0,
            "workflow": WORKFLOW_COMPRESSION,
            "rate_control_method": RCM_CBR,
            "cq": data.get("qp", 23),
            "qp": data.get("qp", 23),
        }
        merged = {**defaults_v3, **data}
        if isinstance(merged.get("profile_id"), str):
            merged["profile_id"] = normalize_profile_id(merged["profile_id"])
        if (
            data.get("profile_id") in (PROFILE_ID_1440P_UPSCALE, PROFILE_ID_4K_UPSCALE)
            and data.get("schema_version", 1) < 3
        ):
            merged["workflow"] = WORKFLOW_UPSCALE
            merged["rate_control_method"] = RCM_CRF
            merged["crf"] = 18
            merged["two_pass"] = False
        source_schema_version = merged.get("schema_version", 1)
        merged["rate_control_method"] = stored_rate_control_method(
            merged.get("workflow", WORKFLOW_COMPRESSION),
            merged.get("rate_control_method", RCM_CBR),
            source_schema_version,
        )
        if source_schema_version < 4 or (
            merged.get("workflow", WORKFLOW_COMPRESSION) == WORKFLOW_COMPRESSION
            and merged.get("rate_control") == RC_EXPLICIT_BITRATE
        ):
            merged = _migrate_profile_data(merged)
        if source_schema_version < PROFILE_SCHEMA_VERSION:
            merged = _migrate_builtin_profile_defaults(merged, source_schema_version)
            merged["schema_version"] = PROFILE_SCHEMA_VERSION
        merged = _follow_discord_nitro(merged)
        _validate_profile_dict(merged)
        transform_data = merged.get("transform_intent")
        return cls(
            name=merged["name"],
            target_size_bytes=merged.get("target_size_bytes", DISCORD_NITRO_BASIC_LIMIT),
            resolution_mode=merged.get("resolution_mode", RES_MODE_SOURCE),
            max_width=merged.get("max_width", 1920),
            max_height=merged.get("max_height", 1080),
            custom_width=merged.get("custom_width", 1920),
            custom_height=merged.get("custom_height", 1080),
            short_side=merged.get("short_side", 1080),
            fps_mode=merged.get("fps_mode", FPS_MODE_SOURCE),
            max_fps=merged.get("max_fps", 30.0),
            custom_fps=merged.get("custom_fps", 30.0),
            lut=LutSettings.from_dict(merged.get("lut", {})),
            frame_blending=FrameBlending.from_dict(merged.get("frame_blending", {})),
            rate_control=merged.get("rate_control", RC_TARGET_SIZE),
            explicit_bitrate=merged.get("explicit_bitrate", 0),
            # a profile saved before scaling was a choice used neighbor
            scaler=merged.get("scaler", SCALER_NEIGHBOR),
            audio_bitrate=merged.get("audio_bitrate", 128_000),
            audio_channels=merged.get("audio_channels", 2),
            audio_sample_rate=merged.get("audio_sample_rate", 44100),
            keep_audio=bool(merged.get("keep_audio", False)),
            preset=merged.get("preset", "medium"),
            two_pass=merged.get("two_pass", True),
            video_encoder=merged.get("video_encoder", "libx264"),
            crf=merged.get("crf", 23),
            tune=merged.get("tune", ""),
            workflow=merged.get("workflow", WORKFLOW_COMPRESSION),
            rate_control_method=merged.get("rate_control_method", RCM_CBR),
            cq=merged.get("cq", merged.get("qp", 23)),
            qp=merged.get("qp", 23),
            max_bitrate=int(merged.get("max_bitrate", 0)),
            ten_bit=merged.get("ten_bit", False),
            keyframe_seconds=float(merged.get("keyframe_seconds", 0)),
            transform_intent=(
                ProfileTransformIntent.from_dict(transform_data)
                if transform_data is not None
                else None
            ),
            motionade=(
                MotionadeSettings.from_dict(merged["motionade"])
                if merged.get("motionade") is not None
                else None
            ),
            profile_id=merged.get("profile_id") or None,
            schema_version=merged.get("schema_version", PROFILE_SCHEMA_VERSION),
        )


@dataclass
class QueueItem:
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    plan: EncodePlan | CutPlan | None = None
    state: QueueState = QueueState.PENDING
    progress: float = 0.0
    progress_info: EncodeProgress | None = None
    status_text: str = ""
    error: str = ""
    error_detail: str = ""
    error_code: str = ""
    result_path: str = ""
    result_size: int = 0
    added_at: str = ""
    started_at: str = ""
    finished_at: str = ""
    # the encoder the export really ran with, which Auto picks at run time
    effective_encoder: str = ""
    encoder_fallback: str = ""
    # came back from an earlier run of Tuck rather than from this session's Library
    restored: bool = False


@dataclass
class AppSettings:
    version: int = 2
    default_profile_id: str = PROFILE_ID_DISCORD_FREE
    profile_ids_version: int = 1
    default_scaler: str = SCALER_LANCZOS
    output_dir: str = ""
    ffmpeg_path: str = ""
    ffprobe_path: str = ""
    encoder_cache_days: int = 7
    check_updates: bool = True
    last_update_check: str = ""
    compression_suffix: str = "_tucked_{size}"
    # {fps} is the export's frame rate; left out by default, since most keep the recording's
    motionade_suffix: str = "_motionade"
    upscale_suffix: str = "_upscaled_{width}x{height}"
    clear_completed_automatically: bool = False
    # a video leaves the Library once its export finishes
    remove_after_export: bool = False
    open_output_folder_after_queue: bool = False
    last_task: str = WORKFLOW_COMPRESSION
    last_compress_profile_id: str = ""
    last_upscale_profile_id: str = ""
    last_motionade_profile_id: str = ""
    left_sidebar_width: int = 240
    timeline_height: int = 0
    inspector_start_panel: str = "export"
    last_inspector_panel: str = "export"
    hidden_ui: list[str] = field(default_factory=list)
    start_task: str = START_TASK_LAST
    cut_suffix: str = DEFAULT_CUT_SUFFIX
    timeline_snap: bool = True
    timeline_keyframes: bool = True
    timeline_frames: bool = True
    timeline_preserve_source: bool = True
    timeline_frame_mode: str = "center"
    shortcut_overrides: dict[str, list[str]] = field(default_factory=dict)
    accent_color: str = "violet"
    interface_size: str = "default"
    text_size: str = "default"
    animations: bool = True
    time_format: str = "seconds"
    output_location: str = OUTPUT_LOCATION_SOURCE
    output_subfolder: str = DEFAULT_OUTPUT_SUBFOLDER
    keep_file_dates: bool = False
    # a Motionade export carries its settings in its comment, so Import settings… reads them back
    motionade_settings_in_exports: bool = True
    notify_when_done: bool = True
    # a finished export started on its own (not Compress all) goes on the clipboard, off by default
    copy_finished_export: bool = False
    keep_awake: bool = True
    background_exports: bool = False
    reopen_last_videos: bool = False
    last_session_files: list[str] = field(default_factory=list)
    # a video added again gets the edits it had, kept per file in the data folder
    remember_edits: bool = True
    # the Save as GIF settings last saved with, which the dialog opens with
    gif_settings: dict[str, Any] = field(default_factory=dict)
    loop_playback: bool = True
    timeline_style: str = "graphite"
    skip_seconds: str = "3"
    name_taken: str = "number"
    pinned_profile_ids: list[str] = field(default_factory=list)
    hidden_profile_ids: list[str] = field(default_factory=list)
    window_width: int = 1240
    window_height: int = 800
    profiles: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        import dataclasses

        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AppSettings:
        data = migrate_profile_ids(data)
        valid_keys = {f.name for f in fields(cls)}
        filtered = {k: v for k, v in data.items() if k in valid_keys}
        return cls(**filtered)


DEFAULT_PROFILES: list[Profile] = [
    Profile(
        profile_id=PROFILE_ID_DISCORD_FREE,
        name="Discord Free - 20MB",
        target_size_bytes=DISCORD_FREE_LIMIT,
        resolution_mode=RES_MODE_SOURCE,
        max_width=3840,
        max_height=2160,
        fps_mode=FPS_MODE_SOURCE,
        rate_control=RC_TARGET_SIZE,
        keep_audio=True,
        workflow=WORKFLOW_COMPRESSION,
        rate_control_method=RCM_CBR,
    ),
    Profile(
        profile_id=PROFILE_ID_DISCORD_NITRO_BASIC,
        name="Discord Nitro Basic - 50MB",
        target_size_bytes=DISCORD_NITRO_BASIC_LIMIT,
        resolution_mode=RES_MODE_SOURCE,
        max_width=3840,
        max_height=2160,
        fps_mode=FPS_MODE_SOURCE,
        rate_control=RC_TARGET_SIZE,
        keep_audio=True,
        workflow=WORKFLOW_COMPRESSION,
        rate_control_method=RCM_CBR,
    ),
    Profile(
        profile_id=PROFILE_ID_DISCORD_NITRO,
        name="Discord Nitro - 1GB",
        target_size_bytes=DISCORD_NITRO_LIMIT,
        resolution_mode=RES_MODE_SOURCE,
        max_width=3840,
        max_height=2160,
        fps_mode=FPS_MODE_SOURCE,
        rate_control=RC_TARGET_SIZE,
        keep_audio=True,
        workflow=WORKFLOW_COMPRESSION,
        rate_control_method=RCM_CBR,
    ),
    Profile(
        profile_id=PROFILE_ID_1440P_UPSCALE,
        name="1440p Upscale",
        target_size_bytes=500 * 1024 * 1024,
        resolution_mode=RES_MODE_SHORT_SIDE,
        custom_width=2560,
        custom_height=1440,
        short_side=1440,
        fps_mode=FPS_MODE_SOURCE,
        rate_control=RC_TARGET_SIZE,
        scaler=SCALER_LANCZOS,
        keep_audio=True,
        workflow=WORKFLOW_UPSCALE,
        rate_control_method=RCM_CRF,
        crf=18,
        two_pass=False,
        preset="medium",
    ),
    Profile(
        profile_id=PROFILE_ID_4K_UPSCALE,
        name="4K Upscale",
        target_size_bytes=500 * 1024 * 1024,
        resolution_mode=RES_MODE_SHORT_SIDE,
        custom_width=3840,
        custom_height=2160,
        short_side=2160,
        fps_mode=FPS_MODE_SOURCE,
        rate_control=RC_TARGET_SIZE,
        scaler=SCALER_LANCZOS,
        keep_audio=True,
        workflow=WORKFLOW_UPSCALE,
        rate_control_method=RCM_CRF,
        crf=18,
        two_pass=False,
        preset="medium",
    ),
]

PROFILE_ID_LEGACY_CUSTOM = "custom"


def profiles_to_dicts(profiles: list[Profile]) -> list[dict[str, Any]]:
    return [p.to_dict() for p in profiles]


def dicts_to_profiles(data: list[dict[str, Any]]) -> list[Profile]:
    replacements = profile_id_migrations(data)
    return [
        Profile.from_dict({**d, "profile_id": replacements[d["profile_id"]]})
        if isinstance(d.get("profile_id"), str) and d["profile_id"] in replacements
        else Profile.from_dict(d)
        for d in data
    ]


def profile_id_migrations(data: list[dict[str, Any]], previous: object = None) -> dict[str, str]:
    ids = {
        entry["profile_id"]
        for entry in data
        if isinstance(entry, dict) and isinstance(entry.get("profile_id"), str)
    }
    if "discord-10mb" not in ids or PROFILE_ID_DISCORD_FREE not in ids:
        if isinstance(previous, dict):
            target = previous.get(PROFILE_ID_DISCORD_FREE)
            if isinstance(target, str) and target in ids and target != PROFILE_ID_DISCORD_FREE:
                return {PROFILE_ID_DISCORD_FREE: target}
        return {}
    # a previously imported custom profile may already use the new built-in id
    replacement = f"{PROFILE_ID_DISCORD_FREE}-custom"
    suffix = 2
    while replacement in ids:
        replacement = f"{PROFILE_ID_DISCORD_FREE}-custom-{suffix}"
        suffix += 1
    return {PROFILE_ID_DISCORD_FREE: replacement}


def export_profiles_json(profiles: list[Profile], path: Path) -> None:
    data = {
        "version": PROFILE_SCHEMA_VERSION,
        "profiles": profiles_to_dicts(profiles),
    }
    raw = json.dumps(data, indent=2, ensure_ascii=False)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(raw, encoding="utf-8")
        tmp.replace(path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise


class NewerProfileFileError(ValueError):
    """a profile file written by a newer Tuck, which this one may read wrong"""


def import_profiles_json(path: Path) -> list[Profile]:
    profiles, _ = read_profiles_json(path)
    return profiles


def read_profiles_json(path: Path) -> tuple[list[Profile], dict[str, str]]:
    raw = path.read_text(encoding="utf-8")
    if not raw.strip():
        raise ValueError("Profile file is empty")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid JSON in profile file: {e}") from e
    if not isinstance(data, dict):
        raise ValueError("Profile file must be a JSON object")
    file_version = data.get("version", 1)
    if file_version > PROFILE_SCHEMA_VERSION:
        raise NewerProfileFileError(
            f"Profile schema version {file_version} is newer than "
            f"supported version {PROFILE_SCHEMA_VERSION}"
        )
    profiles_data = data.get("profiles")
    if profiles_data is None:
        raise ValueError("Profile file missing 'profiles' key")
    if not isinstance(profiles_data, list):
        raise ValueError("'profiles' must be a list")
    if not profiles_data:
        raise ValueError("Profile file contains no profiles")
    return dicts_to_profiles(profiles_data), profile_id_migrations(
        profiles_data, data.get("profile_id_migrations")
    )


_PROFILE_REQUIRED = frozenset({"name", "profile_id"})
_PROFILE_KNOWN = frozenset(
    {
        "profile_id",
        "name",
        "target_size_bytes",
        "resolution_mode",
        "max_width",
        "max_height",
        "custom_width",
        "custom_height",
        "short_side",
        "fps_mode",
        "max_fps",
        "custom_fps",
        "lut",
        "frame_blending",
        "rate_control",
        "explicit_bitrate",
        "audio_bitrate",
        "audio_channels",
        "audio_sample_rate",
        "keep_audio",
        "preset",
        "two_pass",
        "video_encoder",
        "crf",
        "tune",
        "schema_version",
        "scaler",
        "workflow",
        "rate_control_method",
        "cq",
        "qp",
        "max_bitrate",
        "ten_bit",
        "keyframe_seconds",
        "transform_intent",
        "motionade",
    }
)


def _migrate_profile_data(data: dict[str, Any]) -> dict[str, Any]:
    data = dict(data)
    version = data.get("schema_version", 1)
    workflow = data.get("workflow", WORKFLOW_COMPRESSION)
    encoder = data.get("video_encoder", "libx264")
    method = data.get("rate_control_method", RCM_CBR)

    if workflow == WORKFLOW_COMPRESSION:
        data["rate_control"] = RC_TARGET_SIZE
        data["explicit_bitrate"] = 0
        data["rate_control_method"] = RCM_CBR if encoder in CPU_ENCODERS else RCM_VBR
        data["two_pass"] = bool(data.get("two_pass", True)) and encoder in CPU_ENCODERS
    else:
        if method == RCM_CQP:
            data["rate_control"] = RC_TARGET_SIZE
        elif encoder in NVENC_ENCODERS and method == RCM_CRF:
            data["rate_control_method"] = RCM_CQ
            data["cq"] = data.get("cq", data.get("qp", 23))
            data["rate_control"] = RC_TARGET_SIZE
        elif method in (RCM_CBR, RCM_VBR):
            data["rate_control"] = RC_EXPLICIT_BITRATE
        elif encoder in CPU_ENCODERS:
            data["rate_control_method"] = RCM_CRF
            data["rate_control"] = RC_TARGET_SIZE
        else:
            data["rate_control_method"] = RCM_CQ
            data["rate_control"] = RC_TARGET_SIZE
            data["cq"] = data.get("cq", data.get("qp", 23))
        data["two_pass"] = False

    data["preset"] = native_preset_for_encoder(data.get("preset", "medium"), encoder)
    if version < PROFILE_SCHEMA_VERSION:
        data["schema_version"] = PROFILE_SCHEMA_VERSION
    return data


_LEGACY_DISCORD_FREE_DEFAULTS: dict[str, Any] = {
    "profile_id": PROFILE_ID_DISCORD_FREE,
    "name": "Discord Free - 10MB",
    "target_size_bytes": 10 * 1024 * 1024,
    "resolution_mode": RES_MODE_SOURCE,
    "max_width": 3840,
    "max_height": 2160,
    "custom_width": 1920,
    "custom_height": 1080,
    "fps_mode": FPS_MODE_SOURCE,
    "max_fps": 30.0,
    "custom_fps": 30.0,
    "rate_control": RC_TARGET_SIZE,
    "explicit_bitrate": 0,
    "scaler": SCALER_NEIGHBOR,
    "audio_bitrate": 128_000,
    "audio_channels": 2,
    "audio_sample_rate": 44100,
    "keep_audio": True,
    "preset": "medium",
    "two_pass": True,
    "video_encoder": "libx264",
    "crf": 23,
    "tune": "",
    "workflow": WORKFLOW_COMPRESSION,
    "rate_control_method": RCM_CBR,
    "cq": 23,
    "qp": 23,
    "transform_intent": None,
}


# the box the built-in Upscale profiles fitted videos into before they sized the short side
_LEGACY_UPSCALE_SIZES: dict[str, tuple[str, int, int, int, str]] = {
    PROFILE_ID_1440P_UPSCALE: ("1440p Upscale (2560x1440)", 2560, 1440, 1440, "1440p Upscale"),
    PROFILE_ID_4K_UPSCALE: ("4K Upscale (3840x2160)", 3840, 2160, 2160, "4K Upscale"),
}


def _follow_discord_nitro(data: dict[str, Any]) -> dict[str, Any]:
    """The saved Nitro preset follows Discord to 1 GB while it still has the old name and size.

    It isn't tied to a schema version, because 0.7.x saved it at the current one. A preset that
    was renamed or resized is the user's own and stays as it is.
    """
    if (
        data.get("profile_id") != PROFILE_ID_DISCORD_NITRO
        or data.get("name") != "Discord Nitro - 500MB"
        or data.get("target_size_bytes") != 500 * 1024 * 1024
    ):
        return data
    return {**data, "name": "Discord Nitro - 1GB", "target_size_bytes": DISCORD_NITRO_LIMIT}


def _migrate_builtin_profile_defaults(
    data: dict[str, Any], source_schema_version: int
) -> dict[str, Any]:
    """Moves built-in profiles to new defaults; a user's own profiles keep what they saved."""
    migrated = dict(data)
    if all(data.get(key) == expected for key, expected in _LEGACY_DISCORD_FREE_DEFAULTS.items()):
        migrated["name"] = "Discord Free - 20MB"
        migrated["target_size_bytes"] = DISCORD_FREE_LIMIT

    profile_id = data.get("profile_id")
    if source_schema_version >= SCHEMA_SMOOTH_SHORT_SIDE or profile_id not in BUILTIN_PROFILE_IDS:
        return migrated
    # neighbor was the only default before, so it says nothing about the video
    if data.get("scaler", SCALER_NEIGHBOR) == SCALER_NEIGHBOR:
        migrated["scaler"] = SCALER_LANCZOS
    legacy = _LEGACY_UPSCALE_SIZES.get(str(profile_id))
    if legacy is not None:
        old_name, width, height, short_side, new_name = legacy
        # a box that was changed by hand is the user's choice and stays a box
        if (
            data.get("resolution_mode") == RES_MODE_CUSTOM
            and data.get("custom_width") == width
            and data.get("custom_height") == height
        ):
            migrated["resolution_mode"] = RES_MODE_SHORT_SIDE
            migrated["short_side"] = short_side
        if data.get("name") == old_name:
            migrated["name"] = new_name
    return migrated


def validate_max_bitrate(value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("max_bitrate must be a number")
    if value != 0 and not MAX_BITRATE_MIN <= value <= MAX_BITRATE_MAX:
        raise ValueError("max_bitrate must be 0 or from 0.1 to 1000 Mbps")


def validate_keyframe_seconds(value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("keyframe_seconds must be a number")
    if not 0 <= value <= KEYFRAME_SECONDS_MAX:
        raise ValueError(f"keyframe_seconds must be from 0 to {KEYFRAME_SECONDS_MAX}")


def _validate_profile_dict(data: dict[str, Any]) -> None:
    if not isinstance(data, dict):
        raise ValueError("Profile must be a JSON object")
    missing = _PROFILE_REQUIRED - set(data.keys())
    if missing:
        raise ValueError(f"Profile missing required fields: {', '.join(sorted(missing))}")
    unknown = set(data.keys()) - _PROFILE_KNOWN
    if unknown:
        raise ValueError(f"Profile has unknown fields: {', '.join(sorted(unknown))}")

    transform_intent = data.get("transform_intent")
    if transform_intent is not None:
        if not isinstance(transform_intent, dict):
            raise ValueError("transform_intent must be an object or null")
        ProfileTransformIntent.from_dict(transform_intent)

    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Profile name must be a non-empty string")
    if len(name) > 80:
        raise ValueError("Profile name must be 80 characters or fewer")

    pid = data.get("profile_id", "")
    if not isinstance(pid, str) or not re.match(r"^[a-z0-9][a-z0-9-]{0,63}$", pid):
        raise ValueError(f"Invalid profile_id {pid!r}: must be lowercase alphanumeric with hyphens")

    tsize = data.get("target_size_bytes", 0)
    if not isinstance(tsize, (int, float)) or isinstance(tsize, bool):
        raise ValueError("target_size_bytes must be a number, not boolean")
    if not math.isfinite(tsize) or tsize < MIN_TARGET_SIZE_BYTES:
        raise ValueError("target_size_bytes must be finite and at least 2 MB")

    for key in ("max_width", "max_height"):
        if key in data:
            val = data[key]
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise ValueError(f"{key} must be a finite number, not boolean")
            if not math.isfinite(val) or val < 1:
                raise ValueError(f"{key} must be finite and >= 1")

    for key in ("custom_width", "custom_height"):
        if key in data:
            val = data[key]
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise ValueError(f"{key} must be a finite number, not boolean")
            if not math.isfinite(val) or val < 1:
                raise ValueError(f"{key} must be finite and >= 1")

    if "short_side" in data:
        val = data["short_side"]
        if isinstance(val, float) and val.is_integer():
            val = data["short_side"] = int(val)
        if isinstance(val, bool) or not isinstance(val, int) or val < 2:
            raise ValueError("short_side must be a whole number of at least 2")

    if "max_fps" in data:
        val = data["max_fps"]
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValueError("max_fps must be a finite number, not boolean")
        if not math.isfinite(val) or val < 0.1:
            raise ValueError("max_fps must be finite and >= 0.1")

    if "custom_fps" in data:
        val = data["custom_fps"]
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValueError("custom_fps must be a finite number, not boolean")
        if not math.isfinite(val) or val < 0.1:
            raise ValueError("custom_fps must be finite and >= 0.1")

    abr = data.get("audio_bitrate", 0)
    if isinstance(abr, bool) or not isinstance(abr, (int, float)):
        raise ValueError("audio_bitrate must be a number, not boolean")
    if not math.isfinite(abr) or abr < 0:
        raise ValueError("audio_bitrate must be finite and >= 0")

    ebr = data.get("explicit_bitrate", 0)
    if isinstance(ebr, bool) or not isinstance(ebr, (int, float)):
        raise ValueError("explicit_bitrate must be a number, not boolean")
    if not math.isfinite(ebr):
        raise ValueError("explicit_bitrate must be finite")
    if ebr < 0:
        raise ValueError("explicit_bitrate must be >= 0")

    preset = data.get("preset", "medium")
    if preset not in VALID_PRESETS:
        raise ValueError(f"preset must be one of {sorted(VALID_PRESETS)}")

    two_pass = data.get("two_pass", True)
    if not isinstance(two_pass, bool):
        raise ValueError("two_pass must be a boolean")

    if "keep_audio" in data and not isinstance(data["keep_audio"], bool):
        raise ValueError("keep_audio must be a boolean")

    validate_max_bitrate(data.get("max_bitrate", 0))
    if not isinstance(data.get("ten_bit", False), bool):
        raise ValueError("ten_bit must be a boolean")
    validate_keyframe_seconds(data.get("keyframe_seconds", 0))

    resolution_mode = data.get("resolution_mode", RES_MODE_SOURCE)
    if resolution_mode not in VALID_RES_MODES:
        raise ValueError(f"resolution_mode must be one of {sorted(VALID_RES_MODES)}")

    fps_mode = data.get("fps_mode", FPS_MODE_SOURCE)
    if fps_mode not in VALID_FPS_MODES:
        raise ValueError(f"fps_mode must be one of {sorted(VALID_FPS_MODES)}")

    rate_control = data.get("rate_control", RC_TARGET_SIZE)
    if rate_control not in VALID_RC_MODES:
        raise ValueError(f"rate_control must be one of {sorted(VALID_RC_MODES)}")
    if data.get("workflow", WORKFLOW_COMPRESSION) == WORKFLOW_COMPRESSION and ebr:
        raise ValueError("Compression profiles cannot persist an explicit bitrate")

    if "scaler" in data:
        data["scaler"] = normalize_scaler(data["scaler"])

    video_encoder = data.get("video_encoder", "libx264")
    if video_encoder not in VALID_VIDEO_ENCODER_CHOICES:
        raise ValueError(f"video_encoder must be one of {sorted(VALID_VIDEO_ENCODER_CHOICES)}")

    crf = data.get("crf", 23)
    if isinstance(crf, bool) or not isinstance(crf, (int, float)):
        raise ValueError("crf must be a number, not boolean")
    if not math.isfinite(float(crf)):
        raise ValueError("crf must be finite")
    crf_int = int(crf)
    if crf_int < 0 or crf_int > 51:
        raise ValueError("crf must be between 0 and 51")

    cq = data.get("cq", data.get("qp", 23))
    if isinstance(cq, bool) or not isinstance(cq, (int, float)):
        raise ValueError("cq must be a number, not boolean")
    if not math.isfinite(float(cq)):
        raise ValueError("cq must be finite")
    cq_int = int(cq)
    if cq_int < 0 or cq_int > 51:
        raise ValueError("cq must be between 0 and 51")

    qp = data.get("qp", 23)
    if isinstance(qp, bool) or not isinstance(qp, (int, float)):
        raise ValueError("qp must be a number, not boolean")
    if not math.isfinite(float(qp)):
        raise ValueError("qp must be finite")
    qp_int = int(qp)
    if qp_int < 0 or qp_int > 51:
        raise ValueError("qp must be between 0 and 51")

    tune = data.get("tune", "")
    if not isinstance(tune, str):
        raise ValueError("tune must be a string")
    validate_tune_for_encoder(tune, video_encoder)

    workflow = data.get("workflow", WORKFLOW_COMPRESSION)
    if workflow not in VALID_WORKFLOWS:
        raise ValueError(f"workflow must be one of {sorted(VALID_WORKFLOWS)}")

    rc_method = data.get("rate_control_method", RCM_CBR)
    if rc_method not in VALID_RC_METHODS:
        raise ValueError(f"rate_control_method must be one of {sorted(VALID_RC_METHODS)}")
    validate_rc_method_for_encoder(rc_method, video_encoder)
    validate_preset_for_encoder(preset, video_encoder)

    two_pass = data.get("two_pass", True)
    rate_control = data.get("rate_control", RC_TARGET_SIZE)

    new_rcm, new_two_pass = normalize_legacy_rc_matrix(
        workflow, rate_control, rc_method, video_encoder, two_pass
    )
    if new_rcm != rc_method:
        data["rate_control_method"] = new_rcm
        rc_method = new_rcm
    if new_two_pass != two_pass:
        data["two_pass"] = new_two_pass
        two_pass = new_two_pass

    validate_rate_control_matrix(workflow, rate_control, rc_method, video_encoder, two_pass)

    schema_ver = data.get("schema_version", 1)
    if schema_ver > PROFILE_SCHEMA_VERSION:
        raise ValueError(f"schema_version {schema_ver} > supported {PROFILE_SCHEMA_VERSION}")


AUDIO_OVERHEAD_FACTOR = 0.08


def estimate_size_from_bitrate(
    duration_s: float,
    video_bitrate_bps: int,
    audio_bitrate_bps: int,
) -> int:
    video_bytes = (video_bitrate_bps / 8) * duration_s
    audio_bytes = (audio_bitrate_bps / 8) * duration_s
    overhead = (video_bytes + audio_bytes) * AUDIO_OVERHEAD_FACTOR
    return int(video_bytes + audio_bytes + overhead)


PROFILE_ID_MOTIONADE_QUALITY = "motionade-quality-18"


def default_motionade_profiles() -> list[Profile]:
    """Motionade's profile before any are saved: the GPU when there is one, at a quality level that
    keeps the blur. Auto falls back to the CPU at the same level."""
    return [
        Profile(
            name="Motionade - Quality 18",
            profile_id=PROFILE_ID_MOTIONADE_QUALITY,
            video_encoder=ENCODER_AUTO_FAST,
            rate_control_method=RCM_CQ,
            cq=18,
            crf=18,
            two_pass=False,
            keep_audio=True,
            motionade=MotionadeSettings(),
        )
    ]


def find_profile_by_id(profiles: list[Profile], profile_id: str) -> Profile | None:
    profile_id = normalize_profile_id(profile_id)
    for p in profiles:
        if p.profile_id == profile_id:
            return p
    return None


def merge_imported_profiles(
    existing: list[Profile],
    imported: list[Profile],
) -> list[Profile]:
    result = list(existing)
    seen: set[str] = {p.profile_id for p in existing if p.profile_id is not None}
    for profile in imported:
        if profile.profile_id is None:
            profile.profile_id = uuid.uuid4().hex[:12]
        if profile.profile_id not in seen:
            result.append(profile)
            seen.add(profile.profile_id)
        else:
            profile.profile_id = uuid.uuid4().hex[:12]
            result.append(profile)
            seen.add(profile.profile_id)
    return result


def _fields_for(cls: type) -> set[str]:
    return {f.name for f in fields(cls)}
