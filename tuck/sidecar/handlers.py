from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, TypeGuard

from ..cutting.serialization import KeyframeCursor
from ..joining.plan import MAX_JOIN_VIDEOS
from ..joining.service import JOIN_ERROR_CODES
from ..models.cutting import CUT_ERROR_CODES
from ..queue import RETRY_REFUSAL_CODES
from ..request_work import RequestWork
from ..timeline_frames import validate_timeline_request
from .protocol import JsonValue, Request, Response

if TYPE_CHECKING:
    from ..bridge import BridgeAPI

logger = logging.getLogger(__name__)

Handler = Callable[["BridgeAPI", dict[str, object]], object]


def _handler_for(method: str, work: RequestWork | None) -> Handler | None:
    work_handler = _WORK_HANDLERS.get(method)
    if work_handler is None:
        return _HANDLERS.get(method)
    current = work or RequestWork()

    def run(api: BridgeAPI, params: dict[str, object]) -> object:
        return work_handler(api, params, current)

    return run


def dispatch(api: BridgeAPI, request: Request, work: RequestWork | None = None) -> Response:
    if request.method == "health":
        if request.params:
            return _invalid_params(request)
        return Response.success(request.request_id, {"status": "ok"})

    handler = _handler_for(request.method, work)
    if handler is None:
        return Response.failure(
            request.request_id,
            code="UNKNOWN_METHOD",
            message="The requested backend method is not available.",
        )
    try:
        value = handler(api, request.params)
    except _ParameterError:
        return _invalid_params(request)
    except TimeoutError:
        return Response.failure(
            request.request_id,
            code="BACKEND_TIMEOUT",
            message="The backend request timed out.",
        )
    except Exception:
        logger.exception("Sidecar handler failed: %s", request.method)
        return Response.failure(
            request.request_id,
            code="INTERNAL_ERROR",
            message="The backend could not complete the request.",
        )
    return _normalize_result(request, value)


class _ParameterError(ValueError):
    pass


def _invalid_params(request: Request) -> Response:
    return Response.failure(
        request.request_id,
        code="INVALID_REQUEST",
        message="Request parameters are invalid.",
        details={"method": request.method},
    )


def _normalize_result(request: Request, value: object) -> Response:
    if isinstance(value, dict):
        if "ok" in value:
            if value["ok"] is False:
                message = value.get("error")
                if not isinstance(message, str) or not message:
                    message = "The backend could not complete the request."
                field = value.get("field")
                details: dict[str, JsonValue] = {"method": request.method}
                if field in ("lut", "frame_blending", "target_size", "motionade", "cut", "join"):
                    details["field"] = field
                if field == "cut" and isinstance(value.get("_request_id"), int):
                    details["_request_id"] = value["_request_id"]
                current_plan = value.get("current_plan")
                if (
                    field == "cut"
                    and isinstance(current_plan, dict)
                    and _is_json_value(current_plan)
                ):
                    details["current_plan"] = current_plan
                for key in ("rejections", "errors"):
                    entries = value.get(key)
                    if isinstance(entries, list) and _is_json_value(entries):
                        details[key] = entries
                space = value.get("space")
                if (
                    value.get("code") == "low_space"
                    and isinstance(space, dict)
                    and _is_json_value(space)
                ):
                    details["space"] = space
                code = _domain_code(request.method, field, value.get("code"))
                return Response.failure(
                    request.request_id,
                    code=code or _error_code(request.method, message),
                    message=message,
                    details=details,
                )
            if value["ok"] is not True:
                return Response.failure(
                    request.request_id,
                    code="INTERNAL_ERROR",
                    message="The backend returned an invalid response.",
                    details={"method": request.method},
                )
        result = {key: item for key, item in value.items() if key != "ok"}
        if _is_json_value(result):
            return Response.success(request.request_id, result)
    elif isinstance(value, list) and _is_json_value(value):
        return Response.success(request.request_id, value)
    return Response.failure(
        request.request_id,
        code="INTERNAL_ERROR",
        message="The backend returned an invalid response.",
        details={"method": request.method},
    )


