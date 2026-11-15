from dataclasses import replace
from fractions import Fraction

import pytest

from tuck.encoding import frame_blending
from tuck.encoding.command import _tmix_graph, can_hardware_decode_blend
from tuck.models import EncodePlan, FrameBlending, Segment, VideoInfo


def plan_for(duration=19.166667, **settings):
    return EncodePlan(
        source="source.mp4",
        output="output.mp4",
        source_info=VideoInfo(
            "source.mp4",
            duration,
            2560,
            1440,
            300,
            "av1",
            pixel_format="yuv420p",
            color_space="bt709",
            color_range="pc",
            color_transfer="bt709",
            color_primaries="bt709",
        ),
        target_fps=60,
        frame_blending=FrameBlending(enabled=True, curve="gaussian", **settings),
    )


def expanded(blend):
    result = []
    for piece in blend.pieces:
        frames = [
            [(end - len(piece.weights) + 1 + i, int(w)) for i, w in enumerate(piece.weights) if w]
            for end in range(piece.first, piece.last + 1, piece.step)
        ]
        result.extend([frames[0]] * piece.lead + frames + [frames[-1]] * piece.trail)
    return result


@pytest.mark.parametrize(
    "duration,count,outputs,last",
    [
        (19.166667, 5750, 1151, [(5747, 4400), (5748, 21565), (5749, 39571)]),
        (119.466667, 35837, 7169, [(35836, 65536)]),
    ],
)
def test_weighted_yuv_keeps_the_checked_gaussian_windows(
    monkeypatch, duration, count, outputs, last
):
    monkeypatch.setattr(
        frame_blending,
        "_frame_grid_samples",
        lambda *_: ([Fraction(i, 300) for i in range(count)], Fraction(1, 300)),
        raising=False,
    )
    blend = frame_blending.weighted_blend(plan_for(duration))
    assert blend is not None and blend.weighted
    windows = expanded(blend)
    assert len(windows) == outputs
    assert windows[0] == list(zip(range(5), [6339, 15758, 21342, 15758, 6339], strict=True))
    assert windows[-1] == last
    if count == 35837:
        assert windows[-2] == [(35835, 6339), (35836, 59197)]
    assert all(sum(weight for _, weight in window) == 65536 for window in windows)
    assert can_hardware_decode_blend(plan_for(duration), blend)


def even_grid(monkeypatch):
    monkeypatch.setattr(
        frame_blending,
        "_frame_grid_samples",
        lambda *_: ([Fraction(i, 300) for i in range(5750)], Fraction(1, 300)),
    )


@pytest.mark.parametrize(
    ("changes", "route"),
    [
        ({}, ("", "")),
        ({"pixel_format": "rgb24"}, ("rgb", "")),
        # the frame-by-frame path's matrix: BT.709 for unknown colours at 720p and up
        ({"color_space": "unknown"}, ("bt709", "")),
        ({"color_space": "smpte170m"}, ("bt601", "")),
        ({"color_transfer": "unknown"}, ("bt709", "")),
        ({"variable_frame_rate": True}, None),
        ({"display_rotation": 90}, None),
        ({"pixel_format": "nv12"}, None),
    ],
)
def test_weighted_blend_picks_the_planes_rgb_or_the_frame_by_frame_path(
    monkeypatch, changes, route
):
    even_grid(monkeypatch)
    plan = plan_for()
    plan.source_info = replace(plan.source_info, **changes)
    blend = frame_blending.weighted_blend(plan)
    if route is None:
        assert blend is None
    else:
        assert blend is not None and (blend.rgb_matrix, blend.linear_transfer) == route


