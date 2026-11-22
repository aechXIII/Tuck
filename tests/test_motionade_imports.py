from __future__ import annotations

import json
import math

import pytest

from tuck.models import VideoInfo
from tuck.motionade.chain import motionade_chain
from tuck.motionade.imports import import_settings, read_settings_file

RECIPE = """[interpolation]
enabled: yes
masking: no
fps: 1200
speed: medium
tuning: smooth
algorithm: 13
use gpu: yes
area:

[frame blending]
enabled: yes
fps: 60
intensity: 1
weighting: vegas
bright blend: no

[color grading]
enabled: yes
brightness: 0.95
"""

BLUR = """[blur v2.45]

- blur
blur: true
blur amount: 1
blur output fps: 60
blur weighting: equal
blur gamma: 1

- interpolation
interpolate: true
interpolated fps: 1200
interpolation method: svp

- deduplication
deduplicate: true
deduplicate method: svp

- gpu acceleration
gpu interpolation: true

- advanced
advanced: false

- advanced deduplication
deduplicate range: 2
deduplicate threshold: 0.001

- advanced blur
blur weighting gaussian std dev: 1
blur weighting gaussian mean: 2
blur weighting gaussian bound: [0,2]

- advanced interpolation
svp interpolation preset: weak
svp interpolation algorithm: 13
interpolation block size: 8
interpolation mask area: 0
"""


def _info(fps: float = 60) -> VideoInfo:
    return VideoInfo(
        path="replay.mp4",
        duration=60,
        width=1920,
        height=1080,
        fps=fps,
        video_codec="h264",
        pixel_format="yuv420p",
    )


def _taps(imported) -> tuple[int, tuple[float, ...]]:
    chain = motionade_chain(imported.settings, _info())
    return chain.final_first, chain.final_weights


def test_a_smoothie_vegas_recipe_blends_with_smoothies_own_weights():
    imported = import_settings(RECIPE)
    assert imported.source == "smoothie"
    interpolation = imported.settings.interpolation
    assert (interpolation.fps, interpolation.tuning, interpolation.algorithm) == (
        1200,
        "smooth",
        13,
    )
    # smoothie searches exactly, so the import doesn't take Tuck's GPU search
    assert interpolation.gpu_search is False
    # 1200 to 60 at intensity 1 is a factor of 20, so Vegas is 21 frames with half-weight ends
    first, weights = _taps(imported)
    assert first == -10
    assert weights == pytest.approx([1 / 40] + [2 / 40] * 19 + [1 / 40], abs=1e-6)
    assert imported.changes == ("Color grading isn't in Tuck yet, so it's off.",)


@pytest.mark.parametrize(
    ("weighting", "expected"),
    [
        (
            "gaussian_sym",
            [math.exp(-(x**2) / 2) for x in (-2, -1.6, -1.2, -0.8, -0.4, 0, 0.4, 0.8, 1.2, 1.6, 2)],
        ),
        ("pyramid", [1, 2, 3, 4, 5, 6, 5, 4, 3, 2, 1]),
        ("ascending", list(range(1, 12))),
        ("[1, 3]", [1] * 6 + [3] * 5),
    ],
)
def test_smoothie_curves_land_one_weight_on_each_frame(weighting, expected):
    # 1200 to 240 at intensity 2 is 10 frames, made odd: 11
    recipe = RECIPE.replace("fps: 60", "fps: 240").replace("intensity: 1", "intensity: 2")
    first, weights = _taps(
        import_settings(recipe.replace("weighting: vegas", f"weighting: {weighting}"))
    )
    total = sum(expected)
    assert first == -5
    assert weights == pytest.approx([w / total for w in expected], abs=1e-6)


