"""Motionade settings from a smoothie-rs recipe, a blur config or a Tuck export.

Both tools blend a whole, odd number of made frames for each output frame, with weights drawn
once per frame. Frame blending gets those weights as its custom weights, and a blur amount that
gives each weight exactly one frame, so an import blends the way the tool did. What Tuck can't do
yet is turned off or set to the closest value, and each such change is listed for the card.
"""

from __future__ import annotations

import json
import math
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from ..models.motionade import (
    HIGHEST_MOTION_FPS,
    HIGHEST_MULTIPLE,
    HIGHEST_OUTPUT_FPS,
    LOWEST_MULTIPLE,
    Blend,
    Deduplication,
    Interpolation,
    MotionadeSettings,
    OutputRate,
    SvpStrings,
)
from ..probe import ProbeTimeout, format_tags
from .chain import MOST_FINAL_WEIGHTS
from .comment import settings_from_comment

# a recipe or config is a few kilobytes; anything far bigger isn't one
LARGEST_FILE = 256 * 1024
NOT_SETTINGS = "isn't a smoothie recipe or a blur config."

_YES = {"yes", "y", "true", "on", "1"}
_NO = {"no", "n", "false", "off", "0", "0.0", "", "none", "null"}


@dataclass(frozen=True)
class Imported:
    source: str
    settings: MotionadeSettings
    # what Tuck changed, in words for the card
    changes: tuple[str, ...]


def read_settings_file(path: Path) -> Imported:
    """The settings in a smoothie recipe, a blur config or a Tuck export. Errors name the file."""
    if path.suffix.lower() == ".mp4":
        return _from_export(path)
    try:
        if path.stat().st_size > LARGEST_FILE:
            raise ValueError(f"{path.name} {NOT_SETTINGS}")
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        raise ValueError(f"Couldn't read {path.name}.") from exc
    try:
        return import_settings(text)
    except ValueError as exc:
        if str(exc) == NOT_SETTINGS:
            raise ValueError(f"{path.name} {NOT_SETTINGS}") from exc
        raise


def _from_export(path: Path) -> Imported:
    # Motionade exports are always MP4s, and Tuck wrote the settings itself, so nothing changes
    try:
        comment = format_tags(path).get("comment", "")
    except (OSError, ProbeTimeout, subprocess.CalledProcessError, ValueError) as exc:
        raise ValueError(f"Couldn't read {path.name}.") from exc
    return Imported("tuck", settings_from_comment(comment, path.name), ())


def import_settings(text: str) -> Imported:
    """The contents decide what a file is: a recipe is a plain `.ini` like many others."""
    if re.match(r"\s*\[blur v", text, re.IGNORECASE):
        return _from_blur(_blur_values(text))
    sections = _smoothie_sections(text)
    if "interpolation" in sections or "frame blending" in sections:
        return _from_smoothie(sections)
    raise ValueError(NOT_SETTINGS)


# ---- shared: weights and blending -----------------------------------------------------------


def _normalize(weights: list[float]) -> list[float]:
    if min(weights) < 0:
        weights = [w - min(weights) + 1 for w in weights]
    total = sum(weights)
    return [w / total for w in weights]


def _scale_range(n: int, start: float, end: float) -> list[float]:
    if n <= 1:
        return [start] * n
    return [start + i * (end - start) / (n - 1) for i in range(n)]


def _gaussian(
    n: int, mean: float = 2, std_dev: float = 1, bound: tuple[float, float] = (0, 2)
) -> list[float]:
    return _normalize(
        [math.exp(-((x - mean) ** 2) / (2 * std_dev**2)) for x in _scale_range(n, *bound)]
    )


def _gaussian_sym(n: int, std_dev: float = 1, bound: tuple[float, float] = (0, 2)) -> list[float]:
    widest = max(abs(bound[0]), abs(bound[1]))
    return _gaussian(n, 0, std_dev, (-widest, widest))


def _pyramid(n: int) -> list[float]:
    half = (n - 1) / 2
    return _normalize([half - abs(i - half) + 1 for i in range(n)])


def _divide(n: int, weights: list[float]) -> list[float]:
    """A short list stretched to n frames, the way both tools stretch custom weights."""
    return _normalize([weights[int(x)] for x in _scale_range(n, 0, len(weights) - 0.1)])