def test_weighted_blend_takes_linear_light_and_leaves_edited_timelines(monkeypatch):
    even_grid(monkeypatch)
    blend = frame_blending.weighted_blend(plan_for(linear_light=True))
    assert blend is not None and (blend.rgb_matrix, blend.linear_transfer) == ("bt709", "bt709")
    # Equal in linear light can't stay in the planes either
    equal = plan_for(linear_light=True)
    equal.frame_blending = replace(equal.frame_blending, curve="equal")
    assert frame_blending.weighted_blend(equal) is not None
    gamma = plan_for(linear_light=True)
    gamma.source_info = replace(gamma.source_info, color_transfer="gamma28")
    assert frame_blending.weighted_blend(gamma) is None
    plan = plan_for()
    plan.segments = [Segment(0, 1), Segment(3, 4)]
    assert frame_blending.weighted_blend(plan) is None


def test_weighted_yuv_downloads_once_and_preserves_all_end_windows(monkeypatch):
    monkeypatch.setattr(
        frame_blending,
        "_frame_grid_samples",
        lambda *_: ([Fraction(i, 300) for i in range(5750)], Fraction(1, 300)),
        raising=False,
    )
    blend = frame_blending.weighted_blend(plan_for())
    software = ";".join(_tmix_graph(blend, []))
    cuda = ";".join(_tmix_graph(blend, [], download=True))
    assert cuda.count("hwdownload") == 1
    assert cuda.replace("hwdownload,format=nv12,", "") == software
    assert "weights='4400 21565 39571'" in software
    assert "range=full" in software


@pytest.mark.parametrize("returncode,expected", [(0, True), (1, False)])
def test_linux_cuda_device_probe_works_without_hardware_encoding(monkeypatch, returncode, expected):
    from types import SimpleNamespace

    from tuck.encoding import hardware_decoding

    commands = []

    def run(command, **kwargs):
        commands.append(command)
        assert kwargs["stdin"] is not None
        return SimpleNamespace(returncode=returncode, stderr=b"device unavailable")

    monkeypatch.setattr(hardware_decoding.subprocess, "run", run)
    assert (
        hardware_decoding.device_available("ffmpeg", hardware_decoding.HardwareDecode("cuda"))
        is expected
    )
    assert "-init_hw_device" in commands[0]
    assert "h264_nvenc" not in commands[0]


@pytest.mark.ffmpeg
def test_weighted_yuv_preserves_rejection_of_interlaced_sources(tmp_path, skip_if_no_ffmpeg):
    import subprocess

    import av

    from tuck.encoding.runner import FFmpegEngine
    from tuck.media_tools import find_ffmpeg
    from tuck.models.encoding_policy import RCM_CRF, WORKFLOW_UPSCALE
    from tuck.probe import probe

    source = tmp_path / "interlaced.mp4"
    subprocess.run(
        [
            find_ffmpeg(),
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=64x48:rate=50:duration=1",
            "-c:v",
            "libx264",
            "-flags",
            "+ilme+ildct",
            "-x264-params",
            "tff=1",
            "-color_range",
            "tv",
            "-vf",
            "setparams=colorspace=bt709:color_trc=bt709:color_primaries=bt709",
            "-colorspace",
            "bt709",
            "-color_trc",
            "bt709",
            "-color_primaries",
            "bt709",
            str(source),
        ],
        check=True,
    )
    with av.open(str(source)) as container:
        assert next(container.decode(video=0)).interlaced_frame
    info = probe(source)
    plan = EncodePlan(
        source=str(source),
        output=str(tmp_path / "output.mp4"),
        source_info=info,
        target_width=64,
        target_height=48,
        target_fps=25,
        two_pass=False,
        workflow=WORKFLOW_UPSCALE,
        rate_control_method=RCM_CRF,
        video_encoder="libx264",
        audio_enabled=False,
        frame_blending=FrameBlending(enabled=True, curve="gaussian"),
    )
    assert frame_blending.weighted_blend(plan) is None
    with pytest.raises(ValueError, match="progressive video"):
        FFmpegEngine().encode(plan)


