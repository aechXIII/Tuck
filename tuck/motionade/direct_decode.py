"""Source pictures decoded inside the worker process instead of read from an FFmpeg pipe.

The pipe costs a second process, a raw copy of every picture and a decoder that uses a few
threads. Decoding here hands the decoder's own picture memory to the SVP callback. Sources
qualify when the pipe would pass them through untouched (constant rate, 8-bit 4:2:0,
full-range BT.709, no rotation) or would only expand limited-range BT.709 to full range. That
expansion changes each sample by itself, so the same per-sample tables applied here give the
pipe's pictures exactly. Every picture's timestamp is checked against the packets that were
fed, so a decoder that drops, repeats or reorders a picture is caught at that picture and the
caller can continue from the pipe at the same index.

A selection that starts late in the file is decoded from the last clean keyframe before it.
The pipe decodes from the first picture and counts; here the earlier pictures are counted
from their packets instead.
"""

from __future__ import annotations

import heapq
import sys
from collections.abc import Callable, Generator, Iterator
from contextlib import closing
from dataclasses import dataclass
from fractions import Fraction
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeAlias

from ..media_libraries import load_media_libraries

if TYPE_CHECKING:
    import numpy as np

Planes: TypeAlias = "tuple[np.ndarray, np.ndarray, np.ndarray]"

HARDWARE_DECODERS = {"av1": "av1_cuvid", "hevc": "hevc_cuvid"}
INTEL_DECODERS = {"av1": "av1_qsv", "h264": "h264_qsv"}
_SOFTWARE_FORMATS = {"yuv420p", "yuvj420p"}
# packets held while looking for the keyframe before the selection; past this the decoder
# starts where it is, so a recording with few keyframes cannot fill memory
HELD_BYTES = 256 * 1024**2
_START_CODE = bytes((0, 0, 1))
# The pipe's scale=in_range=limited:out_range=full:in_color_matrix=bt709:out_color_matrix=bt709
# as per-sample tables. round() rounds halves away from zero, as that scale does at chroma 16.
LIMITED_TO_FULL = (
    "y=clip(round((val-16)*255/219),0,255):"
    "u=clip(round((val-128)*255/224)+128,0,255):"
    "v=clip(round((val-128)*255/224)+128,0,255)"
)


class DirectDecodeError(ValueError):
    """The in-process decoder cannot continue; the pipe can take over at this picture."""


@dataclass(frozen=True)
class DirectDecode:
    source: Path
    # first selected source picture and the number selected, like trim=start_frame:end_frame
    start: int
    frames: int
    hardware: bool
    threads: int
    # expand limited-range BT.709 to full range like the pipe; software decode only
    limited_range: bool = False

    @classmethod
    def from_payload(cls, raw: object) -> DirectDecode | None:
        if raw is None:
            return None
        if (
            not isinstance(raw, dict)
            or set(raw) != {"source", "start", "frames", "hardware", "threads", "limited_range"}
            or not isinstance(raw["source"], str)
            or type(raw["start"]) is not int
            or type(raw["frames"]) is not int
            or type(raw["hardware"]) is not bool
            or type(raw["threads"]) is not int
            or type(raw["limited_range"]) is not bool
            or raw["start"] < 0
            or raw["frames"] < 1
            or not 1 <= raw["threads"] <= 64
            or (raw["limited_range"] and raw["hardware"])
        ):
            raise ValueError("SVP received an invalid direct source decode")
        return cls(
            Path(raw["source"]),
            raw["start"],
            raw["frames"],
            raw["hardware"],
            raw["threads"],
            raw["limited_range"],
        )

    def to_payload(self) -> dict[str, object]:
        return {
            "source": str(self.source),
            "start": self.start,
            "frames": self.frames,
            "hardware": self.hardware,
            "threads": self.threads,
            "limited_range": self.limited_range,
        }


