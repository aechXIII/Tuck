import io

import pytest

from tuck.app import _parse_sendto_args
from tuck.cli import _do_encode, _profile_with_resolution
from tuck.cli import main as cli_main
from tuck.models import EncodePlan, EncodeProgress


class TestSendToDispatch:
    def test_source_install_rejects_editor_shortcuts_without_changing_existing_files(
        self, tmp_path, monkeypatch, capsys
    ):
        monkeypatch.setattr("sys.frozen", False, raising=False)
        monkeypatch.setattr("tuck.sendto._sendto_dir", lambda: tmp_path)
        monkeypatch.setattr("tuck.sendto._can_create_shortcuts", lambda: False)
        existing = tmp_path / "Tuck.bat"
        contents = "@echo off\nREM TUCK_OWNER_V1\npython -m tuck --sendto-files %*\n"
        existing.write_text(contents, encoding="utf-8")

        assert cli_main(["sendto", "install"]) == 1
        assert "desktop app" in capsys.readouterr().err
        assert existing.read_text(encoding="utf-8") == contents
        assert list(tmp_path.iterdir()) == [existing]

    def test_old_review_shortcut_reports_failure(self, monkeypatch, capsys):
        from tuck import app

        monkeypatch.setattr(
            "sys.argv", ["tuck", "--sendto-action", "review", "--sendto-files", "clip.mp4"]
        )
        monkeypatch.setattr(app, "_ensure_console", lambda: None)

        assert app.main() == 1
        assert "desktop app" in capsys.readouterr().err

    def test_compression_shortcut_preserves_files_profile_and_exit_status(self, monkeypatch):
        from tuck import app

        requests = []

        def encode(files, profile_id=None, task=None):
            requests.append((files, profile_id, task))
            return 7

        monkeypatch.setattr(app, "run_sendto_console", encode)
        monkeypatch.setattr(
            "sys.argv",
            [
                "tuck",
                "--profile-id",
                "discord-50mb",
                "--sendto-action",
                "start",
                "--sendto-files",
                "clip one.mp4",
                "clip two.mp4",
            ],
        )

        assert app.main() == 7
        assert requests == [(["clip one.mp4", "clip two.mp4"], "discord-50mb", None)]

    def test_upscale_shortcut_passes_its_task_to_the_console_run(self, monkeypatch):
        from tuck import app

        requests = []

        def encode(files, profile_id=None, task=None):
            requests.append((files, profile_id, task))
            return 0

        monkeypatch.setattr(app, "run_sendto_console", encode)
        monkeypatch.setattr(
            "sys.argv",
            [
                "tuck",
                "--sendto-action",
                "start",
                "--sendto-task",
                "upscale",
                "--sendto-files",
                "clip.mp4",
            ],
        )

        assert app.main() == 0
        assert requests == [(["clip.mp4"], None, "upscale")]

    def test_packaged_cli_runs_motionades_worker(self, monkeypatch):
        # a Motionade export from Send To or the command line starts TuckCli.exe again as its worker
        import sys

        from tuck import cli_entry
        from tuck.motionade import worker

        jobs = []
        monkeypatch.setattr(worker, "main", lambda: jobs.append(list(sys.argv)))
        monkeypatch.setattr("tuck.cli.main", lambda args: pytest.fail(f"ran the CLI with {args}"))
        monkeypatch.setattr("sys.argv", ["TuckCli.exe", "--motionade-worker", "job.json"])

        assert cli_entry.main() == 0
        assert jobs == [["TuckCli.exe", "--motionade-worker", "job.json"]]

    def test_packaged_cli_routes_upscale_task(self, monkeypatch):
        from tuck import app, cli_entry

        requests = []

        def encode(files, profile_id=None, task=None):
            requests.append((files, profile_id, task))
            return 0

        monkeypatch.setattr(app, "run_sendto_console", encode)
        monkeypatch.setattr(
            "sys.argv",
            [
                "TuckCli.exe",
                "--sendto-action",
                "start",
                "--sendto-task",
                "upscale",
                "--sendto-files",
                "clip.mp4",
            ],
        )

        assert cli_entry.main() == 0
        assert requests == [(["clip.mp4"], None, "upscale")]

    @pytest.mark.parametrize(
        ("task", "message"),
        [("cut", "Lossless cut needs the Tuck editor"), ("trim", "does not know")],
    )
    def test_background_run_refuses_cut_and_unknown_tasks(
        self, task, message, tmp_path, monkeypatch, capsys
    ):
        import builtins

        from tuck import app

        monkeypatch.setattr(app, "_ensure_console", lambda: None)
        monkeypatch.setattr(builtins, "input", lambda _prompt: "")
        video = tmp_path / "clip.mp4"
        video.write_bytes(b"")

        def fail_encode(*_args, **_kwargs):
            raise AssertionError("encoding must not start")

        monkeypatch.setattr("tuck.cli.run_console_encode", fail_encode)

        assert app.run_sendto_console([str(video)], task=task) == 2
        assert message in capsys.readouterr().out