# what each tool's weighting name looks like in Tuck's menu, for a reader of the panel
_NAMED = {
    "equal": "equal",
    "vegas": "vegas",
    "gaussian_sym": "gaussian",
    "gaussian": "gaussian_newest",
    "gaussian_reverse": "gaussian_oldest",
    "pyramid": "triangular",
    "ascending": "ascending",
    "descending": "descending",
}


def _blend(
    enabled: bool,
    made: Fraction | None,
    out: Fraction,
    weights_for: Callable[[Fraction, Fraction], list[float]],
    weighting: str,
    changes: list[str],
) -> Blend:
    """Frame blending that gives each of the tool's weights exactly one made frame."""
    if out > HIGHEST_OUTPUT_FPS:
        changes.append(
            f"Frame blending's {_label(out)} fps is more than Tuck exports, so it blends to "
            f"{_label(HIGHEST_OUTPUT_FPS)} fps."
        )
        out = HIGHEST_OUTPUT_FPS
    rate = OutputRate(out.numerator, out.denominator)
    weights = weights_for(made, out) if made is not None else None
    named = _NAMED.get(weighting, "equal")
    if not enabled:
        return Blend(enabled=False, rate=rate, weighting=named)
    if made is None or weights is None:
        # the frame count depends on the recording, so Tuck's own blur stands in
        changes.append(
            "Frame blending follows the recording's frame rate here, so its blur is close, "
            "not exact."
        )
        return Blend(rate=rate, weighting=named)
    if len(weights) > MOST_FINAL_WEIGHTS:
        changes.append(
            f"Frame blending mixes {len(weights)} frames, more than Tuck's "
            f"{MOST_FINAL_WEIGHTS}, so its blur is shorter."
        )
        return Blend(
            rate=rate, amount=min(16.0, float(MOST_FINAL_WEIGHTS * out / made)), weighting=named
        )
    if len(weights) == 1:
        return Blend(rate=rate, amount=0.0, weighting=named)
    amount = float(len(weights) * out / made)
    return Blend(
        rate=rate,
        amount=amount,
        weighting=named,
        custom_weights=tuple(round(w * 1_000_000) / 1_000_000 for w in weights),
    )


def _label(rate: Fraction) -> str:
    return str(rate.numerator) if rate.denominator == 1 else f"{float(rate):.3f}".rstrip("0")


def _interpolated(value: str, changes: list[str], tool: str) -> tuple[int, float | None]:
    """Interpolated fps as a rate ("1200") or a multiple of the recording ("5x")."""
    text = value.strip().lower()
    if text.endswith("x") or text.startswith("x"):
        multiple = float(text.strip("x").strip())
        if not LOWEST_MULTIPLE <= multiple <= HIGHEST_MULTIPLE:
            raise ValueError(
                f"The {tool} file asks for {text} interpolation, which Tuck can't make."
            )
        return 1200, multiple
    rate = int(float(text))
    if rate > HIGHEST_MOTION_FPS:
        changes.append(f"Interpolated fps is {HIGHEST_MOTION_FPS}, the most Tuck makes.")
        rate = HIGHEST_MOTION_FPS
    return max(1, rate), None


# ---- smoothie-rs ----------------------------------------------------------------------------

# smoothie's own defaults.ini, for the keys a recipe leaves out
_SMOOTHIE_DEFAULTS = {
    "interpolation": {
        "enabled": "no",
        "masking": "no",
        "fps": "1920",
        "speed": "medium",
        "tuning": "weak",
        "algorithm": "23",
        "block size": "auto",
        "use gpu": "no",
        "area": "",
    },
    "frame blending": {
        "enabled": "no",
        "fps": "60",
        "intensity": "1.0",
        "weighting": "equal",
        "bright blend": "no",
    },
    "flowblur": {"enabled": "no"},
    "artifact masking": {"enabled": "no"},
    "miscellaneous": {"dedup threshold": "0.0"},
    "timescale": {"in": "1.0", "out": "1.0"},
    "color grading": {"enabled": "no"},
    "lut": {"enabled": "no"},
    "pre-interp": {"enabled": "no"},
}


def _smoothie_sections(text: str) -> dict[str, dict[str, str]]:
    sections: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            current = sections.setdefault(line[1:-1].strip().lower(), {})
            continue
        if current is not None and ":" in line:
            key, _, value = line.partition(":")
            current[key.strip().lower()] = value.strip()
    return sections


def _yes(value: str) -> bool:
    return value.strip().lower() in _YES