@pytest.mark.ffmpeg
@pytest.mark.parametrize("audio_enabled", [False, True])
def test_weighted_yuv_keeps_final_hold_when_audio_outlasts_video(
    tmp_path, skip_if_no_ffmpeg, audio_enabled
):
    import subprocess

    import av

    from tuck.encoding.runner import FFmpegEngine
    from tuck.media_tools import find_ffmpeg
    from tuck.models.encoding_policy import RCM_CRF, WORKFLOW_UPSCALE
    from tuck.probe import probe

    source = tmp_path / "source.mp4"
    subprocess.run(
        [
            find_ffmpeg(),
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=64x48:rate=300:duration=1.056666667",
            "-f",
            "lavfi",
            "-i",
            "sine=duration=1.068:sample_rate=48000",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-vf",
            "setparams=colorspace=bt709:color_trc=bt709:color_primaries=bt709",
            "-color_range",
            "tv",
            "-c:a",
            "aac",
            str(source),
        ],
        check=True,
        capture_output=True,
    )
    info = probe(source)
    plan = EncodePlan(
        source=str(source),
        output=str(tmp_path / "output.mp4"),
        source_info=info,
        target_width=64,
        target_height=48,
        target_fps=60,
        two_pass=False,
        workflow=WORKFLOW_UPSCALE,
        rate_control_method=RCM_CRF,
        preset="ultrafast",
        video_encoder="libx264",
        audio_bitrate=128_000,
        audio_sample_rate=48_000,
        audio_enabled=audio_enabled,
        frame_blending=FrameBlending(enabled=True, curve="gaussian"),
    )
    blend = frame_blending.weighted_blend(plan)
    assert blend is not None
    expected = len(expanded(blend))
    assert len(blend.pieces) == 3
    output = FFmpegEngine().encode(plan)
    with av.open(str(output)) as container:
        assert len(container.streams.audio) == int(audio_enabled)
        if audio_enabled:
            audio = container.streams.audio[0]
            assert abs(float(audio.duration * audio.time_base) - info.duration) < 0.002
        frames = list(container.decode(video=0))
    assert len(frames) == expected
    assert frames[-1].pts * frames[-1].time_base == Fraction(expected - 1, 60)


@pytest.mark.ffmpeg
@pytest.mark.parametrize("amount", [0.5, 1, 2, 4])
@pytest.mark.parametrize(
    "curve", ["gaussian", "triangular", "ascending", "descending", "vegas", "custom"]
)
def test_weighted_yuv_export_keeps_pixels_and_its_last_frame(
    tmp_path, skip_if_no_ffmpeg, amount, curve
):
    import subprocess

    import av
    import numpy as np

    from tuck.encoding import runner
    from tuck.media_tools import find_ffmpeg
    from tuck.models.encoding_policy import RCM_CRF, WORKFLOW_UPSCALE
    from tuck.probe import probe

    source = tmp_path / "source.mp4"
    subprocess.run(
        [
            find_ffmpeg(),
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=64x48:rate=12:duration=1",
            "-c:v",
            "libx264",
            "-crf",
            "0",
            "-vf",
            "setparams=colorspace=bt709:color_trc=bt709:color_primaries=bt709",
            "-color_range",
            "tv",
            "-colorspace",
            "bt709",
            "-color_trc",
            "bt709",
            "-color_primaries",
            "bt709",
            str(source),
        ],
        check=True,
        capture_output=True,
    )
    plan = EncodePlan(
        source=str(source),
        output=str(tmp_path / "output.mp4"),
        source_info=probe(str(source)),
        target_width=64,
        target_height=48,
        target_fps=4,
        workflow=WORKFLOW_UPSCALE,
        rate_control_method=RCM_CRF,
        two_pass=False,
        preset="ultrafast",
        crf=0,
        audio_enabled=False,
        frame_blending=FrameBlending(
            enabled=True,
            curve="equal" if curve == "custom" else curve,
            amount=amount,
            custom_weights=(0, 3, 1, 0, 7) if curve == "custom" else (),
        ),
    )
    blend = frame_blending.weighted_blend(plan)
    assert blend is not None
    output = runner.FFmpegEngine().encode(plan)
    with av.open(str(output)) as container:
        frames = list(container.decode(video=0))
    assert len(frames) == 4
    assert [frame.pts * frame.time_base for frame in frames] == [Fraction(n, 4) for n in range(4)]
    with av.open(str(source)) as container:
        source_pixels = [
            frame.to_ndarray(format="yuv420p").astype(np.float64)
            for frame in container.decode(video=0)
        ]
    for frame, window in zip(frames, expanded(blend), strict=True):
        expected = np.rint(sum(source_pixels[i] * weight for i, weight in window) / 65536)
        assert np.max(np.abs(frame.to_ndarray(format="yuv420p").astype(int) - expected)) <= 1


