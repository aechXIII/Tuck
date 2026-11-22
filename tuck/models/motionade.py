"""Motionade's settings: the stages it runs a recording through, in work order.

Deduplication, Interpolation, Masking, Pre-blend, Frame blending and Sharpening, as the panels show
them, plus short-hold repair. Every stage is set by the user; Tuck builds in no recipe. A field
left as None follows what Speed and Tuning set, the way smoothie's InterFrame sets it, and says
so in the panel ("Set by Tuning"). The starting values are placeholders until Tuck's defaults are
measured on real 60 fps recordings.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any

SPEEDS = ("medium", "fast", "faster", "fastest")
TUNINGS = ("weak", "smooth", "film", "animation")
# SVP's own algorithm numbers
ALGORITHMS = (1, 2, 11, 13, 21, 23)
BLOCK_SIZES = (8, 16, 32)
# the weightings Pre-blend and Frame blending both offer. Gaussian is centered (blur's
# gaussian_sym); the newest and oldest ones are blur's gaussian and gaussian_reverse
WEIGHTINGS = (
    "equal",
    "vegas",
    "gaussian",
    "gaussian_newest",
    "gaussian_oldest",
    "triangular",
    "ascending",
    "descending",
)
SHARPEN_WHEN = ("before_blending", "after_blending")
# open-svpflow's dedup fills at most this many repeats in a row
MOST_REPEATS = 3
# interpolation and pre-blend rates, which run far above any output rate
LOWEST_MOTION_FPS = 1
HIGHEST_MOTION_FPS = 7200
# Interpolated fps typed as a multiple of the recording ("20x")
LOWEST_MULTIPLE = 1
HIGHEST_MULTIPLE = 120
LOWEST_OUTPUT_FPS = Fraction(1, 10)
HIGHEST_OUTPUT_FPS = Fraction(480)
MOST_AREAS = 32
MOST_STRING = 4096


def _number(value: object, name: str, low: float, high: float) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not low <= value <= high
    ):
        raise ValueError(f"{name} must be a number from {low:g} to {high:g}")
    return float(value)


def _whole(value: object, name: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} must be a whole number from {low} to {high}")
    return value


def _flag(value: object, name: str) -> bool:
    if type(value) is not bool:
        raise ValueError(f"{name} must be on or off")
    return value


def _choice(value: object, name: str, choices: tuple[str, ...]) -> str:
    if value not in choices:
        raise ValueError(f"Unknown {name}: {value!r}")
    return str(value)


def _object(raw: object, name: str, known: set[str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"{name} must be an object")
    unknown = raw.keys() - known
    if unknown:
        raise ValueError(f"Unknown {name} setting: {sorted(unknown)[0]}")
    return dict(raw)


@dataclass(frozen=True)
class Deduplication:
    """Repeated frames from the recording, replaced before the motion search."""

    enabled: bool = True
    # auto measures the repeats; custom uses blur's Threshold and Range
    mode: str = "auto"
    threshold: float = 0.001
    range: int = 2

    def __post_init__(self) -> None:
        _flag(self.enabled, "Deduplication")
        _choice(self.mode, "deduplication mode", ("auto", "custom"))
        _number(self.threshold, "Deduplication threshold", 0, 1)
        _whole(self.range, "Deduplication range", 1, MOST_REPEATS)

    def to_dict(self) -> dict[str, object]:
        return {
            "enabled": self.enabled,
            "mode": self.mode,
            "threshold": self.threshold,
            "range": self.range,
        }

    @classmethod
    def from_dict(cls, raw: object) -> Deduplication:
        return cls(**_object(raw, "deduplication", {"enabled", "mode", "threshold", "range"}))


@dataclass(frozen=True)
class SvpStrings:
    """SVP's own Super, Vectors and Smooth settings, used in place of the rows that make them."""

    super: str
    vectors: str
    smooth: str

    def __post_init__(self) -> None:
        for name in ("super", "vectors", "smooth"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip() or len(value) > MOST_STRING:
                raise ValueError(f"SVP's {name} string must have 1 to {MOST_STRING} characters")
            if "\x00" in value:
                raise ValueError(f"SVP's {name} string can't contain a null character")

    def to_dict(self) -> dict[str, object]:
        return {"super": self.super, "vectors": self.vectors, "smooth": self.smooth}

    @classmethod
    def from_dict(cls, raw: object) -> SvpStrings:
        return cls(**_object(raw, "SVP strings", {"super", "vectors", "smooth"}))


@dataclass(frozen=True)
class Interpolation:
    """The in-between frames, made by SVP at `fps`, or at `multiple` times the recording's rate
    when one is set, so a profile follows each clip's frame rate."""

    enabled: bool = True
    fps: int = 1200
    multiple: float | None = None
    speed: str = "medium"
    tuning: str = "weak"
    gpu: bool = True
    # None: what Speed and Tuning set
    block_size: int | None = None
    half_size: bool = False
    gpu_search: bool | None = None
    algorithm: int | None = None
    mask_area: int | None = None
    scene_blend: bool | None = None
    # set, it replaces every row above it but the frame rate
    manual: SvpStrings | None = None

    def __post_init__(self) -> None:
        _flag(self.enabled, "Interpolation")
        _whole(self.fps, "Interpolated fps", LOWEST_MOTION_FPS, HIGHEST_MOTION_FPS)
        if self.multiple is not None:
            _number(self.multiple, "The multiple", LOWEST_MULTIPLE, HIGHEST_MULTIPLE)
        _choice(self.speed, "speed", SPEEDS)
        _choice(self.tuning, "tuning", TUNINGS)
        _flag(self.gpu, "Use the graphics card")
        _flag(self.half_size, "Half-size analysis")
        if self.gpu_search is not None:
            _flag(self.gpu_search, "GPU search")
        if self.block_size is not None and self.block_size not in BLOCK_SIZES:
            raise ValueError("Block size must be 8, 16 or 32")
        if self.algorithm is not None and self.algorithm not in ALGORITHMS:
            raise ValueError("Unknown SVP algorithm")
        if self.mask_area is not None:
            _whole(self.mask_area, "Mask area", 0, 1000)
        if self.scene_blend is not None:
            _flag(self.scene_blend, "Blend at scene changes")
        if self.manual is not None and not isinstance(self.manual, SvpStrings):
            raise ValueError("Manual SVP strings must be SVP strings")

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "enabled": self.enabled,
            "fps": self.fps,
            **({"multiple": self.multiple} if self.multiple is not None else {}),
            "speed": self.speed,
            "tuning": self.tuning,
            "gpu": self.gpu,
            "half_size": self.half_size,
        }
        # what Speed and Tuning set is left out, so it follows them
        for name in ("block_size", "gpu_search", "algorithm", "mask_area", "scene_blend"):
            value = getattr(self, name)
            if value is not None:
                data[name] = value
        if self.manual is not None:
            data["manual"] = self.manual.to_dict()
        return data

    @classmethod
    def from_dict(cls, raw: object) -> Interpolation:
        data = _object(
            raw,
            "interpolation",
            {
                "enabled",
                "fps",
                "multiple",
                "speed",
                "tuning",
                "gpu",
                "block_size",
                "half_size",
                "gpu_search",
                "algorithm",
                "mask_area",
                "scene_blend",
                "manual",
            },
        )
        if data.get("manual") is not None:
            data["manual"] = SvpStrings.from_dict(data["manual"])
        return cls(**data)

    def made_rate(self, recorded: Fraction) -> Fraction:
        """The rate SVP makes frames at for a recording at `recorded` fps."""
        if self.multiple is None:
            return Fraction(self.fps)
        # 2.5x stays 5/2 rather than the float's long binary fraction
        return Fraction(self.multiple).limit_denominator(1000) * recorded


