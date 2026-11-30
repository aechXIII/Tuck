"""Finds smoothie recipes and blur configs already on this computer, only when asked.

It looks in a few fixed places and reads nothing else: the shortcuts that start smoothie-rs
with a recipe (Send To, the Start menu and the Desktop on Windows), smoothie's own folder, and
blur's settings file. Nothing it finds leaves the computer.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path

from .imports import read_settings_file

SMOOTHIE_EXE = "smoothie-rs.exe"
# smoothie's own files beside the recipes, never recipes themselves
SMOOTHIE_NOT_RECIPES = {"encoding_presets.ini", "defaults.ini"}
BLUR_CONFIG = ".blur-config.cfg"
# a Start menu holds hundreds of shortcuts; anything past these limits isn't a settings collection
MOST_SHORTCUTS = 2000
MOST_FOUND = 100
_SHORTCUT_HEAD = 64 * 1024


@dataclass(frozen=True)
class Shortcut:
    target: str
    arguments: str
    working_dir: str


@dataclass(frozen=True)
class Found:
    tool: str  # "smoothie" or "blur"
    name: str  # the shortcut's name, or the file's
    where: str  # "Send To", "Start menu", "Desktop", "smoothie's folder", "blur's settings"
    path: Path
    changes: tuple[str, ...]


@dataclass(frozen=True)
class ShortcutFolder:
    where: str
    folder: Path
    recursive: bool


@dataclass
class Places:
    shortcut_folders: list[ShortcutFolder] = field(default_factory=list)
    read_shortcut: Callable[[Path], Shortcut | None] = lambda _path: None
    smoothie_folders: list[Path] = field(default_factory=list)
    blur_configs: list[Path] = field(default_factory=list)


def find_settings(places: Places) -> list[Found]:
    found: list[Found] = []
    seen: set[tuple[str, str]] = set()
    listed_files: set[str] = set()
    smoothie_folders = list(places.smoothie_folders)

    def add(tool: str, name: str, where: str, path: Path) -> None:
        key = (name.casefold(), _key(path))
        if key in seen or len(found) >= MOST_FOUND:
            return
        try:
            imported = read_settings_file(path)
        except ValueError:
            return
        if imported.source != tool:
            return
        seen.add(key)
        listed_files.add(_key(path))
        found.append(Found(tool, name, where, path, imported.changes))

    for where, path in _shortcut_files(places.shortcut_folders):
        shortcut = places.read_shortcut(path)
        if shortcut is None:
            continue
        run = smoothie_run(shortcut)
        if run is None:
            continue
        exe, recipe = run
        root = exe.parent.parent
        if root not in smoothie_folders:
            smoothie_folders.append(root)
        if recipe is not None:
            add("smoothie", path.stem, where, recipe)

    for folder in smoothie_folders:
        for recipe in _recipes_in(folder):
            # a recipe a shortcut already named is listed under that name only
            if _key(recipe) not in listed_files:
                add("smoothie", recipe.stem, "smoothie's folder", recipe)

    for config in places.blur_configs:
        if config.is_file():
            add("blur", "blur", "blur's settings", config)
    return found


def smoothie_run(shortcut: Shortcut) -> tuple[Path, Path | None] | None:
    """smoothie-rs and the recipe a shortcut runs it with, also through `cmd.exe /k`."""
    tokens = _split(shortcut.arguments)
    if _name(shortcut.target) == SMOOTHIE_EXE:
        exe = shortcut.target
    else:
        at = next((n for n, token in enumerate(tokens) if _name(token) == SMOOTHIE_EXE), None)
        if at is None:
            return None
        exe = tokens[at]
        tokens = tokens[at + 1 :]
    exe_path = Path(exe)
    recipe: str | None = None
    for n, token in enumerate(tokens):
        if token.startswith("--recipe="):
            recipe = token.removeprefix("--recipe=")
        elif token == "--recipe" and n + 1 < len(tokens):
            recipe = tokens[n + 1]
    if not recipe:
        return exe_path, None
    path = Path(recipe)
    if path.is_absolute():
        return exe_path, path
    # a bare name is looked for where the shortcut starts, then in smoothie's folder
    bases = [Path(shortcut.working_dir)] if shortcut.working_dir else []
    bases.append(exe_path.parent.parent)
    return exe_path, next(
        (base / path for base in bases if (base / path).is_file()), bases[0] / path
    )


def _split(arguments: str) -> list[str]:
    return [quoted or bare for quoted, bare in re.findall(r'"([^"]*)"|(\S+)', arguments)]


def _name(path: str) -> str:
    return re.split(r"[\\/]", path.strip().strip('"'))[-1].casefold()


def _key(path: Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _shortcut_files(folders: Iterable[ShortcutFolder]) -> Iterable[tuple[str, Path]]:
    count = 0
    for place in folders:
        if not place.folder.is_dir():
            continue
        found = place.folder.rglob("*.lnk") if place.recursive else place.folder.glob("*.lnk")
        try:
            # by name, as Explorer lists them: Linux file systems hand them over in no set order
            paths = sorted(
                islice(found, MOST_SHORTCUTS + 1 - count), key=lambda path: str(path).casefold()
            )
        except OSError:
            continue
        for path in paths:
            count += 1
            if count > MOST_SHORTCUTS:
                return
            if _mentions_smoothie(path):
                yield place.where, path


def _mentions_smoothie(path: Path) -> bool:
    """A cheap look at the shortcut's bytes before asking Windows to read it."""
    try:
        with path.open("rb") as handle:
            head = handle.read(_SHORTCUT_HEAD).lower()
    except OSError:
        return False
    return b"smoothie" in head or "smoothie".encode("utf-16-le") in head


