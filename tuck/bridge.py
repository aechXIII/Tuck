from __future__ import annotations

import contextlib
import logging
import subprocess
import threading
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any

from . import __version__, saved_edits
from .audio_mix import (
    compile_cut_preview_mix,
    compile_preview_mix,
    preview_mix_profile,
    preview_mix_request,
)
from .bridge_contract import BridgeResult, JsonValue
from .bridge_serialization import (
    audio_info_dict,
    found_settings_dict,
    motionade_import_dict,
    plan_preview_dict,
    preview_mix_dict,
    profile_ui_dict,
    video_info_dict,
)
from .bridge_serialization import queue_item_dict as _item_to_dict
from .bridge_validation import (
    AUDIO_EXTENSIONS,
    VIDEO_EXTENSIONS,
    normalize_profile_ui_payload,
    parse_plan_request,
    validate_path,
)
from .compare_preview import ComparePreviews
from .cutting.analysis import CutAnalysisError, check_request
from .cutting.planner import CutPlanChanged, parse_cut_export, parse_cut_request, plan_cut
from .cutting.serialization import (
    KeyframeCursor,
    analysis_snapshot_dict,
    cut_plan_preview_dict,
)
from .cutting.service import CutAnalysisService
from .desktop_platform import is_linux_desktop
from .diagnostics import build_diagnostics, preview_report
from .encoding.capabilities import (
    auto_encoder_choices,
    clear_encoder_cache,
    encoder_makes_ten_bit,
    get_available_encoders,
    get_encoder_capabilities,
)
from .encoding.runner import EncodeCancelled
from .engine import cleanup_cache, is_ffmpeg_available
from .engine import get_available_encoders as _engine_available_encoders
from .frame_export import export_frame
from .free_space import LowSpace, allows_low_space, check_space, requested_estimate
from .gif_preview import GifPreviews
from .joining.plan import JoinError
from .joining.service import JoinService
from .media_libraries import load_media_libraries
from .media_server import get_media_server
from .media_tools import find_ffmpeg, find_ffprobe
from .models import (
    FPS_MODE_SOURCE,
    PROFILE_SCHEMA_VERSION,
    RES_MODE_SOURCE,
    AudioInfo,
    EncodePlan,
    PlanRequest,
    PlanValidationError,
    Profile,
    Segment,
    VideoInfo,
    find_profile_by_id,
)
from .models.encoding_policy import (
    HEVC_ENCODERS,
    QUALITY_RC_METHODS,
    SCALER_LANCZOS,
    WORKFLOW_COMPRESSION,
    normalize_scaler,
)
from .models.export_preferences import (
    OUTPUT_LOCATION_FOLDER,
    normalize_output_location,
    normalize_output_subfolder,
)
from .models.gif import GifSettings
from .models.motionade import MotionadeSettings
from .models.ui_preferences import (
    CHOICE_PREFERENCES,
    DEFAULT_CUT_SUFFIX,
    ENCODE_SUFFIXES,
    EXPORT_TASKS,
    FLAG_PREFERENCES,
    PROFILE_LIST_PREFERENCES,
    normalize_choice,
    normalize_cut_suffix,
    normalize_encode_suffix,
    normalize_hidden_ui,
    normalize_profile_ids,
    normalize_session_files,
    normalize_shortcut_overrides,
    normalize_start_task,
    normalize_timeline_toggle,
    normalize_update_check,
)
from .motionade.engine import engine_status
from .motionade.finder import default_places, find_settings
from .motionade.imports import read_settings_file
from .output_paths import sweep_stale_outputs_later
from .planner import plan, plan_gif
from .planner_options import CutOutputOptions, OutputOptions, output_options
from .probe import (
    FFprobeMissing,
    MissingStream,
    describe_probe_failure,
    is_ffprobe_available,
    probe_audio,
)
from .probe import probe as probe_video
from .probe_cache import ProbeCache
from .profile_service import ProfileService
from .queue import RetryRefused, get_queue
from .queue_store import STORE_NAME, UnfinishedExportStore
from .request_work import RequestWork
from .settings import get_settings_manager
from .settings_backup import SettingsBackupService
from .settings_code import TASKS as CODE_TASKS
from .settings_code import UNSHAREABLE, motionade_code, profile_code, read_code
from .size_estimate import SizeEstimator
from .source_tracks import starting_mutes
from .timeline_frames import TILE_HEIGHT, TILE_WIDTH, validate_timeline_request

logger = logging.getLogger(__name__)


def _low_space_refusal(low: LowSpace) -> BridgeResult:
    # nothing was added; the page asks, and sends the exports again with allow_low_space
    return {
        "ok": False,
        "code": "low_space",
        "error": f"Not enough space on {low.drive or 'the drive'}",
        "space": low.to_dict(),
    }


