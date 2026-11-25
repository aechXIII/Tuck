from __future__ import annotations

from pathlib import Path
from typing import Any

from .audio_mix import PreviewMix
from .bridge_contract import JsonValue
from .models import (
    BUILTIN_PROFILE_IDS,
    AudioInfo,
    EncodePlan,
    Profile,
    QueueItem,
    Segment,
    VideoInfo,
    calculate_transform_geometry,
)
from .models.cutting import CutPlan
from .motionade.finder import Found
from .motionade.imports import Imported


def video_info_dict(info: VideoInfo) -> dict[str, Any]:
    return {
        "path": info.path,
        "duration": info.duration,
        "duration_str": info.duration_str,
        "width": info.width,
        "height": info.height,
        "coded_width": info.coded_width or info.width,
        "coded_height": info.coded_height or info.height,
        "display_rotation": info.display_rotation,
        "resolution": info.resolution_str,
        "fps": round(info.fps, 3),
        "variable_frame_rate": info.variable_frame_rate,
        # a variable-rate video's nominal rate can be far above its real pictures per second
        "average_fps": round(info.average_fps, 3),
        "video_codec": info.video_codec,
        "audio_codec": info.audio_codec,
        "audio_channels": info.audio_channels,
        "audio_sample_rate": info.audio_sample_rate,
        "file_size": info.file_size,
        "file_size_mb": round(info.file_size / (1024 * 1024), 2),
        "bitrate_kbps": round(info.bitrate / 1000) if info.bitrate else 0,
        "has_audio": info.has_audio,
        "audio_stream_count": info.audio_stream_count,
        "hdr": info.is_hdr,
        "pixel_format": info.pixel_format,
        "color_range": info.color_range,
        "color_space": info.color_space,
        "color_transfer": info.color_transfer,
        "audio_streams": [
            {
                "codec": stream.codec,
                "channels": stream.channels,
                "sample_rate": stream.sample_rate,
                "title": stream.title,
            }
            for stream in info.audio_streams
        ],
    }


def audio_info_dict(info: AudioInfo) -> dict[str, Any]:
    return {
        "path": info.path,
        "duration": round(float(info.duration), 3),
        "codec": info.codec,
        "channels": info.channels,
        "sample_rate": info.sample_rate,
        "bitrate_kbps": round(info.bitrate / 1000) if info.bitrate else 0,
        "file_size": info.file_size,
        "file_size_mb": round(info.file_size / (1024 * 1024), 2),
    }


def profile_ui_dict(
    profile: Profile,
    *,
    include_explicit_bitrate: bool = False,
) -> dict[str, Any]:
    data = {
        "profile_id": profile.profile_id,
        "name": profile.name,
        "target_size_bytes": profile.target_size_bytes,
        "target_size_mb": round(profile.target_size_bytes / (1024 * 1024), 2),
        "resolution_mode": profile.resolution_mode,
        "max_width": profile.max_width,
        "max_height": profile.max_height,
        "custom_width": profile.custom_width,
        "custom_height": profile.custom_height,
        "short_side": profile.short_side,
        "fps_mode": profile.fps_mode,
        "max_fps": profile.max_fps,
        "custom_fps": profile.custom_fps,
        "lut": profile.lut.to_dict(),
        "frame_blending": profile.frame_blending.to_dict(),
        # a Motionade profile carries its stages; the others have none
        "motionade": profile.motionade.to_dict() if profile.motionade is not None else None,
        "rate_control": profile.rate_control,
        "explicit_bitrate_kbps": (
            round(profile.explicit_bitrate / 1000) if profile.explicit_bitrate else 0
        ),
        "scaler": profile.scaler,
        "audio_bitrate": profile.audio_bitrate,
        "audio_bitrate_kbps": round(profile.audio_bitrate / 1000),
        "keep_audio": profile.keep_audio,
        "two_pass": profile.two_pass,
        "preset": profile.preset,
        "video_encoder": profile.video_encoder,
        "crf": profile.crf,
        "tune": profile.tune,
        "workflow": profile.workflow,
        "rate_control_method": profile.rate_control_method,
        "cq": profile.cq,
        "qp": profile.qp,
        "max_bitrate_mbps": profile.max_bitrate / 1_000_000,
        "ten_bit": profile.ten_bit,
        "keyframe_seconds": profile.keyframe_seconds,
        "transform_intent": (
            profile.transform_intent.to_dict() if profile.transform_intent is not None else None
        ),
        "builtin": profile.profile_id in BUILTIN_PROFILE_IDS,
    }
    if include_explicit_bitrate:
        data["explicit_bitrate"] = profile.explicit_bitrate
    return data


