import { getBackendClient, hasBackendClient } from "../../backend/client.ts";
import { probeStatus } from "../../state/probe.ts";
import * as TuckLayout from "../../ui/layout.ts";
import type { TimeFormat } from "../../backend/types.ts";
import { formatTime } from "../editor/format.ts";
import { formatClockTime } from "../editor/time-format.ts";
import type { EditorClip, EditorSession } from "../editor/session.ts";
import { toast } from "../editor/toast.ts";
import { recordedCommand } from "../history/history.ts";
import { mediaSeconds } from "../export/cut-state.ts";
import * as Keyframes from "./keyframes.ts";
import * as SegmentEditing from "./segments.ts";
import * as TimelineCore from "./timeline-core.ts";
import { withShortcut } from "../shortcuts/shortcuts.ts";
import { frameLayout, FrameStripStore, type FrameSprite } from "./frames.ts";
import { installMarkers, splitAtMarkers as splitSegmentsAtMarkers, type MarkerApi } from "./markers.ts";
import { installEditMenu } from "./edit-menu.ts";
import { installHoverTime } from "./hover-time.ts";
import { installGoToTime } from "./go-to-time.ts";
import { takeOut } from "./ripple.ts";

export interface TimelineHost {
  session: EditorSession;
  byId: (id: string) => HTMLElement | null;
  documentRef?: Document;
  windowRef?: Window & typeof globalThis;
  toast?: typeof toast;
  formatTime?: (seconds: number) => string;
  timeFormat?: () => TimeFormat;
  updateTime?: () => void;
  seekPreview?: (sec: number) => void;
  seekToRatio?: (ratio: number) => void;
  renderClips?: () => void;
  reqPreview?: () => void;
  paintCropOverlay?: () => void;
  setPreviewSec?: (sec: number | null) => void;
  getPreviewSec?: () => number | null;
  flushVideoSeek?: () => void;
  // the lossless cut task shows keyframes and where each cut really starts
  cutTask?: () => boolean;
  // the right-click menu's export of one segment alone, named for the task ("Compress segment")
  exportSegment?: { label: () => string; run: (index: number) => void };
  showCutRow?: (index: number, time: number) => void;
  AudioTimeline?: {
    isSourceGroupSelected?: () => boolean;
    paintSource?: () => void;
    paintMixer?: () => void;
    render: () => void;
    splitSelected?: (time?: number) => void;
    hasSelection?: () => boolean;
    selectVideoTrack?: () => void;
    selectClip?: (trackId: string, clipId: string | null | undefined) => void;
    deleteSelected?: () => void;
    toggleSegmentMute?: (index: number) => void;
  };
  History?: {
    begin?: (path: string | null, label?: string) => void;
    commit?: () => void;
    cancel?: () => void;
    revert?: () => void;
    action?: <T>(path: string | null, fn: () => T, label?: string) => T;
  };
  TuckShortcuts?: {
    registerAction: (
      id: string,
      action: (() => void) | { enabled?: () => boolean; execute: () => void },
    ) => void;
  };
}

export type TimelineApi = ReturnType<typeof installTimeline>;

type SegmentLike = SegmentEditing.SegmentRange & { badge?: string; index?: number };

// a pressed trim edge waits as "in-pending"/"out-pending" until the pointer really moves
type TimelineDrag = "in" | "out" | "in-pending" | "out-pending" | "ruler" | "seek" | "segment-pending" | "segment";

const EMPTY_TIMELINE_STATUS: "empty" = "empty";

function isHtmlElement(value: EventTarget | null): value is HTMLElement {
  return (
    value !== null &&
    typeof value === "object" &&
    "classList" in value &&
    "dataset" in value
  );
}

function isVideoElement(value: HTMLElement | null): value is HTMLVideoElement {
  return (
    value !== null &&
    "currentTime" in value &&
    "volume" in value &&
    "paused" in value
  );
}

function isInputElement(value: HTMLElement | null): value is HTMLInputElement {
  return value !== null && "value" in value;
}

function isButtonElement(value: Element | null): value is HTMLButtonElement {
  return value !== null && "disabled" in value && "type" in value;
}

function isDisableableElement(
  value: HTMLElement | null,
): value is HTMLButtonElement | HTMLInputElement {
  return value !== null && "disabled" in value;
}

