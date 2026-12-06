"""Measure safe cut boundaries with bounded memory and cancellable local-media work."""

from __future__ import annotations

import hashlib
import io
import itertools
import json
import logging
import os
import subprocess
import tempfile
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from fractions import Fraction
from functools import cache
from pathlib import Path
from threading import Event

from ..media_libraries import load_media_libraries
from ..media_tools import find_ffprobe, media_tool_environment
from ..models.cutting import (
    AnalysisProgress,
    Chapter,
    CutAnalysis,
    CutIssue,
    MediaTime,
    PacketTiming,
    SourceIdentity,
    StreamDescriptor,
    TrackPackets,
)
from ..request_work import RequestWork
from .change_record import RECORD_PREFIX, change_signature
from .mp4_index import FINGERPRINT_PREFIX, index_fingerprint, index_timeline
from .timeline import (
    MAX_PACKETS,
    MediaTimeline,
    TimelineError,
    is_clean_entry,
    read_timeline,
    scan_timeline,
    sweep_keyframes,
)

MAX_METADATA_BYTES = 4 * 1024 * 1024
HASH_PIECE_BYTES = 2 * 1024 * 1024
HASH_THREADS = 4
# a jump this short is read for the signature as the demuxer makes it; a longer one (an MKV's
# Cues at the end, read as it opens) is checked once the signature gets that far
MAX_SKIP_BYTES = 64 * 1024 * 1024
# reads ahead of the signature kept to check, and the last pieces signed kept for reads again
MAX_AHEAD_BYTES = 64 * 1024 * 1024
KEPT_PIECES = 4
ProgressCallback = Callable[[AnalysisProgress], None]
# a scan's timeline (None for a video it can't cut), what it couldn't confirm, and its issues
Scanned = tuple[MediaTimeline | None, tuple[CutIssue, ...], tuple[CutIssue, ...]]
logger = logging.getLogger(__name__)