def _legacy_trim_value(
    segments: list[Segment], attr: str, ndigits: int | None = None
) -> float | None:
    if len(segments) == 1:
        value = float(getattr(segments[0], attr))
        return round(value, ndigits) if ndigits is not None else value
    return None if segments else 0.0


def _motionade_preview(plan: EncodePlan) -> dict[str, Any] | None:
    """What Speed and Tuning set, and the strings they make, so the panel names them."""
    if plan.motionade is None:
        return None
    from fractions import Fraction

    from .motionade.chain import source_rate
    from .motionade.strings import made_strings, set_by

    interpolation = plan.motionade.interpolation
    info = plan.source_info
    rate = (
        interpolation.made_rate(source_rate(info))
        if info is not None
        else Fraction(interpolation.fps)
    )
    return {
        "set_by": set_by(interpolation),
        "strings": made_strings(interpolation, rate),
    }


def motionade_import_dict(imported: Imported, file: str) -> dict[str, Any]:
    return {
        "source": imported.source,
        "file": file,
        "settings": imported.settings.to_dict(),
        "changes": list(imported.changes),
    }


def found_settings_dict(found: Found, imported: bool) -> dict[str, Any]:
    return {
        "tool": found.tool,
        "name": found.name,
        "where": found.where,
        "file": found.path.name,
        "path": str(found.path),
        "changes": list(found.changes),
        "imported": imported,
    }


def plan_preview_dict(plan: EncodePlan) -> dict[str, Any]:
    source_info = plan.source_info
    geometry = (
        calculate_transform_geometry(plan.transform, source_info.width, source_info.height)
        if source_info is not None
        else None
    )
    segments = plan.effective_segments
    return {
        "source": plan.source,
        "output": plan.output,
        "profile_id": plan.profile_id,
        "motionade": _motionade_preview(plan),
        "target_width": plan.target_width,
        "target_height": plan.target_height,
        "target_fps": round(plan.target_fps, 2),
        "lut": plan.lut.to_dict(),
        "frame_blending": plan.frame_blending.to_dict(),
        "video_bitrate_kbps": round(plan.video_bitrate / 1000),
        "audio_bitrate_kbps": round(plan.audio_bitrate / 1000),
        "copy_audio": plan.copy_audio,
        "audio_enabled": plan.audio_enabled,
        "source_audio_muted": plan.source_audio_muted,
        "source_audio_gain_db": plan.source_audio_gain_db,
        "audio_track_count": len(plan.audio_tracks),
        "audio_clip_count": sum(len(track.clips) for track in plan.audio_tracks),
        "estimated_size": plan.estimated_size,
        "estimated_size_mb": round(plan.estimated_size / (1024 * 1024), 2),
        "target_size_mb": round(plan.target_size / (1024 * 1024), 2),
        "two_pass": plan.two_pass,
        "preset": plan.preset,
        "resolution_mode": plan.resolution_mode,
        "fps_mode": plan.fps_mode,
        "rate_control": plan.rate_control,
        "apply_scale": plan.apply_scale,
        "apply_fps_filter": plan.apply_fps_filter,
        "scaler": plan.scaler,
        "video_encoder": plan.video_encoder,
        "crf": plan.crf,
        "tune": plan.tune,
        "explicit_bitrate_kbps": (
            round(plan.explicit_bitrate / 1000) if plan.explicit_bitrate else 0
        ),
        "source_name": Path(plan.source).name,
        "output_name": Path(plan.output).name,
        "workflow": plan.workflow,
        "rate_control_method": plan.rate_control_method,
        "cq": plan.cq,
        "qp": plan.qp,
        "segments": [segment.to_dict() for segment in segments],
        "segment_count": len(segments),
        "selected_duration": round(float(plan.effective_duration), 3),
        "effective_duration": round(float(plan.effective_duration), 3),
        "trim_start": _legacy_trim_value(segments, "start", 3),
        "trim_end": _legacy_trim_value(segments, "end", 3),
        "trim_duration": round(float(plan.effective_duration), 3),
        "has_trim": plan.has_trim,
        "crop": plan.transform.crop.to_dict() if plan.transform.crop else None,
        "transform": plan.transform.to_dict(),
        "transform_geometry": geometry.to_dict() if geometry is not None else None,
        "tone_map_hdr": plan.tone_map_hdr,
        "warnings": list(plan.warnings),
    }