def packed_planes(data: bytes | np.ndarray, width: int, height: int) -> Planes:
    """The three planes of one packed yuv420p picture, without copying."""
    load_media_libraries()
    import numpy as np

    flat = np.frombuffer(data, np.uint8) if isinstance(data, bytes) else data
    luma, chroma = width * height, (width // 2) * (height // 2)
    return (
        flat[:luma].reshape(height, width),
        flat[luma : luma + chroma].reshape(height // 2, width // 2),
        flat[luma + chroma : luma + 2 * chroma].reshape(height // 2, width // 2),
    )


def _plane(plane: Any, rows: int, columns: int) -> np.ndarray:
    load_media_libraries()
    import numpy as np

    line = plane.line_size
    if plane.height != rows or line < columns:
        raise DirectDecodeError("The decoder returned an unexpected picture layout")
    # the array keeps the decoder's picture alive for as long as SVP may read it
    return np.frombuffer(plane, np.uint8).reshape(rows, line)[:, :columns]


def _views(frame: Any, width: int, height: int, hardware: bool) -> Planes:
    name = frame.format.name
    if (frame.width, frame.height) != (width, height):
        raise DirectDecodeError("The source picture size changed")
    planes = frame.planes
    luma = _plane(planes[0], height, width)
    if hardware:
        if name != "nv12":
            raise DirectDecodeError(f"The hardware decoder returned {name} pictures")
        both = _plane(planes[1], height // 2, width)
        return luma, both[:, 0::2], both[:, 1::2]
    if name not in _SOFTWARE_FORMATS:
        raise DirectDecodeError(f"The decoder returned {name} pictures")
    return (
        luma,
        _plane(planes[1], height // 2, width // 2),
        _plane(planes[2], height // 2, width // 2),
    )


class _RangeTable:
    """Limited to full range BT.709 in-process, picture for picture equal to the pipe's scale."""

    def __init__(self) -> None:
        self._graph: Any = None

    def __call__(self, frame: Any) -> Any:
        load_media_libraries()
        from av.error import FFmpegError
        from av.filter import Graph

        if frame.format.name != "yuv420p":
            raise DirectDecodeError(f"The decoder returned {frame.format.name} pictures")
        try:
            if self._graph is None:
                graph = Graph()
                buffer = graph.add_buffer(
                    width=frame.width,
                    height=frame.height,
                    format=frame.format,
                    time_base=frame.time_base or Fraction(1, 1000),
                )
                table = graph.add("lutyuv", LIMITED_TO_FULL)
                sink = graph.add("buffersink")
                buffer.link_to(table)
                table.link_to(sink)
                graph.configure()
                self._graph = graph
            self._graph.push(frame)
            return self._graph.pull()
        except (FFmpegError, RuntimeError, ValueError) as exc:
            raise DirectDecodeError(f"The range conversion stopped: {exc}") from exc


class PictureOrder:
    """Checks that a decoder returns each fed packet once, in rising timestamp order."""

    def __init__(self) -> None:
        self._waiting: list[int] = []
        self._newest: int | None = None

    def fed(self, pts: int) -> None:
        heapq.heappush(self._waiting, pts)

    def returned(self, pts: int | None) -> None:
        if (
            pts is None
            or not self._waiting
            or pts != self._waiting[0]
            or (self._newest is not None and pts <= self._newest)
        ):
            raise DirectDecodeError("The decoder did not return every source picture in order")
        heapq.heappop(self._waiting)
        self._newest = pts

    def finished(self) -> None:
        if self._waiting:
            raise DirectDecodeError("The decoder returned fewer pictures than the source holds")


def _nal_types(data: bytes, length_size: int | None, shift: int, mask: int) -> Iterator[int]:
    """NAL unit types of one packet, length-prefixed or with Annex B start codes."""
    if length_size is not None:
        offset = 0
        while offset + length_size < len(data):
            size = int.from_bytes(data[offset : offset + length_size], "big")
            offset += length_size
            if size <= 0 or offset + size > len(data):
                raise DirectDecodeError("The source has a damaged picture")
            yield (data[offset] >> shift) & mask
            offset += size
        return
    offset = data.find(_START_CODE)
    while offset >= 0 and offset + 3 < len(data):
        yield (data[offset + 3] >> shift) & mask
        offset = data.find(_START_CODE, offset + 3)


def starts_clean(codec: str, extradata: bytes | None, data: bytes) -> bool:
    """Whether decoding can begin at this keyframe packet and match a decode from the start.

    A container can flag pictures that still lean on earlier ones. H.264 and HEVC need an
    IDR picture here; an AV1 keyframe flag already means a shown key frame.
    """
    if codec == "av1":
        return True
    extra = extradata or b""
    if codec == "h264":
        length = (extra[4] & 3) + 1 if len(extra) >= 7 and extra[0] == 1 else None
        return 5 in _nal_types(data, length, 0, 0x1F)
    if codec == "hevc":
        boxed = len(extra) >= 23 and extra[0] == 1 and extra[:3] != _START_CODE
        length = (extra[21] & 3) + 1 if boxed else None
        return any(kind in (19, 20) for kind in _nal_types(data, length, 1, 0x3F))
    return False


def _decoded(
    spec: DirectDecode, hardware: bool, check_cancel: Callable[[], None] | None = None
) -> Generator[tuple[int, Any], None, None]:
    """Source pictures with their index in presentation order, timestamps verified.

    Pictures before the last clean keyframe at or before `spec.start` are counted from their
    packets and never decoded. The count is exact because every such group of pictures must
    hold one distinct timestamp per packet, all later than everything before it.
    """
    load_media_libraries()
    import av
    from av.codec.hwaccel import HWAccel
    from av.error import FFmpegError

    try:
        container = av.open(str(spec.source))
    except (FFmpegError, OSError) as exc:
        raise DirectDecodeError(f"The source could not be opened: {exc}") from exc
    with container:
        if len(container.streams.video) != 1:
            # FFmpeg chooses among several video streams by its own ranking
            raise DirectDecodeError("The source does not have exactly one video stream")
        video = container.streams.video[0]
        context: Any = video.codec_context
        codec = context.codec.canonical_name
        extradata = video.codec_context.extradata
        if hardware:
            intel = sys.platform == "linux"
            name = (INTEL_DECODERS if intel else HARDWARE_DECODERS).get(codec)
            if name is None:
                raise DirectDecodeError("No exact hardware decoder for this video format")
            try:
                if intel:
                    accelerator = HWAccel("qsv", allow_software_fallback=False)
                    context = av.CodecContext.create(name, "r", hwaccel=accelerator)
                else:
                    context = av.CodecContext.create(name, "r")
            except (FFmpegError, RuntimeError, ValueError) as exc:
                raise DirectDecodeError(f"The hardware decoder is unavailable: {exc}") from exc
            if extradata is not None:
                context.extradata = extradata
        else:
            context.thread_count = spec.threads
            context.thread_type = "AUTO"
        order = PictureOrder()
        index = 0  # presentation index of the next picture the decoder returns

        def pictures(packet: Any) -> Iterator[tuple[int, Any]]:
            nonlocal index
            if check_cancel is not None:
                check_cancel()
            if packet is not None:
                order.fed(packet.pts)
            for frame in context.decode(packet):
                order.returned(frame.pts)
                yield index, frame
                index += 1

        skipping = spec.start > 0 and codec in {"av1", "h264", "hevc"}
        held: list[Any] = []
        held_bytes = 0
        seen: set[int] = set()
        anchor: int | None = None
        highest: int | None = None
        count = 0  # packets read so far, one picture each
        try:
            for packet in container.demux(video):
                if skipping and check_cancel is not None:
                    check_cancel()
                if packet.dts is None and packet.size == 0:
                    break  # the demuxer's end marker
                pts = packet.pts
                if pts is None or packet.is_discard or packet.is_corrupt or packet.size == 0:
                    raise DirectDecodeError("The source has pictures without plain timestamps")
                if count == 0 and not packet.is_keyframe:
                    raise DirectDecodeError("The source does not begin with a keyframe")
                if not skipping:
                    count += 1
                    yield from pictures(packet)
                    continue
                if (
                    packet.is_keyframe
                    and count <= spec.start
                    and (highest is None or pts > highest)
                    and (codec == "av1" or starts_clean(codec, extradata, bytes(packet)))
                ):
                    # everything before this keyframe is shown before it: start over here
                    held, held_bytes, seen = [], 0, set()
                    anchor, index = pts, count
                if anchor is None or pts < anchor or pts in seen:
                    raise DirectDecodeError("The source pictures cannot be counted exactly")
                seen.add(pts)
                held.append(packet)
                held_bytes += packet.size
                highest = pts if highest is None else max(highest, pts)
                count += 1
                if count > spec.start or held_bytes > HELD_BYTES:
                    skipping = False
                    for waiting in held:
                        yield from pictures(waiting)
                    held = []
            for waiting in held:
                # the video ended before the selection: its last picture is still needed
                yield from pictures(waiting)
            yield from pictures(None)
        except (FFmpegError, RuntimeError) as exc:
            raise DirectDecodeError(f"The decoder stopped: {exc}") from exc
        order.finished()


def exact_pictures(
    spec: DirectDecode, width: int, height: int, check_cancel: Callable[[], None]
) -> Generator[tuple[Fraction, Planes], None, None]:
    """Return the requested observed software pictures without clone padding."""
    stop = spec.start + spec.frames
    convert = _RangeTable() if spec.limited_range else None
    with closing(_decoded(spec, False, check_cancel)) as decoded:
        for index, frame in decoded:
            if index >= spec.start:
                if frame.pts is None or frame.time_base is None:
                    raise DirectDecodeError("The preview picture has no presentation time")
                shown = convert(frame) if convert is not None else frame
                yield Fraction(frame.pts) * frame.time_base, _views(shown, width, height, False)
            if index + 1 == stop:
                return
    raise DirectDecodeError("The preview source ended before the requested pictures")


def _selected(
    spec: DirectDecode, width: int, height: int, total: int, hardware: bool
) -> Generator[Planes, None, None]:
    """Pictures start to start + frames, then the last one repeated up to `total` pictures.

    Like the pipe's clone padding: a selection past the end of the video holds the last
    decoded picture, and padding repeats the last selected picture, never a later one.
    """
    produced = 0
    newest: Any = None
    last: Planes | None = None
    stop = spec.start + spec.frames
    convert = _RangeTable() if spec.limited_range and not hardware else None

    def shown(frame: Any) -> Any:
        return convert(frame) if convert is not None else frame

    with closing(_decoded(spec, hardware)) as decoded:
        for index, frame in decoded:
            newest = frame
            if index < spec.start:
                continue
            last = _views(shown(frame), width, height, hardware)
            produced += 1
            yield last
            if index + 1 >= stop:
                break
    if newest is None:
        raise DirectDecodeError("The source decode produced no frames")
    if last is None:
        # the video ended before the selection began
        last = _views(shown(newest), width, height, hardware)
    while produced < total:
        produced += 1
        yield last


def open_direct(
    spec: DirectDecode,
    width: int,
    height: int,
    total: int,
    note: Callable[[str], None],
) -> tuple[str, Iterator[Planes]]:
    """The decoder in use and `total` selected source pictures.

    The hardware decoder must return a usable first picture. On Linux it must also match the
    software decoder's first picture. Raises DirectDecodeError when neither starts; a later
    failure surfaces from the iterator and is the caller's to recover from.
    """
    load_media_libraries()
    import numpy as np

    if width % 2 or height % 2 or total < spec.frames:
        raise DirectDecodeError("These picture dimensions need the FFmpeg source")
    if spec.hardware and not spec.limited_range:
        pictures = _selected(spec, width, height, total, True)
        try:
            first = next(pictures)
            if sys.platform == "linux":
                with closing(_selected(spec, width, height, total, False)) as software:
                    reference = next(software)
                    if any(
                        not np.array_equal(left, right)
                        for left, right in zip(first, reference, strict=True)
                    ):
                        raise DirectDecodeError("Intel decode differs from the software source")
        except DirectDecodeError as exc:
            pictures.close()
            note(f"hardware decode unavailable: {exc}")
        else:
            note(
                "decoder: hardware (Intel QSV)" if sys.platform == "linux" else "decoder: hardware"
            )
            return "hardware", chain((first,), pictures)
    pictures = _selected(spec, width, height, total, False)
    first = next(pictures)
    note("decoder: software, limited to full range" if spec.limited_range else "decoder: software")
    return "software", chain((first,), pictures)
