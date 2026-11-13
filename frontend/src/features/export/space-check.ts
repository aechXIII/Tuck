import { isJsonObject } from "../../backend/tauri.ts";

/** A drive the backend found too small for the exports going to it. */
export interface LowSpace {
  readonly drive: string;
  readonly neededBytes: number;
  // what the exports should come to; neededBytes adds room for a Quality estimate that comes out low
  readonly likelyBytes: number;
  readonly freeBytes: number;
  // what exports already waiting for the drive still have to write
  readonly waitingBytes: number;
  readonly exports: number;
}

const MB = 1024 * 1024;
const GB = 1024 * MB;

function count(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

/** The sizes a LOW_SPACE refusal carries, or null when they are missing. */
export function lowSpaceOf(details: unknown): LowSpace | null {
  const space = isJsonObject(details) ? details.space : null;
  if (!isJsonObject(space)) return null;
  const needed = count(space.needed_bytes);
  const free = count(space.free_bytes);
  if (needed === null || free === null) return null;
  return {
    drive: typeof space.drive === "string" ? space.drive : "",
    neededBytes: needed,
    likelyBytes: Math.min(count(space.likely_bytes) ?? needed, needed),
    freeBytes: free,
    waitingBytes: count(space.waiting_bytes) ?? 0,
    exports: Math.max(1, Math.round(count(space.exports) ?? 1)),
  };
}

// "2.4 GB", or whole megabytes under a gigabyte
export function aboutSize(bytes: number): string {
  return bytes >= GB ? `${(bytes / GB).toFixed(1)} GB` : `${Math.round(bytes / MB)} MB`;
}

/** The question Tuck asks before an export that won't fit. */
export function lowSpaceQuestion(space: LowSpace): { title: string; body: string } {
  const drive = space.drive || "the drive";
  const Drive = space.drive || "The drive";
  const what = space.exports === 1 ? "This export needs" : `These ${space.exports} exports need`;
  const likely = aboutSize(space.likelyBytes);
  const most = aboutSize(space.neededBytes);
  // an estimate can come out low, so its question gives the size and the most it might be
  const need = likely === most ? `${what} about ${most}` : `${what} about ${likely}, maybe up to ${most}`;
  const body = space.waitingBytes > 0
    ? `${need}. ${Drive} has ${aboutSize(space.freeBytes)} free, and exports already waiting for it need about ${aboutSize(space.waitingBytes)}.`
    : `${need}, and ${drive} has ${aboutSize(space.freeBytes)} free.`;
  return { title: `Not enough space on ${drive}`, body };
}