def _recipes_in(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    try:
        return sorted(
            (
                path
                for path in folder.glob("*.ini")
                if path.is_file() and path.name.casefold() not in SMOOTHIE_NOT_RECIPES
            ),
            key=lambda path: path.name.casefold(),
        )
    except OSError:
        return []


def default_places() -> Places:
    if sys.platform == "win32":
        return _windows_places()
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return Places(
        smoothie_folders=[config / "smoothie-rs"],
        blur_configs=[config / "blur" / BLUR_CONFIG],
    )


def _windows_places() -> Places:
    appdata = os.environ.get("APPDATA")
    blur = [Path(appdata) / "blur" / BLUR_CONFIG] if appdata else []
    folders = _windows_folders()
    return Places(
        shortcut_folders=[
            ShortcutFolder("Send To", folders["SendTo"], recursive=False),
            ShortcutFolder("Start menu", folders["Programs"], recursive=True),
            ShortcutFolder("Start menu", folders["AllUsersPrograms"], recursive=True),
            ShortcutFolder("Desktop", folders["Desktop"], recursive=False),
            ShortcutFolder("Desktop", folders["AllUsersDesktop"], recursive=False),
        ],
        read_shortcut=_read_windows_shortcut,
        blur_configs=blur,
    )


def _windows_folders() -> dict[str, Path]:
    import pythoncom
    from win32com.client import Dispatch

    names = ("SendTo", "Programs", "AllUsersPrograms", "Desktop", "AllUsersDesktop")
    pythoncom.CoInitialize()
    try:
        # the shell's own names follow a Desktop moved to OneDrive or another drive
        shell = Dispatch("WScript.Shell")
        return {name: Path(str(shell.SpecialFolders(name))) for name in names}
    finally:
        shell = None
        pythoncom.CoUninitialize()


def _read_windows_shortcut(path: Path) -> Shortcut | None:
    import pythoncom
    import pywintypes
    from win32com.client import Dispatch

    pythoncom.CoInitialize()
    try:
        shell = Dispatch("WScript.Shell")
        link = shell.CreateShortCut(str(path))
        return Shortcut(
            str(link.TargetPath or ""), str(link.Arguments or ""), str(link.WorkingDirectory or "")
        )
    except pywintypes.com_error:
        return None
    finally:
        link = None
        shell = None
        pythoncom.CoUninitialize()
