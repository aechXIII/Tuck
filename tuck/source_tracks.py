"""Which of a recording's audio tracks start muted.

Medal, OBS and others can save a mix of every sound on track 1 and the same sounds again on
tracks of their own. Played together, each sound plays twice, a fraction of a millisecond apart,
and the result sounds hollow. So a track that track 1 already has in it starts muted, and so does
a track with no sound at all.

The sound decides, not the names: OBS calls its tracks Track1 to Track6 whatever they hold. Track 1
counts as a mix when the other tracks, each lined up by its own small delay, add up to it in the
100 to 4000 Hz band, leaving 8 dB less or quieter in two thirds of its seconds. A track then
counts as in it when its weight is that of a mixed track and track 1 holds it where it is loudest,
so a microphone that also hears the speakers keeps its callouts. When the check isn't sure,
nothing starts muted, which is how Tuck worked before.
"""

from __future__ import annotations

import functools
import logging
import math
import os
import subprocess
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import IO, TYPE_CHECKING, Literal

from .media_libraries import load_media_libraries
from .media_tools import find_ffmpeg, media_tool_environment
from .models import SourceTrackSetting, VideoInfo

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

logger = logging.getLogger(__name__)

TrackReason = Literal["in_mix", "silent"]

RATE = 48000
SILENT_DB = -60.0  # the track's loudest second
EXPLAINED_DB = -8.0
EXPLAINED_SHARE = 2 / 3
MIN_WEIGHT = 0.2
# a mix doesn't raise a track much; a microphone that hears the speakers needs far more
MAX_WEIGHT = 1.5
FOUND_SHARE = 0.7
MAX_LAG = RATE // 50  # 20 ms
BLOCK = 5 * RATE
MAX_TRACKS = 8
# a longer recording is read in pieces, and a track's silence can't be told from pieces
WHOLE_READ_SECONDS = 300.0
ALL_KEPT_SECONDS = 60.0
PIECES = 12
PIECE_SECONDS = 5
_TIMEOUT = 120.0


@dataclass(frozen=True)
class SourceTrackCheck:
    # one per track; track 1 is never muted, so its reason is always None
    reasons: tuple[TrackReason | None, ...] = ()

    @property
    def muted(self) -> frozenset[int]:
        return frozenset(index for index, reason in enumerate(self.reasons) if reason)


def starting_track_settings(source: str | Path, info: VideoInfo) -> list[SourceTrackSetting]:
    """Settings for the tracks after the first when nobody set them, as Send To and the
    command line export: the ones that start muted on the page are left out here too."""
    if not info.has_audio or info.audio_stream_count < 2:
        return []
    muted = starting_mutes(source, info.audio_stream_count, info.duration).muted
    return [SourceTrackSetting(muted=index in muted) for index in range(1, info.audio_stream_count)]


def starting_mutes(source: str | Path, track_count: int, duration: float) -> SourceTrackCheck:
    """Which tracks of a video start muted. A file that can't be read mutes nothing."""
    if track_count < 2:
        return SourceTrackCheck((None,) * max(0, track_count))
    if track_count > MAX_TRACKS or not math.isfinite(duration) or duration <= 0:
        return SourceTrackCheck((None,) * track_count)
    path = Path(source)
    try:
        stat = path.stat()
    except OSError:
        return SourceTrackCheck((None,) * track_count)
    return _check((str(path), stat.st_size, stat.st_mtime_ns), track_count, duration)