function arrayItem<T>(items: readonly T[], index: number): T | null {
  return items[index] ?? null;
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

// what each element was last given, so repaints during a drag write only what changed
const writtenStyles = new WeakMap<HTMLElement, Map<string, string>>();

function writeStyles(element: HTMLElement, styles: Record<string, string>): void {
  let written = writtenStyles.get(element);
  if (!written) writtenStyles.set(element, (written = new Map()));
  for (const [name, value] of Object.entries(styles)) {
    if (written.get(name) === value) continue;
    written.set(name, value);
    element.style.setProperty(name, value);
  }
}

function writeAttributes(element: Element, attributes: Record<string, string>): void {
  for (const [name, value] of Object.entries(attributes)) {
    if (element.getAttribute(name) !== value) element.setAttribute(name, value);
  }
}

function writeText(element: Element, text: string): void {
  if (element.textContent !== text) element.textContent = text;
}

function selectedClip(session: EditorSession): EditorClip | null {
  return session.selPath ? session.clips[session.selPath] ?? null : null;
}

interface ErrorTimelineViewState {
  readonly status: "error";
  readonly items: SegmentEditing.TimelineViewItem[];
}

type DisplayTimelineViewState = SegmentEditing.TimelineViewState | ErrorTimelineViewState;

export function installTimeline(host: TimelineHost) {
  const session = host.session;
  const byId = (id: string): HTMLElement | null => host.byId(id);
  const documentRef = host.documentRef ?? document;
  const windowRef = host.windowRef ?? window;
  const fmtt = host.formatTime ?? formatTime;
  const notify = host.toast ?? toast;
  const currentVideo = (): HTMLVideoElement | null => {
    const candidate = byId("vid");
    return isVideoElement(candidate) ? candidate : null;
  };
  let _previewSecLocal: number | null = null;
  // made once the timeline's own functions exist; painting before that has no markers to show
  let markerApi: MarkerApi | null = null;
let snapOn = true;
  let keyframesOn = true;
  // the keyframe a dragged start copies from, lit while the drag lasts, and where the drag is
  let _kfLanding: { at: number; from: number } | null = null;
  let timelineZoom = 1;
  let TL_ZOOM_MIN = TimelineCore.ZOOM_MIN;
  let TL_SNAP_PX = 8;
  let frameView: ReturnType<typeof frameLayout> | null = null;
  const frameStore = new FrameStripStore({
    request: async (request) => {
      const result = await getBackendClient().getTimelineFrames(
        request.path, request.start, request.step, request.count, request.mode, request.exact,
      );
      if (!result.ok) throw new Error(result.error.message);
      return result.value;
    },
    release: (token) => {
      if (hasBackendClient()) void getBackendClient().releaseMediaToken(token).catch(() => {});
    },
    changed: paintFrameTiles,
    load: loadFrameSprite,
  });

  function loadFrameSprite(sprite: FrameSprite): Promise<boolean> {
    return new Promise((resolve) => {
      const image = new windowRef.Image();
      const timeout = windowRef.setTimeout(() => finish(false), 15_000);
      function finish(ok: boolean) {
        windowRef.clearTimeout(timeout);
        image.onload = image.onerror = null;
        resolve(ok);
      }
      // decoded before it is shown: WebKitGTK otherwise paints a new strip a frame or two late,
      // and the lane flashed empty as new pictures replaced the ones standing in
      image.onload = () => {
        if (!(image.naturalWidth > 0)) return finish(false);
        image.decode().then(() => finish(true), () => finish(true));
      };
      image.onerror = () => finish(false);
      image.src = sprite.url;
    });
  }

  // a drag repaints every frame, and WebKitGTK paints a newly made picture a frame or more late,
  // so the pictures stay the same elements and only what changed is written
  function paintFrameTiles(): void {
    const layer = byId("tl-segments");
    if (!layer) return;
    const ranges = layer.querySelectorAll<HTMLElement>(".tl-segment");
    let anyShown = false;
    for (const [segment, range] of ranges.entries()) {
      const surface = range.querySelector<HTMLElement>(".tl-segment-surface");
      if (!surface) continue;
      let pictures = surface.querySelector<HTMLElement>(".tl-frames");
      const old = new Map<string, HTMLElement>();
      for (const picture of pictures ? Array.from(pictures.children) : []) {
        if (picture instanceof HTMLElement) old.set(picture.dataset.frameIndex ?? "", picture);
      }
      let shown = 0;
      for (const tile of frameView?.tiles ?? []) {
        if (tile.segment !== segment || !frameView) continue;
        const ready = frameStore.get(tile.index);
        // until the new spacing's pictures are in, a kept one of the same moment stands in
        const standIn = ready ? null : frameStore.standIn(tile.index * frameView.step);
        const sprite = ready ?? standIn?.sprite;
        if (!sprite) continue;
        if (!pictures) {
          pictures = documentRef.createElement("span");
          pictures.className = "tl-frames";
          pictures.setAttribute("aria-hidden", "true");
          surface.prepend(pictures);
        }
        const key = String(tile.index);
        let picture = old.get(key);
        old.delete(key);
        if (!picture) {
          picture = documentRef.createElement("span");
          picture.className = "tl-frame";
          picture.dataset.frameIndex = key;
          pictures.append(picture);
        }
        const position = standIn ? standIn.tile : Math.round(tile.index - sprite.start / sprite.step);
        writeStyles(picture, {
          left: tile.left + "px",
          width: frameView.tileWidth + "px",
          "background-image": `url(${JSON.stringify(sprite.url)})`,
          "background-size": frameView.tileWidth * sprite.columns + "px 100%",
          "background-position": -position * frameView.tileWidth + "px 0",
        });
        shown++;
      }
      for (const picture of old.values()) picture.remove();
      if (!shown) pictures?.remove();
      range.classList.toggle("has-frames", shown > 0);
      anyShown ||= shown > 0;
    }
    // a class rather than #timeline:has(.has-frames): with that, Chromium restyled every keyframe
    // divider on any change in the page, and an hour of keyframes made each step slow
    byId("timeline")?.classList.toggle("frames-shown", anyShown);
  }

  function refreshFrames(): void {
    const clip = selectedClip(session);
    const track = byId("tl-track");
    const viewport = byId("sequence-frame");
    const surface = byId("tl-segments")?.querySelector<HTMLElement>(".tl-segment-surface");
    const duration = clip && probeStatus(clip) === "ready" ? videoDuration() : 0;
    if (session.appSettings.timeline_frames === false || !clip || !track || !viewport || !surface || !duration || !hasBackendClient()) {
      frameView = null;
      frameStore.clear();
      paintFrameTiles();
      return;
    }
    const bounds = track.getBoundingClientRect();
    const visible = viewport.getBoundingClientRect();
    frameView = frameLayout({
      duration, trackWidth: bounds.width, tileHeight: surface.getBoundingClientRect().height,
      visibleStart: Math.max(0, visible.left - bounds.left) / bounds.width * duration,
      visibleEnd: Math.min(bounds.width, visible.right - bounds.left) / bounds.width * duration,
      segments: clipSegments(clip, duration),
    });
    if (frameView.step > 0) frameStore.update({
      path: session.selPath ?? "", duration, step: frameView.step,
      mode: session.appSettings.timeline_frame_mode === "whole" ? "whole" : "center",
      chunks: frameView.chunks, exact: timelineZoom > TL_ZOOM_MIN,
    });
    paintFrameTiles();
  }

let _tlDrag: TimelineDrag | null = null;
let _MIN_TRIM = SegmentEditing.MIN_DURATION;

let _segmentDragOffset = 0;
let _segmentPointerX = 0;
let _segmentClickTime = 0;
let _segmentSlip = false;
let _segmentSlipSource: SegmentEditing.SegmentRange[] = [];
let _SEGMENT_DRAG_THRESHOLD = 5;
// a trim follows the pointer from where the edge was grabbed, and only once it moves this far
let _trimGrabOffset = 0;
let _trimPointerX = 0;
const _TRIM_DRAG_THRESHOLD = 3;
// shades of the accent's segment fill, so neighbouring segments stay apart in any accent color
let _SEGMENT_COLORS = [50, 36, 44, 20, 60, 28].map(
  (share) => `color-mix(in srgb, var(--seg-fill) ${share}%, var(--raised))`,
);

 function segmentColor(index: number) {
   return _SEGMENT_COLORS[index % _SEGMENT_COLORS.length] ?? "var(--seg-fill)";
 }

function formatSelectedDuration(seconds: number) {
  if (seconds < 60)
    return seconds.toFixed(2).replace(/\.?0+$/, "") + "s";
  return fmtt(seconds);
}

function videoDuration() {
  const selected = selectedClip(session);
  if (selected?.probeData && Number.isFinite(selected.probeData.duration)) {
    return selected.probeData.duration ?? 0;
  }
  const candidate = byId("vid");
  const v = isVideoElement(candidate) ? candidate : null;
  if (v && v.duration && isFinite(v.duration)) return v.duration;
  return 0;
}

function clipSegments(c: EditorClip | null | undefined, fullDur: number) {
  if (!fullDur || fullDur <= 0) return [];
  return SegmentEditing.segmentsForClip(c, fullDur);
}

function activeSegmentIndex(c: EditorClip | null | undefined, segments: SegmentLike[]) {
  let index = c && Number.isInteger(c.activeSegment) ? c.activeSegment : 0;
  return Math.max(0, Math.min(segments.length - 1, index));
}

function clipHasTrim(c: EditorClip | null | undefined, fullDur: number) {
  let segments = clipSegments(c, fullDur);
  return !SegmentEditing.isFullSource(segments, fullDur);
}

function setClipSegments(c: EditorClip | null | undefined, segments: SegmentLike[], active: unknown) {
  if (!c) return;
  c.segments = segments.map(function(segment: SegmentLike) {
    const item: SegmentEditing.SegmentRange = {
      start: segment.start,
      end: segment.end,
    };
    if (segment.muted) item.muted = true;
    if (segment.sourceStart != null) item.sourceStart = segment.sourceStart;
    return item;
  });
  const requested = typeof active === "number" && Number.isFinite(active) ? active : 0;
  c.activeSegment = Math.max(0, Math.min(c.segments.length - 1, requested));
  c.trimStart = null;
  c.trimEnd = null;
  c.planData = null;
}

function playbackSegments() {
  return clipSegments(selectedClip(session), videoDuration());
}

function cutOverlay() {
  if (!host.cutTask?.()) return null;
  const clip = selectedClip(session);
  const full = videoDuration();
  if (!clip || !(full > 0) || probeStatus(clip) !== "ready") return null;
  const state = clip.cutState;
  const frame = state?.analysis?.analysis?.frame_duration;
  const sourceStrip = Keyframes.keyframeStrip(state?.analysis, full);
  const ranges = clipSegments(clip, full);
  const placed = SegmentEditing.hasPlacement(ranges);
  const times = placed ? [...new Set(ranges.flatMap(segment => {
    const source = segment.sourceStart ?? segment.start;
    return sourceStrip.times.filter(time => time >= source && time <= source + segment.end - segment.start)
      .map(time => time + segment.start - source);
  }))].sort((a, b) => a - b) : sourceStrip.times;
  return {
    clip,
    full,
    strip: { times, coverage: placed && sourceStrip.coverage !== 1 ? null : sourceStrip.coverage },
    sourceStrip,
    // the last plan stays drawn while a changed request is planned, as in the Inspector
    plan: state?.plan ?? (state?.error ? null : state?.shown) ?? null,
    // half a frame, so the keyframe under the playhead counts as the current one
    tolerance: frame ? mediaSeconds(frame) / 2 : 0.001,
  };
}

function keyframesNear(times: readonly number[]) {
  const overlay = keyframesOn ? cutOverlay() : null;
  if (!overlay) return [];
  const ranges = clipSegments(overlay.clip, overlay.full);
  const active = ranges[activeSegmentIndex(overlay.clip, ranges)];
  if (active?.sourceStart != null) {
    const offset = active.start - active.sourceStart;
    return times.flatMap(time => Keyframes.keyframeSnapCandidates(overlay.sourceStrip.times, time - offset)).map(time => time + offset);
  }
  return times.flatMap((time) => Keyframes.keyframeSnapCandidates(overlay.strip.times, time));
}

function paintCutOverlay() {
  const overlay = cutOverlay();
  if (_previewSecLocal != null) paintPlayerTime(_previewSecLocal, videoDuration());
  paintTimelineReadout(_previewSecLocal ?? 0, videoDuration());
  const lane = byId("kf-lane");
  const toggle = byId("btn-kf-toggle");
  const tlIn = byId("tl-in");
  const tlOut = byId("tl-out");
  const segmentsLayer = byId("tl-segments");
  if (toggle) {
    toggle.hidden = !host.cutTask?.();
    if (isButtonElement(toggle)) toggle.disabled = !overlay;
  }
  byId("btn-snap-toggle")?.setAttribute(
    "data-tip",
    host.cutTask?.() ? "Snap to keyframes, playhead and clip edges" : "Snap to playhead and clip edges",
  );
  const marks = byId("tl-cut-marks");
  for (const segment of documentRef.querySelectorAll(".tl-segment.has-sliver")) {
    segment.classList.remove("has-sliver");
    segment.querySelector(".tl-cut-note")?.remove();
    if (isHtmlElement(segment)) segment.style.removeProperty("--sliver");
  }
  if (lane) {
    lane.hidden = !overlay || !keyframesOn;
    // a dragged start shows every keyframe it could land on
    lane.classList.toggle("dragging", _tlDrag === "in");
  }
  paintKeyframeGuides();
  if (!overlay) {
    if (marks) Keyframes.renderCutMarks(marks, [], 1);
    tlIn?.removeAttribute("aria-valuetext");
    tlOut?.removeAttribute("aria-valuetext");
    paintCutPoints(null);
    return;
  }
  const { clip, full, strip, plan } = overlay;
  const segments = clipSegments(clip, full);
  if (lane && keyframesOn) {
    Keyframes.renderKeyframeStrip(lane, strip, full);
    lane.style.setProperty("--kf-mask", Keyframes.keyframeLaneMask(segments, full));
  }
  const active = activeSegmentIndex(clip, segments);
  const slivers: Keyframes.CutSliver[] = [];
  const inClip = new Set<number>();
  for (const [index, segment] of segments.entries()) {
    const sliver = Keyframes.sliverFor(index, segment, plan?.segments[index]);
    if (!sliver) continue;
    slivers.push(sliver);
    const range = segmentsLayer?.querySelector('.tl-segment[data-segment-index="' + index + '"]') ?? null;
    if (isHtmlElement(range)) {
      range.classList.add("has-sliver");
      range.style.setProperty("--sliver", (sliver.delta / (segment.end - segment.start)) * 100 + "%");
      if (showCutNote(range, sliver)) inClip.add(index);
    }
  }
  if (marks) Keyframes.renderCutMarks(marks, slivers, full, inClip);
  const bounds = arrayItem(segments, active);
  const planSegment = plan?.segments[active] ?? null;
  if (bounds) {
    const current = Keyframes.planMatches(bounds, planSegment) ? planSegment : null;
    tlIn?.setAttribute("aria-valuetext", Keyframes.handleValueText("start", bounds.start, current));
    tlOut?.setAttribute("aria-valuetext", Keyframes.handleValueText("end", bounds.end, current));
  }
  paintCutPoints(slivers.find((sliver) => sliver.index === active) ?? null);
}

// the keyframe the playhead sits on, or the two either side, are lit; a dragged start lights
// the keyframe it copies from instead
function paintKeyframeGuides(sec?: number) {
  const layer = byId("kf-guides");
  if (!layer) return;
  const overlay = keyframesOn ? cutOverlay() : null;
  layer.hidden = !overlay;
  if (!overlay) return;
  const video = currentVideo();
  const time = sec ?? _previewSecLocal ?? (video && Number.isFinite(video.currentTime) ? video.currentTime : 0);
  if (_tlDrag === "in") {
    const landing = _kfLanding;
    const late = landing && landing.at - landing.from > overlay.tolerance ? landing.at - landing.from : 0;
    Keyframes.renderKeyframeGuides(layer, [], landing?.at ?? null, overlay.full, late);
    nudgePastPlayheadTime(layer.querySelector<HTMLElement>(".kf-landing-note"));
    return;
  }
  Keyframes.renderKeyframeGuides(layer, Keyframes.keyframesAround(overlay.strip.times, time, overlay.tolerance), null, overlay.full);
}

// a keyframe just after the dragged start would put its note under the playhead's time
function nudgePastPlayheadTime(note: HTMLElement | null) {
  const time = byId("seq-playhead-time");
  if (!note || !time) return;
  note.style.removeProperty("--nudge");
  const overlap = time.getBoundingClientRect().right + 4 - note.getBoundingClientRect().left;
  if (overlap > 0) note.style.setProperty("--nudge", overlap + "px");
}

// the player bar's start and end follow the selected segment, even before keyframes are read
function paintCutPoints(sliver: Keyframes.CutSliver | null) {
  if (!host.cutTask?.()) return;
  const clip = selectedClip(session);
  const full = videoDuration() || clip?.probeData?.duration || 0;
  const segments = clip && full > 0 ? clipSegments(clip, full) : [];
  const bounds = clip ? arrayItem(segments, activeSegmentIndex(clip, segments)) : null;
  const canSet = canTrimActiveSegmentToPlayhead();
  for (const endpoint of ["start", "end"] as const) {
    const go = byId(endpoint === "start" ? "btn-cut-go-start" : "btn-cut-go-end");
    const set = byId(endpoint === "start" ? "btn-cut-set-start" : "btn-cut-set-end");
    const value = go?.querySelector(".cut-point-value");
    if (value) value.textContent = bounds ? formatTimelineTime(bounds[endpoint]) : "–:––.––";
    if (isButtonElement(go)) go.disabled = !bounds;
    if (isButtonElement(set)) set.disabled = !canSet;
  }
  const late = !!bounds && sliver?.kind === "moved";
  byId("cut-point-start")?.classList.toggle("late", late);
  const go = byId("btn-cut-go-start");
  if (go) {
    const label = late && sliver ? `Go to the start. ${Keyframes.chipLabel(sliver)}` : "Go to the start";
    go.dataset.tip = label;
    go.setAttribute("aria-label", label);
  }
}

// the end is where the removed part begins, so going there shows the last kept frame
function goToCutPoint(endpoint: "start" | "end") {
  const clip = selectedClip(session);
  const full = videoDuration() || clip?.probeData?.duration || 0;
  if (!clip || !(full > 0)) return;
  const segments = clipSegments(clip, full);
  const bounds = arrayItem(segments, activeSegmentIndex(clip, segments));
  if (!bounds) return;
  const frame = 1 / (clip.probeData?.fps || 30);
  host.seekPreview?.(endpoint === "start" ? bounds.start : Math.max(bounds.start, bounds.end - frame));
}

// the clip's length line says how late the cut starts when the whole line fits; narrow clips
// hide or cut that line short, so their chip above the cut says it instead
function showCutNote(range: HTMLElement, sliver: Keyframes.CutSliver): boolean {
  const line = range.querySelector<HTMLElement>(".tl-segment-label");
  if (!line) return false;
  const note = documentRef.createElement("span");
  note.className = sliver.kind === "exact" ? "tl-cut-note exact" : "tl-cut-note";
  note.textContent = Keyframes.chipText(sliver.kind, sliver.delta);
  line.append(note);
  if (line.getClientRects().length && line.scrollWidth <= line.clientWidth) return true;
  note.remove();
  return false;
}

function setKeyframes(on: boolean) {
  keyframesOn = on;
  const button = byId("btn-kf-toggle");
  if (button) {
    button.classList.toggle("on", keyframesOn);
    button.setAttribute("aria-pressed", String(keyframesOn));
  }
  paintCutOverlay();
}

function toggleKeyframes(): boolean {
  setKeyframes(!keyframesOn);
  return keyframesOn;
}

function seekToKeyframe(direction: -1 | 1) {
  const overlay = cutOverlay();
  const video = currentVideo();
  if (!overlay) return;
  const time = host.getPreviewSec?.() ?? (video && Number.isFinite(video.currentTime) ? video.currentTime : 0);
  const target = Keyframes.adjacentKeyframe(overlay.strip.times, time, direction, overlay.tolerance);
  if (target != null) host.seekPreview?.(target);
}

// [ and ] on a focused handle move that edge; elsewhere the global shortcut moves the playhead
function moveHandleToKeyframe(e: KeyboardEvent) {
  const target = isHtmlElement(e.target) ? e.target : null;
  if (!target || (target.id !== "tl-in" && target.id !== "tl-out")) return;
  const overlay = cutOverlay();
  if (!overlay) return;
  e.preventDefault();
  const endpoint = target.id === "tl-in" ? "start" : "end";
  const current = paintTrimChrome().bounds[endpoint];
  const next = Keyframes.adjacentKeyframe(
    overlay.strip.times,
    current,
    e.key === "[" ? -1 : 1,
    overlay.tolerance,
  );
  if (next == null) return;
  host.History?.begin?.(session.selPath, endpoint === "start" ? "trim start" : "trim end");
  const value = endpoint === "start" ? applyTrimStart(next, false) : applyTrimEnd(next, false);
  host.History?.commit?.();
  paintTrimChrome();
  if (value != null) host.seekPreview?.(value);
  host.renderClips?.();
  host.reqPreview?.();
  if (host.AudioTimeline) host.AudioTimeline.render();
}


function formatSegmentTime(seconds: number) {
  let centiseconds = Math.round(Math.max(0, seconds) * 100);
  let wholeSeconds = Math.floor(centiseconds / 100);
  let fraction = centiseconds % 100;
  return fmtt(wholeSeconds) +
    (fraction ? "." + String(fraction).padStart(2, "0").replace(/0$/, "") : "");
}

function paintTrimChrome() {
  let c = selectedClip(session);
  const status = c ? probeStatus(c) : "empty";
  let full = status === "ready" ? videoDuration() : 0;
  let view: DisplayTimelineViewState = SegmentEditing.timelineViewState(c, full);
  if (status === "error") view = { status: "error", items: [] };
  let ready = view.status === "ready";
  let editor = byId("audio-editor");
  let emptyState = byId("timeline-empty");
  if (editor) {
    editor.classList.toggle("is-empty", view.status === "empty");
    editor.classList.toggle("is-loading", view.status === "loading");
    editor.classList.toggle("is-error", view.status === "error");
  }
  if (emptyState) {
    emptyState.hidden = ready;
    let emptyTitle = emptyState.querySelector(".timeline-empty-title");
    let emptyCopy = emptyState.querySelector(".timeline-empty-copy");
    if (emptyTitle)
      emptyTitle.textContent =
        view.status === "loading"
          ? "Preparing timeline"
          : view.status === "error"
            ? "Clip details unavailable"
            : "No video selected";
    if (emptyCopy)
      emptyCopy.textContent =
        view.status === "loading"
          ? "Reading clip duration and audio tracks"
          : view.status === "error"
            ? "Retry from the Video inspector to enable editing."
          : "Choose a video from the Library to view its timeline.";
  }
  let ruler = byId("sequence-ruler");
  if (ruler) {
    ruler.classList.toggle("hid", !ready);
    if (ready) paintSequenceRuler(full);
  }
  byId("tl-corner-time")?.classList.toggle("hid", !ready);
  let segmentsLayer = byId("tl-segments");
  let timeline = byId("timeline");
  if (timeline) {
    timeline.setAttribute("aria-disabled", ready ? "false" : "true");
    timeline.setAttribute("tabindex", ready ? "0" : "-1");
  }
  for (const id of ["tl-in", "tl-out", "seq-playhead-layer"]) {
    byId(id)?.classList.toggle("hid", !ready);
  }
  markerApi?.paint();
  for (const id of ["btn-seq-split", "btn-marker", "btn-snap-toggle", "audio-add", "tl-zoom-slider"]) {
    const control = byId(id);
    if (isDisableableElement(control)) control.disabled = !ready;
  }
  let zoomButtons = documentRef.querySelectorAll(".dock-zoom-btn, .dock-fit-btn");
  for (const button of zoomButtons) {
    if (isButtonElement(button)) button.disabled = !ready;
  }

  let resetButton = byId("btn-segments-reset");
  let removeButton = byId("btn-segment-remove");
  let addButton = byId("btn-segment-add");
  if (!ready) {
    segmentsLayer?.replaceChildren();
    paintBlackGaps([], 0);
    refreshFrames();
    if (isButtonElement(resetButton)) {
      resetButton.disabled = true;
      resetButton.classList.add("hid");
    }
    if (isButtonElement(removeButton)) removeButton.disabled = true;
    if (isButtonElement(addButton)) {
      addButton.disabled = true;
      addButton.setAttribute("aria-disabled", "true");
      addButton.dataset.tip =
        view.status === "loading"
          ? "Preparing timeline"
          : view.status === "error"
            ? "Retry clip details first"
            : "Add a video first";
    }
    paintCutOverlay();
    return {
      full: 0,
      bounds: { start: 0, end: 0 },
      has: false,
      segments: [],
      active: 0,
      status: view.status,
    };
  }

  let segments = view.items;
  let active = activeSegmentIndex(c, segments);
  let sourceGroupSelected =
    host.AudioTimeline && typeof host.AudioTimeline.isSourceGroupSelected === "function"
      ? host.AudioTimeline.isSourceGroupSelected()
      : true;
  let bounds = segments[active];
  if (!bounds) {
    segmentsLayer?.replaceChildren();
    paintBlackGaps([], 0);
    return {
      full: 0,
      bounds: { start: 0, end: 0 },
      has: false,
      segments: [],
      active: 0,
      status: EMPTY_TIMELINE_STATUS,
    };
  }
  let startPct = full > 0 ? (bounds.start / full) * 100 : 0;
  let endPct = full > 0 ? (bounds.end / full) * 100 : 100;
  // the buttons stay the same elements from one paint to the next, so a drag moves them and the
  // pictures in them instead of making new ones (see paintFrameTiles)
  const ranges = segmentsLayer ? Array.from(segmentsLayer.children) : [];
  for (const extra of ranges.splice(segments.length)) extra.remove();
  for (const [i, segment] of segments.entries()) {
    // a lossless cut keeps the source audio of every segment
    let segmentAudioMuted = !!segment.muted && !host.cutTask?.();
    let presentation = TimelineCore.segmentPresentationState(i, active);
    const existing = ranges[i];
    const range = isButtonElement(existing ?? null) ? (existing as HTMLButtonElement) : newSegmentButton();
    if (range !== existing) {
      if (existing) existing.replaceWith(range);
      else segmentsLayer?.appendChild(range);
    }
    let touchesPrevious =
      i > 0 && Math.abs((arrayItem(segments, i - 1)?.end ?? 0) - segment.start) < 0.001;
    let touchesNext =
      i + 1 < segments.length &&
      Math.abs(segment.end - (arrayItem(segments, i + 1)?.start ?? full)) < 0.001;
    const className = presentation.className +
      (touchesPrevious ? " joins-previous" : "") +
      (touchesNext ? " joins-next" : "") +
      (range.classList.contains("has-frames") ? " has-frames" : "");
    if (range.className !== className) range.className = className;
    range.dataset.segmentIndex = String(i);
    writeStyles(range, {
      "--segment-color": segmentColor(i),
      "--clip-fill": TimelineCore.clipFill(
        "video",
        TimelineCore.videoSegmentSelected(i, active, sourceGroupSelected),
        false,
        segmentColor(i),
      ),
      left: (segment.start / (full || 1)) * 100 + "%",
      width: ((segment.end - segment.start) / (full || 1)) * 100 + "%",
    });
    writeAttributes(range, {
      "aria-label":
        "Segment " +
        (i + 1) +
        ", " +
        formatSegmentTime(segment.start) +
        " to " +
        formatSegmentTime(segment.end) +
        (segmentAudioMuted ? ", source audio muted" : "") +
        (segment.sourceStart != null ? ". Source " + formatSegmentTime(segment.sourceStart) + " to " + formatSegmentTime(segment.sourceStart + segment.end - segment.start) : "") +
        (session.appSettings.timeline_preserve_source === false
          ? ". Click to seek; drag to move and adjust source; Alt+drag to adjust source"
          : ". Click to seek; drag to move; Alt+drag to adjust source"),
      "data-tip": session.appSettings.timeline_preserve_source === false
        ? "Drag to move and adjust source · Alt+drag to adjust source"
        : "Drag to move · Alt+drag to adjust source",
      "aria-pressed": i === active && sourceGroupSelected ? "true" : "false",
    });
    const badge = range.querySelector(".tl-segment-badge");
    if (badge) writeText(badge, segment.badge ?? "");
    // every segment comes from the selected video, so the clip says how long it is rather than
    // repeating the file name; the full range is in the hover tip and the accessible name
    const nameLabel = range.querySelector(".tl-segment-label");
    if (nameLabel) writeText(nameLabel, formatSelectedDuration(segment.end - segment.start));
    const timeLabel = range.querySelector(".tl-segment-time");
    if (timeLabel) {
      writeText(
        timeLabel,
        (segment.sourceStart != null ? "Source " : "") + formatSegmentTime(segment.sourceStart ?? segment.start) +
          "–" +
          formatSegmentTime((segment.sourceStart ?? segment.start) + segment.end - segment.start) +
          " · " +
          formatSelectedDuration(segment.end - segment.start),
      );
    }
  }
  paintBlackGaps(segments, full);
  paintSelectionFrame(startPct, endPct, segmentColor(active));
  refreshFrames();
  byId("tl-in")?.setAttribute(
    "aria-valuemin",
    String(active > 0 ? arrayItem(segments, active - 1)?.end ?? 0 : 0),
  );
  byId("tl-in")?.setAttribute("aria-valuemax", String(bounds.end - _MIN_TRIM));
  byId("tl-in")?.setAttribute("aria-valuenow", String(bounds.start));
  byId("tl-out")?.setAttribute("aria-valuemin", String(bounds.start + _MIN_TRIM));
  byId("tl-out")?.setAttribute(
    "aria-valuemax",
    String(active + 1 < segments.length ? arrayItem(segments, active + 1)?.start ?? full : full),
  );
  byId("tl-out")?.setAttribute("aria-valuenow", String(bounds.end));

  let has = clipHasTrim(c, full);
  if (isButtonElement(resetButton)) {
    resetButton.disabled = !has;
    resetButton.classList.toggle("hid", !has);
  }
  if (isButtonElement(removeButton)) {
    // like Add segment, it stays focusable when it can't act, so its reason can be read and said
    const canRemove = segments.length > 1;
    removeButton.disabled = false;
    removeButton.setAttribute("aria-disabled", canRemove ? "false" : "true");
    removeButton.dataset.tip = canRemove ? withShortcut("Remove segment", "edit.delete-selection") : KEEP_ONE_SEGMENT;
    if (canRemove) removeButton.dataset.shortcutLabel = "Remove segment";
    else delete removeButton.dataset.shortcutLabel;
  }
  let canAdd = SegmentEditing.canAddSegment(segments, full || 1);
  if (isButtonElement(addButton)) {
    // stays focusable while full, so keyboard users can reach the reason and pressing it says why
    addButton.disabled = false;
    addButton.setAttribute("aria-disabled", canAdd ? "false" : "true");
    addButton.dataset.tip = canAdd ? withShortcut("Add segment", "timeline.add-segment") : NO_ROOM_FOR_SEGMENT;
    // shortcut changes refresh the tip from this label, so while full the reason stays put
    if (canAdd) addButton.dataset.shortcutLabel = "Add segment";
    else delete addButton.dataset.shortcutLabel;
  }
  paintCutOverlay();
  if (host.AudioTimeline && host.AudioTimeline.paintSource)
    host.AudioTimeline.paintSource();
  if (host.AudioTimeline && host.AudioTimeline.paintMixer)
    host.AudioTimeline.paintMixer();
  return {
    full: full,
    bounds: bounds,
    has: has,
    segments: segments,
    active: active,
    status: view.status,
  };
}

function newSegmentButton(): HTMLButtonElement {
  const range = documentRef.createElement("button");
  range.type = "button";
  range.setAttribute("aria-keyshortcuts", "ArrowLeft ArrowRight");
  const surface = documentRef.createElement("span");
  surface.className = "tl-segment-surface";
  const badge = documentRef.createElement("span");
  badge.className = "tl-segment-badge";
  badge.setAttribute("aria-hidden", "true");
  const copy = documentRef.createElement("span");
  copy.className = "tl-segment-copy";
  const content = documentRef.createElement("span");
  content.className = "tl-segment-content";
  const labels = documentRef.createElement("span");
  labels.className = "tl-segment-labels";
  const nameLabel = documentRef.createElement("span");
  nameLabel.className = "tl-segment-label";
  copy.append(nameLabel);
  labels.append(badge, copy);
  content.appendChild(labels);
  range.append(surface, content);
  const timeLabel = documentRef.createElement("span");
  timeLabel.className = "tl-segment-time";
  timeLabel.setAttribute("aria-hidden", "true");
  content.appendChild(timeLabel);
  const edgeIn = documentRef.createElement("span");
  edgeIn.className = "clip-edge start";
  edgeIn.dataset.edge = "start";
  const edgeOut = documentRef.createElement("span");
  edgeOut.className = "clip-edge end";
  edgeOut.dataset.edge = "end";
  // the edges sit inside the segment, so they say what they do instead of showing its tooltip
  edgeIn.dataset.tip = edgeOut.dataset.tip = "Drag to trim";
  range.append(edgeIn, edgeOut);
  return range;
}

function paintSelectionFrame(startPct: number, endPct: number, color: string) {
  let frame = byId("seq-selection");
  if (frame) frame.hidden = true;
  let tlIn = byId("tl-in");
  if (tlIn) {
    tlIn.classList.remove("hid");
    tlIn.classList.add("sr-handle");
    tlIn.style.left = startPct + "%";
    tlIn.style.setProperty("--segment-color", color);
  }
  let tlOut = byId("tl-out");
  if (tlOut) {
    tlOut.classList.remove("hid");
    tlOut.classList.add("sr-handle");
    tlOut.style.left = endPct + "%";
    tlOut.style.setProperty("--segment-color", color);
  }
}

// the stretch of the video the ruler last drew ticks for, so scrolling inside it draws nothing
let rulerPainted: { full: number; pps: number; start: number; end: number } | null = null;

// the times at the frame's left and right edges, plus a screen either side
function rulerWindow(full: number): { start: number; end: number } {
  const frame = byId("sequence-frame");
  const track = byId("tl-track");
  if (!frame || !track || !frame.classList.contains("is-zoomed")) return { start: 0, end: full };
  const bounds = track.getBoundingClientRect();
  const visible = frame.getBoundingClientRect();
  if (!(bounds.width > 0)) return { start: 0, end: full };
  const toTime = (x: number) => ((x - bounds.left) / bounds.width) * full;
  const margin = visible.width;
  return {
    start: Math.max(0, toTime(visible.left - margin)),
    end: Math.min(full, toTime(visible.right + margin)),
  };
}

function paintSequenceRuler(full: number) {
  let ruler = byId("sequence-ruler");
  if (!ruler) return;
  ruler.replaceChildren();
  rulerPainted = null;
  if (full <= 0) return;
  let pixelsPerSecond = timelinePxPerSecond();
  let step = TimelineCore.rulerStep(full, pixelsPerSecond);
  let majorEvery = TimelineCore.rulerMajorEvery(step, pixelsPerSecond);
  // a deep zoom on a long video would need tens of thousands of ticks, so only those near the
  // screen are drawn and scrolling draws the next ones
  const shown = rulerWindow(full);
  const range = TimelineCore.rulerTickRange(full, step, shown.start, shown.end);
  const lastTick = Math.floor(full / step + 1e-6);
  for (let index = range.first; index <= range.last; index += 1) {
    let t = index * step;
    let tick = documentRef.createElement("span");
    let isEndpoint = Math.abs(t - full) < 0.001;
    let isMajor = index % majorEvery === 0 || isEndpoint;
    tick.className = "seq-tick" + (isMajor ? " major" : "") + (index === lastTick ? " last" : "");
    tick.style.left = (t / full) * 100 + "%";
    if (isMajor) {
      let label = documentRef.createElement("span");
      label.textContent = fmtt(t);
      tick.appendChild(label);
    }
    ruler.appendChild(tick);
  }
  rulerPainted = { full, pps: pixelsPerSecond, start: shown.start, end: shown.end };
}

// scrolling a zoomed timeline draws more ruler once the screen nears the edge of what was drawn
function followRulerScroll() {
  const painted = rulerPainted;
  const full = videoDuration();
  if (!painted || !(full > 0) || painted.full !== full) return;
  const frame = byId("sequence-frame");
  const track = byId("tl-track");
  if (!frame || !track || !frame.classList.contains("is-zoomed")) return;
  const bounds = track.getBoundingClientRect();
  const visible = frame.getBoundingClientRect();
  if (!(bounds.width > 0)) return;
  const start = ((visible.left - bounds.left) / bounds.width) * full;
  const end = ((visible.right - bounds.left) / bounds.width) * full;
  if ((start >= painted.start || painted.start <= 0) && (end <= painted.end || painted.end >= full)) return;
  paintSequenceRuler(full);
}

function syncTimelineUI() {
  paintTrimChrome();
  host.updateTime?.();
  if (host.AudioTimeline) host.AudioTimeline.render();
  applyTimelineZoom();
}

function setPlayheadUI(sec: number, full?: number) {
  full = full || videoDuration();
  sec = Number.isFinite(sec) ? sec : 0;
  let pct = full > 0 ? Math.max(0, Math.min(100, (sec / full) * 100)) : 0;
  TimelineCore.placePlayhead(byId("seq-playhead"), pct);
  followPlayhead(pct);
  if (full > 0) {
    byId("timeline")?.setAttribute("aria-valuemax", String(Math.round(full)));
    byId("timeline")?.setAttribute("aria-valuenow", String(Math.round(sec)));
  }
  paintPlayerTime(sec, full || 0);
  paintTimelineReadout(sec, full || 0);
  let playheadTime = byId("seq-playhead-time");
  if (playheadTime) playheadTime.textContent = formatTimelineTime(sec);
  _previewSecLocal = sec;
  host.setPreviewSec?.(sec);
  paintKeyframeGuides(sec);
}

// the playhead time sits in the corner over the track names, next to the ruler; the length is in
// its accessible name and the player bar. In the cut task the toolbar also says how much is kept
function paintTimelineReadout(sec: number, full: number) {
  const corner = byId("tl-corner-time");
  if (corner) {
    // the time is the button that opens the field for typing another one, which stays while it's open
    const shown = byId("tl-time-go") ?? corner;
    const text = formatTimelineTime(sec);
    if (shown.textContent !== text) shown.textContent = text;
    corner.setAttribute("aria-label", "Playhead at " + text + " of " + formatTimelineTime(full));
  }
  const readout = byId("tl-time");
  if (!readout) return;
  const clip = host.cutTask?.() ? selectedClip(session) : null;
  if (!clip || !(full > 0)) {
    delete readout.dataset.kept;
    readout.hidden = true;
    readout.replaceChildren();
    return;
  }
  readout.hidden = false;
  const kept = clipSegments(clip, full).reduce((total, segment) => total + segment.end - segment.start, 0);
  // this runs with every playhead move, and only the kept length changes it
  const key = formatTimelineTime(kept) + "|" + formatTimelineTime(full);
  if (readout.dataset.kept === key) return;
  readout.dataset.kept = key;
  const words = (text: string) => {
    const span = documentRef.createElement("span");
    span.className = "tl-time-label";
    span.textContent = text;
    return span;
  };
  const value = documentRef.createElement("span");
  value.className = "tl-time-kept";
  value.textContent = formatTimelineTime(kept);
  readout.replaceChildren(words("Keeping "), value, words(" of "), formatTimelineTime(full));
}

// the cut task reads the player time to the hundredth, like the timeline
function paintPlayerTime(sec: number, full: number) {
  const timeDisplay = byId("ptime");
  if (!timeDisplay) return;
  // seconds read coarsely under the video; frames and timecode stay exact everywhere
  timeDisplay.textContent = host.cutTask?.() || (host.timeFormat?.() ?? "seconds") !== "seconds"
    ? formatTimelineTime(sec) + " / " + formatTimelineTime(full)
    : fmtt(sec) + " / " + fmtt(full);
}

function formatTimelineTime(seconds: number) {
  return formatClockTime(seconds, host.timeFormat?.() ?? "seconds", selectedClip(session)?.probeData?.fps);
}


function splitAtPlayhead() {
  if (
    host.AudioTimeline?.splitSelected &&
    host.AudioTimeline.hasSelection?.()
  ) {
    host.AudioTimeline.splitSelected();
    return;
  }
  let video = currentVideo();
  // the playhead can be ahead of the video while a seek is still settling
  splitSegmentsAt(host.getPreviewSec?.() ?? (video && Number.isFinite(video.currentTime) ? video.currentTime : 0));
}

function splitSegmentsAt(time: number) {
  const c = selectedClip(session);
  if (!c) return;
  let full = videoDuration() || c.probeData?.duration || 0;
  let result = SegmentEditing.splitAt(clipSegments(c, full), time, full);
  if (!result) {
    notify("Move the playhead inside a video clip to split it.", "err");
    return;
  }
  setClipSegments(c, result.segments, result.index);
  paintTrimChrome();
  host.seekPreview?.(time);
  host.renderClips?.();
  host.reqPreview?.();
  if (host.AudioTimeline) host.AudioTimeline.render();
}

// every marker inside a segment cuts it; the playhead's segment is the one left selected
function splitAtAllMarkers() {
  const c = selectedClip(session);
  const full = videoDuration();
  if (!c || !(full > 0) || !markerApi) return;
  const segments = splitSegmentsAtMarkers(clipSegments(c, full), markerApi.times(), full);
  if (!segments) return;
  const time = host.getPreviewSec?.() ?? 0;
  const active = Math.max(0, segments.findIndex((segment) => time >= segment.start && time < segment.end));
  setClipSegments(c, segments, active);
  paintTrimChrome();
  host.renderClips?.();
  host.reqPreview?.();
  if (host.AudioTimeline) host.AudioTimeline.render();
}

function canSplitAtMarkers() {
  const c = selectedClip(session);
  const full = videoDuration();
  return !!c && full > 0 && !!markerApi && !!splitSegmentsAtMarkers(clipSegments(c, full), markerApi.times(), full);
}

// a dragged marker snaps to the video's ends, segment edges and the playhead, like a trim does
function markerSnapTime(time: number) {
  const full = videoDuration();
  const points = [0, full, ...clipSegments(selectedClip(session), full).flatMap((segment) => [segment.start, segment.end])];
  const playhead = host.getPreviewSec?.();
  if (playhead != null) points.push(playhead);
  return snapCandidateTime(time, points, timelinePxPerSecond());
}

let _tlMoveRaf = 0;
let _tlMoveEvent: PointerEvent | null = null;


function timelineRatioFromEvent(e: PointerEvent) {
  let track = byId("tl-track");
  if (!track) return 0;
  let rect = track.getBoundingClientRect();
  if (rect.width <= 0) return 0;
  let x = e.clientX - rect.left;
  return Math.max(0, Math.min(1, x / rect.width));
}

function segmentSnapCandidates(
  segments: SegmentLike[],
  active: unknown,
  full: number,
  near: readonly number[] = [],
) {
  let points = [0, full, ...keyframesNear(near), ...(markerApi?.times() ?? [])];
  let v = currentVideo();
  if (v) points.push(host.getPreviewSec?.() ?? v.currentTime);
  for (const [i, segment] of segments.entries()) {
    if (i === active) continue;
    points.push(segment.start, segment.end);
  }
  return points;
}

function applyTrimStart(sec: number, snap?: boolean) {
  const c = selectedClip(session);
  if (!c) return null;
  let full = videoDuration() || c.probeData?.duration || 0;
  if (full <= 0) return null;
  let segments = clipSegments(c, full);
  let active = activeSegmentIndex(c, segments);
  const snapped = snap === false
    ? null
    : snapCandidate(sec, segmentSnapCandidates(segments, active, full, [sec]), timelinePxPerSecond());
  if (snapped != null) sec = snapped;
  segments = SegmentEditing.editEndpoint(segments, active, "start", sec, full);
  setClipSegments(c, segments, active);
  const start = arrayItem(segments, active)?.start ?? null;
  lastSnapTime = landedOn(start, snapped);
  lastSnapEdge = "start";
  return start;
}

function applyTrimEnd(sec: number, snap?: boolean) {
  const c = selectedClip(session);
  if (!c) return null;
  let full = videoDuration() || c.probeData?.duration || 0;
  if (full <= 0) return null;
  let segments = clipSegments(c, full);
  let active = activeSegmentIndex(c, segments);
  const snapped = snap === false
    ? null
    : snapCandidate(sec, segmentSnapCandidates(segments, active, full, [sec]), timelinePxPerSecond());
  if (snapped != null) sec = snapped;
  segments = SegmentEditing.editEndpoint(segments, active, "end", sec, full);
  setClipSegments(c, segments, active);
  const end = arrayItem(segments, active)?.end ?? null;
  lastSnapTime = landedOn(end, snapped);
  lastSnapEdge = "end";
  return end;
}

// a snapped edit can still be clamped by its neighbours; the guide only shows where the edge really is
function landedOn(edge: number | null, snapped: number | null): number | null {
  return edge != null && snapped != null && Math.abs(edge - snapped) < 1e-6 ? snapped : null;
}

function canTrimActiveSegmentToPlayhead() {
  const clip = selectedClip(session);
  if (!clip) return false;
  let full =
    videoDuration() ||
    clip.probeData?.duration ||
    0;
  let video = currentVideo();
  return full > 0 && !!video && Number.isFinite(video.currentTime);
}

// I and O act on the segment under the playhead; in an empty part a start begins a new segment
// and an end stretches the segment before it
function trimActiveSegmentToPlayhead(endpoint: "start" | "end") {
  if (!canTrimActiveSegmentToPlayhead()) return null;
  const clip = selectedClip(session);
  const video = currentVideo();
  if (!clip || !video) return null;
  const full = videoDuration() || clip.probeData?.duration || 0;
  // the playhead can be ahead of the video while a seek is still settling
  const time = host.getPreviewSec?.() ?? video.currentTime;
  const result = SegmentEditing.setBoundaryAt(clipSegments(clip, full), endpoint, time, full);
  if (!result) {
    notify(NO_ROOM_FOR_SEGMENT, "err");
    return null;
  }
  setClipSegments(clip, result.segments, result.index);
  const value = arrayItem(result.segments, result.index)?.[endpoint] ?? null;
  paintTrimChrome();
  host.renderClips?.();
  host.reqPreview?.();
  if (host.AudioTimeline) host.AudioTimeline.render();
  return value;
}

function moveActiveSegment(start: number, snap?: boolean) {
  const c = selectedClip(session);
  if (!c) return null;
  let full = videoDuration() || c.probeData?.duration || 0;
  if (full <= 0) return null;
  let segments = clipSegments(c, full);
  let active = activeSegmentIndex(c, segments);
  lastSnapTime = null;
  // a moved segment snaps by either edge; the guide marks the edge that lined up
  let guide: number | null = null;
  let snappedStart: number | null = null;
  if (snap !== false) {
    const activeSegment = arrayItem(segments, active);
    if (!activeSegment) return null;
    let duration = activeSegment.end - activeSegment.start;
    const points = segmentSnapCandidates(segments, active, full, [start, start + duration]);
    let candidates = points.reduce<number[]>(function(acc, point) {
      acc.push(point, point - duration);
      return acc;
    }, []);
    snappedStart = snapCandidate(start, candidates, timelinePxPerSecond());
    if (snappedStart != null) {
      start = snappedStart;
      guide = points.includes(snappedStart) ? snappedStart : snappedStart + duration;
    }
  }
  segments = SegmentEditing.moveSegment(segments, active, start, full, session.appSettings.timeline_preserve_source !== false);
  setClipSegments(c, segments, active);
  const moved = arrayItem(segments, active);
  if (guide != null && landedOn(moved?.start ?? null, snappedStart) != null) {
    lastSnapTime = guide;
    lastSnapEdge = guide === snappedStart ? "start" : "end";
  }
  return moved;
}

function slipActiveSegment(delta: number) {
  const clip = selectedClip(session);
  const full = videoDuration();
  if (!clip || !(full > 0)) return null;
  const segments = clipSegments(clip, full);
  const active = activeSegmentIndex(clip, segments);
  const slipped = SegmentEditing.slipSegment(segments, active, delta, full);
  setClipSegments(clip, slipped, active);
  return arrayItem(slipped, active);
}

function resetSegments() {
  const c = selectedClip(session);
  if (!c) return;
  let full = videoDuration() || c.probeData?.duration || 0;
  if (full <= 0) return;
  setClipSegments(c, SegmentEditing.fullSegment(full), 0);
  paintTrimChrome();
  host.seekPreview?.(0);
  host.renderClips?.();
  host.reqPreview?.();
  if (host.AudioTimeline) host.AudioTimeline.render();
}

function selectSegment(index: number, shouldSeek?: boolean) {
  const c = selectedClip(session);
  if (!c) return;
  let full = videoDuration() || c.probeData?.duration || 0;
  let segments = clipSegments(c, full);
  if (!segments.length) return;
  index = Math.max(0, Math.min(segments.length - 1, Number(index)));
  c.activeSegment = index;
  paintTrimChrome();
  if (shouldSeek !== false) host.seekPreview?.(arrayItem(segments, index)?.start ?? 0);
}

const NO_ROOM_FOR_SEGMENT = "Shorten a segment to make room for another";
const KEEP_ONE_SEGMENT = "Keep at least one segment. Trim it to shorten the video";

function addSegment() {
  const c = selectedClip(session);
  if (!c) return;
  let full = videoDuration() || c.probeData?.duration || 0;
  if (full <= 0) return;
  if (!SegmentEditing.canAddSegment(clipSegments(c, full), full)) {
    // a held or repeated key replaces this message instead of queuing copies
    notify(NO_ROOM_FOR_SEGMENT + ".", "err", undefined, { key: "segment-no-room" });
    return;
  }
  try {
    let pixelsPerSecond = timelinePxPerSecond();
    let preferredDuration = pixelsPerSecond > 0 ? Math.max(1, 64 / pixelsPerSecond) : 1;
    let result = SegmentEditing.addSegment(
      clipSegments(c, full),
      full,
      host.getPreviewSec?.() ?? currentVideo()?.currentTime ?? 0,
      preferredDuration,
    );
    setClipSegments(c, result.segments, result.index);
    paintTrimChrome();
    host.seekPreview?.(arrayItem(result.segments, result.index)?.start ?? 0);
    host.renderClips?.();
    host.reqPreview?.();
    if (host.AudioTimeline) host.AudioTimeline.render();
  } catch (err) {
    notify(errorMessage(err) || "No room for another segment.", "err");
  }
}

function canRemoveActiveSegment() {
  const clip = selectedClip(session);
  if (!clip) return false;
  let full = videoDuration() || clip.probeData?.duration || 0;
  return clipSegments(clip, full).length > 1;
}

// takes a stretch out of the clip's timeline and closes it up; markers and added audio after it
// slide with the picture. Null when nothing would be left
function takeOutStretch(c: EditorClip, full: number, from: number, to: number, removesFootage: boolean) {
  const result = takeOut(
    { segments: clipSegments(c, full), markers: c.markers ?? [], audio: c.audioTimeline },
    from, to, removesFootage, full,
  );
  if (!result) return null;
  c.markers = result.parts.markers;
  if (c.audioTimeline && result.parts.audio) c.audioTimeline.tracks = result.parts.audio.tracks;
  return result;
}

// the segment that now starts where the stretch was is selected, unless the edit names one, and
// the playhead goes there
function finishStretchEdit(c: EditorClip, segments: SegmentLike[], at: number, selected?: number) {
  const after = segments.findIndex((segment) => segment.start >= at - 0.000001);
  setClipSegments(c, segments, selected ?? (after >= 0 ? after : segments.length - 1));
  paintTrimChrome();
  host.seekPreview?.(at);
  host.renderClips?.();
  host.reqPreview?.();
  if (host.AudioTimeline) host.AudioTimeline.render();
}

function rippleDeleteSegment(index: number) {
  const c = selectedClip(session);
  const full = videoDuration();
  if (!c || !(full > 0)) return;
  const segments = clipSegments(c, full);
  const segment = arrayItem(segments, index);
  if (!segment) return;
  if (segments.length <= 1) {
    notify(KEEP_ONE_SEGMENT + ".", "err", undefined, { key: "segment-keep-one" });
    return;
  }
  const result = takeOutStretch(c, full, segment.start, segment.end, true);
  if (result) finishStretchEdit(c, result.parts.segments, result.at);
}

function rippleDeleteActiveSegment() {
  const c = selectedClip(session);
  if (!c) return;
  rippleDeleteSegment(activeSegmentIndex(c, clipSegments(c, videoDuration())));
}

// from the playhead to the pointer; the segment after the cut is selected
function cutOutStretch(from: number, to: number) {
  const c = selectedClip(session);
  const full = videoDuration();
  if (!c || !(full > 0)) return;
  const result = takeOutStretch(c, full, from, to, true);
  if (result) finishStretchEdit(c, result.parts.segments, result.at);
}

// a trim from the menu takes out the stretch like Cut out, so nothing is left as black, and keeps
// the trimmed segment selected: after a start trim it begins at the cut, after an end trim it ends there
function trimStretch(from: number, to: number, side: "start" | "end") {
  const c = selectedClip(session);
  const full = videoDuration();
  if (!c || !(full > 0)) return;
  const result = takeOutStretch(c, full, from, to, true);
  if (!result) return;
  const segments = result.parts.segments;
  let trimmed = -1;
  segments.forEach((segment, index) => {
    if (side === "start" ? trimmed < 0 && segment.start >= result.at - 0.000001 : segment.end <= result.at + 0.000001) trimmed = index;
  });
  finishStretchEdit(c, segments, result.at, trimmed >= 0 ? trimmed : undefined);
}

// a timeline that was never moved exports its segments back to back; once one is placed, every
// gap before the last segment is black in the export, so those gaps say so
function blackGaps(segments: readonly SegmentEditing.SegmentRange[], full: number): { start: number; end: number }[] {
  if (!(full > 0) || host.cutTask?.() || !SegmentEditing.hasPlacement(segments)) return [];
  return SegmentEditing.timelineGaps([...segments], full);
}

function blackGapAtPlayhead(): { start: number; end: number } | null {
  const c = selectedClip(session);
  const full = videoDuration();
  const time = host.getPreviewSec?.() ?? null;
  if (!c || !(full > 0) || time == null) return null;
  return blackGaps(clipSegments(c, full), full).find((gap) => time >= gap.start - 0.001 && time < gap.end) ?? null;
}

function newGapMark(): HTMLElement {
  const mark = documentRef.createElement("div");
  mark.className = "tl-gap";
  const text = documentRef.createElement("span");
  text.className = "tl-gap-text";
  const close = documentRef.createElement("button");
  close.type = "button";
  close.className = "inspector-reset tl-gap-close";
  close.textContent = "Close gap";
  mark.append(text, close);
  return mark;
}

// like the segments, the marks stay the same elements while a segment is dragged
function paintBlackGaps(segments: readonly SegmentEditing.SegmentRange[], full: number): void {
  const layer = byId("tl-gaps");
  if (layer) {
    const gaps = blackGaps(segments, full);
    const marks = Array.from(layer.children) as HTMLElement[];
    for (const extra of marks.splice(gaps.length)) extra.remove();
    for (const [i, gap] of gaps.entries()) {
      let mark = marks[i];
      if (!mark) {
        mark = newGapMark();
        layer.append(mark);
      }
      writeStyles(mark, {
        left: (gap.start / full) * 100 + "%",
        width: ((gap.end - gap.start) / full) * 100 + "%",
      });
      const length = formatSelectedDuration(gap.end - gap.start);
      const text = mark.querySelector(".tl-gap-text");
      if (text) writeText(text, `${length} of black`);
      const close = mark.querySelector(".tl-gap-close");
      if (close) {
        writeAttributes(close, {
          "aria-label": `Close the ${length} gap`,
          "data-gap-start": String(gap.start),
          "data-gap-end": String(gap.end),
        });
      }
    }
  }
  syncGapCaption();
}

// the preview's "No video at the playhead" offers Close gap while that gap exports as black
function syncGapCaption(): void {
  const close = byId("timeline-gap-close");
  if (close) close.hidden = !blackGapAtPlayhead();
}

function closeGap(start: number, end: number) {
  const c = selectedClip(session);
  const full = videoDuration();
  if (!c || !(full > 0)) return;
  const result = takeOutStretch(c, full, start, end, false);
  if (result) finishStretchEdit(c, result.parts.segments, result.at);
}

function closeAllGaps() {
  const c = selectedClip(session);
  const full = videoDuration();
  if (!c || !(full > 0)) return;
  const active = c.activeSegment;
  // from the last gap back, so the earlier ones stay where they are while the later ones close
  let gaps = SegmentEditing.timelineGaps(clipSegments(c, full), full);
  while (gaps.length) {
    const gap = gaps[gaps.length - 1]!;
    const result = takeOutStretch(c, full, gap.start, gap.end, false);
    if (!result) break;
    setClipSegments(c, result.parts.segments, active);
    const left = SegmentEditing.timelineGaps(clipSegments(c, full), full);
    if (left.length >= gaps.length) break;
    gaps = left;
  }
  const segments = clipSegments(c, full);
  finishStretchEdit(c, segments, arrayItem(segments, active)?.start ?? 0);
}

function removeSegmentAt(index: number) {
  selectSegment(index, false);
  removeActiveSegment();
}

function removeActiveSegment() {
  const c = selectedClip(session);
  if (!c) return;
  let full = videoDuration() || c.probeData?.duration || 0;
  let segments = clipSegments(c, full);
  let active = activeSegmentIndex(c, segments);
  if (segments.length <= 1) {
    notify(KEEP_ONE_SEGMENT + ".", "err", undefined, { key: "segment-keep-one" });
    return;
  }
  segments = SegmentEditing.removeSegment(segments, active, full);
  active = Math.min(active, segments.length - 1);
  setClipSegments(c, segments, active);
  paintTrimChrome();
  host.seekPreview?.(arrayItem(segments, active)?.start ?? 0);
  host.renderClips?.();
  host.reqPreview?.();
  if (host.AudioTimeline) host.AudioTimeline.render();
}

function setTrimDragCursor(active: unknown) {
  let timeline = byId("timeline");
  if (timeline) timeline.classList.toggle("trim-dragging", !!active);
  documentRef.body.classList.toggle("tl-trim-dragging", !!active);
}

function setSegmentDragCursor(active: unknown) {
  let timeline = byId("timeline");
  if (timeline) timeline.classList.toggle("segment-dragging", !!active);
  documentRef.body.classList.toggle("tl-segment-dragging", !!active);
}

function setRulerScrubCursor(active: unknown) {
  let ruler = byId("sequence-ruler");
  if (ruler) ruler.classList.toggle("scrubbing", !!active);
  documentRef.body.classList.toggle("timeline-scrubbing", !!active);
}

function onTimelinePointerDown(e: PointerEvent) {
  if (e.button != null && e.button !== 0) return;
  const target = isHtmlElement(e.target) ? e.target : null;
  host.AudioTimeline?.selectVideoTrack?.();
  const edgeCandidate = target?.closest(".clip-edge") ?? null;
  let edge = isHtmlElement(edgeCandidate) ? edgeCandidate : null;
  const segmentTarget = target?.closest<HTMLElement>(".tl-segment");
  const isSegment = !!segmentTarget;
  if (edge && edge.dataset.edge) {
    let edgeName = edge.dataset.edge;
    let edgeSegmentCandidate = edge.closest(".tl-segment");
    let edgeSegment = isHtmlElement(edgeSegmentCandidate) ? edgeSegmentCandidate : null;
    if (edgeSegment) {
      let edgeIndex = parseInt(edgeSegment.dataset.segmentIndex ?? "", 10);
      selectSegment(edgeIndex, false);
      const segmentLayer = byId("tl-segments");
      const replacement = segmentLayer?.querySelector(
        '.tl-segment[data-segment-index="' + edgeIndex + '"] .clip-edge.' +
          (edgeName === "start" ? "start" : "end"),
      ) ?? null;
      edge = isHtmlElement(replacement) ? replacement : null;
    }
    beginTrimPress(edgeName === "start" ? "in" : "out", e);
    if (edge) edge.classList.add("dragging");
    setTrimDragCursor(true);
  } else if (isSegment) {
    let index = parseInt(segmentTarget?.dataset.segmentIndex ?? "", 10);
    let full = videoDuration();
    let segments = playbackSegments();
    const segment = arrayItem(segments, index);
    if (!full || !segment) return;
    let pointerTime = timelineRatioFromEvent(e) * full;
    _segmentDragOffset = pointerTime - segment.start;
    _segmentPointerX = e.clientX;
    _segmentClickTime = pointerTime;
    _segmentSlip = e.altKey;
    _segmentSlipSource = SegmentEditing.cloneSegments(segments);
    selectSegment(index, false);
    _tlDrag = "segment-pending";
  } else if (target && target.id === "tl-in") beginTrimPress("in", e);
  else if (target && target.id === "tl-out") beginTrimPress("out", e);
  else _tlDrag = "seek";
  if (_tlDrag === "segment-pending") host.History?.begin?.(session.selPath, _segmentSlip ? "slip segment" : "move segment");
  if (target?.classList.contains("tl-handle")) {
    target.classList.add("dragging");
    setTrimDragCursor(true);
  }
  const currentTarget = isHtmlElement(e.currentTarget) ? e.currentTarget : null;
  if (e.pointerId != null && currentTarget) {
    try {
      currentTarget.setPointerCapture(e.pointerId);
    } catch (err) {}
  }
  if (_tlDrag === "seek") processTimelineMove(e);
  e.preventDefault();
}

// pressing an edge only grabs it: nothing changes, and no undo step exists, until it moves
function beginTrimPress(drag: "in" | "out", e: PointerEvent) {
  const full = videoDuration();
  const bounds = paintTrimChrome().bounds;
  const edgeTime = drag === "in" ? bounds.start : bounds.end;
  _trimGrabOffset = full > 0 ? timelineRatioFromEvent(e) * full - edgeTime : 0;
  _trimPointerX = e.clientX;
  _tlDrag = drag === "in" ? "in-pending" : "out-pending";
  host.History?.begin?.(session.selPath, drag === "in" ? "trim start" : "trim end");
}

function processTimelineMove(e: PointerEvent) {
  if (!_tlDrag) return;
  if (_tlDrag === "segment-pending") {
    if (Math.abs(e.clientX - _segmentPointerX) < _SEGMENT_DRAG_THRESHOLD) return;
    _tlDrag = "segment";
    setSegmentDragCursor(true);
  }
  if (_tlDrag === "in-pending" || _tlDrag === "out-pending") {
    if (Math.abs(e.clientX - _trimPointerX) < _TRIM_DRAG_THRESHOLD) return;
    _tlDrag = _tlDrag === "in-pending" ? "in" : "out";
  }
  let ratio = timelineRatioFromEvent(e);
  let full = videoDuration();
  if (full <= 0) return;
  let time = ratio * full;
  if (_tlDrag === "in") {
    let start = applyTrimStart(time - _trimGrabOffset);
    if (start == null) return;
    const overlay = cutOverlay();
    const at = overlay && selectedClip(session)?.cutState?.precision !== "exact"
      ? Keyframes.landingKeyframe(overlay.strip.times, start, overlay.tolerance)
      : null;
    _kfLanding = at == null ? null : { at, from: start };
    paintTrimChrome();
    paintSnapGuide(lastSnapTime);
    host.seekPreview?.(start);
  } else if (_tlDrag === "out") {
    let end = applyTrimEnd(time - _trimGrabOffset);
    if (end == null) return;
    paintTrimChrome();
    paintSnapGuide(lastSnapTime);
    host.seekPreview?.(end);
  } else if (_tlDrag === "segment") {
    let moved: SegmentEditing.SegmentRange | null;
    if (_segmentSlip) {
      const clip = selectedClip(session);
      if (!clip) return;
      const active = activeSegmentIndex(clip, _segmentSlipSource);
      const slipped = SegmentEditing.slipSegment(_segmentSlipSource, active, time - _segmentClickTime, full);
      setClipSegments(clip, slipped, active);
      moved = arrayItem(slipped, active);
    } else moved = moveActiveSegment(time - _segmentDragOffset);
    if (!moved) return;
    paintTrimChrome();
    paintSnapGuide(lastSnapTime);
    host.seekPreview?.(moved.start);
  } else {
    host.seekToRatio?.(ratio);
  }
}

function onTimelinePointerMove(e: PointerEvent) {
  if (!_tlDrag) return;
  _tlMoveEvent = e;
  if (_tlMoveRaf) return;
  _tlMoveRaf = requestAnimationFrame(function () {
    _tlMoveRaf = 0;
    let event = _tlMoveEvent;
    _tlMoveEvent = null;
    if (event) processTimelineMove(event);
  });
  e.preventDefault();
}

function onTimelinePointerUp(e: PointerEvent) {
  finishTimelineDrag(!!e && e.type === "pointercancel");
}

// Esc puts a trim or segment drag back where it started
function onTimelineDragEscape(e: KeyboardEvent) {
  if (e.key !== "Escape") return;
  if (_tlDrag !== "in" && _tlDrag !== "out" && _tlDrag !== "segment") return;
  e.preventDefault();
  e.stopPropagation();
  finishTimelineDrag(true);
}

function finishTimelineDrag(cancelled: boolean) {
  if (!_tlDrag) return;
  if (_tlMoveRaf) {
    cancelAnimationFrame(_tlMoveRaf);
    _tlMoveRaf = 0;
  }
  if (_tlMoveEvent && !cancelled) processTimelineMove(_tlMoveEvent);
  _tlMoveEvent = null;
  let wasSegmentClick = _tlDrag === "segment-pending" && !cancelled;
  let wasEdit = !cancelled && (_tlDrag === "in" || _tlDrag === "out" || _tlDrag === "segment");
  if (wasEdit) host.History?.commit?.();
  // a drag the system took away is undone rather than kept half-finished
  else if (cancelled && (_tlDrag === "in" || _tlDrag === "out" || _tlDrag === "segment")) {
    if (host.History?.revert) host.History.revert();
    else host.History?.cancel?.();
  } else host.History?.cancel?.();
  if (wasSegmentClick) host.seekPreview?.(_segmentClickTime);
  byId("tl-in")?.classList.remove("dragging");
  byId("tl-out")?.classList.remove("dragging");
  let edgeHandles = documentRef.querySelectorAll(".clip-edge.dragging");
  for (const handle of edgeHandles) handle.classList.remove("dragging");
  setTrimDragCursor(false);
  setSegmentDragCursor(false);
  if (_tlDrag === "ruler") setRulerScrubCursor(false);
  _tlDrag = null;
  _segmentSlipSource = [];
  lastSnapTime = null;
  paintSnapGuide(null);
  if (_kfLanding != null || byId("kf-lane")?.classList.contains("dragging")) {
    _kfLanding = null;
    paintCutOverlay();
  }
  if (_previewSecLocal != null) {
    host.setPreviewSec?.(_previewSecLocal);
    host.flushVideoSeek?.();
  }
  if (wasEdit) {
    if (host.AudioTimeline) host.AudioTimeline.render();
    host.renderClips?.();
    host.reqPreview?.();
  }
}

function handleTimelineEditKey(e: KeyboardEvent) {
  let v = currentVideo();
  if (!v || !(videoDuration() > 0)) return;
  if ((e.key === "[" || e.key === "]") && !e.ctrlKey && !e.altKey && !e.metaKey) {
    moveHandleToKeyframe(e);
    return;
  }
  let intent = TimelineCore.editKeyIntent(
    isHtmlElement(e.target) ? e.target : null,
    e.key,
    e.shiftKey,
  );
  if (!intent) return;
  e.preventDefault();
  host.History?.begin?.(session.selPath, intent.type === "segment" ? (e.altKey ? "slip segment" : "move segment") : intent.endpoint === "start" ? "trim start" : "trim end");
  let full = videoDuration();
  let c = selectedClip(session);
  let segments = clipSegments(c, full);
  if (!c) return;
  if (intent.type === "segment") {
    const segment = arrayItem(segments, intent.index);
    if (!segment) return;
    c.activeSegment = intent.index;
    const moved = e.altKey
      ? slipActiveSegment(intent.delta)
      : moveActiveSegment(segment.start + intent.delta, intent.snap);
    paintTrimChrome();
    if (moved) host.seekPreview?.(moved.start);
  } else {
    let state = paintTrimChrome();
    let current = state.bounds[intent.endpoint];
    let value =
      intent.endpoint === "start"
        ? applyTrimStart(current + intent.delta, intent.snap)
        : applyTrimEnd(current + intent.delta, intent.snap);
    paintTrimChrome();
    if (value != null) host.seekPreview?.(value);
  }
  host.renderClips?.();
  host.reqPreview?.();
  host.History?.commit?.();
  if (intent.type === "segment") {
    byId("tl-segments")?.querySelector<HTMLElement>(`[data-segment-index="${intent.index}"]`)?.focus({ preventScroll: true });
  }
}

(function bindTimeline() {
  let timeline = byId("timeline");
  if (!timeline) return;
  let ruler = byId("sequence-ruler");
  if (ruler) {
    ruler.addEventListener("pointerdown", function(e: PointerEvent) {
      if (e.button != null && e.button !== 0) return;
      _tlDrag = "ruler";
      setRulerScrubCursor(true);
      if (e.pointerId != null && ruler.setPointerCapture) {
        try {
          ruler.setPointerCapture(e.pointerId);
        } catch (err) {}
      }
      processTimelineMove(e);
      e.preventDefault();
    });
    ruler.addEventListener("pointermove", onTimelinePointerMove);
    ruler.addEventListener("pointerup", onTimelinePointerUp);
    ruler.addEventListener("pointercancel", onTimelinePointerUp);
  }
  timeline.addEventListener("pointerdown", onTimelinePointerDown);
  documentRef.addEventListener("keydown", onTimelineDragEscape, true);
  timeline.addEventListener("pointermove", onTimelinePointerMove);
  timeline.addEventListener("pointerup", onTimelinePointerUp);
  timeline.addEventListener("pointercancel", onTimelinePointerUp);
  let selectionLayer = byId("seq-selection-layer");
  if (selectionLayer) {
    selectionLayer.addEventListener("pointerdown", function(e: PointerEvent) {
      if (e.button != null && e.button !== 0) return;
      const target = isHtmlElement(e.target) ? e.target : null;
      if (!target || (target.id !== "tl-in" && target.id !== "tl-out")) return;
      beginTrimPress(target.id === "tl-in" ? "in" : "out", e);
      target.classList.add("dragging");
      setTrimDragCursor(true);
      if (e.pointerId != null && selectionLayer.setPointerCapture) {
        try {
          selectionLayer.setPointerCapture(e.pointerId);
        } catch (err) {}
      }
      e.preventDefault();
    });
    selectionLayer.addEventListener("pointermove", onTimelinePointerMove);
    selectionLayer.addEventListener("pointerup", onTimelinePointerUp);
    selectionLayer.addEventListener("pointercancel", onTimelinePointerUp);
    selectionLayer.addEventListener("keydown", handleTimelineEditKey);
  }
  timeline.addEventListener("click", function(e: MouseEvent) {
    const target = isHtmlElement(e.target) ? e.target : null;
    if (target?.classList.contains("tl-segment") && e.detail === 0) {
      selectSegment(parseInt(target.dataset.segmentIndex ?? "", 10), true);
    }
  });
  timeline.addEventListener("keydown", handleTimelineEditKey);
  byId("tl-cut-marks")?.addEventListener("click", function(e: MouseEvent) {
    const chip = isHtmlElement(e.target) ? e.target.closest<HTMLElement>(".edge-chip") : null;
    if (!chip) return;
    const index = Number(chip.dataset.cutChip);
    const resolved = selectedClip(session)?.cutState?.plan?.segments[index]?.resolved.start;
    if (!resolved) return;
    host.AudioTimeline?.selectVideoTrack?.();
    host.showCutRow?.(index, SegmentEditing.timelineTimeAt(playbackSegments(), mediaSeconds(resolved), index));
  });
})();


function setSnap(on: boolean) {
  snapOn = on;
  let btn = byId("btn-snap-toggle");
  if (btn) {
    btn.classList.toggle("on", snapOn);
    btn.setAttribute("aria-pressed", String(snapOn));
  }
}

function toggleSnap(): boolean {
  setSnap(!snapOn);
  return snapOn;
}

function snapCandidateTime(time: number, candidates: number[], pxPerSecond: number) {
  return snapCandidate(time, candidates, pxPerSecond) ?? time;
}

// the candidate a time snaps to, or null when none is close enough
function snapCandidate(time: number, candidates: number[], pxPerSecond: number): number | null {
  if (!snapOn || !pxPerSecond) return null;
  let thresholdSec = TL_SNAP_PX / pxPerSecond;
  let best: number | null = null;
  let bestDist = thresholdSec;
  for (let i = 0; i < candidates.length; i++) {
    let c = candidates[i];
    if (c == null) continue;
    let dist = Math.abs(c - time);
    if (dist <= bestDist) {
      bestDist = dist;
      best = c;
    }
  }
  return best;
}

// where the last trim or move snapped and with which edge, so a pointer drag can draw it;
// keyboard edits never show it
let lastSnapTime: number | null = null;
let lastSnapEdge: "start" | "end" = "start";

function paintSnapGuide(time: number | null) {
  const guide = byId("seq-snap-guide");
  if (!guide) return;
  const full = videoDuration();
  const timeline = byId("timeline");
  // the playhead follows a dragged edge and covers the line, so the snapped edge itself shows the lock
  if (time == null || !(full > 0)) {
    timeline?.removeAttribute("data-snapped");
    guide.hidden = true;
    return;
  }
  timeline?.setAttribute("data-snapped", lastSnapEdge);
  guide.style.setProperty("--snap", Math.max(0, Math.min(100, (time / full) * 100)) + "%");
  guide.hidden = false;
}

function timelinePxPerSecond() {
  let track = byId("tl-track");
  let full = typeof videoDuration === "function" ? videoDuration() : 0;
  if (!track || !full) return 0;
  return track.getBoundingClientRect().width / full;
}

function timelineAnchorRatio() {
  let full = videoDuration();
  let video = currentVideo();
  if (!full || !video || !Number.isFinite(video.currentTime)) return 0;
  return Math.min(1, Math.max(0, (host.getPreviewSec?.() ?? video.currentTime) / full));
}

function currentMaxZoom() {
  const frame = byId("sequence-frame");
  return TimelineCore.maxZoom(videoDuration(), frame ? frame.clientWidth : 0);
}

function syncZoomSlider() {
  let slider = byId("tl-zoom-slider");
  if (!isInputElement(slider)) return;
  const deepest = currentMaxZoom();
  slider.max = String(TimelineCore.zoomSliderValue(deepest));
  // a slider being dragged keeps its own value unless the zoom had to stop short of it
  if (documentRef.activeElement !== slider || Math.abs(Number(slider.value) - TimelineCore.zoomSliderValue(timelineZoom)) > 1e-6) {
    slider.value = String(TimelineCore.zoomSliderValue(timelineZoom));
  }
  const full = videoDuration();
  const span = full > 0 ? TimelineCore.visibleSpanText(full / timelineZoom) : "";
  if (span) slider.setAttribute("aria-valuetext", span + " on screen");
  else slider.removeAttribute("aria-valuetext");
}

// the zoomed track's width, or zero while the frame has no size
function applyZoomWidth(frame: HTMLElement): number {
  let zoomed = timelineZoom > TL_ZOOM_MIN;
  frame.classList.toggle("is-zoomed", zoomed);
  if (!zoomed) {
    frame.style.removeProperty("--tl-width");
    return 0;
  }
  let base = Math.max(0, frame.clientWidth - 1);
  if (base <= 0) return 0;
  let contentWidth = base * timelineZoom;
  frame.style.setProperty("--tl-width", contentWidth + "px");
  return contentWidth;
}

function finishZoom() {
  syncZoomSlider();
  let full = videoDuration();
  if (full > 0) paintSequenceRuler(full);
  refreshFrames();
  readFollowView();
}

// the zoomed view's geometry, read when it changes (zoom, scroll, resize), so following the playhead
// does no layout work in the frames of playback
let followView: TimelineCore.FollowView | null = null;
let playheadPercent = 0;
let playheadInView = true;

function readFollowView() {
  const frame = byId("sequence-frame");
  const layer = byId("seq-playhead-layer");
  followView = frame && layer && timelineZoom > TL_ZOOM_MIN && layer.offsetWidth > 0
    ? { scroll: frame.scrollLeft, width: frame.clientWidth, content: frame.scrollWidth, laneLeft: layer.offsetLeft, laneWidth: layer.offsetWidth }
    : null;
  // a view scrolled away from the playhead stays there until the playhead comes back into it
  playheadInView = !followView || TimelineCore.followScroll(followView, playheadPercent) === null;
}

// the time at a pointer position across the video lane, as a click there reads it
function timeAtClientX(clientX: number) {
  const track = byId("tl-track")?.getBoundingClientRect();
  if (!track || !(track.width > 0)) return 0;
  return Math.max(0, Math.min(1, (clientX - track.left) / track.width)) * videoDuration();
}

// a zoomed view turns a page when the playhead walks out of it, playing, stepping or jumping, but
// not while something on the timeline is dragged, nor once the view was scrolled away from it
function followPlayhead(percent: number) {
  playheadPercent = percent;
  if (!followView) return;
  const target = TimelineCore.followScroll(followView, percent);
  const wasInView = playheadInView;
  playheadInView = target === null;
  if (target === null || !wasInView || _tlDrag) return;
  const frame = byId("sequence-frame");
  if (!frame) return;
  frame.scrollLeft = target;
  followView = { ...followView, scroll: frame.scrollLeft };
  playheadInView = true;
}

function applyTimelineZoom(anchorRatio?: number) {
  let frame = byId("sequence-frame");
  if (!frame) return;
  timelineZoom = TimelineCore.clampZoom(timelineZoom, currentMaxZoom());
  let anchor = Number.isFinite(anchorRatio) ? anchorRatio : timelineAnchorRatio();
  const contentWidth = applyZoomWidth(frame);
  if (contentWidth > 0) {
    frame.scrollLeft = TimelineCore.anchorScrollLeft(frame.clientWidth, contentWidth, anchor);
  } else if (timelineZoom <= TL_ZOOM_MIN) {
    frame.scrollLeft = 0;
  }
  finishZoom();
}

function setTimelineZoom(level: number) {
  let anchor = timelineAnchorRatio();
  timelineZoom = TimelineCore.clampZoom(level, currentMaxZoom());
  applyTimelineZoom(anchor);
}

function setTimelineZoomFromSlider(value: unknown) {
  setTimelineZoom(TimelineCore.zoomFromSlider(value));
}

// each press doubles or halves what fits on screen
function nudgeTimelineZoom(delta: number) {
  setTimelineZoom(timelineZoom * 2 ** delta);
}

function fitTimeline() {
  timelineZoom = TL_ZOOM_MIN;
  applyTimelineZoom(0);
}

// zooms so the time under the pointer stays under it; nothing eases, the view follows the wheel
function zoomAroundPointer(level: number, clientX: number) {
  const frame = byId("sequence-frame");
  const track = byId("tl-track");
  if (!frame || !track) return;
  const before = track.getBoundingClientRect();
  const visible = frame.getBoundingClientRect();
  if (!(before.width > 0)) return;
  const ratio = (clientX - before.left) / before.width;
  const trackOffset = before.left - visible.left + frame.scrollLeft;
  const next = TimelineCore.clampZoom(level, currentMaxZoom());
  if (next === timelineZoom) return;
  timelineZoom = next;
  const contentWidth = applyZoomWidth(frame);
  if (contentWidth > 0) {
    const after = track.getBoundingClientRect();
    frame.scrollLeft = TimelineCore.pointerAnchoredScroll(
      trackOffset, after.width, ratio, clientX - visible.left, frame.clientWidth, frame.scrollWidth,
    );
  } else {
    frame.scrollLeft = 0;
  }
  finishZoom();
}

// Ctrl+wheel (and a touchpad pinch, which arrives as one) zooms; a plain wheel still scrolls.
// Several wheel events in one frame add up and apply once
let wheelZoomTarget: number | null = null;
let wheelZoomX = 0;
let wheelZoomFrame = 0;
function onTimelineWheel(event: WheelEvent) {
  if (!(event.ctrlKey || event.metaKey)) return;
  event.preventDefault();
  if (!session.selPath || !(videoDuration() > 0)) return;
  const from = wheelZoomTarget ?? timelineZoom;
  wheelZoomTarget = TimelineCore.wheelZoom(from, event.deltaY, event.deltaMode, currentMaxZoom());
  wheelZoomX = event.clientX;
  if (wheelZoomFrame) return;
  wheelZoomFrame = windowRef.requestAnimationFrame(() => {
    wheelZoomFrame = 0;
    const target = wheelZoomTarget;
    wheelZoomTarget = null;
    if (target != null) zoomAroundPointer(target, wheelZoomX);
  });
}

let timelineResizeState: {
  pointerId: number;
  startY: number;
  startHeight: number;
  snapTarget: number;
} | null = null;
let timelineHeightSetting = 0;
let timelineTrackCount = 2;

function updateTimelineResizeA11y(height: number) {
  let separator = byId("timeline-resizer");
  if (!separator || !TuckLayout) return;
  let bounds = TuckLayout.timelineHeightBounds(windowRef.innerHeight);
  separator.setAttribute("aria-valuemin", String(bounds.min));
  separator.setAttribute("aria-valuemax", String(bounds.max));
  separator.setAttribute("aria-valuenow", String(height));
  separator.setAttribute("aria-valuetext", height + " pixels");
}

function refreshAfterTimelineResize() {
  applyTimelineZoom();
  host.paintCropOverlay?.();
}

// height the tracks do not need goes to the Video and Source audio rows instead of sitting empty
// under them; measured with the rows at their own size
function stretchTracks(editor: HTMLElement) {
  const frame = byId("sequence-frame");
  const stack = byId("sequence-stack");
  if (!frame || !stack) return;
  const spare = Math.floor(frame.clientHeight - stack.offsetHeight);
  if (spare > 0) editor.style.setProperty("--track-stretch", spare + "px");
}

function applyTimelineHeight(value: number) {
  let editor = byId("audio-editor");
  if (!editor || !TuckLayout) return 0;
  editor.style.removeProperty("--track-stretch");
  let height = TuckLayout.clampTimelineHeight(
    value,
    windowRef.innerHeight,
    timelineTrackCount,
  );
  editor.style.height = height + "px";
  if (value <= 0) {
    const frame = byId("sequence-frame");
    const stack = byId("sequence-stack");
    if (frame && stack && frame.clientHeight > 0) {
      // include the rendered ruler, row separators, and zoom scrollbar in auto fit
      height = TuckLayout.clampTimelineHeight(
        height + stack.scrollHeight - frame.clientHeight,
        windowRef.innerHeight,
        timelineTrackCount,
      );
    }
    editor.style.height = height + "px";
  }
  stretchTracks(editor);
  updateTimelineResizeA11y(height);
  refreshAfterTimelineResize();
  return height;
}

function syncTimelineTrackCount(importedCount: number) {
  let count = Math.max(0, Math.round(Number(importedCount) || 0));
  const previousTrackCount = timelineTrackCount;
  timelineTrackCount = 2 + count;
  if (!TuckLayout) return;
  let height = TuckLayout.timelineHeightForTrackCount(
    timelineHeightSetting,
    timelineTrackCount,
    windowRef.innerHeight,
    previousTrackCount,
  );
  if (height != null) {
    if (previousTrackCount !== timelineTrackCount) timelineHeightSetting = 0;
    applyTimelineHeight(timelineHeightSetting);
  }
}

function saveTimelineHeight(value: number) {
  timelineHeightSetting = value > 0 ? Math.round(value) : 0;
  session.appSettings.timeline_height = timelineHeightSetting;
  if (!hasBackendClient()) return;
  void getBackendClient().saveSettings({ timeline_height: timelineHeightSetting })
    .then(function(response) {
      if (!response.ok) notify(response.error.message || "Could not save timeline height.", "err");
    })
    .catch(function () {
      notify("Could not save timeline height.", "err");
    });
}

function restoreTimelineHeight(value: unknown) {
  timelineHeightSetting = TuckLayout.normalizeTimelineHeightSetting(
    value,
    windowRef.innerHeight,
  );
  return applyTimelineHeight(timelineHeightSetting);
}

function beginTimelineResize(event: PointerEvent) {
  if (event.button !== 0 || !TuckLayout) return;
  let editor = byId("audio-editor");
  let separator = byId("timeline-resizer");
  if (!editor || !separator) return;
  event.preventDefault();
  const startHeight = editor.getBoundingClientRect().height;
  // the automatic height is the snap point; finding it means laying it out once, in the same frame
  const snapTarget = applyTimelineHeight(0);
  applyTimelineHeight(startHeight);
  timelineResizeState = {
    pointerId: event.pointerId,
    startY: event.clientY,
    startHeight,
    snapTarget,
  };
  documentRef.body.classList.add("timeline-resizing");
  if (separator.setPointerCapture && event.pointerId != null) {
    try {
      separator.setPointerCapture(event.pointerId);
    } catch (error) {}
  }
}

function moveTimelineResize(event: PointerEvent) {
  if (!timelineResizeState || event.pointerId !== timelineResizeState.pointerId) return;
  event.preventDefault();
  applyTimelineHeight(
    TuckLayout.snapTimelineHeight(
      timelineResizeState.startHeight + timelineResizeState.startY - event.clientY,
      timelineResizeState.snapTarget,
    ),
  );
}

function endTimelineResize(event: PointerEvent) {
  if (!timelineResizeState || event.pointerId !== timelineResizeState.pointerId) return;
  let separator = byId("timeline-resizer");
  let editor = byId("audio-editor");
  const snapTarget = timelineResizeState.snapTarget;
  timelineResizeState = null;
  documentRef.body.classList.remove("timeline-resizing");
  if (
    separator &&
    event.pointerId != null &&
    separator.releasePointerCapture &&
    separator.hasPointerCapture(event.pointerId)
  ) {
    separator.releasePointerCapture(event.pointerId);
  }
  if (!editor) return;
  const height = Math.round(editor.getBoundingClientRect().height);
  // landing on the snap point keeps the height automatic, so it follows added and removed tracks
  saveTimelineHeight(height === snapTarget ? 0 : height);
}

function handleTimelineResizeKey(event: KeyboardEvent) {
  if (!TuckLayout) return;
  let editor = byId("audio-editor");
  if (!editor) return;
  let next = TuckLayout.timelineHeightForKey(
    editor.getBoundingClientRect().height,
    event.key,
    event.shiftKey,
    windowRef.innerHeight,
  );
  if (next == null) return;
  event.preventDefault();
  saveTimelineHeight(applyTimelineHeight(next));
}

function resetTimelineHeight(event?: MouseEvent) {
  if (event) event.preventDefault();
  saveTimelineHeight(0);
  applyTimelineHeight(0);
}

function initTimelineResizer() {
  let separator = byId("timeline-resizer");
  if (!separator) return;
  windowRef.addEventListener("resize", function () {
    applyTimelineHeight(timelineHeightSetting);
  });
  separator.addEventListener("pointerdown", beginTimelineResize);
  windowRef.addEventListener("pointermove", moveTimelineResize);
  windowRef.addEventListener("pointerup", endTimelineResize);
  windowRef.addEventListener("pointercancel", endTimelineResize);
  separator.addEventListener("keydown", handleTimelineResizeKey);
  separator.addEventListener("dblclick", resetTimelineHeight);
  restoreTimelineHeight(TuckLayout.initialTimelineHeightSetting(session.appSettings));
}



  // segment edits made through the api or the keyboard are one undo step each
  const history = host.History?.action ? { action: host.History.action } : null;
  const recorded = <A extends unknown[], R>(label: string, run: (...args: A) => R) =>
    recordedCommand(history, () => session.selPath, run, label);
  const addSegmentStep = recorded("add segment", addSegment);
  const splitAtMarkersStep = recorded("split at markers", splitAtAllMarkers);
  markerApi = installMarkers({
    document: documentRef,
    window: windowRef,
    clip: () => selectedClip(session),
    duration: () => {
      const clip = selectedClip(session);
      return clip && probeStatus(clip) === "ready" ? videoDuration() : 0;
    },
    playhead: () => {
      const video = currentVideo();
      return host.getPreviewSec?.() ?? (video && Number.isFinite(video.currentTime) ? video.currentTime : 0);
    },
    seek: (time) => host.seekPreview?.(time),
    formatTime: formatTimelineTime,
    snap: markerSnapTime,
    history: host.History ?? null,
    canSplit: canSplitAtMarkers,
    splitAtMarkers: splitAtMarkersStep,
    timeline: () => byId("timeline"),
  });
  markerApi.paint();
  const markers = markerApi;
  const markerTimes = markers.times;

  const closeGapStep = recorded("close gap", closeGap);
  // pressing Close gap must not start a seek or a drag on the lane under it
  byId("tl-gaps")?.addEventListener("pointerdown", (event) => {
    if ((event.target as Element | null)?.closest(".tl-gap-close")) event.stopPropagation();
  });
  byId("tl-gaps")?.addEventListener("click", (event) => {
    const close = (event.target as Element | null)?.closest<HTMLElement>(".tl-gap-close");
    if (!close) return;
    event.stopPropagation();
    closeGapStep(Number(close.dataset.gapStart), Number(close.dataset.gapEnd));
  });
  byId("timeline-gap-close")?.addEventListener("click", () => {
    const gap = blackGapAtPlayhead();
    if (gap) closeGapStep(gap.start, gap.end);
  });
  // a video that can be pointed at: read and ready, the same one the right-click menu acts on
  const readyDuration = () => {
    const clip = selectedClip(session);
    return clip && probeStatus(clip) === "ready" ? videoDuration() : 0;
  };
  installGoToTime({
    document: documentRef,
    duration: readyDuration,
    format: () => host.timeFormat?.() ?? "seconds",
    fps: () => selectedClip(session)?.probeData?.fps,
    seek: (seconds) => host.seekPreview?.(seconds),
  });
  installHoverTime({
    document: documentRef,
    duration: readyDuration,
    timeAt: timeAtClientX,
    formatTime: formatTimelineTime,
    dragging: () => _tlDrag !== null,
  });
  installEditMenu({
    document: documentRef,
    window: windowRef,
    duration: readyDuration,
    segments: () => clipSegments(selectedClip(session), videoDuration()),
    markers: markerTimes,
    audio: () => selectedClip(session)?.audioTimeline ?? null,
    playhead: () => {
      const video = currentVideo();
      return host.getPreviewSec?.() ?? (video && Number.isFinite(video.currentTime) ? video.currentTime : 0);
    },
    timeAt: timeAtClientX,
    // a split from the menu snaps to markers and the playhead, as a dragged edge does
    snap: (time) => {
      if (!snapOn) return time;
      const points = [...markerTimes()];
      const playhead = host.getPreviewSec?.();
      if (playhead != null) points.push(playhead);
      return snapCandidateTime(time, points, timelinePxPerSecond());
    },
    formatTime: formatTimelineTime,
    selectSegment: (index) => {
      host.AudioTimeline?.selectVideoTrack?.();
      selectSegment(index, false);
    },
    split: recorded("split", splitSegmentsAt),
    trimStart: recorded("trim start", (from: number, to: number) => trimStretch(from, to, "start")),
    trimEnd: recorded("trim end", (from: number, to: number) => trimStretch(from, to, "end")),
    cutOut: recorded("cut out", cutOutStretch),
    canAddMarker: (time) => markers.canAddAt(time),
    addMarker: (time) => markers.addAt(time),
    hasSound: () => !!selectedClip(session)?.probeData?.has_audio,
    cutTask: () => !!host.cutTask?.(),
    exportSegmentLabel: () => host.exportSegment?.label() ?? "",
    exportSegment: (index) => host.exportSegment?.run(index),
    toggleSegmentMute: (index) => host.AudioTimeline?.toggleSegmentMute?.(index),
    remove: recorded("remove segment", removeSegmentAt),
    ripple: recorded("ripple delete", rippleDeleteSegment),
    closeGap: closeGapStep,
    closeAllGaps: recorded("close gaps", closeAllGaps),
    selectAudioClip: (trackId, clipId) => host.AudioTimeline?.selectClip?.(trackId, clipId),
    splitAudio: (time) => {
      host.AudioTimeline?.splitSelected?.(time);
      host.seekPreview?.(time);
    },
    removeAudio: () => host.AudioTimeline?.deleteSelected?.(),
  });

  host.TuckShortcuts?.registerAction("timeline.ripple-delete", {
    enabled: () => canRemoveActiveSegment() && host.AudioTimeline?.isSourceGroupSelected?.() !== false,
    execute: recorded("ripple delete", rippleDeleteActiveSegment),
  });

  host.TuckShortcuts?.registerAction("timeline.add-marker", {
    enabled: markers.canAdd,
    execute: markers.add,
  });

  host.TuckShortcuts?.registerAction("timeline.add-segment", {
    // a full timeline still takes the key, so adding says why it can't
    enabled: function () {
      const clip = selectedClip(session);
      if (!clip) return false;
      return (videoDuration() || clip.probeData?.duration || 0) > 0;
    },
    execute: addSegmentStep,
  });
  for (const [id, direction] of [
    ["timeline.previous-keyframe", -1],
    ["timeline.next-keyframe", 1],
  ] as const) {
    host.TuckShortcuts?.registerAction(id, {
      enabled: function () {
        return !!cutOverlay()?.strip.times.length;
      },
      execute: function () {
        seekToKeyframe(direction);
      },
    });
  }
  host.TuckShortcuts?.registerAction("timeline.zoom-in", {
    enabled: function () {
      return !!session.selPath;
    },
    execute: function () {
      nudgeTimelineZoom(1);
    },
  });
  host.TuckShortcuts?.registerAction("timeline.zoom-out", {
    enabled: function () {
      return !!session.selPath;
    },
    execute: function () {
      nudgeTimelineZoom(-1);
    },
  });
  host.TuckShortcuts?.registerAction("timeline.fit", {
    enabled: function () {
      return !!session.selPath;
    },
    execute: fitTimeline,
  });

  let api = {
    isDragging: function () { return !!_tlDrag; },
    addSegment: addSegmentStep,
    addMarker: markers.add,
    markerTimes: markers.times,
    applyTimelineZoom: applyTimelineZoom,
    canTrimActiveSegmentToPlayhead: canTrimActiveSegmentToPlayhead,
    canRemoveActiveSegment: canRemoveActiveSegment,
    clipSegments: clipSegments,
    fitTimeline: fitTimeline,
    nudgeTimelineZoom: nudgeTimelineZoom,
    paintCutOverlay: paintCutOverlay,
    paintTrimChrome: paintTrimChrome,
    refreshFrames: refreshFrames,
    playbackSegments: playbackSegments,
    syncGapCaption: syncGapCaption,
    removeActiveSegment: recorded("remove segment", removeActiveSegment),
    goToCutPoint: goToCutPoint,
    seekToKeyframe: seekToKeyframe,
    resetTimelineHeight: resetTimelineHeight,
    resetSegments: recorded("reset segments", resetSegments),
    restoreTimelineHeight: restoreTimelineHeight,
    segmentColor: segmentColor,
    setClipSegments: setClipSegments,
    setPlayheadUI: setPlayheadUI,
    setTimelineZoom: setTimelineZoom,
    setTimelineZoomFromSlider: setTimelineZoomFromSlider,
    snapCandidateTime: snapCandidateTime,
    splitAtPlayhead: recorded("split", splitAtPlayhead),
    syncTimelineTrackCount: syncTimelineTrackCount,
    syncTimelineUI: syncTimelineUI,
    timelinePxPerSecond: timelinePxPerSecond,
    toggleKeyframes: toggleKeyframes,
    toggleSnap: toggleSnap,
    setKeyframes: setKeyframes,
    setSnap: setSnap,
    trimActiveSegmentToPlayhead: recorded("trim to playhead", trimActiveSegmentToPlayhead),
    videoDuration: videoDuration,
  };
  const extended = Object.assign({}, api, {
    applyTrimStart,
    applyTrimEnd,
    selectSegment,
    moveActiveSegment,
  });
  initTimelineResizer();
  byId("sequence-frame")?.addEventListener("scroll", () => {
    refreshFrames();
    followRulerScroll();
    readFollowView();
  }, {passive:true});
  byId("sequence-frame")?.addEventListener("wheel", onTimelineWheel, {passive:false});
  let frameResize: ResizeObserver | null = null;
  if (typeof windowRef.ResizeObserver === "function") {
    frameResize = new windowRef.ResizeObserver(() => {
      refreshFrames();
      readFollowView();
    });
    for (const id of ["sequence-frame", "tl-track"]) {
      const element = byId(id);
      if (element) frameResize.observe(element);
    }
  }
  windowRef.addEventListener("pagehide", () => {
    frameResize?.disconnect();
    frameStore.clear();
  }, {once:true});
  return extended;

}