def test_a_blur_config_gets_blurs_strings_and_its_frame_count():
    imported = import_settings(BLUR)
    assert imported.source == "blur"
    manual = imported.settings.interpolation.manual
    assert manual is not None
    assert json.loads(manual.vectors) == {
        "block": {"w": 8, "overlap": 0},
        "main": {
            "search": {
                "distance": 0,
                "coarse": {"distance": -1, "trymany": True, "bad": {"sad": 2000}},
            }
        },
    }
    smooth = json.loads(manual.smooth)
    assert smooth["algo"] == 13 and "rate" not in smooth and smooth["scene"]["blend"] is False
    # blur: a gap of 20 frames at amount 1 is 20, made odd: 21 equal frames
    first, weights = _taps(imported)
    assert first == -10
    assert weights == pytest.approx([1 / 21] * 21, abs=1e-6)
    dedup = imported.settings.deduplication
    assert (dedup.enabled, dedup.mode, dedup.threshold) == (True, "custom", 0.001)


def test_blur_reads_its_advanced_rows_only_when_advanced_is_on():
    lopsided = BLUR.replace("blur weighting: equal", "blur weighting: gaussian").replace(
        "gaussian mean: 2", "gaussian mean: 0"
    )
    _, ignored = _taps(import_settings(lopsided))
    _, read = _taps(import_settings(lopsided.replace("advanced: false", "advanced: true")))
    # blur's own mean of 2 leans to the newest frame; the advanced mean of 0 to the oldest
    assert ignored[-1] > ignored[0]
    assert read[0] > read[-1]


def test_what_tuck_cant_do_is_listed():
    recipe = (
        RECIPE
        + "\n[flowblur]\nenabled: yes\n\n[lut]\nenabled: yes\n\n[timescale]\nin: 0.5\nout: 1.0\n"
    )
    changes = import_settings(recipe.replace("fps: 60", "fps: 900")).changes
    assert "Flowblur isn't in Tuck yet, so it's off." in changes
    assert "The recipe's LUT isn't imported. Choose it in Color LUT." in changes
    assert "Timescale isn't in Tuck yet, so the video keeps its speed." in changes
    assert "Frame blending's 900 fps is more than Tuck exports, so it blends to 480 fps." in changes


def test_a_multiple_follows_the_recording():
    imported = import_settings(RECIPE.replace("fps: 1200", "fps: 20x"))
    assert imported.settings.interpolation.multiple == 20
    assert any("close, not exact" in change for change in imported.changes)


def test_other_files_are_named_and_refused(tmp_path):
    notes = tmp_path / "notes.ini"
    notes.write_text("[general]\nname: notes\n", encoding="utf-8")
    with pytest.raises(
        ValueError, match=r"^notes\.ini isn't a smoothie recipe or a blur config\.$"
    ):
        read_settings_file(notes)
    with pytest.raises(ValueError, match="can't be read"):
        import_settings(RECIPE.replace("weighting: vegas", "weighting: gaussian;std_dev=wide"))


def test_the_bridge_hands_the_page_the_settings_and_the_changes(tmp_path, monkeypatch):
    import tuck.settings as settings_mod
    from tuck.bridge import BridgeAPI
    from tuck.models.motionade import MotionadeSettings

    for name in ("_config_dir", "_data_dir", "_cache_dir"):
        monkeypatch.setattr(settings_mod, name, lambda: tmp_path)
    recipe = tmp_path / "cs.ini"
    recipe.write_text(RECIPE, encoding="utf-8")
    api = BridgeAPI()

    answer = api.import_motionade_settings(str(recipe))
    assert answer["ok"] and answer["source"] == "smoothie" and answer["file"] == "cs.ini"
    assert answer["changes"] == ["Color grading isn't in Tuck yet, so it's off."]
    # what the page applies plans the same as the import itself
    assert MotionadeSettings.from_dict(answer["settings"]) == import_settings(RECIPE).settings
    assert api.import_motionade_settings(str(tmp_path / "gone.ini")) == {
        "ok": False,
        "error": "Couldn't read gone.ini.",
    }
