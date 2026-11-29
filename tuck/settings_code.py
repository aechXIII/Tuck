"""Export settings as a short code people paste to each other, in a chat or a forum post.

A code is one word of letters and digits, so chat formatting can't change it and a double-click
selects all of it: `Tuck`, the name with its spaces dropped and each word capitalized, a task
letter and version (`C1` Compress, `U1` Upscale, `M1` Motionade), then the settings in base58.
Only settings that differ from that task's version 1 baseline go in, each packed by its number in
a fixed table, followed by a check over the name and settings, so a cut or mistyped code is
refused instead of read wrong.

Codes never carry a file path: a LUT travels as its name only and is left off, and a Motionade
mask picture is dropped.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from itertools import pairwise
from typing import Any

from .models import PROFILE_SCHEMA_VERSION, Profile
from .models.encoding_policy import WORKFLOW_COMPRESSION, WORKFLOW_UPSCALE
from .models.motionade import MotionadeSettings
from .motionade.comment import shareable_dict

VERSION = 1

# Motionade's settings as 0.8.0 shipped them. Version 1 codes are differences from these
# baselines, so they never change: later defaults don't change what an old code means
MOTIONADE_BASELINE_V1: dict[str, object] = {
    "schema_version": 1,
    "deduplication": {"enabled": True, "mode": "auto", "threshold": 0.001, "range": 2},
    "interpolation": {
        "enabled": True,
        "fps": 1200,
        "speed": "medium",
        "tuning": "weak",
        "gpu": True,
        "half_size": False,
    },
    "masking": {
        "enabled": False,
        "separate_hud": False,
        "hud_limit": 6.0,
        "areas": [],
        "mask_image": "",
        "soft_edge": 8,
    },
    "pre_blend": {"enabled": False, "fps": 900, "frames": 9, "weighting": "gaussian"},
    "blend": {
        "enabled": True,
        "amount": 1.0,
        "weighting": "equal",
        "gamma": 1.0,
        "custom_weights": [],
    },
    "sharpening": {"enabled": False, "strength": 0.35, "when": "before_blending"},
    "hold_repair": {"enabled": False, "max_gap_ms": 33.333333333333336},
}

# a profile's export settings as schema 7 writes them, without its id, name and LUT file
PROFILE_BASELINE_V1: dict[str, object] = {
    "target_size_bytes": 52428800,
    "resolution_mode": "source",
    "max_width": 1920,
    "max_height": 1080,
    "custom_width": 1920,
    "custom_height": 1080,
    "short_side": 1080,
    "fps_mode": "source",
    "max_fps": 30.0,
    "custom_fps": 30.0,
    "lut": {"enabled": False, "strength": 1.0, "name": ""},
    "frame_blending": {
        "enabled": False,
        "amount": 1.0,
        "curve": "equal",
        "sigma": 0.25,
        "peak": 0.5,
        "power": 1.0,
        "custom_weights": [],
        "linear_light": False,
    },
    "rate_control": "target_size",
    "explicit_bitrate": 0,
    "scaler": "lanczos",
    "audio_bitrate": 128000,
    "audio_channels": 2,
    "audio_sample_rate": 44100,
    "keep_audio": False,
    "preset": "medium",
    "two_pass": True,
    "video_encoder": "libx264",
    "crf": 23,
    "tune": "",
    "workflow": "compression",
    "rate_control_method": "cbr",
    "cq": 23,
    "qp": 23,
}

# every setting's number in a version 1 code of each task. Never reorder or remove an entry: add
# new ones at the end. Settings missing here still travel, by name, in entry 0
_MOTIONADE_FIELDS: tuple[str, ...] = (
    "",
    "deduplication.enabled",
    "deduplication.mode",
    "deduplication.threshold",
    "deduplication.range",
    "interpolation.enabled",
    "interpolation.fps",
    "interpolation.speed",
    "interpolation.tuning",
    "interpolation.gpu",
    "interpolation.half_size",
    "interpolation.multiple",
    "interpolation.block_size",
    "interpolation.gpu_search",
    "interpolation.algorithm",
    "interpolation.mask_area",
    "interpolation.scene_blend",
    "interpolation.manual.super",
    "interpolation.manual.vectors",
    "interpolation.manual.smooth",
    "masking.enabled",
    "masking.separate_hud",
    "masking.hud_limit",
    "masking.areas",
    "masking.soft_edge",
    "pre_blend.enabled",
    "pre_blend.fps",
    "pre_blend.frames",
    "pre_blend.weighting",
    "blend.enabled",
    "blend.amount",
    "blend.weighting",
    "blend.gamma",
    "blend.custom_weights",
    "blend.rate.num",
    "blend.rate.den",
    "sharpening.enabled",
    "sharpening.strength",
    "sharpening.when",
    "hold_repair.enabled",
    "hold_repair.max_gap_ms",
)
_PROFILE_FIELDS: tuple[str, ...] = (
    "",
    "workflow",
    "video_encoder",
    "rate_control_method",
    "target_size_bytes",
    "crf",
    "cq",
    "qp",
    "preset",
    "two_pass",
    "tune",
    "rate_control",
    "explicit_bitrate",
    "keep_audio",
    "audio_bitrate",
    "audio_channels",
    "audio_sample_rate",
    "resolution_mode",
    "max_width",
    "max_height",
    "custom_width",
    "custom_height",
    "short_side",
    "fps_mode",
    "max_fps",
    "custom_fps",
    "scaler",
    "frame_blending.enabled",
    "frame_blending.amount",
    "frame_blending.curve",
    "frame_blending.sigma",
    "frame_blending.peak",
    "frame_blending.power",
    "frame_blending.custom_weights",
    "frame_blending.linear_light",
    "lut.enabled",
    "lut.strength",
    "lut.name",
    "transform_intent.crop_aspect",
    "transform_intent.rotation",
    "transform_intent.sizing_mode",
    "max_bitrate",
    "ten_bit",
    "keyframe_seconds",
)
_WEIGHTINGS = (
    "equal",
    "vegas",
    "gaussian",
    "gaussian_newest",
    "gaussian_oldest",
    "triangular",
    "ascending",
    "descending",
)
# word lists a value is packed as a position in. Like the tables, they only ever grow at the end
_MOTIONADE_CHOICES: dict[str, tuple[str, ...]] = {
    "deduplication.mode": ("auto", "custom"),
    "interpolation.speed": ("medium", "fast", "faster", "fastest"),
    "interpolation.tuning": ("weak", "smooth", "film", "animation"),
    "pre_blend.weighting": _WEIGHTINGS,
    "blend.weighting": _WEIGHTINGS,
    "sharpening.when": ("before_blending", "after_blending"),
}
_PROFILE_CHOICES: dict[str, tuple[str, ...]] = {
    "workflow": ("compression", "upscale"),
    "video_encoder": (
        "libx264",
        "libx265",
        "h264_nvenc",
        "hevc_nvenc",
        "av1_nvenc",
        "h264_amf",
        "hevc_amf",
        "av1_amf",
        "h264_vaapi",
        "hevc_vaapi",
        "h264_qsv",
        "hevc_qsv",
        "auto_fast",
        "auto_best",
    ),
    "rate_control_method": ("cbr", "vbr", "crf", "cq", "cqp"),
    "rate_control": ("target_size", "explicit_bitrate"),
    "preset": (
        "ultrafast",
        "superfast",
        "veryfast",
        "faster",
        "fast",
        "medium",
        "slow",
        "slower",
        "veryslow",
        "p1",
        "p2",
        "p3",
        "p4",
        "p5",
        "p6",
        "p7",
    ),
    "resolution_mode": ("source", "limit", "custom", "short_side"),
    "fps_mode": ("source", "limit", "custom"),
    "scaler": ("lanczos", "bicubic", "bilinear", "neighbor", "spline"),
    "frame_blending.curve": (
        "equal",
        "vegas",
        "gaussian",
        "gaussian_newest",
        "gaussian_oldest",
        "triangular",
        "ascending",
        "descending",
        "custom",
    ),
}


@dataclass(frozen=True)
class _Task:
    letter: str
    name: str
    fields: tuple[str, ...]
    choices: dict[str, tuple[str, ...]]


_TASKS = (
    _Task("C", WORKFLOW_COMPRESSION, _PROFILE_FIELDS, _PROFILE_CHOICES),
    _Task("U", WORKFLOW_UPSCALE, _PROFILE_FIELDS, _PROFILE_CHOICES),
    _Task("M", "motionade", _MOTIONADE_FIELDS, _MOTIONADE_CHOICES),
)
TASKS = tuple(task.name for task in _TASKS)

# kinds of value, in the low three bits of each entry's number
_TRUE, _FALSE, _INT, _THOUSANDTHS, _CHOICE, _TEXT, _JSON, _NUMBERS = range(8)

_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_CHECK = 3
_LONGEST_NAME = 40
# a word that starts with Tuck and has a task marker in it; the check decides the rest
_WORD = re.compile(r"(?<![^\W_])Tuck[^\W_]*?[CUM]\d[^\W_]*")

DAMAGED = "This code is damaged. Copy it again."
NOT_A_CODE = "That isn't a Tuck settings code."
NEWER = "This code is from a newer Tuck. Update Tuck to use it."
UNSHAREABLE = "These settings can't be shared."


class _Damaged(Exception):
    pass


@dataclass(frozen=True)
class SharedSettings:
    """What a code holds: the task it's for, its name and the settings to apply."""

    task: str
    name: str
    # Motionade's settings, or a Compress or Upscale profile without its id
    settings: dict[str, Any]
    # what the person should know, in words for the card
    changes: tuple[str, ...]


