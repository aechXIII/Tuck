"""SVP's Super, Vectors and Smooth settings for Motionade's Interpolation stage.

Speed and Tuning make them the way smoothie's InterFrame does, so a recipe imported from smoothie
renders the same; a row the user set replaces what they chose. Manual strings are used as they
are, except for the frame rate and the GPU queues, which Tuck owns.
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from fractions import Fraction

from ..models.motionade import Interpolation

# the engine's own "unrecognized" for a non-8-bit or optical-flow source is silent; Tuck refuses
# those sources before this point, so dedup always applies
_KEY = re.compile(r"([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:")


def parse_svp(text: str) -> dict[str, object]:
    """SVP's option text as an object: JSON, or smoothie's form with bare keys."""
    try:
        value = json.loads(_KEY.sub(r'\1"\2":', text.strip()))
    except json.JSONDecodeError as exc:
        raise ValueError(f"SVP couldn't read this setting: {text[:60]}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"An SVP setting must be an object in braces: {text[:60]}")
    return value


def svp_options(
    interpolation: Interpolation,
    rate: Fraction,
    *,
    gpu_queues: int,
    dedup: float | None,
) -> tuple[dict[str, object], dict[str, object], dict[str, object]]:
    """Super, Vectors and Smooth for this export, at `rate` frames a second."""
    if interpolation.manual is not None:
        super_options = parse_svp(interpolation.manual.super)
        vectors = parse_svp(interpolation.manual.vectors)
        smooth = parse_svp(interpolation.manual.smooth)
    else:
        super_options = _super(interpolation)
        vectors = _vectors(interpolation)
        smooth = _smooth(interpolation)
    smooth["rate"] = {"num": rate.numerator, "den": rate.denominator, "abs": True}
    if super_options.get("gpu", 0):
        smooth["gpu_qn"] = gpu_queues
    if dedup is not None:
        smooth["dedup"] = dedup
    return super_options, vectors, smooth


def _super(interpolation: Interpolation) -> dict[str, object]:
    options: dict[str, object] = {}
    if interpolation.speed in ("fast", "faster", "fastest"):
        options["pel"] = 1
    options["gpu"] = 1 if interpolation.gpu else 0
    return options


def block_size(interpolation: Interpolation) -> int:
    """The block size, set by the row or by Speed and Tuning."""
    if interpolation.block_size is not None:
        return interpolation.block_size
    speed, tuning = interpolation.speed, interpolation.tuning
    if tuning == "animation" or speed == "fastest":
        return 32
    if speed in ("fast", "faster") or not interpolation.gpu:
        return 16
    return 8


def _vectors(interpolation: Interpolation) -> dict[str, object]:
    speed, tuning = interpolation.speed, interpolation.tuning
    overlap = (
        0
        if tuning == "animation" or speed == "fastest"
        else 1
        if speed == "faster" and interpolation.gpu
        else 2
    )
    bad = {"sad": 2000}
    refine: list[dict[str, object]] | None
    if tuning == "animation":
        search: dict[str, object] = {
            "coarse": {"type": 2, "distance": -6, "satd": False},
            "distance": 0,
            "bad": bad,
        }
        refine = None
    else:
        coarse: dict[str, object] = (
            {"distance": -1, "trymany": True} if tuning == "weak" else {"distance": -10}
        )
        coarse["bad"] = bad
        search = {"coarse": coarse} if speed == "faster" else {"distance": 0, "coarse": coarse}
        refine = (
            None
            if speed in ("faster", "fastest")
            else [{"thsad": 250, "search": {"distance": -1, "satd": True}}]
            if tuning == "weak"
            else [{"thsad": 250}]
        )
    vectors: dict[str, object] = {
        "block": {"w": block_size(interpolation), "overlap": overlap},
        "main": {"search": search},
    }
    if refine is not None:
        vectors["refine"] = refine
    if gpu_search(interpolation):
        vectors["exact"] = False
    return vectors


def gpu_search(interpolation: Interpolation) -> bool:
    """The motion search takes the engine's shortcuts (`exact:false`) and runs on the graphics card.
    Speed sets it for Medium only: at 1440p on an RTX 4080 SUPER it made Medium exports 8 to 17%
    faster and changed the pictures about as much as one more NVENC encode does, while Fast was 4%
    slower and Faster and Fastest gained nothing. Animation has no refining search and wasn't
    measured. smoothie and blur search exactly, so their imports turn it off."""
    if not interpolation.gpu:
        return False
    if interpolation.gpu_search is not None:
        return interpolation.gpu_search
    return interpolation.speed == "medium" and interpolation.tuning != "animation"


def algorithm(interpolation: Interpolation) -> int:
    if interpolation.algorithm is not None:
        return interpolation.algorithm
    return {"animation": 2, "smooth": 23}.get(interpolation.tuning, 13)


def mask_area(interpolation: Interpolation) -> int:
    if interpolation.mask_area is not None:
        return interpolation.mask_area
    return 150 if interpolation.tuning == "smooth" else 0


def scene_blend(interpolation: Interpolation) -> bool:
    if interpolation.scene_blend is not None:
        return interpolation.scene_blend
    return interpolation.tuning == "weak"


def _smooth(interpolation: Interpolation) -> dict[str, object]:
    tuning = interpolation.tuning
    smooth: dict[str, object] = {}
    if interpolation.gpu:
        smooth["gpuid"] = 0
    smooth["algo"] = algorithm(interpolation)
    mask: dict[str, object] = {}
    # smoothie leaves cover out for its Animation and Smooth tunings unless the algorithm is chosen
    if interpolation.algorithm is not None or tuning not in ("animation", "smooth"):
        mask["cover"] = 80
    mask["area"] = mask_area(interpolation)
    mask["area_sharp"] = 1.2
    smooth["mask"] = mask
    scene: dict[str, object] = {"blend": scene_blend(interpolation), "mode": 0}
    if tuning == "weak":
        scene["limits"] = {"blocks": 50}
    smooth["scene"] = scene
    return smooth


def set_by(interpolation: Interpolation) -> dict[str, object]:
    """What Speed and Tuning set for each row the user hasn't, and which of them set it, for the
    panel's "Set by Tuning · 13"."""
    block_from = "Tuning" if interpolation.tuning == "animation" else "Speed"
    return {
        "block_size": {
            "value": block_size(replace(interpolation, block_size=None)),
            "by": block_from,
        },
        "gpu_search": {
            "value": gpu_search(replace(interpolation, gpu_search=None)),
            "by": "Speed",
        },
        "algorithm": {"value": algorithm(replace(interpolation, algorithm=None)), "by": "Tuning"},
        "mask_area": {"value": mask_area(replace(interpolation, mask_area=None)), "by": "Tuning"},
        "scene_blend": {
            "value": scene_blend(replace(interpolation, scene_blend=None)),
            "by": "Tuning",
        },
    }


def made_strings(interpolation: Interpolation, rate: Fraction) -> dict[str, str]:
    """Super, Vectors and Smooth as these rows make them, where manual strings start from."""
    plain = replace(interpolation, manual=None)
    super_options, vectors, smooth = svp_options(plain, rate, gpu_queues=2, dedup=None)
    smooth.pop("gpu_qn", None)
    return {
        "super": json.dumps(super_options, separators=(",", ":")),
        "vectors": json.dumps(vectors, separators=(",", ":")),
        "smooth": json.dumps(smooth, separators=(",", ":")),
    }