class TestCLISingleInstanceBypass:
    def test_cli_commands_bypass_single_instance(self):

        from tuck.app import _is_cli_invocation

        assert _is_cli_invocation(["tuck", "compress", "file.mp4"])
        assert _is_cli_invocation(["tuck", "upscale", "file.mp4", "--to", "4k"])
        assert _is_cli_invocation(["tuck", "probe", "file.mp4"])
        assert _is_cli_invocation(["tuck", "profiles", "list"])
        assert _is_cli_invocation(["tuck", "settings", "show"])
        assert _is_cli_invocation(["tuck", "sendto", "install"])

    def test_top_level_flags_bypass_single_instance(self):

        from tuck.app import _is_cli_invocation

        assert _is_cli_invocation(["tuck", "--version"])
        assert _is_cli_invocation(["tuck", "--help"])
        assert _is_cli_invocation(["tuck", "-h"])

    def test_no_args_is_not_cli_invocation(self):

        from tuck.app import _is_cli_invocation

        assert not _is_cli_invocation(["tuck"])
        assert not _is_cli_invocation([])

    def test_gui_arg_is_not_cli_invocation(self):

        from tuck.app import _is_cli_invocation

        assert not _is_cli_invocation(["tuck", "gui"])
        assert not _is_cli_invocation(["tuck", "gui", "--files", "a.mp4"])

    def test_unknown_arg_is_not_cli_invocation(self):

        from tuck.app import _is_cli_invocation

        assert not _is_cli_invocation(["tuck", "some_file.mp4"])