@pytest.mark.parametrize(
    ("first", "frames", "start", "end"),
    [
        (Fraction(0), 301, 0.2371, 0.8913),
        # past two seconds the frame-by-frame path seeks instead of reading from the start
        (Fraction(0), 1000, 2.4371, 3.1),
        (Fraction(0), 1000, 2.4371, None),
        # a recording whose video starts after its sound: the first picture is held from zero
        (Fraction(1, 125), 301, 0.0, None),
        (Fraction(1, 125), 301, 0.0, 0.7),
    ],
)
@pytest.mark.parametrize("curve", ["gaussian", "vegas", "custom"])
@pytest.mark.parametrize("amount", [0.5, 2])
def test_weighted_yuv_matches_the_reference_windows_of_a_cut(
    monkeypatch, first, frames, start, end, curve, amount
):
    import numpy as np

    times = [first + Fraction(i, 300) for i in range(frames)]
    duration = float(times[-1] + Fraction(1, 300))
    plan = plan_for(duration)
    plan.segments = [Segment(start, duration if end is None else end)]
    plan.frame_blending = FrameBlending(
        enabled=True,
        curve="equal" if curve == "custom" else curve,
        amount=amount,
        custom_weights=(0, 3, 1, 0, 7) if curve == "custom" else (),
    )

    def sampled(_source, segments, margin, *_):
        segment = segments[0]
        low, high = Fraction(segment.start) - margin, Fraction(segment.end) + margin
        return [t for t in times if low <= t <= high], Fraction(1, 300)

    monkeypatch.setattr(frame_blending, "_frame_grid_samples", sampled)
    blend = frame_blending.weighted_blend(plan)
    assert blend is not None
    offset = times.index(sampled(None, plan.segments, 1 / Fraction(60))[0][0])
    expected = []

    def sources(*_):
        for n, t in enumerate(times):
            yield float(t), np.array([[[n & 255, n >> 8, 0]]], dtype=np.uint8)

    def capture(weighted, *_):
        weights = frame_blending._integer_weights([weight for _, weight in weighted])
        expected.append(
            [
                (int(pixels[0, 0, 0]) + 256 * int(pixels[0, 0, 1]), weight)
                for (pixels, _), weight in zip(weighted, weights, strict=True)
                if weight
            ]
        )
        return weighted[0][0]

    monkeypatch.setattr(frame_blending, "_source_frames", sources)
    monkeypatch.setattr(frame_blending, "_blend", capture)
    monkeypatch.setattr(frame_blending, "_workers", lambda: 1)
    list(frame_blending.blended_frames(plan, lambda: None))
    actual = [[(offset + i, w) for i, w in window] for window in expanded(blend)]
    assert len(actual) == len(expected)
    for a, b in zip(actual, expected, strict=True):
        a, b = dict(a), dict(b)
        assert max(abs(a.get(i, 0) - b.get(i, 0)) for i in a.keys() | b.keys()) <= 1
    # the shared trim starts half a frame before the first frame the windows count from
    assert blend.pieces[0].start == times[offset] - Fraction(1, 600)


