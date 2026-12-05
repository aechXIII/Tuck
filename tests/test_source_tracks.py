import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from tuck.joining.plan import AudioFacts, JoinSource, VideoFacts, encode_graph
from tuck.media_server import MediaServer
from tuck.media_tools import find_ffmpeg
from tuck.models import PlanRequest, Profile, SourceAudioTrack, SourceTrackSetting, VideoInfo
from tuck.planner import plan
from tuck.source_tracks import RATE, decide, starting_mutes

SECONDS = 12
GAME = f"anoisesrc=c=pink:a=0.15:d={SECONDS}:r={RATE}:s=1"
# talking for two seconds out of every four
VOICE = (
    f"anoisesrc=c=white:a=0.1:d={SECONDS}:r={RATE}:s=2,lowpass=f=3000,"
    "volume='if(lt(mod(t,4),2),1,0)':eval=frame"
)
SILENCE = f"anullsrc=r={RATE}:cl=mono,atrim=duration={SECONDS}"


def _recording(path: Path, graph: str, outputs: list[str]) -> Path:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        pytest.skip("ffmpeg not available")
    command = [ffmpeg, "-v", "error", "-y", "-filter_complex", graph]
    for label in outputs:
        command += ["-map", f"[{label}]"]
    command += ["-c:a", "aac", "-b:a", "128k", str(path)]
    subprocess.run(command, check=True, capture_output=True)
    return path


def _mix_and_stems(path: Path) -> Path:
    """Track 1 holds the game and the voice, tracks 2 and 3 hold them again (a few samples off,
    as Medal's are), and track 4 is silent."""
    graph = (
        f"{GAME},asplit=2[g1][g2];{VOICE},asplit=2[v1][v2];"
        "[g1][v1]amix=inputs=2:normalize=0[mix];"
        "[g2]adelay=delays=17S[game];[v2]adelay=delays=5S[voice];"
        f"{SILENCE}[silent]"
    )
    return _recording(path, graph, ["mix", "game", "voice", "silent"])


def test_tracks_the_first_one_holds_and_silent_ones_start_muted(tmp_path):
    source = _mix_and_stems(tmp_path / "medal.m4a")
    check = starting_mutes(source, 4, SECONDS)
    assert check.reasons == (None, "in_mix", "in_mix", "silent")
    assert check.muted == {1, 2, 3}


def test_one_source_a_track_keeps_every_track(tmp_path):
    graph = f"{GAME}[game];{VOICE}[voice]"
    source = _recording(tmp_path / "obs.m4a", graph, ["game", "voice"])
    assert starting_mutes(source, 2, SECONDS).reasons == (None, None)


def test_a_microphone_that_hears_the_game_keeps_its_callout(tmp_path):
    # the second track has the game in it too, as an open microphone near the speakers does,
    # and one callout the first track doesn't have
    graph = (
        f"{GAME},asplit=2[game][heard];"
        f"anoisesrc=c=white:a=0.15:d={SECONDS}:r={RATE}:s=3,lowpass=f=3000,"
        "volume='between(t,5,7)':eval=frame[callout];"
        "[heard][callout]amix=inputs=2:normalize=0[mic]"
    )
    source = _recording(tmp_path / "nvidia.m4a", graph, ["game", "mic"])
    assert starting_mutes(source, 2, SECONDS).reasons == (None, None)


def test_a_file_that_cant_be_read_mutes_nothing(tmp_path):
    source = tmp_path / "broken.mp4"
    source.write_bytes(b"not a video")
    assert starting_mutes(source, 3, 10.0).reasons == (None, None, None)
    assert starting_mutes(tmp_path / "missing.mp4", 2, 10.0).muted == frozenset()


def test_the_fit_lines_each_track_up_by_its_own_delay():
    rng = np.random.default_rng(4)
    game = rng.standard_normal(10 * RATE).astype(np.float32) * 0.1
    voice = rng.standard_normal(10 * RATE).astype(np.float32) * 0.05
    voice[RATE * 2 : RATE * 4] = 0
    mix = game + 0.6 * voice
    tracks = np.stack([mix, np.roll(game, 30), np.roll(voice, -12)], axis=1)
    assert decide([tracks], [-20.0, -20.0, -26.0], 3) == (None, "in_mix", "in_mix")


