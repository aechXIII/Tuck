"""Build Motionade's engine from the locked open-svpflow commit, and stage it into a package.

`python scripts/motionade_engine.py windows` (on Windows) or `linux` (on Ubuntu 22.04) fetches the
commit `packaging/motionade-engine.lock.json` names, checks that it is that commit and that it asks
for the locked Rust toolchain, and builds the three libraries for plain x86-64. They go to
`build/motionade-engine/<target>` with their license texts and a manifest that
`tuck/motionade/engine.py` checks before anything loads. `--source` builds from a local clone that
holds the commit instead of fetching it, and `--install` also copies the result into
`motionade-engine/` at the repository root, where a source run looks for it.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from windows_ffmpeg import BuildError, require, sha256

ROOT = Path(__file__).resolve().parent.parent
LOCK_PATH = ROOT / "packaging" / "motionade-engine.lock.json"
BUILD_ROOT = ROOT / "build" / "motionade-engine"
SOURCE_RUN_FOLDER = ROOT / "motionade-engine"
ENGINE_FOLDER = "motionade-engine"
LIBRARIES = {
    "windows": ("open_svpflow.dll", "svpflow1_vs.dll", "svpflow2_vs.dll"),
    "linux": ("libopen_svpflow.so", "libsvpflow1_vs.so", "libsvpflow2_vs.so"),
}
# must match RUNTIME_ABI and ENGINE_NAME in tuck/motionade/engine.py
ABI = 5
ENGINE_NAME = "open-svpflow"
CRATES = ("svpflow-capi", "svpflow1", "svpflow2")


def load_lock() -> dict:
    lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
    require(lock.get("lockfile_version") == 1, "Unsupported engine lock")
    require(
        str(lock.get("repository", "")).startswith("https://"), "Engine repository must use HTTPS"
    )
    commit = str(lock.get("commit", ""))
    require(
        len(commit) == 40 and all(c in "0123456789abcdef" for c in commit),
        "Engine lock needs a full commit",
    )
    require(bool(lock.get("rust_toolchain")), "Engine lock needs a Rust toolchain")
    require(bool(lock.get("licenses")), "Engine lock needs its license files")
    return lock


def _git(*args: str, cwd: Path) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return result.stdout.strip()


def remove_clone(folder: Path) -> None:
    # git keeps its objects read-only, and Windows won't delete a read-only file
    for item in folder.rglob("*"):
        if item.is_file():
            item.chmod(stat.S_IREAD | stat.S_IWRITE)
    shutil.rmtree(folder)


def fetch_source(lock: dict, work: Path, local: Path | None) -> Path:
    source = work / "source"
    if source.exists():
        remove_clone(source)
    source.mkdir(parents=True)
    _git("init", "-q", cwd=source)
    remote = str(local.resolve()) if local is not None else lock["repository"]
    _git("fetch", "-q", "--depth", "1", remote, lock["commit"], cwd=source)
    _git("-c", "advice.detachedHead=false", "checkout", "-q", "FETCH_HEAD", cwd=source)
    require(
        _git("rev-parse", "HEAD", cwd=source) == lock["commit"], "Fetched the wrong engine commit"
    )
    toolchain = (source / "rust-toolchain.toml").read_text(encoding="utf-8")
    require(
        f'channel = "{lock["rust_toolchain"]}"' in toolchain,
        "The engine source asks for another Rust toolchain than its lock",
    )
    return source


def build(target: str, lock: dict, source: Path, work: Path, out: Path) -> dict:
    require(
        (target == "windows") == (os.name == "nt")
        and (target == "linux") == sys.platform.startswith("linux"),
        f"Build the {target} engine on {target}",
    )
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in ("RUSTFLAGS", "CARGO_BUILD_RUSTFLAGS")
    }
    env["CARGO_TARGET_DIR"] = str(work / "target")
    packages = [arg for crate in CRATES for arg in ("-p", crate)]
    toolchain = f"+{lock['rust_toolchain']}"
    subprocess.run(
        ["cargo", toolchain, "build", "--locked", "--release", "--lib", *packages],
        cwd=source,
        env=env,
        check=True,
    )
    rustc = subprocess.run(
        ["rustc", toolchain, "--version"],
        cwd=source,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    hashes = {}
    for name in LIBRARIES[target]:
        built = work / "target" / "release" / name
        require(built.is_file(), f"The engine build made no {name}")
        shutil.copy2(built, out / name)
        hashes[name] = sha256(out / name)
    licenses = []
    for entry in lock["licenses"]:
        text = source / entry["file"]
        require(text.is_file(), f"The engine source has no {entry['file']}")
        shutil.copy2(text, out / entry["file"])
        licenses.append({**entry, "sha256": sha256(out / entry["file"])})
    manifest = {
        "schema": 1,
        "engine": ENGINE_NAME,
        "abi": ABI,
        "sha256": hashes,
        "source": {"repository": lock["repository"], "commit": lock["commit"]},
        "rustc": rustc,
        "licenses": licenses,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


@dataclass(frozen=True)
class StagedEngine:
    folder: str
    manifest: dict

    def record(self) -> dict[str, object]:
        """The engine's entry in the package manifest"""
        return {"folder": self.folder, **self.manifest}

    def expected_present(self) -> list[str]:
        """The package paths the verifier must find for the engine"""
        names = [*self.manifest["sha256"], *(entry["file"] for entry in self.manifest["licenses"])]
        return [f"{self.folder}/{name}" for name in ("manifest.json", *names)]