@dataclass(frozen=True)
class MaskArea:
    """A part of the picture that keeps the recorded frames, as shares of its width and height."""

    x: float
    y: float
    width: float
    height: float
    name: str = ""

    def __post_init__(self) -> None:
        for edge in ("x", "y", "width", "height"):
            _number(getattr(self, edge), f"Area {edge}", 0, 1)
        if self.width <= 0 or self.height <= 0:
            raise ValueError("An area needs a width and a height")
        if self.x + self.width > 1 + 1e-9 or self.y + self.height > 1 + 1e-9:
            raise ValueError("An area must stay inside the picture")
        if not isinstance(self.name, str) or len(self.name) > 60:
            raise ValueError("An area's name must have at most 60 characters")

    def to_dict(self) -> dict[str, object]:
        return {
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "name": self.name,
        }

    @classmethod
    def from_dict(cls, raw: object) -> MaskArea:
        return cls(**_object(raw, "area", {"x", "y", "width", "height", "name"}))


@dataclass(frozen=True)
class Masking:
    """What keeps recorded frames: the HUD the engine separates, and the areas drawn or loaded."""

    enabled: bool = False
    separate_hud: bool = False
    hud_limit: float = 6.0
    areas: tuple[MaskArea, ...] = ()
    # a mask picture, where black keeps the recorded frame
    mask_image: str = ""
    soft_edge: int = 8

    def __post_init__(self) -> None:
        _flag(self.enabled, "Masking")
        _flag(self.separate_hud, "Separate the HUD")
        _number(self.hud_limit, "The HUD limit", 0, 64)
        if not isinstance(self.areas, tuple) or len(self.areas) > MOST_AREAS:
            raise ValueError(f"Masking takes at most {MOST_AREAS} areas")
        if not all(isinstance(area, MaskArea) for area in self.areas):
            raise ValueError("Masking areas must be areas")
        if not isinstance(self.mask_image, str) or "\x00" in self.mask_image:
            raise ValueError("The mask image must be a path")
        _whole(self.soft_edge, "Soft edge", 0, 256)

    def to_dict(self) -> dict[str, object]:
        return {
            "enabled": self.enabled,
            "separate_hud": self.separate_hud,
            "hud_limit": self.hud_limit,
            "areas": [area.to_dict() for area in self.areas],
            "mask_image": self.mask_image,
            "soft_edge": self.soft_edge,
        }

    @classmethod
    def from_dict(cls, raw: object) -> Masking:
        data = _object(
            raw,
            "masking",
            {"enabled", "separate_hud", "hud_limit", "areas", "mask_image", "soft_edge"},
        )
        areas = data.get("areas", [])
        if not isinstance(areas, list):
            raise ValueError("Masking areas must be an array")
        data["areas"] = tuple(MaskArea.from_dict(area) for area in areas)
        return cls(**data)