class TestCLIIntegration:
    def test_version_flag(self, capsys):
        code = cli_main(["--version"])
        assert code == 0
        captured = capsys.readouterr()
        assert "Tuck" in captured.out

    def test_list_profiles(self, capsys, tmp_path, monkeypatch):
        import tuck.settings as settings_mod

        monkeypatch.setattr(settings_mod, "_config_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_data_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_cache_dir", lambda: tmp_path)

        monkeypatch.setattr(settings_mod, "_settings_manager", None)

        code = cli_main(["profiles", "list"])
        assert code == 0
        captured = capsys.readouterr()
        assert "discord-free" in captured.out
        assert "discord-10mb" not in captured.out
        assert "discord-50mb" in captured.out
        assert "discord-500mb" in captured.out
        # Upscale profiles size the short side, so they show 1440p and 4K, not a box
        assert "1440p" in captured.out
        assert "4K" in captured.out
        assert "2560x1440" not in captured.out

    def test_no_args_shows_help(self, capsys):
        code = cli_main([])
        assert code == 0
        captured = capsys.readouterr()
        assert "usage:" in captured.out.lower() or "tuck" in captured.out.lower()

    def test_probe_missing_file(self, capsys):
        code = cli_main(["probe", "nonexistent_file.mp4"])
        assert code != 0  # Should error

    def test_probe_json(self, skip_if_no_ffprobe, sample_video_path, capsys):
        code = cli_main(["probe", str(sample_video_path), "--json"])

        assert code in (0, 1, 2)

    def test_output_to_a_file_escapes_names_outside_the_code_page(
        self, skip_if_no_ffprobe, sample_video_path, monkeypatch
    ):
        # as Windows writes output sent to a file or a pipe
        video = sample_video_path.with_name("clip ✓.mp4")
        sample_video_path.rename(video)
        stdout = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        monkeypatch.setattr("sys.stdout", stdout)

        assert cli_main(["probe", str(video)]) == 0
        stdout.flush()
        assert b"clip \\u2713.mp4" in stdout.buffer.getvalue()

    def test_compress_missing_profile(self, capsys):
        code = cli_main(["compress", "file.mp4", "--profile", "nonexistent"])
        assert code == 1

    def test_upscale_custom_resolution(self):
        from tuck.models import Profile

        profile = _profile_with_resolution(Profile(name="Upscale"), "2560x1440")
        assert (profile.custom_width, profile.custom_height) == (2560, 1440)

    def test_upscale_rejects_invalid_custom_resolution(self):
        import pytest

        from tuck.models import Profile

        with pytest.raises(ValueError, match="WIDTHxHEIGHT"):
            _profile_with_resolution(Profile(name="Upscale"), "not-a-resolution")

    def test_upscale_rejects_compression_profile(self, capsys, tmp_path, monkeypatch):
        import tuck.settings as settings_mod

        monkeypatch.setattr(settings_mod, "_config_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_data_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_cache_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_settings_manager", None)

        code = cli_main(["upscale", "file.mp4", "--profile", "discord-10mb"])
        assert code == 1
        assert "not upscale" in capsys.readouterr().err

    def test_compress_missing_ffmpeg(self, capsys, tmp_path, monkeypatch):
        import tuck.settings as settings_mod

        monkeypatch.setattr(settings_mod, "_config_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_data_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_cache_dir", lambda: tmp_path)

        dummy = tmp_path / "dummy.mp4"
        dummy.write_text("not a real video")

        monkeypatch.setattr("tuck.media_tools.find_ffmpeg", lambda: None)

        code = cli_main(["compress", str(dummy)])
        assert code == 2

    def test_settings_show(self, capsys, tmp_path, monkeypatch):
        import tuck.settings as settings_mod

        monkeypatch.setattr(settings_mod, "_config_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_data_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_cache_dir", lambda: tmp_path)

        monkeypatch.setattr(settings_mod, "_settings_manager", None)

        code = cli_main(["settings", "show"])
        assert code == 0
        captured = capsys.readouterr()
        assert "SETTINGS" in captured.out
        assert "Default profile" in captured.out

    def test_settings_reset(self, capsys, tmp_path, monkeypatch):
        import tuck.settings as settings_mod

        monkeypatch.setattr(settings_mod, "_config_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_data_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_cache_dir", lambda: tmp_path)

        code = cli_main(["settings", "reset"])
        assert code == 0

    def test_profiles_list(self, capsys, tmp_path, monkeypatch):
        import tuck.settings as settings_mod

        monkeypatch.setattr(settings_mod, "_config_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_data_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_cache_dir", lambda: tmp_path)

        code = cli_main(["profiles", "list"])
        assert code == 0
        captured = capsys.readouterr()
        assert "PROFILES" in captured.out
        assert "Workflow" in captured.out

    def test_profiles_export_import(self, tmp_path, monkeypatch, capsys):
        import tuck.settings as settings_mod

        monkeypatch.setattr(settings_mod, "_config_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_data_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_cache_dir", lambda: tmp_path)

        outfile = tmp_path / "profiles.json"
        code = cli_main(["profiles", "export", str(outfile)])
        assert code == 0
        assert outfile.exists()

        code = cli_main(["profiles", "import", str(outfile)])
        assert code == 0

    def test_profiles_import_preserves_existing(self, tmp_path, monkeypatch, capsys):

        import tuck.settings as settings_mod
        from tuck.models import Profile, export_profiles_json, find_profile_by_id

        monkeypatch.setattr(settings_mod, "_config_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_data_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_cache_dir", lambda: tmp_path)

        monkeypatch.setattr(settings_mod, "_settings_manager", None)

        mgr = settings_mod.get_settings_manager()
        mgr.load()

        user = Profile(name="Unique Pre-Import", profile_id="unique-pre")
        profiles = mgr.get_profiles()
        profiles.append(user)
        mgr.set_profiles(profiles)
        mgr.save()

        new_prof = Profile(name="Exported Profile", profile_id="exported-new")
        export_path = tmp_path / "unique.json"
        export_profiles_json([new_prof], export_path)

        code = cli_main(["profiles", "import", str(export_path)])
        assert code == 0

        imported_mgr = settings_mod.get_settings_manager()
        imported_mgr.load()
        final = imported_mgr.get_profiles()
        assert find_profile_by_id(final, "unique-pre") is not None
        assert find_profile_by_id(final, "exported-new") is not None

    def test_sendto_help(self, capsys):
        code = cli_main(["sendto"])
        assert code == 0

    def test_sendto_uninstall_all(self, capsys, tmp_path, monkeypatch):

        from unittest import mock

        import tuck.settings as settings_mod

        monkeypatch.setattr(settings_mod, "_config_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_data_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_cache_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_settings_manager", None)

        with (
            mock.patch("tuck.sendto.uninstall_sendto") as mock_uninstall,
            mock.patch(
                "tuck.sendto.remove_all_profile_shortcuts", return_value=3
            ) as mock_remove_all,
        ):
            code = cli_main(["sendto", "uninstall-all"])
            assert code == 0
            mock_uninstall.assert_called_once()
            mock_remove_all.assert_called_once()
            captured = capsys.readouterr()
            assert "3" in captured.out
            assert "profile shortcuts" in captured.out.lower()

    def test_sendto_uninstall_all_handles_uninstall_error(self, capsys, tmp_path, monkeypatch):

        from unittest import mock

        import tuck.settings as settings_mod

        monkeypatch.setattr(settings_mod, "_config_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_data_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_cache_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_settings_manager", None)

        with (
            mock.patch(
                "tuck.sendto.uninstall_sendto",
                side_effect=OSError("access denied"),
            ) as mock_uninstall,
            mock.patch("tuck.sendto.remove_all_profile_shortcuts", return_value=0),
        ):
            code = cli_main(["sendto", "uninstall-all"])
            assert code == 1
            mock_uninstall.assert_called_once()
            captured = capsys.readouterr()
            assert "error" in captured.err.lower() or "access denied" in captured.err.lower()

    def test_sendto_uninstall_all_handles_remove_all_error(self, capsys, tmp_path, monkeypatch):

        from unittest import mock

        import tuck.settings as settings_mod

        monkeypatch.setattr(settings_mod, "_config_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_data_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_cache_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_settings_manager", None)

        with (
            mock.patch("tuck.sendto.uninstall_sendto") as mock_uninstall,
            mock.patch(
                "tuck.sendto.remove_all_profile_shortcuts",
                side_effect=RuntimeError("cleanup failed"),
            ),
        ):
            code = cli_main(["sendto", "uninstall-all"])
            assert code == 1
            mock_uninstall.assert_called_once()
            captured = capsys.readouterr()
            assert "error" in captured.err.lower() or "cleanup failed" in captured.err.lower()


