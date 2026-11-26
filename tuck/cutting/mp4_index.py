"""Read an MP4's timeline from its index, instead of every packet.

An MP4 or MOV keeps every sample's time, size, place and keyframe flag in its `moov` box, so the
whole timeline can be built from a few hundred KB however long the recording is. Only keyframes
are read, and only their first bytes, for the same clean-entry check a full scan makes.

FFmpeg has rules of its own on top of the tables (edit lists move every time, AAC priming marks
its first packet, the H.264 parser sets keyframe flags from the pictures). Rather than copy them,
the first and last packets of every track are read through FFmpeg and compared with what the
tables say; anything that differs, and any layout this reader doesn't know, gives way to the
full scan.
"""

from __future__ import annotations

import hashlib
import struct
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from fractions import Fraction
from functools import partial
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING, BinaryIO

from ..media_libraries import load_media_libraries
from .bitstream import nal_length_size
from .timeline import (
    MAX_PACKET_BYTES,
    MAX_PACKETS,
    KeyframeReport,
    MediaTimeline,
    RawPacket,
    TimelineError,
    VideoScan,
    main_video,
    media_timeline,
)

if TYPE_CHECKING:
    import av
    import numpy as np
    from av.container import InputContainer
    from av.stream import Stream

# boxes that only hold other boxes, on the way down to the sample tables
_PARENTS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts"}
# the moov of a long recording is a few MB; a larger one is left to the full scan
MAX_INDEX_BYTES = 256 * 1024 * 1024
# packets read through FFmpeg at each end of each track to check the tables against
CALIBRATION_PACKETS = 24
# NAL units read past in one keyframe before giving up on finding its picture
MAX_KEYFRAME_UNITS = 64


@dataclass(frozen=True)
class _Track:
    track_id: int
    # sample start times in decode order, before any edit list, in the track's timescale
    dts: np.ndarray
    # presentation offsets from ctts, zero when the box is missing
    offsets: np.ndarray
    durations: np.ndarray
    sizes: np.ndarray
    positions: np.ndarray
    # None when every sample is a sync sample
    sync: np.ndarray | None


