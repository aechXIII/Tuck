"""The rates and weights of one Motionade export, checked against its recording.

Interpolation makes frames at its rate, Pre-blend averages them down to its own rate, and Frame
blending's weights turn those into the file's frames. Errors are written for the user.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction

from ..models import VideoInfo
from ..models.frame_blending import FrameBlending
from ..models.motionade import HIGHEST_MOTION_FPS, Blend, MotionadeSettings
from .timing import cfr_weights

# the engine's limits: an odd pre-blend window of at most 31 frames, and at most 64 final weights
MOST_PRE_BLEND_FRAMES = 31
MOST_FINAL_WEIGHTS = 64
# the weightings each stage can use in this build
PRE_BLEND_WEIGHTINGS = ("equal", "gaussian")
BLEND_WEIGHTINGS = ("equal", "vegas", "gaussian", "triangular", "ascending", "descending")


@dataclass(frozen=True)
class Chain:
    source_rate: Fraction
    interpolation_rate: Fraction
    blend_rate: Fraction
    output_rate: Fraction
    blend_frames: int
    blend_curve: str
    # Sharpening before blending, on the pre-blended frames; 0 is off
    sharpen: float
    # the final blend at the pre-blend rate: the first frame's offset and normalized weights
    final_first: int
    final_weights: tuple[float, ...]

    @property
    def single_blend_frames(self) -> int | None:
        """An equal centered window straight from the made frames, which the engine renders in
        one pass. Odd windows of at most 31 frames keep the rounded 8-bit mean exactly."""
        peak = max(self.final_weights, default=0)
        if peak <= 0:
            return None
        shares = tuple(round(weight / peak, 12) for weight in self.final_weights)
        first = next(index for index, share in enumerate(shares) if share > 0)
        last = len(shares) - next(
            index for index, share in enumerate(reversed(shares)) if share > 0
        )
        active = shares[first:last]
        count = len(active)
        if (
            self.blend_frames == 1
            and self.sharpen == 0
            and self.blend_rate == self.interpolation_rate
            and 1 <= count <= MOST_PRE_BLEND_FRAMES
            and count % 2 == 1
            and self.final_first + first == -(count // 2)
            and all(share == 1.0 for share in active)
        ):
            return count
        return None

    @property
    def pad_seconds(self) -> Fraction:
        """How far past the selection's end the blur windows can reach, with margin."""
        final = Fraction(len(self.final_weights) + self.final_first + 1) / self.blend_rate
        first = Fraction(self.blend_frames // 2 + 1) / self.interpolation_rate
        return max(Fraction(1, 20), final + first)


def source_rate(info: VideoInfo) -> Fraction:
    """The recording's clock as an exact rate, so 59.94 stays 60000/1001."""
    rate = info.decision_fps
    if not math.isfinite(rate) or rate <= 0:
        raise ValueError("The recording's frame rate is unknown. Convert it to a constant rate.")
    return Fraction(rate).limit_denominator(1001)


def source_frame_bounds(start: float, end: float, rate: Fraction) -> tuple[int, int]:
    """A selection on the recording's frame grid, never on its audio clock."""
    first = round(Fraction(start) * rate)
    return first, max(first + 1, round(Fraction(end) * rate))


def output_rate(settings: MotionadeSettings, info: VideoInfo) -> Fraction:
    rate = settings.blend.rate
    return Fraction(rate.num, rate.den) if rate is not None else source_rate(info)


def _label(rate: Fraction) -> str:
    return str(rate.numerator) if rate.denominator == 1 else f"{float(rate):.3f}".rstrip("0")


def final_blending(blend: Blend) -> FrameBlending:
    """Frame blending's weights in the form the shared weight math reads."""
    if not blend.enabled:
        return FrameBlending()
    return FrameBlending(
        enabled=True,
        amount=blend.amount,
        curve=blend.weighting,
        custom_weights=blend.custom_weights,
    )


def motionade_chain(settings: MotionadeSettings, info: VideoInfo) -> Chain:
    recorded = source_rate(info)
    interpolation = settings.interpolation
    pre_blend = settings.pre_blend
    blend = settings.blend
    made = interpolation.made_rate(recorded) if interpolation.enabled else recorded
    out = output_rate(settings, info)
    if interpolation.multiple is not None and made > HIGHEST_MOTION_FPS:
        raise ValueError(
            f"{interpolation.multiple:g}x of the recording's {_label(recorded)} fps is "
            f"{_label(made)} fps, more than Motionade can make ({HIGHEST_MOTION_FPS} fps). "
            "Lower the multiple."
        )
    if made < recorded:
        raise ValueError(
            f"Interpolated fps must be at least the recording's {_label(recorded)} fps. "
            "Raise Interpolated fps."
        )
    if pre_blend.enabled:
        blended = Fraction(pre_blend.fps)
        if blended > made:
            raise ValueError("Pre-blend can't blend to more frames than Interpolation makes.")
        if (made / blended).denominator != 1:
            raise ValueError(
                f"Interpolated fps ({_label(made)}) must be a whole multiple of Pre-blend's "
                f"{_label(blended)} fps."
            )
        if pre_blend.frames % 2 == 0 or pre_blend.frames > MOST_PRE_BLEND_FRAMES:
            raise ValueError("Frames per blend must be an odd number from 1 to 31.")
        if pre_blend.weighting not in PRE_BLEND_WEIGHTINGS:
            raise ValueError("Pre-blend's weighting must be Equal or Gaussian.")
    else:
        blended = made
    # a rate that doesn't divide evenly spaces the engine's windows unevenly, like blur does
    if blended < out:
        source = "Pre-blend's fps" if pre_blend.enabled else "Interpolated fps"
        raise ValueError(
            f"{source} ({_label(blended)}) must be at least the output frame rate "
            f"({_label(out)} fps)."
        )
    if blend.enabled:
        if blend.weighting not in BLEND_WEIGHTINGS:
            raise ValueError("This weighting isn't available in Frame blending yet.")
        if blend.gamma != 1:
            raise ValueError("Gamma other than 1 isn't available in Frame blending yet.")
        if len(blend.custom_weights) > MOST_FINAL_WEIGHTS:
            raise ValueError(f"Custom weights take at most {MOST_FINAL_WEIGHTS} numbers.")
    sharpening = settings.sharpening
    if sharpening.enabled and sharpening.when != "before_blending":
        raise ValueError("Sharpening after blending isn't available yet.")
    if info.width % 2 or info.height % 2:
        raise ValueError("Motionade needs an even width and height. Crop the video first.")
    if interpolation.half_size and (info.width % 4 or info.height % 4):
        raise ValueError(
            "Half-size analysis needs a width and height divisible by four. "
            "Turn it off or crop the video."
        )
    too_many = (
        "Frame blending would mix too many frames for one output frame. Lower the blur "
        "amount, or turn on Pre-blend to blend to fewer frames first."
    )
    try:
        first, weights = cfr_weights(blended, out, final_blending(blend))
    except ValueError as exc:
        raise ValueError(too_many) from exc
    if len(weights) > MOST_FINAL_WEIGHTS:
        raise ValueError(too_many)
    return Chain(
        source_rate=recorded,
        interpolation_rate=made,
        blend_rate=blended,
        output_rate=out,
        blend_frames=pre_blend.frames if pre_blend.enabled else 1,
        blend_curve=pre_blend.weighting if pre_blend.enabled else "equal",
        sharpen=sharpening.strength if sharpening.enabled else 0.0,
        final_first=first,
        final_weights=weights,
    )
