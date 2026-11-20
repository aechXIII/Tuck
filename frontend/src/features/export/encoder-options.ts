export type Workflow = "compression" | "upscale";
export type SpeedId = "fast" | "balanced" | "best";
export type RateControlDisplay = "CRF" | "CQ" | "CBR" | "VBR";

const ENCODER_LABELS: Readonly<Record<string, string>> = {
  auto_compression: "Auto (best compression)",
  auto_fast: "Auto (fastest available)",
  auto: "Auto (fastest available)",
  libx264: "H.264 · Software",
  libx265: "H.265 · Software",
  h264_nvenc: "NVIDIA H.264 · Hardware",
  hevc_nvenc: "NVIDIA H.265 · Hardware",
  h264_amf: "AMD H.264 · Hardware",
  hevc_amf: "AMD H.265 · Hardware",
  h264_vaapi: "VAAPI H.264 · Hardware",
  hevc_vaapi: "VAAPI H.265 · Hardware",
  av1_nvenc: "NVIDIA AV1 · Hardware",
  av1_amf: "AMD AV1 · Hardware",
};

const ALL_ENCODERS: readonly string[] = [
  "auto_compression",
  "auto_fast",
  "libx264",
  "libx265",
  "h264_nvenc",
  "hevc_nvenc",
  "av1_nvenc",
  "h264_amf",
  "hevc_amf",
  "av1_amf",
  "h264_vaapi",
  "hevc_vaapi",
];

export function encoderLabel(id: string): string {
  return ENCODER_LABELS[id] ?? id;
}

export function isAutoEncoder(encoder: string): boolean {
  return encoder === "auto" || encoder === "auto_compression" || encoder === "auto_fast";
}

export function isCpuEncoder(encoder: string): boolean {
  return encoder === "libx264" || encoder === "libx265" || isAutoEncoder(encoder);
}

export function isSoftwareEncoder(encoder: string): boolean {
  return encoder === "libx264" || encoder === "libx265";
}

export function encoderSupportedOnPlatform(encoder: string, platform: "windows" | "linux"): boolean {
  if (["h264_vaapi", "hevc_vaapi"].includes(encoder)) return platform === "linux";
  if (["h264_amf", "hevc_amf"].includes(encoder)) return platform === "windows";
  // the Linux FFmpeg is built without AV1 encoders
  if (encoder.startsWith("av1_")) return platform === "windows";
  // keep unknown backend names in diagnostics; the selection list has its own allowlist
  return true;
}

export function encoderIds(
  available: readonly string[],
  current: string,
  includeHardwareEncoders = true,
  platform?: "windows" | "linux",
): string[] {
  const avail = available.length ? available : platform === "linux" ? ["libx264", "libx265"] : ALL_ENCODERS.slice(2);
  return ALL_ENCODERS.filter((id) => {
    if (platform && !encoderSupportedOnPlatform(id, platform)) return false;
    if (!includeHardwareEncoders && !isSoftwareEncoder(id)) return false;
    return (
      id === "auto_compression" ||
      id === "auto_fast" ||
      avail.indexOf(id) >= 0 ||
      id === current
    );
  });
}

export function encoderUnavailable(available: readonly string[], id: string, platform?: "windows" | "linux"): boolean {
  if (id.endsWith("_vaapi") || (platform === "linux" && !isAutoEncoder(id) && !isSoftwareEncoder(id))) return !available.includes(id);
  return !isAutoEncoder(id) && available.length > 0 && available.indexOf(id) < 0;
}

export function tunesForEncoder(encoder: string): string[] {
  return encoder === "libx265"
    ? ["none", "psnr", "ssim", "grain", "zerolatency", "fastdecode", "animation"]
    : ["none", "film", "animation", "grain", "stillimage", "fastdecode", "zerolatency"];
}

export function nativePresets(encoder: string): string[] {
  if (isCpuEncoder(encoder))
    return [
      "ultrafast",
      "superfast",
      "veryfast",
      "faster",
      "fast",
      "medium",
      "slow",
      "slower",
      "veryslow",
    ];
  if (encoder.indexOf("nvenc") >= 0) return ["p1", "p2", "p3", "p4", "p5", "p6", "p7"];
  return ["speed", "balanced", "quality"];
}

export function nativePresetForSpeed(speed: string, encoder: string): string {
  if (isCpuEncoder(encoder)) {
    const map: Record<string, string> = { fast: "veryfast", balanced: "medium", best: "slow" };
    return map[speed] ?? "medium";
  }
  if (encoder.indexOf("nvenc") >= 0) {
    const map: Record<string, string> = { fast: "p2", balanced: "p5", best: "p7" };
    return map[speed] ?? "p5";
  }
  const map: Record<string, string> = { fast: "speed", balanced: "balanced", best: "quality" };
  return map[speed] ?? "balanced";
}

