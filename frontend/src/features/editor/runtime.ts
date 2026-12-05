import { installPanelScrollSpacing } from "../../ui/panel-scroll-spacing.ts";
import { installFocusRings } from "../../ui/focus-rings.ts";
import { installSwitches } from "../../ui/switches.ts";
import { installSelectControls } from "../../ui/select.ts";
import { selectGuidance } from "../export/select-guidance.ts";
import { getBackendClient, hasBackendClient } from "../../backend/client.ts";
import { hasTauriInvoke } from "../../backend/index.ts";
import type { BackendClient, JsonObject, PlanRequest } from "../../backend/types.ts";
import {
  bindDelegatedEvents,
  type DelegatedHandlers,
} from "../../ui/delegated-events.ts";
import * as InspectorUi from "../panels/inspector-ui.ts";
import { installAudioTimeline } from "../audio/audio-timeline.ts";
import {
  formatSourceTime,
  sourceRangeDetailDragValue,
  sourceRangeDetailState,
  sourceRangeKeyboardValue,
  sourceRangePointerValue,
} from "../audio/audio-core.ts";
import { installHistory, type HistoryApi } from "../history/history.ts";
import { createSavedEdits, type SavedEditsApi } from "./saved-edits.ts";
import * as ClipDetails from "../library/clip-details.ts";
import { createLibrary, type LibraryApi } from "../library/library.ts";
import { installAddMenu } from "../library/add-menu.ts";
import { addFolderVideos, FOLDER_READ_ERROR, importPaths, type ImportDeps } from "../library/folder-import.ts";
import { isProfileDrop, isSettingsDrop } from "./drop-routing.ts";
import { settingsCodeText } from "../profiles/settings-code-input.ts";
import { installRowMenu } from "../library/row-menu.ts";
import { installHoverPreview } from "../library/hover-preview.ts";
import { fileBusyReason, installFileActions, renameBusyReason, type FileActionsApi, type TrashPlatform } from "../library/file-actions.ts";
import { installJoin, type JoinApi } from "../library/join.ts";
import { installGifDialog, type GifDialogApi } from "../export/gif-dialog.ts";
import { isQueueActive } from "../queue/queue-view.ts";
import { installPanels, type PanelsApi } from "../panels/panels.ts";
import type { AudioClipRangeInfo } from "../panels/panels.ts";
import { installPlayer, type PlayerApi, type PlayerHost } from "../player/player.ts";
import { installNativePlayer } from "../player/native-player.ts";
import { SOURCE_FAILED_EVENT } from "../preview/preview-controller.ts";
import { createStageFullscreen, tauriWindowFullscreen } from "../player/stage-fullscreen.ts";
import { createTauriPlayerEngine, readPlayerReport } from "../../backend/native-player.ts";
import { installExportCompare, type ExportCompare } from "../preview/export-compare.ts";
import { installFrameExport } from "../player/frame-export.ts";
import { installVideoInfo } from "../player/video-info.ts";
import { isProbeReady } from "../../state/probe.ts";
import {
  installShortcutDialog,
  type ShortcutDialogApi,
} from "../shortcuts/shortcuts-dialog.ts";
import { installShortcuts, type ShortcutsApi } from "../shortcuts/shortcuts.ts";
import { installTimeline } from "../timeline/timeline.ts";
import { cutPointNear, SegmentEditing } from "../timeline/segments.ts";
import { installTransform, type TransformApi } from "../transform/transform.ts";
import {
  installEncodingControls,
  type EncodingControlsApi,
} from "../export/encoding-controls.ts";
import { segmentsAtExportedStarts } from "../timeline/cut-starts.ts";
import { installQueue, type QueueApi } from "../queue/queue.ts";
import { installSettings, type SettingsApi } from "../settings/settings.ts";
import { checkUpdates, checkUpdatesFromSettings } from "./updates.ts";
import { fetchPlatformCapabilities, shouldShowUpdater, supportsFileDragOut, usesElementFullscreen } from "../../platform/capabilities.ts";
import { errorSummary, formatBytes, formatTime, withReason } from "./format.ts";
import {
  closeActiveModal,
  closeMod,
  configureModalHandlers,
  setModalOverlayOpen,
  confirmToast,
  showMod,
  toast,
} from "./toast.ts";
import { createEditorSession, type EditorSession } from "./session.ts";
import type { EditorClip } from "./types.ts";
import type { Segment } from "../../types/foundation.ts";
import { hiddenFor } from "../settings/visibility.ts";
import { applyAppearance, createInterfaceSizer } from "../appearance/appearance.ts";
import { createSessionFiles } from "../library/session-files.ts";
import { createStartScreen } from "../library/start-screen.ts";
import { timeFormat } from "./time-format.ts";
import { onShortcutsChanged, setShortcutOverrides, syncShortcutHints } from "../shortcuts/shortcuts.ts";

interface LaunchData {
  readonly files?: readonly unknown[];
  readonly sendto?: unknown;
  // the Export task a Send To shortcut asked for
  readonly task?: "compression" | "upscale" | "cut" | "motionade" | null;
}

export interface EditorRuntime {
  start(): void;
  attachBackendClient(): void;
  initApp(data: unknown): void;
  readonly session: EditorSession;
}

function byId<T extends HTMLElement = HTMLElement>(id: string): T | null {
  return document.getElementById(id) as T | null;
}