class CutAnalysisError(ValueError):
    def __init__(self, code: str, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.code = code
        # technical text for the expandable error details, kept out of the message
        self.detail = detail


def check_request(work: RequestWork) -> None:
    """Stop preparing a cut once its desktop request ran out of time or was cancelled."""
    if work.expired:
        raise CutAnalysisError(
            "cut_timed_out",
            "Preparing the cut took too long. Read its keyframes again and retry.",
        )
    if work.is_set():
        raise CutAnalysisError("analysis_cancelled", "Cut preparation was cancelled.")


def check_cancel(
    cancel: Event,
    code: str = "analysis_cancelled",
    message: str = "Keyframe analysis was cancelled.",
) -> None:
    if isinstance(cancel, RequestWork):
        check_request(cancel)
    if cancel.is_set():
        raise CutAnalysisError(code, message)


@cache
def _reader_version() -> str:
    load_media_libraries()
    import av

    return "cut-prefix-1/pyav-" + av.__version__ + "/" + repr(sorted(av.library_versions.items()))


def analysis_version(ffprobe: str | None = None) -> str:
    binary = ffprobe or find_ffprobe()
    if not binary:
        raise CutAnalysisError("analysis_failed", "FFprobe is not available.")
    tool = Path(binary).stat()
    return f"{_reader_version()}/probe-{Path(binary).resolve()}-{tool.st_size}-{tool.st_mtime_ns}"


def source_identity(
    path: Path, cancel: Event, like: SourceIdentity | None = None
) -> SourceIdentity:
    """The video's size, time and signature, to tell whether it changed.

    An MP4 or MOV is signed by what a cut plan depends on (`index_fingerprint`), anything else
    by the file system's change record (`change_signature`), and a video on a drive without one
    is hashed whole. `like`, an identity from before, is made again the same way, so two
    signatures are always made alike before they're compared.
    """
    resolved = _video_file(path)
    if like is None or like.signature.startswith(FINGERPRINT_PREFIX):
        identity = _index_identity(resolved, cancel)
        if identity is not None:
            return identity
    if like is None or like.signature.startswith(RECORD_PREFIX):
        identity = _record_identity(resolved)
        if identity is not None:
            return identity
        if like is not None:
            # it had a record before: it was just written, or is being written now
            raise CutAnalysisError("source_changed", "The video changed. Read its keyframes again.")
    before = resolved.stat()
    # the signature hashes the list of piece hashes: the file is still read once, front to
    # back, but its pieces are hashed on several threads
    digest = hashlib.sha256()
    pending: deque[Future[bytes]] = deque()
    with (
        resolved.open("rb", buffering=0) as source,
        ThreadPoolExecutor(HASH_THREADS, thread_name_prefix="tuck-cut-hash") as pool,
    ):
        while True:
            check_cancel(cancel)
            piece = bytearray(HASH_PIECE_BYTES)
            size = _fill(source, piece)
            if not size:
                break
            pending.append(pool.submit(_piece_digest, memoryview(piece)[:size]))
            # a few pieces in flight keep the threads busy without holding the file in memory
            while len(pending) > HASH_THREADS * 2:
                digest.update(pending.popleft().result())
        while pending:
            digest.update(pending.popleft().result())
    check_cancel(cancel)
    after = resolved.stat()
    if (before.st_size, before.st_mtime_ns, before.st_ino) != (
        after.st_size,
        after.st_mtime_ns,
        after.st_ino,
    ):
        raise CutAnalysisError("source_changed", "The video changed. Read its keyframes again.")
    return SourceIdentity(str(resolved), after.st_size, after.st_mtime_ns, digest.hexdigest())


def _fill(source: io.FileIO, piece: bytearray) -> int:
    # pieces must not depend on how the system splits reads, or the same bytes hash differently
    view = memoryview(piece)
    filled = 0
    while filled < len(piece) and (count := source.readinto(view[filled:])):
        filled += count
    return filled


def _piece_digest(piece: memoryview) -> bytes:
    return hashlib.sha256(piece).digest()


def _video_file(path: Path) -> Path:
    resolved = path.resolve(strict=True)
    if not resolved.is_file():
        raise ValueError("Choose a video file")
    return resolved


class _Ahead:
    """Bytes the demuxer read ahead of the signature, compared once the signature gets there."""

    def __init__(self, start: int, data: memoryview) -> None:
        self.start = start
        self.end = start + len(data)
        self.expected = hashlib.sha256(data).digest()
        self.signed = hashlib.sha256()


class SigningReader:
    """The video as a file for the demuxer, signed byte by byte as the demuxer reads it.

    The signature is the one `source_identity` makes, but from the very bytes the scan reads,
    so the file is read once instead of twice and the keyframes always belong to the bytes
    signed. Bytes the demuxer skips are read here; bytes it reads again or ahead of the
    signature are compared with the signed ones, and a difference means the file changed.
    """

    def __init__(self, path: Path, cancel: Event) -> None:
        self._path = path
        self._cancel = cancel
        with ExitStack() as resources:
            self._before = path.stat()
            self._file = resources.enter_context(path.open("rb", buffering=0))
            self._side = resources.enter_context(path.open("rb", buffering=0))
            self._pool = resources.enter_context(
                ThreadPoolExecutor(HASH_THREADS, thread_name_prefix="tuck-cut-hash")
            )
            self._resources = resources.pop_all()
        self._digest = hashlib.sha256()
        self._pending: deque[Future[bytes]] = deque()
        self._kept: deque[tuple[int, bytearray]] = deque(maxlen=KEPT_PIECES)
        self._piece = bytearray(HASH_PIECE_BYTES)
        self._pos = 0
        # everything before this is signed
        self._signed = 0
        self._ahead: list[_Ahead] = []
        self._ahead_bytes = 0
        self._changed = False

    def __enter__(self) -> SigningReader:
        return self

    def __exit__(self, *_: object) -> None:
        for pending in self._pending:
            pending.cancel()
        self._resources.close()

    def read(self, size: int = -1, /) -> bytes:
        start = self._pos
        data = self._file.read(size)
        self._pos += len(data)
        if data:
            self._take(start, memoryview(data))
        return data

    def seek(self, offset: int, whence: int = os.SEEK_SET, /) -> int:
        self._pos = self._file.seek(offset, whence)
        return self._pos

    def tell(self) -> int:
        return self._pos

    def finish(self) -> SourceIdentity:
        """Sign what the demuxer didn't read and return the video's identity."""
        self._sign_to(None)
        if self._signed % HASH_PIECE_BYTES:
            piece = memoryview(self._piece)[: self._signed % HASH_PIECE_BYTES]
            self._pending.append(self._pool.submit(_piece_digest, piece))
        while self._pending:
            self._digest.update(self._pending.popleft().result())
        check_cancel(self._cancel)
        after = self._path.stat()
        before = self._before
        # a read ahead past the end means the file got shorter after the demuxer read it
        if (
            self._changed
            or self._ahead
            or (before.st_size, before.st_mtime_ns, before.st_ino)
            != (after.st_size, after.st_mtime_ns, after.st_ino)
        ):
            raise CutAnalysisError("source_changed", "The video changed. Read its keyframes again.")
        return SourceIdentity(
            str(self._path), after.st_size, after.st_mtime_ns, self._digest.hexdigest()
        )

    def _take(self, start: int, data: memoryview) -> None:
        if start > self._signed + MAX_SKIP_BYTES:
            if self._ahead_bytes + len(data) <= MAX_AHEAD_BYTES:
                self._ahead.append(_Ahead(start, data))
                self._ahead_bytes += len(data)
            # past that, those bytes are covered as before: an edit that stays is caught when
            # the export signs the file again
            return
        if start > self._signed:
            self._sign_to(start)
            if self._signed < start:
                self._changed = True
                return
        end = start + len(data)
        if start < self._signed:
            self._compare(start, data[: min(end, self._signed) - start])
        if end > self._signed:
            self._sign(data[self._signed - start :])

    def _sign_to(self, end: int | None) -> None:
        """Sign the bytes from where the signature is up to `end`, or to the end of the file."""
        self._side.seek(self._signed)
        while end is None or self._signed < end:
            check_cancel(self._cancel)
            want = HASH_PIECE_BYTES if end is None else min(HASH_PIECE_BYTES, end - self._signed)
            chunk = self._side.read(want)
            if not chunk:
                break
            self._sign(memoryview(chunk))

    def _sign(self, data: memoryview) -> None:
        start, end = self._signed, self._signed + len(data)
        for ahead in self._ahead:
            low, high = max(ahead.start, start), min(ahead.end, end)
            if low < high:
                ahead.signed.update(data[low - start : high - start])
        for ahead in [a for a in self._ahead if a.end <= end]:
            self._changed |= ahead.signed.digest() != ahead.expected
            self._ahead.remove(ahead)
            self._ahead_bytes -= ahead.end - ahead.start
        while data:
            at = self._signed % HASH_PIECE_BYTES
            take = min(len(data), HASH_PIECE_BYTES - at)
            self._piece[at : at + take] = data[:take]
            data = data[take:]
            self._signed += take
            if at + take == HASH_PIECE_BYTES:
                self._seal()

    def _seal(self) -> None:
        # pieces are hashed on several threads, as source_identity hashes them
        piece = self._piece
        self._pending.append(self._pool.submit(_piece_digest, memoryview(piece)))
        self._kept.append((self._signed // HASH_PIECE_BYTES - 1, piece))
        self._piece = bytearray(HASH_PIECE_BYTES)
        while len(self._pending) > HASH_THREADS * 2:
            self._digest.update(self._pending.popleft().result())

    def _compare(self, start: int, data: memoryview) -> None:
        """Compare bytes the demuxer read again with the ones signed."""
        current = self._signed // HASH_PIECE_BYTES
        pieces = dict(self._kept)
        while data and not self._changed:
            index, at = divmod(start, HASH_PIECE_BYTES)
            piece = self._piece if index == current else pieces.get(index)
            if piece is None:
                # too far back to compare; covered as before by the export's own check
                return
            take = min(len(data), HASH_PIECE_BYTES - at)
            self._changed = memoryview(piece)[at : at + take] != data[:take]
            data = data[take:]
            start += take


def read_inventory(
    path: Path, cancel: Event, ffprobe: str, *, limits: bool = True
) -> tuple[tuple[StreamDescriptor, ...], tuple[CutIssue, ...]]:
    """Read the stream inventory. Every format is read; nothing is refused here."""
    del limits
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(
            [
                ffprobe,
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-show_chapters",
                "-of",
                "json",
                str(path),
            ],
            # only the sidecar may read requests from its stdin pipe
            env=media_tool_environment(),
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=errors,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        deadline = time.monotonic() + 30
        try:
            while process.poll() is None:
                check_cancel(cancel)
                if (
                    max(os.fstat(output.fileno()).st_size, os.fstat(errors.fileno()).st_size)
                    > MAX_METADATA_BYTES
                ):
                    raise CutAnalysisError(
                        "analysis_failed", "The video has too much metadata to analyze."
                    )
                if time.monotonic() > deadline:
                    raise CutAnalysisError(
                        "analysis_failed", "Reading the video metadata timed out."
                    )
                try:
                    process.wait(timeout=0.1)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
        if process.returncode:
            raise CutAnalysisError("analysis_failed", "The video metadata could not be read.")
        output.seek(0)
        payload = output.read(MAX_METADATA_BYTES + 1)
        if len(payload) > MAX_METADATA_BYTES:
            raise CutAnalysisError("analysis_failed", "The video has too much metadata to analyze.")
    raw = json.loads(payload)
    if not isinstance(raw, dict) or not isinstance(raw.get("streams"), list):
        raise CutAnalysisError("analysis_failed", "The video metadata is incomplete.")
    streams = []
    for stream in raw["streams"]:
        if not isinstance(stream, dict) or type(stream.get("index")) is not int:
            raise CutAnalysisError("analysis_failed", "The video stream metadata is incomplete.")
        tags = stream.get("tags", {})
        dispositions = stream.get("disposition", {})
        properties = {str(k): str(v) for k, v in stream.items() if isinstance(v, (str, int))}
        side_data = stream.get("side_data_list", [])
        if isinstance(side_data, list) and side_data:
            properties["side_data"] = json.dumps(side_data, sort_keys=True)
            for entry in side_data:
                if isinstance(entry, dict) and "rotation" in entry:
                    properties["rotation"] = str(entry["rotation"])
        streams.append(
            StreamDescriptor(
                stream["index"],
                str(stream.get("codec_type", "unknown")),
                str(stream.get("codec_name", "unknown")),
                tuple(sorted(properties.items())),
                tuple(sorted((str(k), str(v)) for k, v in tags.items()))
                if isinstance(tags, dict)
                else (),
                tuple(sorted(str(k) for k, v in dispositions.items() if v == 1))
                if isinstance(dispositions, dict)
                else (),
            )
        )
    return tuple(streams), ()


def has_idr(payload: bytes, length_size: int) -> bool:
    return is_clean_entry("h264", payload, length_size) is True


def _unverified_notes(path: str, timeline: MediaTimeline) -> tuple[CutIssue, ...]:
    """What Tuck cannot confirm about this file. The cut still works and says so."""
    video = timeline.video
    notes = []
    if video.unverified_keyframes:
        notes.append(
            CutIssue(
                "unverified_start",
                "Cut starts use keyframes that could not be confirmed as clean starting points.",
            )
        )
    if (
        video.declared_video_duration is not None
        and video.declared_video_duration - video.end > video.nominal_step
    ):
        notes.append(
            CutIssue(
                "unverified_end", "The file seems incomplete: it ends before its stated length."
            )
        )
    for other in timeline.others:
        if other.kind != "audio" or not other.packets:
            continue
        packets = other.packets
        span = packets[-1].start + packets[-1].duration - packets[0].start
        longest = max(p.duration for p in packets)
        # a container edit list can shift audio without changing packet timestamps
        shifted = other.declared_duration is not None and abs(other.declared_duration - span) > max(
            longest, Fraction(1, 10)
        )
        durations = sorted(p.duration for p in packets)
        typical = durations[len(durations) // 2]
        # one packet stretched over a pause is a gap in disguise
        stretched = longest > 2 * typical
        # Matroska keeps times in whole milliseconds, so AAC packets of 23.2 ms land up to one
        # tick away from where the last one ended; that is rounding, not a gap
        slack = other.tick or Fraction(0)
        if (
            shifted
            or stretched
            or any(
                abs(later.start - (earlier.start + earlier.duration)) > slack
                for earlier, later in itertools.pairwise(packets)
                if earlier.duration
            )
        ):
            notes.append(
                CutIssue(
                    "unverified_audio",
                    "The audio has gaps or overlaps, so sync at the cuts is not checked.",
                    "include_audio",
                )
            )
            break
    return tuple(notes)


def analyze_source(
    path: Path,
    cancel: Event,
    on_progress: ProgressCallback,
    identity: SourceIdentity | None = None,
    *,
    ffprobe: str | None = None,
    max_packets: int = MAX_PACKETS,
) -> CutAnalysis:
    """Read the keyframes and packet timing of `path`.

    `identity`, when given, is what the video must still be. An MP4 or MOV is signed by its
    index before the scan and again after it, and any other video by the file system's change
    record, which moves on every write, so an edit made during the scan and undone later still
    shows. A video on a drive without that record is signed by the scan itself
    (`SigningReader`), so its keyframes always belong to the bytes signed: hashing it before
    and after left such an edit paired with the wrong bytes.
    """
    check_cancel(cancel)
    binary = ffprobe or find_ffprobe()
    if not binary:
        raise CutAnalysisError("analysis_failed", "FFprobe is not available.")
    version = analysis_version(binary)
    resolved = _video_file(path)
    with ThreadPoolExecutor(1, thread_name_prefix="tuck-cut-inventory") as pool:
        # ffprobe runs as its own process, so the track list is read while the packets are
        inventory = pool.submit(read_inventory, resolved, cancel, binary)
        try:
            if identity is None:
                expected = quick_identity(resolved, cancel)
            elif is_hashed(identity):
                expected = None
            else:
                expected = identity
            if expected is None:
                scanned, signed = _signed_scan(resolved, cancel, on_progress, max_packets)
                if identity is not None and signed != identity:
                    raise CutAnalysisError(
                        "source_changed", "The video changed. Read its keyframes again."
                    )
                identity = signed
            else:
                identity = expected
                scanned = _scan(identity.path, cancel, on_progress, max_packets)
                if source_identity(resolved, cancel, identity) != identity:
                    raise CutAnalysisError(
                        "source_changed", "The video changed. Read its keyframes again."
                    )
        except Exception:
            # a file ffprobe cannot describe reports that, as it did before the scan ran alongside
            inventory.result()
            raise
        streams, issues = inventory.result()
    zero = MediaTime(0)
    if issues:
        return CutAnalysis(identity, streams, zero, zero, zero, (), (), (), zero, issues, version)
    timeline, unverified, issues = scanned
    return _analysis(identity, streams, version, timeline, unverified, issues, on_progress)


def quick_identity(path: Path, cancel: Event) -> SourceIdentity | None:
    """The identity of a video signed without reading all of it: an MP4 or MOV by its index,
    anything else by the file system's change record. None for a video the scan signs."""
    resolved = _video_file(path)
    return _index_identity(resolved, cancel) or _record_identity(resolved)


def is_hashed(identity: SourceIdentity) -> bool:
    """Whether the identity was made by hashing every byte of the video."""
    return not identity.signature.startswith((FINGERPRINT_PREFIX, RECORD_PREFIX))


def _record_identity(resolved: Path) -> SourceIdentity | None:
    signature = change_signature(resolved)
    if signature is None:
        return None
    stat = resolved.stat()
    return SourceIdentity(str(resolved), stat.st_size, stat.st_mtime_ns, signature)


def _index_identity(resolved: Path, cancel: Event) -> SourceIdentity | None:
    before = resolved.stat()
    signature = index_fingerprint(resolved, cancel, check_cancel)
    if signature is None:
        return None
    after = resolved.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise CutAnalysisError("source_changed", "The video changed. Read its keyframes again.")
    return SourceIdentity(str(resolved), after.st_size, after.st_mtime_ns, signature)


def _signed_scan(
    path: Path, cancel: Event, on_progress: ProgressCallback, max_packets: int
) -> tuple[Scanned, SourceIdentity]:
    with SigningReader(path, cancel) as reader:

        def read(
            source: str,
            cancel: Event,
            progress: Callable[[tuple[Fraction, ...], Fraction], None],
            *,
            max_packets: int,
            check_cancel: Callable[[Event], None],
        ) -> MediaTimeline:
            # an MP4 that can't be signed by its index may still be read from it; its bytes are
            # then signed after the scan, as before
            timeline = index_timeline(
                source, cancel, progress, max_packets=max_packets, check_cancel=check_cancel
            )
            if timeline is not None:
                return timeline
            return scan_timeline(
                source,
                cancel,
                progress,
                max_packets=max_packets,
                check_cancel=check_cancel,
                source=reader,
            )

        scanned = _scan(str(path), cancel, on_progress, max_packets, read)
        return scanned, reader.finish()


def _scan(
    path: str,
    cancel: Event,
    on_progress: ProgressCallback,
    max_packets: int,
    read: Callable[..., MediaTimeline] = read_timeline,
) -> Scanned:
    load_media_libraries()
    import av
    from av.error import FFmpegError

    on_progress(AnalysisProgress(None, MediaTime(0)))
    timeline: MediaTimeline | None = None
    unverified: tuple[CutIssue, ...] = ()
    issues: tuple[CutIssue, ...] = ()
    with av.open(path) as probe:
        declared = Fraction(probe.duration or 0, av.time_base)
    progress = _progress_reporter(on_progress, declared)
    try:
        timeline = read(path, cancel, progress, max_packets=max_packets, check_cancel=check_cancel)
        unverified = _unverified_notes(path, timeline)
    except TimelineError as exc:
        if exc.code not in {"unsupported_codec", "unsupported_stream"}:
            raise CutAnalysisError(exc.code, str(exc)) from exc
        issues = (CutIssue(exc.code, str(exc)),)
    except FFmpegError as exc:
        raise CutAnalysisError("analysis_failed", "The video packets could not be read.") from exc
    return timeline, unverified, issues


def _progress_reporter(
    on_progress: ProgressCallback, declared: Fraction
) -> Callable[[tuple[Fraction, ...], Fraction], None]:
    shown: list[MediaTime] = []

    def report(keys: tuple[Fraction, ...], reached: Fraction) -> None:
        # each report extends the last one, so only the new keyframes need converting
        shown.extend(MediaTime.from_seconds(k) for k in keys[len(shown) :])
        fraction = min(0.99, float(reached / declared)) if declared > 0 else None
        on_progress(AnalysisProgress(fraction, MediaTime.from_seconds(reached), tuple(shown)))

    return report


def preview_keyframes(
    path: Path,
    stopped: Callable[[], bool],
    on_progress: ProgressCallback,
    release: Callable[[], None],
) -> None:
    """Show keyframes from the container's flags while the checked analysis runs.

    Display only: it reports no progress, and a file it cannot read is left for the checked
    scan to report. The checked analysis waits for `release`, which comes at once unless an
    MKV's keyframes are being walked first.
    """
    load_media_libraries()
    from av.error import FFmpegError

    try:
        sweep_keyframes(str(path), stopped, _progress_reporter(on_progress, Fraction(0)), release)
    except (FFmpegError, OSError) as exc:
        logger.debug("Keyframe preview stopped for %s: %s", path, exc)


def _analysis(
    identity: SourceIdentity,
    streams: tuple[StreamDescriptor, ...],
    version: str,
    timeline: MediaTimeline | None,
    unverified: tuple[CutIssue, ...],
    issues: tuple[CutIssue, ...],
    on_progress: ProgressCallback,
) -> CutAnalysis:
    zero = MediaTime(0)
    if timeline is None or issues:
        video = timeline.video if timeline else None
        return CutAnalysis(
            identity,
            streams,
            MediaTime.from_seconds(video.origin) if video else zero,
            MediaTime.from_seconds(video.nominal_step) if video else zero,
            MediaTime.from_seconds(video.end) if video else zero,
            tuple(MediaTime.from_seconds(k) for k in video.keyframes) if video else (),
            tuple(MediaTime.from_seconds(e) for e in video.safe_ends) if video else (),
            (),
            zero,
            issues,
            version,
        )
    video = timeline.video
    tracks = tuple(
        TrackPackets(
            other.index,
            other.kind,
            other.codec,
            tuple(
                PacketTiming(
                    MediaTime.from_seconds(p.start),
                    MediaTime.from_seconds(p.duration),
                    p.skip_samples,
                    p.discard_samples,
                )
                for p in other.packets
            ),
        )
        for other in timeline.others
    )
    # the first audio track's timings are shared rather than converted a second time
    audio = next((t.packets for t in tracks if t.kind == "audio"), ())
    result = CutAnalysis(
        identity,
        streams,
        MediaTime.from_seconds(video.origin),
        MediaTime.from_seconds(video.nominal_step),
        MediaTime.from_seconds(video.end),
        tuple(MediaTime.from_seconds(k) for k in video.keyframes),
        tuple(MediaTime.from_seconds(e) for e in video.safe_ends),
        tuple(PacketTiming(p.start, p.duration, p.skip_samples) for p in audio),
        MediaTime.from_seconds(video.decode_delay),
        (),
        version,
        frames=video.frames,
        tracks=tracks,
        chapters=tuple(
            Chapter(MediaTime.from_seconds(start), MediaTime.from_seconds(end), title)
            for start, end, title in timeline.chapters
        ),
        format_name=timeline.format_name,
        video_index=video.index,
        reorder_frames=video.reorder_frames,
        unverified=unverified,
        open_keyframes=tuple(MediaTime.from_seconds(k) for k in video.open_keyframes),
    )
    on_progress(AnalysisProgress(1, result.duration, result.keyframes))
    return result