export function speedForNativePreset(preset: string): SpeedId {
  if (["ultrafast", "superfast", "veryfast", "faster", "p1", "p2", "p3", "speed"].indexOf(preset) >= 0)
    return "fast";
  if (["slow", "slower", "veryslow", "p6", "p7", "quality"].indexOf(preset) >= 0) return "best";
  return "balanced";
}

export function rateControlOptions(workflow: Workflow, encoder: string): RateControlDisplay[] {
  return workflow === "upscale"
    ? isCpuEncoder(encoder)
      ? ["CRF", "CBR"]
      : ["CQ", "CBR", "VBR"]
    : isCpuEncoder(encoder)
      ? ["CBR"]
      : ["CBR", "VBR"];
}

export function defaultRateControl(workflow: Workflow, encoder: string): RateControlDisplay {
  return workflow === "upscale"
    ? isCpuEncoder(encoder)
      ? "CRF"
      : "CQ"
    : isCpuEncoder(encoder)
      ? "CBR"
      : "VBR";
}

export function twoPassEligible(workflow: Workflow, encoder: string): boolean {
  return (
    workflow === "compression" &&
    (encoder === "libx264" || encoder === "libx265" || encoder === "auto_compression")
  );
}

export function encoderDisplaySummary(encoders: readonly string[]): string {
  const labels: string[] = [];
  if (encoders.some((x) => x.indexOf("nvenc") >= 0)) labels.push("NVIDIA");
  if (encoders.some((x) => x.indexOf("amf") >= 0)) labels.push("AMD");
  if (encoders.some((x) => x.indexOf("qsv") >= 0)) labels.push("Intel");
  if (encoders.some((x) => x.endsWith("_vaapi"))) labels.push("VAAPI");
  if (encoders.some((x) => x.indexOf("libx") === 0)) labels.push("CPU");
  return labels.join(" · ") || "None detected";
}

export type EncoderCodec = "H.264" | "H.265" | "AV1";
export type EncoderPlace = "CPU" | "GPU";
export type EncoderChip = "codec" | "place";

// the codec chip steps through these in order, skipping any this device can't encode
const CODECS: readonly EncoderCodec[] = ["H.264", "H.265", "AV1"];
const CPU_FOR_CODEC: Readonly<Record<EncoderCodec, string | undefined>> = {
  "H.264": "libx264",
  "H.265": "libx265",
  AV1: undefined,
};
// one GPU maker's encoders, in CODECS order
const GPU_FAMILIES: readonly (readonly string[])[] = [
  ["h264_nvenc", "hevc_nvenc", "av1_nvenc"],
  ["h264_amf", "hevc_amf", "av1_amf"],
  ["h264_vaapi", "hevc_vaapi"],
];

/** The encoder an Auto choice starts with, as the backend reports it; libx264 when it hasn't said. */
export function resolvedEncoder(encoder: string, autoEncoders: Readonly<Record<string, string>>): string {
  return isAutoEncoder(encoder) ? autoEncoders[encoder] || "libx264" : encoder;
}

export function encoderCodec(encoder: string): EncoderCodec {
  if (encoder.startsWith("av1_")) return "AV1";
  return encoder === "libx265" || encoder.startsWith("hevc_") ? "H.265" : "H.264";
}

export function encoderPlace(encoder: string): EncoderPlace {
  return isSoftwareEncoder(encoder) ? "CPU" : "GPU";
}

function encoderFor(codec: EncoderCodec, gpu: boolean, now: string, available: readonly string[]): string | null {
  if (!gpu) {
    const cpu = CPU_FOR_CODEC[codec];
    return cpu && available.includes(cpu) ? cpu : null;
  }
  const own = GPU_FAMILIES.filter(family => family.includes(now));
  const order = [...own, ...GPU_FAMILIES.filter(family => !own.includes(family))];
  const index = CODECS.indexOf(codec);
  return order.map(family => family[index]).find((id): id is string => !!id && available.includes(id)) ?? null;
}

/**
 * The encoder a chip switches to: the next codec this place can encode (H.264, H.265, then AV1),
 * or the same codec in the other place. A GPU keeps its maker when it has that codec. Null when
 * nothing available fits.
 */
export function chipEncoder(
  current: string,
  chip: EncoderChip,
  available: readonly string[],
  autoEncoders: Readonly<Record<string, string>>,
): string | null {
  const now = resolvedEncoder(current, autoEncoders);
  const codec = encoderCodec(now);
  const gpu = encoderPlace(now) === "GPU";
  if (chip === "place") return encoderFor(codec, !gpu, now, available);
  const start = CODECS.indexOf(codec);
  for (let step = 1; step < CODECS.length; step++) {
    const target = encoderFor(CODECS[(start + step) % CODECS.length]!, gpu, now, available);
    if (target) return target;
  }
  return null;
}

/** The backend's `auto_encoders`: which encoder each Auto choice starts with. */
export function autoEncoderChoices(value: unknown): Record<string, string> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  return Object.fromEntries(
    Object.entries(value).filter((entry): entry is [string, string] => typeof entry[1] === "string"),
  );
}