@pytest.mark.parametrize(
    "curve", ["gaussian", "triangular", "ascending", "descending", "vegas", "custom"]
)
@pytest.mark.parametrize("amount", [0.5, 1, 2, 4])
def test_weighted_yuv_keeps_reference_window_placement_and_density(monkeypatch, curve, amount):
    import numpy as np

    plan = plan_for(1.003334, amount=amount)
    plan.frame_blending = FrameBlending(
        enabled=True,
        curve="equal" if curve == "custom" else curve,
        amount=amount,
        custom_weights=(0, 3, 1, 0, 7) if curve == "custom" else (),
    )
    times = [Fraction(i, 300) for i in range(301)]
    monkeypatch.setattr(frame_blending, "_frame_grid_samples", lambda *_: (times, Fraction(1, 300)))
    blend = frame_blending.weighted_blend(plan)
    assert blend is not None
    expected = []

    def sources(*_):
        for n, t in enumerate(times):
            yield float(t), np.array([[[n & 255, n >> 8, 0]]], dtype=np.uint8)

    def capture(weighted, *_):
        weights = frame_blending._integer_weights([weight for _, weight in weighted])
        expected.append(
            [
                (int(pixels[0, 0, 0]) + 256 * int(pixels[0, 0, 1]), weight)
                for (pixels, _), weight in zip(weighted, weights, strict=True)
                if weight
            ]
        )
        return weighted[0][0]

    monkeypatch.setattr(frame_blending, "_source_frames", sources)
    monkeypatch.setattr(frame_blending, "_blend", capture)
    monkeypatch.setattr(frame_blending, "_workers", lambda: 1)
    list(frame_blending.blended_frames(plan, lambda: None))
    actual = expanded(blend)
    assert len(actual) == len(expected)
    for a, b in zip(actual, expected, strict=True):
        a, b = dict(a), dict(b)
        # a stable window avoids float timestamp noise in remainder ties
        assert max(abs(a.get(i, 0) - b.get(i, 0)) for i in a.keys() | b.keys()) <= 1


@pytest.mark.ffmpeg
@pytest.mark.parametrize(("pixel_format", "color_range"), [("yuvj420p", "pc"), ("yuv420p", "tv")])
def test_weighted_yuv_export_of_a_cut_seeks_and_keeps_pixels_and_range(
    tmp_path, skip_if_no_ffmpeg, monkeypatch, pixel_format, color_range
):
    import subprocess

    import av
    import numpy as np

    from tuck.encoding import runner
    from tuck.media_tools import find_ffmpeg
    from tuck.models.encoding_policy import RCM_CRF, WORKFLOW_UPSCALE
    from tuck.probe import probe

    source = tmp_path / "source.mp4"
    tags = ["-colorspace", "bt709", "-color_trc", "bt709", "-color_primaries", "bt709"]
    subprocess.run(
        [
            find_ffmpeg(),
            *("-v", "error", "-f", "lavfi", "-i", "testsrc2=size=64x48:rate=12:duration=4"),
            *("-f", "lavfi", "-i", "sine=duration=4", "-c:a", "aac"),
            *("-vf", "setparams=colorspace=bt709:color_trc=bt709:color_primaries=bt709"),
            *("-c:v", "libx264", "-crf", "0", "-g", "6", "-pix_fmt", pixel_format),
            *("-color_range", color_range, *tags, str(source)),
        ],
        check=True,
        capture_output=True,
    )
    info = probe(str(source))
    assert (info.pixel_format, info.color_range) == (pixel_format, color_range)
    plan = EncodePlan(
        source=str(source),
        output=str(tmp_path / "output.mp4"),
        source_info=info,
        target_width=64,
        target_height=48,
        target_fps=4,
        segments=[Segment(1.79, 3.43)],
        workflow=WORKFLOW_UPSCALE,
        rate_control_method=RCM_CRF,
        two_pass=False,
        preset="ultrafast",
        crf=0,
        audio_bitrate=128_000,
        frame_blending=FrameBlending(enabled=True, curve="gaussian"),
    )
    blend = frame_blending.weighted_blend(plan)
    # keyframes every half second; the last one an eighth of a second before the first frame used
    assert blend is not None and blend.seek == 1
    commands = []
    build_base_cmd = runner.build_base_cmd

    def record(*args, **kwargs):
        commands.append(build_base_cmd(*args, **kwargs))
        return commands[-1]

    monkeypatch.setattr(runner, "build_base_cmd", record)
    output = runner.FFmpegEngine().encode(plan)
    assert "-copyts" in commands[-1]
    with av.open(str(output)) as container:
        video = container.streams.video[0]
        assert video.codec_context.color_range == (2 if color_range == "pc" else 1)
        assert container.streams.audio
        frames = list(container.decode(video))
    windows = expanded(blend)
    assert len(frames) == len(windows) == 7
    assert [frame.pts * frame.time_base for frame in frames] == [Fraction(n, 4) for n in range(7)]
    with av.open(str(source)) as container:
        planes = [
            frame.to_ndarray(format=pixel_format).astype(np.float64)
            for frame in container.decode(video=0)
        ]
    # the windows count from the first frame sampled, a quarter second before the cut
    offset = round((float(blend.pieces[0].start) + 1 / 24) * 12)
    for frame, window in zip(frames, windows, strict=True):
        expected = np.rint(sum(planes[offset + i] * weight for i, weight in window) / 65536)
        # each in its own format: converting full-range planes to yuv420p squeezes their range
        assert frame.format.name == pixel_format
        assert np.max(np.abs(frame.to_ndarray(format=pixel_format).astype(int) - expected)) <= 1


