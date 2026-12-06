import type { CutPlanPayload, CutPlanRequest, KeyframeCursor } from "./cutting-types.ts";
import type { GifRequest } from "./gif-types.ts";
import type { ComparePreviewRequest } from "./compare-types.ts";
import type {
  BackendCall,
  BackendClient,
  BackendResult,
  FrameExportRequest,
  DiagnosticsContext,
  DataPayload,
  HardwarePlayback,
  InterfaceSize,
  CodeTask,
  JsonObject,
  TaskbarProgressState,
  PlanRequest,
  ProfileInput,
  SendToKind,
  SettingsPatch,
} from "./types.ts";

type MethodResult<K extends keyof BackendClient> = Awaited<
  ReturnType<NonNullable<BackendClient[K]>>
>;

export type FakeBackendResponses = {
  readonly [K in keyof BackendClient]?: MethodResult<K>;
};

export interface FakeBackend {
  readonly calls: BackendCall[];
  readonly client: BackendClient;
}

function success<T>(value: T): BackendResult<T> {
  return { ok: true, value };
}

function notConfigured(message: string): BackendResult<never> {
  return { ok: false, error: { code: "NOT_CONFIGURED", message, details: {} } };
}

class DeterministicFakeBackend implements BackendClient {
  readonly calls: BackendCall[] = [];
  readonly #responses: FakeBackendResponses;

  constructor(responses: FakeBackendResponses) {
    this.#responses = responses;
  }

  exportFrame(request: FrameExportRequest) {
    return this.#record("exportFrame",[request],this.#responses.exportFrame ?? notConfigured("Frame export is not configured"));
  }

