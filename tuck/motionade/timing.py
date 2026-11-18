from __future__ import annotations

import math
from fractions import Fraction

from ..models import EncodePlan
from ..models.frame_blending import FrameBlending, interval_weight, vegas_weights


def _exact(value: float) -> Fraction:
    return Fraction(str(value)).limit_denominator(1_000_000_000)


def cfr_weights(
    source_rate: Fraction, output_rate: Fraction, blur: FrameBlending
) -> tuple[int, tuple[float, ...]]:
    """The final blend: the first source frame's offset from each output frame, and the weights.

    The window is centered on the output frame, `amount` output frames wide, and odd, with
    partial weights at the ends for the part of a frame it covers."""
    if source_rate <= 0:
        raise ValueError("The frame rate must be positive")
    if not blur.enabled or blur.amount == 0:
        return 0, (1.0,)
    width = Fraction(str(blur.amount)) * source_rate / output_rate
    first = math.floor(-width / 2 + Fraction(1, 2))
    last = math.ceil(width / 2 - Fraction(1, 2))
    if last - first + 1 > 256:
        raise ValueError("Frame blending needs too many frames; lower its blur amount")
    vegas = (
        vegas_weights(float(source_rate), float(output_rate), blur.amount)
        if blur.curve == "vegas" and not blur.custom_weights
        else ()
    )
    weights = tuple(
        interval_weight(
            blur,
            float((index - Fraction(1, 2)) / width + Fraction(1, 2)),
            float((index + Fraction(1, 2)) / width + Fraction(1, 2)),
            vegas=vegas,
        )
        for index in range(first, last + 1)
    )
    total = sum(weights)
    if total <= 0:
        raise ValueError("Frame blending's weights add up to nothing at this frame rate")
    return first, tuple(weight / total for weight in weights)


def timeline_duration(plan: EncodePlan) -> Fraction:
    """How long the export runs: its segments back to back, or a placed timeline with its gaps."""
    segments = plan.effective_segments
    if segments and segments[-1].timeline_start is not None:
        last = segments[-1]
        return _exact(float(last.timeline_start or 0)) + _exact(last.end) - _exact(last.start)
    return sum((_exact(s.end) - _exact(s.start) for s in segments), Fraction(0))
