import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

import { backendFailure, errorMessage, isBackendError } from "./errors.ts";
import { isCutAnalysisPayload, isCutCancellation, isCutPlanPayload } from "./cutting-types.ts";
import { isFrameExportResult } from "./frame-types.ts";
import { isJoinCancellation, isJoinStatus } from "./join-types.ts";
import type { JoinCancellation, JoinStatus } from "./join-types.ts";
import { isPreviewMixPayload } from "./preview-mix-types.ts";
import { isSizeEstimateCancellation, isSizeEstimatePayload } from "./size-estimate-types.ts";
import type { SizeEstimateCancellation, SizeEstimatePayload } from "./size-estimate-types.ts";
import { isGifPreviewCancellation, isGifPreviewPayload } from "./gif-types.ts";
import { isComparePreviewCancellation, isComparePreviewPayload, isComparePreviewProgress } from "./compare-types.ts";
import type { ComparePreviewCancellation, ComparePreviewPayload, ComparePreviewProgress, ComparePreviewRequest } from "./compare-types.ts";
import type { GifPreviewCancellation, GifPreviewPayload, GifRequest } from "./gif-types.ts";
import type { PreviewMixPayload } from "./preview-mix-types.ts";
import type { FrameCopyRequest, FrameCopyResult, FrameExportRequest, FrameExportResult } from "./frame-types.ts";
import { isTimelineFramesPayload } from "./timeline-frame-types.ts";
import type { TimelineFrameMode, TimelineFramesPayload } from "./timeline-frame-types.ts";
import type { CutAnalysisPayload, CutCancellation, CutPlanPayload, CutPlanRequest, KeyframeCursor } from "./cutting-types.ts";
import type {
  BackendClient,
  BackendError,
  BackendResult,
  DataPayload,
  DiagnosticsContext,
  DiagnosticsPayload,
  DownloadProgress,
  EmptyPayload,
  EncoderPayload,
  RenamedVideo,
  SavedEditsPayload,
  TenBitPayload,
  TrashResult,
  FileSelection,
  FolderVideos,
  HardwarePlayback,
  InterfaceSize,
  TaskbarProgressState,
  LutPayload,
  LutLibraryPayload,
  LutHistoryClearedPayload,
  JsonObject,
  JsonValue,
  NotificationAction,
  NotificationResult,
  PathSelection,
  PlanRequest,
  Profile,
  ProfileInput,
  QueueState,
  QueuedIdsPayload,
  SendToKind,
  SendToShortcut,
  SendToShortcuts,
  Settings,
  SettingsImport,
  MotionadeImport,
  SettingsCodeImport,
  CodeProfile,
  CodeTask,
  FoundSettingsList,
  AddedProfiles,
  SettingsPatch,
  SourceTrackCheckPayload,
  ThumbnailPayload,
  UpdateCheck,
  UrlPayload,
} from "./types.ts";

export type TauriInvoke = (
  command: string,
  args: Readonly<Record<string, unknown>>,
) => Promise<unknown>;

/** Listens for an event the shell sends; resolves to the function that stops listening. */
export type TauriListen = (event: string, handler: (payload: unknown) => void) => Promise<() => void>;

const NOTIFICATION_ACTION_EVENT = "notification-action";

function notificationAction(payload: unknown): NotificationAction | null {
  if (typeof payload !== "object" || payload === null) return null;
  const action: unknown = Reflect.get(payload, "action");
  const exportId: unknown = Reflect.get(payload, "exportId");
  if ((action !== "copy-file" && action !== "show-in-folder") || typeof exportId !== "string" || !exportId) return null;
  return { action, exportId };
}

export interface TauriBackendClient extends BackendClient {
  health(): Promise<BackendResult<JsonObject>>;
  onFatal(listener: (error: BackendError) => void): () => void;
}

type TauriBackendCommand =
  | { command: "get_timeline_frames"; payload: { path: string; start: number; step: number; count: number; mode: TimelineFrameMode; exact: boolean } }
  | { command: "export_frame"; payload: { request: FrameExportRequest } }
  | { command: "clear_lut_history" }
  | { command: "list_luts" }
  | { command: "load_lut"; payload: { path: string } }
  | { command: "health" }
  | { command: "probe_file"; payload: { path: string } }
  | { command: "probe_audio_file"; payload: { path: string } }
  | { command: "get_waveform"; payload: { path: string; track?: number } }
  | { command: "get_thumbnail"; payload: { path: string } }
  | { command: "check_source_tracks"; payload: { path: string } }
  | { command: "get_media_url"; payload: { path: string } }
  | { command: "release_media_token"; payload: { token: string } }
  | { command: "analyze_cut"; payload: { path: string; work_id: string; background?: true; again?: true } }
  | {
    command: "get_cut_analysis";
    payload: { path: string; keyframes_revision?: number; keyframes_from?: number };
  }
  | { command: "cancel_cut_work"; payload: { work_id: string } }
  | { command: "join_videos"; payload: { paths: readonly string[]; work_id: string } }
  | { command: "get_join"; payload: { work_id: string } }
  | { command: "cancel_join"; payload: { work_id: string } }
  | { command: "create_plan"; payload: { request: PlanRequest } }
  | { command: "estimate_size"; payload: { request: PlanRequest } }
  | { command: "cancel_size_estimate" }
  | { command: "make_gif_preview"; payload: { request: GifRequest } }
  | { command: "cancel_gif_preview" }
  | { command: "make_compare_preview"; payload: { request: ComparePreviewRequest } }
  | { command: "compare_preview_progress" }
  | { command: "stop_compare_preview" }
  | { command: "cancel_compare_preview" }
  | { command: "enqueue_gif"; payload: { request: GifRequest } }
  | { command: "compile_preview_mix"; payload: { request: PlanRequest } }
  | { command: "enqueue_with_options"; payload: { request: PlanRequest } }
  | { command: "enqueue_batch"; payload: { requests: readonly PlanRequest[] } }
  | { command: "get_queue_state" }
  | { command: "cancel_item"; payload: { item_id: string } }
  | { command: "remove_item"; payload: { item_id: string } }
  | { command: "cancel_all_items" }
  | { command: "clear_completed" }
  | { command: "clear_finished" }
  | { command: "retry_all_items" }
  | { command: "resume_exports" }
  | { command: "move_item"; payload: { item_id: string; new_index: number } }
  | { command: "retry_item"; payload: { item_id: string } }
  | { command: "stop_after_current" }
  | { command: "pause_exports" }
  | { command: "continue_exports" }
  | { command: "get_diagnostics"; payload?: { context: DiagnosticsContext } }
  | { command: "get_settings" }
  | { command: "save_settings"; payload: { settings: SettingsPatch } }
  | { command: "refresh_encoders" }
  | { command: "check_ten_bit"; payload: { encoder: string } }
  | { command: "load_saved_edits"; payload: { path: string } }
  | { command: "save_edits"; payload: { path: string; edits: JsonObject | null } }
  | { command: "clear_saved_edits"; payload: { path: string } }
  | { command: "get_profiles_json" }
  | { command: "create_profile"; payload: { profile: ProfileInput } }
  | { command: "update_profile"; payload: { profile_id: string; profile: ProfileInput } }
  | { command: "delete_profile"; payload: { profile_id: string } }
  | { command: "duplicate_profile"; payload: { profile_id: string } }
  | { command: "import_profiles_from_file"; payload: { path: string } }
  | { command: "import_motionade_settings"; payload: { path: string } }
  | { command: "find_motionade_settings" }
  | { command: "settings_code"; payload: { task: CodeTask; settings: JsonObject; name: string } }
  | { command: "import_settings_code"; payload: { text: string } }
  | { command: "add_settings_code"; payload: { text: string; base_profile_id: string } }
  | { command: "profile_settings_code"; payload: { profile_id: string } }
  | { command: "add_motionade_profiles"; payload: { items: { path: string; name: string }[]; base_profile_id: string } }
  | { command: "export_profile_to_file"; payload: { path: string; profile_id: string } }
  | { command: "export_settings_to_file"; payload: { path: string } }
  | { command: "import_settings_from_file"; payload: { path: string } }
  | { command: "reset_settings" }
  | { command: "install_generic_sendto"; payload: { kind: SendToKind } }
  | { command: "remove_generic_sendto"; payload: { kind: SendToKind } }
  | { command: "repair_generic_sendto"; payload: { kind: SendToKind } }
  | { command: "install_profile_sendto"; payload: { profile_id: string; action?: string } }
  | { command: "remove_profile_sendto"; payload: { profile_id: string } }
  | { command: "repair_profile_sendto"; payload: { profile_id: string; action?: string } }
  | { command: "list_sendto_shortcuts" };

