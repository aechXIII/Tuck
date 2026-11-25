import { formatBytes, formatCodec } from "../editor/format.ts";
import type { ProbeData, SourceAudioStream } from "../editor/types.ts";

export interface VideoInfoRow {
  readonly label: string;
  readonly value: string;
}

const RANGES: Readonly<Record<string, string>> = { pc: "full range", jpeg: "full range", tv: "limited range", mpeg: "limited range" };
const SPACES: Readonly<Record<string, string>> = {
  bt709: "BT.709",
  bt2020nc: "BT.2020",
  bt2020c: "BT.2020",
  smpte170m: "BT.601",
  bt470bg: "BT.601",
};
const TRANSFERS: Readonly<Record<string, string>> = { smpte2084: "HDR (PQ)", "arib-std-b67": "HDR (HLG)" };

function number(value: unknown): number {
  const n = Number(value);
  return Number.isFinite(n) ? n : 0;
}

// 60 and 59.94 as people write them, never 60.000
function rate(fps: number): string {
  return `${Number(fps.toFixed(fps >= 100 ? 1 : 2))} fps`;
}

function frameRate(probe: ProbeData): string {
  const fps = number(probe.fps);
  const average = number(probe.average_fps);
  if (probe.variable_frame_rate && average > 0) return `Variable · about ${rate(average)}`;
  return fps > 0 ? rate(fps) : "";
}

function bitrate(kbps: number): string {
  if (kbps <= 0) return "";
  return kbps >= 1000 ? `${Number((kbps / 1000).toFixed(1))} Mbps` : `${Math.round(kbps)} kbps`;
}

function bitDepth(pixelFormat: string): string {
  if (!pixelFormat) return "";
  if (/1[02]le|1[02]be|p010|p012/.test(pixelFormat)) return pixelFormat.includes("12") ? "12-bit" : "10-bit";
  return "8-bit";
}

function color(probe: ProbeData): string {
  const transfer = TRANSFERS[String(probe.color_transfer ?? "")] ?? (probe.hdr ? "HDR" : "");
  return [
    bitDepth(String(probe.pixel_format ?? "")),
    transfer || RANGES[String(probe.color_range ?? "")] || "",
    SPACES[String(probe.color_space ?? "")] ?? "",
  ].filter(Boolean).join(" · ");
}

function channels(count: number): string {
  if (count === 1) return "mono";
  if (count === 2) return "stereo";
  if (count === 6) return "5.1";
  if (count === 8) return "7.1";
  return count > 0 ? `${count} channels` : "";
}

function sound(stream: SourceAudioStream): string {
  const rateHz = number(stream.sample_rate);
  return [
    stream.title?.trim() ?? "",
    formatCodec(stream.codec),
    channels(number(stream.channels)),
    rateHz > 0 ? `${Number((rateHz / 1000).toFixed(1))} kHz` : "",
  ].filter(Boolean).join(" · ");
}

/** What the video info panel lists for a probed video, as label and value rows. */
export function videoInfoRows(probe: ProbeData): VideoInfoRow[] {
  const rows: VideoInfoRow[] = [];
  const add = (label: string, value: string): void => {
    if (value) rows.push({ label, value });
  };
  const size = number(probe.width) && number(probe.height) ? `${number(probe.width)}x${number(probe.height)}` : "";
  add("Video", [formatCodec(String(probe.video_codec ?? "")), size].filter(Boolean).join(" · "));
  add("Frame rate", frameRate(probe));
  add("Bitrate", bitrate(number(probe.bitrate_kbps)));
  add("Color", color(probe));
  const streams = probe.audio_streams ?? [];
  if (streams.length === 1) add("Sound", sound(streams[0]!) || "1 track");
  else streams.forEach((stream, index) => add(`Sound ${index + 1}`, sound(stream) || "Track"));
  if (!streams.length) add("Sound", probe.has_audio === false ? "None" : "");
  add("File size", formatBytes(number(probe.file_size)));
  return rows;
}

export interface VideoInfoDeps {
  readonly panel: () => HTMLElement | null;
  /** the player bar's key, pressed while the panel shows */
  readonly button?: () => HTMLButtonElement | null;
  /** the selected video's name and probe, or null while nothing readable is selected */
  readonly current: () => { name: string; probe: ProbeData } | null;
}

export interface VideoInfoApi {
  readonly open: () => boolean;
  /** whether a readable video is selected, so there is something to show */
  readonly available: () => boolean;
  readonly toggle: () => void;
  readonly close: () => void;
  /** shows the selected video's details again, when the selection or its probe changed */
  readonly refresh: () => void;
}

export function installVideoInfo(deps: VideoInfoDeps): VideoInfoApi {
  let shown = false;

  function render(): void {
    const selected = deps.current();
    const button = deps.button?.();
    if (button) {
      button.disabled = !selected;
      button.setAttribute("aria-pressed", String(shown && !!selected));
    }
    const panel = deps.panel();
    if (!panel) return;
    const current = shown ? selected : null;
    panel.hidden = !current;
    if (!current) {
      panel.replaceChildren();
      return;
    }
    const doc = panel.ownerDocument;
    const title = doc.createElement("p");
    title.className = "video-info-name";
    title.textContent = current.name;
    const list = doc.createElement("dl");
    for (const row of videoInfoRows(current.probe)) {
      const label = doc.createElement("dt");
      label.textContent = row.label;
      const value = doc.createElement("dd");
      value.textContent = row.value;
      list.append(label, value);
    }
    panel.replaceChildren(title, list);
  }

  return {
    open: () => shown,
    available: () => deps.current() !== null,
    toggle() {
      shown = !shown;
      render();
    },
    close() {
      shown = false;
      render();
    },
    refresh: render,
  };
}