def _from_smoothie(read: dict[str, dict[str, str]]) -> Imported:
    def get(section: str, key: str) -> str:
        return read.get(section, {}).get(key, _SMOOTHIE_DEFAULTS[section][key])

    changes: list[str] = []
    enabled = _yes(get("interpolation", "enabled"))
    fps, multiple = _interpolated(get("interpolation", "fps"), changes, "smoothie")
    speed = get("interpolation", "speed").lower()
    tuning = get("interpolation", "tuning").lower()
    block = get("interpolation", "block size").lower()
    area = get("interpolation", "area").lower()
    interpolation = Interpolation(
        enabled=enabled,
        fps=fps,
        multiple=multiple,
        speed=speed if speed in ("medium", "fast", "faster", "fastest") else "medium",
        tuning=tuning if tuning in ("weak", "smooth", "film", "animation") else "weak",
        gpu=_yes(get("interpolation", "use gpu")),
        # smoothie searches exactly
        gpu_search=False,
        block_size=int(block) if block in ("8", "16", "32") else None,
        # smoothie always passes the recipe's algorithm over Tuning's
        algorithm=int(get("interpolation", "algorithm")),
        mask_area=None if area in _NO else int(float(area)),
    )

    made = None if multiple is not None else Fraction(fps) if enabled else None
    blending = read.get("frame blending", {})
    out = Fraction(blending.get("fps", "60").strip() or "60")
    intensity = float(blending.get("intensity", "1.0") or "1")
    weighting = (blending.get("weighting", "equal") or "equal").strip()

    def weights(made: Fraction, rate: Fraction) -> list[float]:
        return _smoothie_weights(made, rate, intensity, weighting)

    blend = _blend(
        _yes(get("frame blending", "enabled")),
        made,
        out,
        weights,
        weighting.split(";")[0].lower(),
        changes,
    )
    if _yes(get("frame blending", "bright blend")):
        changes.append("Bright blend isn't in Tuck yet, so it's off.")

    threshold = get("miscellaneous", "dedup threshold").lower()
    if threshold in _NO or (threshold not in _YES and float(threshold) <= 0):
        dedup = Deduplication(enabled=False)
    else:
        value = 0.001 if threshold in _YES else float(threshold)
        dedup = Deduplication(enabled=True, mode="custom", threshold=min(1.0, value))
        changes.append("Deduplication fills repeats Tuck's own way, at the recipe's threshold.")

    for section, words in (
        ("pre-interp", "RIFE pre-interpolation isn't in Tuck yet, so it's off."),
        ("flowblur", "Flowblur isn't in Tuck yet, so it's off."),
        ("artifact masking", "Masking isn't in Tuck yet, so it's off."),
        ("color grading", "Color grading isn't in Tuck yet, so it's off."),
        ("lut", "The recipe's LUT isn't imported. Choose it in Color LUT."),
    ):
        if _yes(get(section, "enabled")):
            changes.append(words)
    if float(get("timescale", "in") or 1) != 1 or float(get("timescale", "out") or 1) != 1:
        changes.append("Timescale isn't in Tuck yet, so the video keeps its speed.")

    settings = MotionadeSettings(deduplication=dedup, interpolation=interpolation, blend=blend)
    return Imported("smoothie", settings, tuple(changes))


def _smoothie_weights(
    made: Fraction, out: Fraction, intensity: float, weighting: str
) -> list[float]:
    """smoothie's `parse_weights2`: frames rounded from the made rate, odd, then the curve."""
    made_fps = round(made)
    out_fps = int(out)
    parts = [p for p in weighting.replace(" ", "").split(";") if p]
    name, options = parts[0].lower() if parts else "equal", parts[1:]
    if name == "vegas":
        factor = int(made_fps / out_fps * intensity)
        if factor <= 1:
            return [1.0]
        count = factor + (1 - factor % 2)
        return _normalize([1.0] + [2.0] * (count - 2) + [1.0] if factor % 2 == 0 else [1.0] * count)
    count = round(made_fps / out_fps * intensity)
    if count <= 1:
        return [1.0]
    if count % 2 == 0:
        count += 1
    params = _options(options)
    return _curve(name, count, params, "smoothie")


# ---- blur -----------------------------------------------------------------------------------