function isStringArray(value: unknown): value is readonly string[] {
  return Array.isArray(value) && value.every((entry) => typeof entry === "string");
}

function isFolderVideos(value: unknown): value is FolderVideos {
  if (!isJsonObject(value)) return false;
  return isStringArray(value.folders) && isStringArray(value.videos) && typeof value.truncated === "boolean";
}

function isSettingsImport(value: unknown): value is SettingsImport {
  return isJsonObject(value) && (value.skipped === undefined
    || (Array.isArray(value.skipped) && value.skipped.every(entry => typeof entry === "string")));
}

function isMotionadeImport(value: unknown): value is MotionadeImport {
  return isJsonObject(value) && (value.source === "smoothie" || value.source === "blur" || value.source === "tuck")
    && typeof value.file === "string" && isJsonObject(value.settings) && isStringArray(value.changes);
}

function isSettingsCodeImport(value: unknown): value is SettingsCodeImport {
  return isJsonObject(value) && value.source === "code"
    && (value.task === "compression" || value.task === "upscale" || value.task === "motionade")
    && typeof value.file === "string" && isJsonObject(value.settings) && isStringArray(value.changes);
}

function isCodeProfile(value: unknown): value is CodeProfile {
  return isJsonObject(value) && typeof value.profile_id === "string" && typeof value.name === "string"
    && typeof value.added === "boolean" && isStringArray(value.changes)
    && (value.task === "compression" || value.task === "upscale" || value.task === "motionade");
}

function isFoundSettingsList(value: unknown): value is FoundSettingsList {
  return isJsonObject(value) && Array.isArray(value.found) && value.found.every((entry) =>
    isJsonObject(entry) && (entry.tool === "smoothie" || entry.tool === "blur")
    && typeof entry.name === "string" && typeof entry.where === "string" && typeof entry.file === "string"
    && typeof entry.path === "string" && isStringArray(entry.changes) && typeof entry.imported === "boolean");
}

function isAddedProfiles(value: unknown): value is AddedProfiles {
  return isJsonObject(value) && isStringArray(value.profile_ids);
}

function isLutLibraryPayload(value: unknown): value is LutLibraryPayload {
  return isJsonObject(value) && Array.isArray(value.luts) && value.luts.every(entry =>
    isJsonObject(entry) && typeof entry.path === "string" && typeof entry.name === "string");
}

function isLutPayload(value: unknown): value is LutPayload {
  return isJsonObject(value) && typeof value.path === "string" && typeof value.name === "string"
    && typeof value.size === "number" && Number.isInteger(value.size) && value.size >= 2 && value.size <= 65
    && typeof value.token === "string" && typeof value.table_url === "string"
    && /^http:\/\/127\.0\.0\.1:\d+\/[a-zA-Z0-9_-]+\//.test(value.table_url);
}

type Guard<T> = (value: unknown) => value is T;

function isJsonValue(value: unknown, seen = new WeakSet<object>()): value is JsonValue {
  if (
    value === null ||
    typeof value === "boolean" ||
    typeof value === "number" ||
    typeof value === "string"
  ) {
    return typeof value !== "number" || Number.isFinite(value);
  }
  if (typeof value !== "object") return false;
  if (seen.has(value)) return false;
  seen.add(value);
  if (Array.isArray(value)) return value.every((item) => isJsonValue(item, seen));
  if (Object.getPrototypeOf(value) !== Object.prototype && Object.getPrototypeOf(value) !== null)
    return false;
  return Object.values(value).every((item) => isJsonValue(item, seen));
}

export function isJsonObject(value: unknown): value is JsonObject {
  return (
    typeof value === "object" &&
    value !== null &&
    !Array.isArray(value) &&
    isJsonValue(value)
  );
}

function isJsonObjectArray(value: unknown): value is readonly JsonObject[] {
  return Array.isArray(value) && value.every(isJsonObject);
}

function isDataPayload(value: unknown): value is DataPayload {
  return isJsonObject(value) && isJsonObject(value.data);
}

// older backends send no plan warnings; when present they are plain sentences
function isPlanPreviewPayload(value: unknown): value is DataPayload {
  if (!isDataPayload(value)) return false;
  const warnings = value.data.warnings;
  return warnings === undefined || (Array.isArray(warnings) && warnings.every((warning) => typeof warning === "string"));
}

function isQueueState(value: unknown): value is QueueState {
  return (
    isJsonObject(value) &&
    Array.isArray(value.items) &&
    value.items.every(isJsonObject)
  );
}

function isQueuedIdsPayload(value: unknown): value is QueuedIdsPayload {
  return (
    isJsonObject(value) &&
    Array.isArray(value.item_ids) &&
    value.item_ids.every((id) => typeof id === "string")
  );
}

function isUrlPayload(value: unknown): value is UrlPayload {
  return (
    isJsonObject(value) &&
    typeof value.url === "string" &&
    (value.token === undefined || typeof value.token === "string")
  );
}