  #record<K extends keyof BackendClient>(
    method: K,
    args: readonly unknown[],
    result: MethodResult<K>,
  ): Promise<MethodResult<K>> {
    this.calls.push({ method, args });
    return Promise.resolve(result);
  }

  probeFile(path: string) {
    return this.#record(
      "probeFile",
      [path],
      this.#responses.probeFile ?? success({ data: {} }),
    );
  }

  probeAudioFile(path: string) {
    return this.#record(
      "probeAudioFile",
      [path],
      this.#responses.probeAudioFile ?? success({ data: {} }),
    );
  }

  getWaveform(path: string, track?: number) {
    return this.#record(
      "getWaveform",
      track ? [path, track] : [path],
      this.#responses.getWaveform ?? success({ url: "" }),
    );
  }

  checkSourceTracks(path: string) {
    return this.#record(
      "checkSourceTracks",
      [path],
      this.#responses.checkSourceTracks ?? success({ tracks: [] }),
    );
  }

  getTimelineFrames(path: string, start: number, step: number, count: number, mode: "center" | "whole", exact: boolean) {
    return this.#record("getTimelineFrames", [path, start, step, count, mode, exact],
      this.#responses.getTimelineFrames ?? notConfigured("Timeline pictures are not configured"));
  }

  openLocalDocument(document: "license" | "third_party_notices") {
    return this.#record("openLocalDocument", [document],
      this.#responses.openLocalDocument ?? success({}));
  }

  getThumbnail(path: string) {
    return this.#record(
      "getThumbnail",
      [path],
      this.#responses.getThumbnail ?? success({ thumbnail: "" }),
    );
  }

  listLuts() {
    return this.#record("listLuts", [], this.#responses.listLuts ?? success({luts:[]}));
  }

  clearLutHistory() {
    return this.#record("clearLutHistory", [], this.#responses.clearLutHistory ?? success({cleared:true as const}));
  }

  loadLut(path: string) {
    return this.#record("loadLut", [path], this.#responses.loadLut ?? success({path, name:"LUT", size:2, table_url:"http://127.0.0.1:1/token/table", token:"token"}));
  }

  pickLutFile() {
    return this.#record("pickLutFile", [], this.#responses.pickLutFile ?? success({path:""}));
  }

  getMediaUrl(path: string, track?: number) {
    return this.#record(
      "getMediaUrl",
      track === undefined ? [path] : [path, track],
      this.#responses.getMediaUrl ?? success({ url: "" }),
    );
  }

  releaseMediaToken(token: string) {
    return this.#record(
      "releaseMediaToken",
      [token],
      this.#responses.releaseMediaToken ?? success({}),
    );
  }

  loadSavedEdits(path: string) {
    return this.#record("loadSavedEdits", [path], this.#responses.loadSavedEdits ?? success({ edits: null }));
  }

  saveEdits(path: string, edits: JsonObject | null) {
    return this.#record("saveEdits", [path, edits], this.#responses.saveEdits ?? success({}));
  }

  clearSavedEdits(path: string) {
    return this.#record("clearSavedEdits", [path], this.#responses.clearSavedEdits ?? success({}));
  }

  analyzeCut(path: string, workId: string, background = false, again = false) {
    return this.#record(
      "analyzeCut",
      again ? [path, workId, background, true] : background ? [path, workId, true] : [path, workId],
      this.#responses.analyzeCut ?? notConfigured("No cut analysis fixture is configured."),
    );
  }

  getCutAnalysis(path: string, keyframes?: KeyframeCursor) {
    return this.#record(
      "getCutAnalysis",
      keyframes ? [path, keyframes] : [path],
      this.#responses.getCutAnalysis ?? {
        ok: true,
        value: {
          work_id: "",
          status: "missing",
          progress: null,
          coverage_end: { ticks: "0", time_base_num: 1, time_base_den: 1 },
          keyframes: [],
          issue: null,
          analysis: null,
        },
      },
    );
  }

  cancelCutWork(workId: string) {
    return this.#record(
      "cancelCutWork",
      [workId],
      this.#responses.cancelCutWork ?? success({ cancelled: false }),
    );
  }

  joinVideos(paths: readonly string[], workId: string) {
    return this.#record(
      "joinVideos",
      [paths, workId],
      this.#responses.joinVideos ?? notConfigured("No join fixture is configured."),
    );
  }

  getJoin(workId: string) {
    return this.#record(
      "getJoin",
      [workId],
      this.#responses.getJoin ?? notConfigured("No join fixture is configured."),
    );
  }

  cancelJoin(workId: string) {
    return this.#record("cancelJoin", [workId], this.#responses.cancelJoin ?? success({ cancelled: false }));
  }

  createPlan(request: CutPlanRequest): Promise<BackendResult<CutPlanPayload>>;
  createPlan(request: PlanRequest): Promise<BackendResult<DataPayload>>;
  createPlan(request: PlanRequest): Promise<BackendResult<DataPayload>> {
    if (request.operation === "cut" && !this.#responses.createPlan) {
      return this.#record(
        "createPlan",
        [request],
        notConfigured("No cut plan fixture is configured."),
      );
    }
    return this.#record(
      "createPlan",
      [request],
      this.#responses.createPlan ?? success({ data: {} }),
    );
  }

  estimateSize(request: PlanRequest) {
    return this.#record(
      "estimateSize",
      [request],
      this.#responses.estimateSize ?? notConfigured("No size estimate is configured."),
    );
  }

  cancelSizeEstimate() {
    return this.#record("cancelSizeEstimate", [], this.#responses.cancelSizeEstimate ?? success({ cancelled: false }));
  }

  makeGifPreview(request: GifRequest) {
    return this.#record(
      "makeGifPreview",
      [request],
      this.#responses.makeGifPreview ?? notConfigured("No GIF preview is configured."),
    );
  }

  cancelGifPreview() {
    return this.#record("cancelGifPreview", [], this.#responses.cancelGifPreview ?? success({ cancelled: false }));
  }

  makeComparePreview(request: ComparePreviewRequest) {
    return this.#record(
      "makeComparePreview",
      [request],
      this.#responses.makeComparePreview ?? notConfigured("No Compare preview is configured."),
    );
  }

  comparePreviewProgress() {
    return this.#record(
      "comparePreviewProgress",
      [],
      this.#responses.comparePreviewProgress ?? success({ piece: 0, start: 0, seconds: 0, chunk_seconds: 0, made: 0, total: 0, still_url: null, chunks: [], rendering: false }),
    );
  }

  stopComparePreview() {
    return this.#record("stopComparePreview", [], this.#responses.stopComparePreview ?? success({ cancelled: false }));
  }

  cancelComparePreview() {
    return this.#record("cancelComparePreview", [], this.#responses.cancelComparePreview ?? success({ cancelled: false }));
  }

  enqueueGif(request: GifRequest) {
    return this.#record(
      "enqueueGif",
      [request],
      this.#responses.enqueueGif ?? notConfigured("No GIF export is configured."),
    );
  }

  compilePreviewMix(request: PlanRequest) {
    return this.#record(
      "compilePreviewMix",
      [request],
      this.#responses.compilePreviewMix ?? notConfigured("No preview mix is configured."),
    );
  }

  enqueueWithOptions(request: PlanRequest) {
    return this.#record(
      "enqueueWithOptions",
      [request],
      this.#responses.enqueueWithOptions ?? success({}),
    );
  }

  enqueueBatch(requests: readonly PlanRequest[]) {
    return this.#record(
      "enqueueBatch",
      [requests],
      this.#responses.enqueueBatch ?? success({}),
    );
  }

  removeItem(itemId: string) {
    return this.#record(
      "removeItem",
      [itemId],
      this.#responses.removeItem ?? success({}),
    );
  }

  cancelItem(itemId: string) {
    return this.#record(
      "cancelItem",
      [itemId],
      this.#responses.cancelItem ?? success({}),
    );
  }

  cancelAllItems() {
    return this.#record(
      "cancelAllItems",
      [],
      this.#responses.cancelAllItems ?? success({}),
    );
  }

  clearCompleted() {
    return this.#record(
      "clearCompleted",
      [],
      this.#responses.clearCompleted ?? success({}),
    );
  }

  clearFinished() {
    return this.#record(
      "clearFinished",
      [],
      this.#responses.clearFinished ?? success({}),
    );
  }

  retryAllItems() {
    return this.#record(
      "retryAllItems",
      [],
      this.#responses.retryAllItems ?? success({ item_ids: [] }),
    );
  }

  resumeExports() {
    return this.#record(
      "resumeExports",
      [],
      this.#responses.resumeExports ?? success({ item_ids: [] }),
    );
  }

  moveItem(itemId: string, newIndex: number) {
    return this.#record(
      "moveItem",
      [itemId, newIndex],
      this.#responses.moveItem ?? success({}),
    );
  }

  retryItem(itemId: string) {
    return this.#record(
      "retryItem",
      [itemId],
      this.#responses.retryItem ?? success({}),
    );
  }

  stopAfterCurrent() {
    return this.#record(
      "stopAfterCurrent",
      [],
      this.#responses.stopAfterCurrent ?? success({}),
    );
  }

  pauseExports() {
    return this.#record("pauseExports", [], this.#responses.pauseExports ?? success({ paused: true }));
  }

  continueExports() {
    return this.#record("continueExports", [], this.#responses.continueExports ?? success({ continued: true }));
  }

  getQueueState() {
    return this.#record(
      "getQueueState",
      [],
      this.#responses.getQueueState ?? success({ items: [] }),
    );
  }

  getDiagnostics(context?: DiagnosticsContext) {
    return this.#record(
      "getDiagnostics",
      context === undefined ? [] : [context],
      this.#responses.getDiagnostics ?? success({ text: "" }),
    );
  }

  copyText(text: string) {
    return this.#record(
      "copyText",
      [text],
      this.#responses.copyText ?? success({}),
    );
  }

  openLogsFolder() {
    return this.#record(
      "openLogsFolder",
      [],
      this.#responses.openLogsFolder ?? success({}),
    );
  }

  openConfigFolder() {
    return this.#record(
      "openConfigFolder",
      [],
      this.#responses.openConfigFolder ?? success({}),
    );
  }

  getSettings() {
    return this.#record(
      "getSettings",
      [],
      this.#responses.getSettings ?? success({ profiles: [] }),
    );
  }

  saveSettings(settings: SettingsPatch) {
    return this.#record(
      "saveSettings",
      [settings],
      this.#responses.saveSettings ?? success({}),
    );
  }

  refreshEncoders() {
    return this.#record(
      "refreshEncoders",
      [],
      this.#responses.refreshEncoders ?? success({ available_encoders: [] }),
    );
  }

  checkTenBit(encoder: string) {
    return this.#record(
      "checkTenBit",
      [encoder],
      this.#responses.checkTenBit ?? success({ ten_bit: true }),
    );
  }

  getProfilesJson() {
    return this.#record(
      "getProfilesJson",
      [],
      this.#responses.getProfilesJson ?? success([]),
    );
  }

  createProfile(profile: ProfileInput) {
    return this.#record(
      "createProfile",
      [profile],
      this.#responses.createProfile ?? success({}),
    );
  }

  updateProfile(profileId: string, profile: ProfileInput) {
    return this.#record(
      "updateProfile",
      [profileId, profile],
      this.#responses.updateProfile ?? success({}),
    );
  }

  deleteProfile(profileId: string) {
    return this.#record(
      "deleteProfile",
      [profileId],
      this.#responses.deleteProfile ?? success({}),
    );
  }

  duplicateProfile(profileId: string) {
    return this.#record(
      "duplicateProfile",
      [profileId],
      this.#responses.duplicateProfile ?? success({}),
    );
  }

  importProfilesFromFile(path: string) {
    return this.#record(
      "importProfilesFromFile",
      [path],
      this.#responses.importProfilesFromFile ?? success({}),
    );
  }

  importMotionadeSettings(path: string) {
    return this.#record(
      "importMotionadeSettings",
      [path],
      this.#responses.importMotionadeSettings ?? notConfigured("No settings to import in the test backend"),
    );
  }

  settingsCode(task: CodeTask, settings: JsonObject, name: string) {
    return this.#record(
      "settingsCode",
      [task, settings, name],
      this.#responses.settingsCode ?? notConfigured("No settings codes in the test backend"),
    );
  }

  profileSettingsCode(profileId: string) {
    return this.#record(
      "profileSettingsCode",
      [profileId],
      this.#responses.profileSettingsCode ?? notConfigured("No settings codes in the test backend"),
    );
  }

  importSettingsCode(text: string) {
    return this.#record(
      "importSettingsCode",
      [text],
      this.#responses.importSettingsCode ?? notConfigured("No settings codes in the test backend"),
    );
  }

  addSettingsCode(text: string, baseProfileId: string) {
    return this.#record(
      "addSettingsCode",
      [text, baseProfileId],
      this.#responses.addSettingsCode ?? notConfigured("No settings codes in the test backend"),
    );
  }

  findMotionadeSettings() {
    return this.#record(
      "findMotionadeSettings",
      [],
      this.#responses.findMotionadeSettings ?? success({ found: [] }),
    );
  }

  addMotionadeProfiles(items: readonly { path: string; name: string }[], baseProfileId: string) {
    return this.#record(
      "addMotionadeProfiles",
      [items, baseProfileId],
      this.#responses.addMotionadeProfiles ?? notConfigured("No profiles to add in the test backend"),
    );
  }

  exportProfileToFile(path: string, profileId: string) {
    return this.#record(
      "exportProfileToFile",
      [path, profileId],
      this.#responses.exportProfileToFile ?? success({}),
    );
  }

  exportSettingsToFile(path: string) {
    return this.#record(
      "exportSettingsToFile",
      [path],
      this.#responses.exportSettingsToFile ?? success({}),
    );
  }

  importSettingsFromFile(path: string) {
    return this.#record(
      "importSettingsFromFile",
      [path],
      this.#responses.importSettingsFromFile ?? success({ skipped: [] }),
    );
  }

  resetSettings() {
    return this.#record("resetSettings", [], this.#responses.resetSettings ?? success({}));
  }

  checkForUpdates() {
    return this.#record(
      "checkForUpdates",
      [],
      this.#responses.checkForUpdates ?? success({ available: false }),
    );
  }

  downloadUpdate() {
    return this.#record(
      "downloadUpdate",
      [],
      this.#responses.downloadUpdate ?? success({}),
    );
  }

  getDownloadProgress() {
    return this.#record(
      "getDownloadProgress",
      [],
      this.#responses.getDownloadProgress ?? success({ downloading: false }),
    );
  }

  installUpdate() {
    return this.#record(
      "installUpdate",
      [],
      this.#responses.installUpdate ?? success({}),
    );
  }

  openOutputFolder(path: string) {
    return this.#record(
      "openOutputFolder",
      [path],
      this.#responses.openOutputFolder ?? success({}),
    );
  }

  copyFile(path: string) {
    return this.#record("copyFile", [path], this.#responses.copyFile ?? notConfigured("File clipboard is not configured"));
  }

  moveVideosToTrash(paths: readonly string[]) {
    return this.#record(
      "moveVideosToTrash",
      [[...paths]],
      this.#responses.moveVideosToTrash ?? notConfigured("The Trash is not configured"),
    );
  }

  renameVideo(path: string, name: string) {
    return this.#record("renameVideo", [path, name], this.#responses.renameVideo ?? notConfigured("Renaming is not configured"));
  }

  copyFiles(paths: readonly string[]) {
    return this.#record("copyFiles", [[...paths]], this.#responses.copyFiles ?? notConfigured("File clipboard is not configured"));
  }

  openExportFile(itemId: string) {
    return this.#record("openExportFile", [itemId], this.#responses.openExportFile ?? success({}));
  }

  startExportDrag(itemId: string) {
    return this.#record("startExportDrag", [itemId], this.#responses.startExportDrag ?? success({ started: true }));
  }

  startExportsDrag(itemIds: readonly string[]) {
    return this.#record("startExportsDrag", [[...itemIds]], this.#responses.startExportsDrag ?? success({ started: true }));
  }

  installGenericSendto(kind: SendToKind) {
    return this.#record(
      "installGenericSendto",
      [kind],
      this.#responses.installGenericSendto ?? success({}),
    );
  }

  removeGenericSendto(kind: SendToKind) {
    return this.#record(
      "removeGenericSendto",
      [kind],
      this.#responses.removeGenericSendto ?? success({}),
    );
  }

  repairGenericSendto(kind: SendToKind) {
    return this.#record(
      "repairGenericSendto",
      [kind],
      this.#responses.repairGenericSendto ?? success({}),
    );
  }

  installProfileSendto(profileId: string, action = "start") {
    return this.#record(
      "installProfileSendto",
      [profileId, action],
      this.#responses.installProfileSendto ?? success({}),
    );
  }

  removeProfileSendto(profileId: string) {
    return this.#record(
      "removeProfileSendto",
      [profileId],
      this.#responses.removeProfileSendto ?? success({}),
    );
  }

  repairProfileSendto(profileId: string, action = "start") {
    return this.#record(
      "repairProfileSendto",
      [profileId, action],
      this.#responses.repairProfileSendto ?? success({}),
    );
  }

  listSendtoShortcuts() {
    return this.#record(
      "listSendtoShortcuts",
      [],
      this.#responses.listSendtoShortcuts ?? success({ shortcuts: [] }),
    );
  }

  getIpcFiles() {
    return this.#record(
      "getIpcFiles",
      [],
      this.#responses.getIpcFiles ?? success([]),
    );
  }

  getIpcMetadata() {
    return this.#record(
      "getIpcMetadata",
      [],
      this.#responses.getIpcMetadata ?? success({}),
    );
  }

  closeWindow() {
    return this.#record(
      "closeWindow",
      [],
      this.#responses.closeWindow ?? success({}),
    );
  }

  pickFiles() {
    return this.#record(
      "pickFiles",
      [],
      this.#responses.pickFiles ?? success({ files: [] }),
    );
  }

  readClipboardFiles() {
    return this.#record(
      "readClipboardFiles",
      [],
      this.#responses.readClipboardFiles ?? success({ files: [] }),
    );
  }

  readClipboardCode() {
    return this.#record(
      "readClipboardCode",
      [],
      this.#responses.readClipboardCode ?? success({ code: null }),
    );
  }

  pickAudioFiles() {
    return this.#record(
      "pickAudioFiles",
      [],
      this.#responses.pickAudioFiles ?? success({ files: [] }),
    );
  }

  pickFolder() {
    return this.#record(
      "pickFolder",
      [],
      this.#responses.pickFolder ?? success({ path: "" }),
    );
  }

  listFolderVideos(paths: readonly string[]) {
    return this.#record(
      "listFolderVideos",
      [paths],
      this.#responses.listFolderVideos ?? success({ folders: [], videos: [], truncated: false }),
    );
  }

  pickFfmpegFile() {
    return this.#record(
      "pickFfmpegFile",
      [],
      this.#responses.pickFfmpegFile ?? success({ path: "" }),
    );
  }

  pickFfprobeFile() {
    return this.#record(
      "pickFfprobeFile",
      [],
      this.#responses.pickFfprobeFile ?? success({ path: "" }),
    );
  }

  pickImportFile(kind?: "profiles" | "motionade" | "profile-settings") {
    return this.#record(
      "pickImportFile",
      kind ? [kind] : [],
      this.#responses.pickImportFile ?? success({ path: "" }),
    );
  }

  pickSaveFile(defaultName = "profiles.json", format?: "json" | "png") {
    return this.#record(
      "pickSaveFile",
      format ? [defaultName,format] : [defaultName],
      this.#responses.pickSaveFile ?? success({ path: "" }),
    );
  }

  setInterfaceSize(size: InterfaceSize) {
    return this.#record("setInterfaceSize", [size], this.#responses.setInterfaceSize ?? success({}));
  }

  // like the shell, a saved choice is read back but this run keeps the one it started with
  #hardwarePlayback: HardwarePlayback = { on: true, running: true };

  hardwarePlayback() {
    return this.#record("hardwarePlayback", [], this.#responses.hardwarePlayback ?? success(this.#hardwarePlayback));
  }

  setHardwarePlayback(on: boolean) {
    if (!this.#responses.setHardwarePlayback) this.#hardwarePlayback = { ...this.#hardwarePlayback, on };
    return this.#record("setHardwarePlayback", [on], this.#responses.setHardwarePlayback ?? success(this.#hardwarePlayback));
  }

  restartTuck() {
    return this.#record("restartTuck", [], this.#responses.restartTuck ?? success({}));
  }

  notifyWhenUnfocused(title: string, body: string, exportId?: string) {
    return this.#record(
      "notifyWhenUnfocused",
      exportId ? [title, body, exportId] : [title, body],
      this.#responses.notifyWhenUnfocused ?? success({ shown: false }),
    );
  }

  setTaskbarProgress(state: TaskbarProgressState, progress: number | null, flash: boolean) {
    return this.#record(
      "setTaskbarProgress",
      [state, progress, flash],
      this.#responses.setTaskbarProgress ?? success({}),
    );
  }
}

export function createFakeBackendClient(
  responses: FakeBackendResponses = {},
): FakeBackend {
  const backend = new DeterministicFakeBackend(responses);
  return { calls: backend.calls, client: backend };
}
