"""Motionade's worker: runs open-svpflow in its own process and feeds the export's encoder.

It reads one JSON job, writes progress as one JSON line per update on stdout, and exits
without tearing the interpreter down, since the engine's threads may still be finishing.
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import threading
import traceback
from collections.abc import Iterator
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, TypeAlias

from tuck.media_libraries import load_media_libraries
from tuck.motionade.direct_decode import DirectDecode, Planes, open_direct, packed_planes
from tuck.motionade.engine import RUNTIME_ABI
from tuck.motionade.resources import MemoryGuard, MotionadeMemoryError

if TYPE_CHECKING:
    import numpy as np

_DLL_DIRECTORIES: list[object] = []
# native worker threads can still call into Python after the clips are freed, so the callbacks
# and the frames they read must outlive render(); the process then exits without finalizing
_KEEP_ALIVE: list[object] = []


class VideoInfo(ctypes.Structure):
    _fields_ = [
        ("format", ctypes.c_int32),
        ("width", ctypes.c_int32),
        ("height", ctypes.c_int32),
        ("fps_num", ctypes.c_int64),
        ("fps_den", ctypes.c_int64),
        ("num_frames", ctypes.c_int32),
    ]


ReadFrame = ctypes.CFUNCTYPE(
    ctypes.c_int32,
    ctypes.c_void_p,
    ctypes.c_int32,
    ctypes.POINTER(ctypes.POINTER(ctypes.c_uint8)),
    ctypes.POINTER(ctypes.c_ssize_t),
)
ReleaseFrame = ctypes.CFUNCTYPE(None, ctypes.c_void_p)

# one source frame: packed yuv420p bytes from the pipe, or the decoder's own three planes
Picture: TypeAlias = "bytes | Planes"


def _library(runtime: Path) -> ctypes.CDLL:
    if os.name == "nt":
        dll_directory = os.add_dll_directory(str(runtime))
        _DLL_DIRECTORIES.append(dll_directory)
    library = ctypes.CDLL(
        str(runtime / ("open_svpflow.dll" if os.name == "nt" else "libopen_svpflow.so"))
    )
    pointer = ctypes.c_void_p
    signatures = {
        "osvp_error": ([], ctypes.c_char_p),
        # the C API takes only the runtime folder; the worker count is set before it
        "osvp_create": ([ctypes.c_char_p], pointer),
        "osvp_set_threads": ([ctypes.c_int32], None),
        "osvp_destroy": ([pointer], None),
        "osvp_source": (
            [pointer, ctypes.POINTER(VideoInfo), ReadFrame, ReleaseFrame, pointer],
            pointer,
        ),
        "osvp_smooth_fps_blend": (
            [
                pointer,
                pointer,
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_int32,
                ctypes.POINTER(ctypes.c_double),
                ctypes.c_int32,
                ctypes.c_int64,
                ctypes.c_int64,
                ctypes.c_double,
            ],
            pointer,
        ),
        "osvp_clip_info": ([pointer, ctypes.POINTER(VideoInfo)], None),
        "osvp_clip_free": ([pointer], None),
        "osvp_get_frame": ([pointer, ctypes.c_int32], pointer),
        "osvp_frame_data": ([pointer, ctypes.c_int32], ctypes.POINTER(ctypes.c_uint8)),
        "osvp_frame_stride": ([pointer, ctypes.c_int32], ctypes.c_ssize_t),
        "osvp_frame_free": ([pointer], None),
    }
    signatures.update(
        osvp_clip_set_end=([pointer, ctypes.c_int32], None),
        osvp_set_cache_mb=([ctypes.c_int32], ctypes.c_int32),
    )
    signatures["osvp_smooth_fps_exposure"] = (
        [
            pointer,
            pointer,
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_int32,
            ctypes.POINTER(ctypes.c_double),
            ctypes.c_int32,
            ctypes.c_int32,
            ctypes.POINTER(ctypes.c_double),
            ctypes.c_int32,
            ctypes.c_int64,
            ctypes.c_int64,
            ctypes.c_double,
        ],
        pointer,
    )
    for name, (arguments, result) in signatures.items():
        function = getattr(library, name)
        function.argtypes = arguments
        function.restype = result
    return library


def _linux_gpu_available() -> bool:
    try:
        opencl = ctypes.CDLL("libOpenCL.so.1")
    except OSError:
        return False
    count = ctypes.c_uint32()
    platforms = opencl.clGetPlatformIDs
    platforms.argtypes = [
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_uint32),
    ]
    if platforms(0, None, ctypes.byref(count)) != 0 or not 0 < count.value <= 64:
        return False
    devices = opencl.clGetDeviceIDs
    devices.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint64,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    platform_ids = (ctypes.c_void_p * count.value)()
    if platforms(len(platform_ids), platform_ids, None) != 0:
        return False
    return any(
        devices(platform, 1 << 2, 0, None, ctypes.byref(count)) == 0 and count.value
        for platform in platform_ids
    )


def _create_context(library: ctypes.CDLL, runtime: Path, threads: int) -> int | None:
    library.osvp_set_threads(threads)
    return library.osvp_create(os.fsencode(runtime))


def _selection(raw: object, source_frames: int = 300_000) -> tuple[int, ...] | None:
    if raw is None:
        return None
    if (
        not isinstance(raw, (list, tuple))
        or not 1 <= len(raw) <= 300_000
        or any(type(value) is not int or not 0 <= value < source_frames for value in raw)
        or any(a >= b for a, b in pairwise(raw))
    ):
        raise ValueError("SVP received invalid source selection indices")
    return tuple(raw)


class StreamSource:
    """Source frames decoded on demand, keeping a bounded window in memory.

    SVP asks for frames mostly in order. Frames more than `behind` below the newest request are
    released; asking for one again is an error rather than a silent wrong frame. Frames past the
    end of the stream repeat the last frame, like the clone padding of the trimmed source.

    Frames come from the FFmpeg pipe `command`. With `direct`, they are decoded in this process
    first, and the pipe takes over at the same frame if that decoder cannot continue.
    """

    def __init__(
        self,
        command: list[str],
        frame_bytes: int,
        log: Path,
        behind: int,
        ahead: int,
        selected_indices: tuple[int, ...] | None = None,
        *,
        direct: DirectDecode | None = None,
        width: int = 0,
        height: int = 0,
        total: int = 0,
    ):
        self._selection = _selection(selected_indices)
        if direct is not None and (width <= 0 or height <= 0 or total <= 0):
            raise ValueError("SVP received an invalid direct source decode")
        self._selected_position = 0
        self._raw_index = 0
        self._failure: str | None = None
        self._command = command
        self._frame_bytes = frame_bytes
        self._behind = behind
        self._ahead = ahead
        self._frames: dict[int, Picture] = {}
        self._oldest = 0
        self._next = 0
        self._wanted = -1
        self._requests = 0
        self._peak_cached_frames = 0
        self._ended = False
        self._closing = False
        self._condition = threading.Condition()
        self._direct = direct
        self._size = (width, height, total)
        self._decoder = "pipe"
        self._fallback: str | None = None
        self._log = log.open("wb")
        self._log_path = log
        # the pipe starts only when the in-process decoder hands over
        self._process = None if direct is not None else self._start_pipe()
        self._thread = threading.Thread(target=self._read, name="svp-source", daemon=True)
        self._thread.start()

    def _start_pipe(self) -> subprocess.Popen[bytes]:
        return subprocess.Popen(
            self._command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=self._log,
            bufsize=self._frame_bytes,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    def _note(self, message: str) -> None:
        self._log.write((message + "\n").encode("utf-8", errors="replace"))
        self._log.flush()

    def _piped(self, skip: int) -> Iterator[bytes]:
        with self._condition:
            if self._closing:
                return
            if self._process is None:
                self._process = self._start_pipe()
        stdout = self._process.stdout
        while stdout is not None:
            data = stdout.read(self._frame_bytes)
            if len(data) < self._frame_bytes:
                return
            if skip:
                skip -= 1
                continue
            yield data

    def _pictures(self) -> Iterator[Picture]:
        delivered = 0
        if self._direct is not None:
            width, height, total = self._size
            try:
                self._decoder, pictures = open_direct(
                    self._direct, width, height, total, self._note
                )
                for picture in pictures:
                    yield picture
                    delivered += 1
                return
            except Exception as exc:
                # Any decoder problem ends here; the pipe is the reference and resumes at the
                # same frame. The reason stays in the decode log and the worker statistics.
                self._fallback = f"{type(exc).__name__}: {exc}"
                self._note(f"continuing from the FFmpeg source at frame {delivered}: {exc}")
            self._decoder = "pipe"
        yield from self._piped(delivered)

    def _read(self) -> None:
        failure = None
        try:
            pictures = self._pictures()
            while True:
                with self._condition:
                    while self._next - self._wanted > self._ahead and not self._closing:
                        self._condition.wait()
                    if self._closing:
                        return
                data = next(pictures, None)
                if data is None:
                    if self._selection is not None and self._selected_position < len(
                        self._selection
                    ):
                        failure = "Source decode ended before all selected repair observations"
                    return
                raw_index = self._raw_index
                self._raw_index += 1
                if self._selection is not None:
                    if (
                        self._selected_position == len(self._selection)
                        or raw_index != self._selection[self._selected_position]
                    ):
                        continue
                    self._selected_position += 1
                with self._condition:
                    self._frames[self._next] = data
                    self._next += 1
                    # keep the newest frame so a short stream can still repeat it
                    floor = min(self._wanted - self._behind, self._next - 1)
                    while self._oldest < floor:
                        self._frames.pop(self._oldest, None)
                        self._oldest += 1
                    self._peak_cached_frames = max(self._peak_cached_frames, len(self._frames))
                    self._condition.notify_all()
        except Exception as exc:
            # a reader that stops without a recorded failure would repeat its last frame
            failure = str(exc) or type(exc).__name__
        finally:
            with self._condition:
                if not self._closing:
                    self._failure = failure
                self._ended = True
                self._condition.notify_all()

    def frame(self, index: int) -> Picture:
        with self._condition:
            self._requests += 1
            if index > self._wanted:
                self._wanted = index
                self._condition.notify_all()
            while index >= self._next and not self._ended:
                self._condition.wait()
            if self._failure is not None:
                raise ValueError(self._failure)
            data = self._frames.get(index)
            if data is not None:
                return data
            if index >= self._next and self._next > 0:
                return self._frames[self._next - 1]
            if self._next == 0:
                detail = self._log_path.read_text(encoding="utf-8", errors="replace")[-600:]
                raise ValueError(("The source decode produced no frames. " + detail).strip())
            raise ValueError(
                f"SVP requested source frame {index} outside its retained window "
                f"({self._oldest} to {self._next - 1})"
            )

    def statistics(self) -> dict[str, int | str]:
        with self._condition:
            statistics: dict[str, int | str] = {
                "decoded_frames": self._next,
                "input_decoded_frames": self._raw_index,
                "source_requests": self._requests,
                "peak_cached_frames": self._peak_cached_frames,
                "peak_cached_bytes": self._peak_cached_frames * self._frame_bytes,
                "decoder": self._decoder,
            }
            if self._fallback is not None:
                statistics["decoder_fallback"] = self._fallback
            return statistics

    def close(self) -> None:
        with self._condition:
            self._closing = True
            self._condition.notify_all()
            process = self._process
        if process is not None:
            if process.poll() is None:
                process.kill()
            process.wait()
        self._thread.join(timeout=5)
        self._log.close()


def blend_weights(frames: int, curve: str) -> np.ndarray:
    """Pre-blend weights, oldest to newest, drawn for a whole number of frames as blur draws them.
    Gaussian spans two deviations either side; the newest and oldest ones are its two halves."""
    load_media_libraries()
    import numpy as np

    index = np.arange(frames, dtype=np.float64)
    if curve == "equal":
        return np.full(frames, 1 / frames)
    if curve == "vegas":
        # Vegas only differs from Equal on an even count, and a pre-blend is always odd
        return np.full(frames, 1 / frames)
    if curve == "gaussian":
        weights = np.exp(-0.5 * np.linspace(-2, 2, frames) ** 2)
    elif curve in ("gaussian_newest", "gaussian_oldest"):
        weights = np.exp(-0.5 * (np.linspace(0, 2, frames) - 2) ** 2)
        if curve == "gaussian_oldest":
            weights = weights[::-1]
    elif curve == "triangular":
        half = (frames - 1) / 2
        weights = half - np.abs(index - half) + 1
    elif curve == "ascending":
        weights = index + 1
    elif curve == "descending":
        weights = frames - index
    else:
        raise ValueError(f"SVP received an unknown pre-blend weighting: {curve}")
    return weights / weights.sum()


def _rate(raw: object) -> Fraction:
    if not isinstance(raw, list) or len(raw) != 2 or not all(type(v) is int for v in raw):
        raise ValueError("SVP received an invalid frame rate")
    return Fraction(raw[0], raw[1])


def _whole(payload: dict[str, object], key: str) -> int:
    value = payload.get(key)
    if type(value) is not int or value <= 0:
        raise ValueError(f"SVP received an invalid {key}")
    return value


def _encoder_command(
    ffmpeg: str,
    width: int,
    height: int,
    rate: Fraction,
    graph: str | None,
    output: Path,
    *,
    output_rate: Fraction | None = None,
) -> list[str]:
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "yuv420p",
        "-s",
        f"{width}x{height}",
        "-framerate",
        f"{rate.numerator}/{rate.denominator}",
        "-color_range",
        "pc",
        # the qualified renders depend on an explicit chroma siting for raw input
        "-chroma_sample_location",
        "left",
        "-i",
        "pipe:0",
        "-an",
    ]
    if graph is not None:
        command += ["-filter_complex", graph, "-map", "[out]"]
    encoder_rate = output_rate if output_rate is not None else rate if graph is None else None
    if encoder_rate is not None:
        # raw input rates such as 119.88 otherwise get rounded to a nearby encoder default
        command += [
            "-r",
            f"{encoder_rate.numerator}/{encoder_rate.denominator}",
            "-enc_time_base",
            f"{encoder_rate.denominator}/{encoder_rate.numerator}",
            "-fps_mode",
            "cfr",
        ]
    return [
        *command,
        "-c:v",
        "ffv1",
        "-level",
        "3",
        "-pix_fmt",
        "yuv420p",
        # NUT keeps no range tag; without this FFmpeg squeezes full-range frames to limited for
        # FFV1, and the export, which reads the file as full range, loses about 14% contrast
        "-color_range",
        "pc",
        "-f",
        "nut",
        str(output),
    ]


def _motion_options(raw: object) -> tuple[list[bytes], int]:
    """SVP's Super, Vectors and Smooth settings as Tuck made them, and whether to halve."""
    if not isinstance(raw, dict) or set(raw) != {"super", "vectors", "smooth", "half"}:
        raise ValueError("SVP received invalid motion settings")
    strings = [raw["super"], raw["vectors"], raw["smooth"]]
    if not all(isinstance(text, str) and 0 < len(text) <= 16384 for text in strings):
        raise ValueError("SVP received invalid motion settings")
    if type(raw["half"]) is not bool:
        raise ValueError("SVP received invalid motion settings")
    return [text.encode("utf-8") for text in strings], int(raw["half"])