@dataclass(frozen=True)
class PreBlend:
    """The made frames blended down to `fps` before Frame blending finishes the job."""

    enabled: bool = False
    fps: int = 900
    frames: int = 9
    weighting: str = "gaussian"

    def __post_init__(self) -> None:
        _flag(self.enabled, "Pre-blend")
        _whole(self.fps, "Blend to (fps)", LOWEST_MOTION_FPS, HIGHEST_MOTION_FPS)
        _whole(self.frames, "Frames per blend", 1, 255)
        _choice(self.weighting, "pre-blend weighting", WEIGHTINGS)

    def to_dict(self) -> dict[str, object]:
        return {
            "enabled": self.enabled,
            "fps": self.fps,
            "frames": self.frames,
            "weighting": self.weighting,
        }

    @classmethod
    def from_dict(cls, raw: object) -> PreBlend:
        return cls(**_object(raw, "pre-blend", {"enabled", "fps", "frames", "weighting"}))


@dataclass(frozen=True)
class OutputRate:
    """The exported frame rate, kept exact (59.94 is 60000/1001)."""

    num: int
    den: int = 1

    def __post_init__(self) -> None:
        if type(self.num) is not int or type(self.den) is not int or self.num <= 0 or self.den <= 0:
            raise ValueError("The output frame rate must be a positive fraction")
        if max(self.num, self.den) > 2_147_483_647:
            raise ValueError("The output frame rate is too precise")
        rate = Fraction(self.num, self.den)
        if not LOWEST_OUTPUT_FPS <= rate <= HIGHEST_OUTPUT_FPS:
            raise ValueError("The output frame rate must be from 0.1 to 480 fps")
        object.__setattr__(self, "num", rate.numerator)
        object.__setattr__(self, "den", rate.denominator)

    @property
    def fps(self) -> float:
        return self.num / self.den

    def to_dict(self) -> dict[str, object]:
        return {"num": self.num, "den": self.den}

    @classmethod
    def from_dict(cls, raw: object) -> OutputRate:
        return cls(**_object(raw, "output frame rate", {"num", "den"}))


@dataclass(frozen=True)
class Blend:
    """Frame blending: the motion blur, and the frame rate of the file. It sets the file's rate
    even when off, so Video only says "Set by Frame blending"."""

    enabled: bool = True
    # None keeps the recording's own rate
    rate: OutputRate | None = None
    amount: float = 1.0
    weighting: str = "equal"
    gamma: float = 1.0
    custom_weights: tuple[float, ...] = ()

    def __post_init__(self) -> None:
        _flag(self.enabled, "Frame blending")
        if self.rate is not None and not isinstance(self.rate, OutputRate):
            raise ValueError("The output frame rate must be a frame rate")
        _number(self.amount, "Blur amount", 0, 16)
        _choice(self.weighting, "blend weighting", WEIGHTINGS)
        _number(self.gamma, "Gamma", 0.1, 10)
        if not isinstance(self.custom_weights, tuple) or len(self.custom_weights) > 255:
            raise ValueError("Custom weights take at most 255 numbers")
        for weight in self.custom_weights:
            _number(weight, "A custom weight", 0, 1000)
        if self.custom_weights and sum(self.custom_weights) <= 0:
            raise ValueError("Custom weights need a weight above 0")

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "enabled": self.enabled,
            "amount": self.amount,
            "weighting": self.weighting,
            "gamma": self.gamma,
            "custom_weights": list(self.custom_weights),
        }
        if self.rate is not None:
            data["rate"] = self.rate.to_dict()
        return data

    @classmethod
    def from_dict(cls, raw: object) -> Blend:
        data = _object(
            raw,
            "frame blending",
            {"enabled", "rate", "amount", "weighting", "gamma", "custom_weights"},
        )
        if data.get("rate") is not None:
            data["rate"] = OutputRate.from_dict(data["rate"])
        weights = data.get("custom_weights", [])
        if not isinstance(weights, list):
            raise ValueError("Custom weights must be an array")
        data["custom_weights"] = tuple(weights)
        return cls(**data)