class TestCLIExitCodes:
    def test_version_returns_0(self):
        assert cli_main(["--version"]) == 0

    def test_compress_missing_profile_returns_1(self, tmp_path, monkeypatch):
        import tuck.settings as settings_mod

        monkeypatch.setattr(settings_mod, "_config_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_data_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_cache_dir", lambda: tmp_path)
        assert cli_main(["compress", "file.mp4", "--profile", "bad"]) == 1

    def test_compress_no_ffmpeg_returns_2(self, tmp_path, monkeypatch):
        import tuck.settings as settings_mod

        monkeypatch.setattr(settings_mod, "_config_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_data_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_cache_dir", lambda: tmp_path)
        monkeypatch.setattr("tuck.media_tools.find_ffmpeg", lambda: None)
        monkeypatch.setattr("tuck.media_tools.find_ffprobe", lambda: None)

        dummy = tmp_path / "dummy.mp4"
        dummy.write_text("not a real video")
        code = cli_main(["compress", str(dummy)])
        assert code == 2


class TestConsoleProgress:
    def test_encode_accepts_structured_progress(self, tmp_path, monkeypatch):
        output = tmp_path / "output.mp4"

        def fake_encode(_self, _plan, on_progress=None):
            assert on_progress is not None
            on_progress(EncodeProgress(percent=50.0))
            output.write_bytes(b"ok")
            return output

        monkeypatch.setattr("tuck.engine.FFmpegEngine.encode", fake_encode)
        plan = EncodePlan(
            source=str(tmp_path / "input.mp4"),
            output=str(output),
            target_size=1024 * 1024,
        )

        assert _do_encode(plan) == 0

    def test_encode_output_is_safe_for_legacy_windows_console(self, tmp_path, monkeypatch):
        import io

        from rich.console import Console

        import tuck.cli as cli_module

        output = tmp_path / "output.mp4"

        def fake_encode(_self, _plan, on_progress=None):
            assert on_progress is not None
            on_progress(EncodeProgress(percent=100.0))
            output.write_bytes(b"ok")
            return output

        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
        legacy_console = Console(
            file=stream,
            theme=cli_module._THEME,
            color_system=None,
            force_terminal=False,
            legacy_windows=True,
        )
        monkeypatch.setattr(cli_module, "console", legacy_console)
        monkeypatch.setattr(cli_module, "error_console", legacy_console)
        monkeypatch.setattr("tuck.engine.FFmpegEngine.encode", fake_encode)
        plan = EncodePlan(
            source=str(tmp_path / "input.mp4"),
            output=str(output),
            target_size=1024 * 1024,
        )

        assert _do_encode(plan) == 0
        stream.flush()
        assert "Complete" in raw.getvalue().decode("cp1252")

    def test_sendto_empty_message_is_safe_for_legacy_windows_console(self, tmp_path, monkeypatch):
        import builtins
        import io
        import sys

        import tuck.settings as settings_mod
        from tuck.app import run_sendto_console

        monkeypatch.setattr("tuck.app._ensure_console", lambda: None)
        monkeypatch.setattr(settings_mod, "_config_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_data_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_cache_dir", lambda: tmp_path)
        monkeypatch.setattr(settings_mod, "_settings_manager", None)
        monkeypatch.setattr(
            builtins,
            "input",
            lambda _prompt: (_ for _ in ()).throw(EOFError),
        )
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
        monkeypatch.setattr(sys, "stdout", stream)

        assert run_sendto_console([]) == 1
        stream.flush()
        assert "Send To -> Tuck Compress" in raw.getvalue().decode("cp1252")