@functools.lru_cache(maxsize=64)
def _check(file: tuple[str, int, int], track_count: int, duration: float) -> SourceTrackCheck:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return SourceTrackCheck((None,) * track_count)
    load_media_libraries()
    try:
        if duration <= WHOLE_READ_SECONDS:
            pieces, loudest = _read_whole(ffmpeg, Path(file[0]), track_count, duration)
        else:
            pieces, loudest = _read_pieces(ffmpeg, Path(file[0]), track_count, duration), None
        reasons = decide(pieces, loudest, track_count)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        logger.warning("Couldn't check the audio tracks of %s: %s", Path(file[0]).name, exc)
        return SourceTrackCheck((None,) * track_count)
    check = SourceTrackCheck(reasons)
    if check.muted:
        logger.info(
            "Audio tracks of %s that start muted: %s",
            Path(file[0]).name,
            ", ".join(f"{index + 1} ({reasons[index]})" for index in sorted(check.muted)),
        )
    return check


def _graph(track_count: int, trim: tuple[float, float] | None) -> str:
    parts = []
    for index in range(track_count):
        # the source's own clock, so a track that starts later stays later
        timing = (
            "aresample=48000:async=1:first_pts=0"
            if trim is None
            else f"aresample=48000:async=1,atrim=start={trim[0]:.6f}:end={trim[1]:.6f},"
            "asetpts=PTS-STARTPTS"
        )
        parts.append(
            f"[0:a:{index}]{timing},aformat=sample_fmts=flt:channel_layouts=mono,"
            f"highpass=f=100,lowpass=f=4000[t{index}]"
        )
    inputs = "".join(f"[t{index}]" for index in range(track_count))
    parts.append(f"{inputs}amerge=inputs={track_count}[out]")
    return ";".join(parts)


def _command(ffmpeg: str, source: Path, track_count: int, seek: float | None = None) -> list[str]:
    command = [ffmpeg, "-nostdin", "-v", "error", "-copyts"]
    trim = None
    if seek is not None:
        # a little early, so every track's trim lands on the same moment
        command += ["-ss", f"{max(0.0, seek - 1):.6f}"]
        trim = (seek, seek + PIECE_SECONDS)
    command += ["-i", str(source), "-filter_complex", _graph(track_count, trim), "-map", "[out]"]
    return [*command, "-f", "f32le", "-"]


def _kept_seconds(duration: float) -> set[int] | None:
    """The seconds a whole read keeps for the fit; None keeps them all."""
    if duration <= ALL_KEPT_SECONDS:
        return None
    kept: set[int] = set()
    for piece in range(PIECES):
        start = max(0, round((piece + 0.5) * duration / PIECES - PIECE_SECONDS / 2))
        kept.update(range(start, start + PIECE_SECONDS))
    return kept


