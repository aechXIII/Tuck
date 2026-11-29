"""Motionade's settings in an export's comment, so Import settings… can read a Tuck export back."""

from __future__ import annotations

import json
import re

from ..models.motionade import MotionadeSettings

PREFIX = "Tuck Motionade "


def shareable_dict(settings: MotionadeSettings) -> dict[str, object]:
    """The settings as they may leave this computer, in a video or a shared code."""
    data = settings.to_dict()
    masking = data.get("masking")
    # a mask picture's path says where someone keeps their files, so it never goes out
    if isinstance(masking, dict):
        data["masking"] = {**masking, "mask_image": ""}
    return data


def export_comment(settings: MotionadeSettings) -> str:
    return PREFIX + json.dumps(shareable_dict(settings), separators=(",", ":"))


def settings_from_comment(comment: str, name: str) -> MotionadeSettings:
    """The settings an export carries; errors name the file."""
    match = re.fullmatch(re.escape(PREFIX) + r"(\{.*\})", comment.strip(), re.DOTALL)
    if match is None:
        raise ValueError(f"{name} has no Motionade settings.")
    try:
        return MotionadeSettings.from_dict(json.loads(match[1]))
    except (ValueError, TypeError) as exc:
        if "newer Tuck" in str(exc):
            raise ValueError(f"{name} was made by a newer Tuck.") from exc
        raise ValueError(f"Couldn't read the Motionade settings in {name}.") from exc