def _domain_code(method: str, field: object, code: object) -> str | None:
    """A known domain code the page can act on, or None to derive one from the message."""
    if not isinstance(code, str):
        return None
    if field == "cut" and code in CUT_ERROR_CODES:
        return code.upper()
    if field == "join" and code in JOIN_ERROR_CODES:
        return code.upper()
    if method == "retry_item" and code in RETRY_REFUSAL_CODES:
        return code.upper()
    # the page waits for the exports, or drops a result a newer request stopped
    if method in {"estimate_size", "make_gif_preview", "make_compare_preview"} and code in {
        "export_running",
        "cancelled",
    }:
        return code.upper()
    # the page asks whether to export anyway or pick another folder
    if method in {"enqueue_with_options", "enqueue_batch"} and code == "low_space":
        return "LOW_SPACE"
    # a probe's message is plain words now, so a missing file says so with its code
    if method in {"probe_file", "probe_audio_file"} and code == "invalid_path":
        return "INVALID_PATH"
    return None


def _error_code(method: str, message: str) -> str:
    lower = message.lower()
    if "file not found" in lower or "path" in lower:
        return "INVALID_PATH"
    if "ffprobe" in lower or method in {"probe_file", "probe_audio_file"}:
        return "PROBE_FAILED"
    if "ffmpeg" in lower:
        return "FFMPEG_UNAVAILABLE"
    if "not found" in lower:
        return "NOT_FOUND"
    if "queue" in lower:
        return "QUEUE_REJECTED"
    return "INTERNAL_ERROR"


def _is_json_value(value: object) -> bool:
    if value is None or isinstance(value, (str, int, float, bool)):
        return not isinstance(value, float) or (
            value == value and value not in (float("inf"), float("-inf"))
        )
    if isinstance(value, list):
        return all(_is_json_value(item) for item in value)
    if isinstance(value, dict):
        return all(isinstance(key, str) and _is_json_value(item) for key, item in value.items())
    return False


