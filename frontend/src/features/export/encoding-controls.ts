import { installLutControls } from "./lut-controls.ts";
import { installFrameBlending } from "./frame-blending.ts";
import { installMotionade, motionadeFrom, type MotionadePreview } from "./motionade.ts";
import { installCutControls } from "./cut-controls.ts";
import { createCutState } from "./cut-state.ts";
import type { CutPlanPreview } from "../../backend/cutting-types.ts";
import { isJsonObject } from "../../backend/tauri.ts";
import type {
  BackendClient,
  CodeTask,
  FoundSettings,
  JsonObject,
  MotionadeImport,
  PlanRequest,
} from "../../backend/types.ts";
import type { LutSettingsJSON } from "../../backend/types.ts";
import { isProbeReady, probeSummary } from "../../state/probe.ts";
import * as InspectorUi from "../panels/inspector-ui.ts";
import { cropForAspect, isFullCrop, type CropTransform } from "../transform/crop-geometry.ts";
import { SegmentEditing } from "../timeline/segments.ts";
import { hiddenFor, launchTask, taskAt, taskIndex, visibleTasks } from "../settings/visibility.ts";
import { legacyBackendResult } from "../editor/backend-compat.ts";
import { announce, closeMod, confirmToast, showMod, toast } from "../editor/toast.ts";
import { lowSpaceOf, lowSpaceQuestion } from "./space-check.ts";
import { reasonSentence, withReason } from "../editor/format.ts";
import { profileChangeSummary, profileSummary } from "../profiles/profile-summary.ts";
import { settingsCodeText } from "../profiles/settings-code-input.ts";
import { createCopyButton, installCopyFeedback } from "../../ui/copy-feedback.ts";
import { formatMbps, keyframeLabel, maxBitrateRow, parseMaxBitrate, tenBitRow } from "./encoding-extras.ts";
import { pickerProfiles } from "../profiles/profile-list.ts";
import {
  matchParts,
  PROFILE_TASK_LABELS,
  profileMatches,
  profileMenuGroups,
  profileMenuPlacement,
  profileTask,
  type ProfileMenuGroup,
  type ProfileTask,
} from "../profiles/profile-menu.ts";
import type { EditorClip } from "../editor/types.ts";
import { isProfilePath } from "../editor/drop-routing.ts";
import { isQueueActive, queuedVideoLabel } from "../queue/queue-view.ts";
import { swapLabel } from "../../ui/motion.ts";
import type { EditorSession } from "../editor/session.ts";
import {
  clampQuality,
  defaultQualityLevel,
  parseTypedGoal,
  qualityFromSlider,
  qualityMethod,
  qualityPicks,
  qualitySliderValue,
  qualityText,
  sizeForBitrate,
  type ExportGoal,
} from "./goal.ts";
import {
  createSizeEstimates,
  estimateLabel,
  estimateNumber,
  estimateTip,
} from "./size-estimate.ts";
import {
  buildPlanRequest,
  buildProfilePayload,
  buildCutRequest,
  planWarnings,
  type ExportFormState,
} from "./plan-request.ts";
import {
  autoEncoderChoices,
  chipEncoder,
  encoderCodec,
  encoderPlace,
  isCpuEncoder,
  nativePresetForSpeed,
  resolvedEncoder,
  speedForNativePreset,
  twoPassEligible,
  type RateControlDisplay,
} from "./encoder-options.ts";
import {
  populateEncoderSelect,
  populatePresetSelect,
  populateRateControlSelect,
  populateTuneSelect,
} from "./encoder-select.ts";
import {
  encoderForPlatform,
  encodersForPlatform,
  fetchPlatformCapabilities,
  supportsHardwareEncoders,
  type PlatformCapabilities,
} from "../../platform/capabilities.ts";

export interface EncodingControlsDeps {
  showProfileImport?: () => Promise<void>;
  syncFrameExport?: () => void;
  syncSelects: () => void;
  session: EditorSession;
  byId: <T extends HTMLElement = HTMLElement>(id: string) => T | null;
  getBackendClient: () => BackendClient;
  syncTransformControls: () => void;
  paintCropOverlay: () => void;
  cropTransformForRequest: (clip: EditorClip | null | undefined) => CropTransform | null;
  restoreTimelineHeight: (value: unknown) => void;
  orderedClipKeys: () => string[];
  audioRequestPayload: (clip: EditorClip) => Record<string, unknown>;
  pollQueue: () => void | Promise<void>;
  // opens Exports at this export, for a video that is already in the queue
  showExport?: (itemId: string) => void;
  renderClips?: () => void;
  selectCutSegment: (index: number, time: number) => void;
  moveCutStarts: (clip: EditorClip, plan: CutPlanPreview) => boolean;
  paintCutTimeline: () => void;
  // the action buttons were brought up to date, so anything that mirrors them follows
  actionButtonsChanged?: () => void;
  // an export of one video started from its own button, which Copy the exported video copies
  singleExportQueued?: (itemId: string) => void;
}

export interface EncodingControlsApi {
  readLut: () => LutSettingsJSON;
  workflow: () => number;
  setWf: (idx: number) => void;
  applyProfile: (forceTransform?: boolean) => void;
  applySelectedProfileTransform: (clip: EditorClip | null | undefined, force?: boolean) => void;
  refilter: () => void;
  onProfileChange: () => void;
  toggleProfileMenu: () => void;
  // switches profile; unsaved changes to the old one can be brought back from the note
  chooseProfile: (profileId: string) => void;
  // switches to the profile's task and selects it; returns the card's button when it is showing
  useProfile: (profileId: string) => HTMLElement | null;
  loadSettings: (preserveExportSettings?: boolean) => Promise<void>;
  // picks the task on launch, or when a Send To shortcut asks for one while Tuck is open
  openTask: (launch: unknown, atStart: boolean) => void;
  reqPreview: () => Promise<void>;
  // plans the other videos so each Library row can say what it becomes
  planLibrary: () => Promise<void>;
  task: () => "compression" | "upscale" | "cut" | "motionade";
  reqPreviewAndDirty: () => void;
  buildRequest: (source: string) => Record<string, unknown>;
  /** what the native player's mix is compiled from: the request this video's export would send */
  previewMixRequest: (source: string) => PlanRequest | null;
  updateActionButtons: () => void;
  syncExportSummary: () => void;
  focusCutRow: (index: number) => void;
  syncFpsToClip: (force?: boolean) => void;
  syncResolutionToClip: (force?: boolean) => void;
  updateSizePresets: (value: number) => void;
  updateEncoderOptions: () => void;
  setAvailableEncoders: (
    encoders: string[],
    autoEncoders?: Readonly<Record<string, string>>,
    autoEncodersCapped?: Readonly<Record<string, string>>,
  ) => void;
  snapProf: () => void;
  updateDirty: () => void;
  resetToProfile: () => void;
  compressOne: () => Promise<void>;
  compressAll: () => Promise<void>;
  // the chosen videos, exported the way Compress all exports every video
  exportChosen: (paths: readonly string[]) => Promise<void>;
  chosenExport: (paths: readonly string[]) => { label: string; disabled: boolean };
  // queues the selected video again even though an export of it is already waiting or running
  compressCopy: () => Promise<void>;
  // the verb this task's export lines use: Compress, Upscale, or Export for Lossless cut
  exportVerb: () => string;
  // the selected video's segments, counted from one, each as a file of its own
  exportSegments: (parts: readonly number[]) => Promise<void>;
  exportSelectedSegment: () => Promise<void>;
  exportEachSegment: () => Promise<void>;
  // Compare's export: the selected video's request as it would be queued, or null when it can't be
  compareRequest: () => PlanRequest | null;
  // what the export aims for, for Compare's label ("10 MB"), or empty
  compareAim: () => string;
  // whether Compare's export aims for a size or holds a quality level
  compareGoal: () => "size" | "quality";
  saveProfileChanges: () => Promise<void>;
  saveProfileAs: () => Promise<void>;
  importSettings: () => Promise<void>;
  importSettingsFile: (path: string) => Promise<void>;
  // a code from the clipboard or a drop, added as a profile
  offerSettingsCode: (code: string) => Promise<void>;
  importProfileFiles: (paths: readonly string[]) => Promise<void>;
  canImportSettings: () => boolean;
  onSize: (value: string) => void;
  onBadgeSize: (value: string) => void;
  chooseGoal: (goal: string) => void;
  onQuality: (value: string) => void;
  onBadgeQuality: (value: string) => void;
  onEncoderChip: (chip: string) => void;
  onFpsSlider: (value: string) => void;
  onResolutionGeometryChanged: () => void;
  onExportResolutionChoice: (value: string) => void;
  onExportFrameRateChoice: (value: string) => void;
  onKeepAudio: () => void;
  onEncChange: () => void;
  onSpeedChange: () => void;
  onTwoPassChange: () => void;
  onMaxBitrate: () => void;
  onTenBit: () => void;
  onNativePresetChange: () => void;
  onRcChange: () => void;
  toggleAdvanced: () => void;
}

interface ProfileRecord {
  readonly profile_id?: string;
  readonly name?: string;
  readonly workflow?: string;
  readonly transform_intent?: {
    readonly crop_aspect?: string;
    readonly rotation?: number;
    readonly sizing_mode?: string;
  } | null;
  readonly [key: string]: unknown;
}