class BridgeAPI:
    def __init__(self) -> None:
        self._settings = get_settings_manager()
        self._profile_service = ProfileService(self._settings)
        self._settings_backup = SettingsBackupService(self._settings, self.save_settings)
        self._queue = get_queue()
        self._apply_run_preferences()
        self._ipc_files: list[str] = []
        self._ipc_lock = threading.Lock()
        self._ipc_metadata: dict[str, str] = {}

        self._probe_cache = ProbeCache(lambda path: probe_video(path))
        self._size_estimates = SizeEstimator(lambda: self._settings.cache_dir)
        self._gif_previews = GifPreviews(lambda: self._settings.cache_dir)
        # the preview the page shows: its file and media token go when a newer one replaces it
        self._gif_shown: tuple[Path, str] | None = None
        self._gif_lock = threading.Lock()
        self._compare_previews = ComparePreviews(lambda: self._settings.cache_dir)
        # Compare's piece the page shows, dropped like the GIF preview's
        self._compare_shown: tuple[Path, str] | None = None
        # Motionade's preview files with their tokens, which go together with the preview
        self._compare_files: dict[Path, str] = {}
        # the piece on screen while the next one loads over it
        self._compare_outgoing: tuple[Path, str] | None = None
        self._audio_probe_cache = ProbeCache(lambda path: probe_audio(path))
        self._cut_analysis = CutAnalysisService()
        self._joins = JoinService()

        self._media_server = get_media_server()
        self._media_server.set_thumbnail_cache_dir(self._settings.cache_dir / "thumbs")

    @property
    def log_dir(self) -> Path:
        return self._settings.log_dir

    def get_storage_paths(self) -> BridgeResult:
        """Return the persisted locations owned by Python's settings service.

        Desktop callers must use these paths instead of independently deriving
        platform-specific application directories.
        """

        return {
            "ok": True,
            "config_dir": str(self._settings.config_dir),
            "data_dir": str(self._settings.data_dir),
            "cache_dir": str(self._settings.cache_dir),
            "log_dir": str(self._settings.log_dir),
        }

    def start_background_services(self) -> None:
        """Start the queue and the media server for a GUI or sidecar lifetime."""
        self._media_server.start()
        self._queue.start()
        # exports left waiting or running last time come back paused; checking that their
        # videos still exist can stall on an offline drive, so it doesn't hold up startup
        store = UnfinishedExportStore(self._settings.data_dir / STORE_NAME)
        threading.Thread(
            target=self._queue.restore, args=(store,), name="tuck-restore-exports", daemon=True
        ).start()
        # a crashed or killed export leaves its reservation and scratch folder behind
        settings = self._settings.load()
        if settings.output_location == OUTPUT_LOCATION_FOLDER and settings.output_dir:
            sweep_stale_outputs_later(Path(settings.output_dir))

    def stop_background_services(self) -> None:
        """Stop process-owned services using the GUI cleanup order."""
        self._size_estimates.cancel()
        self._compare_previews.cancel()
        self._cut_analysis.close()
        self._joins.close()
        self._queue.stop()
        self._media_server.stop()
        # after the media server, which may still hold a preview file open
        self._compare_previews.shut_down()
        cleanup_cache(self._settings.cache_dir)

    def add_ipc_files(self, paths: list[str]) -> None:
        with self._ipc_lock:
            for p in paths:
                if p not in self._ipc_files:
                    self._ipc_files.append(p)

    def add_ipc_metadata(self, metadata: dict[str, str]) -> None:
        with self._ipc_lock:
            self._ipc_metadata = dict(metadata)

    def get_ipc_files(self) -> BridgeResult:
        with self._ipc_lock:
            if not self._ipc_files:
                return []
            result = list(self._ipc_files)
            self._ipc_files.clear()
            return result

    def get_ipc_metadata(self) -> BridgeResult:

        with self._ipc_lock:
            if not self._ipc_metadata:
                return {}
            result = dict(self._ipc_metadata)
            self._ipc_metadata.clear()
            return result

    def clear_lut_history(self) -> BridgeResult:
        from .lut import clear_lut_history

        try:
            clear_lut_history(self._settings.data_dir / "luts")
            return {"ok": True, "cleared": True}
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    def list_luts(self) -> BridgeResult:
        from .lut import list_luts

        try:
            return {
                "ok": True,
                "luts": list_luts(
                    self._settings.data_dir / "luts",
                    (profile.lut for profile in self._settings.get_profiles()),
                ),
            }
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    def load_lut(self, path: str) -> BridgeResult:
        from .lut import import_lut

        try:
            source = Path(self._validate_path(path))
            saved_name = next(
                (
                    profile.lut.name
                    for profile in self._settings.get_profiles()
                    if profile.lut.path and Path(profile.lut.path).resolve() == source.resolve()
                ),
                "",
            )
            imported = import_lut(source, self._settings.data_dir / "luts", saved_name=saved_name)
            token = self._media_server.register_file(str(imported.table_path))
            return {
                "ok": True,
                "path": str(imported.path),
                "name": imported.name,
                "size": imported.size,
                "table_url": self._media_server.get_url(token),
                "token": token,
            }
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    def get_media_url(self, path: str, track: int | None = None) -> BridgeResult:

        try:
            path = self._validate_path(path)
        except (ValueError, FileNotFoundError) as e:
            return {"ok": False, "error": str(e)}
        # the page asks for any path it likes, so only the video and audio Tuck opens are served
        if Path(path).suffix.lower() not in VIDEO_EXTENSIONS | AUDIO_EXTENSIONS:
            return {"ok": False, "error": f"Unsupported media file type: {Path(path).name}"}
        if track is not None:
            try:
                if isinstance(track, bool) or not isinstance(track, int) or track < 0:
                    raise ValueError("track must be a whole number >= 0")
                info = self._probe_once(path)
                count = max(1, info.audio_stream_count) if info.has_audio else 0
                if track >= count:
                    raise ValueError(f"This video has no audio track {track + 1}")
                audio = self._media_server.generate_audio_preview(path, track=track)
                if not audio:
                    return {
                        "ok": False,
                        "error": f"Could not preview audio track {track + 1}. Export still works.",
                    }
                token = self._media_server.register_file(audio)
                return {"ok": True, "url": self._media_server.get_url(token), "token": token}
            except (OSError, ValueError, RuntimeError) as exc:
                return {"ok": False, "error": str(exc)}
        try:
            token = self._media_server.register_file(path)
            url = self._media_server.get_url(token)
            return {"ok": True, "url": url, "token": token}
        except Exception as e:
            thumb = self._media_server.generate_thumbnail(path)
            if thumb:
                thumb_token = self._media_server.register_file(thumb)
                thumb_url = self._media_server.get_url(thumb_token)
                return {
                    "ok": True,
                    "thumbnail": thumb_url,
                    "fallback": True,
                    "reason": str(e),
                }

            return {"ok": False, "error": str(e)}

    def get_thumbnail(self, path: str) -> BridgeResult:

        try:
            path = self._validate_path(path)
        except (ValueError, FileNotFoundError) as e:
            return {"ok": False, "error": str(e)}
        thumb = self._media_server.generate_thumbnail(path)
        if thumb:
            thumb_token = self._media_server.register_file(thumb)
            thumb_url = self._media_server.get_url(thumb_token)
            return {"ok": True, "thumbnail": thumb_url}
        return {"ok": False, "error": "Could not generate thumbnail"}

    def export_frame(self, request: object, *, work: RequestWork | None = None) -> BridgeResult:
        load_media_libraries()
        from av.error import FFmpegError

        try:
            return export_frame(request, work=work)
        except subprocess.CalledProcessError:
            return {
                "ok": False,
                "error": "The source video could not be read. Choose another video",
            }
        except (ValueError, OSError, RuntimeError, FFmpegError) as exc:
            return {"ok": False, "error": str(exc)}

    def release_media_token(self, token: str) -> BridgeResult:

        if token and isinstance(token, str):
            self._media_server.unregister_token(token)
        return {"ok": True}

    def probe_file(self, path: str) -> BridgeResult:
        try:
            path = self._validate_path(path)
        except (ValueError, FileNotFoundError) as e:
            return self._probe_failed(path, e)
        try:
            info = self._probe_once(path)
            data = video_info_dict(info)
            # the Library sorts by it; a probe served from the cache still reads the file's date now
            with contextlib.suppress(OSError):
                data["modified"] = Path(path).stat().st_mtime
            return {"ok": True, "data": data}
        except Exception as e:
            return self._probe_failed(path, e)

    def probe_audio_file(self, path: str) -> BridgeResult:
        try:
            path = self._validate_path(path)
            info = self._probe_audio_once(path)
            return {"ok": True, "data": audio_info_dict(info)}
        except Exception as e:
            return self._probe_failed(path, e)

    @staticmethod
    def _probe_failed(path: object, exc: Exception) -> BridgeResult:
        # the Library shows the plain reason; FFprobe's own words stay in the log
        logger.warning("Could not read %s: %s", path, exc)
        error = describe_probe_failure(exc)
        if isinstance(exc, FileNotFoundError) and not isinstance(exc, FFprobeMissing):
            return {"ok": False, "error": error, "code": "invalid_path"}
        return {"ok": False, "error": error}

    def get_timeline_frames(
        self,
        path: str,
        start: float,
        step: float,
        count: int,
        mode: str,
        exact: bool,
        *,
        work: RequestWork | None = None,
    ) -> BridgeResult:
        load_media_libraries()
        from av.error import FFmpegError

        try:
            if not isinstance(path, str):
                raise ValueError("Choose a source video")
            validate_timeline_request(start, step, count, mode, exact)
            path = self._validate_path(path)
            sprite = self._media_server.generate_timeline_frames(
                path, start=start, step=step, count=count, mode=mode, exact=exact, work=work
            )
            if sprite is None:
                return {"ok": False, "error": "Could not read timeline pictures"}
            token = self._media_server.register_file(sprite.path)
            return {
                "ok": True,
                "url": self._media_server.get_url(token),
                "token": token,
                "start": sprite.start,
                "step": sprite.step,
                "count": sprite.count,
                "tile_width": TILE_WIDTH,
                "tile_height": TILE_HEIGHT,
                "columns": sprite.count,
            }
        except TimeoutError:
            raise
        except (ValueError, OSError, FFmpegError) as exc:
            return {"ok": False, "error": str(exc)}

    def get_waveform(self, path: str, track: int = 0) -> BridgeResult:
        try:
            path = self._validate_path(path)
            if isinstance(track, bool) or not isinstance(track, int) or track < 0:
                raise ValueError("track must be a whole number >= 0")
            if track == 0:
                # the video's own probe already says whether it has sound, and reading the file
                # again would hold back its waveform; a music file has no video probe
                video = self._probe_cache.cached(path)
                if video is None:
                    self._probe_audio_once(path)
                elif not video.audio_stream_count:
                    raise MissingStream("audio", Path(path))
            elif track >= self._probe_once(path).audio_stream_count:
                raise ValueError(f"This video has no audio track {track + 1}")
            waveform = self._media_server.generate_waveform(path, track=track)
            if not waveform:
                return {"ok": False, "error": "Could not generate audio waveform"}
            token = self._media_server.register_file(waveform)
            return {"ok": True, "url": self._media_server.get_url(token), "token": token}

        except Exception as e:
            return {"ok": False, "error": str(e)}

    def check_source_tracks(self, path: str) -> BridgeResult:
        """Why each of a video's audio tracks starts muted: "in_mix" for a track the first one
        already has in it, "silent" for one with no sound, null for one that plays."""
        try:
            path = self._validate_path(path)
            info = self._probe_once(path)
            count = info.audio_stream_count if info.has_audio else 0
            check = starting_mutes(path, count, info.duration)
            return {"ok": True, "tracks": list(check.reasons)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def analyze_cut(
        self, path: str, work_id: str, *, background: bool = False, again: bool = False
    ) -> BridgeResult:
        try:
            source = Path(validate_path(path))
            snapshot = self._cut_analysis.start(source, work_id, background=background, again=again)
            return {"ok": True, **analysis_snapshot_dict(snapshot)}
        except (ValueError, OSError) as exc:
            return {"ok": False, "error": str(exc), "code": "analysis_failed", "field": "cut"}

    def get_cut_analysis(self, path: str, keyframes: KeyframeCursor | None = None) -> BridgeResult:
        try:
            if not isinstance(path, str) or not path:
                raise ValueError("Invalid path: empty or not a string")
            # only a lookup key: nothing is opened, and a removed file reads as changed
            snapshot = self._cut_analysis.get(Path(path))
            return {"ok": True, **analysis_snapshot_dict(snapshot, keyframes)}
        except (ValueError, OSError) as exc:
            return {"ok": False, "error": str(exc), "code": "analysis_failed", "field": "cut"}

    def cancel_cut_work(self, work_id: str) -> BridgeResult:
        return {"ok": True, "cancelled": self._cut_analysis.cancel(work_id)}

    def join_videos(self, paths: list[str], work_id: str) -> BridgeResult:
        """Start joining videos, in this order, into one new file beside the first one."""
        try:
            for path in paths:
                validate_path(path)
            # named beside the first video as the Library shows it, not where a link leads
            sources = [Path(path).absolute() for path in paths]
            return {"ok": True, **self._joins.start(sources, work_id).to_dict()}
        except JoinError as exc:
            return {"ok": False, "error": str(exc), "code": exc.code, "field": "join"}
        except (ValueError, OSError):
            return {
                "ok": False,
                "error": "A video to join can't be found. Check that it is still in place.",
                "code": "invalid_join",
                "field": "join",
            }

    def get_join(self, work_id: str) -> BridgeResult:
        return {"ok": True, **self._joins.get(work_id).to_dict()}

    def cancel_join(self, work_id: str) -> BridgeResult:
        return {"ok": True, "cancelled": self._joins.cancel(work_id)}

    def compile_preview_mix(self, request: object) -> BridgeResult:
        """The native player's preview mix for an export request, compiled from the export's own
        rules so the preview sounds the way the export will"""
        if not isinstance(request, dict):
            return {"ok": False, "error": "Expected request object"}
        raw = request
        try:
            if raw.get("operation") == "cut":
                cut_request = parse_cut_request(raw, **self._cut_options())
                info = self._probe_once(cut_request.source)
                streams = max(1, info.audio_stream_count) if info.has_audio else 0
                # the parsed request keeps only source ranges, so whether clips were moved is
                # read from the request itself
                ranges = raw.get("segments")
                moved = isinstance(ranges, list) and any(
                    isinstance(part, dict) and "timeline_start" in part for part in ranges
                )
                segments = [
                    Segment(float(part.start.seconds), float(part.end.seconds))
                    for part in cut_request.segments
                ]
                mix = compile_cut_preview_mix(
                    cut_request.source, segments, streams, cut_request.include_audio, moved
                )
            else:
                # a setting only the picture needs can refuse the export but not its sound
                plan_request = self._parse_plan_request(preview_mix_request(raw))
                profile = self._resolve_profile(plan_request.profile_id)
                if profile is None:
                    return {"ok": False, "error": f"Profile not found: {plan_request.profile_id}"}
                sound_plan = self._build_plan(plan_request, preview_mix_profile(profile))
                mix = compile_preview_mix(sound_plan)
        except PlanValidationError as error:
            return {"ok": False, "error": str(error), "field": error.field}
        except (ValueError, TypeError, OSError) as error:
            return {"ok": False, "error": str(error)}
        return {"ok": True, "data": preview_mix_dict(mix)}

    def create_plan(self, request: object) -> BridgeResult:
        if not isinstance(request, dict):
            return {"ok": False, "error": "Expected request object"}
        raw = request

        req_id = raw.get("_request_id", 0)

        if raw.get("operation") == "cut":
            try:
                cut_request = parse_cut_request(raw, **self._cut_options())
                analysis = self._cut_analysis.result(Path(cut_request.source))
                cut_plan = plan_cut(cut_request, analysis)
                return {"ok": True, "_request_id": req_id, "data": cut_plan_preview_dict(cut_plan)}
            except (ValueError, OSError) as exc:
                return {
                    "ok": False,
                    "error": str(exc),
                    "code": exc.code
                    if isinstance(exc, CutAnalysisError)
                    else "invalid_cut_request",
                    "field": "cut",
                    "_request_id": req_id,
                }

        try:
            req = self._parse_plan_request(raw)
        except PlanValidationError as e:
            return {"ok": False, "error": str(e), "field": e.field, "_request_id": req_id}
        except (ValueError, TypeError, FileNotFoundError) as e:
            return {"ok": False, "error": str(e), "_request_id": req_id}

        profile = self._resolve_profile(req.profile_id)
        if profile is None:
            return {
                "ok": False,
                "error": f"Profile not found: {req.profile_id}",
                "_request_id": req_id,
            }

        try:
            p = self._build_plan(req, profile)
            return {
                "ok": True,
                "_request_id": req_id,
                "data": plan_preview_dict(p),
            }

        except PlanValidationError as e:
            return {"ok": False, "error": str(e), "field": e.field, "_request_id": req_id}
        except Exception as e:
            return {"ok": False, "error": str(e), "_request_id": req_id}

    def estimate_size(self, request: object) -> BridgeResult:
        """Encodes a few short pieces of a Quality export to say about how big it will be."""
        if not isinstance(request, dict):
            return {"ok": False, "error": "Expected request object"}
        req_id = request.get("_request_id", 0)
        _, current, pending = self._queue.snapshot()
        if current is not None or pending:
            # the estimate would slow the export and be slowed by it
            return {
                "ok": False,
                "code": "export_running",
                "error": "Tuck estimates the size once the exports finish.",
                "_request_id": req_id,
            }
        try:
            req = self._parse_plan_request(request)
            profile = self._resolve_profile(req.profile_id)
            if profile is None:
                raise ValueError(f"Profile not found: {req.profile_id}")
            p = self._build_plan(req, profile)
            if (
                p.workflow != WORKFLOW_COMPRESSION
                or p.rate_control_method not in QUALITY_RC_METHODS
            ):
                raise ValueError("Only a Quality export needs a size estimate.")
            estimate = self._size_estimates.estimate(p)
        except EncodeCancelled:
            return {"ok": False, "code": "cancelled", "error": "Stopped", "_request_id": req_id}
        except PlanValidationError as e:
            return {"ok": False, "error": str(e), "field": e.field, "_request_id": req_id}
        except Exception as e:
            logger.warning("Size estimate failed", exc_info=True)
            return {"ok": False, "code": "failed", "error": str(e), "_request_id": req_id}
        return {
            "ok": True,
            "_request_id": req_id,
            "size_bytes": estimate.size_bytes,
            "video_bytes": estimate.video_bytes,
            "audio_bytes": estimate.audio_bytes,
            "sampled_seconds": estimate.sampled_seconds,
            "encoder": estimate.encoder,
        }

    def cancel_size_estimate(self) -> BridgeResult:
        return {"ok": True, "cancelled": self._size_estimates.cancel()}

    def _gif_plan(self, request: dict[str, Any]) -> EncodePlan:
        raw_plan, raw_gif = request.get("plan"), request.get("gif")
        if not isinstance(raw_plan, dict):
            raise ValueError("Expected the timeline to save as a GIF")
        settings = GifSettings.from_dict(raw_gif)
        # the GIF sets its own size and frame rate and has no sound; the timeline, crop and
        # colors come from the request as they would for a video
        req = replace(
            self._parse_plan_request(raw_plan),
            target_size_bytes=None,
            resolution_mode=RES_MODE_SOURCE,
            fps_mode=FPS_MODE_SOURCE,
            frame_blending=None,
            audio_enabled=False,
            audio_tracks=None,
        )
        profile = self._resolve_profile(req.profile_id)
        if profile is None:
            raise ValueError(f"Profile not found: {req.profile_id}")
        options = self._planning_options()
        base = self._build_plan(req, profile, options)
        return plan_gif(
            base,
            settings,
            output_dir=options["output_dir"],
            output_subfolder=options["output_subfolder"],
            compression_suffix=options["compression_suffix"],
            replace_existing=options["replace_existing"],
        )

    def make_gif_preview(self, request: object) -> BridgeResult:
        """Makes the GIF the dialog shows, so the size it gives is the file's."""
        if not isinstance(request, dict):
            return {"ok": False, "error": "Expected request object"}
        req_id = request.get("_request_id", 0)
        _, current, pending = self._queue.snapshot()
        if current is not None or pending:
            # making it would slow the export and be slowed by it
            return {
                "ok": False,
                "code": "export_running",
                "error": "Tuck makes the preview once the exports finish.",
                "_request_id": req_id,
            }
        try:
            preview = self._gif_previews.make(self._gif_plan(request))
        except EncodeCancelled:
            return {"ok": False, "code": "cancelled", "error": "Stopped", "_request_id": req_id}
        except PlanValidationError as e:
            return {"ok": False, "error": str(e), "field": e.field, "_request_id": req_id}
        except Exception as e:
            logger.warning("GIF preview failed", exc_info=True)
            return {"ok": False, "code": "failed", "error": str(e), "_request_id": req_id}
        token = self._media_server.register_file(str(preview.path))
        with self._gif_lock:
            older, self._gif_shown = self._gif_shown, (preview.path, token)
        self._drop_gif_preview(older)
        return {
            "ok": True,
            "_request_id": req_id,
            "url": self._media_server.get_url(token),
            "size_bytes": preview.size,
            "width": preview.width,
            "height": preview.height,
            "fps": preview.fps,
            "frames": preview.frames,
            "seconds": preview.seconds,
            "lowered": preview.lowered,
            "fits": preview.fits,
            "estimated": preview.estimated,
            "start_width": preview.start_width,
            "start_fps": preview.start_fps,
            "name": preview.name,
        }

    def _drop_gif_preview(self, shown: tuple[Path, str] | None) -> None:
        if shown is None:
            return
        path, token = shown
        self._media_server.unregister_token(token)
        path.unlink(missing_ok=True)

    def cancel_gif_preview(self) -> BridgeResult:
        """Stops the preview being made and removes the one shown: the dialog has closed."""
        cancelled = self._gif_previews.cancel()
        with self._gif_lock:
            shown, self._gif_shown = self._gif_shown, None
        self._drop_gif_preview(shown)
        return {"ok": True, "cancelled": cancelled}

    def make_compare_preview(self, request: object) -> BridgeResult:
        """Makes a few seconds of the export from `at` (seconds into the export) for Compare."""
        if not isinstance(request, dict):
            return {"ok": False, "error": "Expected request object"}
        req_id = request.get("_request_id", 0)
        _, current, pending = self._queue.snapshot()
        if current is not None or pending:
            # making it would slow the export and be slowed by it
            return {
                "ok": False,
                "code": "export_running",
                "error": "Tuck makes the preview once the exports finish.",
                "_request_id": req_id,
            }
        at = request.get("at")
        raw_plan = request.get("plan")
        piece = request.get("piece", 0)
        encoded = request.get("encoded", False)
        chunk = request.get("chunk", 0)
        try:
            if isinstance(at, bool) or not isinstance(at, (int, float)) or not 0 <= at < 1e7:
                raise ValueError("Expected where in the export to start")
            if type(piece) is not int or piece < 0:
                raise ValueError("Expected a number for the piece")
            if not isinstance(encoded, bool):
                raise ValueError("Expected encoded to be true or false")
            if type(chunk) is not int or chunk < 0:
                raise ValueError("Expected a number for the chunk")
            if not isinstance(raw_plan, dict):
                raise ValueError("Expected the export to compare")
            req = self._parse_plan_request(raw_plan)
            if req.segment_part is not None:
                raise ValueError("Compare takes the whole timeline")
            profile = self._resolve_profile(req.profile_id)
            if profile is None:
                raise ValueError(f"Profile not found: {req.profile_id}")
            if not encoded:
                self._forget_compare_files()
            preview = self._compare_previews.make(
                self._build_plan(req, profile),
                float(at),
                piece=piece,
                encoded=encoded,
                chunk=chunk,
            )
        except EncodeCancelled:
            return {"ok": False, "code": "cancelled", "error": "Stopped", "_request_id": req_id}
        except PlanValidationError as e:
            return {"ok": False, "error": str(e), "field": e.field, "_request_id": req_id}
        except Exception as e:
            logger.warning("Compare preview failed", exc_info=True)
            return {"ok": False, "code": "failed", "error": str(e), "_request_id": req_id}
        if preview.kept_with_render:
            url = self._compare_url(preview.path)
        else:
            token = self._media_server.register_file(str(preview.path))
            with self._gif_lock:
                older = self._compare_outgoing
                self._compare_outgoing = self._compare_shown
                self._compare_shown = (preview.path, token)
            self._drop_gif_preview(older)
            url = self._media_server.get_url(token)
        return {
            "ok": True,
            "_request_id": req_id,
            "url": url,
            "start": preview.start,
            "seconds": preview.seconds,
            "width": preview.width,
            "height": preview.height,
        }

    def _compare_url(self, path: Path) -> str:
        with self._gif_lock:
            token = self._compare_files.get(path)
            if token is None:
                token = self._media_server.register_file(str(path))
                self._compare_files[path] = token
        return self._media_server.get_url(token)

    def _forget_compare_files(self) -> None:
        # the files themselves go with the preview's folder
        with self._gif_lock:
            tokens = list(self._compare_files.values())
            self._compare_files.clear()
        for token in tokens:
            self._media_server.unregister_token(token)

    def compare_preview_progress(self) -> BridgeResult:
        """How much of Motionade's preview is made, and what of it is ready to show."""
        _, current, pending = self._queue.snapshot()
        if current is not None or pending:
            self._compare_previews.stop_rendering()
        progress = self._compare_previews.progress()
        if progress is None:
            return {
                "ok": True,
                "piece": 0,
                "start": 0.0,
                "seconds": 0.0,
                "chunk_seconds": 0.0,
                "made": 0,
                "total": 0,
                "still_url": None,
                "chunks": [],
                "rendering": False,
            }
        return {
            "ok": True,
            "piece": progress.piece,
            "start": progress.start,
            "seconds": progress.seconds,
            "chunk_seconds": progress.chunk_seconds,
            "made": progress.made,
            "total": progress.total,
            "still_url": self._compare_url(progress.still) if progress.still else None,
            "chunks": [
                {
                    "index": chunk.index,
                    "start": chunk.start,
                    "seconds": chunk.seconds,
                    "url": self._compare_url(chunk.path),
                }
                for chunk in progress.chunks
            ],
            "rendering": progress.rendering,
        }

    def stop_compare_preview(self) -> BridgeResult:
        """Stops making more of Motionade's preview and keeps what is ready."""
        return {"ok": True, "cancelled": self._compare_previews.stop_rendering()}

    def cancel_compare_preview(self) -> BridgeResult:
        """Stops the piece being made and removes the one shown: Compare is off."""
        cancelled = self._compare_previews.cancel()
        with self._gif_lock:
            shown, self._compare_shown = self._compare_shown, None
            outgoing, self._compare_outgoing = self._compare_outgoing, None
        self._drop_gif_preview(shown)
        self._drop_gif_preview(outgoing)
        self._forget_compare_files()
        return {"ok": True, "cancelled": cancelled}

    def enqueue_gif(self, request: object) -> BridgeResult:
        if not isinstance(request, dict):
            return {"ok": False, "error": "Expected request object"}
        try:
            item = self._queue.enqueue(self._gif_plan(request))
        except PlanValidationError as e:
            return {"ok": False, "error": str(e), "field": e.field}
        except Exception as e:
            return {"ok": False, "error": str(e)}
        # the dialog opens with these next time; the GIF is queued whether or not this saves
        try:
            with self._settings.lock:
                self._settings.set_setting(
                    "gif_settings", GifSettings.from_dict(request.get("gif")).to_dict()
                )
                self._settings.save()
        except Exception:
            logger.warning("Could not keep the GIF settings", exc_info=True)
        return {"ok": True, "item_id": item.id}

    def enqueue_with_options(
        self, request: object, *, work: RequestWork | None = None
    ) -> BridgeResult:
        if not isinstance(request, dict):
            return {"ok": False, "error": "Expected request object"}
        raw = request

        if raw.get("operation") == "cut":
            return self._enqueue_cut(raw, work or RequestWork())

        try:
            req = self._parse_plan_request(raw)
        except (ValueError, TypeError, FileNotFoundError) as e:
            return {"ok": False, "error": str(e)}

        profile = self._resolve_profile(req.profile_id)
        if profile is None:
            return {"ok": False, "error": f"Profile not found: {req.profile_id}"}

        try:
            enc_plan = self._build_plan(req, profile)
            if not allows_low_space(raw):
                low = check_space(
                    [(enc_plan, requested_estimate(raw))], self._queue.unfinished_plans()
                )
                if low is not None:
                    return _low_space_refusal(low)
            item = self._queue.enqueue(enc_plan)
            return {"ok": True, "item_id": item.id}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _enqueue_cut(self, raw: object, work: RequestWork) -> dict[str, JsonValue]:
        try:
            check_request(work)
            request, fingerprint = parse_cut_export(raw, **self._cut_options())
            cut = self._cut_analysis.plan_for_export(request, fingerprint)
            options = self._planning_options()
            part = raw.get("segment_part") if isinstance(raw, dict) else None
            cut = replace(
                cut,
                keep_file_dates=options["keep_file_dates"],
                replace_existing=options["replace_existing"],
                segment_part=part if isinstance(part, int) else None,
            )
            item = self._queue.enqueue(cut, work=work)
            return {"ok": True, "item_id": item.id}
        except CutPlanChanged as exc:
            return {
                "ok": False,
                "error": str(exc),
                "code": exc.code,
                "field": "cut",
                "current_plan": cut_plan_preview_dict(exc.current_plan),
            }
        except (CutAnalysisError, OSError, ValueError) as exc:
            return {
                "ok": False,
                "error": str(exc),
                "code": exc.code if isinstance(exc, CutAnalysisError) else "invalid_cut_request",
                "field": "cut",
            }

    def enqueue_batch(self, requests: object, *, work: RequestWork | None = None) -> BridgeResult:
        if not isinstance(requests, list) or not requests:
            return {"ok": False, "error": "No requests provided"}
        raw = requests
        work = work or RequestWork()

        planning_options = None
        enqueued: list[str] = []
        errors: list[str] = []
        rejections: list[JsonValue] = []
        # every video is planned before any is added, so the space check sees the whole batch
        planned: list[tuple[int, dict[str, Any], EncodePlan | None]] = []

        for idx, entry in enumerate(raw):
            if not isinstance(entry, dict):
                errors.append(f"Request {idx}: expected JSON object")
                continue
            if entry.get("operation") == "cut":
                planned.append((idx, entry, None))
                continue
            # the request's time budget is for preparing cuts; encodes plan quickly
            try:
                req = self._parse_plan_request(entry)
            except (ValueError, TypeError, FileNotFoundError) as e:
                src = entry.get("source", f"request {idx}")
                errors.append(f"{Path(src).name}: {e}")
                continue

            profile = self._resolve_profile(req.profile_id)
            if profile is None:
                errors.append(f"Request {idx}: Profile not found: {req.profile_id}")
                continue

            try:
                if planning_options is None:
                    planning_options = self._planning_options()
                planned.append((idx, entry, self._build_plan(req, profile, planning_options)))
            except Exception as e:
                errors.append(f"{Path(req.source).name}: {e}")

        low = check_space(
            (
                (enc_plan, requested_estimate(entry))
                for _, entry, enc_plan in planned
                if enc_plan is not None and not allows_low_space(entry)
            ),
            self._queue.unfinished_plans(),
        )
        if low is not None:
            return _low_space_refusal(low)

        for idx, entry, enc_plan in planned:
            if enc_plan is None:
                response = self._enqueue_cut(entry, work)
                item_id = response.get("item_id")
                if response["ok"] and isinstance(item_id, str):
                    enqueued.append(item_id)
                else:
                    errors.append(str(response["error"]))
                    rejections.append({"index": idx, **response})
                continue
            try:
                enqueued.append(self._queue.enqueue(enc_plan).id)
            except Exception as e:
                errors.append(f"{Path(enc_plan.source).name}: {e}")

        if not enqueued:
            return {
                "ok": False,
                "error": "No files could be enqueued",
                "errors": errors,
                "rejections": rejections,
            }

        return {
            "ok": True,
            "enqueued": enqueued,
            "errors": errors,
            "count": len(enqueued),
            "rejections": rejections,
        }

    def cancel_item(self, item_id: str) -> BridgeResult:
        ok = self._queue.cancel(str(item_id))
        return {"ok": ok}

    def remove_item(self, item_id: str) -> BridgeResult:
        # a running export is cancelled first; the queue never drops one mid-encode
        if self._queue.remove(str(item_id)):
            return {"ok": True}
        return {
            "ok": False,
            "error": "This export can't be removed while it runs. Cancel it first.",
        }

    def cancel_all_items(self) -> BridgeResult:
        self._queue.cancel_all()
        return {"ok": True}

    def clear_completed(self) -> BridgeResult:
        return {"ok": True, "count": self._queue.clear_completed()}

    def clear_finished(self) -> BridgeResult:
        return {"ok": True, "count": self._queue.clear_finished()}

    def retry_all_items(self) -> BridgeResult:
        ids: list[JsonValue] = list(self._queue.retry_all())
        return {"ok": True, "item_ids": ids, "count": len(ids)}

    def resume_exports(self) -> BridgeResult:
        ids: list[JsonValue] = list(self._queue.resume_paused())
        return {"ok": True, "item_ids": ids, "count": len(ids)}

    def move_item(self, item_id: str, new_index: int) -> BridgeResult:
        if isinstance(new_index, bool) or not isinstance(new_index, int):
            return {"ok": False, "error": "new_index must be an integer"}
        ok = self._queue.move_item(str(item_id), new_index)
        return {"ok": ok}

    def retry_item(self, item_id: str, *, work: RequestWork | None = None) -> BridgeResult:
        try:
            item = self._queue.retry(str(item_id), work=work)
        except CutPlanChanged as exc:
            return {
                "ok": False,
                "error": str(exc),
                "code": exc.code,
                "field": "cut",
                "current_plan": cut_plan_preview_dict(exc.current_plan),
            }
        except CutAnalysisError as exc:
            return {"ok": False, "error": str(exc), "code": exc.code, "field": "cut"}
        except RetryRefused as exc:
            return {"ok": False, "error": str(exc), "code": exc.code}
        if item is None:
            return {"ok": False, "error": "Only failed or cancelled items can be retried"}

        return {"ok": True, "item_id": item.id}

    def stop_after_current(self) -> BridgeResult:
        self._queue.stop_after_current()
        return {"ok": True}

    def pause_exports(self) -> BridgeResult:
        try:
            paused = self._queue.pause()
        except OSError as exc:
            return {"ok": False, "error": f"Couldn't pause the export. {exc}"}
        return {"ok": True, "paused": paused}

    def continue_exports(self) -> BridgeResult:
        try:
            continued = self._queue.unpause()
        except OSError as exc:
            return {"ok": False, "error": f"Couldn't resume the export. {exc}"}
        return {"ok": True, "continued": continued}

    def get_queue_state(self) -> BridgeResult:
        items, current, pending_ids = self._queue.snapshot()
        return {
            "items": [_item_to_dict(i) for i in items],
            "current_id": current.id if current else None,
            "pending_ids": pending_ids,
            "paused": self._queue.paused,
        }

    def get_diagnostics(self, context: object | None = None) -> BridgeResult:
        raw = context if isinstance(context, dict) else {}

        plan_obj = None
        error = str(raw.get("error") or "")
        stderr = str(raw.get("stderr") or "")
        item_id = raw.get("item_id")
        matched_item = None
        if item_id:
            for item in self._queue.items:
                if item.id == str(item_id):
                    matched_item = item
                    plan_obj = item.plan
                    if not error:
                        error = item.error or ""
                    if not stderr:
                        stderr = getattr(item, "error_detail", "") or ""
                    break
        elif not error:
            failed = [
                i
                for i in self._queue.items
                if i.state.value == "failed" and (i.error or getattr(i, "error_detail", ""))
            ]
            if failed:
                matched_item = failed[-1]
                plan_obj = matched_item.plan
                error = matched_item.error or error
                stderr = getattr(matched_item, "error_detail", "") or stderr

        extra: dict[str, Any] = {}
        for key in (
            "goal",
            "target_size_mb",
            "quality_level",
            "resolution",
            "fps",
            "two_pass",
            "preset",
            "scaler",
            "trim_start",
            "trim_end",
            "segments",
            "segment_count",
            "selected_duration",
            "source_name",
            "keep_audio",
            "audio_bitrate_kbps",
            "rate_control_method",
        ):
            if key in raw and raw[key] not in (None, ""):
                extra[key] = raw[key]
        if matched_item is not None:
            extra["queue_item_id"] = matched_item.id
            extra["queue_state"] = matched_item.state.value

        text = build_diagnostics(
            plan=plan_obj,
            error=error,
            stderr=stderr,
            selected_encoder=str(raw.get("selected_encoder") or ""),
            # the page only knows the requested encoder; the queue item knows what really ran
            resolved_encoder=str(
                (matched_item.effective_encoder if matched_item is not None else "")
                or raw.get("resolved_encoder")
                or (getattr(plan_obj, "video_encoder", "") if plan_obj else "")
            ),
            encoder_fallback=matched_item.encoder_fallback if matched_item is not None else "",
            workflow=str(
                raw.get("workflow") or (getattr(plan_obj, "workflow", "") if plan_obj else "")
            ),
            profile_name=str(raw.get("profile_name") or ""),
            extra=extra or None,
            preview=preview_report(raw.get("preview")),
        )
        return {"ok": True, "text": text}

    def install_profile_sendto(self, profile_id: str, action: str = "start") -> BridgeResult:

        if is_linux_desktop():
            return {"ok": False, "error": "Send To shortcuts are only available on Windows."}
        profiles = self._settings.get_profiles()
        found = find_profile_by_id(profiles, profile_id)
        if found is None:
            return {"ok": False, "error": f"Profile not found: {profile_id}"}
        try:
            from .sendto import install_profile_shortcut

            path = install_profile_shortcut(
                profile_id,
                found.name,
                action=action,
                workflow=found.workflow,
            )
            return {"ok": True, "path": str(path)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def remove_profile_sendto(self, profile_id: str) -> BridgeResult:

        if is_linux_desktop():
            return {"ok": False, "error": "Send To shortcuts are only available on Windows."}
        try:
            from .sendto import uninstall_profile_shortcut

            removed = uninstall_profile_shortcut(profile_id)
            return {"ok": True, "removed": removed}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def repair_profile_sendto(self, profile_id: str, action: str = "start") -> BridgeResult:

        if is_linux_desktop():
            return {"ok": False, "error": "Send To shortcuts are only available on Windows."}
        profiles = self._settings.get_profiles()
        found = find_profile_by_id(profiles, profile_id)
        if found is None:
            return {"ok": False, "error": f"Profile not found: {profile_id}"}
        try:
            from .sendto import repair_profile_shortcut

            repaired = repair_profile_shortcut(
                profile_id,
                found.name,
                action=action,
                workflow=found.workflow,
            )
            return {"ok": True, "repaired": repaired}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def list_sendto_shortcuts(self) -> BridgeResult:

        if is_linux_desktop():
            return {"ok": False, "error": "Send To shortcuts are only available on Windows."}
        try:
            from .sendto import list_sendto_shortcuts

            shortcuts = list_sendto_shortcuts()
            return {"ok": True, "shortcuts": shortcuts}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def install_generic_sendto(self, kind: object) -> BridgeResult:

        if is_linux_desktop():
            return {"ok": False, "error": "Send To shortcuts are only available on Windows."}
        try:
            from .sendto import generic_shortcut, install_generic_shortcut

            spec = generic_shortcut(kind)
            path = install_generic_shortcut(spec.kind)
            return {"ok": True, "kind": spec.kind, "path": str(path)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def remove_generic_sendto(self, kind: object) -> BridgeResult:

        if is_linux_desktop():
            return {"ok": False, "error": "Send To shortcuts are only available on Windows."}
        try:
            from .sendto import generic_shortcut, uninstall_generic_shortcut

            spec = generic_shortcut(kind)
            removed = uninstall_generic_shortcut(spec.kind)
            return {"ok": True, "kind": spec.kind, "removed": removed}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def repair_generic_sendto(self, kind: object) -> BridgeResult:

        if is_linux_desktop():
            return {"ok": False, "error": "Send To shortcuts are only available on Windows."}
        try:
            from .sendto import generic_shortcut, repair_generic_shortcut

            spec = generic_shortcut(kind)
            repaired = repair_generic_shortcut(spec.kind)
            return {"ok": True, "kind": spec.kind, "repaired": repaired}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def get_settings(self) -> BridgeResult:
        s = self._settings.load()
        profiles = self._settings.get_profiles()
        return {
            "default_profile_id": s.default_profile_id,
            "default_scaler": getattr(s, "default_scaler", SCALER_LANCZOS),
            "output_dir": s.output_dir,
            "ffmpeg_path": s.ffmpeg_path,
            "ffprobe_path": s.ffprobe_path,
            "encoder_cache_days": s.encoder_cache_days,
            "detected_ffmpeg_path": find_ffmpeg() or "",
            "detected_ffprobe_path": find_ffprobe() or "",
            "check_updates": s.check_updates,
            "last_update_check": s.last_update_check,
            "clear_completed_automatically": getattr(s, "clear_completed_automatically", False),
            "open_output_folder_after_queue": getattr(s, "open_output_folder_after_queue", False),
            "last_task": getattr(s, "last_task", "compression"),
            "last_compress_profile_id": getattr(s, "last_compress_profile_id", ""),
            "last_upscale_profile_id": getattr(s, "last_upscale_profile_id", ""),
            "last_motionade_profile_id": s.last_motionade_profile_id,
            "left_sidebar_width": getattr(s, "left_sidebar_width", 240),
            "timeline_height": getattr(s, "timeline_height", 0),
            "inspector_start_panel": getattr(s, "inspector_start_panel", "export"),
            "last_inspector_panel": getattr(s, "last_inspector_panel", "export"),
            "hidden_ui": list(s.hidden_ui),
            "start_task": s.start_task,
            # Motionade's task shows only where its engine is present and whole
            "motionade_available": engine_status()[0],
            # why it isn't, for Settings > Media tools
            "motionade_note": engine_status()[1],
            "compression_suffix": getattr(s, "compression_suffix", "_tucked_{size}")
            or "_tucked_{size}",
            "upscale_suffix": getattr(s, "upscale_suffix", "_upscaled_{width}x{height}")
            or "_upscaled_{width}x{height}",
            "cut_suffix": s.cut_suffix,
            "motionade_suffix": s.motionade_suffix or "_motionade",
            "gif_settings": dict(s.gif_settings),
            "timeline_snap": s.timeline_snap,
            "timeline_keyframes": s.timeline_keyframes,
            "timeline_frames": s.timeline_frames,
            "timeline_preserve_source": s.timeline_preserve_source,
            "timeline_frame_mode": s.timeline_frame_mode,
            "shortcut_overrides": {
                command: list(combos) for command, combos in s.shortcut_overrides.items()
            },
            "accent_color": s.accent_color,
            "interface_size": s.interface_size,
            "text_size": s.text_size,
            "animations": s.animations,
            "time_format": s.time_format,
            "output_location": s.output_location,
            "output_subfolder": s.output_subfolder,
            "keep_file_dates": s.keep_file_dates,
            "motionade_settings_in_exports": s.motionade_settings_in_exports,
            "notify_when_done": s.notify_when_done,
            "copy_finished_export": s.copy_finished_export,
            "keep_awake": s.keep_awake,
            "background_exports": s.background_exports,
            "remove_after_export": s.remove_after_export,
            "reopen_last_videos": s.reopen_last_videos,
            "remember_edits": s.remember_edits,
            # files moved or deleted since the last session are not offered again
            # checking up to 500 paths can be slow on network drives, so only when they're used
            "last_session_files": (
                [path for path in s.last_session_files if Path(path).is_file()]
                if s.reopen_last_videos
                else list(s.last_session_files)
            ),
            "loop_playback": s.loop_playback,
            "timeline_style": s.timeline_style,
            "skip_seconds": s.skip_seconds,
            "name_taken": s.name_taken,
            "pinned_profile_ids": list(s.pinned_profile_ids),
            "hidden_profile_ids": list(s.hidden_profile_ids),
            "version": __version__,
            "ffmpeg_available": is_ffmpeg_available(),
            "ffprobe_available": is_ffprobe_available(),
            "available_encoders": sorted(_engine_available_encoders()),
            "auto_encoders": auto_encoder_choices(),
            # where Auto starts once a Max bitrate is set, which only some encoders can keep
            "auto_encoders_capped": auto_encoder_choices(capped=True),
            "encoder_capabilities": get_encoder_capabilities().to_dict(),
            "profiles": [profile_ui_dict(profile) for profile in profiles],
        }

    def save_settings(self, settings: object) -> BridgeResult:
        if not isinstance(settings, dict):
            return {"ok": False, "error": "Expected settings object"}
        data = settings

        ffmpeg_path_changed = "ffmpeg_path" in data and data[
            "ffmpeg_path"
        ] != self._settings.get_setting("ffmpeg_path", "")
        allowed_keys = {
            "default_profile_id",
            "default_scaler",
            "output_dir",
            "ffmpeg_path",
            "ffprobe_path",
            "encoder_cache_days",
            "check_updates",
            "last_update_check",
            "clear_completed_automatically",
            "open_output_folder_after_queue",
            "last_task",
            "last_compress_profile_id",
            "last_upscale_profile_id",
            "last_motionade_profile_id",
            "left_sidebar_width",
            "timeline_height",
            "inspector_start_panel",
            "last_inspector_panel",
            "hidden_ui",
            "start_task",
            "compression_suffix",
            "upscale_suffix",
            "cut_suffix",
            "motionade_suffix",
            "shortcut_overrides",
            "output_location",
            "output_subfolder",
            "last_session_files",
            *FLAG_PREFERENCES,
            *CHOICE_PREFERENCES,
            *PROFILE_LIST_PREFERENCES,
        }
        preference_normalizers: dict[str, Callable[[object], object]] = {
            "hidden_ui": normalize_hidden_ui,
            "start_task": normalize_start_task,
            "cut_suffix": normalize_cut_suffix,
            "shortcut_overrides": normalize_shortcut_overrides,
            "output_location": normalize_output_location,
            "output_subfolder": normalize_output_subfolder,
            "last_session_files": normalize_session_files,
            "last_update_check": normalize_update_check,
            **{key: partial(normalize_encode_suffix, key) for key in ENCODE_SUFFIXES},
            **{key: partial(normalize_timeline_toggle, key) for key in FLAG_PREFERENCES},
            **{key: partial(normalize_choice, key) for key in CHOICE_PREFERENCES},
            **{key: partial(normalize_profile_ids, key) for key in PROFILE_LIST_PREFERENCES},
        }
        preferences: dict[str, object] = {}
        updates: dict[str, object] = {}
        for key, normalize in preference_normalizers.items():
            if key in data:
                try:
                    preferences[key] = normalize(data[key])
                except ValueError as error:
                    return {"ok": False, "error": str(error)}
        for key in allowed_keys:
            if key in data:
                if key in (
                    "check_updates",
                    "clear_completed_automatically",
                    "open_output_folder_after_queue",
                ) and not isinstance(data[key], bool):
                    return {"ok": False, "error": f"{key} must be boolean"}
                if key == "encoder_cache_days" and (
                    not isinstance(data[key], int) or not 0 <= data[key] <= 365
                ):
                    return {"ok": False, "error": "encoder_cache_days must be 0 to 365"}
                if key == "last_task" and data[key] not in EXPORT_TASKS:
                    return {
                        "ok": False,
                        "error": "last_task must be compression, upscale, cut or motionade",
                    }

                if key in (
                    "last_compress_profile_id",
                    "last_upscale_profile_id",
                    "last_motionade_profile_id",
                ) and not isinstance(data[key], str):
                    return {"ok": False, "error": f"{key} must be string"}
                if key == "left_sidebar_width" and (
                    not isinstance(data[key], int) or not 180 <= data[key] <= 360
                ):
                    return {"ok": False, "error": "left_sidebar_width must be 180 to 360"}

                if key == "timeline_height" and (
                    not isinstance(data[key], int)
                    or (data[key] != 0 and not 170 <= data[key] <= 2400)
                ):
                    return {
                        "ok": False,
                        "error": "timeline_height must be 0 or 170 to 2400",
                    }

                if key == "inspector_start_panel" and data[key] not in (
                    "last",
                    "video",
                    "audio",
                    "export",
                ):
                    return {
                        "ok": False,
                        "error": "inspector_start_panel must be last, video, audio, or export",
                    }

                if key == "last_inspector_panel" and data[key] not in (
                    "video",
                    "audio",
                    "export",
                ):
                    return {
                        "ok": False,
                        "error": "last_inspector_panel must be video, audio, or export",
                    }

                if key == "default_profile_id" and not isinstance(data[key], str):
                    return {"ok": False, "error": "default_profile_id must be string"}
                if key == "default_scaler":
                    val = data[key]
                    if not isinstance(val, str):
                        return {"ok": False, "error": "default_scaler must be string"}
                    try:
                        preferences[key] = normalize_scaler(val)
                    except ValueError:
                        return {"ok": False, "error": f"Invalid scaler: {val}"}
                if key == "default_profile_id":
                    pid = data[key]
                    if not pid:
                        return {"ok": False, "error": "default_profile_id must not be empty"}

                    profiles = self._settings.get_profiles()
                    if find_profile_by_id(profiles, pid) is None:
                        return {"ok": False, "error": f"Profile not found: {pid}"}
                # pages save every field together, so a saved folder or tool that has since
                # gone missing is only checked again when it is changed
                unchanged = data[key] == self._settings.get_setting(key)
                if key == "output_dir":
                    val = data[key]
                    if not isinstance(val, str):
                        return {"ok": False, "error": "output_dir must be string"}
                    if val and not unchanged and not Path(val).is_dir():
                        return {"ok": False, "error": f"output_dir does not exist: {val}"}

                if key in ("ffmpeg_path", "ffprobe_path"):
                    val = data[key]
                    if not isinstance(val, str):
                        return {"ok": False, "error": f"{key} must be string"}
                    if val and not unchanged and not Path(val).is_file():
                        return {"ok": False, "error": f"File not found: {val}"}
                updates[key] = preferences.get(key, data[key])

        # only a change to where exports go is held to this; other saves must not fail on it
        if "output_location" in updates or "output_dir" in updates:
            location = updates.get("output_location", self._settings.get_setting("output_location"))
            folder = updates.get("output_dir", self._settings.get_setting("output_dir", ""))
            if location == OUTPUT_LOCATION_FOLDER and not folder:
                return {"ok": False, "error": "Choose a folder for your exports."}

        # every key is checked before any is applied, so a rejected value changes nothing;
        # a failed save puts memory back to what is on disk
        with self._settings.lock:
            for key, value in updates.items():
                self._settings.set_setting(key, value)
            self._settings.save()
        self._apply_run_preferences()
        if ffmpeg_path_changed:
            clear_encoder_cache(delete_disk=True)
        return {"ok": True}

    def export_settings_to_file(self, file_path: str) -> BridgeResult:
        return self._settings_backup.export_to_file(file_path)

    def import_settings_from_file(self, file_path: str) -> BridgeResult:
        return self._settings_backup.import_from_file(file_path)

    def reset_settings(self) -> BridgeResult:
        return self._settings_backup.reset()

    def refresh_encoders(self) -> BridgeResult:
        clear_encoder_cache(delete_disk=True)
        encoders = get_available_encoders(refresh=True)
        return {
            "ok": True,
            "available_encoders": sorted(encoders),
            "auto_encoders": auto_encoder_choices(encoders),
            "auto_encoders_capped": auto_encoder_choices(encoders, capped=True),
        }

    def check_ten_bit(self, encoder: str) -> BridgeResult:
        """Whether the encoder makes 10-bit video on this system; tested once, then remembered."""
        if encoder not in HEVC_ENCODERS:
            return {"ok": False, "error": "10-bit color needs an H.265 encoder."}
        return {"ok": True, "ten_bit": encoder_makes_ten_bit(encoder)}

    def load_saved_edits(self, path: str) -> BridgeResult:
        """The edits this video had when it was last open, or null."""
        if not self._settings.load().remember_edits:
            return {"ok": True, "edits": None}
        return {"ok": True, "edits": saved_edits.load(path)}

    def save_edits(self, path: str, edits: object) -> BridgeResult:
        if not self._settings.load().remember_edits:
            return {"ok": True}
        try:
            saved_edits.save(path, edits)
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True}

    def clear_saved_edits(self, path: str) -> BridgeResult:
        try:
            saved_edits.clear(path)
        except OSError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True}

    def get_profiles_json(self) -> BridgeResult:
        return self._profile_service.list_profiles()

    def import_profiles_from_file(self, file_path: str) -> BridgeResult:
        return self._profile_service.import_from_file(file_path)

    def import_motionade_settings(self, file_path: str) -> BridgeResult:
        """Motionade settings read from a smoothie recipe or blur config, for the page to apply."""
        path = Path(file_path)
        try:
            imported = read_settings_file(path)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, **motionade_import_dict(imported, path.name)}

    def settings_code(self, task: str, settings: object, name: str) -> BridgeResult:
        """A code of a task's settings that someone else pastes into their Tuck. Motionade sends
        its stages; Compress and Upscale send the profile the card would save."""
        refused: BridgeResult = {"ok": False, "error": UNSHAREABLE}
        if not isinstance(settings, dict) or task not in CODE_TASKS:
            return refused
        try:
            if task == "motionade":
                return {
                    "ok": True,
                    "code": motionade_code(MotionadeSettings.from_dict(settings), name),
                }
            data = normalize_profile_ui_payload(settings)
            data.update(
                profile_id="shared", name=name or "Shared", schema_version=PROFILE_SCHEMA_VERSION
            )
            profile = Profile.from_dict(data)
            if profile.workflow != task or profile.is_motionade:
                return refused
            return {"ok": True, "code": profile_code(profile, name)}
        except (ValueError, TypeError):
            return refused

    def profile_settings_code(self, profile_id: str) -> BridgeResult:
        """A saved profile's settings as a code, under the profile's name."""
        profile = find_profile_by_id(self._settings.get_profiles(), profile_id)
        if profile is None:
            return {"ok": False, "error": "That profile is gone. Reopen Settings and try again."}
        try:
            if profile.motionade is not None:
                return {"ok": True, "code": motionade_code(profile.motionade, profile.name)}
            return {"ok": True, "code": profile_code(profile, profile.name)}
        except ValueError:
            return {"ok": False, "error": UNSHAREABLE}

    def import_settings_code(self, text: str) -> BridgeResult:
        """The task, name and settings of a pasted code, for the page to apply like an import."""
        try:
            shared = read_code(text)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        return {
            "ok": True,
            "source": "code",
            "task": shared.task,
            "file": shared.name or "Shared settings",
            "settings": shared.settings,
            "changes": list(shared.changes),
        }

    def find_motionade_settings(self) -> BridgeResult:
        """smoothie recipes and blur configs on this computer; a name that's a profile already is
        marked imported, so it isn't added twice"""
        names = {p.name.casefold() for p in self._settings.get_profiles() if p.is_motionade}
        found = find_settings(default_places())
        return {
            "ok": True,
            "found": [found_settings_dict(f, f.name.casefold() in names) for f in found],
        }

    def add_motionade_profiles(self, items: object, base_profile_id: str) -> BridgeResult:
        return self._profile_service.add_motionade(items, base_profile_id)

    def add_settings_code(self, text: str, base_profile_id: str) -> BridgeResult:
        return self._profile_service.add_from_code(text, base_profile_id)

    def export_profile_to_file(self, file_path: str, profile_id: str) -> BridgeResult:
        return self._profile_service.export_to_file(file_path, profile_id)

    def create_profile(self, profile: object) -> BridgeResult:
        return self._profile_service.create(profile)

    def duplicate_profile(self, profile_id: str) -> BridgeResult:
        return self._profile_service.duplicate(profile_id)

    def delete_profile(self, profile_id: str) -> BridgeResult:
        return self._profile_service.delete(profile_id)

    def update_profile(self, profile_id: str, profile: object) -> BridgeResult:
        return self._profile_service.update(profile_id, profile)

    def _validate_path(self, path: str) -> str:
        return validate_path(path)

    def _resolve_profile(self, profile_id: str) -> Profile | None:
        profiles = self._settings.get_profiles()
        if not profile_id:
            return self._settings.get_default_profile()
        return find_profile_by_id(profiles, profile_id)

    def _parse_plan_request(self, raw: dict[str, Any]) -> PlanRequest:
        # cut requests are routed to the cut planner before this point
        if raw.get("operation", "encode") != "encode":
            raise ValueError("Unknown export operation")

        return parse_plan_request(raw, self._validate_path)

    def _planning_options(self) -> OutputOptions:
        return output_options(self._settings.load())

    def _apply_run_preferences(self) -> None:
        settings = self._settings.load()
        self._queue.set_run_preferences(
            keep_awake=settings.keep_awake, low_priority=settings.background_exports
        )

    def _cut_options(self) -> CutOutputOptions:
        # read for both preview and export, so a change in between shows up as a changed plan
        options = output_options(self._settings.load())
        return {
            "name_suffix": str(self._settings.get_setting("cut_suffix", DEFAULT_CUT_SUFFIX)),
            "output_folder": options["output_dir"],
            "output_subfolder": options["output_subfolder"],
        }

    def _build_plan(
        self,
        request: PlanRequest,
        profile: Profile,
        options: OutputOptions | None = None,
    ) -> EncodePlan:
        audio_sources = {
            clip.source for track in request.audio_tracks or [] for clip in track.clips
        }
        audio_source_durations = {
            source: self._probe_audio_once(source).duration for source in audio_sources
        }
        return plan(
            request.source,
            profile,
            request=request,
            source_info=self._probe_once(request.source),
            audio_source_durations=audio_source_durations,
            **(options or self._planning_options()),
        )

    def _probe_once(self, path: str) -> VideoInfo:
        return self._probe_cache.get(path)

    def _probe_audio_once(self, path: str) -> AudioInfo:
        return self._audio_probe_cache.get(path)
