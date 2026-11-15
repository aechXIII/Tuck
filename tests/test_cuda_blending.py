from __future__ import annotations

from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest

from tuck.encoding.command import build_base_cmd, can_blend_on_cuda, can_hardware_decode_blend
from tuck.encoding.failures import is_hardware_decode_failure
from tuck.encoding.frame_blending import TmixBlend, TmixPiece
from tuck.encoding.hardware_decoding import HardwareDecode
from tuck.encoding.runner import EncodeCancelled, EncodeError, FFmpegEngine
from tuck.models import (
    RC_EXPLICIT_BITRATE,
    EncodePlan,
    FrameBlending,
    Segment,
    VideoInfo,
    VideoTransform,
)


def blending_plan(tmp_path: Path) -> EncodePlan:
    return EncodePlan(
        source=str(tmp_path / "source.mp4"),
        output=str(tmp_path / "output.mp4"),
        target_fps=60,
        source_info=VideoInfo(
            path=str(tmp_path / "source.mp4"),
            duration=2,
            width=1920,
            height=1080,
            fps=300,
            video_codec="av1",
            pixel_format="yuv420p",
            variable_frame_rate=False,
            color_space="bt709",
            color_range="pc",
        ),
        frame_blending=FrameBlending(enabled=True),
        two_pass=False,
    )


def blend_for(plan: EncodePlan) -> TmixBlend:
    return TmixBlend(
        Fraction(60),
        tuple(
            TmixPiece(
                Fraction(segment.start), Fraction(segment.end), (Fraction(1),) * 5, 4, 599, 5, 0, 0
            )
            for segment in plan.effective_segments
        ),
    )


def test_cuda_download_precedes_blending_without_changing_samples(tmp_path):
    plan = blending_plan(tmp_path)
    blend = blend_for(plan)
    assert blend is not None
    assert can_hardware_decode_blend(plan, blend)
    software = build_base_cmd("ffmpeg", plan, Path(plan.source), blend=blend)
    cuda = build_base_cmd(
        "ffmpeg", plan, Path(plan.source), blend=blend, hardware_decode=HardwareDecode("cuda")
    )
    index = cuda.index("-hwaccel")
    assert cuda[index : index + 4] == ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]
    assert index < cuda.index("-i")
    assert "-xerror" in cuda
    assert "-xerror" not in software
    graph = cuda[cuda.index("-filter_complex") + 1]
    assert graph.count("hwdownload,format=nv12,") == 1
    assert (
        graph.replace("hwdownload,format=nv12,", "")
        == software[software.index("-filter_complex") + 1]
    )
    assert cuda[cuda.index("-c:v") + 1] == "av1"
    assert cuda[cuda.index("-c:v", cuda.index("-i")) + 1] == "libx264"


@pytest.mark.parametrize(
    "changes",
    [
        {"video_codec": "h264"},
        {"pixel_format": "yuv420p10le"},
        {"display_rotation": 90},
        {"color_transfer": "smpte2084"},
        {"color_transfer": "arib-std-b67"},
    ],
)
def test_cuda_rejects_unqualified_source_formats(tmp_path, changes):
    plan = blending_plan(tmp_path)
    assert plan.source_info is not None
    plan.source_info = replace(plan.source_info, **changes)
    blend = blend_for(plan)
    assert not can_hardware_decode_blend(plan, blend)
    command = build_base_cmd(
        "ffmpeg", plan, Path(plan.source), blend=blend, hardware_decode=HardwareDecode("cuda")
    )
    assert "-hwaccel" not in command


def test_cuda_requires_single_untransformed_blending_piece(tmp_path):
    plan = blending_plan(tmp_path)
    assert not can_hardware_decode_blend(plan, None)
    plan.transform = VideoTransform(rotation=90)
    assert not can_hardware_decode_blend(plan, blend_for(plan))
    plan.transform = VideoTransform()
    plan.segments = [Segment(0, 0.5), Segment(1, 1.5)]
    assert not can_hardware_decode_blend(plan, blend_for(plan))


