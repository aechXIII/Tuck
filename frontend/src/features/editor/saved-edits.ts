import type { JsonObject } from "../../backend/types.ts";
import type { CropRect, Segment } from "../../types/foundation.ts";
import type {
  AudioClip,
  AudioTimelineState,
  AudioTrack,
  EditorClip,
  MuteRange,
  SourceAudioTrackState,
} from "./types.ts";

/**
 * A video's edits as Tuck keeps them between runs: what undo keeps for it (segments, crop,
 * rotation, flips, sizing, the audio timeline and the markers), without the links and pictures
 * that only last while Tuck runs. Added audio tracks keep their file's path and are opened again.
 */
export interface SavedEdits {
  readonly version: 1;
  readonly segments: Segment[] | null;
  readonly activeSegment: number;
  readonly crop: CropRect | null;
  readonly cropAspect: string;
  readonly rotation: number;
  readonly flipHorizontal: boolean;
  readonly flipVertical: boolean;
  readonly sizingMode: string;
  readonly transformOverride: boolean;
  readonly transformIntentTouched: boolean;
  readonly markers: number[];
  readonly audio: SavedAudio | null;
}

export interface SavedAudio {
  readonly enabled: boolean;
  readonly sourceMuted: boolean;
  readonly sourceGainDb: number;
  readonly sourceMuteRanges?: MuteRange[];
  readonly mixTracks?: boolean;
  readonly evenLoudness?: boolean;
  readonly extraTracks: { readonly muted: boolean; readonly gainDb: number; readonly muteRanges?: MuteRange[] }[];
  readonly tracks: SavedTrack[];
}

export interface SavedTrack {
  readonly id: string;
  readonly name: string;
  readonly path: string;
  readonly codec?: string;
  readonly color?: string;
  readonly sourceDuration: number;
  readonly muted?: boolean;
  readonly gainDb?: number;
  readonly muteRanges?: MuteRange[];
  readonly clips: AudioClip[];
}

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

// mute ranges only when there are some, so an unmuted track saves as it would have before
function withRanges(list: readonly MuteRange[] | undefined, key = "muteRanges"): Record<string, MuteRange[]> {
  return list?.length ? { [key]: list.map((range) => ({ start: range.start, end: range.end })) } : {};
}

function savedAudio(state: AudioTimelineState | null): SavedAudio | null {
  if (!state) return null;
  return {
    enabled: state.enabled !== false,
    sourceMuted: !!state.sourceMuted,
    sourceGainDb: Number.isFinite(state.sourceGainDb) ? state.sourceGainDb : 0,
    ...withRanges(state.sourceMuteRanges, "sourceMuteRanges"),
    ...(state.mixTracks !== undefined ? { mixTracks: state.mixTracks } : {}),
    ...(state.evenLoudness !== undefined ? { evenLoudness: state.evenLoudness } : {}),
    extraTracks: (state.sourceExtraTracks ?? []).map((track) => ({
      muted: !!track.muted,
      gainDb: Number.isFinite(track.gainDb) ? track.gainDb : 0,
      ...withRanges(track.muteRanges),
    })),
    tracks: state.tracks.map((track) => ({
      id: track.id,
      name: typeof track.name === "string" ? track.name : "Audio track",
      path: typeof track.path === "string" ? track.path : "",
      ...(typeof track.codec === "string" ? { codec: track.codec } : {}),
      ...(typeof track.color === "string" ? { color: track.color } : {}),
      sourceDuration: Number.isFinite(track.sourceDuration) ? track.sourceDuration : 0,
      ...(track.muted ? { muted: true } : {}),
      ...(Number.isFinite(track.gainDb) && track.gainDb ? { gainDb: track.gainDb } : {}),
      ...withRanges(track.muteRanges),
      clips: clone(track.clips),
    })),
  };
}