def _without_gpu(options: list[bytes]) -> list[bytes]:
    """The same settings on the CPU, without the refinement pass."""
    super_options, vectors, smooth = (json.loads(option) for option in options)
    super_options["gpu"] = 0
    vectors.pop("refine", None)
    smooth.pop("gpu_qn", None)
    smooth.pop("gpuid", None)
    return [json.dumps(value).encode("utf-8") for value in (super_options, vectors, smooth)]


def _final_command(
    payload: dict[str, object],
    ffmpeg: str,
    output: Path,
) -> list[str] | None:
    candidate = payload.get("final_command")
    if candidate is None:
        return None
    if not isinstance(candidate, list):
        raise ValueError("SVP received an invalid final encoder command")
    command = [part for part in candidate if isinstance(part, str)]
    if (
        len(command) != len(candidate)
        or len(command) < 3
        or command[0] != ffmpeg
        or command[-1] != str(output)
        or command.count("pipe:0") != 1
    ):
        raise ValueError("SVP received an invalid final encoder command")
    return command


def _still_request(payload: dict[str, object], ffmpeg: str) -> tuple[int, list[str]] | None:
    raw = payload.get("still")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("SVP received an invalid still picture request")
    index, candidate = raw.get("index"), raw.get("command")
    if type(index) is not int or index < 0 or not isinstance(candidate, list):
        raise ValueError("SVP received an invalid still picture request")
    command = [part for part in candidate if isinstance(part, str)]
    if len(command) != len(candidate) or command[:1] != [ffmpeg] or "pipe:0" not in command:
        raise ValueError("SVP received an invalid still picture request")
    return index, command


