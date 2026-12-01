<div>
<h1 align="center">
  <a href="https://tuck.video"><img width="196" alt="Tuck logo" src="assets/tuck_logo_no_bg.svg"></a>
  <br>
  Tuck
</h1>

<p align="center"><strong>Trim, compress, upscale, and add motion blur to videos.</strong></p>

<p align="center">
  <a href="https://github.com/aechXIII/Tuck/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/aechXIII/Tuck?style=flat-square&label=Release&color=7C3AED"></a>
  <a href="https://github.com/aechXIII/Tuck/releases"><img alt="Total downloads" src="https://img.shields.io/github/downloads/aechXIII/Tuck/total?style=flat-square&label=Downloads&color=7C3AED"></a>
  <a href="LICENSE"><img alt="GPL v3 license" src="https://img.shields.io/badge/License-GPL%20v3-7C3AED?style=flat-square"></a>
</p>

<p align="center">
  <a href="https://tuck.video">Website</a>
  &nbsp;&nbsp;&nbsp;
  <a href="https://tuck.video/download/">Download</a>
  &nbsp;&nbsp;&nbsp;
  <a href="https://tuck.video/guide/">Guide</a>
  &nbsp;&nbsp;&nbsp;
  <a href="https://tuck.video/#try">Try the editor</a>
</p>
</div>

---

Tuck is a free and open-source video editor for Windows and Linux, built on FFmpeg. Use it to cut out the parts you don't want, edit the audio, crop a video for a phone screen, give it smooth motion blur, or get it under an upload limit.

<img src="docs/screenshots/editor.png" alt="The Tuck editor with the Export tab open: a size of 20 MB, frame blending from 300 to 60 fps, and a timeline with the middle part removed and music added">

## Download

Download Tuck from [tuck.video](https://tuck.video/download/) or the [Releases page](https://github.com/aechXIII/Tuck/releases/latest). It runs on Windows 10 and 11 and on x86-64 Linux. FFmpeg is included, and Tuck updates itself. Motionade needs a processor with AVX2, which most from 2015 on have.

Windows may say "Windows protected your PC" when you run the installer. That's because it isn't code signed yet. Click More info, then Run anyway. If you'd like to be sure first, compare the file with its [checksum](https://tuck.video/download/#checksums).

On Linux, this command installs Tuck and adds it to your app menu:

```bash
curl -fsSL https://tuck.video/install.sh | sh
```

If anything goes wrong, see the [install guide](https://tuck.video/guide/#install).

## What it does

- Cut out what you don't want. The timeline shows thumbnails to help you find the right spot, and playback skips what you cut, so you see the result before you export. Press <kbd>M</kbd> to mark moments while you watch, then split at them.
- If your recording has separate game and mic audio, each one gets its own row and volume. You can add music, even out the loudness, and export everything as one track or keep the tracks separate.
- Crop by dragging on the video, or pick a ratio like 9:16 for TikTok or YouTube Shorts. You can also rotate, flip, and resize.
- Tell Tuck a size, like 20 or 50 MB, and it picks the quality so the video fits under an upload limit. Or pick a quality level, and Tuck shows about how big the file will be.
- **Lossless cut** doesn't re-encode, so you keep the original quality and the export is much faster. Each part has to start on a keyframe, so it may begin a moment after your cut. Switch to **Exact** when that matters.
- Join several videos into one, or copy one video's edits onto others.
- Upscale to 1440p, 4K, or any size you like.
- Frame blend a high frame rate recording down to the frame rate you want, for smooth motion blur.
- Interpolate and frame blend in one export with [Motionade](#motionade), like smoothie and blur.
- Add a LUT (a `.cube` file) to change the look, and split the preview to see before and after.
- Save any frame as a full-resolution PNG, or turn a video into a GIF that fits a size limit.
- Add a whole folder of videos at once, then compress all of them or just the ones you pick.
- Find a video by name, or sort the Library by date, size, or length. After exporting, Tuck can move the originals to the trash to free up space.
- Queue up several exports, pause them, and retry any that fail. Exports you didn't finish come back the next time you open Tuck. You can also export each segment as its own file.
- Copy finished files and paste them into a chat or a folder, or have Tuck copy a video as soon as it's exported. You can also drag them straight out of Tuck.
- Your graphics card plays the preview and can speed up exports: NVIDIA or AMD on Windows, and NVIDIA, Intel, or AMD on Linux. Newer NVIDIA and AMD cards can export AV1 on Windows. Tuck only offers what works on your computer.
- Save your usual settings as a profile, and share it as a short code that a friend can paste into their Tuck. On Windows, add a profile to File Explorer's **Send To** menu and send videos to it with a right-click.
- On Windows, you can also compress from a terminal with `tuck compress clip.mp4 --size 25` or `--quality 23`. The [command line guide](https://tuck.video/guide/#command-line) shows the rest.

<img src="docs/screenshots/crop.png" alt="A 9:16 crop frame with its handles over a 16:9 gameplay video">

## Motionade

Motionade is Tuck's task for smooth motion blur. It interpolates your recording to a high frame rate, then frame blends it back down to the frame rate you choose. It's the same idea as smoothie and blur, and with the same recipe it's about twice as fast.

- You set every stage yourself: deduplication, interpolation, pre-blend, frame blending, and sharpening.
- Import your smoothie recipes and blur configs, or let Tuck find the ones already on your computer.
- See how it looks before you export, and share your settings with a friend as a short code.
- It works with Size and Quality, **Send To**, and the command line, like the other tasks.

<img src="docs/screenshots/motionade.png" alt="Motionade in Tuck with its default Quality 18 profile: recorded at 300 fps, made at 1200 fps, and blended to 60 fps, with the Interpolation panel open">

## Help

There are step-by-step [guides on tuck.video](https://tuck.video/guide/). In Tuck, press <kbd>?</kbd> to see every keyboard shortcut.

If a video doesn't play right in the preview, turn off **Hardware playback** in **Settings > General** and restart Tuck.

If an export fails, open **Settings > About**, click **Copy** next to **Diagnostic report**, and paste it into a [GitHub issue](https://github.com/aechXIII/Tuck/issues). The report leaves out your file paths.

## Build from source

You'll need Python 3.10 or newer, Node.js 20.19+ or 22.12+, Rust, and FFmpeg. On Windows you also need the MSVC build tools and WebView2. On Linux you need the development packages for Tauri and WebKitGTK 4.1.

To run Tuck from source on Windows:

```powershell
.\scripts\setup.ps1
npm ci
.\scripts\run.ps1
```

On Linux:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
npm ci
npm run tauri dev
```

If you skip the [native player library](docs/building.md#native-player-library), previews use the built-in player. [docs/building.md](docs/building.md) explains how to build the library, the Windows installer, and the Linux AppImage.

## License

Tuck is licensed under the [GNU General Public License v3.0 only](LICENSE). You can read the third-party notices for [Windows](packaging/THIRD_PARTY_NOTICES.md) and [Linux](packaging/THIRD_PARTY_NOTICES_LINUX.md) here, or in **Settings > About** inside Tuck.

## Acknowledgments

Motionade runs on [open-svpflow](https://github.com/Z1xus/open-svpflow) by Z1xus, an open reimplementation of SVPFlow. Some frame blending optimizations were inspired by Z1xus's [Interpolini](https://github.com/Z1xus/interpolini). Motionade reads [smoothie-rs](https://github.com/couleur-tweak-tips/smoothie-rs) recipes and [blur](https://github.com/f0e/blur) configs and rebuilds their settings the way they do.