# blur 2.45's settings when `advanced` is off, which its own config file also writes out
_BLUR_DEFAULTS = {
    "blur": "true",
    "blur amount": "1",
    "blur output fps": "60",
    "blur weighting": "equal",
    "blur gamma": "1",
    "interpolate": "true",
    "interpolated fps": "1200",
    "interpolation method": "svp",
    "pre-interpolate": "false",
    "deduplicate": "true",
    "deduplicate method": "svp",
    "gpu interpolation": "true",
    "timescale": "false",
    "input timescale": "1",
    "output timescale": "1",
    "filters": "false",
    "advanced": "false",
    "deduplicate range": "2",
    "deduplicate threshold": "0.001",
    "blur weighting gaussian std dev": "1",
    "blur weighting gaussian mean": "2",
    "blur weighting gaussian bound": "[0,2]",
    "svp interpolation preset": "weak",
    "svp interpolation algorithm": "13",
    "interpolation block size": "8",
    "interpolation mask area": "0",
    "manual svp": "false",
    "super string": "",
    "vectors string": "",
    "smooth string": "",
}
# read only when the config turns `advanced` on, as blur does
_BLUR_ADVANCED = {
    "deduplicate range",
    "deduplicate threshold",
    "blur weighting gaussian std dev",
    "blur weighting gaussian mean",
    "blur weighting gaussian bound",
    "svp interpolation preset",
    "svp interpolation algorithm",
    "interpolation block size",
    "interpolation mask area",
    "manual svp",
    "super string",
    "vectors string",
    "smooth string",
}


def _blur_values(text: str) -> dict[str, str]:
    read: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("[", "-", "#")) or ":" not in line:
            continue
        key, _, value = line.partition(":")
        read[key.strip().lower()] = value.strip()
    advanced = read.get("advanced", "false").lower() == "true"
    values = dict(_BLUR_DEFAULTS)
    for key, value in read.items():
        if key in _BLUR_ADVANCED and not advanced:
            continue
        values[key] = value
    return values


def _from_blur(values: dict[str, str]) -> Imported:
    def on(key: str) -> bool:
        return values[key].strip().lower() == "true"

    changes: list[str] = []
    interpolating = on("interpolate") and values["interpolation method"].strip().lower() != "rife"
    if on("interpolate") and not interpolating:
        changes.append("RIFE isn't in Tuck yet, so SVP makes the frames.")
    fps, multiple = _interpolated(values["interpolated fps"], changes, "blur")
    gpu = on("gpu interpolation")
    if on("manual svp") and values["super string"].strip():
        manual = SvpStrings(
            values["super string"].strip(),
            values["vectors string"].strip(),
            _without_rate(values["smooth string"]),
        )
    else:
        manual = _blur_strings(values, gpu)
    interpolation = Interpolation(
        enabled=on("interpolate"),
        fps=fps,
        multiple=multiple,
        gpu=gpu,
        gpu_search=False,
        manual=manual,
    )

    made = None if multiple is not None or not on("interpolate") else Fraction(fps)
    out = Fraction(values["blur output fps"].strip() or "60")
    amount = Fraction(values["blur amount"].strip() or "1")
    weighting = values["blur weighting"].strip()

    def weights(made: Fraction, rate: Fraction) -> list[float]:
        return _blur_weights(made, rate, amount, weighting, values)

    name = weighting.lower() if weighting.lower() in _NAMED else "equal"
    blend = _blend(on("blur"), made, out, weights, name, changes)
    if float(values["blur gamma"] or 1) != 1:
        changes.append("Gamma other than 1 isn't in Tuck yet, so it's 1.")

    if on("deduplicate"):
        wanted = int(float(values["deduplicate range"]))
        dedup = Deduplication(
            enabled=True,
            mode="custom",
            threshold=min(1.0, float(values["deduplicate threshold"])),
            range=max(1, min(3, wanted)) if wanted > 0 else 3,
        )
        if wanted != 3:
            changes.append(
                "Deduplication replaces up to 3 repeats in a row, Tuck's only range for now."
            )
    else:
        dedup = Deduplication(enabled=False)

    if on("pre-interpolate"):
        changes.append("RIFE pre-interpolation isn't in Tuck yet, so it's off.")
    if on("timescale"):
        changes.append("Timescale isn't in Tuck yet, so the video keeps its speed.")
    if on("filters"):
        changes.append("Brightness, saturation and contrast aren't in Tuck yet, so they're off.")

    settings = MotionadeSettings(deduplication=dedup, interpolation=interpolation, blend=blend)
    return Imported("blur", settings, tuple(changes))