@pytest.mark.parametrize(
    "stderr",
    [
        "[av1 @ 01] Failed setup for format cuda: hwaccel initialisation returned error.",
        "[AVHWDeviceContext @ 01] Cannot load nvcuda.dll",
        "[AVHWDeviceContext @ 01] Cannot load libcuda.so.1",
        "[AVHWDeviceContext @ 01] Cannot load libcuda.so.1\n"
        "No device available for decoder: device type cuda needed for codec av1.\n"
        "Hardware device setup failed for decoder: Operation not permitted\n"
        "Error opening output files: Operation not permitted",
        "Unknown decoder 'av1'",
        "[av1 @ 01] Your platform doesn't support hardware accelerated AV1 decoding.\n"
        "[av1 @ 01] Failed to get pixel format.",
        "[av1 @ 01] Failed to get number of CUDA devices",
        "[av1 @ 01] Hardware is lacking required capabilities",
        "[Parsed_hwdownload_0 @ 01] Failed to download frame: -1",
        "No device available for decoder: device type cuda needed for codec av1.",
        "[AVHWDeviceContext @ 01] cuDeviceGetCount failed: CUDA_ERROR_NO_DEVICE",
        "Unrecognized hwaccel: cuda.",
        "No such filter: 'hwdownload'",
        "[av1 @ 01] Failed setup for format cuda\nError while decoding: Function not implemented",
        "[av1 @ 01] No decoder surfaces left",
        "[Parsed_hwdownload_0 @ 01] The input must have a hardware frame reference.",
        "[Parsed_hwdownload_0 @ 01] Input frame is not the in the configured hwframe context.",
        "Stream #0:0 (libdav1d) -> hwdownload:default\n"
        "Impossible to convert between the formats supported by the filter "
        "'graph 0 input from stream 0:0' and the filter 'auto_scale_0'",
    ],
)
def test_cuda_decoder_failures_can_retry(stderr):
    assert is_hardware_decode_failure(stderr)


@pytest.mark.parametrize(
    "stderr",
    [
        "No space left on device",
        "Permission denied",
        "[h264_nvenc @ 01] Error while opening encoder",
        "[av1 @ 01] Corrupt frame",
        "Invalid data found when processing input",
        "Unknown encoder 'libx264'",
        "Error while filtering",
        "[h264_nvenc @ 01] CUDA_ERROR_OUT_OF_MEMORY",
        "[av1 @ 01] Failed setup for format cuda\nNo space left on device",
        "[av1 @ 01] No decoder surfaces left\nCorrupt frame",
        "Impossible to convert between the formats supported by the filter "
        "'graph 0 input from stream 0:0' and the filter 'auto_scale_0'",
        "Stream #0:0 (libdav1d) -> hwdownload:default\n"
        "Impossible to convert between the formats supported by the filter "
        "'Parsed_mix_0' and the filter 'auto_scale_0'",
    ],
)
def test_other_export_failures_do_not_retry_decode(stderr):
    assert not is_hardware_decode_failure(stderr)


@pytest.mark.parametrize("two_pass,fail_pass", [(False, 1), (True, 1), (True, 2)])
@pytest.mark.parametrize("weighted", [False, True])
@pytest.mark.parametrize("backend", ["cuda", "d3d11va", "vaapi"])
def test_decoder_retry_keeps_encoder_and_restarts_passes(
    tmp_path, monkeypatch, caplog, two_pass, fail_pass, weighted, backend
):
    plan = blending_plan(tmp_path)
    plan.two_pass = two_pass
    engine = FFmpegEngine()
    engine._tmix = replace(blend_for(plan), weighted=weighted, color_range="pc")
    engine._hardware_decode = HardwareDecode(backend)
    commands = []
    progress = []

    def run(command, *_args, **_kwargs):
        commands.append(command)
        if len(commands) == fail_pass:
            Path(plan.output).write_bytes(b"partial")
            raise EncodeError(
                "Cannot decode",
                stderr=f"[av1 @ 01] Failed setup for format {backend}: hwaccel failed",
            )
        if len(commands) > fail_pass:
            assert not Path(plan.output).exists()

    monkeypatch.setattr(engine, "_run_pass", run)
    result = engine._run_one_attempt(
        "ffmpeg", plan, Path(plan.source), Path(plan.output), 2, progress.append, 0, 1
    )
    assert result == Path(plan.output)
    assert len(commands) == fail_pass + (2 if two_pass else 1)
    assert "-hwaccel" in commands[0]
    assert all("-hwaccel" not in command for command in commands[fail_pass:])
    assert all(
        command[command.index("-c:v", command.index("-i")) + 1] == "libx264" for command in commands
    )
    assert not engine._hardware_decode
    assert "software decoding" in caplog.text
    assert any("software decoding" in event.message for event in progress)