def test_pieces_alone_never_call_a_track_silent():
    rng = np.random.default_rng(5)
    game = rng.standard_normal(10 * RATE).astype(np.float32) * 0.1
    quiet = np.zeros(10 * RATE, dtype=np.float32)
    tracks = np.stack([game, game, quiet], axis=1)
    assert decide([tracks], None, 3) == (None, "in_mix", None)
    assert decide([tracks], [-20.0, -20.0, -200.0], 3) == (None, "in_mix", "silent")


def _info(path: Path, tracks: int) -> VideoInfo:
    return VideoInfo(
        path=str(path),
        duration=float(SECONDS),
        width=1280,
        height=720,
        fps=30.0,
        video_codec="h264",
        audio_codec="aac",
        audio_codecs=["aac"] * tracks,
        audio_bitrate=128_000,
        audio_channels=1,
        audio_sample_rate=RATE,
        audio_stream_count=tracks,
        has_audio=True,
    )


def test_an_export_nobody_set_tracks_for_leaves_out_the_doubled_ones(tmp_path):
    # Send To and the command line: no track settings in the request
    source = _mix_and_stems(tmp_path / "medal.m4a")
    result = plan(source, Profile(name="Send To", two_pass=False), source_info=_info(source, 4))
    assert result.source_audio_tracks == [SourceAudioTrack(0)]


def test_tracks_set_on_the_page_win_over_the_check(tmp_path):
    source = _mix_and_stems(tmp_path / "medal.m4a")
    request = PlanRequest(source_audio_extra_tracks=[SourceTrackSetting()] * 3)
    result = plan(
        source,
        Profile(name="Page", two_pass=False),
        request=request,
        source_info=_info(source, 4),
    )
    assert [track.index for track in result.source_audio_tracks or []] == [0, 1, 2, 3]


def _join_source(name: str, tracks: int, muted: frozenset[int] = frozenset()) -> JoinSource:
    video = VideoFacts(
        codec="h264",
        profile="High",
        width=1920,
        height=1080,
        pixel_format="yuv420p",
        aspect="1:1",
        rate=Fraction(60),
        field_order="progressive",
        color=("", "", "", ""),
        rotation=0,
        extradata="",
    )
    audio = AudioFacts("aac", "LC", RATE, 2, "stereo", "")
    return JoinSource(Path(name), 10.0, video, (audio,) * tracks, muted)


def test_an_encoded_join_mixes_only_the_tracks_that_play():
    graph, has_audio = encode_graph(
        [_join_source("a.mp4", 6, frozenset({1, 2, 3, 4})), _join_source("b.mp4", 2)],
        vaapi=False,
    )
    assert has_audio
    # the first video keeps tracks 1 and 6, the second both of its own
    assert "[0:a:0]" in graph and "[0:a:5]" in graph
    assert not any(f"[0:a:{track}]" in graph for track in (1, 2, 3, 4))
    assert "[a0t0][a0t5]amix=inputs=2" in graph
    assert "[a1t0][a1t1]amix=inputs=2" in graph


def test_a_join_source_left_with_one_track_isnt_mixed():
    graph, _ = encode_graph([_join_source("a.mp4", 3, frozenset({1, 2}))], vaapi=False)
    assert "amix" not in graph
    assert "[0:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[a0]" in graph


def test_the_page_asks_on_a_media_worker_and_gets_a_reason_a_track(tmp_path, monkeypatch):
    import tuck.settings as settings_mod
    from tuck.bridge import BridgeAPI
    from tuck.sidecar import handlers
    from tuck.sidecar.server import MEDIA_METHODS

    assert "check_source_tracks" in MEDIA_METHODS
    assert "check_source_tracks" in handlers._HANDLERS
    for folder in ("_config_dir", "_data_dir", "_cache_dir"):
        monkeypatch.setattr(settings_mod, folder, lambda: tmp_path)
    monkeypatch.setattr("tuck.bridge.get_media_server", MediaServer)
    api = BridgeAPI()
    source = _mix_and_stems(tmp_path / "medal.m4a")
    monkeypatch.setattr(api, "_probe_once", lambda _path: _info(source, 4))
    assert api.check_source_tracks(str(source)) == {
        "ok": True,
        "tracks": [None, "in_mix", "in_mix", "silent"],
    }
    monkeypatch.setattr(api, "_probe_once", lambda _path: _info(source, 1))
    assert api.check_source_tracks(str(source)) == {"ok": True, "tracks": [None]}