def _base58(data: bytes) -> str:
    number = int.from_bytes(data, "big")
    digits = ""
    while number:
        number, rest = divmod(number, 58)
        digits = _ALPHABET[rest] + digits
    # leading zero bytes would vanish in the number, so each is written as the first digit
    return _ALPHABET[0] * (len(data) - len(data.lstrip(b"\0"))) + digits


def _unbase58(text: str) -> bytes:
    number = 0
    for char in text:
        number = number * 58 + _ALPHABET.index(char)
    zeros = len(text) - len(text.lstrip(_ALPHABET[0]))
    body = number.to_bytes((number.bit_length() + 7) // 8, "big") if number else b""
    return b"\0" * zeros + body


def _varint(number: int) -> bytes:
    out = bytearray()
    while True:
        low = number & 0x7F
        number >>= 7
        if not number:
            out.append(low)
            return bytes(out)
        out.append(low | 0x80)


def _signed(number: int) -> int:
    return number * 2 if number >= 0 else -number * 2 - 1


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.at = 0

    def done(self) -> bool:
        return self.at >= len(self.data)

    def varint(self) -> int:
        number = shift = 0
        while True:
            if self.at >= len(self.data) or shift > 63:
                raise _Damaged
            byte = self.data[self.at]
            self.at += 1
            number |= (byte & 0x7F) << shift
            if not byte & 0x80:
                return number
            shift += 7

    def signed(self) -> int:
        number = self.varint()
        return number // 2 if number % 2 == 0 else -(number + 1) // 2

    def text(self) -> str:
        size = self.varint()
        if self.at + size > len(self.data):
            raise _Damaged
        raw = self.data[self.at : self.at + size]
        self.at += size
        try:
            return raw.decode()
        except UnicodeDecodeError as exc:
            raise _Damaged from exc


def _flat(data: dict[str, Any], prefix: str = "") -> dict[str, object]:
    out: dict[str, object] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            out.update(_flat(value, f"{prefix}{key}."))
        else:
            out[f"{prefix}{key}"] = value
    return out


def _nested(flat: dict[str, object]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for path, value in flat.items():
        *parents, last = path.split(".")
        place = out
        for parent in parents:
            inner = place.setdefault(parent, {})
            if not isinstance(inner, dict):
                raise _Damaged
            place = inner
        place[last] = value
    return out


def _thousandths(value: float) -> int | None:
    scaled = round(value * 1000)
    return scaled if scaled / 1000 == value else None


def _number_list(value: object) -> list[int] | None:
    if not isinstance(value, list) or not value:
        return None
    scaled: list[int] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            return None
        step = _thousandths(float(item))
        if step is None:
            return None
        scaled.append(step)
    return scaled


def _pack_value(index: int, choices: tuple[str, ...], value: object) -> bytes:
    if isinstance(value, bool):
        return _varint(index * 8 + (_TRUE if value else _FALSE))
    if isinstance(value, str) and value in choices:
        return _varint(index * 8 + _CHOICE) + _varint(choices.index(value))
    if isinstance(value, int):
        return _varint(index * 8 + _INT) + _varint(_signed(value))
    if isinstance(value, float) and (scaled := _thousandths(value)) is not None:
        return _varint(index * 8 + _THOUSANDTHS) + _varint(_signed(scaled))
    if isinstance(value, str):
        raw = value.encode()
        return _varint(index * 8 + _TEXT) + _varint(len(raw)) + raw
    if (numbers := _number_list(value)) is not None:
        body = b"".join(_varint(_signed(n)) for n in numbers)
        return _varint(index * 8 + _NUMBERS) + _varint(len(numbers)) + body
    raw = json.dumps(value, separators=(",", ":")).encode()
    return _varint(index * 8 + _JSON) + _varint(len(raw)) + raw


def _unpack_value(reader: _Reader, choices: tuple[str, ...], kind: int) -> object:
    if kind in (_TRUE, _FALSE):
        return kind == _TRUE
    if kind == _INT:
        return reader.signed()
    if kind == _THOUSANDTHS:
        return reader.signed() / 1000
    if kind == _CHOICE:
        position = reader.varint()
        if position >= len(choices):
            raise _Damaged
        return choices[position]
    if kind == _TEXT:
        return reader.text()
    if kind == _NUMBERS:
        return [reader.signed() / 1000 for _ in range(reader.varint())]
    try:
        return json.loads(reader.text())
    except json.JSONDecodeError as exc:
        raise _Damaged from exc


def _baseline(task: _Task) -> dict[str, object]:
    if task.letter == "M":
        return _flat(MOTIONADE_BASELINE_V1)
    return {**_flat(PROFILE_BASELINE_V1), "workflow": task.name}


def _pack(task: _Task, data: dict[str, Any]) -> bytes:
    base = _baseline(task)
    changed = {
        path: value
        for path, value in _flat(data).items()
        if path != "schema_version" and (path not in base or base[path] != value)
    }
    out = bytearray()
    others = {path: value for path, value in changed.items() if path not in task.fields}
    if others:
        out += _pack_value(0, (), others)
    for path, value in changed.items():
        if path in task.fields:
            out += _pack_value(task.fields.index(path), task.choices.get(path, ()), value)
    return bytes(out)


def _unpack(task: _Task, data: bytes) -> dict[str, Any]:
    flat = dict(_baseline(task))
    reader = _Reader(data)
    while not reader.done():
        index, kind = divmod(reader.varint(), 8)
        if index >= len(task.fields):
            raise _Damaged
        if index:
            path = task.fields[index]
            flat[path] = _unpack_value(reader, task.choices.get(path, ()), kind)
            continue
        others = _unpack_value(reader, (), kind)
        if not isinstance(others, dict):
            raise _Damaged
        flat.update({str(path): value for path, value in others.items()})
    return _nested(flat)


def _word_name(name: str) -> str:
    """The name as one capitalized run of letters and digits, cut at a whole word."""
    out = ""
    for word in re.findall(r"[^\W_]+", name):
        part = word[0].upper() + word[1:]
        if len(out) + len(part) > _LONGEST_NAME:
            break
        out += part
    return out


def _spaced(word: str) -> str:
    """The name with spaces put back where the capitals and digits show them, keeping units with
    their numbers: CS2Montage reads CS2 Montage, 4KUpscale reads 4K Upscale, Free20MB reads
    Free 20MB"""
    out = ""
    for at, char in enumerate(word):
        before = word[at - 1] if at else ""
        two_before = word[at - 2] if at > 1 else ""
        after = word[at + 1] if at + 1 < len(word) else ""
        starts_word = char.isupper() and after.islower()
        if (
            (before.islower() and char.isupper())
            or (before.isdigit() and starts_word)
            or (before.isupper() and starts_word and two_before != "")
            or (char.isdigit() and before.islower() and two_before.islower())
        ):
            out += " "
        out += char
    return out


def _name_words(name: str, word: str) -> list[str]:
    """The name's words that made it into the code's word."""
    out, length = [], 0
    for part in re.findall(r"[^\W_]+", name):
        if length + len(part) > len(word):
            break
        out.append(part)
        length += len(part)
    return out


def _name_mask(name: str, word: str) -> bytes:
    """Where the spaces go and which words start lowercase, when the capitals alone can't say:
    empty for most names, a few bytes for YouTube, iPhone or "CRF 23 slow"."""
    words = _name_words(name, word)
    if _spaced(word) == " ".join(words) or not words:
        return b""
    bits = []
    for at in range(1, len(word)):
        bits.append(at in {sum(len(w) for w in words[:i]) for i in range(1, len(words))})
    bits += [w[0] != w[0].upper() for w in words]
    out = bytearray((len(bits) + 7) // 8)
    for i, bit in enumerate(bits):
        if bit:
            out[i // 8] |= 1 << (i % 8)
    return bytes(out)


def _masked(word: str, mask: bytes) -> str:
    bits = [bool(mask[i // 8] >> (i % 8) & 1) for i in range(len(mask) * 8)]
    words, start = [], 0
    for at in range(1, len(word)):
        if bits[at - 1]:
            words.append(word[start:at])
            start = at
    words.append(word[start:])
    lower = bits[len(word) - 1 : len(word) - 1 + len(words)]
    return " ".join(w[0].lower() + w[1:] if low else w for w, low in zip(words, lower, strict=True))


def _check(name: str, marker: str, packed: bytes) -> bytes:
    # the marker (C1) is in the check, so a later version's code is told apart from a damaged
    # one even by a Tuck that can't read it
    return hashlib.sha256(f"{name}\0{marker}\0".encode() + packed).digest()[:_CHECK]


def _shared_profile(profile: Profile) -> dict[str, Any]:
    """A profile as it may leave this computer: no id or name, and its LUT by name only."""
    data = profile.to_dict()
    for key in ("profile_id", "name", "schema_version", "motionade"):
        data.pop(key, None)
    lut = data.get("lut")
    if isinstance(lut, dict):
        data["lut"] = {
            "enabled": bool(lut.get("enabled")) and bool(lut.get("path")),
            "strength": lut.get("strength", 1.0),
            "name": str(lut.get("name") or "") if lut.get("enabled") else "",
        }
    return data


def _code(task: _Task, data: dict[str, Any], name: str) -> str:
    word = _word_name(name)
    packed = _pack(task, data)
    marker = f"{task.letter}{VERSION}"
    mask = _name_mask(name, word)
    # a name mask rides after the settings; its length is in the check, so a code without one
    # costs nothing and the reader finds where the settings end by the check alone
    check = _check(f"{word}\1{len(mask)}" if mask else word, marker, packed + mask)
    return f"Tuck{word}{marker}{_base58(packed + mask + check)}"


def motionade_code(settings: MotionadeSettings, name: str) -> str:
    return _code(_TASKS[2], shareable_dict(settings), name)


def profile_code(profile: Profile, name: str) -> str:
    """A Compress or Upscale profile's export settings as a code."""
    task = next((t for t in _TASKS if t.letter != "M" and t.name == profile.workflow), None)
    if task is None:
        raise ValueError(UNSHAREABLE)
    return _code(task, _shared_profile(profile), name)


def _settings_of(task: _Task, data: dict[str, Any]) -> SharedSettings:
    if task.letter == "M":
        settings = MotionadeSettings.from_dict(data)
        return SharedSettings(task.name, "", settings.to_dict(), ())
    lut = data.get("lut")
    lut_name = str(lut.get("name") or "") if isinstance(lut, dict) else ""
    used_lut = isinstance(lut, dict) and bool(lut.get("enabled"))
    # the LUT file stays on the sender's computer, so the LUT is off until one is chosen
    data["lut"] = {"enabled": False, "strength": 1.0, "path": "", "name": ""}
    if isinstance(lut, dict) and isinstance(lut.get("strength"), (int, float)):
        data["lut"]["strength"] = lut["strength"]
    data.update(profile_id="shared", name="Shared", schema_version=PROFILE_SCHEMA_VERSION)
    if data.get("workflow") != task.name:
        raise _Damaged
    profile = Profile.from_dict(data)
    out = profile.to_dict()
    for key in ("profile_id", "name", "schema_version"):
        out.pop(key, None)
    if not used_lut:
        return SharedSettings(task.name, "", out, ())
    lut_note = f"Uses the LUT {lut_name}," if lut_name else "Uses a LUT,"
    return SharedSettings(task.name, "", out, (f"{lut_note} which isn't in the code.",))


def _read_word(word: str) -> SharedSettings | None:
    """What one candidate word holds, trying each place its name could end: a name can hold a
    task letter and a digit too, and only the right place passes the check."""
    for marker in re.finditer(r"([CUM])(\d)", word):
        task = next(t for t in _TASKS if t.letter == marker[1])
        name, digits = word[4 : marker.start()], word[marker.end() :]
        if not digits or any(char not in _ALPHABET for char in digits):
            continue
        raw = _unbase58(digits)
        payload, check = raw[:-_CHECK], raw[-_CHECK:]
        if len(raw) < _CHECK:
            continue
        mask = b""
        if _check(name, marker[0], payload) != check:
            sizes = [
                n
                for n in range(1, (2 * _LONGEST_NAME + 7) // 8 + 1)
                if n <= len(payload) and _check(f"{name}\1{n}", marker[0], payload) == check
            ]
            if not sizes:
                continue
            mask = payload[-sizes[0] :]
        packed = payload[: len(payload) - len(mask)]
        if int(marker[2]) != VERSION:
            raise ValueError(NEWER)
        try:
            shared = _settings_of(task, _unpack(task, packed))
        except _Damaged as exc:
            raise ValueError(DAMAGED) from exc
        except (ValueError, TypeError, KeyError) as exc:
            if "newer Tuck" in str(exc):
                raise ValueError(NEWER) from exc
            raise ValueError(DAMAGED) from exc
        spoken = _masked(name, mask) if mask else _spaced(name)
        return SharedSettings(shared.task, spoken, shared.settings, shared.changes)
    return None


# characters chat apps slip into text that nobody can see; a code split by one still reads
_INVISIBLE = re.compile("[\u00ad\u200b-\u200d\u2060\ufeff]")


def read_code(text: str) -> SharedSettings:
    """The first code found in `text`; errors are for the person. Invisible characters chat apps
    slip in are dropped, and a code broken over two lines is joined back."""
    text = _INVISIBLE.sub("", text)
    words = _WORD.findall(text)
    # a code that wrapped: the word after a code-shaped one may be its tail
    pieces = re.split(r"\s+", text.strip())
    joined = [a + b for a, b in pairwise(pieces) if "Tuck" in a and not b.startswith("Tuck")]
    words += [w for j in joined for w in _WORD.findall(j)]
    if not words:
        raise ValueError(NOT_A_CODE)
    newer = False
    for word in words:
        try:
            found = _read_word(word)
        except ValueError as exc:
            if str(exc) != NEWER:
                raise
            newer = True
            continue
        if found is not None:
            return found
    raise ValueError(NEWER if newer else DAMAGED)