/** What Tuck keeps of this video's edits now. */
export function savedEditsOf(clip: EditorClip): SavedEdits {
  return {
    version: 1,
    segments: clip.segments ? clone(clip.segments) : null,
    activeSegment: clip.activeSegment || 0,
    crop: clip.crop ? { ...clip.crop } : null,
    cropAspect: clip.cropAspect || "off",
    rotation: clip.rotation || 0,
    flipHorizontal: !!clip.flipHorizontal,
    flipVertical: !!clip.flipVertical,
    sizingMode: clip.sizingMode || "fit",
    transformOverride: !!clip.transformOverride,
    transformIntentTouched: !!clip.transformIntentTouched,
    markers: [...(clip.markers ?? [])],
    audio: savedAudio(clip.audioTimeline),
  };
}

export function sameEdits(a: SavedEdits | null, b: SavedEdits | null): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

function finite(value: unknown, fallback: number): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

/** Saved edits read back from the backend, or null when they aren't ones this Tuck wrote. */
export function readSavedEdits(value: JsonObject | null | undefined): SavedEdits | null {
  if (!value || typeof value !== "object" || value.version !== 1) return null;
  const edits = value as unknown as SavedEdits;
  if (edits.segments !== null && !Array.isArray(edits.segments)) return null;
  if (!Array.isArray(edits.markers)) return null;
  if (edits.audio !== null && (typeof edits.audio !== "object" || !Array.isArray(edits.audio.tracks))) return null;
  return edits;
}

/**
 * Puts saved edits on a video. Its source waveforms stay as they are, extra source tracks keep
 * their order, and `tracks` are the added tracks whose files were opened again.
 */
export function applySavedEdits(clip: EditorClip, edits: SavedEdits, tracks: readonly AudioTrack[]): void {
  clip.segments = edits.segments ? clone(edits.segments) : null;
  clip.activeSegment = finite(edits.activeSegment, 0);
  clip.crop = edits.crop ? { ...edits.crop } : null;
  clip.cropAspect = edits.cropAspect || "off";
  clip.rotation = finite(edits.rotation, 0);
  clip.flipHorizontal = !!edits.flipHorizontal;
  clip.flipVertical = !!edits.flipVertical;
  clip.sizingMode = edits.sizingMode || "fit";
  clip.transformOverride = !!edits.transformOverride;
  clip.transformIntentTouched = !!edits.transformIntentTouched;
  clip.markers = edits.markers.filter((marker) => typeof marker === "number" && Number.isFinite(marker));
  const audio = edits.audio;
  if (audio) {
    const live = clip.audioTimeline;
    const extras: SourceAudioTrackState[] = (live?.sourceExtraTracks ?? []).map((track, index) => {
      const saved = audio.extraTracks[index];
      return saved
        ? { ...track, muted: !!saved.muted, gainDb: finite(saved.gainDb, 0), ...(saved.muteRanges ? { muteRanges: clone(saved.muteRanges) } : {}) }
        : track;
    });
    clip.audioTimeline = {
      enabled: audio.enabled !== false,
      sourceMuted: !!audio.sourceMuted,
      sourceGainDb: finite(audio.sourceGainDb, 0),
      sourceWaveformUrl: live?.sourceWaveformUrl ?? "",
      sourceWaveformToken: live?.sourceWaveformToken ?? "",
      sourceWaveformLoading: live?.sourceWaveformLoading ?? false,
      ...(audio.sourceMuteRanges ? { sourceMuteRanges: clone(audio.sourceMuteRanges) } : {}),
      ...(audio.mixTracks !== undefined ? { mixTracks: audio.mixTracks } : {}),
      ...(audio.evenLoudness !== undefined ? { evenLoudness: audio.evenLoudness } : {}),
      sourceExtraTracks: extras,
      tracks: tracks.map((track) => ({ ...track, clips: clone(track.clips) })),
    };
  }
  clip.planData = null;
}