class TestSendToCommand:
    @pytest.fixture
    def packaged(self, tmp_path, monkeypatch):
        install = tmp_path / "install"
        install.mkdir()
        for name in ("Tuck.exe", "TuckCli.exe", "tuck-sidecar.exe"):
            (install / name).write_bytes(b"")
        sendto = tmp_path / "SendTo"
        sendto.mkdir()
        monkeypatch.setattr("sys.frozen", True, raising=False)
        monkeypatch.setattr("sys.executable", str(install / "tuck-sidecar.exe"))
        monkeypatch.setattr("tuck.sendto._sendto_dir", lambda: sendto)
        monkeypatch.setattr("tuck.sendto._can_create_shortcuts", lambda: False)
        return install, sendto

    def test_install_without_kind_adds_only_the_open_shortcut(self, packaged):
        install, sendto = packaged

        assert cli_main(["sendto", "install"]) == 0

        assert [path.name for path in sendto.iterdir()] == ["Tuck.bat"]
        content = (sendto / "Tuck.bat").read_text(encoding="ascii")
        assert str(install / "Tuck.exe") in content
        assert "--sendto-action review --sendto-files" in content

    def test_kind_installs_repairs_and_removes_one_shortcut(self, packaged, capsys):
        install, sendto = packaged

        assert cli_main(["sendto", "install", "--kind", "upscale"]) == 0
        batch = sendto / "Tuck Upscale.bat"
        content = batch.read_bytes()
        assert str(install / "TuckCli.exe").encode("ascii") in content
        assert b"--sendto-action start --sendto-task upscale --sendto-files" in content

        batch.write_bytes(content.replace(b"TuckCli.exe", b"Old-TuckCli.exe"))
        capsys.readouterr()
        assert cli_main(["sendto", "repair", "--kind", "upscale"]) == 0
        assert "Tuck Upscale" in capsys.readouterr().out
        assert batch.read_bytes() == content

        assert cli_main(["sendto", "install", "--kind", "open"]) == 0
        assert cli_main(["sendto", "uninstall", "--kind", "upscale"]) == 0
        assert [path.name for path in sendto.iterdir()] == ["Tuck.bat"]

    def test_uninstall_without_kind_removes_every_generic_shortcut(self, packaged):
        _install, sendto = packaged
        for kind in ("open", "compress", "upscale", "cut"):
            assert cli_main(["sendto", "install", "--kind", kind]) == 0
        assert len(list(sendto.iterdir())) == 4

        assert cli_main(["sendto", "uninstall"]) == 0

        assert list(sendto.iterdir()) == []

    def test_unknown_kind_is_rejected(self, packaged):
        with pytest.raises(SystemExit):
            cli_main(["sendto", "install", "--kind", "trim"])