export function installEncodingControls(deps: EncodingControlsDeps): EncodingControlsApi {
  const { session, byId, getBackendClient } = deps;
  let wf = 0;
  let encodingWf = 0;
  let lastComp = "";
  let lastUpscale = "";
  let lastMotionade = "";
  let previewRequestId = 0;
  let previewSettingsKey = "";
  // settings imported from smoothie, blur or a Tuck export name the card until they're saved or
  // a profile is chosen; `task` is the task they were imported into
  let imported: { file: string; source: MotionadeImport["source"]; changes: string[]; task: number } | null =
    null;
  let importError = "";
  let profileSnapshot = "";
  let platformCapabilities: PlatformCapabilities | null = null;
  // Compress's goal; each encoder keeps its own level, since CRF 23 and CQ 23 differ
  let goal: ExportGoal = "size";
  // which encoder each Auto choice starts with, so the chips can name it
  let autoEncoders: Record<string, string> = {};
  // where Auto starts once a Max bitrate is set: it moves past encoders that can't keep one
  let autoEncodersCapped: Record<string, string> = {};
  // the typed cap and the 10-bit choice wait out a goal or encoder that can't use them
  let maxBitrateMbps = 0;
  let tenBitWanted = false;
  // what each encoder answered when asked for 10-bit, asked the first time it's needed
  const tenBitSupport = new Map<string, boolean>();
  const tenBitAsked = new Set<string>();
  // the selected video's latest request, which a Quality estimate encodes pieces of
  let estimateRequest: { path: string; request: PlanRequest } | null = null;
  const estimates = createSizeEstimates({
    estimate: (request) => client().estimateSize(request),
    cancel: () => void client().cancelSizeEstimate(),
    paint: () => paintEstimate(),
  });
  const qualityLevels = new Map<string, number>();

  const client = (): BackendClient => getBackendClient();
  const el = <T extends HTMLElement = HTMLElement>(id: string): T => {
    const found = byId<T>(id);
    if (!found) throw new Error(`Missing #${id}`);
    return found;
  };
  const input = (id: string): HTMLInputElement => el<HTMLInputElement>(id);
  const select = (id: string): HTMLSelectElement => el<HTMLSelectElement>(id);
  const profiles = (): ProfileRecord[] => session.allProfiles as ProfileRecord[];
  const availEncoders = (): string[] => session.availEncoders;
  const appSettings = (): Record<string, unknown> => session.appSettings;

  const blending = installFrameBlending(el("frame-blending-panel"), () => {
    reqPreviewAndDirty();
    updateActionButtons();
  }, () => {
    const source = Number(session.clips[session.selPath ?? ""]?.probeData?.fps) || 0;
    return { source, output: input("use-source-fps").checked ? source : Math.min(source, Number(input("fps-val").value)) };
  });

  const lut = installLutControls(el("lut-panel"), el<HTMLVideoElement>("vid"), client, (planChanged = true) => {
    if (planChanged) reqPreviewAndDirty();
    else updateDirty();
    updateActionButtons();
  });

  const motionade = installMotionade({
    document,
    changed: () => {
      updateDirty();
      reqPreviewAndDirty();
    },
    recordedFps: () => {
      const clip = session.selPath ? session.clips[session.selPath] : null;
      return num(clip?.probeData?.fps) || 0;
    },
  });
  const cutting = installCutControls({
    session,client,request: cutRequest,
    selectSegment: deps.selectCutSegment,moveStarts: deps.moveCutStarts,
    pollQueue: deps.pollQueue,
    paintTimeline: deps.paintCutTimeline,
    rendered: () => deps.actionButtonsChanged?.(),
    singleExportQueued: (itemId) => deps.singleExportQueued?.(itemId),
  });

  function cutRequest(clip: EditorClip) {
    const state = clip.cutState ??= createCutState();
    const analysis = state.analysis?.analysis;
    return buildCutRequest({clip,state,
      ...(analysis ? {frameDuration:analysis.frame_duration,duration:analysis.duration} : {}),
    });
  }

  function workflowName(): "compression" | "upscale" {
    return (wf === 2 ? encodingWf : wf) === 1 ? "upscale" : "compression";
  }

  // the task whose profiles are in use: Lossless cut keeps the one before it
  function profileTaskNow(): ProfileTask {
    const task = wf === 2 ? encodingWf : wf;
    return task === 3 ? "motionade" : task === 1 ? "upscale" : "compression";
  }

  function remember(task: ProfileTask, pid: string): void {
    if (task === "motionade") lastMotionade = pid;
    else if (task === "upscale") lastUpscale = pid;
    else lastComp = pid;
  }

  function lastProfileFor(task: ProfileTask): string {
    return task === "motionade" ? lastMotionade : task === "upscale" ? lastUpscale : lastComp;
  }

  function setWf(idx: number): void {
    if (wf === idx || ![0,1,2,3].includes(idx)) return;
    // Compress and Upscale share their controls, so an import is gone once its task is left
    if (imported && imported.task !== idx) forgetImport();
    const previous = wf;
    if (idx === 2) encodingWf = wf;
    document.body.classList.toggle("task-cut",idx === 2);
    session.wf = idx;
    if (idx === 2 || previous === 2 && idx === encodingWf) {
      wf = idx;
      for (const [index,id] of ["wf-c","wf-u","wf-l","wf-m"].entries()) {
        el(id).classList.toggle("on",idx === index);
        el(id).setAttribute("aria-pressed",String(idx === index));
      }
      cutting.setActive(idx === 2);
      motionade.setActive(idx === 3);
      updateActionButtons();
      deps.renderClips?.();
      if (idx !== 2) void reqPreview();
      void persistSession();
      return;
    }
    cutting.setActive(false);
    const curPid = select("prof-sel").value;
    if (curPid) remember(profileTaskNow(), curPid);
    wf = idx;
    encodingWf = idx;
    for (const [index,id] of ["wf-c","wf-u","wf-l","wf-m"].entries()) {
      el(id).classList.toggle("on",idx === index);
      el(id).setAttribute("aria-pressed",String(idx === index));
    }
    motionade.setActive(idx === 3);
    const up = idx === 1;
    el("sz-grp").classList.toggle("hid", up);
    input("two-pass").disabled = up;
    el("two-pass-wrap").classList.toggle("hid", up);
    if (up) {
      input("two-pass").checked = false;
      input("use-source-res").checked = false;
      if (input("res-mode").value === "source") input("res-mode").value = "custom";
    } else if (input("use-source-res").checked) {
      input("res-mode").value = "source";
    } else if (input("res-mode").value !== "short_side") {
      input("res-mode").value = "custom";
    }
    onResMode();
    updateRcOpts();
    updateRcVis();
    refilter();
    updateActionButtons();
    deps.renderClips?.();
    void persistSession();
  }

  async function persistSession(): Promise<void> {
    const settings = appSettings();
    if (!Object.keys(settings).length) return;
    const data: Record<string, unknown> = {
      default_profile_id: settings.default_profile_id,
      default_scaler: settings.default_scaler,
      output_dir: settings.output_dir,
      check_updates: settings.check_updates,
      clear_completed_automatically: !!settings.clear_completed_automatically,
      open_output_folder_after_queue: !!settings.open_output_folder_after_queue,
      compression_suffix: settings.compression_suffix,
      upscale_suffix: settings.upscale_suffix,
      last_task: wf === 2 ? "cut" : wf === 3 ? "motionade" : workflowName(),
      last_compress_profile_id: lastComp,
      last_upscale_profile_id: lastUpscale,
      last_motionade_profile_id: lastMotionade,
      left_sidebar_width: 220,
    };
    const r = await legacyBackendResult(client().saveSettings(data as never));
    if (r.ok) Object.assign(settings, data);
  }

  // the video whose plan notes are showing under the profile card
  let warningsPath: string | null = null;
  // the selected video's plan said the target size can't hold it; the message names one that can
  let sizeProblem: { path: string; message: string } | null = null;
  // set while an export request is with the backend, so a second press can't queue the same videos twice
  let enqueueing = false;
  // most requests return before a label could be read, so the busy state waits a moment instead of flashing
  let enqueueBusyShown = false;
  const ENQUEUE_BUSY_DELAY_MS = 250;

  function exportReadiness(paths: readonly string[] = deps.orderedClipKeys()) {
    return probeSummary([...paths], (path) => session.clips[path]);
  }

  // “a.mp4”, or “a.mp4” and 2 others
  function namedVideos(paths: readonly string[]): string {
    const first = paths[0];
    if (!first) return "";
    const name = `“${session.clips[first]?.name ?? first}”`;
    const others = paths.length - 1;
    return others ? `${name} and ${others} ${others === 1 ? "other" : "others"}` : name;
  }

  function allNote(readiness: ReturnType<typeof exportReadiness>): string {
    if (readiness.loading.length) return "Some videos are still being read.";
    const failed = readiness.failed;
    if (!failed.length) return "";
    // a failed read won't finish on its own, so the readable videos go ahead without it
    if (readiness.ready.length) return `${namedVideos(failed)} can’t be read and will be skipped.`;
    return `${namedVideos(failed)} can’t be read. Retry ${failed.length === 1 ? "it" : "them"} in the Library, or remove ${failed.length === 1 ? "it" : "them"}.`;
  }

  function updateActionButtons(): void {
    deps.syncFrameExport?.();
    // an export starting or finishing holds or frees the estimate
    refreshEstimate();
    // another video, or none, is selected now; its own plan brings its own notes
    if (warningsPath && warningsPath !== session.selPath) paintPlanWarnings(null);
    if (wf === 2) {
      el("btn-copy").hidden = true;
      paintSegmentLines(!cutting.canExportParts());
      el("btn-one").removeAttribute("aria-describedby");
      cutting.render();
      return;
    }
    const up = wf === 1;
    const readiness = exportReadiness();
    const count = readiness.ready.length + readiness.loading.length + readiness.failed.length;
    const selReady = isProbeReady(session.selPath ? session.clips[session.selPath] : null);
    const allReady = readiness.ready.length > 0 && !readiness.loading.length;
    const one = el<HTMLButtonElement>("btn-one");
    const all = el<HTMLButtonElement>("btn-all");
    // the settings are shared; this button acts on the selected video only
    let label = up ? "Upscale this video" : wf === 3 ? "Export this video" : "Compress this video";
    const sizeMessage = paintSizeProblem();
    one.disabled = !selReady || !blending.valid() || !lut.valid() || !videoSettingsValid() || !!sizeMessage;
    // the button is off because of the size, and says so to assistive tech
    if (sizeMessage) one.setAttribute("aria-describedby", "sz-error");
    else one.removeAttribute("aria-describedby");
    const alreadyQueued = readiness.ready.filter((path) => isQueueActive(session.clips[path]?._queueState)).length;
    const exported = readiness.ready.length + readiness.loading.length - alreadyQueued;
    all.textContent = (up ? "Upscale all" : wf === 3 ? "Export all" : "Compress all") + (exported ? ` (${exported})` : "");
    all.disabled = !allReady || !blending.valid() || !lut.valid() || !videoSettingsValid();
    all.classList.toggle("upscale-batch", up);
    const selected = session.selPath ? session.clips[session.selPath] : null;
    const queued = !!selected && isQueueActive(selected._queueState);
    if (enqueueBusyShown) {
      label = "Adding to Exports…";
      one.disabled = true;
      all.disabled = true;
    } else if (selected && queued) {
      // the button shows the export already on its way and opens it, so a press can't queue it twice
      label = showQueuedState(one, selected);
    } else {
      clearQueuedState(one);
    }
    swapLabel(one, label);
    const copy = el<HTMLButtonElement>("btn-copy");
    copy.hidden = !queued || enqueueBusyShown;
    copy.disabled = one.disabled && !queued;
    paintSegmentLines(!selReady || enqueueBusyShown || !blending.valid() || !lut.valid() || !videoSettingsValid() || !!sizeMessage);
    const note = el("btn-all-note");
    note.textContent = count > 1 ? allNote(readiness) : "";
    note.hidden = !note.textContent;
    syncExportSummary();
    deps.actionButtonsChanged?.();
  }

  function chosenExport(paths: readonly string[]): { label: string; disabled: boolean } {
    if (wf === 2) return { label: "Export cuts", disabled: !cutting.canExport(paths) };
    const readiness = exportReadiness(paths);
    const ready = readiness.ready.length > 0 && !readiness.loading.length;
    return {
      label: wf === 1 ? "Upscale" : wf === 3 ? "Export" : "Compress",
      disabled: !ready || enqueueBusyShown || !blending.valid() || !lut.valid() || !videoSettingsValid(),
    };
  }

  function syncExportSummary(): void {
    if (wf === 2) { cutting.render(); return; }
    blending.sync();
    applySectionVisibility();
    const keepAudio = input("keep-audio").checked;
    const audioBitrateKbps = input("audio-br").value;
    const speed = select("speed-sel").value;
    const videoEncoder = select("enc-sel").value;
    // the plan has the size the export really gets, such as Upscale keeping a larger video's size
    const plan = session.selPath ? session.clips[session.selPath]?.planData : null;
    const planned = plan && num(plan.target_width) > 0 && num(plan.target_height) > 0;
    const summary = InspectorUi.exportSummary({
      workflow: workflowName(),
      targetSizeMb: Number(input("sz-slider").value),
      goal,
      videoBitrateKbps: plan ? num(plan.video_bitrate_kbps) : 0,
      width: planned ? num(plan.target_width) : Number(input("res-w").value),
      height: planned ? num(plan.target_height) : Number(input("res-h").value),
      fps: Number(input("fps-val").value),
      omitFps: wf === 3,
      videoEncoder,
      audioBitrateKbps: Number(audioBitrateKbps),
      audioEnabled: keepAudio || Number(audioBitrateKbps) > 0,
      keepAudio,
      speed,
      maxBitrateMbps: maxBitrateUsed(),
    });
    if (document.activeElement !== input("sz-badge")) {
      input("sz-badge").value = input("sz-slider").value;
      resizeSizeInput();
    }
    paintGoal();
    paintEncoderChips();
    if (wf === 3) motionade.paintRates();
    el("export-summary-detail").textContent = summary.detail;
    el("export-audio-summary").textContent = InspectorUi.audioSummary({
      audioEnabled: keepAudio || Number(audioBitrateKbps) > 0,
      keepAudio,
      audioBitrateKbps: Number(audioBitrateKbps),
    });
    el("export-encoder-summary").textContent = InspectorUi.encoderPanelSummary({
      videoEncoder,
      speed,
      tenBit: tenBitUsed(),
    });
    paintEncodingExtras();
    syncExportVideoFacades();
    deps.syncSelects();
  }

  function replaceInspectorOptions(
    target: HTMLSelectElement,
    options: readonly InspectorUi.ChoiceOption[],
  ): void {
    const current = target.value;
    const unchanged =
      target.options.length === options.length &&
      options.every((choice, index) => {
        const existing = target.options[index];
        return existing?.value === choice.value && existing.textContent === choice.label;
      });
    if (unchanged) return;
    target.replaceChildren();
    for (const choice of options) {
      const option = document.createElement("option");
      option.value = choice.value;
      option.textContent = choice.label;
      target.appendChild(option);
    }
    if (options.some((choice) => choice.value === current)) target.value = current;
  }

  function selectedSourceVideo(): { width: number; height: number; fps: number } {
    const clip = session.selPath ? session.clips[session.selPath] : null;
    const data = clip && clip.probed && clip.probeData ? clip.probeData : null;
    return {
      width: data && data.width ? data.width : Number(input("res-w").value) || 1920,
      height: data && data.height ? data.height : Number(input("res-h").value) || 1080,
      fps: data && data.fps ? data.fps : Number(input("fps-val").value) || 30,
    };
  }

  function syncExportVideoFacades(): void {
    const resolution = byId<HTMLSelectElement>("export-res-select");
    const frameRate = byId<HTMLSelectElement>("export-fps-select");
    if (!resolution || !frameRate) return;
    const source = selectedSourceVideo();
    replaceInspectorOptions(resolution, InspectorUi.resolutionChoices(source.width, source.height));
    replaceInspectorOptions(frameRate, InspectorUi.frameRateChoices(source.fps));

    if (resolution.dataset.explicitCustom === "1") resolution.value = "custom";
    else if (input("use-source-res").checked) resolution.value = "source";
    else {
      resolution.value = InspectorUi.resolutionChoiceValue(source.width, source.height, {
        mode: input("res-mode").value,
        shortSide: Number(input("res-short").value),
        width: Number(input("res-w").value),
        height: Number(input("res-h").value),
      });
    }
    if (frameRate.dataset.explicitCustom === "1") frameRate.value = "custom";
    else if (input("use-source-fps").checked) frameRate.value = "source";
    else {
      const customFps = String(Number(input("fps-val").value) || source.fps);
      frameRate.value = Array.from(frameRate.options).some((option) => option.value === customFps)
        ? customFps
        : "custom";
    }
    el("res-cust").hidden = resolution.value !== "custom";
    el("video-custom-fps").hidden = frameRate.value !== "custom";
    const blendFps = select("blend-fps-select");
    replaceInspectorOptions(blendFps, InspectorUi.frameRateChoices(source.fps));
    blendFps.value = frameRate.value;
    input("blend-fps-input").value = input("fps-slider").value;
    input("blend-fps-input").max = input("fps-slider").max;
    el("blend-custom-fps").hidden = frameRate.value !== "custom";
    el("export-video-summary").textContent =
      resolution.value === "source" && frameRate.value === "source" ? "Source" : "Adjusted";
  }

  function onExportResolutionChoice(value: string): void {
    el("export-res-select").dataset.explicitCustom = value === "custom" ? "1" : "";
    const decision = InspectorUi.resolutionDecision(value);
    const isSource = decision.mode === "source";
    input("use-source-res").checked = isSource;
    input("res-mode").value = decision.mode;
    if (decision.mode === "short_side") input("res-short").value = String(decision.shortSide);
    if (decision.mode === "custom" && "width" in decision && decision.width && decision.height) {
      input("res-w").value = String(decision.width);
      input("res-h").value = String(decision.height);
    }
    if (isSource || decision.mode === "short_side") syncResolutionToClip(isSource);
    onResMode();
    updateActionButtons();
    syncExportVideoFacades();
    if (value === "custom") { input("res-w").focus(); input("res-w").select(); }
  }

  function onExportFrameRateChoice(value: string): void {
    el("export-fps-select").dataset.explicitCustom = value === "custom" ? "1" : "";
    const isSource = value === "source";
    input("use-source-fps").checked = isSource;
    if (isSource) syncFpsToClip(true);
    else if (value !== "custom") onFpsSlider(value);
    updateActionButtons();
    void reqPreview();
    updateDirty();
    syncExportVideoFacades();
    if (value === "custom") { input("fps-slider").focus(); input("fps-slider").select(); }
  }

  select("blend-fps-select").addEventListener("change", () => {
    onExportFrameRateChoice(select("blend-fps-select").value);
    if (select("blend-fps-select").value === "custom") {
      input("blend-fps-input").focus(); input("blend-fps-input").select();
    } else select("blend-fps-select").focus();
  });
  input("blend-fps-input").addEventListener("input", () => onFpsSlider(input("blend-fps-input").value));

  async function loadSettings(preserveExportSettings = false): Promise<void> {
    platformCapabilities = await fetchPlatformCapabilities();
    const s = await legacyBackendResult(client().getSettings());
    void lut.refreshLibrary();
    Object.keys(session.appSettings).forEach((key) => delete session.appSettings[key]);
    Object.assign(session.appSettings, s);
    deps.restoreTimelineHeight(s.timeline_height);
    session.availEncoders.splice(
      0,
      session.availEncoders.length,
       ...encodersForPlatform(toStringArray(s.available_encoders), platformCapabilities),
    );
    autoEncoders = autoEncoderChoices(s.auto_encoders);
    autoEncodersCapped = autoEncoderChoices(s.auto_encoders_capped);
    session.allProfiles.splice(0, session.allProfiles.length, ...toArray(s.profiles));
    const def = typeof s.default_profile_id === "string" ? s.default_profile_id : "";
    if (!lastComp)
      lastComp = typeof s.last_compress_profile_id === "string" ? s.last_compress_profile_id || def : def;
    if (!lastUpscale)
      lastUpscale =
        typeof s.last_upscale_profile_id === "string" ? s.last_upscale_profile_id : "";
    if (s.last_task === "upscale" && !lastUpscale) lastUpscale = def;
    if (!lastMotionade)
      lastMotionade = typeof s.last_motionade_profile_id === "string" ? s.last_motionade_profile_id : "";
    updateEncoderOptions();
    const hidden = hiddenFor(s);
    const task = taskIndex(launchTask({start:"last", last:s.last_task, hidden}));
    if (task === 2 && wf !== 2) refilter();
    if (task !== wf) setWf(task);
    else refilter(preserveExportSettings);
    applyTaskVisibility();
    applySectionVisibility();
  }

  function applyTaskVisibility(): void {
    const visible = visibleTasks(hiddenFor(appSettings()));
    for (const [index, id] of ["wf-c", "wf-u", "wf-l", "wf-m"].entries()) {
      el(id).classList.toggle("user-hidden", !visible.includes(taskAt(index)));
    }
    // a build without Motionade's engine never shows its task
    el("wf-m").hidden = !visible.includes("motionade") && appSettings().motionade_available !== true;
    // one task left needs no picker
    el("task-wf").classList.toggle("user-hidden", visible.length < 2);
    const first = visible[0];
    if (first && !visible.includes(taskAt(wf))) setWf(taskIndex(first));
  }

  // a hidden effect stays visible while it is on, so a profile never applies it unseen
  function applySectionVisibility(): void {
    const hidden = hiddenFor(appSettings());
    el("frame-blending-panel").classList.toggle("user-hidden", hidden.has("frame_blending") && !blending.read().enabled);
    el("lut-panel").classList.toggle("user-hidden", hidden.has("lut") && !lut.read().enabled);
  }

  function openTask(launch: unknown, atStart: boolean): void {
    const s = appSettings();
    const task = launchTask({launch, start:atStart ? s.start_task : "last", last:taskAt(wf), hidden:hiddenFor(s)});
    setWf(taskIndex(task));
    if (atStart) {
      // resolve the thumb at the starting task first, so only later switches slide
      const tabs = el("task-wf");
      void getComputedStyle(tabs, "::before").transform;
      tabs.classList.add("thumb-slides");
    }
  }

  function refilter(preserveExportSettings = false): void {
    if (wf === 2) { cutting.refresh(); return; }
    const task = profileTaskNow();
    const lastId = lastProfileFor(task);
    const s = appSettings();
    const matching = pickerProfiles(
      profiles().filter((p) => profileTask(p) === task),
      idList(s.pinned_profile_ids),
      idList(s.hidden_profile_ids),
      lastId ?? "",
    );
    const sel = select("prof-sel");
    const previousId = sel.value;
    sel.replaceChildren();
    if (!matching.length) {
      // Motionade has no profiles only when its file can't be read. Coming from Compress the
      // form is already filled in; opening straight into Motionade it takes Compress's last
      // encoding settings
      if (task === "motionade" && !select("preset-sel").value) {
        const compress = profiles().filter((p) => profileTask(p) === "compression");
        const base = compress.find((p) => p.profile_id === lastComp) ?? compress[0];
        if (base) applyProfile(false, base);
        else updatePresetOptions();
      }
      renderProfileCard();
      updateActionButtons();
      return;
    }
    let selectedIndex = 0;
    matching.forEach((profile, index) => {
      const option = document.createElement("option");
      option.value = profile.profile_id ?? "";
      option.textContent = profile.name ?? "";
      sel.appendChild(option);
      if (lastId && profile.profile_id === lastId) selectedIndex = index;
    });
    sel.selectedIndex = Math.max(selectedIndex, 0);
    // saving preferences must not replace the current export edits with the saved profile
    if (preserveExportSettings && sel.value === previousId) updateDirty();
    else applyProfile();
    void reqPreview();
  }

  function onProfileChange(): void {
    forgetImport();
    const pid = select("prof-sel").value;
    if (pid) remember(profileTaskNow(), pid);
    applyProfile();
    void reqPreview();
    void persistSession();
  }

  function selectedProfile(): ProfileRecord | null {
    const pid = select("prof-sel").value;
    return profiles().find((profile) => profile.profile_id === pid) ?? null;
  }

  function applyProfileTransformToClip(
    profile: ProfileRecord | null,
    clip: EditorClip | null | undefined,
    force: boolean,
  ): void {
    if (!clip || (!force && clip.transformOverride)) return;
    const intent = profile && profile.transform_intent;
    clip.cropAspect = intent ? intent.crop_aspect || "off" : "off";
    clip.rotation = intent ? intent.rotation || 0 : 0;
    clip.sizingMode = intent ? intent.sizing_mode || "fit" : "fit";
    clip.flipHorizontal = false;
    clip.flipVertical = false;
    clip.crop = null;
    if (
      clip.cropAspect !== "free" &&
      clip.cropAspect !== "off" &&
      clip.probed &&
      clip.probeData
    ) {
      clip.crop = cropForAspect(
        null,
        clip.cropAspect,
        Number(clip.probeData.width) || 0,
        Number(clip.probeData.height) || 0,
        clip.rotation,
      );
      if (
        clip.crop &&
        isFullCrop(clip.crop, Number(clip.probeData.width) || 0, Number(clip.probeData.height) || 0)
      )
        clip.crop = null;
    }
    clip.transformOverride = false;
    clip.transformIntentTouched = false;
    clip.planData = null;
  }

  function applySelectedProfileTransform(
    clip: EditorClip | null | undefined,
    force?: boolean,
  ): void {
    applyProfileTransformToClip(selectedProfile(), clip, !!force);
  }

  // applies the chosen profile, or the given settings in its place
  function applyProfile(forceTransform?: boolean, settings?: ProfileRecord): void {
    const pid = select("prof-sel").value;
    const p = settings ?? profiles().find((profile) => profile.profile_id === pid);
    if (!p) return;
    for (const path of Object.keys(session.clips)) {
      applyProfileTransformToClip(p, session.clips[path], !!forceTransform);
    }
    blending.apply(p.frame_blending);
    if (profileTask(p) === "motionade") motionade.apply(motionadeFrom(p.motionade));
    lut.apply(p.lut);
    applySectionVisibility();
    showSize(Math.round((num(p.target_size_bytes) || 0) / (1024 * 1024)));
    el("export-res-select").dataset.explicitCustom = "";
    const resolutionMode =
      p.resolution_mode === "custom" || p.resolution_mode === "short_side" ? p.resolution_mode : "source";
    input("res-mode").value = resolutionMode;
    input("use-source-res").checked = (wf === 0 || wf === 3) && resolutionMode === "source";
    input("res-short").value = String(num(p.short_side) || 1080);
    input("res-w").value = String(num(p.custom_width) || num(p.max_width) || 1920);
    input("res-h").value = String(num(p.custom_height) || num(p.max_height) || 1080);
    syncResolutionToClip();
    onResMode();
    const useSourceFps = p.fps_mode !== "custom";
    input("use-source-fps").checked = useSourceFps;
    let fpsVal = (num(p.custom_fps) || num(p.max_fps) || 30);
    const selClip = session.selPath ? session.clips[session.selPath] : undefined;
    const clipMax =
      selClip && selClip.probed
        ? (num(selClip.probeData?.fps) || fpsVal)
        : fpsVal;
    input("fps-slider").max = String(clipMax);
    if (fpsVal > clipMax) fpsVal = clipMax;
    input("fps-slider").value = String(fpsVal);
    input("fps-val").value = String(fpsVal);
    onUseSourceFps();
    input("keep-audio").checked = !!p.keep_audio;
    input("audio-br").value = String(Math.round((num(p.audio_bitrate) || 128000) / 1000));
    input("audio-br").disabled = !!p.keep_audio;
    select("scaler-sel").value = InspectorUi.scalingChoice(p.scaler);
    const profileEncoder = typeof p.video_encoder === "string" ? p.video_encoder : "libx264";
    select("enc-sel").value = platformCapabilities
      ? encoderForPlatform(profileEncoder, platformCapabilities)
      : profileEncoder;
    if (!select("enc-sel").value) select("enc-sel").selectedIndex = 0;
    // a quality method on a Compress profile is its Quality goal, kept for that encoder
    const method = String(p.rate_control_method);
    const quality = (wf === 0 || wf === 3) && (method === "crf" || method === "cq" || method === "cqp");
    goal = quality ? "quality" : "size";
    if (quality) {
      qualityLevels.set(
        select("enc-sel").value,
        clampQuality(method === "crf" ? num(p.crf) : method === "cqp" ? num(p.qp) : num(p.cq)),
      );
    }
    // a Quality profile saves two-pass off; Size gets the encoder's usual two passes back
    input("two-pass").checked = quality ? twoPassEligible("compression", select("enc-sel").value) : !!p.two_pass;
    updateTuneOptions();
    const tune = typeof p.tune === "string" ? p.tune : "none";
    const tuneSelect = select("tune-sel");
    for (let i = 0; i < tuneSelect.options.length; i += 1) {
      if (tuneSelect.options[i]?.value === tune) {
        tuneSelect.selectedIndex = i;
        break;
      }
    }
    input("quality-val").value = String(
      p.rate_control_method === "crf" ? num(p.crf) || 23 : num(p.cq) || num(p.qp) || 23,
    );
    input("br-val").value = String(
      num(p.explicit_bitrate_kbps) ||
        Math.round((num(p.explicit_bitrate) || 0) / 1000) ||
        2000,
    );
    updatePresetOptions();
    const preset =
      typeof p.preset === "string"
        ? p.preset
        : nativePresetForSpeed("balanced", select("enc-sel").value);
    select("preset-sel").value = preset;
    if (!select("preset-sel").value)
      select("preset-sel").value = nativePresetForSpeed("balanced", select("enc-sel").value);
    syncSpeedFromPreset();
    updateRcOpts();
    const rcMap: Record<string, RateControlDisplay> = {
      crf: "CRF",
      cq: "CQ",
      cqp: "CQ",
      cbr: "CBR",
      vbr: "VBR",
    };
    const rcDisp = rcMap[String(p.rate_control_method)] ?? "CRF";
    const rcSelect = select("rc-sel");
    for (let i = 0; i < rcSelect.options.length; i += 1) {
      if (rcSelect.options[i]?.value === rcDisp) {
        rcSelect.selectedIndex = i;
        break;
      }
    }
    updateRcVis();
    maxBitrateMbps = num(p.max_bitrate_mbps) > 0 ? num(p.max_bitrate_mbps) : 0;
    tenBitWanted = p.ten_bit === true;
    setKeyframeChoice(num(p.keyframe_seconds));
    paintGoal();
    deps.syncTransformControls();
    deps.paintCropOverlay();
    snapProf();
  }

  // a profile from the command line may hold a spacing the list doesn't offer
  function setKeyframeChoice(seconds: number): void {
    const keyframes = select("keyframe-sel");
    const value = String(seconds > 0 ? seconds : 0);
    if (![...keyframes.options].some((option) => option.value === value)) {
      keyframes.add(new Option(keyframeLabel(seconds), value));
    }
    keyframes.value = value;
  }

  const SIZE_PREVIEW_DELAY_MS = 120;
  let sizePreviewTimer: ReturnType<typeof setTimeout> | undefined;

  // the range grows before the value is set, or a range input cuts the value to its old maximum (500)
  function showSize(size: number): void {
    const slider = input("sz-slider");
    input("sz-badge").value = String(size);
    slider.max = String(Math.max(500, size));
    slider.value = String(size);
    slider.setAttribute("aria-valuenow", String(size));
    slider.setAttribute("aria-valuemax", slider.max);
  }

  function onSize(value: string): void {
    const size = parseInt(value, 10);
    if (!size || size < 2) return;
    showSize(size);
    updateSizePresets(size);
    resizeSizeInput();
    // a drag sends a value for every pixel; the plan waits for a short pause instead
    clearTimeout(sizePreviewTimer);
    sizePreviewTimer = setTimeout(() => void reqPreview(), SIZE_PREVIEW_DELAY_MS);
    updateDirty();
  }

  function onBadgeSize(value: string): void {
    if (takeTypedGoal(value, "size")) return;
    const size = Math.round(parseTypedGoal(value).value);
    if (!size || size < 2) {
      input("sz-badge").value = input("sz-slider").value;
      resizeSizeInput();
      return;
    }
    onSize(String(size));
  }

  function qualityLevel(): number {
    const encoder = select("enc-sel").value;
    return qualityLevels.get(encoder) ?? defaultQualityLevel(encoder);
  }

  function chooseGoal(next: string): void {
    if ((next !== "size" && next !== "quality") || next === goal) return;
    const estimate = estimates.view();
    goal = next;
    // the estimate's own column was clicked, so its number becomes the size
    if (next === "size" && estimate.state === "done") {
      showSize(Math.max(2, Math.round(estimate.sizeMb)));
      resizeSizeInput();
    }
    paintGoal();
    void reqPreview();
    updateDirty();
  }

  function setQuality(level: number): void {
    qualityLevels.set(select("enc-sel").value, clampQuality(level));
    paintGoal();
    clearTimeout(sizePreviewTimer);
    sizePreviewTimer = setTimeout(() => void reqPreview(), SIZE_PREVIEW_DELAY_MS);
    updateDirty();
  }

  function onQuality(value: string): void {
    setQuality(qualityFromSlider(Number(value)));
  }

  function onBadgeQuality(value: string): void {
    if (takeTypedGoal(value, "quality")) return;
    const level = parseTypedGoal(value).value;
    if (!Number.isFinite(level)) {
      paintGoal(true);
      return;
    }
    setQuality(level);
  }

  // a unit typed into either number picks its goal: "crf 20", "25mb", or "8 mbps" for the size
  // that gives that bitrate; returns false when the text names the field's own goal or none
  function takeTypedGoal(text: string, field: ExportGoal): boolean {
    const typed = parseTypedGoal(text);
    if (!typed.goal || typed.goal === field || !Number.isFinite(typed.value)) return false;
    if (typed.goal === "quality") {
      goal = "quality";
      setQuality(typed.value);
      return true;
    }
    let size = Math.round(typed.value);
    if (typed.goal === "bitrate") {
      const plan = session.selPath ? session.clips[session.selPath]?.planData : null;
      const converted = plan
        ? sizeForBitrate(typed.value, {
          targetSizeMb: num(plan.target_size_mb),
          videoKbps: num(plan.video_bitrate_kbps),
          audioKbps: num(plan.audio_bitrate_kbps),
          durationS: num(plan.selected_duration),
        })
        : null;
      // without a plan there's no duration to turn a bitrate into a size
      if (converted === null) {
        paintGoal(true);
        return true;
      }
      size = converted;
    }
    if (size < 2) {
      paintGoal(true);
      return true;
    }
    goal = "size";
    onSize(String(size));
    paintGoal(true);
    return true;
  }

  // the chosen goal holds the number, slider and picks; the other column reads Auto
  function paintGoal(resetInputs = false): void {
    const grp = el("sz-grp");
    grp.dataset.goal = goal;
    for (const column of grp.querySelectorAll<HTMLElement>("[data-goal-col]")) {
      const held = column.dataset.goalCol === goal;
      column.classList.toggle("held", held);
      const cap = column.querySelector<HTMLElement>(".goal-cap");
      cap?.setAttribute("aria-checked", String(held));
      cap?.setAttribute("tabindex", held ? "0" : "-1");
      // the column's own name says what a click does; the held one is just its name
      if (cap) cap.title = held ? "" : goal === "size" ? "Use a quality level instead" : "Use a size instead";
    }
    const quality = goal === "quality";
    input("sz-slider").hidden = quality;
    input("q-slider").hidden = !quality;
    const encoder = select("enc-sel").value;
    const level = qualityLevel();
    const method = qualityMethod(encoder);
    el("q-method").textContent = method;
    input("q-badge").setAttribute("aria-label", `${method} level`);
    if (resetInputs || document.activeElement !== input("q-badge")) {
      input("q-badge").value = String(level);
      resizeQualityInput();
    }
    if (resetInputs && document.activeElement !== input("sz-badge")) {
      input("sz-badge").value = input("sz-slider").value;
      resizeSizeInput();
    }
    input("q-slider").value = String(qualitySliderValue(level));
    input("q-slider").setAttribute("aria-valuetext", qualityText(encoder, level));
    updateSizePresets(Number(input("sz-slider").value));
    gateTwoPass();
    paintEstimate();
  }

  function exportsRunning(): boolean {
    return Object.values(session.clips).some((clip) => isQueueActive(clip?._queueState));
  }

  function refreshEstimate(): void {
    const wanted =
      goal === "quality" && workflowName() === "compression" && wf !== 2 &&
      estimateRequest !== null && estimateRequest.path === session.selPath;
    estimates.update(wanted ? estimateRequest!.request : null, exportsRunning());
  }

  function paintEstimate(): void {
    const column = el("sz-grp").querySelector<HTMLElement>('[data-goal-col="size"]');
    const slot = column?.querySelector<HTMLElement>(".goal-auto");
    if (!column || !slot) return;
    const view = goal === "quality" ? estimates.view() : { state: "idle" as const, sizeMb: 0, reason: "" };
    slot.dataset.estimate = view.state;
    if (view.state === "done") {
      const about = document.createElement("span");
      about.className = "goal-about";
      about.textContent = "About";
      const number = document.createElement("span");
      number.className = "goal-est-num";
      number.textContent = estimateNumber(view.sizeMb);
      const unit = document.createElement("span");
      unit.className = "goal-unit";
      unit.textContent = "MB";
      slot.replaceChildren(about, number, unit);
    } else {
      slot.textContent = estimateLabel(view);
    }
    const cap = column.querySelector<HTMLElement>(".goal-cap");
    if (cap && goal === "quality") {
      cap.title = estimateTip(view);
      cap.setAttribute("aria-description", estimateLabel(view));
    } else cap?.removeAttribute("aria-description");
    // the stage is announced once it has a result, not while it is still working
    const status = el("sz-est-status");
    const said = view.state === "done" || view.state === "failed" || view.state === "waiting" ? estimateLabel(view) : "";
    if (status.textContent !== said) status.textContent = said;
  }

  function updateSizePresets(value: number): void {
    const quality = goal === "quality";
    const encoder = select("enc-sel").value;
    const picks = quality ? qualityPicks(encoder) : InspectorUi.sizePresets();
    const current = quality ? qualityLevel() : value;
    const container = el("sz-presets");
    const buttons = [...container.querySelectorAll<HTMLButtonElement>("button")];
    // the same picks are only marked again, so a pressed pick keeps its focus
    const same = buttons.length === picks.length && buttons.every((button, index) => button.dataset.pick === String(picks[index]) && button.dataset.goal === goal);
    if (!same) {
      container.replaceChildren(...picks.map((pick) => {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = String(pick);
        button.dataset.pick = String(pick);
        button.dataset.goal = goal;
        button.addEventListener("click", () => {
          if (button.dataset.goal === "quality") setQuality(pick);
          else onSize(String(pick));
        });
        return button;
      }));
    }
    for (const button of container.querySelectorAll<HTMLButtonElement>("button")) {
      const pick = Number(button.dataset.pick);
      const on = pick === current;
      button.setAttribute("aria-label", quality ? `${qualityMethod(encoder)} ${pick}` : `${pick} MB`);
      button.setAttribute("aria-pressed", String(on));
      button.classList.toggle("on", on);
    }
  }

  function videoSettingsValid(): boolean {
    let error = "";
    if (!input("use-source-res").checked && (!input("res-w").validity.valid || !input("res-h").validity.valid)) {
      error = "Enter a width and height of at least 2 pixels.";
    } else if (!input("use-source-fps").checked && !input("fps-slider").validity.valid) {
      error = `Enter a frame rate from 0.1 to ${input("fps-slider").max || selectedSourceVideo().fps}.`;
    }
    el("video-error").textContent = error;
    el("video-error").hidden = !error;
    return !error;
  }

  function onResMode(): void {
    const isSource = input("res-mode").value === "source";
    select("scaler-sel").disabled = isSource;
    deps.paintCropOverlay();
    void reqPreview();
    updateDirty();
  }

  function onResolutionGeometryChanged(): void {
    input("use-source-res").checked = false;
    input("res-mode").value = "custom";
    select("scaler-sel").disabled = false;
    el("export-res-select").dataset.explicitCustom = "1";
    updateActionButtons();
    deps.paintCropOverlay();
    void reqPreview();
    updateDirty();
  }

  function syncResolutionToClip(forceSourceValue?: boolean): void {
    const path = session.selPath;
    const clip = path ? session.clips[path] : undefined;
    if (!clip || !clip.probed || !clip.probeData) return;
    if (forceSourceValue || input("use-source-res").checked) {
      input("res-w").value = String(clip.probeData.width || 1920);
      input("res-h").value = String(clip.probeData.height || 1080);
    } else if (input("res-mode").value === "short_side") {
      // the size this video gets, which Custom starts from
      const size = InspectorUi.shortSideSize(
        clip.probeData.width || 1920,
        clip.probeData.height || 1080,
        Number(input("res-short").value) || 1080,
      );
      input("res-w").value = String(size.width);
      input("res-h").value = String(size.height);
    }
  }

  function onUseSourceFps(): void {
    el("export-fps-select").dataset.explicitCustom = "";
    if (input("use-source-fps").checked) syncFpsToClip(true);
    void reqPreview();
    updateDirty();
  }

  function onFpsSlider(value: string): void {
    input("use-source-fps").checked = false;
    input("fps-val").value = value;
    input("fps-slider").value = value;
    updateActionButtons();
    void reqPreview();
    updateDirty();
  }

  function syncFpsToClip(forceSourceValue?: boolean): void {
    const path = session.selPath;
    const clip = path ? session.clips[path] : undefined;
    if (!clip || !clip.probed || !clip.probeData) return;
    const native = Number(clip.probeData.fps) || 30;
    input("fps-slider").max = String(native);
    let cur =
      forceSourceValue || input("use-source-fps").checked
        ? native
        : Number(input("fps-val").value) || native;
    if (cur > native) cur = native;
    input("fps-slider").value = String(cur);
    input("fps-val").value = String(cur);
  }

  function onKeepAudio(): void {
    input("audio-br").disabled = input("keep-audio").checked;
    void reqPreview();
    updateDirty();
  }

  function onTwoPassChange(): void {
    void reqPreview();
    updateDirty();
  }

  function toggleAdvanced(): void {
    const section = el("adv-sec");
    const open = section.classList.contains("hid");
    section.classList.toggle("hid", !open);
    el("adv-toggle").setAttribute("aria-expanded", String(open));
  }

  // the encoder Auto will really use: with a cap it skips the ones that can't keep it
  function autoChoices(): Readonly<Record<string, string>> {
    return maxBitrateUsed() > 0 && Object.keys(autoEncodersCapped).length ? autoEncodersCapped : autoEncoders;
  }

  function chipChoices(): string[] {
    return platformCapabilities ? encodersForPlatform(availEncoders(), platformCapabilities) : availEncoders();
  }

  function paintEncoderChips(): void {
    const current = select("enc-sel").value;
    const now = resolvedEncoder(current, autoChoices());
    const codec = encoderCodec(now);
    const place = encoderPlace(now);
    const nextCodec = chipEncoder(current, "codec", chipChoices(), autoChoices());
    const otherCodec = nextCodec ? encoderCodec(nextCodec) : "another codec";
    const otherPlace = place === "CPU" ? "GPU" : "CPU";
    const paint = (id: string, chip: "codec" | "place", label: string, use: string, missing: string) => {
      const button = el<HTMLButtonElement>(id);
      const target = chipEncoder(current, chip, chipChoices(), autoChoices());
      button.textContent = label;
      button.disabled = !target;
      button.title = target ? use : missing;
      button.setAttribute("aria-label", `${chip === "codec" ? "Codec" : "Runs on the"} ${label}. ${target ? use : missing}`);
    };
    paint("enc-codec", "codec", codec, `Use ${otherCodec}`, `No other codec for the ${place} was found`);
    paint("enc-place", "place", place, `Use the ${otherPlace}`, `No ${codec} encoder for the ${otherPlace} was found`);
  }

  function onEncoderChip(chip: string): void {
    if (chip !== "codec" && chip !== "place") return;
    const target = chipEncoder(select("enc-sel").value, chip, chipChoices(), autoChoices());
    if (!target) return;
    select("enc-sel").value = target;
    // the select's own change path repaints its trigger and runs onEncChange
    select("enc-sel").dispatchEvent(new Event("change", { bubbles: true }));
  }

  function onEncChange(): void {
    updatePresetOptions();
    if (select("enc-sel").value === "auto_compression") {
      input("two-pass").checked = true;
      select("preset-sel").value = "veryslow";
    }
    updateTuneOptions();
    updateRcOpts();
    paintGoal(true);
    void reqPreview();
    updateDirty();
  }

  function onRcChange(): void {
    updateRcVis();
    void reqPreview();
    updateDirty();
  }

  function updateEncoderOptions(): void {
    const caps = platformCapabilities;
    populateEncoderSelect(
      select("enc-sel"),
      caps ? encodersForPlatform(availEncoders(), caps) : availEncoders(),
      caps ? supportsHardwareEncoders(caps) : true,
      caps?.platform,
    );
  }

  function updateTuneOptions(): void {
    populateTuneSelect(select("tune-sel"), select("enc-sel").value);
  }

  function updatePresetOptions(): void {
    populatePresetSelect(select("preset-sel"), select("enc-sel").value, select("speed-sel").value);
  }

  function onSpeedChange(): void {
    select("preset-sel").value = nativePresetForSpeed(
      select("speed-sel").value,
      select("enc-sel").value,
    );
    void reqPreview();
    updateDirty();
  }

  function onNativePresetChange(): void {
    syncSpeedFromPreset();
    void reqPreview();
    updateDirty();
  }

  function syncSpeedFromPreset(): void {
    select("speed-sel").value = speedForNativePreset(select("preset-sel").value);
  }

  function updateRcOpts(): void {
    populateRateControlSelect(select("rc-sel"), workflowName(), select("enc-sel").value);
    updateRcVis();
  }

  function updateRcVis(): void {
    const rc = select("rc-sel").value;
    const up = wf === 1;
    const quality = up && (rc === "CRF" || rc === "CQ");
    el("rate-control-row").classList.toggle("hid", !up);
    el("quality-row").classList.toggle("hid", !quality);
    el("quality-label").textContent = rc === "CRF" ? "CRF value" : "CQ value";
    el("br-row").classList.toggle("hid", !(up && (rc === "CBR" || rc === "VBR")));
    el("tune-row").classList.toggle("hid", !(up && isCpuEncoder(select("enc-sel").value)));
  }

  function chosenEncoder(): string {
    return platformCapabilities
      ? encoderForPlatform(select("enc-sel").value, platformCapabilities)
      : select("enc-sel").value;
  }

  function maxBitrateState() {
    return maxBitrateRow({
      workflow: workflowName(),
      goal,
      rateControl: (select("rc-sel").value as RateControlDisplay) || "CBR",
      encoder: chosenEncoder(),
    });
  }

  function maxBitrateUsed(): number {
    return maxBitrateState().enabled ? maxBitrateMbps : 0;
  }

  function tenBitUsed(): boolean {
    const encoder = chosenEncoder();
    return tenBitWanted && tenBitRow(encoder, tenBitSupport.get(encoder)).enabled;
  }

  function paintNote(id: string, text: string): void {
    el(id).textContent = text;
    el(id).classList.toggle("hid", !text);
  }

  function paintEncodingExtras(): void {
    const cap = maxBitrateState();
    const field = input("max-bitrate");
    field.disabled = !cap.enabled;
    field.placeholder = cap.placeholder;
    if (document.activeElement !== field) field.value = cap.enabled ? formatMbps(maxBitrateMbps) : "";
    paintNote("max-bitrate-note", cap.note);
    const encoder = chosenEncoder();
    const tenBit = tenBitRow(encoder, tenBitSupport.get(encoder));
    input("ten-bit").disabled = !tenBit.enabled;
    input("ten-bit").checked = tenBit.enabled && tenBitWanted;
    paintNote("ten-bit-note", tenBit.note);
    if (tenBit.enabled && tenBitWanted) void askTenBit(encoder);
  }

  // the switch stays on while the encoder is asked; a no turns it off and says why
  async function askTenBit(encoder: string): Promise<void> {
    if (tenBitAsked.has(encoder)) return;
    tenBitAsked.add(encoder);
    const result = await client().checkTenBit(encoder);
    // a failed request isn't a no, and the plan still refuses what the encoder can't do
    if (!result.ok) return;
    tenBitSupport.set(encoder, result.value.ten_bit);
    if (result.value.ten_bit) return;
    syncExportSummary();
    void reqPreview();
    updateDirty();
  }

  function onMaxBitrate(): void {
    maxBitrateMbps = parseMaxBitrate(input("max-bitrate").value);
    input("max-bitrate").value = formatMbps(maxBitrateMbps);
    syncExportSummary();
    void reqPreview();
    updateDirty();
  }

  function onTenBit(): void {
    tenBitWanted = input("ten-bit").checked;
    syncExportSummary();
    void reqPreview();
    updateDirty();
  }

  function gateTwoPass(): void {
    const can = twoPassEligible(workflowName(), select("enc-sel").value);
    const quality = (wf === 0 || wf === 3) && goal === "quality";
    input("two-pass").disabled = !can || quality;
    el("two-pass-note").textContent = quality
      ? "Two-pass is used only with Size."
      : "Two-pass is available only for software compression.";
    el("two-pass-note").classList.toggle("hid", (can && !quality) || wf === 1);
    if (!can) input("two-pass").checked = false;
  }

  function readForm(): ExportFormState {
    return {
      workflow: workflowName(),
      profileId: select("prof-sel").value,
      goal,
      targetSizeMb: parseInt(input("sz-slider").value, 10) || 0,
      qualityLevel: qualityLevel(),
      resolutionMode: resolutionMode(),
      customWidth: parseInt(input("res-w").value, 10) || 0,
      customHeight: parseInt(input("res-h").value, 10) || 0,
      shortSide: parseInt(input("res-short").value, 10) || 0,
      scaler: select("scaler-sel").value,
      useSourceFps: input("use-source-fps").checked,
      customFps: Number(input("fps-val").value),
      frameBlending: blending.read(),
      lut: lut.read(),
      keepAudio: input("keep-audio").checked,
      audioBitrateKbps: parseInt(input("audio-br").value, 10) || 0,
      twoPass: input("two-pass").checked,
      encoder: platformCapabilities
        ? encoderForPlatform(select("enc-sel").value, platformCapabilities)
        : select("enc-sel").value,
      preset: select("preset-sel").value,
      rateControl: (select("rc-sel").value as RateControlDisplay) || "CBR",
      qualityValue: parseInt(input("quality-val").value, 10) || 0,
      bitrateKbps: parseInt(input("br-val").value, 10) || 0,
      tune: select("tune-sel").value,
      maxBitrateMbps: maxBitrateUsed(),
      tenBit: tenBitUsed(),
      keyframeSeconds: Number(select("keyframe-sel").value) || 0,
    };
  }

  function resolutionMode(): ExportFormState["resolutionMode"] {
    const mode = input("res-mode").value;
    return mode === "custom" || mode === "short_side" ? mode : "source";
  }

  function buildRequest(source: string, requestId?: number): Record<string, unknown> {
    const form = readForm();
    const clip = session.clips[source];
    let segments: { start: number; end: number; timeline_start?: number }[] | null = null;
    let transform: CropTransform | null = null;
    let audioPayload: Record<string, unknown> | null = null;
    if (clip) {
      const full = num(clip.probeData?.duration) || 0;
      const edited =
        (clip.segments && clip.segments.length) ||
        clip.trimStart != null ||
        clip.trimEnd != null;
      if (full > 0 && edited) {
        segments = SegmentEditing.exportSegments(SegmentEditing.segmentsForClip(clip, full));
      }
      const profile = selectedProfile();
      if (clip.transformOverride || !profile || !profile.transform_intent) {
        transform = deps.cropTransformForRequest(clip);
      }
      audioPayload = deps.audioRequestPayload(clip);
    }
    return withMotionade(buildPlanRequest(form, {
      source,
      ...(requestId !== undefined ? { requestId } : {}),
      segments,
      transform,
      audioPayload,
      ...(platformCapabilities ? { platformCapabilities } : {}),
    }));
  }

  function record(value: unknown): value is Record<string, unknown> {
    return typeof value === "object" && value !== null && !Array.isArray(value);
  }

  // a Motionade export is a Compress export with Motionade's stages, which blend for it
  function withMotionade(request: Record<string, unknown>): Record<string, unknown> {
    if (wf !== 3) return request;
    const { frame_blending: _blending, ...rest } = request;
    return { ...rest, motionade: motionade.read() };
  }

  // shown under Target size while it applies to the selected video; returns the message shown
  function paintSizeProblem(): string {
    const message = sizeProblem && sizeProblem.path === session.selPath ? sizeProblem.message : "";
    const line = el("sz-error");
    if (line.textContent !== message) line.textContent = message;
    line.hidden = !message;
    return message;
  }

  function setSizeProblem(path: string | null, message: string): void {
    const next = path && message ? { path, message } : null;
    if (next?.path === sizeProblem?.path && next?.message === sizeProblem?.message) return;
    sizeProblem = next;
    updateActionButtons();
  }

  // the selected video's plan notes, shown under the profile card; nothing shows while it is replanned
  function paintPlanWarnings(plan: unknown, path: string | null = null): void {
    const list = el("export-plan-warnings");
    const warnings = planWarnings(plan);
    warningsPath = warnings.length ? path : null;
    list.replaceChildren(...warnings.map((warning) => {
      const item = document.createElement("li");
      item.textContent = warning;
      return item;
    }));
    list.hidden = !warnings.length;
  }

  async function reqPreview(): Promise<void> {
    if (wf === 2) { cutting.refresh(); return; }
    const path = session.selPath;
    const clip = path ? session.clips[path] : undefined;
    paintPlanWarnings(null);
    if (!clip || !clip.probed) {
      setSizeProblem(null, "");
      estimateRequest = null;
      refreshEstimate();
      return;
    }
    if (!videoSettingsValid() || !lut.valid()) {
      setSizeProblem(null, "");
      estimateRequest = null;
      refreshEstimate();
      clip.planData = null;
      // settings that can't be planned have no estimate, so no placeholder waits for one
      clip._hadEstimate = false;
      delete clip._previewRequestId;
      return;
    }
    const settingsKey = JSON.stringify(withMotionade(buildPlanRequest(readForm(), { source: "" })));
    if (settingsKey !== previewSettingsKey) {
      // export controls apply to every video, including plans still being calculated
      for (const video of Object.values(session.clips)) {
        video.planData = null;
        delete video._previewRequestId;
      }
      previewSettingsKey = settingsKey;
      // an estimate for the old settings would be wrong, so rows drop it until the new plan lands
      deps.renderClips?.();
    }
    const requestId = (previewRequestId += 1);
    clip._previewRequestId = requestId;
    clip.planData = null;
    deps.paintCropOverlay();
    const req = buildRequest(path as string, requestId);
    estimateRequest = { path: path as string, request: req as PlanRequest };
    refreshEstimate();
    try {
      const r = await legacyBackendResult(client().createPlan(req as never));
      const data = r.data as Record<string, unknown> | undefined;
      if (session.selPath === path && clip._previewRequestId === requestId) {
        const message = r.ok ? "" : r.error ?? "Could not prepare these settings.";
        const field = r.details?.field;
        lut.setBackendError(field === "lut" ? message : "");
        blending.setBackendError(field === "frame_blending" ? message : "");
        motionade.setBackendError(field === "motionade" ? message : "");
        setSizeProblem(path, field === "target_size" ? message : "");
        const generalError = el("export-plan-error");
        generalError.textContent =
          field === "lut" || field === "frame_blending" || field === "target_size" || field === "motionade" ? "" : message;
        generalError.hidden = !generalError.textContent;
        if (!r.ok) {
          clip._hadEstimate = false;
          deps.renderClips?.();
          // settings the planner turns down can't be encoded either
          estimateRequest = null;
          refreshEstimate();
        }
      }
      if (
        r.ok &&
        data &&
        session.clips[path as string] === clip &&
        clip._previewRequestId === requestId &&
        r._request_id === requestId
      ) {
        clip.planData = data;
        if (session.selPath !== path) return;
        motionade.setPreview(record(data["motionade"]) ? data["motionade"] as MotionadePreview : null);
        paintPlanWarnings(data, path);
        syncExportSummary();
        deps.renderClips?.();
        deps.paintCropOverlay();
        void planLibrary();
      }
    } catch {
      /* preview failures are non-fatal */
    }
  }

  // one plan at a time, after the selected video's; a newer run or changed settings retire an older one
  let libraryPlanRun = 0;

  async function planLibrary(): Promise<void> {
    if (wf === 2 || !videoSettingsValid() || !lut.valid()) return;
    const run = (libraryPlanRun += 1);
    const settingsKey = previewSettingsKey;
    for (const path of session.clipOrder.slice()) {
      if (run !== libraryPlanRun || wf === 2 || settingsKey !== previewSettingsKey) return;
      const clip = session.clips[path];
      if (!clip || path === session.selPath || !clip.probed || clip.error || clip.planData) continue;
      const requestId = (previewRequestId += 1);
      clip._previewRequestId = requestId;
      try {
        const r = await legacyBackendResult(client().createPlan(buildRequest(path, requestId) as never));
        if (
          r.ok &&
          r.data &&
          settingsKey === previewSettingsKey &&
          session.clips[path] === clip &&
          clip._previewRequestId === requestId &&
          r._request_id === requestId
        ) {
          clip.planData = r.data as Record<string, unknown>;
          deps.renderClips?.();
        }
      } catch {
        // a row without an estimate still lists fine
      }
    }
  }

  function previewMixRequest(source: string): PlanRequest | null {
    const clip = session.clips[source];
    if (!clip?.probed) return null;
    const request = wf === 2 ? cutRequest(clip) : buildRequest(source);
    return isJsonObject(request) ? request : null;
  }

  function reqPreviewAndDirty(): void {
    void reqPreview();
    updateDirty();
  }

  // the bar's export status already shows how far it is; the button only says where it went, so it
  // keeps one label and one width however the export moves on
  function showQueuedState(button: HTMLButtonElement, clip: EditorClip): string {
    const status = queuedVideoLabel(clip._queueState, clip._statusText, clip._progress, clip._progressIndeterminate);
    button.disabled = false;
    button.dataset.queued = "true";
    button.dataset.tip = "Show in Exports";
    button.setAttribute("aria-label", `${status}. Show in Exports`);
    return "In Exports";
  }

  function clearQueuedState(button: HTMLButtonElement): void {
    if (button.dataset.queued !== "true") return;
    delete button.dataset.queued;
    delete button.dataset.tip;
    button.removeAttribute("aria-label");
  }

  function closeExportMenu(): void {
    document.querySelector<HTMLDetailsElement>("#export-go .export-actions")?.removeAttribute("open");
  }

  async function compressOne(): Promise<void> {
    const selected = session.selPath ? session.clips[session.selPath] : undefined;
    if (selected && isQueueActive(selected._queueState)) {
      deps.showExport?.(selected._queueItemId ?? "");
      return;
    }
    if (wf === 2) { await cutting.exportCuts(); return; }
    await enqueueSelected(false);
  }

  async function compressCopy(): Promise<void> {
    closeExportMenu();
    if (wf === 2) return;
    await enqueueSelected(true);
  }

  // the request carries the Quality estimate made for these exact settings, so the backend can
  // tell whether the file fits on its drive; allow_low_space is the answer Export anyway
  function exportRequest(path: string, allowLowSpace: boolean): Record<string, unknown> {
    const request = buildRequest(path);
    const estimate = estimates.sizeFor(request as PlanRequest);
    return {
      ...request,
      ...(estimate ? { expected_size_bytes: estimate } : {}),
      ...(allowLowSpace ? { allow_low_space: true } : {}),
    };
  }

  // the export won't fit where it saves: pick another folder, or export anyway. Returns false
  // when the refusal carries no sizes, so it is reported like any other
  function askAboutSpace(details: unknown, again: (allowLowSpace: boolean) => Promise<void>): boolean {
    const space = lowSpaceOf(details);
    if (!space) return false;
    const { title, body } = lowSpaceQuestion(space);
    confirmToast(body, () => void changeFolderThen(() => again(false)), {
      title,
      confirmLabel: "Change folder…",
      cancelLabel: "Export anyway",
    }, { onCancel: () => void again(true), focusConfirm: true });
    return true;
  }

  // the folder is the export folder in Settings, so later exports don't run into the same drive
  async function changeFolderThen(again: () => Promise<void>): Promise<void> {
    const picked = await legacyBackendResult(client().pickFolder());
    if (!(picked.ok && typeof picked.path === "string" && picked.path)) return;
    const patch = { output_location: "folder", output_dir: picked.path };
    const saved = await legacyBackendResult(client().saveSettings(patch as never));
    if (!saved.ok) {
      toast(withReason("Couldn’t change the export folder.", saved.error), "err");
      return;
    }
    Object.assign(appSettings(), patch);
    toast(`Exports now go to ${picked.path}.`, "info");
    await again();
  }

  async function enqueueSelected(copy: boolean, allowLowSpace = false): Promise<void> {
    if (enqueueing) return;
    if (!lut.valid() || !blending.reportValidity() || !videoSettingsValid()) return;
    const path = session.selPath;
    const clip = path ? session.clips[path] : undefined;
    if (!clip) {
      toast("Select a video first.", "err");
      return;
    }
    if (!isProbeReady(clip)) {
      toast(clip.error
        ? `Tuck can’t read “${clip.name}”. Select Retry on it in the Library, then export.`
        : `“${clip.name}” is still being read. Export it once it’s ready.`, "err");
      return;
    }
    await whileEnqueueing(async () => {
      const r = await legacyBackendResult(
        client().enqueueWithOptions(exportRequest(clip.path, allowLowSpace) as never),
      );
      if (!r.ok && r.code === "LOW_SPACE" && askAboutSpace(r.details, (allow) => enqueueSelected(copy, allow))) return;
      if (!r.ok && r.code === "BACKEND_TIMEOUT") {
        // the request may still have reached the queue, so it is checked before being called a failure
        await deps.pollQueue();
        if (!isQueueActive(clip._queueState)) {
          toast(`Tuck didn’t hear back about “${clip.name}”, and it isn’t in Exports yet. Check Exports before exporting it again.`, "err");
        }
        return;
      }
      if (r.ok && typeof r.item_id === "string") deps.singleExportQueued?.(r.item_id);
      if (!r.ok) toast(withReason(`Couldn’t add “${clip.name}” to Exports.`, r.error), "err");
      else if (copy) toast(`Added another copy of “${clip.name}”. It gets its own file name.`, "info");
    });
    void deps.pollQueue();
  }

  async function whileEnqueueing(request: () => Promise<void>): Promise<void> {
    enqueueing = true;
    const focused = document.activeElement;
    const timer = setTimeout(() => {
      enqueueBusyShown = true;
      updateActionButtons();
    }, ENQUEUE_BUSY_DELAY_MS);
    try {
      await request();
    } finally {
      clearTimeout(timer);
      const wasShown = enqueueBusyShown;
      enqueueing = false;
      enqueueBusyShown = false;
      updateActionButtons();
      // disabling the button dropped its focus; give it back so keyboard users stay in place
      if (wasShown && focused instanceof HTMLElement && focused.isConnected && document.activeElement === document.body) {
        focused.focus();
      }
    }
  }

  // the backend names each file in its reasons; a long list is cut short rather than flooding
  function enqueueReasons(errors: readonly string[]): string {
    const shown = errors.slice(0, 2).map(reasonSentence).join(" ");
    const more = errors.length - 2;
    return more > 0 ? `${shown} And ${more} more.` : shown;
  }

  function exportVerb(): string {
    return wf === 1 ? "Upscale" : wf === 2 || wf === 3 ? "Export" : "Compress";
  }

  // how many segments an export of this video holds, as the request sends them
  function segmentCount(path: string): number {
    const segments = buildRequest(path)["segments"];
    return Array.isArray(segments) ? segments.length : 0;
  }

  // the selected segment, counted from one
  function selectedPart(count: number): number {
    const clip = session.selPath ? session.clips[session.selPath] : null;
    const index = clip && Number.isInteger(clip.activeSegment) ? Number(clip.activeSegment) : 0;
    return Math.min(count, Math.max(0, index) + 1);
  }

  // the size a Size export aims for ("10 MB"), or empty for the other goals and tasks
  function sizeGoal(): string {
    if ((wf !== 0 && wf !== 3) || !session.selPath) return "";
    const request = buildRequest(session.selPath);
    const method = request["rate_control_method"];
    const bytes = Number(request["target_size_bytes"]);
    if (method === "crf" || method === "cq" || !(bytes > 0)) return "";
    return `${Number((bytes / 1048576).toFixed(1))} MB`;
  }

  // each file of a Size export gets the whole size, which the count in the label doesn't say
  function sizeEach(): string {
    const goal = sizeGoal();
    return goal ? `, ${goal} each` : "";
  }

  // the lines for this video's segments head the menu, and show only when there's more than one
  function paintSegmentLines(disabled: boolean): void {
    const one = el<HTMLButtonElement>("btn-segment");
    const each = el<HTMLButtonElement>("btn-each");
    const count = session.selPath ? segmentCount(session.selPath) : 0;
    const verb = exportVerb();
    one.hidden = each.hidden = count < 2;
    if (count >= 2) {
      one.textContent = `${verb} segment S${selectedPart(count)}`;
      each.textContent = `${verb} as ${count} files`;
      each.dataset.tip = `One file per segment${sizeEach()}`;
    }
    one.disabled = each.disabled = disabled;
    el("export-video-sep").hidden = one.hidden && each.hidden && el("btn-copy").hidden;
  }

  function compareRequest(): PlanRequest | null {
    if (wf === 2) return null;
    const clip = session.selPath ? session.clips[session.selPath] : null;
    if (!clip || !isProbeReady(clip) || !blending.valid() || !lut.valid() || !videoSettingsValid()) return null;
    return buildRequest(clip.path) as PlanRequest;
  }

  function compareGoal(): "size" | "quality" {
    return goal === "quality" ? "quality" : "size";
  }

  function compareAim(): string {
    if (wf === 3 && goal === "quality") return qualityText(select("enc-sel").value, qualityLevel());
    return sizeGoal();
  }

  async function exportSelectedSegment(): Promise<void> {
    const count = session.selPath ? segmentCount(session.selPath) : 0;
    if (count >= 2) await exportSegments([selectedPart(count)]);
  }

  async function exportEachSegment(): Promise<void> {
    const count = session.selPath ? segmentCount(session.selPath) : 0;
    if (count >= 2) await exportSegments(Array.from({ length: count }, (_, index) => index + 1));
  }

  // one export per part, in timeline order. Each gets the whole Size goal, and none carries the
  // timeline's Quality estimate, which is for all of it
  async function exportSegments(parts: readonly number[], allowLowSpace = false): Promise<void> {
    closeExportMenu();
    if (wf === 2) { await cutting.exportParts(parts); return; }
    if (enqueueing || !parts.length) return;
    if (!lut.valid() || !blending.reportValidity() || !videoSettingsValid()) return;
    const clip = session.selPath ? session.clips[session.selPath] : undefined;
    if (!clip || !isProbeReady(clip)) return;
    const count = segmentCount(clip.path);
    if (parts.some((part) => part < 1 || part > count)) return;
    const base = buildRequest(clip.path);
    const requests = parts.map((part) => ({
      ...base,
      segment_part: part,
      ...(allowLowSpace ? { allow_low_space: true } : {}),
    }));
    const what = parts.length === 1 ? `S${parts[0]} of “${clip.name}”` : `the segments of “${clip.name}”`;
    await whileEnqueueing(async () => {
      const r = await legacyBackendResult(client().enqueueBatch(requests as never));
      if (!r.ok && r.code === "LOW_SPACE" && askAboutSpace(r.details, (allow) => exportSegments(parts, allow))) return;
      const errors = toStringArray(r.errors);
      if (!r.ok && r.code === "BACKEND_TIMEOUT") {
        await deps.pollQueue();
        toast(`Tuck didn’t hear back about ${what}. Look in Exports before exporting again.`, "err");
        return;
      }
      if (!r.ok) {
        toast(errors.length
          ? `Couldn’t add ${what} to Exports. ${enqueueReasons(errors)}`
          : withReason(`Couldn’t add ${what} to Exports.`, r.error), "err");
      } else if (errors.length) {
        toast(`${errors.length} of ${parts.length} segments weren’t added to Exports. ${enqueueReasons(errors)}`, "err");
      }
    });
    void deps.pollQueue();
  }

  async function compressAll(): Promise<void> {
    closeExportMenu();
    await exportVideos(deps.orderedClipKeys());
  }

  async function exportChosen(paths: readonly string[]): Promise<void> {
    await exportVideos(paths);
  }

  // every video given, in Library order, the way Compress all sends them: unreadable ones are
  // skipped and named, and ones already in Exports aren't queued twice
  async function exportVideos(paths: readonly string[], allowLowSpace = false): Promise<void> {
    if (wf === 2) { await cutting.exportCuts(paths); return; }
    if (enqueueing) return;
    if (!lut.valid() || !blending.reportValidity() || !videoSettingsValid()) return;
    const readiness = exportReadiness(paths);
    if (!readiness.ready.length && !readiness.loading.length && !readiness.failed.length) {
      toast("Add videos first.", "err");
      return;
    }
    if (readiness.loading.length) {
      toast("Some videos are still being read. Export them all once they’re ready.", "err");
      return;
    }
    if (!readiness.ready.length) {
      toast(`Tuck can’t read ${namedVideos(readiness.failed)}. Retry in the Library, or remove ${readiness.failed.length === 1 ? "it" : "them"}.`, "err");
      return;
    }
    // videos that can't be read are skipped; the note under the button already says which.
    // videos already waiting or exporting are skipped too, so Compress all never doubles them
    const alreadyQueued = readiness.ready.filter((path) => isQueueActive(session.clips[path]?._queueState));
    const toQueue = readiness.ready.filter((path) => !alreadyQueued.includes(path));
    if (!toQueue.length) {
      toast(alreadyQueued.length === 1 ? "That video is already in Exports." : "These videos are already in Exports.", "info");
      return;
    }
    const requests = toQueue.map((path) => exportRequest(session.clips[path]!.path, allowLowSpace) as never);
    await whileEnqueueing(async () => {
      const r = await legacyBackendResult(client().enqueueBatch(requests));
      if (!r.ok && r.code === "LOW_SPACE" && askAboutSpace(r.details, (allow) => exportVideos(paths, allow))) return;
      const errors = toStringArray(r.errors);
      if (!r.ok && r.code === "BACKEND_TIMEOUT") {
        await deps.pollQueue();
        const arrived = toQueue.filter((path) => isQueueActive(session.clips[path]?._queueState)).length;
        if (arrived < toQueue.length) {
          toast(`Tuck didn’t hear back. ${arrived} of ${toQueue.length} videos are in Exports. Look there before exporting the rest again.`, "err");
        }
        return;
      }
      if (!r.ok) {
        toast(errors.length
          ? `No videos were added to Exports. ${enqueueReasons(errors)}`
          : withReason("Couldn’t add the videos to Exports.", r.error), "err");
      } else if (errors.length) {
        toast(`${errors.length} of ${requests.length} videos weren’t added to Exports. ${enqueueReasons(errors)}`, "err");
      } else if (alreadyQueued.length) {
        const added = requests.length;
        toast(`Added ${added} ${added === 1 ? "video" : "videos"}. ${alreadyQueued.length} ${alreadyQueued.length === 1 ? "was" : "were"} already in Exports.`, "info");
      }
    });
    void deps.pollQueue();
  }

  function currentProfileName(): string {
    const sel = select("prof-sel");
    const label = sel.selectedOptions[0]?.textContent ?? "";
    return label.split(" (")[0]!.trim();
  }

  function profilePayload(name: string): Record<string, unknown> {
    const clip = session.selPath ? session.clips[session.selPath] : null;
    const payload = buildProfilePayload(readForm(), {
      name,
      currentProfile: selectedProfile(),
      clip: clip
        ? {
            cropAspect: clip.cropAspect,
            rotation: clip.rotation,
            sizingMode: clip.sizingMode,
            transformIntentTouched: clip.transformIntentTouched,
          }
          : null,
      ...(platformCapabilities ? { platformCapabilities } : {}),
    });
    // a profile saved in Motionade keeps its stages, and blends with them only
    if (wf !== 3) return payload;
    const blend = payload["frame_blending"];
    return { ...payload, frame_blending: { ...(record(blend) ? blend : {}), enabled: false }, motionade: motionade.read() };
  }

  async function saveProfileChanges(): Promise<void> {
    if (!lut.valid() || !blending.reportValidity() || !videoSettingsValid()) return;
    const pid = select("prof-sel").value;
    if (!pid) {
      toast("Select a profile.", "err");
      return;
    }
    const name = currentProfileName();
    const r = await legacyBackendResult(client().updateProfile(pid, profilePayload(name) as never));
    if (r.ok) {
      const clip = session.selPath ? session.clips[session.selPath] : null;
      if (clip) {
        clip.transformOverride = false;
        clip.transformIntentTouched = false;
      }
      await loadSettings();
      snapProf();
      toast(`Changes saved to "${name}".`, "ok");
    } else {
      toast(withReason(`Couldn’t save changes to “${name}”.`, r.error), "err");
    }
  }

  // a name typed and then dismissed with Escape or a click outside is kept for next time;
  // only Cancel or a successful save clears it
  let profileNameDraft = "";

  function saveProfileAs(): Promise<void> {
    let cancelled = false;
    showMod(
      `<h2 id="sp-title">Save profile as</h2>
    <div>
      <label for="sp-name">Profile name</label>
      <input type="text" id="sp-name" placeholder="My profile" autocomplete="off">
      <p class="mod-field-error" id="sp-error" hidden></p>
    </div>
    <div class="confirm-actions">
      <button type="button" class="btn2" id="sp-cancel">Cancel</button>
      <button type="button" class="btn1" id="sp-save">Save</button>
    </div>`,
      {
        labelledBy: "sp-title",
        onClose: () => {
          profileNameDraft = cancelled ? "" : byId<HTMLInputElement>("sp-name")?.value ?? "";
        },
      },
    );
    const nameInput = byId<HTMLInputElement>("sp-name");
    if (nameInput) {
      nameInput.value = profileNameDraft;
      nameInput.select();
      nameInput.addEventListener("keydown", (event) => {
        if (event.key === "Enter") void doSaveAs();
      });
      nameInput.addEventListener("input", () => showNameError(""));
    }
    byId("sp-cancel")?.addEventListener("click", () => {
      cancelled = true;
      closeMod();
    });
    byId("sp-save")?.addEventListener("click", () => void doSaveAs());
    return Promise.resolve();
  }

  function showNameError(message: string): void {
    const error = byId("sp-error");
    const nameInput = byId<HTMLInputElement>("sp-name");
    if (!error || !nameInput) return;
    error.textContent = message;
    error.hidden = !message;
    if (message) {
      nameInput.setAttribute("aria-invalid", "true");
      nameInput.setAttribute("aria-describedby", "sp-error");
    } else {
      nameInput.removeAttribute("aria-invalid");
      nameInput.removeAttribute("aria-describedby");
    }
  }

  async function doSaveAs(): Promise<void> {
    if (!lut.valid() || !blending.reportValidity() || !videoSettingsValid()) return;
    const name = (byId<HTMLInputElement>("sp-name")?.value ?? "").trim();
    if (!name) {
      showNameError("Enter a name for the profile.");
      byId<HTMLInputElement>("sp-name")?.focus();
      return;
    }
    closeMod();
    const r = await legacyBackendResult(client().createProfile(profilePayload(name) as never));
    if (r.ok) {
      profileNameDraft = "";
      forgetImport();
      await loadSettings();
      snapProf();
      toast(`Profile saved as “${name}”.`, "ok");
    } else {
      toast(withReason(`Couldn’t save “${name}”.`, r.error), "err");
    }
  }

  function profileControlState(): Record<string, string | number | boolean> {
    const clip = session.selPath ? session.clips[session.selPath] : undefined;
    const value = (id: string): string => byId<HTMLInputElement | HTMLSelectElement>(id)?.value ?? "";
    const checked = (id: string): boolean => byId<HTMLInputElement>(id)?.checked ?? false;
    // while size and frame rate follow the source they come from the video, not the profile
    // a short side gives each video its own width and height, so only the side counts
    const customSize = value("res-mode") === "custom";
    return {
      pid: value("prof-sel"),
      blending: JSON.stringify(blending.read()),
      motionade: wf === 3 ? JSON.stringify(motionade.read()) : "",
      lut: JSON.stringify(lut.read()),
      goal: wf === 0 || wf === 3 ? goal : "",
      size: value("sz-slider"),
      level: wf === 0 || wf === 3 ? String(qualityLevel()) : "",
      lm: qualityMethod(select("enc-sel").value),
      rm: value("res-mode"),
      rw: customSize ? value("res-w") : "",
      rh: customSize ? value("res-h") : "",
      rs: value("res-mode") === "short_side" ? value("res-short") : "",
      fps: checked("use-source-fps") ? "source" : value("fps-val"),
      ka: checked("keep-audio"),
      abr: value("audio-br"),
      tp: checked("two-pass"),
      pre: value("preset-sel"),
      sc: value("scaler-sel"),
      enc: value("enc-sel"),
      rc: value("rc-sel"),
      q: value("quality-val"),
      br: value("br-val"),
      tu: value("tune-sel"),
      mb: maxBitrateUsed(),
      tb: tenBitUsed(),
      kf: value("keyframe-sel"),
      aspect: clip?.cropAspect ?? "off",
      rotation: clip?.rotation ?? 0,
      sizing: clip?.sizingMode ?? "fit",
    };
  }

  function isProfileChanged(): boolean {
    return !!profileSnapshot && profileSnapshot !== JSON.stringify(profileControlState());
  }

  function updateDirty(): void {
    renderProfileCard();
    syncExportSummary();
  }

  const CODE_TASKS: Record<CodeTask, { index: number; tab: string; label: string }> = {
    compression: { index: 0, tab: "wf-c", label: "Compress" },
    upscale: { index: 1, tab: "wf-u", label: "Upscale" },
    motionade: { index: 3, tab: "wf-m", label: "Motionade" },
  };

  function codeTask(): CodeTask | null {
    return wf === 0 ? "compression" : wf === 1 ? "upscale" : wf === 3 ? "motionade" : null;
  }

  async function importSettings(): Promise<void> {
    closeProfileMenu(true);
    const picked = await client().pickImportFile(canImportSettings() ? "profile-settings" : "profiles");
    if (!picked.ok) {
      showImportError(picked.error.message);
      return;
    }
    if (!picked.value.path) return;
    await importSettingsFile(picked.value.path);
  }

  // a task hidden in Settings, or a build without Motionade, takes no settings from a drop
  function taskShown(tab: string): boolean {
    const button = el(tab);
    return !button.hidden && !button.classList.contains("user-hidden");
  }

  function canImportSettings(): boolean {
    return taskShown("wf-m");
  }

  // a recipe dropped on any task opens Motionade, so the card shows what came of it
  async function importSettingsFile(path: string): Promise<void> {
    if (isProfilePath(path)) {
      await importProfileFiles([path]);
      return;
    }
    if (!canImportSettings()) {
      showImportError("Motionade is unavailable or hidden in Settings.");
      return;
    }
    const result = await client().importMotionadeSettings(path);
    if (!result.ok) {
      showImportError(result.error.message);
      return;
    }
    const { file, source, settings, changes } = result.value;
    setWf(3);
    motionade.apply(motionadeFrom(settings));
    // Save as profile offers the file's name
    finishImport({ file, source, changes, task: 3 }, file.replace(/^\./, "").replace(/\.[^.]+$/, ""));
  }

  // a pasted code becomes a profile of its own and goes on the card, as a dropped profile file
  // does; an equal profile already here is chosen instead, and Undo takes a new one away again.
  // Gives why the code can't be added, or null once it is added or `current` says it's no longer wanted
  async function addCode(text: string, current: () => boolean): Promise<string | null> {
    const code = settingsCodeText(text) || text;
    const read = await client().importSettingsCode(code);
    if (!current()) return null;
    if (!read.ok) return read.error.message;
    const target = CODE_TASKS[read.value.task];
    if (!taskShown(target.tab)) return `This code is for ${target.label}, which is hidden in Settings.`;
    const before = select("prof-sel").value;
    // a Motionade code carries only Motionade's stages; the export settings come from the profile in use
    const result = await client().addSettingsCode(code, lastMotionade);
    if (!result.ok) return result.error.message;
    const { profile_id: pid, name, added, changes } = result.value;
    await reloadProfiles();
    useProfile(pid);
    const note = changes.length ? ` ${changes.join(" ")}` : "";
    if (!added) toast(`${name} is already in your profiles.${note}`, "ok");
    else toast(`Added ${name}.${note}`, "ok", { label: "Undo", run: () => void takeBackCode(pid, before) });
    return null;
  }

  async function takeBackCode(pid: string, before: string): Promise<void> {
    const removed = await client().deleteProfile(pid);
    if (!removed.ok) {
      toast(withReason("Couldn’t take the profile back.", removed.error), "err");
      return;
    }
    await reloadProfiles();
    if (before) useProfile(before);
  }

  let offeredCodeRun = 0;
  // Ctrl+V anywhere, a paste into the search and a dropped code add the code at once; one that
  // can't be added opens the menu with it in the field and says why there
  async function offerSettingsCode(code: string): Promise<void> {
    const run = ++offeredCodeRun;
    const refused = await addCode(code, () => run === offeredCodeRun);
    if (run !== offeredCodeRun) return;
    if (refused === null) {
      closeProfileMenu(profileMenu.contains(document.activeElement));
      return;
    }
    await deps.showProfileImport?.();
    if (run !== offeredCodeRun) return;
    openProfileMenu();
    if (profileMenu.hidden) {
      toast(refused, "err");
      return;
    }
    if (profileView !== "profiles") showProfilesView();
    cancelCodeImport();
    profileCodeInput.value = code.replace(/\r?\n/g, " ");
    syncCodeSubmit();
    showCodeError(refused);
    profileCodeInput.focus({ preventScroll: true });
  }

  // exported profile files dropped on Tuck join the profiles, and the first goes on the card
  async function importProfileFiles(paths: readonly string[]): Promise<void> {
    const added: string[] = [];
    let addedCount = 0;
    let refused = "";
    for (const path of paths) {
      const result = await client().importProfilesFromFile(path);
      const ids = result.ok && result.value.ok !== false ? result.value.profile_ids : null;
      if (Array.isArray(ids)) {
        added.push(...ids.filter((id): id is string => typeof id === "string"));
        const count = result.ok ? result.value.count : null;
        addedCount += typeof count === "number" ? count : ids.length;
      }
      else if (!refused) refused = result.ok ? String(result.value.error ?? "") : result.error.message;
    }
    if (added.length) {
      await reloadProfiles();
      const first = profiles().find((profile) => profile.profile_id === added[0]);
      useProfile(added[0] ?? "");
      const message = addedCount === 0
        ? added.length === 1 && first?.name ? `${first.name} is already in your profiles.` : "They're already in your profiles."
        : addedCount === 1 && added.length === 1 && first?.name
          ? `Added ${first.name}.`
          : `Added ${addedCount} ${addedCount === 1 ? "profile" : "profiles"}.`;
      toast(message, "ok");
    }
    if (refused) showImportError(refused);
  }

  function showImportError(message: string): void {
    importError = message;
    renderProfileCard();
    if (!el("prof-import-note").getClientRects().length) toast(message, "err");
  }

  function finishImport(next: NonNullable<typeof imported>, name: string): void {
    imported = next;
    importError = "";
    profileNameDraft = name;
    updateDirty();
    void reqPreview();
  }

  // the selected profile's unsaved values travel; other rows copy their saved profile
  async function copySettingsCode(button?: HTMLButtonElement, profileId?: string): Promise<void> {
    if (copyingProfile) return;
    copyingProfile = true;
    if (button) copyFeedback.start(button);
    try {
      const current = !profileId || (profileId === select("prof-sel").value && !imported && isProfileChanged());
      let made;
      if (current) {
        const task = codeTask();
        if (!task) return;
        const name = imported?.file ?? currentProfileName();
        const settings = task === "motionade" ? motionade.read() : profilePayload(name);
        made = await client().settingsCode(task, settings as unknown as JsonObject, name);
      } else made = await client().profileSettingsCode(profileId);
      const copied = made.ok ? await client().copyText(made.value.code) : made;
      if (!copied.ok) {
        toast(copied.error.message, "err");
        return;
      }
      if (button) copyFeedback.succeed(button);
      announce("Settings code copied.");
    } catch (error) {
      toast(error instanceof Error ? error.message : "Couldn’t copy the settings code. Try again.", "err");
    } finally {
      copyingProfile = false;
      if (button) copyFeedback.finish(button);
    }
  }

  function forgetImport(): void {
    imported = null;
    importError = "";
  }

  // the card's Discard and Save are for a profile's changes; an import offers Save as profile instead
  function showCardActions(importing: boolean): void {
    for (const button of el("prof-changed").querySelectorAll<HTMLElement>("button")) {
      button.hidden = (button.id === "prof-import-save") !== importing;
    }
  }

  // the card names the profile in use and says what it does, or what was changed from it
  function renderProfileCard(): void {
    const note = el("prof-import-note");
    note.textContent = importError;
    note.hidden = !importError;
    if (imported && imported.task === wf) {
      const from = {
        smoothie: "From smoothie",
        blur: "From blur",
        tuck: "From a Tuck export",
      }[imported.source];
      const count = imported.changes.length;
      el("prof-name").textContent = imported.file;
      el("prof-pick").setAttribute("aria-label", `Profile: ${imported.file}`);
      el("prof-card").classList.remove("changed");
      // what Tuck changed is counted on the card and named in its tooltip
      el("prof-sub").textContent = count ? `${from} · ${count} changed` : from;
      el("prof-sub").title = count ? imported.changes.join(" ") : from;
      showCardActions(true);
      el("prof-changed").hidden = false;
      return;
    }
    showCardActions(false);
    const profile = selectedProfile();
    const name = currentProfileName() || "No profile";
    const changed = !!profile && isProfileChanged();
    const changes = el("prof-changed");
    if (!profile) {
      changes.querySelector<HTMLButtonElement>('[data-action-click="encoding-reset-profile"]')!.hidden = true;
      changes.querySelector<HTMLButtonElement>('[data-action-click="encoding-save-profile"]')!.hidden = true;
    }
    const returnFocus = !changed && !!profile && changes.contains(document.activeElement);
    el("prof-name").textContent = name;
    el("prof-pick").setAttribute("aria-label", `Profile: ${name}`);
    el("prof-card").classList.toggle("changed", changed);
    const summary = changed
      ? profileChangeSummary(JSON.parse(profileSnapshot) as Record<string, unknown>, profileControlState())
      : profile ? profileSummary(profile, { includeTargetSize: false }) : "Current settings";
    el("prof-sub").textContent = changed ? "Unsaved changes" : summary.charAt(0).toUpperCase() + summary.slice(1);
    el("prof-sub").title = summary;
    changes.hidden = !changed && !!profile;
    if (returnFocus) el("prof-pick").focus({ preventScroll: true });
  }

  const profileMenu = el("prof-menu");
  const profileHeader = el("prof-card");
  const profilePick = el("prof-pick");
  const profileSearch = el<HTMLInputElement>("prof-search");
  const profileSearchRow = profileSearch.parentElement!;
  const profileList = profileMenu.querySelector<HTMLElement>(".profile-menu-list")!;
  const profileCodeForm = el<HTMLFormElement>("prof-code-form");
  const profileCodeInput = el<HTMLInputElement>("prof-code-input");
  const profileCodeSubmit = el<HTMLButtonElement>("prof-code-submit");
  const profileCodeError = el("prof-code-error");
  const copyFeedback = installCopyFeedback(profileMenu);
  let copyingProfile = false;
  let codeImportRun = 0;
  let codeImportBusy = false;
  // worked out when the menu opens; typing only filters these
  let profileGroups: ProfileMenuGroup<ProfileRecord>[] = [];

  function syncCodeSubmit(): void {
    profileCodeSubmit.disabled = codeImportBusy || !profileCodeInput.value.trim();
  }

  function clearCodeError(): void {
    profileCodeError.hidden = true;
    profileCodeError.textContent = "";
    profileCodeInput.removeAttribute("aria-invalid");
  }

  function cancelCodeImport(): void {
    codeImportRun++;
    codeImportBusy = false;
    profileCodeInput.disabled = false;
    profileCodeForm.removeAttribute("aria-busy");
    syncCodeSubmit();
  }

  function showCodeError(message: string): void {
    profileCodeError.textContent = message;
    profileCodeError.hidden = false;
    profileCodeInput.setAttribute("aria-invalid", "true");
  }

  async function importCode(): Promise<void> {
    const text = profileCodeInput.value;
    if (codeImportBusy || !text.trim()) return;
    const run = ++codeImportRun;
    // keep Escape in the menu while the field and Use are disabled
    if (profileCodeForm.contains(document.activeElement)) profileMenu.focus({ preventScroll: true });
    codeImportBusy = true;
    profileCodeInput.disabled = true;
    syncCodeSubmit();
    clearCodeError();
    profileCodeForm.setAttribute("aria-busy", "true");
    try {
      const refused = await addCode(text, () => run === codeImportRun);
      if (run !== codeImportRun) return;
      if (refused === null) {
        profileCodeInput.value = "";
        closeProfileMenu(true);
        return;
      }
      showCodeError(refused);
    } catch (error) {
      if (run !== codeImportRun) return;
      showCodeError(error instanceof Error ? error.message : "Couldn’t add this code. Copy it again.");
    } finally {
      if (run === codeImportRun) {
        codeImportBusy = false;
        profileCodeInput.disabled = false;
        syncCodeSubmit();
        profileCodeForm.removeAttribute("aria-busy");
        positionProfileMenu();
        if (!profileCodeError.hidden) profileCodeInput.focus({ preventScroll: true });
      }
    }
  }

  profileCodeInput.addEventListener("input", () => {
    clearCodeError();
    syncCodeSubmit();
  });
  profileCodeInput.addEventListener("paste", (event) => {
    const code = settingsCodeText(event.clipboardData?.getData("text/plain") ?? "");
    if (!code) return;
    event.preventDefault();
    profileCodeInput.value = code.replace(/\r?\n/g, " ");
    clearCodeError();
    syncCodeSubmit();
  });
  profileCodeForm.addEventListener("submit", (event) => {
    event.preventDefault();
    void importCode();
  });

  function shownProfileTasks(): ProfileTask[] {
    return visibleTasks(hiddenFor(appSettings())).filter((task): task is ProfileTask => task !== "cut");
  }

  function menuGroups(): ProfileMenuGroup<ProfileRecord>[] {
    const s = appSettings();
    const current = profileTaskNow();
    const inUse = { compression: lastComp, upscale: lastUpscale, motionade: lastMotionade };
    inUse[current] = select("prof-sel").value;
    return profileMenuGroups(profiles(), {
      current,
      tasks: shownProfileTasks(),
      pinned: idList(s.pinned_profile_ids),
      hidden: idList(s.hidden_profile_ids),
      inUse,
    });
  }

  function profileOptionRows(): HTMLElement[] {
    return [...el("prof-options").querySelectorAll<HTMLElement>('.profile-option')];
  }

  // the current profile keeps its selected surface; navigation and hover are independent
  let profileActiveId = "";
  let profilePointerActive = false;
  let profilePointerX = NaN;
  let profilePointerY = NaN;
  function setProfileActive(row: HTMLElement | null, byPointer: boolean): void {
    profilePointerActive = byPointer && row !== null;
    profileActiveId = row?.dataset.profileId ?? row?.dataset.found ?? "";
    for (const item of profileOptionRows()) item.toggleAttribute("data-active", item === row);
    if (row && profileView === "found") profileSearch.setAttribute("aria-activedescendant", row.id);
    else profileSearch.removeAttribute("aria-activedescendant");
    if (row && !byPointer) revealProfileRow(row);
  }

  // reveal the lit row, with its group's heading for a group's first row, without moving the
  // Inspector behind the menu
  function revealProfileRow(row: HTMLElement): void {
    const head = row.previousElementSibling;
    const top = head?.classList.contains("profile-group-head") ? head : row;
    const viewport = profileList.getBoundingClientRect();
    const upper = top.getBoundingClientRect().top;
    const lower = row.getBoundingClientRect().bottom;
    if (upper < viewport.top + 4) profileList.scrollTop -= viewport.top + 4 - upper;
    else if (lower > viewport.bottom - 4) profileList.scrollTop += lower - viewport.bottom + 4;
  }

  // matches are bold and underlined, so they don't depend on color alone
  function markedText(className: string, id: string, text: string, query: string): HTMLElement {
    const span = document.createElement("span");
    span.className = className;
    span.id = id;
    for (const part of matchParts(text, query)) {
      if (!part.match) {
        span.append(part.text);
        continue;
      }
      const mark = document.createElement("mark");
      mark.textContent = part.text;
      span.append(mark);
    }
    return span;
  }

  function renderProfileMenu(): void {
    paintMenuFoot();
    copyFeedback.reset();
    const options = el("prof-options");
    options.dataset.view = profileView;
    options.setAttribute("role", profileView === "found" ? "listbox" : "list");
    if (profileView === "found") options.setAttribute("aria-multiselectable", "true");
    else options.removeAttribute("aria-multiselectable");
    options.setAttribute("aria-label", profileView === "found" ? "Found settings" : "Profiles");
    if (profileView === "found") {
      renderFoundMenu();
      return;
    }
    const query = profileSearch.value.trim();
    const current = select("prof-sel").value;
    const changed = isProfileChanged();
    const s = appSettings();
    const pinned = new Set(idList(s.pinned_profile_ids));
    const defaultId = typeof s.default_profile_id === "string" ? s.default_profile_id : "";
    const groups: HTMLElement[] = [];
    let index = 0;
    let currentEmpty = "";
    for (const group of profileGroups) {
      const label = PROFILE_TASK_LABELS[group.task];
      const rows: HTMLElement[] = [];
      for (const profile of group.profiles) {
        const pid = profile.profile_id ?? "";
        const name = profile.name ?? "";
        const summary = profileSummary(profile);
        if (!profileMatches(name, summary, query)) continue;
        const selected = !imported && !group.switches && pid === current;
        const row = document.createElement("div");
        row.className = "profile-option";
        row.id = `prof-option-${index++}`;
        row.setAttribute("role", "listitem");
        row.classList.toggle("selected", selected);
        row.dataset.actionClick = "profile-choose";
        row.dataset.profileId = pid;
        row.title = `${name}: ${summary}`;
        row.classList.toggle("pinned", pinned.has(pid));
        row.classList.toggle("changed", selected && changed);
        row.toggleAttribute("data-active", pid === profileActiveId);
        const nameText = markedText("profile-option-name", `${row.id}-name`, name, query);
        const note = markedText("profile-option-note", `${row.id}-note`, summary, query);
        if (selected && changed) note.prepend("Changed, not saved · ");
        row.setAttribute("aria-labelledby", nameText.id);
        row.setAttribute("aria-describedby", note.id);
        const use = document.createElement("button");
        use.type = "button";
        use.className = "profile-option-use";
        use.setAttribute("aria-labelledby", nameText.id);
        use.setAttribute("aria-describedby", note.id);
        if (selected) use.setAttribute("aria-current", "true");
        const line = document.createElement("span");
        line.className = "profile-option-line";
        line.append(nameText);
        if (pid === defaultId) {
          note.prepend("Default · ");
        }
        use.append(line, note);
        const label = selected && changed ? `Copy current settings for ${name}` : `Copy saved profile code for ${name}`;
        row.append(use, createCopyButton(document, label));
        rows.push(row);
      }
      // pinned profiles lead their group; a rule sets them apart from the rest
      const lastPinned = rows.filter((row) => row.classList.contains("pinned")).at(-1);
      if (lastPinned && lastPinned !== rows.at(-1)) lastPinned.classList.add("pinned-last");
      if (!rows.length) {
        if (!group.switches && !query) currentEmpty = `No ${label} profiles yet.`;
        continue;
      }
      const box = document.createElement("div");
      box.className = "profile-group";
      box.setAttribute("role", "group");
      // the heading already names the task, so the note doesn't repeat it
      const switchNote = group.switches ? "switches the task" : "";
      box.setAttribute("aria-label", switchNote ? `${label}, ${switchNote}` : label);
      const head = document.createElement("div");
      head.className = "profile-group-head";
      head.setAttribute("aria-hidden", "true");
      const title = document.createElement("span");
      title.textContent = label;
      head.append(title);
      if (switchNote) {
        const quiet = document.createElement("span");
        quiet.className = "profile-group-note";
        quiet.textContent = switchNote;
        head.append(quiet);
      }
      box.append(head, ...rows);
      groups.push(box);
    }
    el("prof-options").replaceChildren(...groups);
    const empty = el("prof-empty");
    empty.textContent = index ? currentEmpty : query ? `No profile matches “${query}”.` : currentEmpty || "No profiles yet.";
    empty.hidden = !empty.textContent;
    // a task without profiles says so above the other task's profiles
    empty.classList.toggle("lead", index > 0);
    if (!profileOptionRows().some((row) => row.hasAttribute("data-active"))) setProfileActive(null, false);
  }

  // Find smoothie and blur settings… turns the menu into a list of what it found, grouped by tool
  let profileView: "profiles" | "found" = "profiles";
  // null while Tuck is still looking
  let foundSettings: FoundSettings[] | null = null;
  let foundError = "";
  const foundPicked = new Set<string>();
  let findRun = 0;
  const foundKey = (item: FoundSettings): string => `${item.path}\n${item.name}`;

  function foundNote(item: FoundSettings): string {
    if (item.imported) return `Imported · ${item.file}`;
    const count = item.changes.length;
    const changes = count === 1 ? " · 1 setting changes" : count ? ` · ${count} settings change` : "";
    return `${item.where} · ${item.file}${changes}`;
  }

  function renderFoundMenu(): void {
    const query = profileSearch.value.trim();
    const groups: HTMLElement[] = [];
    let index = 0;
    for (const tool of ["smoothie", "blur"] as const) {
      const rows: HTMLElement[] = [];
      for (const item of foundSettings ?? []) {
        if (item.tool !== tool) continue;
        const note = foundNote(item);
        if (!profileMatches(item.name, note, query)) continue;
        const key = foundKey(item);
        const row = document.createElement("div");
        row.className = "profile-option";
        row.id = `prof-option-${index++}`;
        row.setAttribute("role", "option");
        row.setAttribute("aria-selected", String(foundPicked.has(key)));
        if (item.imported) row.setAttribute("aria-disabled", "true");
        row.dataset.found = key;
        // what Tuck would change is named in full in the tooltip, where it came from otherwise
        row.title = item.changes.length && !item.imported ? item.changes.join(" ") : item.path;
        row.toggleAttribute("data-active", key === profileActiveId);
        const nameText = markedText("profile-option-name", `${row.id}-name`, item.name, query);
        const noteText = markedText("profile-option-note", `${row.id}-note`, note, query);
        row.setAttribute("aria-labelledby", nameText.id);
        row.setAttribute("aria-describedby", noteText.id);
        const line = document.createElement("span");
        line.className = "profile-option-line";
        line.append(nameText);
        const copy = document.createElement("span");
        copy.className = "profile-option-copy";
        copy.append(line, noteText);
        row.append(copy);
        rows.push(row);
      }
      if (!rows.length) continue;
      const box = document.createElement("div");
      box.className = "profile-group";
      box.setAttribute("role", "group");
      box.setAttribute("aria-label", tool);
      const head = document.createElement("div");
      head.className = "profile-group-head";
      head.setAttribute("aria-hidden", "true");
      const title = document.createElement("span");
      title.textContent = tool;
      head.append(title);
      box.append(head, ...rows);
      groups.push(box);
    }
    el("prof-options").replaceChildren(...groups);
    const empty = el("prof-empty");
    empty.classList.toggle("lead", index > 0);
    empty.textContent = foundError
      || (foundSettings === null ? "Looking on this computer…"
        : index ? ""
        : query ? `Nothing found matches “${query}”.` : "No smoothie or blur settings on this computer.");
    empty.hidden = !empty.textContent;
    if (!profileOptionRows().some((row) => row.hasAttribute("data-active"))) setProfileActive(null, false);
  }

  function paintMenuFoot(): void {
    const found = profileView === "found";
    profileCodeForm.hidden = found;
    el("prof-discovery-actions").hidden = found;
    el("prof-find").hidden = found || wf !== 3;
    for (const command of profileMenu.querySelectorAll<HTMLButtonElement>(".profile-menu-foot > button")) {
      const forFound = command.hasAttribute("data-found-view");
      command.hidden = forFound !== found;
    }
    const add = el<HTMLButtonElement>("prof-found-add");
    const count = foundPicked.size;
    add.disabled = !count;
    add.textContent = count ? `Import ${count} as ${count === 1 ? "a profile" : "profiles"}` : "Choose settings to import";
  }

  function searchPlaceholder(): void {
    const found = profileView === "found";
    profileSearch.placeholder = found ? "Search found settings" : "Search profiles";
    profileSearch.setAttribute("aria-label", profileSearch.placeholder);
    if (found) {
      profileSearch.setAttribute("role", "combobox");
      profileSearch.setAttribute("aria-autocomplete", "list");
      profileSearch.setAttribute("aria-expanded", "true");
    } else {
      for (const attr of ["role", "aria-autocomplete", "aria-expanded", "aria-activedescendant"]) profileSearch.removeAttribute(attr);
    }
  }

  async function findSettings(byKeyboard: boolean): Promise<void> {
    const run = ++findRun;
    profileView = "found";
    foundSettings = null;
    foundError = "";
    foundPicked.clear();
    profileSearch.value = "";
    profileActiveId = "";
    searchPlaceholder();
    renderProfileMenu();
    positionProfileMenu();
    profileSearch.focus({ preventScroll: true });
    const result = await client().findMotionadeSettings();
    // the menu was closed or went back meanwhile
    if (run !== findRun || profileView !== "found" || profileMenu.hidden) return;
    if (result.ok) foundSettings = result.value.found;
    else {
      foundSettings = [];
      foundError = withReason("Couldn’t look for settings.", result.error.message);
    }
    renderProfileMenu();
    positionProfileMenu();
    if (byKeyboard) setProfileActive(profileOptionRows().find((row) => row.getAttribute("aria-disabled") !== "true") ?? null, false);
  }

  function toggleFound(row: HTMLElement): void {
    const key = row.dataset.found;
    if (!key || row.getAttribute("aria-disabled") === "true") return;
    if (foundPicked.has(key)) foundPicked.delete(key);
    else foundPicked.add(key);
    row.setAttribute("aria-selected", String(foundPicked.has(key)));
    paintMenuFoot();
  }

  function showProfilesView(lightId = ""): void {
    findRun++;
    profileView = "profiles";
    foundSettings = null;
    foundError = "";
    foundPicked.clear();
    profileSearch.value = "";
    profileActiveId = "";
    profileGroups = menuGroups();
    searchPlaceholder();
    renderProfileMenu();
    positionProfileMenu();
    profileSearch.focus({ preventScroll: true });
    const lit = lightId ? profileOptionRows().find((row) => row.dataset.profileId === lightId) : undefined;
    if (lit) setProfileActive(lit, false);
  }

  async function addFound(): Promise<void> {
    const items = (foundSettings ?? [])
      .filter((item) => foundPicked.has(foundKey(item)) && !item.imported)
      .map(({ path, name }) => ({ path, name }));
    if (!items.length) return;
    // each new profile keeps the export settings of the Motionade profile in use
    const result = await client().addMotionadeProfiles(items, wf === 3 ? select("prof-sel").value : "");
    if (!result.ok) {
      foundError = withReason("Couldn’t add the profiles.", result.error.message);
      renderProfileMenu();
      return;
    }
    await reloadProfiles();
    if (!profileMenu.hidden) showProfilesView(result.value.profile_ids[0] ?? "");
  }

  // the new profiles join the lists; the task, the profile in use and its unsaved edits stay
  async function reloadProfiles(): Promise<void> {
    const s = await client().getSettings();
    if (!s.ok || !Array.isArray(s.value.profiles)) return;
    session.allProfiles.splice(0, session.allProfiles.length, ...toArray(s.value.profiles));
    refilter(true);
  }

  el("prof-find").addEventListener("click", (event) => void findSettings(event.detail === 0));
  el("prof-found-back").addEventListener("click", () => showProfilesView());
  el("prof-found-add").addEventListener("click", () => void addFound());

  function positionProfileMenu(): void {
    if (!profilePick.getClientRects().length) { closeProfileMenu(false); return; }
    const card = profileHeader.getBoundingClientRect();
    if (card.bottom < 8 || card.top > window.innerHeight - 8) { closeProfileMenu(false); return; }
    profileMenu.style.width = `${card.width}px`;
    profileMenu.style.maxHeight = "none";
    const placement = profileMenuPlacement(card, profileSearchRow.offsetHeight,
      Math.min(profileMenu.scrollHeight, PROFILE_MENU_MAX_HEIGHT), window.innerWidth, window.innerHeight);
    profileMenu.dataset.side = placement.side;
    profileMenu.style.left = `${placement.left}px`;
    profileMenu.style.top = `${placement.top}px`;
    profileMenu.style.width = `${placement.width}px`;
    profileMenu.style.maxHeight = `${placement.maxHeight}px`;
  }

  function openProfileMenu(byPointer = false): void {
    if (!profileMenu.hidden) return;
    findRun++;
    profileView = "profiles";
    foundSettings = null;
    foundError = "";
    foundPicked.clear();
    profileSearch.value = "";
    profileActiveId = "";
    profileGroups = menuGroups();
    renderProfileMenu();
    searchPlaceholder();
    profileMenu.hidden = false;
    profileMenu.showPopover();
    profilePick.setAttribute("aria-expanded", "true");
    positionProfileMenu();
    profileList.scrollTop = 0;
    profileSearch.focus({ preventScroll: true });
    // a click opens with nothing lit, the keyboard opens on the chosen profile
    const rows = profileOptionRows();
    if (!byPointer) setProfileActive(rows.find((row) => row.classList.contains("selected") || row.getAttribute("aria-selected") === "true") ?? rows[0] ?? null, false);
  }

  function closeProfileMenu(returnFocus: boolean): void {
    if (profileMenu.hidden) return;
    if (profileMenu.matches(":popover-open")) profileMenu.hidePopover();
    profileMenu.hidden = true;
    profilePick.setAttribute("aria-expanded", "false");
    profileSearch.removeAttribute("aria-activedescendant");
    cancelCodeImport();
    if (returnFocus) profilePick.focus();
  }

  function toggleProfileMenu(): void {
    if (profileMenu.hidden) openProfileMenu(true);
    else closeProfileMenu(true);
  }

  profilePick.addEventListener("keydown", (event) => {
    if (!["ArrowDown", "ArrowUp", "Enter", " "].includes(event.key)) return;
    event.preventDefault();
    event.stopPropagation();
    openProfileMenu();
  });
  profileMenu.addEventListener("keydown", (event) => {
    const handled = (): void => {
      event.preventDefault();
      event.stopPropagation();
    };
    if (event.key === "Escape") {
      handled();
      closeProfileMenu(true);
      return;
    }
    if (event.target instanceof Element && event.target.closest("#prof-code-form")) {
      event.stopPropagation();
      return;
    }
    const rows = profileOptionRows();
    const inField = event.target === profileSearch;
    const onCopy = event.target instanceof Element && !!event.target.closest(".profile-copy-code");
    const targetRow = event.target instanceof Element ? event.target.closest<HTMLElement>(".profile-option") : null;
    const index = targetRow ? rows.indexOf(targetRow) : rows.findIndex(row => row.hasAttribute("data-active"));
    const light = (row: HTMLElement | undefined): void => {
      setProfileActive(row ?? null, false);
      if (profileView === "profiles") row?.querySelector<HTMLButtonElement>(onCopy ? ".profile-copy-code" : ".profile-option-use")?.focus({ preventScroll: true });
      else profileSearch.focus({ preventScroll: true });
    };
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      handled();
      const step = event.key === "ArrowDown" ? 1 : -1;
      const chosen = rows.findIndex(row => row.classList.contains("selected") || row.getAttribute("aria-selected") === "true");
      const next = index >= 0 ? Math.max(0, Math.min(rows.length - 1, index + step))
        : chosen >= 0 ? chosen : step === 1 ? 0 : rows.length - 1;
      light(rows[next]);
    } else if ((!inField || !profileSearch.value) && (event.key === "Home" || event.key === "End")) {
      handled();
      light(rows[event.key === "Home" ? 0 : rows.length - 1]);
    } else if (inField && event.key === "Enter") {
      handled();
      const lit = rows[index];
      if (lit && profileView === "found") toggleFound(lit);
      else lit?.querySelector<HTMLButtonElement>(".profile-option-use")?.click();
    } else if (!inField && (event.key === "Enter" || event.key === " ")) event.stopPropagation();
  });
  profileSearch.addEventListener("paste", event => {
    if (profileView !== "profiles") return;
    const code = settingsCodeText(event.clipboardData?.getData("text/plain") ?? "");
    if (!code) return;
    event.preventDefault();
    void offerSettingsCode(code);
  });
  profileSearch.addEventListener("input", () => {
    renderProfileMenu();
    profileList.scrollTop = 0;
    const rows = profileOptionRows();
    const lit = profileSearch.value.trim() ? rows[0] : rows.find(row => row.classList.contains("selected") || row.getAttribute("aria-selected") === "true");
    setProfileActive(lit ?? null, false);
    positionProfileMenu();
  });
  profileMenu.addEventListener("pointermove", (event) => {
    // only a real move counts, so a list scrolling under a resting pointer keeps the keyboard's row
    if (event.clientX === profilePointerX && event.clientY === profilePointerY) return;
    profilePointerX = event.clientX;
    profilePointerY = event.clientY;
    const row = event.target instanceof Element ? event.target.closest<HTMLElement>(".profile-option") : null;
    if (!row) {
      if (profilePointerActive) setProfileActive(null, false);
      return;
    }
    if (!row.hasAttribute("data-active") || !profilePointerActive) setProfileActive(row, true);
  });
  profileMenu.addEventListener("pointerleave", () => {
    if (profilePointerActive) setProfileActive(null, false);
  });
  // picking a row with the pointer leaves focus in the search field
  profileMenu.addEventListener("mousedown", (event) => {
    if (event.target instanceof Element && (event.target.closest('.profile-group-head') || profileView === "found" && event.target.closest('[role="option"]'))) event.preventDefault();
  });
  profileMenu.addEventListener("toggle", () => {
    if (!profileMenu.matches(":popover-open") && !profileMenu.hidden) closeProfileMenu(false);
  });
  window.addEventListener("resize", () => closeProfileMenu(false));
  document.addEventListener("scroll", event => {
    if (!profileMenu.hidden && event.target instanceof Node && !profileMenu.contains(event.target)) positionProfileMenu();
  }, true);
  let pointerStartedOnCopy = false;
  profileMenu.addEventListener("pointerdown", event => { pointerStartedOnCopy = event.target instanceof Element && !!event.target.closest(".profile-copy-code"); });
  // a command closes the menu; Copy and the import field keep it open
  profileMenu.addEventListener("click", (event) => {
    if (!(event.target instanceof Element)) return;
    const copy = event.target.closest<HTMLButtonElement>(".profile-copy-code");
    if (event.detail && pointerStartedOnCopy && !copy) {
      pointerStartedOnCopy = false;
      event.stopPropagation();
      return;
    }
    if (copy) {
      event.stopPropagation();
      void copySettingsCode(copy, copy.closest<HTMLElement>("[data-profile-id]")?.dataset.profileId);
      return;
    }
    const found = event.target.closest<HTMLElement>("[data-found]");
    if (found) toggleFound(found);
    else if (event.target.closest(".profile-menu-cmd:not([data-keeps-menu]), .profile-manage")) closeProfileMenu(false);
  });
  profileMenu.addEventListener("focusout", (event) => {
    const next = event.relatedTarget;
    if (!(next instanceof Node) || profileMenu.contains(next) || next === profilePick) return;
    closeProfileMenu(false);
  });
  document.addEventListener("pointerdown", (event) => {
    const target = event.target;
    if (profileMenu.hidden || !(target instanceof Node)) return;
    if (profileMenu.contains(target) || profilePick.contains(target)) return;
    closeProfileMenu(false);
  }, true);

  interface UnsavedProfile {
    readonly pid: string;
    readonly name: string;
    readonly settings: ProfileRecord;
    readonly snapshot: string;
  }

  function unsavedProfile(): UnsavedProfile | null {
    const pid = select("prof-sel").value;
    const saved = selectedProfile();
    if (!pid || !saved || !isProfileChanged()) return null;
    const name = currentProfileName();
    const payload = profilePayload(name);
    return {
      pid,
      name,
      snapshot: profileSnapshot,
      // the payload is shaped for saving; applying reads a stored profile's byte and bit rates
      settings: {
        ...saved,
        ...payload,
        profile_id: pid,
        target_size_bytes: num(payload.target_size_mb) * 1024 * 1024,
        audio_bitrate: num(payload.audio_bitrate_kbps) * 1000,
      },
    };
  }

  function chooseProfile(pid: string): void {
    closeProfileMenu(true);
    const sel = select("prof-sel");
    if (!pid || pid === sel.value) return;
    // a profile of the other task switches task first
    if (![...sel.options].some((option) => option.value === pid)) {
      useProfile(pid);
      return;
    }
    const unsaved = unsavedProfile();
    sel.value = pid;
    onProfileChange();
    offerUnsavedUndo(unsaved);
  }

  function offerUnsavedUndo(unsaved: UnsavedProfile | null): void {
    if (!unsaved) return;
    toast(`Changes to ${unsaved.name} discarded.`, "", { label: "Undo", run: () => restoreUnsaved(unsaved) });
  }

  // the task switches the same way its task button does, so everything that follows a switch
  // still happens; a profile hidden from the picker can still be used this way
  function useProfile(pid: string): HTMLElement | null {
    const profile = profiles().find((entry) => entry.profile_id === pid);
    if (!profile || !shownProfileTasks().includes(profileTask(profile))) return null;
    const task = taskIndex(profileTask(profile));
    const keep = (): void => remember(profileTask(profile), pid);
    if (wf !== task) {
      keep();
      setWf(task);
    }
    const sel = select("prof-sel");
    if (sel.value !== pid) {
      if ([...sel.options].some((option) => option.value === pid)) chooseProfile(pid);
      else {
        const unsaved = unsavedProfile();
        keep();
        refilter();
        void persistSession();
        offerUnsavedUndo(unsaved);
      }
    }
    return profilePick.getClientRects().length ? profilePick : null;
  }

  function restoreUnsaved(unsaved: UnsavedProfile): void {
    const sel = select("prof-sel");
    const offered = [...sel.options].some((option) => option.value === unsaved.pid);
    // a profile hidden from the picker is only on offer while it is in use, so it comes back once
    // it is in use again; after a task switch it belongs to the other task and stays put
    const profile = profiles().find((entry) => entry.profile_id === unsaved.pid);
    if (!offered && (!profile || taskIndex(profileTask(profile)) !== wf)) return;
    remember(profileTaskNow(), unsaved.pid);
    if (!offered) refilter();
    sel.value = unsaved.pid;
    applyProfile(false, unsaved.settings);
    profileSnapshot = unsaved.snapshot;
    updateDirty();
    void reqPreview();
    void persistSession();
  }

  function snapProf(): void {
    profileSnapshot = JSON.stringify(profileControlState());
    updateDirty();
  }

  type ClipTransform = Pick<
    EditorClip,
    "crop" | "cropAspect" | "rotation" | "sizingMode" | "flipHorizontal" | "flipVertical" | "transformOverride" | "transformIntentTouched"
  >;

  // discarding resets every video's transform to the profile's, so Undo puts those back too
  function resetToProfile(): void {
    const unsaved = unsavedProfile();
    const transforms = new Map<EditorClip, ClipTransform>();
    for (const clip of Object.values(session.clips)) {
      transforms.set(clip, {
        crop: clip.crop ? { ...clip.crop } : null,
        cropAspect: clip.cropAspect,
        rotation: clip.rotation,
        sizingMode: clip.sizingMode,
        flipHorizontal: clip.flipHorizontal,
        flipVertical: clip.flipVertical,
        transformOverride: clip.transformOverride,
        transformIntentTouched: clip.transformIntentTouched,
      });
    }
    applyProfile(true);
    snapProf();
    const name = unsaved?.name ?? currentProfileName();
    toast(name ? `Changes to ${name} discarded.` : "Changes discarded.", "", {
      label: "Undo",
      run: () => {
        if (unsaved) restoreUnsaved(unsaved);
        for (const [clip, values] of transforms) {
          if (session.clips[clip.path] !== clip) continue;
          Object.assign(clip, values);
          clip.planData = null;
        }
        deps.syncTransformControls();
        deps.paintCropOverlay();
        deps.renderClips?.();
        void reqPreview();
      },
    });
  }

  function resizeSizeInput(): void {
    input("sz-badge").style.width = `${Math.max(1, input("sz-badge").value.length)}ch`;
  }

  function resizeQualityInput(): void {
    input("q-badge").style.width = `${Math.max(1, input("q-badge").value.length)}ch`;
  }

  const qualityInput = input("q-badge");
  qualityInput.addEventListener("focus", () => qualityInput.select());
  qualityInput.addEventListener("input", resizeQualityInput);
  qualityInput.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      qualityInput.value = String(qualityLevel());
      resizeQualityInput();
      qualityInput.blur();
    } else if (event.key === "Enter") {
      event.preventDefault();
      qualityInput.blur();
    }
  });

  // the two goals are one radio group: the arrows move between them and choose
  el("sz-grp").addEventListener("keydown", (event) => {
    const cap = (event.target as HTMLElement).closest(".goal-cap");
    if (!cap || !["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(event.key)) return;
    event.preventDefault();
    chooseGoal(goal === "size" ? "quality" : "size");
    el("sz-grp").querySelector<HTMLElement>(".goal-col.held .goal-cap")?.focus();
  });

  const sizeInput = input("sz-badge");
  sizeInput.addEventListener("focus", () => sizeInput.select());
  sizeInput.addEventListener("input", resizeSizeInput);
  sizeInput.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      sizeInput.value = input("sz-slider").value;
      resizeSizeInput();
      sizeInput.blur();
    } else if (event.key === "Enter") {
      event.preventDefault();
      sizeInput.blur();
    }
  });

  return {
    readLut: () => lut.read(),
    workflow: () => wf,
    setWf,
    applyProfile,
    applySelectedProfileTransform,
    refilter,
    onProfileChange,
    toggleProfileMenu,
    chooseProfile,
    useProfile,
    loadSettings,
    openTask,
    reqPreview,
    planLibrary,
    task: () => (wf === 3 ? "motionade" : wf === 2 ? "cut" : wf === 1 ? "upscale" : "compression"),
    reqPreviewAndDirty,
    buildRequest: (source: string) => buildRequest(source),
    previewMixRequest,
    updateActionButtons,
    syncExportSummary,
    focusCutRow: (index: number) => cutting.focusRow(index),
    syncFpsToClip,
    syncResolutionToClip,
    updateSizePresets,
    updateEncoderOptions,
    setAvailableEncoders: (encoders, autos, autosCapped) => {
      if (autos) autoEncoders = { ...autos };
      if (autosCapped) autoEncodersCapped = { ...autosCapped };
      session.availEncoders.splice(
        0,
        session.availEncoders.length,
        ...(platformCapabilities ? encodersForPlatform(encoders, platformCapabilities) : encoders),
      );
      updateEncoderOptions();
      paintEncoderChips();
    },
    snapProf,
    updateDirty,
    resetToProfile,
    compressOne,
    compressAll,
    exportChosen,
    chosenExport,
    compressCopy,
    exportVerb,
    exportSegments,
    exportSelectedSegment,
    exportEachSegment,
    compareRequest,
    compareAim,
    compareGoal,
    saveProfileChanges,
    saveProfileAs,
    importSettings,
    importSettingsFile,
    offerSettingsCode,
    importProfileFiles,
    canImportSettings,
    onSize,
    onBadgeSize,
    chooseGoal,
    onQuality,
    onBadgeQuality,
    onEncoderChip,
    onFpsSlider,
    onResolutionGeometryChanged,
    onExportResolutionChoice,
    onExportFrameRateChoice,
    onKeepAudio,
    onEncChange,
    onSpeedChange,
    onTwoPassChange,
    onMaxBitrate,
    onTenBit,
    onNativePresetChange,
    onRcChange,
    toggleAdvanced,
  };
}

// tall enough for a handful of profiles in each task; longer lists scroll under the search field
const PROFILE_MENU_MAX_HEIGHT = 520;

function idList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((id): id is string => typeof id === "string") : [];
}

function num(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : Number(value) || 0;
}

function toArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function toStringArray(value: unknown): string[] {
  return Array.isArray(value) ? value.map((entry) => String(entry)) : [];
}