function isSourceTrackCheckPayload(value: unknown): value is SourceTrackCheckPayload {
  return (
    isJsonObject(value) &&
    Array.isArray(value.tracks) &&
    value.tracks.every((reason) => reason === null || reason === "in_mix" || reason === "silent")
  );
}

function isThumbnailPayload(value: unknown): value is ThumbnailPayload {
  return isJsonObject(value) && typeof value.thumbnail === "string";
}

function isSettings(value: unknown): value is Settings {
  return (
    isJsonObject(value) &&
    (value.profiles === undefined || isJsonObjectArray(value.profiles))
  );
}

function isDiagnosticsPayload(value: unknown): value is DiagnosticsPayload {
  return isJsonObject(value) && typeof value.text === "string";
}

function isOptionalString(value: unknown): value is string | undefined {
  return value === undefined || typeof value === "string";
}

function isUpdateCheck(value: unknown): value is UpdateCheck {
  return (
    isJsonObject(value) &&
    typeof value.available === "boolean" &&
    isOptionalString(value.version) &&
    isOptionalString(value.notes)
  );
}

function isDownloadProgress(value: unknown): value is DownloadProgress {
  return (
    isJsonObject(value) &&
    typeof value.downloading === "boolean" &&
    (value.done === undefined || typeof value.done === "boolean") &&
    (value.progress === undefined || typeof value.progress === "number") &&
    isOptionalString(value.error)
  );
}

function isEncoderPayload(value: unknown): value is EncoderPayload {
  return isJsonObject(value) && Array.isArray(value.available_encoders);
}

const TRASH_OUTCOMES = new Set(["moved", "no_trash", "missing", "failed"]);

function isTrashResult(value: unknown): value is TrashResult {
  return isJsonObject(value) && typeof value.path === "string" && typeof value.outcome === "string" && TRASH_OUTCOMES.has(value.outcome);
}

function isTenBitPayload(value: unknown): value is TenBitPayload {
  return isJsonObject(value) && typeof value.ten_bit === "boolean";
}

function isSavedEditsPayload(value: unknown): value is SavedEditsPayload {
  return isJsonObject(value) && (value.edits === null || isJsonObject(value.edits));
}

const SEND_TO_KINDS: readonly SendToKind[] = ["open", "compress", "upscale", "cut"];

function isSendToKind(value: unknown): value is SendToKind {
  return typeof value === "string" && (SEND_TO_KINDS as readonly string[]).includes(value);
}

function isSendToShortcut(value: JsonObject): value is SendToShortcut {
  return (
    typeof value.name === "string" &&
    typeof value.path === "string" &&
    typeof value.type === "string" &&
    typeof value.status === "string" &&
    (value.kind === undefined || isSendToKind(value.kind)) &&
    (value.profile_id === undefined || typeof value.profile_id === "string")
  );
}

function isSendToShortcuts(value: unknown): value is SendToShortcuts {
  return (
    isJsonObject(value) &&
    isJsonObjectArray(value.shortcuts) &&
    value.shortcuts.every(isSendToShortcut)
  );
}

function unavailable<T>(method: string): BackendResult<T> {
  return backendFailure(
    "BACKEND_METHOD_UNAVAILABLE",
    `Desktop backend method ${method} is not available in the Tauri shell yet`,
    { method },
  );
}

function normalizeBridgeError<T>(method: string, value: JsonObject): BackendResult<T> {
  const code = typeof value.code === "string" ? value.code : "BACKEND_REJECTED";
  const message =
    typeof value.error === "string" && value.error
      ? value.error
      : `Desktop backend method ${method} failed`;
  const details = isJsonObject(value.details) ? value.details : {};
  return backendFailure(code, message, details);
}

function stripSuccessFlag(value: JsonObject): JsonObject {
  const payload: Record<string, JsonValue> = {};
  for (const [key, item] of Object.entries(value)) {
    if (key !== "ok") payload[key] = item;
  }
  return payload;
}

function normalizeBridgeResult<T>(
  method: string,
  raw: unknown,
  guard: Guard<T>,
): BackendResult<T> {
  let payload = raw;
  if (isJsonObject(raw) && Object.hasOwn(raw, "ok")) {
    if (raw.ok === false) return normalizeBridgeError(method, raw);
    if (raw.ok !== true) {
      return backendFailure(
        "MALFORMED_BRIDGE_RESULT",
        `Desktop backend method ${method} returned an invalid result`,
        { method },
      );
    }
    payload = stripSuccessFlag(raw);
  }
  if (!guard(payload)) {
    return backendFailure(
      "MALFORMED_BRIDGE_RESULT",
      `Desktop backend method ${method} returned an invalid result`,
      { method },
    );
  }
  return { ok: true, value: payload };
}

class TauriTransport implements TauriBackendClient {
  readonly #invoke: TauriInvoke;
  readonly #listen: TauriListen;
  readonly #fatalListeners = new Set<(error: BackendError) => void>();

  constructor(invokeCommand: TauriInvoke, listenEvent: TauriListen) {
    this.#invoke = invokeCommand;
    this.#listen = listenEvent;
  }