class TestConsoleUpscaleProfile:
    class _Settings:
        def __init__(self, profiles, last_upscale_profile_id=""):
            self._profiles = profiles
            self._last = last_upscale_profile_id

        def get_profiles(self):
            return list(self._profiles)

        def get_setting(self, key, default=None):
            return self._last if key == "last_upscale_profile_id" else default

    @staticmethod
    def _profiles():
        from tuck.models import Profile

        return [
            Profile(profile_id="small", name="Small", workflow="compression"),
            Profile(profile_id="hd", name="HD", workflow="upscale"),
            Profile(profile_id="uhd", name="UHD", workflow="upscale"),
        ]

    def test_explicit_profile_wins(self):
        from tuck.cli import _resolve_console_upscale_profile

        mgr = self._Settings(self._profiles(), last_upscale_profile_id="hd")
        assert _resolve_console_upscale_profile(mgr, "uhd").profile_id == "uhd"

    def test_explicit_compression_profile_is_rejected(self, capsys):
        from tuck.cli import _resolve_console_upscale_profile

        mgr = self._Settings(self._profiles())
        assert _resolve_console_upscale_profile(mgr, "small") is None
        assert "not upscale" in capsys.readouterr().out

    def test_last_used_upscale_profile_comes_next(self):
        from tuck.cli import _resolve_console_upscale_profile

        mgr = self._Settings(self._profiles(), last_upscale_profile_id="uhd")
        assert _resolve_console_upscale_profile(mgr, None).profile_id == "uhd"

    def test_missing_or_compression_last_profile_falls_back_to_first_upscale(self):
        from tuck.cli import _resolve_console_upscale_profile

        for last in ("gone", "small", ""):
            mgr = self._Settings(self._profiles(), last_upscale_profile_id=last)
            assert _resolve_console_upscale_profile(mgr, None).profile_id == "hd"

    def test_no_upscale_profile_asks_the_user_to_create_one(self, capsys):
        from tuck.cli import _resolve_console_upscale_profile
        from tuck.models import Profile

        mgr = self._Settings([Profile(profile_id="small", name="Small", workflow="compression")])
        assert _resolve_console_upscale_profile(mgr, None) is None
        assert "Create an Upscale profile in Tuck" in capsys.readouterr().out