def _tagged_source(
    path,
    *,
    colorspace="bt709",
    transfer="bt709",
    pixel_format="yuv420p",
    color_range="tv",
    pattern="testsrc2=size=64x48:rate=60:duration=2",
):
    import subprocess

    from tuck.media_tools import find_ffmpeg

    tags = f"colorspace={colorspace}:color_trc={transfer}:color_primaries=bt709"
    subprocess.run(
        [
            find_ffmpeg(),
            *("-v", "error", "-f", "lavfi", "-i", pattern),
            *("-vf", f"setparams={tags}", "-c:v", "libx264", "-crf", "0", "-g", "30"),
            *("-pix_fmt", pixel_format, "-color_range", color_range, str(path)),
        ],
        check=True,
        capture_output=True,
    )


@pytest.mark.ffmpeg
@pytest.mark.parametrize(
    ("colorspace", "transfer", "linear_light", "size"),
    [
        ("smpte170m", "smpte170m", False, (64, 48)),
        ("bt709", "bt709", False, (48, 36)),
        ("bt709", "bt709", True, (64, 48)),
        ("smpte170m", "smpte170m", True, (64, 48)),
        ("bt709", "iec61966-2-1", True, (64, 48)),
        ("bt709", "linear", True, (48, 36)),
    ],
)
def test_rgb_blend_graph_matches_the_frame_by_frame_export(
    tmp_path, skip_if_no_ffmpeg, monkeypatch, colorspace, transfer, linear_light, size
):
    import av
    import numpy as np

    from tuck.encoding import runner
    from tuck.models.encoding_policy import RCM_CRF, WORKFLOW_UPSCALE
    from tuck.probe import probe

    source = tmp_path / "source.mp4"
    _tagged_source(source, colorspace=colorspace, transfer=transfer)
    info = probe(str(source))
    assert (info.color_space, info.color_transfer) == (colorspace, transfer)

    def plan(name):
        return EncodePlan(
            source=str(source),
            output=str(tmp_path / f"{name}.mp4"),
            source_info=info,
            target_width=size[0],
            target_height=size[1],
            apply_scale=size != (64, 48),
            target_fps=15,
            segments=[Segment(0.41, 1.63)],
            workflow=WORKFLOW_UPSCALE,
            rate_control_method=RCM_CRF,
            two_pass=False,
            preset="ultrafast",
            crf=0,
            audio_enabled=False,
            frame_blending=FrameBlending(
                enabled=True, curve="gaussian", amount=2, linear_light=linear_light
            ),
        )

    blend = frame_blending.weighted_blend(plan("graph"))
    assert blend is not None
    assert blend.rgb_matrix == ("bt601" if colorspace == "smpte170m" else "bt709")
    assert blend.linear_transfer == (transfer if linear_light else "")
    graph = runner.FFmpegEngine().encode(plan("graph"))
    monkeypatch.setattr(runner, "weighted_blend", lambda _plan: None)
    reference = runner.FFmpegEngine().encode(plan("python"))

    def pictures(path):
        with av.open(str(path)) as container:
            return [frame.to_ndarray().astype(int) for frame in container.decode(video=0)]

    ours, theirs = pictures(graph), pictures(reference)
    assert len(ours) == len(theirs) == 19
    difference = np.abs(np.stack(ours) - np.stack(theirs))
    # the same RGB in, and the same rounding up to a tie or a 16-bit linear step
    assert difference.max() <= 1
    assert np.count_nonzero(difference) / difference.size < 0.01