def _read_whole(
    ffmpeg: str, source: Path, track_count: int, duration: float
) -> tuple[list[NDArray[np.float32]], list[float]]:
    load_media_libraries()
    import numpy as np

    kept = _kept_seconds(duration)
    second_bytes = RATE * track_count * 4
    loudest = [-math.inf] * track_count
    pieces: list[NDArray[np.float32]] = []
    current: list[NDArray[np.float32]] = []
    last_kept = -2
    process = subprocess.Popen(
        _command(ffmpeg, source, track_count),
        env=media_tool_environment(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    timer = threading.Timer(_TIMEOUT, process.kill)
    timer.start()
    try:
        assert process.stdout is not None
        for index, raw in enumerate(_seconds(process.stdout, second_bytes, track_count)):
            frames = np.frombuffer(raw, dtype="<f4").reshape(-1, track_count)
            levels = _db(np.sqrt(np.mean(np.square(frames, dtype=np.float64), axis=0)))
            loudest = [max(old, float(new)) for old, new in zip(loudest, levels, strict=True)]
            if kept is not None and index not in kept:
                continue
            if index != last_kept + 1 and current:
                pieces.append(np.concatenate(current))
                current = []
            current.append(frames)
            last_kept = index
        if current:
            pieces.append(np.concatenate(current))
        _, errors = process.communicate()
    finally:
        timer.cancel()
        if process.poll() is None:
            process.kill()
            process.wait()
    if process.returncode != 0:
        raise ValueError(errors.decode(errors="replace").strip()[-300:] or "FFmpeg stopped")
    return pieces, loudest


def _seconds(stream: IO[bytes], size: int, track_count: int) -> Iterator[bytes]:
    while True:
        raw = stream.read(size)
        whole = len(raw) - len(raw) % (track_count * 4)
        if whole:
            yield raw[:whole]
        if len(raw) < size:
            return


def _read_pieces(
    ffmpeg: str, source: Path, track_count: int, duration: float
) -> list[NDArray[np.float32]]:
    load_media_libraries()
    import numpy as np

    pieces = []
    for piece in range(PIECES):
        start = max(0.0, (piece + 0.5) * duration / PIECES - PIECE_SECONDS / 2)
        result = subprocess.run(
            _command(ffmpeg, source, track_count, seek=start),
            env=media_tool_environment(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=_TIMEOUT / PIECES,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        if result.returncode != 0:
            raise ValueError(result.stderr.decode(errors="replace").strip()[-300:])
        whole = len(result.stdout) - len(result.stdout) % (track_count * 4)
        pieces.append(np.frombuffer(result.stdout[:whole], dtype="<f4").reshape(-1, track_count))
    return pieces


def _db(value: NDArray[np.float64] | float) -> NDArray[np.float64]:
    load_media_libraries()
    import numpy as np

    return 20 * np.log10(np.maximum(value, 1e-12))


def _blocks(piece: NDArray[np.float32]) -> Iterator[tuple[int, int]]:
    # the stretch each block of track 1 covers, leaving room to line the others up
    for start in range(MAX_LAG, len(piece) - MAX_LAG - RATE + 1, BLOCK):
        yield start, min(start + BLOCK, len(piece) - MAX_LAG)


def _lags(pieces: list[NDArray[np.float32]], tracks: list[int]) -> dict[int, int]:
    """How far each track sits from track 1, summed over every block."""
    load_media_libraries()
    import numpy as np

    sums = {track: np.zeros(2 * MAX_LAG + 1) for track in tracks}
    for piece in pieces:
        for start, end in _blocks(piece):
            size = 1 << (2 * (end - start)).bit_length()
            first = np.fft.rfft(piece[start:end, 0].astype(np.float64), size)
            for track in tracks:
                other = np.fft.rfft(piece[start:end, track].astype(np.float64), size)
                cross = np.fft.irfft(first * np.conj(other), size)
                sums[track] += np.concatenate([cross[-MAX_LAG:], cross[: MAX_LAG + 1]])
    return {track: int(np.argmax(total)) - MAX_LAG for track, total in sums.items()}


def _columns(
    piece: NDArray[np.float32], start: int, end: int, tracks: list[int], lags: dict[int, int]
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    load_media_libraries()
    import numpy as np

    first = piece[start:end, 0].astype(np.float64)
    others = np.stack(
        [piece[start - lags[t] : end - lags[t], t].astype(np.float64) for t in tracks], axis=1
    )
    return first, others


def _positive_fit(gram: NDArray[np.float64], cross: NDArray[np.float64]) -> NDArray[np.float64]:
    """Least squares with every weight above zero: a mix never subtracts a track."""
    load_media_libraries()
    import numpy as np

    count = len(cross)
    best = np.zeros(count)
    best_gain = 0.0
    for size in range(1, count + 1):
        for subset in combinations(range(count), size):
            chosen = list(subset)
            try:
                weights = np.linalg.solve(gram[np.ix_(chosen, chosen)], cross[chosen])
            except np.linalg.LinAlgError:
                continue
            if np.any(weights <= 0):
                continue
            # how much of track 1 this subset explains; the residual is what's left
            gain = float(weights @ cross[chosen])
            if gain > best_gain:
                best_gain = gain
                best = np.zeros(count)
                best[chosen] = weights
    return best


def decide(
    pieces: list[NDArray[np.float32]], loudest: list[float] | None, track_count: int
) -> tuple[TrackReason | None, ...]:
    """The reason each track starts muted, from band-limited mono samples, one column a track.

    `loudest` is each track's loudest second over the whole file, or None when only pieces of it
    were read, in which case no track counts as silent.
    """
    load_media_libraries()
    import numpy as np

    reasons: list[TrackReason | None] = [None] * track_count
    if loudest is not None:
        for index in range(1, track_count):
            if loudest[index] < SILENT_DB:
                reasons[index] = "silent"
        if loudest[0] < SILENT_DB:
            return tuple(reasons)
    pieces = [piece for piece in pieces if len(piece) >= 2 * MAX_LAG + RATE]
    if not pieces:
        return tuple(reasons)
    heard = loudest if loudest is not None else _loudest_in(pieces, track_count)
    tracks = [index for index in range(1, track_count) if heard[index] >= SILENT_DB]
    if not tracks or heard[0] < SILENT_DB:
        return tuple(reasons)

    lags = _lags(pieces, tracks)
    gram = np.zeros((len(tracks), len(tracks)))
    cross = np.zeros(len(tracks))
    for piece in pieces:
        for start, end in _blocks(piece):
            first, others = _columns(piece, start, end, tracks, lags)
            gram += others.T @ others
            cross += others.T @ first
    weights = _positive_fit(gram, cross)

    # per second: track 1's level, what the fit leaves, and each track's part in what it explains
    first_energy: list[float] = []
    left_energy: list[float] = []
    track_energy: list[NDArray[np.float64]] = []
    found: list[NDArray[np.float64]] = []
    for piece in pieces:
        for start, end in _blocks(piece):
            first, others = _columns(piece, start, end, tracks, lags)
            left = first - others @ weights
            for second in range(0, end - start - RATE + 1, RATE):
                window = slice(second, second + RATE)
                part = others[window]
                first_energy.append(float(np.sum(first[window] ** 2)))
                left_energy.append(float(np.sum(left[window] ** 2)))
                energy = np.sum(part**2, axis=0)
                track_energy.append(energy)
                # each track's share of itself still in track 1 once the others are taken out
                rest = left[window][:, None] + part * weights
                found.append(np.sum(rest * part, axis=0) / np.maximum(energy * weights, 1e-30))
    if len(first_energy) < 3:
        return tuple(reasons)
    first_db = _db(np.sqrt(np.array(first_energy)))
    level = float(_db(np.sqrt(np.mean(first_energy))))
    # a quiet second of track 1 says nothing either way
    sounding = first_db >= level - 20
    explained = _db(np.sqrt(np.array(left_energy) / np.maximum(first_energy, 1e-30)))
    if not np.any(sounding) or np.mean(explained[sounding] <= EXPLAINED_DB) < EXPLAINED_SHARE:
        return tuple(reasons)

    energies = np.array(track_energy)
    shares = np.array(found)
    for column, track in enumerate(tracks):
        if not MIN_WEIGHT < weights[column] <= MAX_WEIGHT:
            continue
        energy = energies[:, column]
        # its loudest seconds, among those within 20 dB of its very loudest
        top = [
            second
            for second in np.argsort(energy)[-max(3, len(energy) // 5) :]
            if energy[second] >= energy.max() / 100
        ]
        if top and float(np.min(shares[top, column])) >= FOUND_SHARE:
            reasons[track] = "in_mix"
    return tuple(reasons)


def _loudest_in(pieces: list[NDArray[np.float32]], track_count: int) -> list[float]:
    load_media_libraries()
    import numpy as np

    loudest = [-math.inf] * track_count
    for piece in pieces:
        for second in range(0, len(piece) - RATE + 1, RATE):
            levels = _db(
                np.sqrt(np.mean(np.square(piece[second : second + RATE], dtype=np.float64), axis=0))
            )
            loudest = [max(old, float(new)) for old, new in zip(loudest, levels, strict=True)]
    return loudest