def stage_engine(
    target: str, app: Path, build_root: Path = BUILD_ROOT, folder: Path | None = None
) -> StagedEngine:
    """Copies the checked engine build into the staged app, beside the sidecar. It goes to `folder`
    instead when the package adds it to the app later, as the AppImage does."""
    built = build_root / target
    manifest_path = built / "manifest.json"
    require(
        manifest_path.is_file(),
        f"No Motionade engine in {built}; run scripts/motionade_engine.py {target} first",
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    lock = load_lock()
    require(
        manifest.get("engine") == ENGINE_NAME
        and manifest.get("abi") == ABI
        and manifest.get("source", {}).get("commit") == lock["commit"]
        and set(manifest.get("sha256", {})) == set(LIBRARIES[target]),
        f"{manifest_path} is not a {target} engine built from the locked commit; build it again",
    )
    destination = folder or app / ENGINE_FOLDER
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True)
    for name, expected in manifest["sha256"].items():
        require(sha256(built / name) == expected, f"{name} does not match its engine manifest")
        shutil.copy2(built / name, destination / name)
        (destination / name).chmod(0o755)
    for entry in manifest["licenses"]:
        require(
            sha256(built / entry["file"]) == entry["sha256"],
            f"{entry['file']} does not match its engine manifest",
        )
        shutil.copy2(built / entry["file"], destination / entry["file"])
    shutil.copy2(manifest_path, destination / "manifest.json")
    print(f"  stage   {ENGINE_FOLDER} ({lock['commit'][:12]})")
    return StagedEngine(folder=ENGINE_FOLDER, manifest=manifest)


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("target", choices=sorted(LIBRARIES))
    parser.add_argument(
        "--source", type=Path, help="a local open-svpflow clone that holds the locked commit"
    )
    parser.add_argument("--work", type=Path, default=ROOT / "build" / "motionade-engine-work")
    parser.add_argument(
        "--install", action="store_true", help="also copy it where a source run looks"
    )
    args = parser.parse_args()
    try:
        lock = load_lock()
        source = fetch_source(lock, args.work, args.source)
        out = BUILD_ROOT / args.target
        manifest = build(args.target, lock, source, args.work, out)
        if args.install:
            if SOURCE_RUN_FOLDER.exists():
                shutil.rmtree(SOURCE_RUN_FOLDER)
            shutil.copytree(out, SOURCE_RUN_FOLDER)
        print(f"OK  {ENGINE_NAME} {lock['commit'][:12]} in {out}")
        for name, digest in manifest["sha256"].items():
            print(f"    {name}  {digest}")
    except (BuildError, subprocess.CalledProcessError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