@pytest.mark.parametrize(
    ("changes", "tone_map", "full"),
    [
        ({"color_range": "pc"}, False, True),
        ({"pixel_format": "yuvj420p", "color_range": "unknown"}, False, True),
        ({"color_range": "tv"}, False, False),
        ({"color_range": "unknown"}, False, False),
        # an RGB source becomes limited YUV, and tone mapping ends in limited BT.709
        ({"pixel_format": "rgb24", "color_range": "pc"}, False, False),
        ({"color_range": "pc"}, True, False),
    ],
)
def test_rgb_blends_keep_a_full_range_recording_full(changes, tone_map, full):
    from tuck.encoding.command import _rgb_export_filters

    plan = plan_for()
    plan.source_info = replace(plan.source_info, **changes)
    plan.tone_map_hdr = tone_map
    chain = ",".join(_rgb_export_filters(plan, []))
    assert f"out_range={'pc' if full else 'tv'}" in chain
    assert f"range={'full' if full else 'limited'}" in chain


@pytest.mark.ffmpeg
@pytest.mark.parametrize("graph", [True, False])
def test_rgb_blend_of_a_full_range_recording_stays_full_range(
    tmp_path, skip_if_no_ffmpeg, monkeypatch, graph
):
    import av
    import numpy as np

    from tuck.encoding import runner
    from tuck.models.encoding_policy import RCM_CRF, WORKFLOW_UPSCALE
    from tuck.probe import probe

    source = tmp_path / "source.mp4"
    # a moving ramp over every luma value, black and white included
    ramp = "nullsrc=size=64x48:rate=60:duration=2,format=yuvj420p"
    ramp += ",geq=lum='mod(4*X+N,256)':cb=128:cr=128"
    _tagged_source(source, pixel_format="yuvj420p", color_range="pc", pattern=ramp)
    info = probe(str(source))
    plan = EncodePlan(
        source=str(source),
        output=str(tmp_path / "output.mp4"),
        source_info=info,
        target_width=64,
        target_height=48,
        target_fps=15,
        workflow=WORKFLOW_UPSCALE,
        rate_control_method=RCM_CRF,
        two_pass=False,
        preset="ultrafast",
        crf=0,
        audio_enabled=False,
        frame_blending=FrameBlending(enabled=True, curve="gaussian", linear_light=True),
    )
    assert frame_blending.weighted_blend(plan) is not None
    if not graph:
        monkeypatch.setattr(runner, "weighted_blend", lambda _plan: None)
    output = runner.FFmpegEngine().encode(plan)
    with av.open(str(output)) as container:
        assert container.streams.video[0].codec_context.color_range == 2
        luma = np.stack(
            [f.to_ndarray(format=f.format.name)[:48] for f in container.decode(video=0)]
        )
    with av.open(str(source)) as container:
        source_luma = np.stack(
            [f.to_ndarray(format=f.format.name)[:48] for f in container.decode(video=0)]
        )
    # limited range keeps luma within 16 to 235; the recording and its export both go past it
    assert source_luma.min() < 16 and source_luma.max() > 235
    assert luma.min() < 16 and luma.max() > 235