def queue_item_dict(item: QueueItem) -> dict[str, Any]:
    plan = item.plan
    if isinstance(plan, CutPlan):
        progress = item.progress_info.to_dict() if item.progress_info else None
        duration = float(plan.exported_duration.seconds)
        return {
            "id": item.id,
            "operation": "cut",
            "precision": plan.precision,
            "container": plan.container,
            "exported_duration": plan.exported_duration.to_dict(),
            "source": _row_name(plan.source, plan.segment_part),
            "source_path": plan.source,
            "segment_part": plan.segment_part,
            "output": Path(item.result_path or plan.output_path).name,
            "state": item.state.value,
            "progress": round(item.progress, 1),
            "progress_info": progress,
            "status_text": item.status_text or (progress["status_text"] if progress else ""),
            "duration": duration,
            "selected_duration": duration,
            "segments": [
                {"start": float(s.resolved.start.seconds), "end": float(s.resolved.end.seconds)}
                for s in plan.segments
            ],
            "segment_count": len(plan.segments),
            "include_audio": plan.include_audio,
            "unverified": [issue.message for issue in plan.unverified],
            "error": item.error,
            "error_detail": item.error_detail,
            "error_code": item.error_code,
            "result_path": item.result_path,
            "result_size": item.result_size,
            "result_size_mb": round(item.result_size / (1024 * 1024), 2) if item.result_size else 0,
            "added_at": item.added_at,
            "started_at": item.started_at,
            "finished_at": item.finished_at,
            "restored": item.restored,
        }
    duration = float(plan.effective_duration or 0.0) if plan is not None else 0.0
    if duration <= 0 and plan is not None and plan.source_info is not None:
        duration = float(plan.source_info.duration or 0.0)

    progress_info = item.progress_info.to_dict() if item.progress_info is not None else None
    status = item.status_text or (progress_info["status_text"] if progress_info else "")
    transform = plan.transform if plan is not None else None
    segments = plan.effective_segments if plan is not None else []
    return {
        "id": item.id,
        "operation": "encode",
        "source": _row_name(plan.source, plan.segment_part) if plan else "",
        "source_path": plan.source if plan else "",
        "output": Path(plan.output).name if plan else "",
        "state": item.state.value,
        "progress": round(item.progress, 1),
        "progress_info": progress_info,
        "status_text": status,
        "duration": duration,
        "selected_duration": duration,
        "segments": [segment.to_dict() for segment in segments],
        "segment_count": len(segments),
        "segment_part": plan.segment_part if plan else None,
        "audio_track_count": len(plan.audio_tracks) if plan else 0,
        "audio_clip_count": (sum(len(track.clips) for track in plan.audio_tracks) if plan else 0),
        "two_pass": bool(plan.two_pass) if plan else False,
        "error": item.error,
        "error_detail": item.error_detail or "",
        "result_path": item.result_path,
        "result_size": item.result_size,
        "result_size_mb": round(item.result_size / (1024 * 1024), 2) if item.result_size else 0,
        "added_at": item.added_at,
        "started_at": item.started_at,
        "finished_at": item.finished_at,
        "trim_start": _legacy_trim_value(segments, "start"),
        "trim_end": _legacy_trim_value(segments, "end"),
        "has_trim": bool(plan.has_trim) if plan else False,
        "crop": transform.crop.to_dict() if transform is not None and transform.crop else None,
        "transform": transform.to_dict() if transform is not None else None,
        "warnings": list(plan.warnings) if plan else [],
        "effective_encoder": item.effective_encoder,
        "encoder_fallback": item.encoder_fallback,
        # from an earlier run of Tuck, so no Library video stands for it
        "restored": item.restored,
        # the size this export aimed for, in bytes; 0 when it had no target
        "target_size": int(plan.target_size) if plan is not None and plan.aims_for_size else 0,
        # Save as GIF: the bar names the GIF's own size, not a video's saving
        "gif": plan is not None and plan.gif is not None,
    }


def preview_mix_dict(mix: PreviewMix) -> dict[str, JsonValue]:
    """The mix as the page hands it to the desktop shell"""
    return {
        "duration": mix.duration,
        "voices": [
            {
                "path": voice.path,
                "stream": voice.stream,
                "pieces": [
                    {
                        "start": piece.start,
                        "end": piece.end,
                        "sourceIn": piece.source_in,
                        "gain": piece.gain,
                        "fadeIn": piece.fade_in,
                        "fadeOut": piece.fade_out,
                        "loopStart": piece.loop_start,
                        "loopSpan": piece.loop_span,
                    }
                    for piece in voice.pieces
                ],
            }
            for voice in mix.voices
        ],
    }


def _row_name(source: str, segment_part: int | None) -> str:
    """The source's name, led by the segment for an export of one segment ("S2 · clip.mp4"), so
    a name cut short to fit still says which segment it is"""
    name = Path(source).name
    return name if segment_part is None else f"S{segment_part} · {name}"