class TestParseSendtoArgs:
    def test_parse_sendto_task(self):
        files, profile_id, action, task = _parse_sendto_args(
            [
                "tuck",
                "--sendto-action",
                "start",
                "--sendto-task",
                "upscale",
                "--sendto-files",
                "C:\\vids\\a.mp4",
            ]
        )
        assert files == ["C:\\vids\\a.mp4"]
        assert profile_id is None
        assert action == "start"
        assert task == "upscale"

    def test_parse_sendto_files_only(self):
        files, profile_id, action, _task = _parse_sendto_args(
            ["tuck", "--sendto-files", "C:\\vids\\a.mp4", "C:\\vids\\b.mkv"]
        )
        assert files == ["C:\\vids\\a.mp4", "C:\\vids\\b.mkv"]
        assert profile_id is None
        assert action is None

    def test_parse_sendto_with_profile(self):
        files, profile_id, action, _task = _parse_sendto_args(
            ["tuck", "--profile-id", "discord-10mb", "--sendto-files", "C:\\vids\\a.mp4"]
        )
        assert files == ["C:\\vids\\a.mp4"]
        assert profile_id == "discord-10mb"
        assert action is None

    def test_parse_sendto_with_action(self):
        files, profile_id, action, _task = _parse_sendto_args(
            ["tuck", "--sendto-action", "start", "--sendto-files", "C:\\vids\\a.mp4"]
        )
        assert files == ["C:\\vids\\a.mp4"]
        assert profile_id is None
        assert action == "start"

    def test_parse_sendto_review_action(self):
        files, _profile_id, action, _task = _parse_sendto_args(
            ["tuck", "--sendto-action", "review", "--sendto-files", "C:\\vids\\a.mp4"]
        )
        assert files == ["C:\\vids\\a.mp4"]
        assert action == "review"

    def test_parse_sendto_full(self):

        files, profile_id, action, _task = _parse_sendto_args(
            [
                "tuck",
                "--profile-id",
                "discord-50mb",
                "--sendto-action",
                "start",
                "--sendto-files",
                "C:\\vids\\a.mp4",
                "C:\\vids\\b.mp4",
            ]
        )
        assert files == ["C:\\vids\\a.mp4", "C:\\vids\\b.mp4"]
        assert profile_id == "discord-50mb"
        assert action == "start"

    def test_parse_sendto_flags_after_files_still_consumed(self):

        files, profile_id, action, _task = _parse_sendto_args(
            [
                "tuck",
                "--sendto-action",
                "review",
                "--profile-id",
                "discord-10mb",
                "--sendto-files",
                "C:\\vids\\x.mp4",
            ]
        )
        assert files == ["C:\\vids\\x.mp4"]
        assert profile_id == "discord-10mb"
        assert action == "review"

    def test_parse_sendto_no_files(self):
        files, profile_id, action, _task = _parse_sendto_args(
            ["tuck", "--profile-id", "discord-10mb", "--sendto-files"]
        )
        assert files == []
        assert profile_id == "discord-10mb"
        assert action is None

    def test_parse_sendto_empty_argv(self):
        files, profile_id, action, _task = _parse_sendto_args([])
        assert files == []
        assert profile_id is None
        assert action is None

    def test_parse_sendto_missing_profile_value(self):

        files, profile_id, action, _task = _parse_sendto_args(
            ["tuck", "--profile-id", "--sendto-files", "C:\\vids\\a.mp4"]
        )

        assert files == []
        assert profile_id == "--sendto-files"
        assert action is None


class TestQueueSummary:
    def test_summary_names_the_file_that_was_published(self, tmp_path, monkeypatch):
        import tuck.cli as cli_module
        import tuck.settings as settings_mod

        monkeypatch.setattr(settings_mod, "_settings_manager", None)
        monkeypatch.setattr(settings_mod, "_storage_root", tmp_path / "storage")
        source = tmp_path / "clip.mp4"
        source.write_bytes(b"video")
        planned = tmp_path / "clip_tucked.mp4"
        # the planned name was free when planning but held by an open file at publish time
        planned.write_bytes(b"an older export")
        published = tmp_path / "clip_tucked_1.mp4"

        def fake_plan(path, profile, **options):
            return EncodePlan(source=path, output=str(planned), target_size=1024 * 1024)

        def fake_encode(_self, plan, on_progress=None):
            published.write_bytes(b"x" * 2048)
            return published

        monkeypatch.setattr("tuck.planner.plan", fake_plan)
        monkeypatch.setattr("tuck.engine.FFmpegEngine.encode", fake_encode)

        results, errors = cli_module._encode_queue([str(source)], None, {})

        assert errors == 0
        assert results == [("clip.mp4", str(published), 2048 / (1024 * 1024))]

    def test_a_failed_encode_is_counted_and_not_listed(self, tmp_path, monkeypatch):
        import tuck.cli as cli_module
        import tuck.settings as settings_mod

        monkeypatch.setattr(settings_mod, "_settings_manager", None)
        monkeypatch.setattr(settings_mod, "_storage_root", tmp_path / "storage")
        source = tmp_path / "clip.mp4"
        source.write_bytes(b"video")

        def fake_plan(path, profile, **options):
            return EncodePlan(source=path, output=str(tmp_path / "out.mp4"), target_size=1)

        def fake_encode(_self, plan, on_progress=None):
            raise OSError("disk full")

        monkeypatch.setattr("tuck.planner.plan", fake_plan)
        monkeypatch.setattr("tuck.engine.FFmpegEngine.encode", fake_encode)

        assert cli_module._encode_queue([str(source)], None, {}) == ([], 1)