def _write_still(command: list[str], picture: bytes) -> bool:
    """The first picture is a courtesy: if it fails, the preview still arrives."""
    try:
        done = subprocess.run(
            command,
            input=picture,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=30,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"still picture failed: {exc}", file=sys.stderr, flush=True)
        return False
    if done.returncode != 0:
        print(f"still picture failed: {done.stderr[-500:]!r}", file=sys.stderr, flush=True)
    return done.returncode == 0


def _encoder_plane(data: np.ndarray, width: int) -> memoryview | bytes:
    if data.shape[1] == width:
        return data.data
    return data[:, :width].tobytes()


def render(payload: dict[str, object]) -> None:
    load_media_libraries()
    import numpy as np

    output = Path(str(payload["output"]))
    runtime = Path(str(payload["runtime"]))
    ffmpeg = str(payload["ffmpeg"])
    final_command = _final_command(payload, ffmpeg, output)
    still = _still_request(payload, ffmpeg)
    width = _whole(payload, "width")
    height = _whole(payload, "height")
    source_frames = _whole(payload, "source_frames")
    stage_frames = _whole(payload, "stage_frames")
    offset = payload.get("output_offset", 0)
    if type(offset) is not int or not 0 <= offset <= 12:
        raise ValueError("SVP received an invalid output_offset")
    blend_frames = _whole(payload, "blend_frames")
    source_rate = _rate(payload["source_rate"])
    stage_rate = _rate(payload["stage_rate"])
    graph = payload.get("graph")
    if graph is not None and not isinstance(graph, str):
        raise ValueError("SVP received an invalid blend graph")
    output_rate = _rate(payload["output_rate"]) if "output_rate" in payload else None
    exposure = payload.get("exposure")
    if exposure is not None:
        if not isinstance(exposure, dict):
            raise ValueError("SVP received invalid exposure settings")
        phase_stride = _whole(exposure, "stride")
        shares = exposure.get("shares")
        sharpen = exposure.get("sharpen")
        if (
            not isinstance(shares, list)
            or not 1 <= len(shares) <= 64
            or len(shares) % 2 == 0
            or not all(isinstance(v, float) and 0 <= v <= 1 for v in shares)
            or not isinstance(sharpen, float)
            or not 0 <= sharpen <= 1
        ):
            raise ValueError("SVP received invalid exposure settings")
    curve = str(payload["blend_curve"])
    threads = (
        _whole(payload, "threads") if "threads" in payload else max(2, min(16, os.cpu_count() or 4))
    )
    frame_bytes = width * height * 3 // 2
    if payload.get("runtime_abi") != RUNTIME_ABI:
        raise ValueError("SVP runtime has an unsupported ABI")
    linux = sys.platform == "linux"
    cpu_only = linux and payload.get("cpu_only") is True
    if not (1 if cpu_only else 2) <= threads <= 64:
        raise ValueError("SVP received an invalid thread count")
    library = _library(runtime)
    gpu = not cpu_only and (not linux or _linux_gpu_available())
    if linux:
        print(
            f"OpenSVPFlow Linux renderer requested: {'OpenCL GPU' if gpu else 'CPU'}",
            file=sys.stderr,
            flush=True,
        )
    decode = payload.get("decode")
    stream: StreamSource | None = None
    if (
        not isinstance(decode, dict)
        or not isinstance(decode.get("command"), list)
        or not all(isinstance(part, str) for part in decode["command"])
    ):
        raise ValueError("SVP received an invalid source decode")
    stream = StreamSource(
        decode["command"],
        frame_bytes,
        output.with_suffix(".decode.log"),
        _whole(decode, "behind"),
        _whole(decode, "ahead"),
        selected_indices=_selection(decode.get("selected_indices"), source_frames),
        direct=DirectDecode.from_payload(decode.get("direct")),
        width=width,
        height=height,
        total=source_frames,
    )
    _KEEP_ALIVE.append(stream)

    def source_planes(index: int) -> Planes:
        assert stream is not None
        picture = stream.frame(index)
        if isinstance(picture, bytes):
            return packed_planes(picture, width, height)
        return picture

    failures: list[Exception] = []
    memory_guard = MemoryGuard() if "resources" in payload else None

    @ReadFrame
    def read_frame(
        _user: int,
        index: int,
        planes: ctypes._Pointer[ctypes._Pointer[ctypes.c_uint8]],
        strides: ctypes._Pointer[ctypes.c_ssize_t],
    ) -> int:
        try:
            if memory_guard is not None:
                memory_guard.check()
            if not 0 <= index < source_frames:
                raise ValueError("SVP requested a source frame outside the selection")
            pictures = source_planes(index)
            for plane in range(3):
                plane_width = width if plane == 0 else width // 2
                plane_height = height if plane == 0 else height // 2
                stride = int(strides[plane])
                if stride < plane_width:
                    raise ValueError("SVP received an invalid source frame stride")
                if pictures[plane].shape != (plane_height, plane_width):
                    raise ValueError("SVP received a source frame of the wrong size")
                destination = np.ctypeslib.as_array(
                    planes[plane], shape=(stride * plane_height,)
                ).reshape(plane_height, stride)
                destination[:, :plane_width] = pictures[plane]
            return 0
        except (ValueError, IndexError) as exc:
            failures.append(exc)
            return 1

    @ReleaseFrame
    def release_frame(_user: int) -> None:
        return

    _KEEP_ALIVE.extend((read_frame, release_frame))

    def require(pointer: int | None) -> int:
        if pointer:
            return pointer
        if failures:
            raise _first_failure(failures)
        detail = library.osvp_error()
        raise RuntimeError((detail or b"SVP rendering failed").decode("utf-8", errors="replace"))

    if linux:
        budget_record = payload.get("resources")
        budget_fields = budget_record.get("budget") if isinstance(budget_record, dict) else None
        cache_bytes = budget_fields.get("cache_bytes") if isinstance(budget_fields, dict) else None
        if type(cache_bytes) is not int:
            raise ValueError("SVP runtime received an invalid Linux cache budget")
        if library.osvp_set_cache_mb(min(1024, cache_bytes // 1024**2)) != 0:
            raise ValueError("SVP runtime refused the Linux cache budget")
    context = require(_create_context(library, runtime, threads))
    source = None
    clip = None
    encoder = None
    try:
        info = VideoInfo(
            0, width, height, source_rate.numerator, source_rate.denominator, source_frames
        )
        source = require(
            library.osvp_source(context, ctypes.byref(info), read_frame, release_frame, None)
        )
        weights = blend_weights(blend_frames, curve)
        native_weights = (ctypes.c_double * blend_frames)(*weights)
        options, half = _motion_options(payload.get("motion"))
        if not gpu:
            options = _without_gpu(options)
        if exposure is not None:
            native_shares = (ctypes.c_double * len(shares))(*shares)
            render_exposure = library.osvp_smooth_fps_exposure
            clip = require(
                render_exposure(
                    context,
                    source,
                    *options,
                    half,
                    native_weights,
                    blend_frames,
                    phase_stride,
                    native_shares,
                    len(shares),
                    stage_rate.numerator,
                    stage_rate.denominator,
                    sharpen,
                )
            )
        else:
            clip = require(
                library.osvp_smooth_fps_blend(
                    context,
                    source,
                    *options,
                    half,
                    native_weights,
                    blend_frames,
                    stage_rate.numerator,
                    stage_rate.denominator,
                    1.0,
                )
            )
        rendered = VideoInfo()
        library.osvp_clip_info(clip, ctypes.byref(rendered))
        if (
            (rendered.width, rendered.height) != (width, height)
            or Fraction(rendered.fps_num, rendered.fps_den) != stage_rate
            or rendered.num_frames < stage_frames + offset
        ):
            raise ValueError(
                f"SVP returned {rendered.width}x{rendered.height}, "
                f"{rendered.fps_num}/{rendered.fps_den} FPS and {rendered.num_frames} frames; "
                f"expected {width}x{height}, {stage_rate} FPS and at least "
                f"{stage_frames + offset} frames"
            )
        library.osvp_clip_set_end(clip, stage_frames + offset - 1)
        encoder_log = output.with_suffix(".encode.log")
        with encoder_log.open("wb") as diagnostics:
            encoder = subprocess.Popen(
                final_command
                or _encoder_command(
                    ffmpeg, width, height, stage_rate, graph, output, output_rate=output_rate
                ),
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=diagnostics,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        if encoder.stdin is None:
            raise RuntimeError("SVP could not start its video encoder")

        def encoder_detail() -> str:
            return encoder_log.read_text(encoding="utf-8", errors="replace")[-1000:].strip()

        report_every = max(1, int(stage_rate / 4))
        for index in range(stage_frames):
            frame = require(library.osvp_get_frame(clip, index + offset))
            picture: list[bytes] | None = [] if still and still[0] == index else None
            try:
                for plane in range(3):
                    plane_width = width if plane == 0 else width // 2
                    plane_height = height if plane == 0 else height // 2
                    stride = library.osvp_frame_stride(frame, plane)
                    if stride < plane_width:
                        raise ValueError("SVP returned an invalid output stride")
                    pointer = library.osvp_frame_data(frame, plane)
                    data = np.ctypeslib.as_array(pointer, shape=(stride * plane_height,)).reshape(
                        plane_height, stride
                    )
                    written = _encoder_plane(data, plane_width)
                    encoder.stdin.write(written)
                    if picture is not None:
                        picture.append(bytes(written))
            except BrokenPipeError as exc:
                encoder.wait(timeout=60)
                raise RuntimeError(encoder_detail() or "SVP video encoding stopped early") from exc
            finally:
                library.osvp_frame_free(frame)
            if still and picture is not None and _write_still(still[1], b"".join(picture)):
                print(json.dumps({"type": "still", "done": index + 1}), flush=True)
            if index % report_every == 0:
                print(
                    json.dumps({"type": "progress", "done": index + 1, "total": stage_frames}),
                    flush=True,
                )
        encoder.stdin.close()
        code = encoder.wait(timeout=600)
        if code != 0:
            raise RuntimeError(encoder_detail() or f"SVP video encoding failed ({code})")
        print(json.dumps({"type": "complete", "done": stage_frames}), flush=True)
    finally:
        if encoder is not None and encoder.poll() is None:
            encoder.kill()
            encoder.wait()
        if clip is not None:
            library.osvp_clip_free(clip)
        if source is not None:
            library.osvp_clip_free(source)
        library.osvp_destroy(context)
        if stream is not None:
            stream.close()
            print(json.dumps({"source_cache": stream.statistics()}), file=sys.stderr, flush=True)


def _first_failure(failures: list[Exception]) -> Exception:
    """What a failed frame read stops the render with: a memory stop wins, since the reads that
    fail after it only fail because of it."""
    for failure in failures:
        if isinstance(failure, MotionadeMemoryError):
            return failure
    return RuntimeError(str(failures[-1]))


def main() -> None:
    try:
        payload = json.loads(Path(sys.argv[-1]).read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("SVP received an invalid job")
        render(payload)
    except MotionadeMemoryError as exc:
        traceback.print_exc()
        # the system's words last, where the export's details read the log from
        print(f"Memory stop: {exc.detail}", file=sys.stderr)
        sys.stderr.flush()
        os._exit(exc.exit_code)
    except BaseException:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)
    sys.stdout.flush()
    sys.stderr.flush()
    # skip interpreter shutdown: native threads may still be finishing read-ahead work
    os._exit(0)


if __name__ == "__main__":
    main()
