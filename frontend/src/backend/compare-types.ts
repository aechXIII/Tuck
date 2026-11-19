import type { JsonObject, PlanRequest } from "./types.ts";

/** Compare's request: the export as it would be queued, and where in it the piece starts. */
export interface ComparePreviewRequest extends JsonObject {
  readonly plan: PlanRequest;
  /** seconds into the export */
  readonly at: number;
  /** names this piece, so its progress can be told from an earlier one's */
  readonly piece?: number;
  /** Motionade's second step: a ready chunk encoded with the export's real settings */
  readonly encoded?: boolean;
  readonly chunk?: number;
  readonly _request_id?: number;
}

/** A few seconds of the export, made with its real settings and served by the media server. */
export interface ComparePreviewPayload extends JsonObject {
  readonly url: string;
  /** where the piece starts in the export; near the end it starts early enough to run its length */
  readonly start: number;
  readonly seconds: number;
  readonly width: number;
  readonly height: number;
}

/** A stretch of Motionade's preview that is ready to play. */
export interface ComparePreviewChunk extends JsonObject {
  readonly index: number;
  readonly start: number;
  readonly seconds: number;
  readonly url: string;
}

/** How far Motionade's preview has come while it is made. */
export interface ComparePreviewProgress extends JsonObject {
  readonly piece: number;
  /** where the whole preview sits in the export, and how long each chunk of it is */
  readonly start: number;
  readonly seconds: number;
  readonly chunk_seconds: number;
  readonly made: number;
  readonly total: number;
  /** the made frame at the playhead, once it exists */
  readonly still_url: string | null;
  readonly chunks: readonly ComparePreviewChunk[];
  readonly rendering: boolean;
}

export interface ComparePreviewCancellation extends JsonObject {
  readonly cancelled: boolean;
}

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function count(value: unknown): boolean {
  return typeof value === "number" && Number.isFinite(value) && value >= 0;
}

export function isComparePreviewPayload(value: unknown): value is ComparePreviewPayload {
  return record(value)
    && typeof value.url === "string"
    && count(value.start) && count(value.seconds) && count(value.width) && count(value.height);
}

function isChunk(value: unknown): value is ComparePreviewChunk {
  return record(value)
    && count(value.index) && count(value.start) && count(value.seconds)
    && typeof value.url === "string";
}

export function isComparePreviewProgress(value: unknown): value is ComparePreviewProgress {
  return record(value)
    && count(value.piece) && count(value.start) && count(value.seconds) && count(value.chunk_seconds)
    && count(value.made) && count(value.total)
    && (value.still_url === null || typeof value.still_url === "string")
    && Array.isArray(value.chunks) && value.chunks.every(isChunk)
    && typeof value.rendering === "boolean";
}

export function isComparePreviewCancellation(value: unknown): value is ComparePreviewCancellation {
  return record(value) && typeof value.cancelled === "boolean";
}