export interface SavedEditsHost {
  // Settings' Remember each video's edits
  enabled: () => boolean;
  clip: (path: string) => EditorClip | undefined;
  load: (path: string) => Promise<JsonObject | null>;
  save: (path: string, edits: JsonObject | null) => Promise<void>;
  // the added tracks' files opened again; the names of ones that are gone
  openTracks: (tracks: readonly SavedTrack[]) => Promise<{ kept: AudioTrack[]; missing: string[] }>;
  // one undo step on the video, named after "Undo"
  record: (path: string, run: () => void, label: string) => void;
  restored: (path: string) => void;
  notify: (message: string) => void;
}

export interface SavedEditsApi {
  // after the video is read: brings back what it had, once a run
  restore: (path: string) => Promise<void>;
  // the video's edits changed, so they are kept, a moment later
  edited: (path: string) => void;
  // back to how the video opened, and nothing kept
  clear: (path: string) => void;
  canClear: (path: string) => boolean;
  renamed: (from: string, to: string) => void;
  // the video left the Library, so edits still waiting are written now
  forget: (path: string) => void;
}

const SAVE_DELAY_MS = 500;

export function createSavedEdits(host: SavedEditsHost): SavedEditsApi {
  // how each video looked once it was read, before anything was restored; edits equal to it
  // aren't kept
  const fresh = new Map<string, SavedEdits>();
  // a video added again is a new one and gets its edits back; one whose removal was undone is the
  // same one, with its edits still on it
  const seen = new WeakSet<EditorClip>();
  const pending = new Map<string, ReturnType<typeof setTimeout>>();

  function write(path: string): void {
    pending.delete(path);
    const clip = host.clip(path);
    const start = fresh.get(path);
    if (!clip || !start || !host.enabled()) return;
    const now = savedEditsOf(clip);
    void host.save(path, sameEdits(now, start) ? null : (now as unknown as JsonObject));
  }

  function edited(path: string): void {
    if (!fresh.has(path)) return;
    const waiting = pending.get(path);
    if (waiting !== undefined) clearTimeout(waiting);
    pending.set(path, setTimeout(() => write(path), SAVE_DELAY_MS));
  }

  async function restore(path: string): Promise<void> {
    const clip = host.clip(path);
    if (!clip || seen.has(clip)) return;
    seen.add(clip);
    fresh.set(path, savedEditsOf(clip));
    if (!host.enabled()) return;
    const edits = readSavedEdits(await host.load(path));
    if (!edits || host.clip(path) !== clip) return;
    const opened = await host.openTracks(edits.audio?.tracks ?? []);
    if (host.clip(path) !== clip) return;
    host.record(path, () => applySavedEdits(clip, edits, opened.kept), "restore edits");
    host.restored(path);
    if (opened.missing.length === 1) {
      host.notify(`${opened.missing[0]} isn't on the timeline anymore: its file was moved or deleted.`);
    } else if (opened.missing.length > 1) {
      host.notify(`${opened.missing.join(", ")} aren't on the timeline anymore: their files were moved or deleted.`);
    }
  }

  function clear(path: string): void {
    const clip = host.clip(path);
    const start = fresh.get(path);
    if (!clip || !start) return;
    host.record(path, () => applySavedEdits(clip, start, []), "clear saved edits");
    host.restored(path);
    void host.save(path, null);
  }

  function canClear(path: string): boolean {
    const clip = host.clip(path);
    const start = fresh.get(path);
    return !!clip && !!start && !sameEdits(savedEditsOf(clip), start);
  }

  function renamed(from: string, to: string): void {
    const start = fresh.get(from);
    if (start) {
      fresh.delete(from);
      fresh.set(to, start);
    }
    void host.save(from, null);
    edited(to);
  }

  function forget(path: string): void {
    const waiting = pending.get(path);
    if (waiting === undefined) return;
    clearTimeout(waiting);
    write(path);
  }

  return { restore, edited, clear, canClear, renamed, forget };
}
