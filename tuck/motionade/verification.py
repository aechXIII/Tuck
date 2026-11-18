from __future__ import annotations

from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

from ..media_libraries import load_media_libraries


def verify_frames(
    output: Path | str, rate: Fraction, expected: int, check_cancel: Callable[[], None]
) -> None:
    """Refuses made frames that are missing, repeated or off the export's clock, before they
    are encoded into the file people get."""
    load_media_libraries()
    import av

    with av.open(str(output)) as container:
        if len(container.streams.video) != 1:
            raise ValueError("Motionade's frames must be one video stream")
        stream = container.streams.video[0]
        if stream.time_base is None:
            raise ValueError("Motionade's frames have no clock")
        tolerance = Fraction(stream.time_base) / 2
        pending: set[int] = set()
        next_index = 0
        count = 0
        for packet in container.demux(stream):
            check_cancel()
            if not packet.size:
                continue
            if packet.pts is None or packet.time_base is None:
                raise ValueError("Motionade made a frame without a time")
            timestamp = Fraction(packet.pts) * packet.time_base
            index = round(timestamp * rate)
            if index < next_index or index >= expected or index in pending:
                raise ValueError("Motionade made a frame twice or out of place")
            if abs(timestamp - Fraction(index) / rate) > tolerance:
                raise ValueError("Motionade's frames are off the export's frame rate")
            duration = Fraction(packet.duration or 0) * packet.time_base
            period = 1 / rate
            if duration <= 0 or duration > period + tolerance:
                raise ValueError("Motionade made a frame with an invalid length")
            if index < expected - 1 and abs(duration - period) > tolerance:
                raise ValueError("Motionade's frame lengths are off the export's frame rate")
            pending.add(index)
            count += 1
            while next_index in pending:
                pending.remove(next_index)
                next_index += 1
            if len(pending) > 1024:
                raise ValueError("Motionade's frames are too far out of order")
        if count != expected or next_index != expected:
            raise ValueError(f"Motionade made {count} frames; expected {expected}")