function isSegment(value: unknown): value is Segment {
  return (
    isRecord(value) &&
    typeof value.start === "number" &&
    typeof value.end === "number"
  );
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

function launchData(value: unknown): LaunchData {
  return isRecord(value) ? value : {};
}

export function installEditorRuntime(
  windowRef: Window & typeof globalThis = window,
): EditorRuntime {
  installPanelScrollSpacing(windowRef.document);
  installFocusRings(windowRef.document);
  installSwitches(windowRef.document);
  const selects = installSelectControls(windowRef.document, selectGuidance);
  const session = createEditorSession();
  let started = false;
  let shellReady = false;
  let backendReady = false;
  let pendingLaunch: LaunchData | null = null;

  let history: HistoryApi;
  let savedEdits: SavedEditsApi | undefined;
  let library: LibraryApi;
  let panels: PanelsApi;
  let player: PlayerApi;
  let transform: TransformApi;
  let shortcuts: ShortcutsApi;
  let shortcutDialog: ShortcutDialogApi;
  let encoding: EncodingControlsApi;
  let queue: QueueApi;
  let exportDragOut = false;
  let settings: SettingsApi;
  let frameExport: ReturnType<typeof installFrameExport> | undefined;
  const videoInfo = installVideoInfo({
    panel: () => windowRef.document.getElementById("video-info"),
    button: () => windowRef.document.getElementById("btn-video-info") as HTMLButtonElement | null,
    current: () => {
      const clip = session.selPath ? session.clips[session.selPath] : null;
      return clip && isProbeReady(clip) && clip.probeData ? { name: clip.name, probe: clip.probeData } : null;
    },
  });
  let exportCompare: ExportCompare | undefined;

  const requestPreview = (): void => {
    void encoding?.reqPreview();
    // whatever changes the export's plan can change what the native player should play
    refreshMix(true);
  };
  // the request the selected video's export would send, which the native player's sound is made from
  function previewMixRequest(): ReturnType<EncodingControlsApi["previewMixRequest"]> {
    return session.selPath ? encoding?.previewMixRequest(session.selPath) ?? null : null;
  }
  // some changes reach that request without a preview request, such as a task switch or a cut's
  // Include audio, so the export's sync points compile the sound again when the request changed
  let mixRequestKey: string | null = null;
  function refreshMix(always: boolean): void {
    if (!player?.refreshMix) return;
    const request = previewMixRequest();
    const key = request ? JSON.stringify(request) : null;
    if (!always && key === mixRequestKey) return;
    mixRequestKey = key;
    player.refreshMix();
  }
  // the native player is playing, and plays the whole mix itself, so the page's own audio
  // elements stay quiet
  let nativeAudio = false;
  // Hardware playback: the native player plays every video it can open. One it can't plays in
  // the built-in player instead, and the next video tries the native player again
  let nativeOffered = false;
  // the videos the native player couldn't play, and why, which the diagnostic report says
  const nativeRefused = new Map<string, string>();
  function usePlayer(native: boolean, takeOver: boolean): void {
    if (native === nativeAudio) return;
    player.dispose();
    player = native
      ? installNativePlayer(playerHost, createTauriPlayerEngine(), { takeOver })
      : installPlayer(playerHost);
    nativeAudio = native;
    // the stage and the native surface follow the player that is on
    windowRef.document.documentElement.classList.toggle("native-preview", native);
    audio.syncPreview();
  }
  function choosePlayer(path: string): void {
    if (nativeOffered) usePlayer(!nativeRefused.has(path), false);
  }

  const resizeInterface = createInterfaceSizer((size) => getBackendClient().setInterfaceSize(size));
  const sessionFiles = createSessionFiles({
    enabled: () => session.appSettings.reopen_last_videos === true,
    save: async (paths) => {
      const result = await getBackendClient().saveSettings({ last_session_files: [...paths] });
      if (result.ok) session.appSettings.last_session_files = [...paths];
    },
    schedule: (run, delay) => windowRef.setTimeout(run, delay),
    cancel: (handle) => windowRef.clearTimeout(handle as number),
  });

  const startScreen = createStartScreen({
    document: windowRef.document,
    task: () => encoding?.task() ?? "compression",
  });
  const syncStartScreen = (): void => startScreen.sync(session.clipOrder.length > 0);

  // the look, size, and time format come from Settings and apply as soon as they are saved
  function applyPreferences(): void {
    applyAppearance(windowRef.document.documentElement, session.appSettings);
    void resizeInterface(session.appSettings.interface_size);
    player?.updateTime();
    timeline.refreshFrames();
  }

  function panelAudioRange(): AudioClipRangeInfo | null {
    const range = audio.getSelectedClipRange();
    if (!range) return null;
    return {
      name: range.name ?? "",
      code: range.code,
      color: range.color,
      sourceIn: range.sourceIn,
      sourceOut: range.sourceOut,
      sourceSpan: range.sourceSpan,
      sourceDuration: range.sourceDuration,
      maxSourceIn: range.maxSourceIn,
      startPct: range.startPct,
      widthPct: range.widthPct,
      canSlip: range.canSlip,
      ...(typeof range.waveformUrl === "string" ? { waveformUrl: range.waveformUrl } : {}),
    };
  }

  const shortcutHost: { TuckShortcuts?: ShortcutsApi } = {};
  shortcuts = installShortcuts(shortcutHost);

  // Undo and Redo stay focusable when there is nothing to do, so their tooltip can say so;
  // aria-disabled marks them unavailable, and a press then does nothing
  function historyButton(id: string): { disabled: boolean } | null {
    const button = byId<HTMLButtonElement>(id);
    if (!button) return null;
    return {
      get disabled() {
        return button.getAttribute("aria-disabled") === "true";
      },
      set disabled(value: boolean) {
        button.disabled = false;
        button.setAttribute("aria-disabled", String(value));
      },
    };
  }

  history = installHistory(
    {
      getClip: (path) => session.clips[path],
      selectedPath: () => session.selPath,
      refreshUiForClip: () => refreshEditor(),
      edited: (path) => savedEdits?.edited(path),
      undoButton: () => historyButton("btn-undo"),
      redoButton: () => historyButton("btn-redo"),
      labelButtons: (undo, redo) => {
        const steps = [["btn-undo", "Undo", undo], ["btn-redo", "Redo", redo]] as const;
        for (const [id, verb, step] of steps) {
          const button = byId<HTMLButtonElement>(id);
          if (!button) continue;
          // an empty history keeps teaching the key; the dimmed, aria-disabled button says the rest
          const label = step ? `${verb} ${step}` : verb;
          button.dataset.shortcutLabel = label;
          button.setAttribute("aria-label", label);
          if (button.parentElement) syncShortcutHints(button.parentElement);
        }
      },
    },
    shortcuts,
  );

  transform = installTransform({
    document: windowRef.document,
    window: windowRef,
    clips: () => session.clips,
    selPath: () => session.selPath,
    History: history,
    renderClips: () => library?.renderClips(),
    reqPreview: requestPreview,
  });

  const audio = installAudioTimeline({
    session,
    nativeAudio: () => nativeAudio,
    nativeSoundProblem: () => (nativeAudio ? player.soundProblem?.() ?? null : null),
    cutTask: () => encoding?.workflow() === 2,
    byId,
    documentRef: windowRef.document,
    windowRef,
    toast,
    setInspectorTab: (tab, persist) => panels?.setInspectorTab(tab, persist),
    renderClips: () => library?.renderClips(),
    reqPreview: requestPreview,
    getPreviewSec: () => player?.getPreviewSec() ?? null,
    getTimelineTime: () => player?.timelineTime() ?? 0,
    getSourceTime: () => player?.sourceTime() ?? null,
    isPlaying: () => player?.isPlaying() ?? false,
    seekPreview: (seconds) => player?.seekPreview(seconds),
    setClipSegments: (clip, segments, active) =>
      timeline?.setClipSegments(clip, segments.filter(isSegment), active),
    paintTrimChrome: () => timeline?.paintTrimChrome(),
    syncTimelineTrackCount: (count) => timeline?.syncTimelineTrackCount(count),
    renderAudioMixerList: () => panels?.renderAudioMixerList(),
    segmentColor: (index) => timeline?.segmentColor(index) ?? "var(--seg-fill)",
    snapCandidateTime: (time, candidates, pixelsPerSecond) =>
      timeline?.snapCandidateTime(time, candidates, pixelsPerSecond) ?? time,
    applyTrimStart: (seconds, snap) => timeline?.applyTrimStart(seconds, snap) ?? null,
    applyTrimEnd: (seconds, snap) => timeline?.applyTrimEnd(seconds, snap) ?? null,
    selectSegment: (index, seek) => timeline?.selectSegment(index, seek),
    moveActiveSegment: (start, snap) => timeline?.moveActiveSegment(start, snap) ?? null,
    canTrimActiveSegmentToPlayhead: () =>
      timeline?.canTrimActiveSegmentToPlayhead() ?? false,
    trimActiveSegmentToPlayhead: (endpoint) =>
      timeline?.trimActiveSegmentToPlayhead(endpoint) ?? null,
    canRemoveActiveSegment: () => timeline?.canRemoveActiveSegment() ?? false,
    removeActiveSegment: () => timeline?.removeActiveSegment(),
    splitAtPlayhead: () => timeline?.splitAtPlayhead(),
    History: history,
    TuckShortcuts: shortcuts,
  });

  // each video's edits, kept between runs and brought back when the same file is added again
  savedEdits = createSavedEdits({
    enabled: () => session.appSettings.remember_edits !== false,
    clip: (path) => session.clips[path],
    load: async (path) => {
      if (!hasBackendClient()) return null;
      const result = await getBackendClient().loadSavedEdits(path);
      const edits = result.ok ? result.value.edits : null;
      return edits && typeof edits === "object" && !Array.isArray(edits) ? edits : null;
    },
    save: async (path, edits) => {
      if (!hasBackendClient()) return;
      await getBackendClient().saveEdits(path, edits);
    },
    openTracks: (tracks) => audio.openSavedTracks(tracks),
    record: (path, run, label) => history.action(path, run, label),
    restored: (path) => {
      if (session.selPath === path) {
        refreshEditor();
        audio.loadTrackWaveforms(session.clips[path]);
      } else {
        library.renderClips();
      }
      void encoding?.planLibrary();
    },
    notify: (message) => toast(message, "err"),
  });

  const timeline = installTimeline({
    session,
    byId,
    documentRef: windowRef.document,
    windowRef,
    toast,
    updateTime: () => player?.updateTime(),
    seekPreview: (seconds) => player?.seekPreview(seconds),
    seekToRatio: (ratio) => player?.seekToRatio(ratio),
    renderClips: () => library?.renderClips(),
    reqPreview: requestPreview,
    paintCropOverlay: () => transform?.paintCropOverlay(),
    setPreviewSec: (seconds) => player?.setPreviewSec(seconds),
    getPreviewSec: () => player?.getPreviewSec() ?? null,
    flushVideoSeek: () => player?.flushVideoSeek(),
    cutTask: () => encoding?.workflow() === 2,
    exportSegment: {
      label: () => `${encoding?.exportVerb() ?? "Compress"} segment`,
      run: (index) => void encoding?.exportSegments([index + 1]),
    },
    timeFormat: () => timeFormat(session.appSettings.time_format),
    showCutRow: (index, time) => {
      timeline.selectSegment(index, false);
      player.seekPreview(time);
      encoding.focusCutRow(index);
    },
    AudioTimeline: audio,
    History: history,
    TuckShortcuts: shortcuts,
  });

  const playerHost: PlayerHost = {
    byId,
    previewMixRequest,
    compilePreviewMix: (request) => getBackendClient().compilePreviewMix(request),
    clips: () => session.clips,
    selPath: () => session.selPath,
    getMuted: () => session.muted,
    setMuted: (value) => {
      session.muted = value;
    },
    getVolBefore: () => session.volBefore,
    setVolBefore: (value) => {
      session.volBefore = value;
    },
    playbackSegments: () => timeline.playbackSegments(),
    clipSegments: (clip, duration) => timeline.clipSegments(clip, duration),
    videoDuration: () => timeline.videoDuration() ?? 0,
    setPlayheadUI: (seconds, duration) => timeline.setPlayheadUI(seconds, duration),
    Timeline: timeline,
    AudioTimeline: audio,
    syncTimelineUI: () => timeline.syncTimelineUI(),
    setPreviewGap: (gap) => {
      byId("stage")?.classList.toggle("timeline-gap", gap);
      const caption = byId("timeline-gap-caption");
      if (caption) caption.hidden = !gap;
      timeline.syncGapCaption();
      frameExport?.sync();
    },
    loopPlayback: () => session.appSettings.loop_playback !== false,
    stageFullscreen: createStageFullscreen({
      doc: windowRef.document,
      center: () => byId("center"),
      elementFullscreen: async () => usesElementFullscreen(await fetchPlatformCapabilities()),
      window: hasTauriInvoke(windowRef) ? tauriWindowFullscreen() : null,
    }),
    document: windowRef.document,
  };
  player = installPlayer(playerHost);

  const settingsBackend: Pick<BackendClient, "saveSettings"> = {
    saveSettings: (patch) => getBackendClient().saveSettings(patch),
  };

  // the timeline's Snap and Keyframes switches are kept for the next launch
  function rememberTimelineToggle(patch: {timeline_snap?: boolean; timeline_keyframes?: boolean}): void {
    Object.assign(session.appSettings, patch);
    void settingsBackend.saveSettings(patch).then((result) => {
      if (!result.ok) toast("Could not remember the timeline setting.", "err");
    });
  }
  panels = installPanels({
    byId,
    document: windowRef.document,
    window: windowRef,
    timelineBesideInspector: () => encoding?.workflow() === 2,
    clips: () => session.clips,
    selPath: () => session.selPath,
    appSettings: session.appSettings,
    backend: settingsBackend,
    toast,
    formatTime: (seconds) => {
      const minutes = Math.floor(seconds / 60);
      return `${minutes}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
    },
    formatBytes: (bytes) => {
      if (!bytes) return "";
      if (bytes < 1024) return `${bytes} B`;
      return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
    },
    errorSummary: (error, limit = 140) => {
      const normalized = String(error || "Unknown error").replace(/\s+/g, " ").trim();
      return normalized.length > limit ? `${normalized.slice(0, limit)}…` : normalized;
    },
    retryProbeClip: (path) => {
      void library?.retryProbeClip(path);
    },
    clipDetails: {
      render: ClipDetails.render,
      sourceSummary: ClipDetails.sourceSummary,
      frameRateLabel: ClipDetails.frameRateLabel,
    },
    AudioTimeline: {
      selectTrack: audio.selectTrack,
      trackColor: audio.trackColor,
      toggleSourceMute: audio.toggleSourceMute,
      toggleTrackMute: audio.toggleTrackMute,
      toggleSourceTrackMute: audio.toggleSourceTrackMute,
      setSourceGain: (value) => audio.setSourceGain(Number(value)),
      setSourceTrackGain: (streamIndex, value) =>
        audio.setSourceTrackGain(streamIndex, Number(value)),
      setTrackGain: (trackId, value) => audio.setTrackGain(trackId, Number(value)),
      removeTrack: audio.removeTrack,
      getSelectedClipRange: panelAudioRange,
      setSelectedSourceIn: (value, finalize) => {
        audio.setSelectedSourceIn(value, finalize);
        return panelAudioRange();
      },
      resetSelectedSource: audio.resetSelectedSource,
    },
    // pure source-range math the audio Inspector's Overview/Detail picker needs;
    // without it renderAudioClipRange bails before sizing the window or wiring drag
    AudioEditing: {
      formatSourceTime,
      sourceRangeDetailState,
      sourceRangeDetailDragValue,
      sourceRangePointerValue,
      sourceRangeKeyboardValue,
    },
    History: history,
  });

  // the native player couldn't open or play the selected video
  byId("vid")?.addEventListener(SOURCE_FAILED_EVENT, (event) => {
    const path = session.selPath;
    if (!nativeAudio || !path) return;
    const reason = event instanceof CustomEvent && typeof event.detail === "string" ? event.detail : "";
    nativeRefused.set(path, reason);
    usePlayer(false, false);
    library.reloadPreview();
  });

  let join: JoinApi | undefined;
  let gifDialog: GifDialogApi | undefined;
  let fileActions: FileActionsApi | undefined;
  library = createLibrary({
    session,
    documentRef: windowRef.document,
    choosePlayer,
    playheadTime: () => player.timelineTime(),
    seekPlayhead: (seconds) => player.seekPreview(seconds),
    renameVideo: (path) => fileActions?.rename(path),
    moveVideosToTrash: (paths) => fileActions?.moveToTrash(paths),
    syncSelects: () => selects.sync(windowRef.document),
    windowRef,
    audio,
    history,
    savedEdits,
    libraryChanged: (paths) => {
      startScreen.sync(paths.length > 0);
      if (started) sessionFiles.track(paths);
    },
    selectionChanged: (paths) => join?.sync(paths),
    applyProfile: (force) => encoding?.applyProfile(force),
    applySelectedProfileTransform: (clip, force) =>
      encoding?.applySelectedProfileTransform(clip, force),
    reqPreview: requestPreview,
    planLibrary: () => void encoding?.planLibrary(),
    task: () => encoding?.task() ?? "compression",
    updateActionButtons: () => encoding?.updateActionButtons(),
    syncFpsToClip: (force) => encoding?.syncFpsToClip(force),
    syncResolutionToClip: (force) => encoding?.syncResolutionToClip(force),
    syncExportSummary: () => encoding?.syncExportSummary(),
    syncTransformControls: () => transform.syncTransformControls(),
    paintCropOverlay: () => transform.paintCropOverlay(),
    renderClipDetails: () => {
      panels.renderClipDetails();
      videoInfo.refresh();
    },
    syncTimelineUI: () => timeline.syncTimelineUI(),
    togglePlay: () => player.togglePlay(),
    openResult: (path) => {
      void queue?.openResult(path);
    },
    copyResult: (itemId) => void queue?.copyResult(itemId),
    copyResultState: (itemId, path) => queue?.copyResultState(itemId, path) ?? { disabled: false, label: "Copy file" },
    dragExportOut: (itemId) => void queue?.dragExportOut(itemId),
    canDragExportOut: () => exportDragOut,
    retryQueueItem: async (itemId) => {
      await queue?.retryQueueItem(itemId);
    },
    pollQueue: async () => {
      await queue?.pollQueue();
    },
    setInspectorTab: (tab, persist) => panels.setInspectorTab(tab, persist),
    openMediaSettings: () => void settings.open("media"),
  });

  join = installJoin({
    client: getBackendClient,
    documentRef: windowRef.document,
    addVideo: (path) => {
      library.addFiles([path]);
      library.selectClip(path);
    },
    exportChosen: (paths) => void encoding?.exportChosen(paths),
    chosenExport: (paths) => encoding?.chosenExport(paths) ?? { label: "Compress", disabled: true },
    // the clear button goes away with the choice, so focus moves to the video on the stage
    clearChoice: () => library.clearChoice(true),
  });
  join.sync(library.selectedPaths());

  // Save as GIF, from the export arrow and a Library row's menu
  gifDialog = installGifDialog({
    document: windowRef.document,
    client: getBackendClient,
    planRequest: (path) => encoding.buildRequest(path) as PlanRequest,
    savedSettings: () => session.appSettings.gif_settings as JsonObject | undefined,
    rememberSettings: (settings) => {
      session.appSettings.gif_settings = settings;
    },
    exportsRunning: () => Object.values(session.clips).some((clip) => isQueueActive(clip?._queueState)),
    queued: (itemId) => {
      queue?.watchSingleExport(itemId);
      void queue?.pollQueue();
    },
    showDialog: (html, options) => showMod(html, options),
    closeDialog: closeMod,
  });

  function saveAsGif(path: string | null): void {
    const menu = windowRef.document.querySelector<HTMLDetailsElement>("#export-go .export-actions");
    // the menu's button goes with the menu, so the dialog gives focus back to the arrow
    if (menu?.contains(windowRef.document.activeElement)) menu.querySelector("summary")?.focus();
    menu?.removeAttribute("open");
    const clip = path ? session.clips[path] : undefined;
    if (!clip) {
      toast("Select a video first.", "err");
      return;
    }
    if (!isProbeReady(clip)) {
      toast(clip.error
        ? `Tuck can’t read “${clip.name}”. Select Retry on it in the Library, then save it as a GIF.`
        : `“${clip.name}” is still being read. Save it as a GIF once it’s ready.`, "err");
      return;
    }
    gifDialog?.open(clip.path);
  }

  // the platform names the Trash; until it answers, Linux's word stands
  let trashPlatform: TrashPlatform = null;
  // originals already moved aren't offered again while their exports stay listed
  const goneOriginals = new Set<string>();
  fileActions = installFileActions({
    client: () => (hasBackendClient() ? getBackendClient() : null),
    platform: () => trashPlatform,
    clips: () => session.clips,
    selectedPath: () => session.selPath,
    forgetClips: (paths) => {
      for (const path of paths) goneOriginals.add(path);
      library.forgetClips(paths);
    },
    releaseFiles: (paths) => library.releaseFiles(paths),
    renameClip: (from, to) => library.renameClip(from, to),
    selectClip: (path) => library.selectClip(path),
    focusRow: (path) => library.focusRow(path),
    confirm: confirmToast,
    dialog: (html, options) => showMod(html, options),
    closeDialog: closeMod,
    toast,
    showInFolder: (path) => {
      if (!hasBackendClient()) return;
      void getBackendClient().openOutputFolder(path).then((result) => {
        if (!result.ok) toast(result.error.message, "err");
      });
    },
    formatBytes,
  });

  // Copy edits and Paste edits, from a Library row's menu or the keyboard
  installRowMenu({
    document: windowRef.document,
    window: windowRef,
    clips: () => session.clips,
    order: () => library.orderedClipKeys(),
    selectedPath: () => session.selPath,
    selectedPaths: () => library.selectedPaths(),
    history,
    shortcuts,
    toast,
    edited: (paths) => {
      if (session.selPath && paths.includes(session.selPath)) refreshEditor();
      else library.renderClips();
      void encoding?.planLibrary();
    },
    clearSavedEdits: (path) => savedEdits?.clear(path),
    canClearSavedEdits: (path) => !!savedEdits?.canClear(path),
    showInFolder: (path) => {
      if (!hasBackendClient()) return;
      void getBackendClient().openOutputFolder(path).then((result) => {
        if (!result.ok) toast(result.error.message, "err");
      });
    },
    saveGif: (path) => saveAsGif(path),
    copyFiles: (paths) => {
      if (!hasBackendClient() || !paths.length) return;
      const client = getBackendClient();
      void (paths.length === 1 ? client.copyFile(paths[0]!) : client.copyFiles(paths)).then((result) => {
        if (!result.ok) toast(result.error.message, "err");
        else toast(paths.length === 1 ? "File copied to clipboard." : `${paths.length} files copied to clipboard.`, "ok");
      });
    },
    rename: (path) => fileActions?.rename(path),
    remove: (paths) => {
      for (const path of paths) library.removeClip(path);
    },
    moveToTrash: (paths) => fileActions?.moveToTrash(paths),
    trashName: () => fileActions?.trashName() ?? "Trash",
    renameBusy: (path) => renameBusyReason(session.clips[path]),
    fileBusy: (path) => fileBusyReason(session.clips[path]),
  });

  // resting the pointer on a Library row shows its video beside it
  installHoverPreview({
    document: windowRef.document,
    window: windowRef,
    clip: (path) => session.clips[path],
    selectedPath: () => session.selPath,
    busy: () => !!windowRef.document.querySelector("#clips .clip.dragging, #library-menu:not([hidden]), #add-menu:not([hidden])"),
    frames: async (path, start, step, count) => {
      if (!hasBackendClient()) return null;
      const result = await getBackendClient().getTimelineFrames(path, start, step, count, "whole", false);
      return result.ok ? result.value : null;
    },
    release: (token) => {
      if (hasBackendClient()) void getBackendClient().releaseMediaToken(token).catch(() => {});
    },
    formatTime,
  });

  installAddMenu({
    document: windowRef.document,
    window: windowRef,
    run: (action) => {
      if (action === "files") void library.browse();
      else if (action === "folder") void addFolder();
      else if (hasBackendClient()) void pasteFiles();
    },
  });

  queue = installQueue({
    session,
    byId,
    getBackendClient,
    renderClips: () => { library.renderClips(); encoding?.updateActionButtons(); },
    isReordering: () => library.isReordering(),
    workflow: () => encoding?.workflow() ?? 0,
    addFiles: (files) => library.addFiles(files),
    removeClip: (path) => library.removeClip(path),
    editCount: (path) => history.editCount(path),
    onSendto: (data) => handleSendto(data),
    canDragOut: () => exportDragOut,
    moveOriginals: (originals) => fileActions?.moveOriginals(originals),
    trashName: () => fileActions?.trashName() ?? "Trash",
    originalGone: (path) => goneOriginals.has(path),
    previewReport: async () => {
      if (!hasTauriInvoke(windowRef)) return null;
      const report = await readPlayerReport();
      const path = session.selPath;
      // the shell knows its own player; only the page knows a video went to the built-in one
      if (!report || !path || !nativeRefused.has(path)) return report;
      return { ...report, videoFallback: nativeRefused.get(path) || "no reason given" };
    },
  });

  let workspaceCutTask = false;

  // finished exports offer dragging out only where the desktop shell can start a file drag
  void fetchPlatformCapabilities().then((caps) => {
    trashPlatform = caps.platform === "windows" || caps.platform === "linux" ? caps.platform : null;
    exportDragOut = supportsFileDragOut(caps);
    if (exportDragOut) library.renderClips();
  });

  encoding = installEncodingControls({
    session,
    byId,
    getBackendClient,
    showProfileImport: async () => {
      if (encoding.workflow() === 2) return;
      panels?.setInspectorTab("export");
      const right = byId("right");
      if (right?.inert) panels?.toggleWorkspacePanel("inspector");
      await Promise.all(right?.getAnimations().map(animation => animation.finished.catch(() => undefined)) ?? []);
    },
    syncFrameExport: () => {
      frameExport?.sync();
      refreshMix(false);
    },
    syncSelects: () => selects.sync(windowRef.document),
    syncTransformControls: () => transform.syncTransformControls(),
    paintCropOverlay: () => transform.paintCropOverlay(),
    cropTransformForRequest: (clip) => transform.cropTransformForRequest(clip),
    restoreTimelineHeight: (value) => timeline.restoreTimelineHeight(value),
    orderedClipKeys: () => library.orderedClipKeys(),
    actionButtonsChanged: () => {
      join?.refresh();
      gifDialog?.queueChanged();
      exportCompare?.refresh();
    },
    singleExportQueued: (itemId) => queue?.watchSingleExport(itemId),
    audioRequestPayload: (clip) =>
      audio.requestPayload(clip) as Record<string, unknown>,
    selectCutSegment: (index, time) => {
      timeline.selectSegment(index, false);
      player.seekPreview(SegmentEditing.timelineTimeAt(timeline.playbackSegments(), time, index));
    },
    moveCutStarts: (clip,plan) => {
      const moved = segmentsAtExportedStarts(clip,plan,clip.probeData?.duration ?? 0);
      if (!moved.ok) {
        toast(moved.message,"err");
        return false;
      }
      history.action(clip.path,() => {
        timeline.setClipSegments(clip,moved.segments,clip.activeSegment);
      },"move to keyframes");
      timeline.syncTimelineUI();
      audio.render();
      library.renderClips();
      return true;
    },
    pollQueue: () => queue.pollQueue(),
    showExport: (itemId) => queue.showExport(itemId),
    renderClips: () => library.renderClips(),
    paintCutTimeline: () => {
      timeline.paintCutOverlay();
      // a cut plays only the source's own sound, and none without Include audio
      refreshMix(false);
      const cutTask = encoding?.workflow() === 2;
      if (cutTask !== workspaceCutTask) {
        workspaceCutTask = cutTask;
        panels?.applyWorkspacePanels();
        // segment and audio track labels say whether mutes apply to the current task
        timeline.syncTimelineUI();
      }
    },
  });

  settings = installSettings({
    session,
    byId,
    getBackendClient,
    syncSelects: () => selects.sync(windowRef.document),
    reloadEditorSettings: async (preserveExportSettings = false) => {
      await encoding.loadSettings(preserveExportSettings);
      panels.applyVisibility(hiddenFor(session.appSettings));
      applyPreferences();
      sessionFiles.sync(library.orderedClipKeys());
      library.noticeMissingTools();
      library.renderClips();
    },
    setAvailableEncoders: (encoders, autoEncoders, autoEncodersCapped) =>
      encoding.setAvailableEncoders(encoders, autoEncoders, autoEncodersCapped),
    useProfile: (profileId) => encoding.useProfile(profileId),
    copyDiagnostics: () => queue.copyDiagnostics(),
    checkForUpdates: () => checkUpdatesFromSettings(),
    showShortcutGuide: () => shortcutDialog.openDialog(),
  });

  selects.sync(windowRef.document);

  shortcutDialog = installShortcutDialog({
    document: {
      body: windowRef.document.body,
      get activeElement() {
        const active = windowRef.document.activeElement;
        return active instanceof HTMLElement ? active : null;
      },
      getElementById: (id) =>
        windowRef.document.getElementById(id) as
          | (HTMLElement & { disabled: boolean })
          | null,
      querySelectorAll: (selectors) => windowRef.document.querySelectorAll(selectors),
    },
    addEventListener: (type, listener) => windowRef.addEventListener(type, listener),
    prepareModalBox: (className) => {
      const box = byId("mod-box");
      if (!box) throw new Error("Missing #mod-box");
      box.className = className;
      return box;
    },
    closeMod,
    openMod: () => setModalOverlayOpen(true),
    changeShortcuts: () => void settings.open("keyboard"),
  });
  // buttons show the keys the user chose, and follow any later change
  onShortcutsChanged(() => syncShortcutHints(windowRef.document));
  configureModalHandlers({
    closeMod: () => {
      setModalOverlayOpen(false);
      shortcutDialog.resetDialog(true);
    },
    prepareModalBox: (className) => {
      shortcutDialog.resetDialog(false);
      const box = byId("mod-box");
      if (!box) throw new Error("Missing #mod-box");
      box.className = className;
      return box;
    },
  });

  history.updateButtons();

  // Compare and the LUT's own compare both draw a line over the picture, so one turns the other off
  const lutCompareToggle = byId<HTMLInputElement>("lut-compare-toggle");
  exportCompare = installExportCompare({
    document: windowRef.document,
    video: byId<HTMLVideoElement>("vid")!,
    client: getBackendClient,
    request: () => encoding?.compareRequest() ?? null,
    aim: () => encoding?.compareAim() ?? "",
    goal: () => encoding?.compareGoal() ?? "size",
    playhead: () => player?.timelineTime() ?? 0,
    playing: () => player?.isPlaying() ?? false,
    continueAt: (time) => player?.continuePlaybackAt(time),
    duration: () => timeline.videoDuration(),
    onChange: (on) => {
      if (on && lutCompareToggle?.checked) {
        lutCompareToggle.checked = false;
        lutCompareToggle.dispatchEvent(new Event("change", { bubbles: true }));
      }
    },
  });
  lutCompareToggle?.addEventListener("change", () => {
    if (lutCompareToggle.checked) exportCompare?.toggle(false);
  });
  exportCompare.refresh();

  frameExport = installFrameExport({
    byId,
    notify: toast,
    client: getBackendClient,
    pictureClipboard: () => hasBackendClient() && typeof getBackendClient().copyFrame === "function",
    ready: () => isProbeReady(session.selPath ? session.clips[session.selPath] : null) && player.sourceTime() != null,
    capture: () => {
      const clip = session.selPath ? session.clips[session.selPath] : undefined;
      if (!clip || !isProbeReady(clip) || player.sourceTime() == null) return null;
      const crop = transform.cropTransformForRequest(clip);
      return {
        source: clip.path,
        name: clip.name,
        time: player.captureFrameTime(),
        ...(crop ? { transform: crop } : {}),
        lut: encoding.readLut(),
      };
    },
  });

  function refreshEditor(): void {
    library?.renderClips();
    timeline.syncTimelineUI();
    transform.syncTransformControls();
    transform.paintCropOverlay();
    panels.renderClipDetails();
    requestPreview();
  }

  function handleSendto(data: unknown): void {
    const profileId =
      isRecord(data) && typeof data.profile_id === "string" ? data.profile_id : "";
    if (!profileId) return;
    const select = byId<HTMLSelectElement>("prof-sel");
    if (select) select.value = profileId;
    encoding.onProfileChange();
  }

  function numericValue(target: HTMLElement): number {
    return Number(target.dataset.actionValue);
  }

  function installActionBindings(): void {
    const handlers: DelegatedHandlers = {
      click: {
        "workspace-toggle": (target) =>
          panels.toggleWorkspacePanel(
            (target.dataset.actionValue ?? "") as never,
          ),
        "workspace-close-panels": () => panels.closeWorkspacePanels(true),
        "history-undo": () => history.undo(),
        "history-redo": () => history.redo(),
        "shortcuts-open": () => shortcutDialog.openDialog(),
        "settings-toggle": () => settings.toggle(),
        "settings-open-profiles": () => void settings.open("profiles"),
        "inspector-tab": (target) => panels.setInspectorTab(target.dataset.actionValue ?? ""),
        "browse-videos": () => void library.browse(),
        "library-find-open": () => library.openFind(),
        "library-find-close": () => library.closeFind(true),
        "remove-all-clips": () => library.removeAllClips(),
        "browse-audio": () => void audio.browse(),
        "player-step-frame": (target) => player.stepFrame(numericValue(target)),
        "player-toggle-play": () => player.togglePlay(),
        "player-toggle-mute": () => player.toggleMute(),
        "player-fullscreen": () => player.toggleFullscreen(),
        "player-save-frame": () => void frameExport?.save(),
        "player-compare": () => exportCompare?.toggle(),
        "player-copy-frame": () => void frameExport?.copy(),
        "player-video-info": () => videoInfo.toggle(),
        "transform-crop-aspect": (target) =>
          transform.setCropAspect(target.dataset.aspect ?? "off"),
        "transform-rotation": (target) =>
          transform.setVideoRotation(Number(target.dataset.rotation)),
        "transform-flip": (target) =>
          transform.toggleVideoFlip(
            (target.dataset.actionValue as "horizontal" | "vertical") ?? "horizontal",
          ),
        "transform-sizing": (target) =>
          transform.setSizingMode(target.dataset.sizing ?? "fit"),
        "transform-reset-all": () => transform.resetVideoTransform(),
        "audio-toggle-master": () => audio.toggleMaster(),
        "audio-toggle-fragment-mute": () => audio.toggleFragmentMute(),
        "audio-toggle-source-mute": () => audio.toggleSourceMute(),
        "encoding-workflow": (target) => encoding.setWf(numericValue(target)),
        "encoding-save-profile": () => void encoding.saveProfileChanges(),
        "encoding-save-profile-as": () => void encoding.saveProfileAs(),
        "encoding-import-settings": () => void encoding.importSettings(),
        "encoding-reset-profile": () => encoding.resetToProfile(),
        "profile-menu-toggle": () => encoding.toggleProfileMenu(),
        "profile-choose": (target) => encoding.chooseProfile(target.dataset.profileId ?? ""),
        "encoding-toggle-advanced": () => encoding.toggleAdvanced(),
        "encoding-run-selected": () => void encoding.compressOne(),
        "encoding-run-all": () => void encoding.compressAll(),
        "encoding-run-copy": () => void encoding.compressCopy(),
        "encoding-run-segment": () => void encoding.exportSelectedSegment(),
        "encoding-run-each": () => void encoding.exportEachSegment(),
        "encoding-save-gif": () => saveAsGif(session.selPath),
        "playback-speed-reset": () => player.resetSpeed(),
        "timeline-add-segment": () => timeline.addSegment(),
        "timeline-keyframe": (target) => timeline.seekToKeyframe(numericValue(target) < 0 ? -1 : 1),
        "cut-set-point": (target) =>
          timeline.trimActiveSegmentToPlayhead(target.dataset.actionValue === "end" ? "end" : "start"),
        "cut-go-point": (target) => timeline.goToCutPoint(target.dataset.actionValue === "end" ? "end" : "start"),
        "timeline-split": () => timeline.splitAtPlayhead(),
        "timeline-add-marker": () => timeline.addMarker(),
        "timeline-remove-segment": () => timeline.removeActiveSegment(),
        "timeline-reset-segments": () => timeline.resetSegments(),
        "timeline-toggle-snap": () => rememberTimelineToggle({timeline_snap:timeline.toggleSnap()}),
        "timeline-toggle-keyframes": () => rememberTimelineToggle({timeline_keyframes:timeline.toggleKeyframes()}),
        "timeline-reset-height": (_target, event) =>
          timeline.resetTimelineHeight(event as MouseEvent),
        "timeline-fit": () => timeline.fitTimeline(),
        "timeline-nudge-zoom": (target) => timeline.nudgeTimelineZoom(numericValue(target)),
        "encoding-goal": (target) => encoding.chooseGoal(target.dataset.goal ?? ""),
        "encoding-chip": (target) => encoding.onEncoderChip(target.dataset.chip ?? ""),
        "queue-stop-after-current": () => queue.stopAfterCurrent(),
        "queue-pause": () => void queue.togglePause(),
        "queue-cancel-all": () => queue.cancelAll(),
        "queue-clear-finished": () => void queue.clearFinished(),
        "queue-move-originals": () => queue.moveOriginals(),
        "queue-retry-all": () => void queue.retryAll(),
        "queue-resume": () => void queue.resumeExports(),
        // a click with no pointer behind it came from Enter or Space
        "exports-toggle": (_target, event) => queue.toggleExports((event as MouseEvent).detail === 0),
        "export-item-cancel": (target) => void queue.cancelQueueItem(target.dataset.itemId ?? ""),
        "export-item-retry": (target) => void queue.retryQueueItem(target.dataset.itemId ?? ""),
        "export-item-show": (target) => void queue.openResult(target.dataset.resultPath ?? ""),
        "export-item-copy-file": (target) => void queue.copyResult(target.dataset.itemId ?? ""),
        "exports-copy-files": (target) => void queue.copyResults((target.dataset.itemIds ?? "").split(",").filter(Boolean)),
        "export-item-open": (target) => void queue.openExportFile(target.dataset.itemId ?? ""),
        "export-item-copy-details": (target) => void queue.copyDiagnostics(target.dataset.itemId ?? ""),
        "export-item-remove": (target) => void queue.removeQueueItem(target.dataset.itemId ?? ""),
        "modal-close-overlay": (target, event) => {
          if (event.target === target) closeActiveModal();
        },
      },
      input: {
        "encoding-resolution": () => encoding.onResolutionGeometryChanged(),
        "player-volume": (target) => player.setVol((target as HTMLInputElement).value),
        "encoding-target-size": (target) =>
          encoding.onSize((target as HTMLInputElement).value),
        "encoding-quality": (target) =>
          encoding.onQuality((target as HTMLInputElement).value),
        "encoding-frame-rate": (target) =>
          encoding.onFpsSlider((target as HTMLInputElement).value),
        "timeline-zoom": (target) =>
          timeline.setTimelineZoomFromSlider((target as HTMLInputElement).value),
      },
      change: {
        "library-sort": (target) => library.setLibraryOrder((target as HTMLSelectElement).value),
        "encoding-profile": () => encoding.onProfileChange(),
        "encoding-badge-size": (target) =>
          encoding.onBadgeSize((target as HTMLInputElement).value),
        "encoding-badge-quality": (target) =>
          encoding.onBadgeQuality((target as HTMLInputElement).value),
        "encoding-resolution-facade": (target) =>
          encoding.onExportResolutionChoice((target as HTMLSelectElement).value),
        "encoding-preview-dirty": () => encoding.reqPreviewAndDirty(),
        "encoding-frame-rate-facade": (target) =>
          encoding.onExportFrameRateChoice((target as HTMLSelectElement).value),
        "encoding-keep-audio": () => encoding.onKeepAudio(),
        "encoding-encoder": () => encoding.onEncChange(),
        "encoding-speed": () => encoding.onSpeedChange(),
        "encoding-two-pass": () => encoding.onTwoPassChange(),
        "encoding-max-bitrate": () => encoding.onMaxBitrate(),
        "encoding-ten-bit": () => encoding.onTenBit(),
        "encoding-native-preset": () => encoding.onNativePresetChange(),
        "encoding-rate-control": () => encoding.onRcChange(),
      },
    };
    bindDelegatedEvents(windowRef.document.body, handlers);
  }

  const importDeps: ImportDeps = {
    listFolders: (paths) => getBackendClient().listFolderVideos(paths),
    addVideos: (paths) => library.addFiles([...paths]),
    addAudio: (paths) => audio.addAudioFiles([...paths], []),
    confirm: confirmToast,
    toast,
  };

  // dropped and pasted files go to the same places (the clipboard is filtered already)
  function importFiles(paths: readonly string[]): void {
    const deps: ImportDeps = {
      ...importDeps,
      importProfiles: (paths) => void encoding.importProfileFiles(paths),
      ...(encoding.canImportSettings() ? { importSettings: (path: string) => void encoding.importSettingsFile(path) } : {}),
    };
    void importPaths(paths, deps);
  }

  async function addFolder(): Promise<void> {
    if (!hasBackendClient()) return;
    const picked = await getBackendClient().pickFolder();
    if (!picked.ok) {
      toast(withReason("Couldn’t add the folder.", picked.error.message), "err");
      return;
    }
    if (!picked.value.path) return;
    const listed = await getBackendClient().listFolderVideos([picked.value.path]);
    if (!listed.ok) {
      toast(FOLDER_READ_ERROR, "err");
      return;
    }
    addFolderVideos(listed.value, importDeps);
  }

  // a clipboard without files adds nothing and says nothing, like pasting into an empty field;
  // a settings code in copied text is taken as settings
  async function pasteFiles(): Promise<void> {
    const result = await getBackendClient().readClipboardFiles();
    if (!result.ok) {
      toast(withReason("Couldn’t paste videos.", result.error.message), "err");
      return;
    }
    if (result.value.files.length) {
      importFiles(result.value.files);
      return;
    }
    const code = await getBackendClient().readClipboardCode();
    if (code.ok && code.value.code !== null) await encoding.offerSettingsCode(code.value.code);
  }

  function installEditorShortcuts(): void {
    shortcuts.registerAction("file.add-videos", () => {
      void library.browse();
    });
    shortcuts.registerAction("library.find", {
      enabled: () => library.orderedClipKeys().length > 0,
      execute: () => {
        // at 960 the Library is a drawer, so it opens first
        if (!windowRef.document.body.classList.contains("library-panel-open")) panels.toggleWorkspacePanel("library");
        library.openFind();
      },
    });
    shortcuts.registerAction("library.choose-all", {
      enabled: () => library.orderedClipKeys().length > 1,
      execute: () => library.chooseAll(),
    });
    shortcuts.registerAction("file.paste-videos", {
      enabled: () => hasBackendClient(),
      execute: () => {
        void pasteFiles();
      },
    });
    // the same removal as the card's remove button, so Undo and kept edits work the same way
    shortcuts.registerAction("media.remove-current", {
      enabled: () => session.selPath !== null,
      execute: () => {
        if (session.selPath) library.removeClip(session.selPath);
      },
    });
    shortcuts.registerAction("settings.open", () => {
      settings.toggle();
    });
    shortcuts.registerAction("app.exit", {
      enabled: () => hasBackendClient(),
      execute: () => {
        if (hasBackendClient()) void getBackendClient().closeWindow();
      },
    });
    // the export button's arrow menu is a <details>, which Esc doesn't close by itself
    const openExportMenu = (): HTMLDetailsElement | null =>
      windowRef.document.querySelector<HTMLDetailsElement>("#export-go .export-actions[open]");
    shortcuts.registerAction("ui.dismiss", {
      enabled: () =>
        !!windowRef.document.getElementById("mod-overlay")?.classList.contains("open") ||
        !!openExportMenu() ||
        windowRef.document.body.classList.contains("settings-open") ||
        videoInfo.open() ||
        library.selectedPaths().length > 1 ||
        audio.hasSelection(),
      execute: () => {
        const exportMenu = openExportMenu();
        if (windowRef.document.getElementById("mod-overlay")?.classList.contains("open")) {
          closeActiveModal();
        } else if (exportMenu) {
          exportMenu.removeAttribute("open");
          exportMenu.querySelector<HTMLElement>("summary")?.focus();
        } else if (windowRef.document.body.classList.contains("settings-open")) {
          settings.close();
        } else if (videoInfo.open()) {
          videoInfo.close();
        } else if (library.selectedPaths().length > 1) {
          // chosen videos go back to the one on the stage, as the bar's clear button does
          library.clearChoice();
        } else {
          audio.selectVideoTrack();
        }
      },
    });
    shortcuts.registerAction("playback.toggle", {
      enabled: () => session.selPath !== null,
      execute: () => player.togglePlay(),
    });
    shortcuts.registerAction("playback.save-frame", {
      enabled: () => frameExport?.available() ?? false,
      execute: () => void frameExport?.save(),
    });
    shortcuts.registerAction("playback.copy-frame", {
      enabled: () => frameExport?.canCopy() ?? false,
      execute: () => void frameExport?.copy(),
    });
    shortcuts.registerAction("playback.fullscreen", {
      enabled: () => session.selPath !== null,
      execute: () => player.toggleFullscreen(),
    });
    // a double-click on the picture fills the screen too, as in most players; the crop box, the
    // compare dividers and other controls on the picture keep their own clicks
    windowRef.document.getElementById("stage")?.addEventListener("dblclick", (event) => {
      const target = event.target instanceof Element ? event.target : null;
      if (session.selPath === null || target?.closest("#crop-selection, button, input, select, [role='slider'], #video-info")) return;
      player.toggleFullscreen();
    });
    shortcuts.registerAction("playback.video-info", {
      enabled: () => videoInfo.open() || videoInfo.available(),
      execute: () => videoInfo.toggle(),
    });
    shortcuts.registerAction("playback.step-backward", {
      enabled: () => session.selPath !== null,
      execute: () => player.stepFrame(-1),
    });
    shortcuts.registerAction("playback.step-forward", {
      enabled: () => session.selPath !== null,
      execute: () => player.stepFrame(1),
    });
    // the skip length is a setting; anything unexpected falls back to 3 seconds
    const skipSeconds = (): number => {
      const value = Number(session.appSettings.skip_seconds);
      return [1, 3, 5, 10].includes(value) ? value : 3;
    };
    shortcuts.registerAction("playback.seek-backward", {
      enabled: () => session.selPath !== null,
      execute: () => player.seekBy(-skipSeconds()),
    });
    shortcuts.registerAction("playback.seek-forward", {
      enabled: () => session.selPath !== null,
      execute: () => player.seekBy(skipSeconds()),
    });
    for (const [command, direction] of [["playback.slower", -1], ["playback.faster", 1]] as const) {
      shortcuts.registerAction(command, {
        enabled: () => session.selPath !== null,
        execute: () => player.changeSpeed(direction),
      });
    }
    for (const [command, direction] of [["timeline.previous-cut", -1], ["timeline.next-cut", 1]] as const) {
      shortcuts.registerAction(command, {
        enabled: () => session.selPath !== null,
        execute: () => {
          const video = byId<HTMLVideoElement>("vid");
          const duration = timeline.videoDuration() ?? 0;
          if (!video || !duration) return;
          const point = cutPointNear(timeline.playbackSegments(), player.timelineTime(), direction, duration, timeline.markerTimes());
          if (point != null) player.seekPreview(point);
        },
      });
    }
    shortcuts.registerAction("playback.seek-start", {
      enabled: () => session.selPath !== null,
      execute: () => player.seekPreview(0),
    });
    shortcuts.registerAction("playback.seek-end", {
      enabled: () => session.selPath !== null,
      execute: () => player.seekPreview(timeline.videoDuration() ?? 0),
    });
    shortcuts.registerAction("media.select-previous", {
      enabled: () => session.selPath !== null,
      execute: () => library.moveSelection(-1),
    });
    shortcuts.registerAction("media.select-next", {
      enabled: () => session.selPath !== null,
      execute: () => library.moveSelection(1),
    });
    // the bottom export button's own press, so the key does nothing while the button can't be used
    shortcuts.registerAction("export.selected", {
      enabled: () => byId<HTMLButtonElement>("btn-one")?.disabled === false,
      execute: () => void encoding.compressOne(),
    });
    // a task hidden in Settings has no tab and no shortcut
    for (const [command, id, index] of [["task.compress", "wf-c", 0], ["task.upscale", "wf-u", 1], ["task.cut", "wf-l", 2], ["task.motionade", "wf-m", 3]] as const) {
      shortcuts.registerAction(command, {
        enabled: () => {
          const tab = byId(id);
          return !!tab && !tab.hidden && !tab.classList.contains("user-hidden");
        },
        execute: () => encoding.setWf(index),
      });
    }
  }

  function installFileDropHandlers(): void {
    let dragDepth = 0;
    const isFileDrag = (event: DragEvent): boolean =>
      Array.from(event.dataTransfer?.types ?? []).includes("Files");
    const isTextDrag = (event: DragEvent): boolean =>
      Array.from(event.dataTransfer?.types ?? []).includes("text/plain") && !isFileDrag(event);
    const isTextField = (event: DragEvent): boolean =>
      event.target instanceof Element && event.target.closest("input, textarea, [contenteditable]:not([contenteditable='false'])") !== null;
    const overlay = byId("drag-overlay");
    const overlayTitle = overlay?.querySelector("h2");
    const dropZone = byId("drop-z");
    // armed enables the fade-out; see #drag-overlay.armed. Tuck's own drag out offers nothing to add
    const showOverlay = (): void => {
      if (!queue?.isDraggingOut()) overlay?.classList.add("show", "armed");
    };
    // the shell names the dragged files as they come in, so the words say what letting go does
    const nameDrop = (paths: readonly string[]): void => {
      if (!overlayTitle) return;
      overlayTitle.textContent = isSettingsDrop(paths) && encoding.canImportSettings()
        ? "Drop to import settings"
        : isProfileDrop(paths)
          ? "Drop to import profiles"
          : "Drop videos or audio anywhere";
    };
    windowRef.document.body.addEventListener("dragenter", (event) => {
      if (!isFileDrag(event)) return;
      event.preventDefault();
      dragDepth += 1;
      showOverlay();
    });
    windowRef.document.body.addEventListener("dragover", (event) => {
      if (isTextDrag(event) && !isTextField(event)) {
        event.preventDefault();
        return;
      }
      if (!isFileDrag(event)) return;
      event.preventDefault();
      showOverlay();
    });
    windowRef.document.body.addEventListener("dragleave", (event) => {
      if (!isFileDrag(event) && dragDepth === 0) return;
      event.preventDefault();
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) overlay?.classList.remove("show");
    });
    windowRef.document.body.addEventListener("drop", (event) => {
      dragDepth = 0;
      overlay?.classList.remove("show");
      dropZone?.classList.remove("over");
      if (isFileDrag(event)) event.preventDefault();
      else if (isTextDrag(event) && !isTextField(event)) {
        event.preventDefault();
        const code = settingsCodeText(event.dataTransfer?.getData("text/plain") ?? "");
        if (code) void encoding.offerSettingsCode(code);
      }
    });
    dropZone?.addEventListener("dragover", (event) => {
      if (!isFileDrag(event)) return;
      event.preventDefault();
      dropZone.classList.add("over");
    });
    dropZone?.addEventListener("dragleave", () => dropZone.classList.remove("over"));
    dropZone?.addEventListener("drop", (event) => {
      event.preventDefault();
      dropZone.classList.remove("over");
    });

    // Tauri intercepts OS file drops before the WebView, so HTML5 `drop` never
    // carries file paths; real import comes from the webview drag-drop event
    if (hasTauriInvoke(windowRef)) {
      void (async () => {
        try {
          const { getCurrentWebview } = await import("@tauri-apps/api/webview");
          await getCurrentWebview().onDragDropEvent((event) => {
            const payload = event.payload;
            if (payload.type === "enter") {
              nameDrop(payload.paths);
              showOverlay();
            } else if (payload.type === "over") {
              showOverlay();
            } else if (payload.type === "leave") {
              overlay?.classList.remove("show");
            } else if (payload.type === "drop") {
              overlay?.classList.remove("show");
              dropZone?.classList.remove("over");
              // letting go of an export over Tuck cancels its drag rather than adding the file
              if (!queue?.isDraggingOut(payload.paths)) importFiles(payload.paths);
            }
          });
        } catch (error) {
          console.error("[tuck] could not attach webview drag-drop listener", error);
        }
      })();
    }
  }

  let queueTimer: number | null = null;

  async function startApp(): Promise<void> {
    if (started || !shellReady || !backendReady || !pendingLaunch) return;
    started = true;
    const launch = pendingLaunch;
    pendingLaunch = null;
    encoding.updateSizePresets(10);
    try {
      await encoding.loadSettings();
      setShortcutOverrides(session.appSettings.shortcut_overrides);
      panels.applyVisibility(hiddenFor(session.appSettings));
      encoding.openTask(launch.task, true);
      timeline.setSnap(session.appSettings.timeline_snap !== false);
      timeline.setKeyframes(session.appSettings.timeline_keyframes !== false);
      applyPreferences();
      panels.setInspectorTab(
        InspectorUi.startupTab(
          String(session.appSettings.inspector_start_panel ?? ""),
          String(session.appSettings.last_inspector_panel ?? ""),
        ),
        false,
      );
      library.noticeMissingTools();
      syncStartScreen();
    } catch {
      toast("Could not load settings.", "err");
    }
    // Hardware playback: the native player takes over before any video is shown
    const nativePreview = hasTauriInvoke(windowRef) ? (await fetchPlatformCapabilities()).nativePreview : "off";
    nativeOffered = nativePreview === "engine" || nativePreview === "player";
    if (nativeOffered) usePlayer(true, true);
    if (
      session.appSettings.check_updates !== false &&
      shouldShowUpdater(await fetchPlatformCapabilities())
    )
      void checkUpdates(true);
    if (queueTimer === null) {
      queueTimer = windowRef.setInterval(() => {
        void queue.pollQueue();
        void queue.pollIpc();
      }, 500);
    }
    const files =
      launch.files?.filter((file): file is string => typeof file === "string") ?? [];
    const reopen = reopenFiles(files, launch.sendto);
    sessionFiles.remember(reopen);
    if (files.length) library.addFiles(files);
    else if (reopen.length) library.addFiles(reopen);
    if (launch.sendto !== undefined && launch.sendto !== null) handleSendto(launch.sendto);
  }

  // last session's videos come back only for a plain launch; files sent to Tuck win
  function reopenFiles(files: readonly string[], sendto: unknown): string[] {
    if (session.appSettings.reopen_last_videos !== true) return [];
    const stored = session.appSettings.last_session_files;
    if (!Array.isArray(stored)) return [];
    const paths = stored.filter((path): path is string => typeof path === "string");
    return files.length || (sendto !== undefined && sendto !== null) ? [] : paths;
  }

  function initApp(data: unknown): void {
    const launch = launchData(data);
    if (started) {
      const files = launch.files?.filter((file): file is string => typeof file === "string") ?? [];
      if (launch.task) encoding.openTask(launch.task, false);
      if (files.length) {
        library.addFiles(files);
        // videos sent to an open Tuck (Send To, Open with) were asked for by name, so the first
        // one is shown; a drop adds to the Library and keeps the current video
        const sent = files.find((file) => session.clips[file]);
        if (sent && sent !== session.selPath) library.selectClip(sent);
      }
      if (launch.sendto !== undefined && launch.sendto !== null) handleSendto(launch.sendto);
      return;
    }
    pendingLaunch = launch;
    void startApp();
  }

  function attachBackendClient(): void {
    backendReady = true;
    void startApp();
  }

  installActionBindings();
  installEditorShortcuts();
  installFileDropHandlers();

  return {
    start() {
      shellReady = true;
      void startApp();
    },
    attachBackendClient,
    initApp,
    session,
  };
}

export type { EditorClip };
export { formatBytes, formatTime, errorSummary, showMod, closeMod, confirmToast, SegmentEditing };