  async #request<T>(
    method: string,
    command: TauriBackendCommand,
    guard: Guard<T>,
  ): Promise<BackendResult<T>> {
    try {
      const raw = await this.#invoke("backend_request", { command });
      return this.#finish(normalizeBridgeResult(method, raw, guard));
    } catch (error) {
      return this.#finish(
        isBackendError(error)
          ? { ok: false, error }
          : backendFailure(
              "TAURI_INVOKE_FAILED",
              errorMessage(error, `Desktop backend method ${method} failed`),
              { method },
            ),
      );
    }
  }

  #finish<T>(result: BackendResult<T>): BackendResult<T> {
    if (
      !result.ok &&
      (result.error.code === "BACKEND_EXITED" ||
        result.error.code === "MALFORMED_BACKEND_OUTPUT")
    ) {
      this.#fatalListeners.forEach((listener) => listener(result.error));
    }
    return result;
  }

  onFatal(listener: (error: BackendError) => void): () => void {
    this.#fatalListeners.add(listener);
    return () => this.#fatalListeners.delete(listener);
  }

  health(): Promise<BackendResult<JsonObject>> {
    return this.#request("health", { command: "health" }, isJsonObject);
  }

  exportFrame(request: FrameExportRequest): Promise<BackendResult<FrameExportResult>> {
    return this.#request(
      "exportFrame",
      { command: "export_frame", payload: { request } },
      isFrameExportResult,
    );
  }

  probeFile(path: string): Promise<BackendResult<DataPayload>> {
    return this.#request(
      "probeFile",
      { command: "probe_file", payload: { path } },
      isDataPayload,
    );
  }

  probeAudioFile(path: string): Promise<BackendResult<DataPayload>> {
    return this.#request(
      "probeAudioFile",
      { command: "probe_audio_file", payload: { path } },
      isDataPayload,
    );
  }

  getWaveform(path: string, track?: number): Promise<BackendResult<UrlPayload>> {
    return this.#request(
      "getWaveform",
      { command: "get_waveform", payload: track ? { path, track } : { path } },
      isUrlPayload,
    );
  }

  getTimelineFrames(path: string, start: number, step: number, count: number, mode: TimelineFrameMode, exact: boolean): Promise<BackendResult<TimelineFramesPayload>> {
    if (!Number.isFinite(start) || start < 0 || !Number.isFinite(step) || step <= 0
      || !Number.isInteger(count) || count < 1 || count > 32
      || (mode !== "center" && mode !== "whole") || typeof exact !== "boolean"
      || typeof path !== "string" || !path) {
      return Promise.resolve(backendFailure("INVALID_REQUEST", "Timeline picture parameters are invalid", { method: "getTimelineFrames" }));
    }
    return this.#request(
      "getTimelineFrames",
      { command: "get_timeline_frames", payload: { path, start, step, count, mode, exact } },
      isTimelineFramesPayload,
    );
  }

  getThumbnail(path: string): Promise<BackendResult<ThumbnailPayload>> {
    return this.#request(
      "getThumbnail",
      { command: "get_thumbnail", payload: { path } },
      isThumbnailPayload,
    );
  }

  checkSourceTracks(path: string): Promise<BackendResult<SourceTrackCheckPayload>> {
    return this.#request(
      "checkSourceTracks",
      { command: "check_source_tracks", payload: { path } },
      isSourceTrackCheckPayload,
    );
  }

  listLuts(): Promise<BackendResult<LutLibraryPayload>> {
    return this.#request("listLuts", {command:"list_luts"}, isLutLibraryPayload);
  }

  clearLutHistory(): Promise<BackendResult<LutHistoryClearedPayload>> {
    return this.#request("clearLutHistory", {command:"clear_lut_history"},
      (value: unknown): value is LutHistoryClearedPayload => isJsonObject(value) && value.cleared === true);
  }

  loadLut(path: string): Promise<BackendResult<LutPayload>> {
    return this.#request("loadLut", {command: "load_lut", payload: {path}}, isLutPayload);
  }

  async pickLutFile(): Promise<BackendResult<PathSelection>> {
    try {
      const path = await this.#invoke("pick_lut_file", {});
      if (typeof path !== "string") return backendFailure("INVALID_RESPONSE", "Could not read the selected LUT file.");
      return {ok: true, value: {path}};
    } catch (error) {
      if (isBackendError(error)) return {ok:false, error};
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not select a LUT file."));
    }
  }

  getMediaUrl(path: string, track?: number): Promise<BackendResult<UrlPayload>> {
    return this.#request(
      "getMediaUrl",
      { command: "get_media_url", payload: { path, ...(track === undefined ? {} : { track }) } },
      isUrlPayload,
    );
  }

  releaseMediaToken(token: string): Promise<BackendResult<EmptyPayload>> {
    return this.#request(
      "releaseMediaToken",
      { command: "release_media_token", payload: { token } },
      isJsonObject,
    );
  }

  loadSavedEdits(path: string): Promise<BackendResult<SavedEditsPayload>> {
    return this.#request("loadSavedEdits", { command: "load_saved_edits", payload: { path } }, isSavedEditsPayload);
  }

  saveEdits(path: string, edits: JsonObject | null): Promise<BackendResult<EmptyPayload>> {
    return this.#request("saveEdits", { command: "save_edits", payload: { path, edits } }, isJsonObject);
  }

  clearSavedEdits(path: string): Promise<BackendResult<EmptyPayload>> {
    return this.#request("clearSavedEdits", { command: "clear_saved_edits", payload: { path } }, isJsonObject);
  }

  analyzeCut(path: string, workId: string, background = false, again = false): Promise<BackendResult<CutAnalysisPayload>> {
    return this.#request(
      "analyzeCut",
      {
        command: "analyze_cut",
        payload: { path, work_id: workId, ...(background ? { background: true as const } : {}), ...(again ? { again: true as const } : {}) },
      },
      isCutAnalysisPayload,
    );
  }

  getCutAnalysis(path: string, keyframes?: KeyframeCursor): Promise<BackendResult<CutAnalysisPayload>> {
    const payload = keyframes
      ? { path, keyframes_revision: keyframes.revision, keyframes_from: keyframes.from }
      : { path };
    return this.#request(
      "getCutAnalysis",
      { command: "get_cut_analysis", payload },
      isCutAnalysisPayload,
    );
  }

  cancelCutWork(workId: string): Promise<BackendResult<CutCancellation>> {
    return this.#request(
      "cancelCutWork",
      { command: "cancel_cut_work", payload: { work_id: workId } },
      isCutCancellation,
    );
  }

  joinVideos(paths: readonly string[], workId: string): Promise<BackendResult<JoinStatus>> {
    return this.#request(
      "joinVideos",
      { command: "join_videos", payload: { paths: [...paths], work_id: workId } },
      isJoinStatus,
    );
  }

  getJoin(workId: string): Promise<BackendResult<JoinStatus>> {
    return this.#request("getJoin", { command: "get_join", payload: { work_id: workId } }, isJoinStatus);
  }

  cancelJoin(workId: string): Promise<BackendResult<JoinCancellation>> {
    return this.#request(
      "cancelJoin",
      { command: "cancel_join", payload: { work_id: workId } },
      isJoinCancellation,
    );
  }

  createPlan(request: CutPlanRequest): Promise<BackendResult<CutPlanPayload>>;
  createPlan(request: PlanRequest): Promise<BackendResult<DataPayload>>;
  createPlan(request: PlanRequest): Promise<BackendResult<DataPayload>> {
    return this.#request(
      "createPlan",
      { command: "create_plan", payload: { request } },
      request.operation === "cut" ? isCutPlanPayload : isPlanPreviewPayload,
    );
  }

  estimateSize(request: PlanRequest): Promise<BackendResult<SizeEstimatePayload>> {
    return this.#request(
      "estimateSize",
      { command: "estimate_size", payload: { request } },
      isSizeEstimatePayload,
    );
  }

  cancelSizeEstimate(): Promise<BackendResult<SizeEstimateCancellation>> {
    return this.#request(
      "cancelSizeEstimate",
      { command: "cancel_size_estimate" },
      isSizeEstimateCancellation,
    );
  }

  compilePreviewMix(request: PlanRequest): Promise<BackendResult<PreviewMixPayload>> {
    return this.#request(
      "compilePreviewMix",
      { command: "compile_preview_mix", payload: { request } },
      isPreviewMixPayload,
    );
  }

  makeGifPreview(request: GifRequest): Promise<BackendResult<GifPreviewPayload>> {
    return this.#request(
      "makeGifPreview",
      { command: "make_gif_preview", payload: { request } },
      isGifPreviewPayload,
    );
  }

  cancelGifPreview(): Promise<BackendResult<GifPreviewCancellation>> {
    return this.#request(
      "cancelGifPreview",
      { command: "cancel_gif_preview" },
      isGifPreviewCancellation,
    );
  }

  makeComparePreview(request: ComparePreviewRequest): Promise<BackendResult<ComparePreviewPayload>> {
    return this.#request(
      "makeComparePreview",
      { command: "make_compare_preview", payload: { request } },
      isComparePreviewPayload,
    );
  }

  comparePreviewProgress(): Promise<BackendResult<ComparePreviewProgress>> {
    return this.#request(
      "comparePreviewProgress",
      { command: "compare_preview_progress" },
      isComparePreviewProgress,
    );
  }

  stopComparePreview(): Promise<BackendResult<ComparePreviewCancellation>> {
    return this.#request(
      "stopComparePreview",
      { command: "stop_compare_preview" },
      isComparePreviewCancellation,
    );
  }

  cancelComparePreview(): Promise<BackendResult<ComparePreviewCancellation>> {
    return this.#request(
      "cancelComparePreview",
      { command: "cancel_compare_preview" },
      isComparePreviewCancellation,
    );
  }

  enqueueGif(request: GifRequest): Promise<BackendResult<JsonObject>> {
    return this.#request(
      "enqueueGif",
      { command: "enqueue_gif", payload: { request } },
      (value): value is JsonObject => isJsonObject(value) && typeof value.item_id === "string" && value.item_id.length > 0,
    );
  }

  enqueueWithOptions(request: PlanRequest): Promise<BackendResult<JsonObject>> {
    return this.#request(
      "enqueueWithOptions",
      { command: "enqueue_with_options", payload: { request } },
      request.operation === "cut"
        ? (value): value is JsonObject => isJsonObject(value) && typeof value.item_id === "string" && value.item_id.length > 0
        : isJsonObject,
    );
  }

  enqueueBatch(requests: readonly PlanRequest[]): Promise<BackendResult<JsonObject>> {
    return this.#request(
      "enqueueBatch",
      { command: "enqueue_batch", payload: { requests } },
      isJsonObject,
    );
  }

  getQueueState(): Promise<BackendResult<QueueState>> {
    return this.#request("getQueueState", { command: "get_queue_state" }, isQueueState);
  }

  cancelItem(itemId: string): Promise<BackendResult<EmptyPayload>> {
    return this.#request(
      "cancelItem",
      { command: "cancel_item", payload: { item_id: itemId } },
      isJsonObject,
    );
  }

  removeItem(itemId: string): Promise<BackendResult<EmptyPayload>> {
    return this.#request(
      "removeItem",
      { command: "remove_item", payload: { item_id: itemId } },
      isJsonObject,
    );
  }

  cancelAllItems(): Promise<BackendResult<EmptyPayload>> {
    return this.#request("cancelAllItems", { command: "cancel_all_items" }, isJsonObject);
  }

  clearCompleted(): Promise<BackendResult<EmptyPayload>> {
    return this.#request("clearCompleted", { command: "clear_completed" }, isJsonObject);
  }

  clearFinished(): Promise<BackendResult<EmptyPayload>> {
    return this.#request("clearFinished", { command: "clear_finished" }, isJsonObject);
  }

  retryAllItems(): Promise<BackendResult<QueuedIdsPayload>> {
    return this.#request("retryAllItems", { command: "retry_all_items" }, isQueuedIdsPayload);
  }

  resumeExports(): Promise<BackendResult<QueuedIdsPayload>> {
    return this.#request("resumeExports", { command: "resume_exports" }, isQueuedIdsPayload);
  }

  moveItem(itemId: string, newIndex: number): Promise<BackendResult<EmptyPayload>> {
    return this.#request(
      "moveItem",
      { command: "move_item", payload: { item_id: itemId, new_index: newIndex } },
      isJsonObject,
    );
  }

  retryItem(itemId: string): Promise<BackendResult<EmptyPayload>> {
    return this.#request(
      "retryItem",
      { command: "retry_item", payload: { item_id: itemId } },
      isJsonObject,
    );
  }

  stopAfterCurrent(): Promise<BackendResult<EmptyPayload>> {
    return this.#request("stopAfterCurrent", { command: "stop_after_current" }, isJsonObject);
  }

  pauseExports(): Promise<BackendResult<EmptyPayload>> {
    return this.#request("pauseExports", { command: "pause_exports" }, isJsonObject);
  }

  continueExports(): Promise<BackendResult<EmptyPayload>> {
    return this.#request("continueExports", { command: "continue_exports" }, isJsonObject);
  }

  getDiagnostics(context?: DiagnosticsContext): Promise<BackendResult<DiagnosticsPayload>> {
    return this.#request(
      "getDiagnostics",
      context !== undefined
        ? { command: "get_diagnostics", payload: { context } }
        : { command: "get_diagnostics" },
      isDiagnosticsPayload,
    );
  }

  async copyText(text: string): Promise<BackendResult<EmptyPayload>> {
    try {
      await this.#invoke("copy_text", { text });
      return { ok: true, value: {} };
    } catch (error) {
      return this.#finish(isBackendError(error) ? { ok: false, error } : backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not copy text"), { method: "copyText" }));
    }
  }

  async openLogsFolder(): Promise<BackendResult<EmptyPayload>> {
    try {
      await this.#invoke("open_logs_folder", {});
      return { ok: true, value: {} };
    } catch (error) {
      return this.#finish(isBackendError(error) ? { ok: false, error } : backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not open logs folder"), { method: "openLogsFolder" }));
    }
  }

  async openConfigFolder(): Promise<BackendResult<EmptyPayload>> {
    try {
      await this.#invoke("open_config_folder", {});
      return { ok: true, value: {} };
    } catch (error) {
      return this.#finish(isBackendError(error) ? { ok: false, error } : backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not open config folder"), { method: "openConfigFolder" }));
    }
  }

  getSettings(): Promise<BackendResult<Settings>> {
    return this.#request("getSettings", { command: "get_settings" }, isSettings);
  }

  saveSettings(settings: SettingsPatch): Promise<BackendResult<EmptyPayload>> {
    return this.#request(
      "saveSettings",
      { command: "save_settings", payload: { settings } },
      isJsonObject,
    );
  }

  refreshEncoders(): Promise<BackendResult<EncoderPayload>> {
    return this.#request("refreshEncoders", { command: "refresh_encoders" }, isEncoderPayload);
  }

  checkTenBit(encoder: string): Promise<BackendResult<TenBitPayload>> {
    return this.#request("checkTenBit", { command: "check_ten_bit", payload: { encoder } }, isTenBitPayload);
  }

  getProfilesJson(): Promise<BackendResult<readonly Profile[]>> {
    return this.#request("getProfilesJson", { command: "get_profiles_json" }, isJsonObjectArray);
  }

  createProfile(profile: ProfileInput): Promise<BackendResult<JsonObject>> {
    return this.#request(
      "createProfile",
      { command: "create_profile", payload: { profile } },
      isJsonObject,
    );
  }

  updateProfile(profileId: string, profile: ProfileInput): Promise<BackendResult<JsonObject>> {
    return this.#request(
      "updateProfile",
      { command: "update_profile", payload: { profile_id: profileId, profile } },
      isJsonObject,
    );
  }

  deleteProfile(profileId: string): Promise<BackendResult<EmptyPayload>> {
    return this.#request(
      "deleteProfile",
      { command: "delete_profile", payload: { profile_id: profileId } },
      isJsonObject,
    );
  }

  duplicateProfile(profileId: string): Promise<BackendResult<JsonObject>> {
    return this.#request(
      "duplicateProfile",
      { command: "duplicate_profile", payload: { profile_id: profileId } },
      isJsonObject,
    );
  }

  importProfilesFromFile(path: string): Promise<BackendResult<JsonObject>> {
    return this.#request(
      "importProfilesFromFile",
      { command: "import_profiles_from_file", payload: { path } },
      isJsonObject,
    );
  }

  importMotionadeSettings(path: string): Promise<BackendResult<MotionadeImport>> {
    return this.#request(
      "importMotionadeSettings",
      { command: "import_motionade_settings", payload: { path } },
      isMotionadeImport,
    );
  }

  settingsCode(task: CodeTask, settings: JsonObject, name: string): Promise<BackendResult<{ code: string }>> {
    return this.#request(
      "settingsCode",
      { command: "settings_code", payload: { task, settings, name } },
      (value): value is { code: string } => isJsonObject(value) && typeof value.code === "string",
    );
  }

  profileSettingsCode(profileId: string): Promise<BackendResult<{ code: string }>> {
    return this.#request(
      "profileSettingsCode",
      { command: "profile_settings_code", payload: { profile_id: profileId } },
      (value): value is { code: string } => isJsonObject(value) && typeof value.code === "string",
    );
  }

  importSettingsCode(text: string): Promise<BackendResult<SettingsCodeImport>> {
    return this.#request(
      "importSettingsCode",
      { command: "import_settings_code", payload: { text } },
      isSettingsCodeImport,
    );
  }

  addSettingsCode(text: string, baseProfileId: string): Promise<BackendResult<CodeProfile>> {
    return this.#request(
      "addSettingsCode",
      { command: "add_settings_code", payload: { text, base_profile_id: baseProfileId } },
      isCodeProfile,
    );
  }

  findMotionadeSettings(): Promise<BackendResult<FoundSettingsList>> {
    return this.#request(
      "findMotionadeSettings",
      { command: "find_motionade_settings" },
      isFoundSettingsList,
    );
  }

  addMotionadeProfiles(items: readonly { path: string; name: string }[], baseProfileId: string): Promise<BackendResult<AddedProfiles>> {
    return this.#request(
      "addMotionadeProfiles",
      {
        command: "add_motionade_profiles",
        payload: { items: items.map(({ path, name }) => ({ path, name })), base_profile_id: baseProfileId },
      },
      isAddedProfiles,
    );
  }

  exportProfileToFile(path: string, profileId: string): Promise<BackendResult<EmptyPayload>> {
    return this.#request(
      "exportProfileToFile",
      { command: "export_profile_to_file", payload: { path, profile_id: profileId } },
      isJsonObject,
    );
  }

  exportSettingsToFile(path: string): Promise<BackendResult<EmptyPayload>> {
    return this.#request(
      "exportSettingsToFile",
      { command: "export_settings_to_file", payload: { path } },
      isJsonObject,
    );
  }

  importSettingsFromFile(path: string): Promise<BackendResult<SettingsImport>> {
    return this.#request(
      "importSettingsFromFile",
      { command: "import_settings_from_file", payload: { path } },
      isSettingsImport,
    );
  }

  resetSettings(): Promise<BackendResult<EmptyPayload>> {
    return this.#request("resetSettings", { command: "reset_settings" }, isJsonObject);
  }

  async checkForUpdates(): Promise<BackendResult<UpdateCheck>> {
    try {
      const result = await this.#invoke("check_for_updates", {});
      if (!isUpdateCheck(result)) {
        return backendFailure("MALFORMED_BRIDGE_RESULT", "The update check returned an invalid result", { method: "checkForUpdates" });
      }
      return { ok: true, value: result };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not check for updates"), { method: "checkForUpdates" });
    }
  }

  async downloadUpdate(): Promise<BackendResult<JsonObject>> {
    try {
      await this.#invoke("download_update", {});
      return { ok: true, value: {} };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not download update"), { method: "downloadUpdate" });
    }
  }

  async getDownloadProgress(): Promise<BackendResult<DownloadProgress>> {
    try {
      const result = await this.#invoke("get_download_progress", {});
      if (!isDownloadProgress(result)) {
        return backendFailure("MALFORMED_BRIDGE_RESULT", "The update download returned an invalid progress report", { method: "getDownloadProgress" });
      }
      return { ok: true, value: result };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not get download progress"), { method: "getDownloadProgress" });
    }
  }

  async installUpdate(): Promise<BackendResult<EmptyPayload>> {
    try {
      await this.#invoke("install_update", {});
      return { ok: true, value: {} };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not install update"), { method: "installUpdate" });
    }
  }

  async copyFile(path: string): Promise<BackendResult<EmptyPayload>> {
    try {
      await this.#invoke("copy_file_to_clipboard", { path });
      return { ok: true, value: {} };
    } catch (error) {
      return this.#finish(isBackendError(error) ? { ok: false, error } : backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not copy file. Try again."), { method: "copyFile" }));
    }
  }

  async copyFiles(paths: readonly string[]): Promise<BackendResult<EmptyPayload>> {
    try {
      await this.#invoke("copy_files_to_clipboard", { paths: [...paths] });
      return { ok: true, value: {} };
    } catch (error) {
      return this.#finish(isBackendError(error) ? { ok: false, error } : backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not copy the files. Try again."), { method: "copyFiles" }));
    }
  }

  async moveVideosToTrash(paths: readonly string[]): Promise<BackendResult<readonly TrashResult[]>> {
    try {
      const results = await this.#invoke("move_videos_to_trash", { paths: [...paths] });
      if (!Array.isArray(results) || !results.every(isTrashResult)) {
        return backendFailure("INVALID_RESPONSE", "Couldn't tell which videos moved. Check the Trash.", { method: "moveVideosToTrash" });
      }
      return { ok: true, value: results };
    } catch (error) {
      return this.#finish(isBackendError(error) ? { ok: false, error } : backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Couldn't move the videos. Try again."), { method: "moveVideosToTrash" }));
    }
  }

  async renameVideo(path: string, name: string): Promise<BackendResult<RenamedVideo>> {
    try {
      const renamed = await this.#invoke("rename_video", { path, name });
      if (typeof renamed !== "string" || !renamed) {
        return backendFailure("INVALID_RESPONSE", "Couldn't tell whether the video was renamed.", { method: "renameVideo" });
      }
      return { ok: true, value: { path: renamed } };
    } catch (error) {
      return this.#finish(isBackendError(error) ? { ok: false, error } : backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Couldn't rename the video. Try again."), { method: "renameVideo" }));
    }
  }

  async openOutputFolder(path: string): Promise<BackendResult<EmptyPayload>> {
    try {
      await this.#invoke("open_output_folder", { path });
      return { ok: true, value: {} };
    } catch (error) {
      return this.#finish(isBackendError(error) ? { ok: false, error } : backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not show the file in its folder"), { method: "openOutputFolder" }));
    }
  }

  async openExportFile(itemId: string): Promise<BackendResult<EmptyPayload>> {
    try {
      await this.#invoke("open_export_file", { itemId });
      return { ok: true, value: {} };
    } catch (error) {
      return this.#finish(isBackendError(error) ? { ok: false, error } : backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not open the export"), { method: "openExportFile" }));
    }
  }

  async startExportDrag(itemId: string): Promise<BackendResult<{ started: boolean }>> {
    try {
      const started = await this.#invoke("start_export_drag", { itemId });
      if (typeof started !== "boolean") {
        return this.#finish(backendFailure("MALFORMED_BACKEND_OUTPUT", "Could not drag the export", { method: "startExportDrag" }));
      }
      return { ok: true, value: { started } };
    } catch (error) {
      return this.#finish(isBackendError(error) ? { ok: false, error } : backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not drag the export"), { method: "startExportDrag" }));
    }
  }

  async startExportsDrag(itemIds: readonly string[]): Promise<BackendResult<{ started: boolean }>> {
    try {
      const started = await this.#invoke("start_exports_drag", { itemIds: [...itemIds] });
      if (typeof started !== "boolean") {
        return this.#finish(backendFailure("MALFORMED_BACKEND_OUTPUT", "Could not drag the exports", { method: "startExportsDrag" }));
      }
      return { ok: true, value: { started } };
    } catch (error) {
      return this.#finish(isBackendError(error) ? { ok: false, error } : backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not drag the exports"), { method: "startExportsDrag" }));
    }
  }

  async openLocalDocument(document: "license" | "third_party_notices"): Promise<BackendResult<EmptyPayload>> {
    try {
      await this.#invoke("open_local_document", { document });
      return { ok: true, value: {} };
    } catch (error) {
      return this.#finish(isBackendError(error) ? { ok: false, error } : backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not open the document"), { method: "openLocalDocument" }));
    }
  }

  installGenericSendto(kind: SendToKind): Promise<BackendResult<EmptyPayload>> {
    return this.#request(
      "installGenericSendto",
      { command: "install_generic_sendto", payload: { kind } },
      isJsonObject,
    );
  }

  removeGenericSendto(kind: SendToKind): Promise<BackendResult<EmptyPayload>> {
    return this.#request(
      "removeGenericSendto",
      { command: "remove_generic_sendto", payload: { kind } },
      isJsonObject,
    );
  }

  repairGenericSendto(kind: SendToKind): Promise<BackendResult<EmptyPayload>> {
    return this.#request(
      "repairGenericSendto",
      { command: "repair_generic_sendto", payload: { kind } },
      isJsonObject,
    );
  }

  installProfileSendto(profileId: string, action?: string): Promise<BackendResult<EmptyPayload>> {
    const payload: { profile_id: string; action?: string } = { profile_id: profileId };
    if (action !== undefined) payload.action = action;
    return this.#request(
      "installProfileSendto",
      { command: "install_profile_sendto", payload },
      isJsonObject,
    );
  }

  removeProfileSendto(profileId: string): Promise<BackendResult<EmptyPayload>> {
    return this.#request(
      "removeProfileSendto",
      { command: "remove_profile_sendto", payload: { profile_id: profileId } },
      isJsonObject,
    );
  }

  repairProfileSendto(profileId: string, action?: string): Promise<BackendResult<EmptyPayload>> {
    const payload: { profile_id: string; action?: string } = { profile_id: profileId };
    if (action !== undefined) payload.action = action;
    return this.#request(
      "repairProfileSendto",
      { command: "repair_profile_sendto", payload },
      isJsonObject,
    );
  }

  listSendtoShortcuts(): Promise<BackendResult<SendToShortcuts>> {
    return this.#request(
      "listSendtoShortcuts",
      { command: "list_sendto_shortcuts" },
      isSendToShortcuts,
    );
  }

  getIpcFiles(): Promise<BackendResult<readonly string[]>> {
    return Promise.resolve(unavailable("getIpcFiles"));
  }

  getIpcMetadata(): Promise<BackendResult<JsonObject>> {
    return Promise.resolve(unavailable("getIpcMetadata"));
  }

  async closeWindow(): Promise<BackendResult<EmptyPayload>> {
    try {
      await this.#invoke("close_window", {});
      return { ok: true, value: {} };
    } catch (error) {
      return this.#finish(isBackendError(error) ? { ok: false, error } : backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not close window"), { method: "closeWindow" }));
    }
  }

  async pickFiles(): Promise<BackendResult<FileSelection>> {
    try {
      const files = (await this.#invoke("pick_video_files", {})) as string[];
      return { ok: true, value: { files } };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not pick files"), { method: "pickFiles" });
    }
  }

  async readClipboardFiles(): Promise<BackendResult<FileSelection>> {
    try {
      const files: unknown = await this.#invoke("read_clipboard_files", {});
      if (!Array.isArray(files) || !files.every((file) => typeof file === "string")) {
        return backendFailure("TAURI_INVOKE_FAILED", "Could not read the clipboard. Try again.", { method: "readClipboardFiles" });
      }
      return { ok: true, value: { files } };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not read the clipboard. Try again."), { method: "readClipboardFiles" });
    }
  }

  async readClipboardCode(): Promise<BackendResult<{ code: string | null }>> {
    try {
      const code: unknown = await this.#invoke("read_clipboard_code", {});
      if (code !== null && typeof code !== "string") {
        return backendFailure("TAURI_INVOKE_FAILED", "Could not read the clipboard. Try again.", { method: "readClipboardCode" });
      }
      return { ok: true, value: { code } };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not read the clipboard. Try again."), { method: "readClipboardCode" });
    }
  }

  async pickAudioFiles(): Promise<BackendResult<FileSelection>> {
    try {
      const files = (await this.#invoke("pick_audio_files", {})) as string[];
      return { ok: true, value: { files } };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not pick audio files"), { method: "pickAudioFiles" });
    }
  }

  async pickFolder(): Promise<BackendResult<PathSelection>> {
    try {
      const path = (await this.#invoke("pick_folder", {})) as string | null;
      return { ok: true, value: { path: path ?? "" } };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not pick folder"), { method: "pickFolder" });
    }
  }

  async listFolderVideos(paths: readonly string[]): Promise<BackendResult<FolderVideos>> {
    try {
      const value: unknown = await this.#invoke("list_folder_videos", { paths: [...paths] });
      if (!isFolderVideos(value)) {
        return backendFailure("TAURI_INVOKE_FAILED", "Could not read the folder. Try again.", { method: "listFolderVideos" });
      }
      return { ok: true, value };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not read the folder. Try again."), { method: "listFolderVideos" });
    }
  }

  async pickFfmpegFile(): Promise<BackendResult<PathSelection>> {
    try {
      const path = (await this.#invoke("pick_ffmpeg_file", {})) as string | null;
      return { ok: true, value: { path: path ?? "" } };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not pick FFmpeg file"), { method: "pickFfmpegFile" });
    }
  }

  async pickFfprobeFile(): Promise<BackendResult<PathSelection>> {
    try {
      const path = (await this.#invoke("pick_ffprobe_file", {})) as string | null;
      return { ok: true, value: { path: path ?? "" } };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not pick FFprobe file"), { method: "pickFfprobeFile" });
    }
  }

  async pickImportFile(kind?: "profiles" | "motionade" | "profile-settings"): Promise<BackendResult<PathSelection>> {
    try {
      const path = (await this.#invoke("pick_import_file", kind ? { kind } : {})) as string | null;
      return { ok: true, value: { path: path ?? "" } };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not pick import file"), { method: "pickImportFile" });
    }
  }

  async setInterfaceSize(size: InterfaceSize): Promise<BackendResult<EmptyPayload>> {
    try {
      await this.#invoke("set_interface_size", { size });
      return { ok: true, value: {} };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not change the interface size"), { method: "setInterfaceSize" });
    }
  }

  async hardwarePlayback(): Promise<BackendResult<HardwarePlayback>> {
    return this.#hardwarePlaybackCall("hardware_playback", {}, "hardwarePlayback", "Could not read the Hardware playback choice");
  }

  async setHardwarePlayback(on: boolean): Promise<BackendResult<HardwarePlayback>> {
    return this.#hardwarePlaybackCall("set_hardware_playback", { on }, "setHardwarePlayback", "Could not save the Hardware playback choice");
  }

  async #hardwarePlaybackCall(
    command: string,
    args: Record<string, unknown>,
    method: string,
    fallback: string,
  ): Promise<BackendResult<HardwarePlayback>> {
    try {
      const value = (await this.#invoke(command, args)) as Partial<HardwarePlayback> | null;
      if (typeof value?.on !== "boolean" || typeof value.running !== "boolean") {
        return backendFailure("INVALID_RESPONSE", "The shell sent a Hardware playback choice Tuck could not read.", { method });
      }
      return { ok: true, value: { on: value.on, running: value.running } };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, fallback), { method });
    }
  }

  async restartTuck(): Promise<BackendResult<EmptyPayload>> {
    try {
      await this.#invoke("restart_tuck", {});
      return { ok: true, value: {} };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not restart Tuck"), { method: "restartTuck" });
    }
  }

  async notifyWhenUnfocused(title: string, body: string, exportId?: string): Promise<BackendResult<NotificationResult>> {
    try {
      const args = exportId ? { title, body, exportId } : { title, body };
      const shown = (await this.#invoke("notify_when_unfocused", args)) === true;
      return { ok: true, value: { shown } };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not show the notification"), { method: "notifyWhenUnfocused" });
    }
  }

  async copyFrame(request: FrameCopyRequest): Promise<BackendResult<FrameCopyResult>> {
    try {
      const warnings = await this.#invoke("copy_frame", { request });
      if (!Array.isArray(warnings) || !warnings.every((warning) => typeof warning === "string")) {
        return backendFailure("INVALID_RESPONSE", "Copy frame answered in a shape Tuck doesn't know.", { method: "copyFrame" });
      }
      return { ok: true, value: { warnings } };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not copy the frame"), { method: "copyFrame" });
    }
  }

  onNotificationAction(listener: (action: NotificationAction) => void): () => void {
    let stop: (() => void) | null = null;
    let stopped = false;
    void this.#listen(NOTIFICATION_ACTION_EVENT, (payload) => {
      const action = notificationAction(payload);
      if (action && !stopped) listener(action);
    }).then((unlisten) => {
      if (stopped) unlisten();
      else stop = unlisten;
    }, () => undefined);
    return () => {
      stopped = true;
      stop?.();
    };
  }

  async setTaskbarProgress(state: TaskbarProgressState, progress: number | null, flash: boolean): Promise<BackendResult<EmptyPayload>> {
    try {
      await this.#invoke("set_taskbar_progress", { state, progress, flash });
      return { ok: true, value: {} };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not update the taskbar progress"), { method: "setTaskbarProgress" });
    }
  }

  async pickSaveFile(defaultName?: string, format?: "json" | "png"): Promise<BackendResult<PathSelection>> {
    try {
      const path = await this.#invoke("pick_save_file", {
        defaultName: defaultName ?? "profiles.json",
        ...(format ? { format } : {}),
      });
      if (path !== null && typeof path !== "string") {
        return backendFailure(
          "MALFORMED_BACKEND_OUTPUT",
          "Could not read the selected save path",
          { method: "pickSaveFile" },
        );
      }
      return { ok: true, value: { path: path ?? "" } };
    } catch (error) {
      if (isBackendError(error)) return { ok: false, error };
      return backendFailure("TAURI_INVOKE_FAILED", errorMessage(error, "Could not pick save file"), { method: "pickSaveFile" });
    }
  }
}

export function createTauriBackendClient(
  invokeCommand: TauriInvoke,
  // tests that never hear from the shell need no listener
  listenEvent: TauriListen = async () => () => undefined,
): TauriBackendClient {
  return new TauriTransport(invokeCommand, listenEvent);
}

export function hasTauriInvoke(host: unknown): boolean {
  if (typeof host !== "object" || host === null) return false;
  const internals = Reflect.get(host, "__TAURI_INTERNALS__");
  return (
    typeof internals === "object" &&
    internals !== null &&
    typeof Reflect.get(internals, "invoke") === "function"
  );
}

export function createTauriBackendClientFromWindow(host: unknown): TauriBackendClient | undefined {
  return hasTauriInvoke(host)
    ? createTauriBackendClient(
      (command, arguments_) => invoke(command, arguments_),
      (event, handler) => listen<unknown>(event, (message) => handler(message.payload)),
    )
    : undefined;
}