@pytest.mark.parametrize("size", [0.0, -5.0])
def test_compress_refuses_a_zero_or_negative_size(size, capsys):
    import argparse

    from tuck.cli import _resolve_profile
    from tuck.models import DEFAULT_PROFILES

    args = argparse.Namespace(command="compress", profile=DEFAULT_PROFILES[0].profile_id, size=size)

    assert _resolve_profile(args, list(DEFAULT_PROFILES)) is None
    assert "--size must be greater than zero" in capsys.readouterr().err


def test_compress_without_size_keeps_the_profile_size():
    import argparse

    from tuck.cli import _resolve_profile
    from tuck.models import DEFAULT_PROFILES

    profile = DEFAULT_PROFILES[0]
    args = argparse.Namespace(command="compress", profile=profile.profile_id, size=None)

    resolved = _resolve_profile(args, list(DEFAULT_PROFILES))
    assert resolved is not None
    assert resolved.target_size_bytes == profile.target_size_bytes


def test_compress_quality_sets_the_level_for_the_encoder():
    import argparse
    from dataclasses import replace

    from tuck.cli import _resolve_profile
    from tuck.models import DEFAULT_PROFILES

    software = DEFAULT_PROFILES[0]
    args = argparse.Namespace(
        command="compress", profile=software.profile_id, size=None, quality=20
    )
    resolved = _resolve_profile(args, list(DEFAULT_PROFILES))
    assert resolved is not None
    assert (resolved.rate_control_method, resolved.crf, resolved.two_pass) == ("crf", 20, False)
    # the saved profile is left as it was
    assert software.rate_control_method == "cbr"

    nvidia = replace(software, profile_id="nvidia", video_encoder="h264_nvenc", preset="p5")
    args = argparse.Namespace(command="compress", profile="nvidia", size=None, quality=26)
    resolved = _resolve_profile(args, [nvidia])
    assert resolved is not None
    assert (resolved.rate_control_method, resolved.cq) == ("cq", 26)


def test_compress_size_turns_a_quality_profile_back_to_a_size():
    import argparse
    from dataclasses import replace

    from tuck.cli import _resolve_profile
    from tuck.models import DEFAULT_PROFILES

    quality = replace(
        DEFAULT_PROFILES[0], profile_id="q", rate_control_method="crf", crf=22, two_pass=False
    )
    args = argparse.Namespace(command="compress", profile="q", size=25.0, quality=None)
    resolved = _resolve_profile(args, [quality])
    assert resolved is not None
    assert resolved.rate_control_method == "cbr"
    assert resolved.target_size_bytes == 25 * 1024 * 1024


@pytest.mark.parametrize("level", [-1, 52])
def test_compress_refuses_a_quality_outside_0_to_51(level, capsys):
    import argparse

    from tuck.cli import _resolve_profile
    from tuck.models import DEFAULT_PROFILES

    args = argparse.Namespace(
        command="compress", profile=DEFAULT_PROFILES[0].profile_id, size=None, quality=level
    )
    assert _resolve_profile(args, list(DEFAULT_PROFILES)) is None
    assert "--quality must be from 0 to 51" in capsys.readouterr().err


def test_compress_takes_size_or_quality_not_both(capsys):
    from tuck.cli import _build_parser

    with pytest.raises(SystemExit):
        _build_parser().parse_args(["compress", "clip.mp4", "--size", "10", "--quality", "23"])
    assert "not allowed with argument" in capsys.readouterr().err