def _blur_weights(
    made: Fraction, out: Fraction, amount: Fraction, weighting: str, values: dict[str, str]
) -> list[float]:
    """blur 2.45: the frame gap and count are cut to whole numbers, then made odd."""
    gap = int(float(made) / float(out))
    count = int(gap * float(amount))
    if count <= 0:
        return [1.0]
    if count % 2 == 0:
        count += 1
    name = weighting.lower()
    if name in ("vegas", "equal"):
        # blur draws Vegas on the odd count, where it is all ones
        return [1 / count] * count
    params: dict[str, object] = {}
    if name in ("gaussian", "gaussian_reverse", "gaussian_sym"):
        params["std_dev"] = float(values["blur weighting gaussian std dev"])
        params["bound"] = json.loads(values["blur weighting gaussian bound"])
        if name != "gaussian_sym":
            params["mean"] = float(values["blur weighting gaussian mean"])
    return _curve(name, count, params, "blur")


def _blur_strings(values: dict[str, str], gpu: bool) -> SvpStrings:
    """blur 2.45's `generate_svp_strings`, with overlap 0 as blur calls it; Tuck sets the rate."""
    preset = values["svp interpolation preset"].strip().lower()
    vectors: dict[str, object] = {
        "block": {"w": int(float(values["interpolation block size"])), "overlap": 0}
    }
    if preset == "weak":
        vectors["main"] = {
            "search": {
                "distance": 0,
                "coarse": {"distance": -1, "trymany": True, "bad": {"sad": 2000}},
            }
        }
    elif preset in ("film", "smooth", "animation"):
        vectors["main"] = {"search": {"distance": 0, "coarse": {"distance": -10}}}
    smooth = {
        "algo": int(float(values["svp interpolation algorithm"])),
        "mask": {"area": int(float(values["interpolation mask area"])), "area_sharp": 1.2},
        "scene": {"blend": False, "mode": 0, "limits": {"blocks": 9999999}},
    }
    return SvpStrings(json.dumps({"pel": 1, "gpu": gpu}), json.dumps(vectors), json.dumps(smooth))


def _without_rate(smooth: str) -> str:
    # Tuck sets the rate from Interpolated fps, as blur does when the string has none
    try:
        parsed = json.loads(smooth)
    except json.JSONDecodeError as exc:
        raise ValueError("The blur config's smooth string isn't valid JSON.") from exc
    if isinstance(parsed, dict):
        parsed.pop("rate", None)
    return json.dumps(parsed)


# ---- curves named in either tool ------------------------------------------------------------


def _options(options: list[str]) -> dict[str, object]:
    params: dict[str, object] = {}
    for option in options:
        key, _, value = option.partition("=")
        try:
            params[key.strip()] = json.loads(value.strip())
        except json.JSONDecodeError as exc:
            raise ValueError(f"The weighting option {option} can't be read.") from exc
    return params


_CURVES: dict[str, Callable[..., list[float]]] = {
    "equal": lambda n: [1 / n] * n,
    "ascending": lambda n: _normalize([float(i) for i in range(1, n + 1)]),
    "descending": lambda n: _normalize([float(i) for i in range(n, 0, -1)]),
    "pyramid": _pyramid,
}


def _curve(name: str, count: int, params: dict[str, object], tool: str) -> list[float]:
    try:
        if name.startswith("[") or "," in name:
            listed = json.loads(name if name.startswith("[") else f"[{name}]")
            return _divide(count, [float(w) for w in listed])
        if name in _CURVES:
            return _CURVES[name](count)
        if name in ("gaussian", "gaussian_sym", "gaussian_reverse"):
            bound = params.get("bound", [0, 2])
            if not isinstance(bound, (list, tuple)) or len(bound) < 2:
                raise ValueError("bound")
            low, high = _number(bound[0]), _number(bound[1])
            std_dev = _number(params.get("std_dev", 1))
            if name == "gaussian_sym":
                return _gaussian_sym(count, std_dev, (low, high))
            weights = _gaussian(count, _number(params.get("mean", 2)), std_dev, (low, high))
            return weights[::-1] if name == "gaussian_reverse" else weights
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f"The {tool} weighting {name} can't be read.") from exc
    raise ValueError(f"The {tool} weighting {name} isn't one Tuck knows.")


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("number")
    return float(value)