@dataclass(frozen=True)
class Sharpening:
    enabled: bool = False
    strength: float = 0.35
    when: str = "before_blending"

    def __post_init__(self) -> None:
        _flag(self.enabled, "Sharpening")
        _number(self.strength, "Sharpening strength", 0, 1)
        _choice(self.when, "time to sharpen", SHARPEN_WHEN)

    def to_dict(self) -> dict[str, object]:
        return {"enabled": self.enabled, "strength": self.strength, "when": self.when}

    @classmethod
    def from_dict(cls, raw: object) -> Sharpening:
        return cls(**_object(raw, "sharpening", {"enabled", "strength", "when"}))


@dataclass(frozen=True)
class HoldRepair:
    """Short-hold repair: a frame the capture held for one refresh too long, timed again."""

    enabled: bool = False
    max_gap_ms: float = 1000 / 30

    def __post_init__(self) -> None:
        _flag(self.enabled, "Short-hold repair")
        _number(self.max_gap_ms, "The longest hold to repair", 1, 100)

    def to_dict(self) -> dict[str, object]:
        return {"enabled": self.enabled, "max_gap_ms": self.max_gap_ms}

    @classmethod
    def from_dict(cls, raw: object) -> HoldRepair:
        return cls(**_object(raw, "short-hold repair", {"enabled", "max_gap_ms"}))


MOTIONADE_SCHEMA = 1


@dataclass(frozen=True)
class MotionadeSettings:
    deduplication: Deduplication = field(default_factory=Deduplication)
    interpolation: Interpolation = field(default_factory=Interpolation)
    masking: Masking = field(default_factory=Masking)
    pre_blend: PreBlend = field(default_factory=PreBlend)
    blend: Blend = field(default_factory=Blend)
    sharpening: Sharpening = field(default_factory=Sharpening)
    hold_repair: HoldRepair = field(default_factory=HoldRepair)

    def __post_init__(self) -> None:
        for name, kind in (
            ("deduplication", Deduplication),
            ("interpolation", Interpolation),
            ("masking", Masking),
            ("pre_blend", PreBlend),
            ("blend", Blend),
            ("sharpening", Sharpening),
            ("hold_repair", HoldRepair),
        ):
            if not isinstance(getattr(self, name), kind):
                raise ValueError(f"Motionade's {name.replace('_', ' ')} has the wrong shape")
        interpolation, pre_blend = self.interpolation, self.pre_blend
        # a multiple's rate depends on the recording, so the chain checks that one
        if (
            interpolation.enabled
            and interpolation.multiple is None
            and pre_blend.enabled
            and pre_blend.fps > interpolation.fps
        ):
            raise ValueError("Pre-blend can't blend to more frames than Interpolation makes")

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": MOTIONADE_SCHEMA,
            "deduplication": self.deduplication.to_dict(),
            "interpolation": self.interpolation.to_dict(),
            "masking": self.masking.to_dict(),
            "pre_blend": self.pre_blend.to_dict(),
            "blend": self.blend.to_dict(),
            "sharpening": self.sharpening.to_dict(),
            "hold_repair": self.hold_repair.to_dict(),
        }

    @classmethod
    def from_dict(cls, raw: object) -> MotionadeSettings:
        data = _object(
            raw,
            "Motionade",
            {
                "schema_version",
                "deduplication",
                "interpolation",
                "masking",
                "pre_blend",
                "blend",
                "sharpening",
                "hold_repair",
            },
        )
        version = data.pop("schema_version", MOTIONADE_SCHEMA)
        if type(version) is not int or version > MOTIONADE_SCHEMA:
            raise ValueError("These Motionade settings come from a newer Tuck")
        parts: dict[str, Any] = {}
        for name, kind in (
            ("deduplication", Deduplication),
            ("interpolation", Interpolation),
            ("masking", Masking),
            ("pre_blend", PreBlend),
            ("blend", Blend),
            ("sharpening", Sharpening),
            ("hold_repair", HoldRepair),
        ):
            if name in data:
                parts[name] = kind.from_dict(data[name])
        return cls(**parts)