def _boxes(data: bytes | memoryview, start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    position = start
    while position + 8 <= end:
        size, kind = struct.unpack_from(">I4s", data, position)
        head = 8
        if size == 1:
            if position + 16 > end:
                return
            size = struct.unpack_from(">Q", data, position + 8)[0]
            head = 16
        elif size == 0:
            size = end - position
        if size < head or position + size > end:
            return
        yield kind, position + head, position + size
        position += size


def _top_level(source: BinaryIO, size: int) -> list[tuple[bytes, int, int]]:
    found = []
    position = 0
    while position + 8 <= size:
        source.seek(position)
        head = source.read(16)
        if len(head) < 8:
            break
        length, kind = struct.unpack(">I4s", head[:8])
        header = 8
        if length == 1:
            length = struct.unpack(">Q", head[8:16])[0]
            header = 16
        elif length == 0:
            length = size - position
        if length < header:
            break
        found.append((kind, position + header, position + length))
        position += length
    return found


def _read_moov(source: BinaryIO, size: int) -> bytes | None:
    boxes = _top_level(source, size)
    kinds = [kind for kind, _, _ in boxes]
    # fragmented files keep their samples in moof boxes all through the file
    if kinds.count(b"moov") != 1 or b"moof" in kinds or b"mdat" not in kinds:
        return None
    _, start, end = next(box for box in boxes if box[0] == b"moov")
    if end - start > MAX_INDEX_BYTES or end > size:
        return None
    source.seek(start)
    data = source.read(end - start)
    return data if len(data) == end - start else None


def _full_box(data: bytes, start: int) -> tuple[int, int]:
    """Version and the position after the version and flags."""
    return data[start], start + 4


def _track(moov: bytes, start: int, end: int) -> _Track | None:
    load_media_libraries()
    import numpy as np

    tables: dict[bytes, tuple[int, int]] = {}
    track_id = None
    edits: list[tuple[int, int, int]] = []

    def walk(a: int, b: int) -> None:
        nonlocal track_id
        for kind, s, e in _boxes(moov, a, b):
            if kind in _PARENTS:
                walk(s, e)
            elif kind == b"tkhd":
                version, at = _full_box(moov, s)
                track_id = struct.unpack_from(">I", moov, at + (16 if version == 1 else 8))[0]
            elif kind == b"elst":
                version, at = _full_box(moov, s)
                count = struct.unpack_from(">I", moov, at)[0]
                at += 4
                for _ in range(count):
                    if version == 1:
                        duration, media_time, rate = struct.unpack_from(">QqI", moov, at)
                        at += 20
                    else:
                        duration, media_time, rate = struct.unpack_from(">IiI", moov, at)
                        at += 12
                    edits.append((duration, media_time, rate))
            else:
                tables[kind] = (s, e)

    try:
        walk(start, end)
    except struct.error:
        return None
    # one plain edit at normal speed is the layout recorders write; anything else (empty
    # edits, several edits, other rates) is left to the full scan
    if track_id is None or len(edits) > 1 or any(rate != 0x10000 for _, _, rate in edits):
        return None
    if any(media_time < 0 for _, media_time, _ in edits):
        return None
    if not {b"stts", b"stsz", b"stsc"} <= tables.keys() or not (
        b"stco" in tables or b"co64" in tables
    ):
        return None

    def entries(kind: bytes, columns: int, dtype: str = ">u4") -> np.ndarray:
        s, e = tables[kind]
        _, at = _full_box(moov, s)
        count = struct.unpack_from(">I", moov, at)[0]
        width = np.dtype(dtype).itemsize * columns
        if at + 4 + count * width > e:
            raise ValueError("table runs past its box")
        values = np.frombuffer(moov, dtype=dtype, count=count * columns, offset=at + 4)
        return values.reshape(count, columns).astype(np.int64)

    stts = entries(b"stts", 2)
    durations = np.repeat(stts[:, 1], stts[:, 0])
    count = len(durations)
    dts = np.concatenate(([0], np.cumsum(durations)[:-1])) if count else np.zeros(0, np.int64)
    if b"ctts" in tables:
        # FFmpeg reads composition offsets as signed whatever the box version says
        counts = entries(b"ctts", 2)[:, 0]
        values = entries(b"ctts", 2, ">i4")[:, 1]
        offsets = np.repeat(values, counts)
        if len(offsets) != count:
            return None
    else:
        offsets = np.zeros(count, np.int64)
    s, _ = tables[b"stsz"]
    _, at = _full_box(moov, s)
    uniform, size_count = struct.unpack_from(">II", moov, at)
    if size_count != count:
        return None
    sizes = (
        np.full(count, uniform, np.int64)
        if uniform
        else np.frombuffer(moov, dtype=">u4", count=count, offset=at + 8).astype(np.int64)
    )
    chunks = (
        entries(b"co64", 1, ">u8").ravel() if b"co64" in tables else entries(b"stco", 1).ravel()
    )
    stsc = entries(b"stsc", 3)
    positions = _sample_positions(chunks, stsc, sizes)
    if positions is None:
        return None
    sync = None
    if b"stss" in tables:
        # sync samples count from one
        sync = entries(b"stss", 1).ravel() - 1
        if len(sync) and (sync.min() < 0 or sync.max() >= count):
            return None
    return _Track(track_id, dts, offsets, durations, sizes, positions, sync)


def _sample_positions(chunks: np.ndarray, stsc: np.ndarray, sizes: np.ndarray) -> np.ndarray | None:
    """Where each sample starts, from the chunk offsets and how many samples each chunk holds."""
    load_media_libraries()
    import numpy as np

    if not len(stsc) or stsc[0, 0] != 1:
        return None
    firsts = stsc[:, 0] - 1
    ends = np.append(firsts[1:], len(chunks))
    if (ends <= firsts).any() or ends[-1] > len(chunks):
        return None
    per_chunk = np.repeat(stsc[:, 1], ends - firsts)
    if per_chunk.sum() != len(sizes):
        return None
    chunk_of = np.repeat(np.arange(len(chunks)), per_chunk)
    chunk_start = np.concatenate(([0], np.cumsum(per_chunk)[:-1]))
    within = np.cumsum(sizes) - sizes
    return chunks[chunk_of] + within - within[chunk_start[chunk_of]]


def _keyframe_units(source: BinaryIO, position: int, size: int, length_size: int | None) -> bytes:
    """A stand-in payload holding each NAL unit's first byte, read by jumping unit to unit.

    The clean-entry check only looks at each unit's type, so this is all it needs. Codecs
    without NAL units need nothing read.
    """
    if length_size is None:
        return b""
    units = bytearray()
    cursor = 0
    for _ in range(MAX_KEYFRAME_UNITS):
        if cursor + length_size + 1 > size:
            break
        source.seek(position + cursor)
        head = source.read(length_size + 1)
        if len(head) < length_size + 1:
            break
        length = int.from_bytes(head[:length_size], "big")
        if length <= 0 or cursor + length_size + length > size:
            break
        units += (1).to_bytes(length_size, "big") + head[length_size:]
        cursor += length_size + length
    return bytes(units)


@dataclass(frozen=True)
class _Expected:
    pts: int
    dts: int
    duration: int
    keyframe: bool


class _Calibration:
    """Real packets of one track, read through FFmpeg, against what its tables predict.

    The first packet seen gives the edit list's move. FFmpeg's skip and discard sample counts
    (AAC priming) are kept by sample number; only the first packets may carry any.
    """

    def __init__(self, stream: Stream, track: _Track) -> None:
        load_media_libraries()
        import numpy as np

        self.stream = stream
        self.track = track
        self.order = np.argsort(track.positions, kind="stable")
        self.starts = track.positions[self.order]
        self.keys = set(track.sync.tolist()) if track.sync is not None else None
        self.shift: int | None = None
        self.sides: dict[int, tuple[int, int]] = {}
        self.seen = 0
        self.last = -1

    def check(self, packet: av.Packet) -> bool:
        load_media_libraries()
        import numpy as np

        track = self.track
        if packet.pos is None or packet.pts is None or packet.dts is None:
            return False
        found_at = int(np.searchsorted(self.starts, packet.pos))
        if found_at >= len(self.starts) or self.starts[found_at] != packet.pos:
            return False
        index = int(self.order[found_at])
        if self.shift is None:
            # an edit list that starts past the first sample drops samples FFmpeg then won't deliver
            if index != 0:
                return False
            self.shift = packet.dts - int(track.dts[index])
        wanted = _Expected(
            int(track.dts[index] + track.offsets[index]) + self.shift,
            int(track.dts[index]) + self.shift,
            int(track.durations[index]),
            self.keys is None or index in self.keys,
        )
        found = _Expected(packet.pts, packet.dts, packet.duration or 0, packet.is_keyframe)
        if found != wanted or packet.size != track.sizes[index]:
            return False
        if self.stream.type == "audio":
            side = bytes(packet.get_sidedata("skip_samples"))
            skip = int.from_bytes(side[:4], "little") if len(side) >= 4 else 0
            discard = int.from_bytes(side[4:8], "little") if len(side) >= 8 else 0
            if skip or discard:
                if index >= CALIBRATION_PACKETS // 2:
                    return False
                self.sides[index] = (skip, discard)
        self.seen += 1
        self.last = max(self.last, index)
        return True

    @property
    def enough(self) -> bool:
        return self.seen >= min(CALIBRATION_PACKETS, len(self.track.dts))


def _calibrate_starts(container: InputContainer, checks: dict[int, _Calibration]) -> bool:
    """The first packets of every track, in one read from the start of the file.

    It has to be one read from the start: FFmpeg marks the AAC priming only on a first packet
    read without seeking.
    """
    read = 0
    for packet in container.demux():
        if not packet.size:
            continue
        check = checks.get(packet.stream.index)
        if check is None:
            return False
        if not check.enough and not check.check(packet):
            return False
        read += 1
        if all(check.enough for check in checks.values()):
            return True
        # a sparse track (a few subtitles) would take reading the whole file; leave it to the scan
        if read > CALIBRATION_PACKETS * 64:
            return False
    return all(check.enough for check in checks.values())


def _calibrate_end(container: InputContainer, check: _Calibration) -> bool:
    """The last packets of a track, from the keyframe a little before them."""
    load_media_libraries()
    import numpy as np

    track = check.track
    count = len(track.dts)
    if count <= CALIBRATION_PACKETS:
        return check.last == count - 1
    if check.shift is None:
        return False
    keys = track.sync if track.sync is not None else np.arange(count)
    before = np.searchsorted(keys, count - CALIBRATION_PACKETS, side="right") - 1
    target = int(keys[before]) if len(keys) and before >= 0 else 0
    container.seek(int(track.dts[target]) + check.shift, stream=check.stream, backward=True)
    seen = 0
    for packet in container.demux(check.stream):
        if not packet.size:
            continue
        if not check.check(packet):
            return False
        seen += 1
    # an edit list that ends before the last sample drops it too
    return seen > 0 and check.last == count - 1


def index_timeline(
    path: str,
    cancel: Event,
    on_frames: Callable[[tuple[Fraction, ...], Fraction], None] | None = None,
    *,
    max_packets: int = MAX_PACKETS,
    check_cancel: Callable[[Event], None] | None = None,
) -> MediaTimeline | None:
    """The timeline from an MP4's index, or None when the full scan must read it."""
    load_media_libraries()
    import av
    import numpy as np
    from av.error import FFmpegError

    source_path = Path(path)
    size = source_path.stat().st_size
    with source_path.open("rb") as source:
        moov = _read_moov(source, size)
        if moov is None:
            return None
        tracks: dict[int, _Track] = {}
        for kind, s, e in _boxes(moov, 0, len(moov)):
            if kind != b"trak":
                continue
            track = _track(moov, s, e)
            if track is None:
                return None
            tracks[track.track_id] = track
        try:
            with av.open(path) as container:
                if "mov" not in container.format.name.split(","):
                    return None
                video = main_video(container)
                if video is None:
                    return None
                codec = video.codec_context.codec.canonical_name
                length_size = nal_length_size(codec, video.codec_context.extradata)
                if codec in {"h264", "hevc"} and not length_size:
                    return None
                scan = VideoScan(codec, length_size)
                others: dict[int, list[RawPacket]] = {}
                streams: dict[int, tuple[Stream, Fraction]] = {}
                total = 0
                checks: dict[int, _Calibration] = {}
                for stream in container.streams:
                    track = tracks.get(stream.id)
                    if track is None or stream.time_base is None or not len(track.dts):
                        return None
                    checks[stream.index] = _Calibration(stream, track)
                if not _calibrate_starts(container, checks):
                    return None
                if not all(_calibrate_end(container, check) for check in checks.values()):
                    return None
                if check_cancel is not None:
                    check_cancel(cancel)
                for stream in container.streams:
                    check = checks[stream.index]
                    track = check.track
                    sides = check.sides
                    move = check.shift or 0
                    if stream.time_base is None:
                        return None
                    base = Fraction(stream.time_base)
                    kept = track.sizes > 0
                    if (track.sizes > MAX_PACKET_BYTES).any():
                        raise TimelineError(
                            "unsupported_stream",
                            "This video exceeds the current cut analysis limit.",
                        )
                    total += int(kept.sum())
                    if total > max_packets:
                        raise TimelineError(
                            "unsupported_stream",
                            "This video exceeds the current cut analysis limit.",
                        )
                    dts = track.dts + move
                    pts = dts + track.offsets
                    keyframe = np.zeros(len(dts), bool)
                    if track.sync is None:
                        keyframe[:] = True
                    else:
                        keyframe[track.sync] = True
                    if stream.index != video.index:
                        packets: list[RawPacket] = []
                        for index in np.flatnonzero(kept).tolist():
                            skip, discard = sides.get(index, (0, 0))
                            packets.append(
                                (
                                    int(pts[index]),
                                    int(track.durations[index]),
                                    skip,
                                    discard,
                                    bool(keyframe[index]),
                                )
                            )
                        others[stream.index] = packets
                        streams[stream.index] = (stream, base)
                        continue
                    report = KeyframeReport(on_frames, base) if on_frames is not None else None
                    # only H.264 and HEVC keyframes need their pictures looked at
                    units = length_size if codec in {"h264", "hevc"} else None
                    for index in np.flatnonzero(kept).tolist():
                        is_key = bool(keyframe[index])
                        scan.add_frame(
                            int(pts[index]),
                            int(dts[index]),
                            int(track.durations[index]),
                            base,
                            is_key,
                            partial(
                                _keyframe_units,
                                source,
                                int(track.positions[index]),
                                int(track.sizes[index]),
                                units,
                            ),
                        )
                        if report is not None:
                            report.add(int(pts[index]), is_key)
                    if report is not None:
                        report.send()
                return media_timeline(container, video, scan, others, streams)
        except FFmpegError:
            return None


# enough of each keyframe for the units a clean-entry check looks at
FINGERPRINT_KEYFRAME_BYTES = 4096
# signatures made this way say so, so one is never compared with a hash of every byte
FINGERPRINT_PREFIX = "mp4-index:"


def index_fingerprint(
    path: Path, cancel: Event, check_cancel: Callable[[Event], None]
) -> str | None:
    """A signature of everything a cut plan of this MP4 depends on, or None for other files.

    A plan depends on the index (every time, size and place), on the keyframes' first bytes
    (their clean-entry check) and on nothing else in the pictures, which a cut copies as they
    are. So the signature covers the file's size, every byte outside the media data, and the
    start of every keyframe: a few MB at most, where hashing the whole file read all of it.
    """
    size = path.stat().st_size
    digest = hashlib.sha256(size.to_bytes(8, "big"))
    with path.open("rb") as source:
        boxes = _top_level(source, size)
        kinds = [kind for kind, _, _ in boxes]
        if (
            not boxes
            or boxes[-1][2] != size
            or kinds.count(b"moov") != 1
            or b"moof" in kinds
            or b"mdat" not in kinds
            or any(not kind.isalnum() and kind != b"    " for kind in kinds)
        ):
            return None
        moov = b""
        for kind, start, end in boxes:
            check_cancel(cancel)
            # a box's place and length always count; its bytes do unless they are pictures
            digest.update(kind + start.to_bytes(8, "big") + end.to_bytes(8, "big"))
            if kind == b"mdat":
                continue
            if end - start > MAX_INDEX_BYTES:
                return None
            source.seek(start)
            data = source.read(end - start)
            if len(data) != end - start:
                return None
            digest.update(data)
            if kind == b"moov":
                moov = data
        for kind, start, end in _boxes(moov, 0, len(moov)):
            if kind != b"trak":
                continue
            track = _track(moov, start, end)
            if track is None:
                return None
            if track.sync is None:
                continue
            for index in track.sync.tolist():
                check_cancel(cancel)
                source.seek(int(track.positions[index]))
                digest.update(source.read(min(int(track.sizes[index]), FINGERPRINT_KEYFRAME_BYTES)))
    return FINGERPRINT_PREFIX + digest.hexdigest()