def _count(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _empty(params: dict[str, object]) -> None:
    if params:
        raise _ParameterError


def _string(params: dict[str, object], name: str) -> str:
    if set(params) != {name}:
        raise _ParameterError
    value = params[name]
    if not isinstance(value, str):
        raise _ParameterError
    return value


def _object(params: dict[str, object], name: str) -> dict[str, object]:
    if set(params) != {name}:
        raise _ParameterError
    value = params[name]
    if not isinstance(value, dict):
        raise _ParameterError
    return value


def _probe_file(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.probe_file(_string(params, "path"))


def _probe_audio_file(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.probe_audio_file(_string(params, "path"))


def _get_waveform(api: BridgeAPI, params: dict[str, object]) -> object:
    if set(params) == {"path"}:
        return api.get_waveform(_string(params, "path"))
    path = params.get("path")
    track = params.get("track")
    if set(params) != {"path", "track"} or not isinstance(path, str) or not _count(track):
        raise _ParameterError
    return api.get_waveform(path, track)


def _check_source_tracks(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.check_source_tracks(_string(params, "path"))


def _get_thumbnail(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.get_thumbnail(_string(params, "path"))


def _get_media_url(api: BridgeAPI, params: dict[str, object]) -> object:
    if set(params) == {"path"}:
        return api.get_media_url(_string(params, "path"))
    path = params.get("path")
    track = params.get("track")
    if set(params) != {"path", "track"} or not isinstance(path, str) or not _count(track):
        raise _ParameterError
    return api.get_media_url(path, track)


def _release_media_token(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.release_media_token(_string(params, "token"))


def _create_plan(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.create_plan(_object(params, "request"))


def _estimate_size(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.estimate_size(_object(params, "request"))


def _cancel_size_estimate(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.cancel_size_estimate()


def _make_gif_preview(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.make_gif_preview(_object(params, "request"))


def _cancel_gif_preview(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.cancel_gif_preview()


def _make_compare_preview(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.make_compare_preview(_object(params, "request"))


def _compare_preview_progress(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.compare_preview_progress()


def _stop_compare_preview(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.stop_compare_preview()


def _cancel_compare_preview(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.cancel_compare_preview()


def _enqueue_gif(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.enqueue_gif(_object(params, "request"))


def _compile_preview_mix(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.compile_preview_mix(_object(params, "request"))


def _enqueue_with_options(api: BridgeAPI, params: dict[str, object], work: RequestWork) -> object:
    return api.enqueue_with_options(_object(params, "request"), work=work)


def _enqueue_batch(api: BridgeAPI, params: dict[str, object], work: RequestWork) -> object:
    if set(params) != {"requests"} or not isinstance(params["requests"], list):
        raise _ParameterError
    return api.enqueue_batch(params["requests"], work=work)


def _cancel_item(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.cancel_item(_string(params, "item_id"))


def _remove_item(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.remove_item(_string(params, "item_id"))


def _cancel_all_items(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.cancel_all_items()


def _clear_completed(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.clear_completed()


def _clear_finished(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.clear_finished()


def _retry_all_items(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.retry_all_items()


def _resume_exports(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.resume_exports()


def _pause_exports(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.pause_exports()


def _continue_exports(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.continue_exports()


def _move_item(api: BridgeAPI, params: dict[str, object]) -> object:
    if (
        set(params) != {"item_id", "new_index"}
        or not isinstance(params["item_id"], str)
        or isinstance(params["new_index"], bool)
        or not isinstance(params["new_index"], int)
    ):
        raise _ParameterError
    return api.move_item(params["item_id"], params["new_index"])


def _retry_item(api: BridgeAPI, params: dict[str, object], work: RequestWork) -> object:
    return api.retry_item(_string(params, "item_id"), work=work)


def _stop_after_current(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.stop_after_current()


def _get_queue_state(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.get_queue_state()


def _get_diagnostics(api: BridgeAPI, params: dict[str, object]) -> object:
    if not params:
        return api.get_diagnostics()
    return api.get_diagnostics(_object(params, "context"))


def _get_settings(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.get_settings()


def _get_storage_paths(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.get_storage_paths()


def _save_settings(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.save_settings(_object(params, "settings"))


def _refresh_encoders(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.refresh_encoders()


def _check_ten_bit(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.check_ten_bit(_string(params, "encoder"))


def _load_saved_edits(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.load_saved_edits(_string(params, "path"))


def _save_edits(api: BridgeAPI, params: dict[str, object]) -> object:
    if set(params) != {"path", "edits"}:
        raise _ParameterError
    path, edits = params["path"], params["edits"]
    if not isinstance(path, str) or not (edits is None or isinstance(edits, dict)):
        raise _ParameterError
    return api.save_edits(path, edits)


def _clear_saved_edits(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.clear_saved_edits(_string(params, "path"))


def _export_settings_to_file(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.export_settings_to_file(_string(params, "path"))


def _import_settings_from_file(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.import_settings_from_file(_string(params, "path"))


def _reset_settings(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.reset_settings()


def _get_profiles_json(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.get_profiles_json()


def _create_profile(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.create_profile(_object(params, "profile"))


def _update_profile(api: BridgeAPI, params: dict[str, object]) -> object:
    if set(params) != {"profile_id", "profile"} or not isinstance(params["profile_id"], str):
        raise _ParameterError
    return api.update_profile(
        params["profile_id"], _object({"profile": params["profile"]}, "profile")
    )


def _delete_profile(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.delete_profile(_string(params, "profile_id"))


def _duplicate_profile(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.duplicate_profile(_string(params, "profile_id"))


def _import_profiles_from_file(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.import_profiles_from_file(_string(params, "path"))


def _import_motionade_settings(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.import_motionade_settings(_string(params, "path"))


def _settings_code(api: BridgeAPI, params: dict[str, object]) -> object:
    if (
        set(params) != {"task", "settings", "name"}
        or not isinstance(params["task"], str)
        or not isinstance(params["name"], str)
    ):
        raise _ParameterError
    return api.settings_code(params["task"], params["settings"], params["name"])


def _profile_settings_code(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.profile_settings_code(_string(params, "profile_id"))


def _import_settings_code(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.import_settings_code(_string(params, "text"))


def _add_settings_code(api: BridgeAPI, params: dict[str, object]) -> object:
    if set(params) != {"text", "base_profile_id"} or not all(
        isinstance(params[key], str) for key in ("text", "base_profile_id")
    ):
        raise _ParameterError
    return api.add_settings_code(str(params["text"]), str(params["base_profile_id"]))


def _find_motionade_settings(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.find_motionade_settings()


def _add_motionade_profiles(api: BridgeAPI, params: dict[str, object]) -> object:
    if set(params) != {"items", "base_profile_id"} or not isinstance(
        params["base_profile_id"], str
    ):
        raise _ParameterError
    return api.add_motionade_profiles(params["items"], params["base_profile_id"])


def _export_profile_to_file(api: BridgeAPI, params: dict[str, object]) -> object:
    if (
        set(params) != {"path", "profile_id"}
        or not isinstance(params["path"], str)
        or not isinstance(params["profile_id"], str)
    ):
        raise _ParameterError
    return api.export_profile_to_file(params["path"], params["profile_id"])


# Send To targets are resolved from this install, so an executable path is never accepted
def _sendto_kind(params: dict[str, object]) -> str:
    # imported here because the Linux sidecar package leaves the Windows-only module out
    from ..sendto import SENDTO_KINDS

    kind = params.get("kind")
    if set(params) != {"kind"} or not isinstance(kind, str) or kind not in SENDTO_KINDS:
        raise _ParameterError
    return kind


def _profile_sendto_params(params: dict[str, object]) -> tuple[str, str]:
    profile_id = params.get("profile_id")
    if set(params) - {"profile_id", "action"} or not isinstance(profile_id, str):
        raise _ParameterError
    action = params.get("action", "start")
    if not isinstance(action, str):
        raise _ParameterError
    return profile_id, action


def _install_generic_sendto(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.install_generic_sendto(_sendto_kind(params))


def _remove_generic_sendto(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.remove_generic_sendto(_sendto_kind(params))


def _repair_generic_sendto(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.repair_generic_sendto(_sendto_kind(params))


def _install_profile_sendto(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.install_profile_sendto(*_profile_sendto_params(params))


def _remove_profile_sendto(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.remove_profile_sendto(_string(params, "profile_id"))


def _repair_profile_sendto(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.repair_profile_sendto(*_profile_sendto_params(params))


def _list_sendto_shortcuts(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.list_sendto_shortcuts()


def _clear_lut_history(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.clear_lut_history()


def _list_luts(api: BridgeAPI, params: dict[str, object]) -> object:
    _empty(params)
    return api.list_luts()


def _load_lut(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.load_lut(_string(params, "path"))


def _analyze_cut(api: BridgeAPI, params: dict[str, object]) -> object:
    path, work_id = params.get("path"), params.get("work_id")
    # a read ahead for a video that isn't on screen says so, and so does Read keyframes again;
    # an ordinary read leaves both out
    background = params.get("background", False)
    again = params.get("again", False)
    if (
        set(params) - {"background", "again"} != {"path", "work_id"}
        or not isinstance(path, str)
        or not isinstance(work_id, str)
        or not isinstance(background, bool)
        or not isinstance(again, bool)
    ):
        raise _ParameterError
    return api.analyze_cut(path, work_id, background=background, again=again)


def _get_cut_analysis(api: BridgeAPI, params: dict[str, object]) -> object:
    if set(params) == {"path"}:
        return api.get_cut_analysis(_string(params, "path"))
    path = params.get("path")
    revision = params.get("keyframes_revision")
    held = params.get("keyframes_from")
    if (
        set(params) != {"path", "keyframes_revision", "keyframes_from"}
        or not isinstance(path, str)
        or not _count(revision)
        or not _count(held)
    ):
        raise _ParameterError
    return api.get_cut_analysis(path, KeyframeCursor(revision, held))


def _cancel_cut_work(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.cancel_cut_work(_string(params, "work_id"))


def _join_videos(api: BridgeAPI, params: dict[str, object]) -> object:
    paths, work_id = params.get("paths"), params.get("work_id")
    if (
        set(params) != {"paths", "work_id"}
        or not isinstance(paths, list)
        or not 2 <= len(paths) <= MAX_JOIN_VIDEOS
        or not all(isinstance(path, str) and path for path in paths)
        or not isinstance(work_id, str)
    ):
        raise _ParameterError
    return api.join_videos([str(path) for path in paths], work_id)


def _get_join(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.get_join(_string(params, "work_id"))


def _cancel_join(api: BridgeAPI, params: dict[str, object]) -> object:
    return api.cancel_join(_string(params, "work_id"))


def _export_frame(api: BridgeAPI, params: dict[str, object], work: RequestWork) -> object:
    if set(params) != {"request"}:
        raise _ParameterError
    return api.export_frame(params["request"], work=work)


def _get_timeline_frames(api: BridgeAPI, params: dict[str, object], work: RequestWork) -> object:
    path, start, step = params.get("path"), params.get("start"), params.get("step")
    count, mode, exact = params.get("count"), params.get("mode"), params.get("exact")
    if (
        set(params) != {"path", "start", "step", "count", "mode", "exact"}
        or not isinstance(path, str)
        or not isinstance(start, (int, float))
        or not isinstance(step, (int, float))
        or not isinstance(count, int)
        or not isinstance(mode, str)
        or not isinstance(exact, bool)
    ):
        raise _ParameterError
    try:
        validate_timeline_request(start, step, count, mode, exact)
    except ValueError:
        raise _ParameterError from None
    return api.get_timeline_frames(path, start, step, count, mode, exact, work=work)


_WORK_HANDLERS: dict[str, Callable[[BridgeAPI, dict[str, object], RequestWork], object]] = {
    "get_timeline_frames": _get_timeline_frames,
    "export_frame": _export_frame,
    "enqueue_with_options": _enqueue_with_options,
    "enqueue_batch": _enqueue_batch,
    "retry_item": _retry_item,
}


_HANDLERS: dict[str, Handler] = {
    "analyze_cut": _analyze_cut,
    "get_cut_analysis": _get_cut_analysis,
    "cancel_cut_work": _cancel_cut_work,
    "join_videos": _join_videos,
    "get_join": _get_join,
    "cancel_join": _cancel_join,
    "load_lut": _load_lut,
    "list_luts": _list_luts,
    "clear_lut_history": _clear_lut_history,
    "probe_file": _probe_file,
    "probe_audio_file": _probe_audio_file,
    "get_waveform": _get_waveform,
    "check_source_tracks": _check_source_tracks,
    "get_thumbnail": _get_thumbnail,
    "get_media_url": _get_media_url,
    "release_media_token": _release_media_token,
    "create_plan": _create_plan,
    "estimate_size": _estimate_size,
    "cancel_size_estimate": _cancel_size_estimate,
    "make_gif_preview": _make_gif_preview,
    "cancel_gif_preview": _cancel_gif_preview,
    "make_compare_preview": _make_compare_preview,
    "compare_preview_progress": _compare_preview_progress,
    "stop_compare_preview": _stop_compare_preview,
    "cancel_compare_preview": _cancel_compare_preview,
    "enqueue_gif": _enqueue_gif,
    "compile_preview_mix": _compile_preview_mix,
    "cancel_item": _cancel_item,
    "remove_item": _remove_item,
    "cancel_all_items": _cancel_all_items,
    "clear_completed": _clear_completed,
    "clear_finished": _clear_finished,
    "retry_all_items": _retry_all_items,
    "resume_exports": _resume_exports,
    "pause_exports": _pause_exports,
    "continue_exports": _continue_exports,
    "move_item": _move_item,
    "stop_after_current": _stop_after_current,
    "get_queue_state": _get_queue_state,
    "get_diagnostics": _get_diagnostics,
    "get_settings": _get_settings,
    "get_storage_paths": _get_storage_paths,
    "save_settings": _save_settings,
    "refresh_encoders": _refresh_encoders,
    "check_ten_bit": _check_ten_bit,
    "load_saved_edits": _load_saved_edits,
    "save_edits": _save_edits,
    "clear_saved_edits": _clear_saved_edits,
    "export_settings_to_file": _export_settings_to_file,
    "import_settings_from_file": _import_settings_from_file,
    "reset_settings": _reset_settings,
    "get_profiles_json": _get_profiles_json,
    "create_profile": _create_profile,
    "update_profile": _update_profile,
    "delete_profile": _delete_profile,
    "duplicate_profile": _duplicate_profile,
    "import_profiles_from_file": _import_profiles_from_file,
    "import_motionade_settings": _import_motionade_settings,
    "find_motionade_settings": _find_motionade_settings,
    "settings_code": _settings_code,
    "import_settings_code": _import_settings_code,
    "add_settings_code": _add_settings_code,
    "profile_settings_code": _profile_settings_code,
    "add_motionade_profiles": _add_motionade_profiles,
    "export_profile_to_file": _export_profile_to_file,
    "install_generic_sendto": _install_generic_sendto,
    "remove_generic_sendto": _remove_generic_sendto,
    "repair_generic_sendto": _repair_generic_sendto,
    "install_profile_sendto": _install_profile_sendto,
    "remove_profile_sendto": _remove_profile_sendto,
    "repair_profile_sendto": _repair_profile_sendto,
    "list_sendto_shortcuts": _list_sendto_shortcuts,
}
