"""AV1 export on NVIDIA and AMD GPUs: Tuck's quality level, the encoder arguments, and where
AV1 is offered."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from tuck.encoding import capabilities
from tuck.encoding.command import build_base_cmd
from tuck.models import RCM_CBR, RCM_CQ, RCM_CQP, EncodePlan, VideoInfo, encoding_policy
from tuck.models.encoding_policy import av1_qindex


def _plan(**kwargs) -> EncodePlan:
    source = VideoInfo(
        path="source.mp4",
        duration=10,
        width=1280,
        height=720,
        fps=60,
        video_codec="h264",
        pixel_format="yuv420p",
    )
    return replace(
        EncodePlan(
            source="source.mp4",
            output="output.mp4",
            target_width=1280,
            target_height=720,
            target_fps=60,
            video_encoder="av1_nvenc",
            rate_control_method=RCM_CQ,
            cq=18,
            preset="p5",
            two_pass=False,
            audio_enabled=False,
            source_info=source,
        ),
        **kwargs,
    )


def _value(cmd: list[str], flag: str) -> str | None:
    return cmd[cmd.index(flag) + 1] if flag in cmd else None


def _cmd(plan: EncodePlan) -> list[str]:
    return build_base_cmd("ffmpeg", plan, Path(plan.source))


def test_av1_levels_are_av1s_own_and_amd_takes_them_on_the_quantizer():
    assert (av1_qindex(30), av1_qindex(0), av1_qindex(51)) == (120, 0, 204)


def test_nvidia_av1_takes_its_own_level():
    cmd = _cmd(_plan(cq=30))
    assert (_value(cmd, "-c:v"), _value(cmd, "-rc"), _value(cmd, "-cq")) == (
        "av1_nvenc",
        "vbr",
        "30",
    )
    # constant QP is on AV1's 0 to 255 quantizer
    constant = _cmd(_plan(rate_control_method=RCM_CQP, qp=30))
    assert (_value(constant, "-rc"), _value(constant, "-qp")) == ("constqp", "120")
    capped = _cmd(_plan(rate_control_method=RCM_CQP, qp=30, bitrate_cap=8_000_000))
    assert (_value(capped, "-cq"), _value(capped, "-maxrate")) == ("30", "8000000")
    sized = _cmd(_plan(rate_control_method=RCM_CBR, video_bitrate=6_000_000))
    assert (_value(sized, "-rc"), _value(sized, "-b:v")) == ("cbr", "6000000")


def test_amd_av1_takes_the_quantizer_and_has_no_b_frames():
    cmd = _cmd(_plan(video_encoder="av1_amf", preset="balanced", cq=30))
    assert (_value(cmd, "-rc"), _value(cmd, "-qp_i"), _value(cmd, "-qp_p")) == ("cqp", "120", "120")
    assert "-qp_b" not in cmd
    # H.265 on AMD keeps its own scale and its B-frames
    hevc = _cmd(_plan(video_encoder="hevc_amf", preset="balanced", cq=28))
    assert (_value(hevc, "-qp_i"), _value(hevc, "-qp_b")) == ("28", "28")


def test_ten_bit_stays_an_h265_setting():
    with pytest.raises(ValueError, match=r"H.265"):
        _cmd(_plan(ten_bit=True))


def test_auto_never_picks_av1():
    available = frozenset({"libx264", "libx265", "h264_nvenc", "hevc_nvenc", "av1_nvenc"})
    for fastest in (True, False):
        for codec in ("h264", "hevc"):
            candidates = capabilities.auto_encoder_candidates(
                codec, available=available, fastest=fastest
            )
            assert "av1_nvenc" not in candidates


def test_a_card_without_av1_keeps_its_h264_and_h265(monkeypatch):
    tried: list[str] = []

    def failure(_ffmpeg: str, encoder: str) -> str | None:
        tried.append(encoder)
        return "no nvenc capable devices found" if encoder == "av1_nvenc" else None

    monkeypatch.setattr(capabilities, "_hardware_encoder_failure", failure)
    working = capabilities._working_encoders(
        "ffmpeg", frozenset({"av1_nvenc", "h264_nvenc", "hevc_nvenc"})
    )
    assert tried == ["h264_nvenc", "hevc_nvenc", "av1_nvenc"]
    assert working == {"h264_nvenc", "hevc_nvenc"}


def test_linux_refuses_av1_with_a_reason(monkeypatch):
    monkeypatch.setattr(encoding_policy, "is_linux_desktop", lambda: True)
    with pytest.raises(ValueError, match="only on Windows"):
        encoding_policy.validate_encoder_supported_on_desktop("av1_nvenc")
    monkeypatch.setattr(encoding_policy, "is_linux_desktop", lambda: False)
    encoding_policy.validate_encoder_supported_on_desktop("av1_amf")