@pytest.mark.parametrize("backend", ["cuda", "d3d11va", "vaapi"])
def test_cancelled_hardware_failure_never_restarts(tmp_path, monkeypatch, backend):
    plan = blending_plan(tmp_path)
    engine = FFmpegEngine()
    engine._tmix = blend_for(plan)
    engine._hardware_decode = HardwareDecode(backend)
    commands = []

    def run(command, *_args, **_kwargs):
        commands.append(command)
        engine.cancel()
        raise EncodeError(
            "Cannot decode",
            stderr=f"[av1 @ 01] Failed setup for format {backend}: hwaccel failed",
        )

    monkeypatch.setattr(engine, "_run_pass", run)
    with pytest.raises(EncodeCancelled):
        engine._run_one_attempt("ffmpeg", plan, Path(plan.source), Path(plan.output), 2, None, 0, 1)
    assert len(commands) == 1


@pytest.mark.parametrize(
    "available,expected",
    [
        (frozenset({"libx264"}), False),
        (frozenset({"libx264", "h264_amf"}), False),
        (frozenset({"libx264", "h264_nvenc"}), True),
    ],
)
def test_export_enables_cuda_only_with_usable_nvidia_and_resets_state(
    tmp_path,
    monkeypatch,
    available,
    expected,
):
    plan = blending_plan(tmp_path)
    plan.rate_control = RC_EXPLICIT_BITRATE
    plan.target_size = 1000
    Path(plan.source).write_bytes(b"source")
    engine = FFmpegEngine()
    active = []
    monkeypatch.setattr("tuck.encoding.runner.find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr("tuck.encoding.hardware_decoding.is_linux_desktop", lambda: False)
    monkeypatch.setattr("tuck.encoding.hardware_decoding.device_available", lambda *_: False)
    monkeypatch.setattr("tuck.encoding.runner.get_available_encoders", lambda: available)
    monkeypatch.setattr("tuck.encoding.runner.tmix_blend", lambda _plan: blend_for(_plan))

    def encode(_ffmpeg, _plan, _source, output, *_args, **_kwargs):
        active.append(bool(engine._hardware_decode))
        output.write_bytes(b"result")
        return output

    monkeypatch.setattr(engine, "_run_one_attempt", encode)
    assert engine.encode(plan).read_bytes() == b"result"
    assert active == [expected]
    assert not engine._hardware_decode


@pytest.mark.parametrize(
    "codec,available,expected",
    [
        ("hevc", frozenset({"libx264", "h264_nvenc"}), "cuda"),
        ("hevc", frozenset({"libx264", "h264_amf"}), "d3d11va"),
        ("av1", frozenset({"libx264", "h264_amf"}), "d3d11va"),
        ("h264", frozenset({"libx264", "h264_nvenc"}), None),
        ("h264", frozenset({"libx264", "h264_amf"}), None),
    ],
)
def test_export_decodes_hevc_and_av1_but_not_h264(
    tmp_path, monkeypatch, codec, available, expected
):
    plan = blending_plan(tmp_path)
    assert plan.source_info is not None
    plan.source_info = replace(plan.source_info, video_codec=codec)
    plan.rate_control = RC_EXPLICIT_BITRATE
    plan.target_size = 1000
    Path(plan.source).write_bytes(b"source")
    engine = FFmpegEngine()
    used = []
    monkeypatch.setattr("tuck.encoding.runner.find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr("tuck.encoding.hardware_decoding.is_linux_desktop", lambda: False)
    monkeypatch.setattr("tuck.encoding.hardware_decoding.device_available", lambda *_: True)
    monkeypatch.setattr("tuck.encoding.runner.get_available_encoders", lambda: available)
    monkeypatch.setattr("tuck.encoding.runner.tmix_blend", lambda _plan: blend_for(_plan))

    def encode(_ffmpeg, _plan, _source, output, *_args, **_kwargs):
        decoder = engine._hardware_decode
        used.append(decoder and (decoder.backend, decoder.codec))
        output.write_bytes(b"result")
        return output

    monkeypatch.setattr(engine, "_run_one_attempt", encode)
    engine.encode(plan)
    assert used == [(expected, codec) if expected else None]


def auto_blend_export(tmp_path, monkeypatch, candidates):
    """An Auto blend export on Windows that tries `candidates`, with every GPU decoder usable."""
    plan = blending_plan(tmp_path)
    plan.video_encoder = "auto"
    plan.rate_control = RC_EXPLICIT_BITRATE
    plan.target_size = 1000
    Path(plan.source).write_bytes(b"source")
    monkeypatch.setattr("tuck.encoding.runner.find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr("tuck.encoding.hardware_decoding.is_linux_desktop", lambda: False)
    monkeypatch.setattr("tuck.encoding.hardware_decoding.device_available", lambda *_: True)
    monkeypatch.setattr(
        "tuck.encoding.runner.get_available_encoders", lambda: frozenset(candidates)
    )
    monkeypatch.setattr("tuck.encoding.runner.auto_encoder_candidates", lambda **_: candidates)
    monkeypatch.setattr("tuck.encoding.runner.tmix_blend", lambda _plan: blend_for(_plan))
    return plan, FFmpegEngine()


def test_auto_decodes_on_amd_only_once_it_reaches_a_cpu_encoder(tmp_path, monkeypatch):
    plan, engine = auto_blend_export(tmp_path, monkeypatch, ("h264_amf", "libx264"))
    used = []

    def encode(_ffmpeg, attempt_plan, _source, output, *_args, **_kwargs):
        decoder = engine._hardware_decode
        used.append((attempt_plan.video_encoder, decoder and decoder.backend))
        if attempt_plan.video_encoder == "h264_amf":
            raise EncodeError("Encoder failed", stderr="Failed to initialise AMF")
        output.write_bytes(b"result")
        return output

    monkeypatch.setattr(engine, "_run_one_attempt", encode)
    engine.encode(plan)
    assert used == [("h264_amf", None), ("libx264", "d3d11va")]


def test_decoder_failure_keeps_later_auto_encoders_on_the_cpu(tmp_path, monkeypatch):
    plan, engine = auto_blend_export(tmp_path, monkeypatch, ("h264_nvenc", "libx264"))
    commands = []

    def run(command, *_args, **_kwargs):
        commands.append(command)
        if len(commands) == 1:
            raise EncodeError(
                "Cannot decode", stderr="[av1 @ 01] Failed setup for format cuda: hwaccel failed"
            )
        if len(commands) == 2:
            raise EncodeError("Encoder failed", stderr="No NVENC capable devices found")
        Path(command[-1]).write_bytes(b"result")

    monkeypatch.setattr(engine, "_run_pass", run)
    engine.encode(plan)
    assert [
        (command[command.index("-c:v", command.index("-i")) + 1], "-hwaccel" in command)
        for command in commands
    ] == [("h264_nvenc", True), ("h264_nvenc", False), ("libx264", False)]


@pytest.mark.parametrize("device", [False, True])
def test_linux_cuda_decoding_does_not_require_hardware_encoding(tmp_path, monkeypatch, device):
    plan = blending_plan(tmp_path)
    plan.rate_control = RC_EXPLICIT_BITRATE
    plan.target_size = 1000
    Path(plan.source).write_bytes(b"source")
    engine = FFmpegEngine()
    active = []
    monkeypatch.setattr("tuck.encoding.runner.find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr("tuck.encoding.hardware_decoding.is_linux_desktop", lambda: True)
    monkeypatch.setattr("tuck.encoding.hardware_decoding.render_devices", lambda: [])
    monkeypatch.setattr("tuck.encoding.hardware_decoding.device_available", lambda *_: device)
    monkeypatch.setattr(
        "tuck.encoding.runner.get_available_encoders", lambda: frozenset({"libx264"})
    )
    monkeypatch.setattr("tuck.encoding.runner.tmix_blend", lambda _plan: blend_for(_plan))

    def encode(_ffmpeg, _plan, _source, output, *_args, **_kwargs):
        active.append(bool(engine._hardware_decode))
        output.write_bytes(b"result")
        return output

    monkeypatch.setattr(engine, "_run_one_attempt", encode)
    assert engine.encode(plan).read_bytes() == b"result"
    assert active == [device]


@pytest.mark.parametrize("backend", ["cuda", "d3d11va", "vaapi"])
def test_hardware_decode_failure_retries_only_once(tmp_path, monkeypatch, backend):
    plan = blending_plan(tmp_path)
    engine = FFmpegEngine()
    engine._tmix = blend_for(plan)
    engine._hardware_decode = HardwareDecode(backend)
    commands = []

    def run(command, *_args, **_kwargs):
        commands.append(command)
        raise EncodeError(
            "Cannot decode",
            stderr=f"[av1 @ 01] Failed setup for format {backend}: hwaccel failed",
        )

    monkeypatch.setattr(engine, "_run_pass", run)
    with pytest.raises(EncodeError):
        engine._run_one_attempt("ffmpeg", plan, Path(plan.source), Path(plan.output), 2, None, 0, 1)
    assert len(commands) == 2


@pytest.mark.parametrize(
    "stderr",
    [
        "No space left on device",
        "Permission denied",
        "Corrupt frame",
        "Error while opening encoder",
    ],
)
def test_unrelated_failure_does_not_restart_export(tmp_path, monkeypatch, stderr):
    plan = blending_plan(tmp_path)
    engine = FFmpegEngine()
    engine._tmix = blend_for(plan)
    engine._hardware_decode = HardwareDecode("cuda")
    commands = []

    def run(command, *_args, **_kwargs):
        commands.append(command)
        raise EncodeError("Export failed", stderr=stderr)

    monkeypatch.setattr(engine, "_run_pass", run)
    with pytest.raises(EncodeError):
        engine._run_one_attempt("ffmpeg", plan, Path(plan.source), Path(plan.output), 2, None, 0, 1)
    assert len(commands) == 1


def nvenc_plan(tmp_path: Path) -> EncodePlan:
    plan = blending_plan(tmp_path)
    plan.video_encoder = "h264_nvenc"
    return plan


def test_cuda_blend_keeps_the_pictures_on_the_gpu_for_nvenc(tmp_path):
    plan = nvenc_plan(tmp_path)
    blend = blend_for(plan)
    decode = HardwareDecode("cuda")
    gpu = build_base_cmd(
        "ffmpeg", plan, Path(plan.source), blend=blend, hardware_decode=decode, cuda_blend=True
    )
    graph = gpu[gpu.index("-filter_complex") + 1]
    assert "equal_cuda=frames=5:weights='1 1 1 1 1':uniform=1:enable='between(n,4,599)" in graph
    assert "hwdownload" not in graph and "tmix" not in graph and "mix=" not in graph
    assert gpu[gpu.index("-pix_fmt") + 1] == "cuda"
    cpu = build_base_cmd("ffmpeg", plan, Path(plan.source), blend=blend, hardware_decode=decode)
    graph = cpu[cpu.index("-filter_complex") + 1]
    assert "equal_cuda" not in graph and "hwdownload" in graph
    assert cpu[cpu.index("-pix_fmt") + 1] == "yuv420p"
    # uneven weights keep FFmpeg's float sum, as mix does on the CPU
    uneven = replace(
        blend,
        pieces=(
            replace(blend.pieces[0], weights=(Fraction(1, 2), *(Fraction(1),) * 3, Fraction(1, 2))),
        ),
    )
    gpu = build_base_cmd(
        "ffmpeg", plan, Path(plan.source), blend=uneven, hardware_decode=decode, cuda_blend=True
    )
    assert (
        "equal_cuda=frames=5:weights='0.5 1 1 1 0.5':enable="
        in gpu[gpu.index("-filter_complex") + 1]
    )


@pytest.mark.parametrize(
    "change",
    [
        lambda plan, blend: (replace(plan, video_encoder="libx264"), blend),
        lambda plan, blend: (replace(plan, ten_bit=True, video_encoder="hevc_nvenc"), blend),
        lambda plan, blend: (plan, replace(blend, weighted=True)),
        lambda plan, blend: (
            plan,
            replace(blend, pieces=(replace(blend.pieces[0], weights=(Fraction(1),) * 33),)),
        ),
        lambda plan, blend: (
            replace(plan, source_info=replace(plan.source_info, width=1918)),
            blend,
        ),
        lambda plan, blend: (replace(plan, segments=[Segment(0, 2, timeline_start=1)]), blend),
    ],
)
def test_cuda_blend_leaves_what_the_gpu_route_cant_do_on_the_cpu(tmp_path, change):
    plan, blend = change(nvenc_plan(tmp_path), blend_for(nvenc_plan(tmp_path)))
    cmd = build_base_cmd(
        "ffmpeg",
        plan,
        Path(plan.source),
        blend=blend,
        hardware_decode=HardwareDecode("cuda"),
        cuda_blend=True,
    )
    assert "equal_cuda" not in " ".join(cmd)
    assert cmd[cmd.index("-pix_fmt") + 1] != "cuda"


def test_cuda_blend_failure_blends_on_the_cpu_and_keeps_gpu_decoding(tmp_path, monkeypatch, caplog):
    plan = nvenc_plan(tmp_path)
    engine = FFmpegEngine()
    engine._tmix = blend_for(plan)
    engine._hardware_decode = HardwareDecode("cuda")
    engine._cuda_blend = True
    commands = []

    def run(command, *_args, **_kwargs):
        commands.append(command)
        if len(commands) == 1:
            Path(plan.output).write_bytes(b"partial")
            raise EncodeError(
                "Blend failed", stderr="[Parsed_equal_cuda_2 @ 01] cuLaunchKernel failed"
            )
        assert not Path(plan.output).exists()

    monkeypatch.setattr(engine, "_run_pass", run)
    engine._run_one_attempt("ffmpeg", plan, Path(plan.source), Path(plan.output), 2, None, 0, 1)
    assert "equal_cuda" in commands[0][commands[0].index("-filter_complex") + 1]
    graph = commands[1][commands[1].index("-filter_complex") + 1]
    assert "equal_cuda" not in graph and "hwdownload" in graph and "-hwaccel" in commands[1]
    assert not engine._cuda_blend and engine._hardware_decode is not None
    assert "blending on the CPU" in caplog.text

    # an encoder that can't start isn't the blend's fault; Auto moves on with it
    engine._cuda_blend = True
    commands.clear()

    def no_gpu(command, *_args, **_kwargs):
        commands.append(command)
        raise EncodeError("Encoder failed", stderr="No NVENC capable devices found")

    monkeypatch.setattr(engine, "_run_pass", no_gpu)
    with pytest.raises(EncodeError):
        engine._run_one_attempt("ffmpeg", plan, Path(plan.source), Path(plan.output), 2, None, 0, 1)
    assert len(commands) == 1 and engine._cuda_blend


@pytest.mark.parametrize(
    "filters,expected", [(frozenset({"equal_cuda"}), True), (frozenset(), False)]
)
def test_export_blends_on_cuda_only_where_ffmpeg_has_the_filter(
    tmp_path, monkeypatch, filters, expected
):
    plan = nvenc_plan(tmp_path)
    plan.rate_control = RC_EXPLICIT_BITRATE
    plan.target_size = 1000
    Path(plan.source).write_bytes(b"source")
    engine = FFmpegEngine()
    active = []
    monkeypatch.setattr("tuck.encoding.runner.find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr("tuck.encoding.hardware_decoding.is_linux_desktop", lambda: False)
    monkeypatch.setattr("tuck.encoding.hardware_decoding.device_available", lambda *_: True)
    monkeypatch.setattr(
        "tuck.encoding.runner.get_available_encoders", lambda: frozenset({"libx264", "h264_nvenc"})
    )
    monkeypatch.setattr("tuck.encoding.runner.get_available_filters", lambda: filters)
    monkeypatch.setattr("tuck.encoding.runner.weighted_blend", lambda _plan: None)
    monkeypatch.setattr("tuck.encoding.runner.tmix_blend", lambda _plan: blend_for(_plan))

    def encode(_ffmpeg, _plan, _source, output, *_args, **_kwargs):
        active.append((bool(engine._hardware_decode), engine._cuda_blend))
        output.write_bytes(b"result")
        return output

    monkeypatch.setattr(engine, "_run_one_attempt", encode)
    engine.encode(plan)
    assert active == [(True, expected)]
    assert not engine._cuda_blend


@pytest.mark.ffmpeg
@pytest.mark.parametrize(("fps", "amount"), [(60, 1), (40, 1), (30, 0.8)])
def test_cuda_blend_makes_the_cpu_blends_pictures(tmp_path, skip_if_no_ffmpeg, fps, amount):
    import subprocess

    from tuck.encoding.capabilities import get_available_filters
    from tuck.encoding.frame_blending import tmix_blend
    from tuck.media_tools import find_ffmpeg
    from tuck.probe import probe

    ffmpeg = find_ffmpeg() or "ffmpeg"
    if "equal_cuda" not in get_available_filters():
        pytest.skip("this FFmpeg has no CUDA blend filter")
    source = tmp_path / "source.mp4"
    subprocess.run(
        [
            *(
                ffmpeg,
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=256x144:rate=120:duration=2",
            ),
            *(
                "-c:v",
                "libx265",
                "-preset",
                "ultrafast",
                "-x265-params",
                "log-level=error",
                str(source),
            ),
        ],
        check=True,
    )
    info = probe(source)
    plan = EncodePlan(
        source=str(source),
        output=str(tmp_path / "output.mp4"),
        source_info=info,
        target_fps=fps,
        video_encoder="h264_nvenc",
        two_pass=False,
        audio_enabled=False,
        segments=[Segment(0.31, 1.77)],
        frame_blending=FrameBlending(enabled=True, amount=amount),
    )
    blend = tmix_blend(plan)
    decode = HardwareDecode("cuda", codec="hevc")
    assert blend is not None and can_blend_on_cuda(plan, blend, decode)

    def pictures(cuda: bool) -> list[str]:
        cmd = build_base_cmd(
            ffmpeg, plan, source, blend=blend, hardware_decode=decode, cuda_blend=cuda
        )
        cmd = cmd[: len(cmd) - 1 - cmd[::-1].index("-c:v")]
        if cuda:
            at = cmd.index("-filter_complex") + 1
            cmd[at] = cmd[at].removesuffix("[vout]") + ",hwdownload,format=nv12[vout]"
        result = subprocess.run(
            [*cmd, "-f", "framemd5", "-pix_fmt", "nv12", "-"], capture_output=True, text=True
        )
        if result.returncode != 0:
            pytest.skip(f"CUDA isn't usable here: {result.stderr.strip().splitlines()[-1:]}")
        return [
            line.rsplit(",", 1)[-1].strip()
            for line in result.stdout.splitlines()
            if line and not line.startswith("#")
        ]

    cpu, gpu = pictures(False), pictures(True)
    assert cpu and gpu == cpu


@pytest.mark.ffmpeg
def test_loop_repeats_the_pictures_the_cuda_blend_holds(skip_if_no_ffmpeg):
    import subprocess

    from tuck.media_tools import find_ffmpeg

    def pictures(filters: str) -> list[str]:
        result = subprocess.run(
            [
                *(find_ffmpeg() or "ffmpeg", "-v", "error", "-f", "lavfi"),
                *("-i", "testsrc=size=32x32:rate=10:duration=1", "-vf", filters),
                *("-f", "framemd5", "-"),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        lines = [line for line in result.stdout.splitlines() if line and not line.startswith("#")]
        return [line.rsplit(",", 1)[-1].strip() for line in lines]

    plain = pictures("null")
    # the CUDA blend holds its first and last pictures with loop where the CPU uses tpad
    assert pictures("loop=loop=2:size=1:start=0") == plain[:1] * 2 + plain
    assert pictures(f"loop=loop=1:size=1:start={len(plain)}") == plain + plain[-1:]
    assert pictures("tpad=start_mode=clone:start=2:stop_mode=clone:stop=1") == (
        plain[:1] * 2 + plain + plain[-1:]
    )
