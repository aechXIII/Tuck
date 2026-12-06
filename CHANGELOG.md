# Changelog

## [0.8.1] - 2026-12-06

### Changed

- Doubled and silent audio tracks start muted
- Lossless cut is ready sooner on MKV videos
- Faster Lossless cut exports, especially long ones
- Plain messages when Motionade runs low on memory

### Fixed

- Motionade refusing exports on 8 GB graphics cards
- Lossless cut refusing MP4 videos
- Read keyframes again showing the same error
- Slow keyframe stepping on long videos
- The starting Motionade profile disappearing
- The command line failing on some file names

## [0.8.0] - 2026-12-01

### Motionade

Motionade is a new task for smooth motion blur. It interpolates your recording to a high frame rate, then frame blends it back down to the frame rate you choose. It's the same idea as smoothie and blur, now inside Tuck, and about twice as fast with the same recipe.

- Set every stage yourself: deduplication, interpolation, pre-blend, frame blending and sharpening
- Import smoothie recipes and blur configs, or let Tuck find them on your computer
- See how it looks before you export
- Exports remember their Motionade settings, so you can load them back from the video
- Works with Size and Quality, Send To and the command line
- Runs on [open-svpflow](https://github.com/Z1xus/open-svpflow) by Z1xus

### Settings codes

Share your export settings as one short code, in Discord or anywhere else. Paste a code into Tuck and it becomes a profile.

- Copy a code from the profile menu or Settings > Profiles
- Paste it with `Ctrl+V` anywhere in Tuck
- Works for Compress, Upscale and Motionade

### Added

- Pause and resume exports
- Export one segment, or each segment as its own file
- Compare the export with the original in the preview
- AV1 export on newer NVIDIA and AMD graphics cards on Windows
- Tuck remembers each video's edits
- Add exported profiles by dropping them on Tuck
- Import profiles from the profile menu
- Copy file and Show in folder on the export finished notification
- Export the selected video with `Ctrl+Enter`
- Go fullscreen with `F` or a double-click
- Choose every video with `Ctrl+A`, and let go with `Esc`
- Video info in the player with `Ctrl+I`
- Copy the current frame to the clipboard
- Jump to a typed time on the timeline
- See the time under the pointer on the timeline
- Check for free space before exporting

### Changed

- Faster frame blending, most of all on NVIDIA and AMD graphics
- Faster H.265 exports to a size limit
- Lossless cut is ready sooner on long videos
- The Discord Nitro profile is now 1 GB
- New look for switches, and Snap and Keyframes are buttons now
- Frame blending turns on and off from its header
- Save as new is on the profile card now
- Each video keeps its playhead when you come back to it
- The playhead stays in sight on a zoomed timeline
- Remove all keeps its Undo in the empty Library
- Fields no longer light up when you click them

### Fixed

- Washed-out colors in some frame-blended exports
- A gray or late picture at the start of clips cut between keyframes
- Lossless cut refusing long recordings
- Size estimate and GIF preview stuck while an export runs
- Track names moving when a zoomed timeline scrolls
- File name and details cut short in This video
- `Esc` not closing the export menu
- Preview sound jittering in some MKV videos

## [0.7.2] - 2026-11-09

### Save as GIF

Tuck can now save videos as GIFs. You choose the width, frame rate, colors, speed and whether it loops.

- Made from the timeline, so cuts, crop and rotation carry over
- A size limit lowers the frame rate, then the width, until it fits

### Added

- Add markers with `M`
- Trim, Cut out, Ripple delete and Close gap in the timeline's right-click menu
- Gaps that export as black are marked on the timeline
- Find and sort videos in the Library
- Preview a video by hovering it in the Library
- Rename and Move to Recycle Bin in the Library's right-click menu
- Move originals to the Recycle Bin after exporting
- Max bitrate, 10-bit color and keyframe spacing in Advanced encoding
- Drag finished exports out on Windows too

### Changed

- Muting a segment is now `Shift+M`

### Fixed

- Windows saying a video is in use while Tuck shows it
- Timeline frames flickering while editing on Linux
- Wrong "picture can't be shown" message on Linux
- Exports dragged back onto Tuck being added to the Library on Linux

## [0.7.1] - 2026-11-05

### Size or Quality

Compress can now aim for a quality level instead of a size. The Export card shows Size and Quality side by side, and with Quality picked, Tuck estimates how big the file will be.

- Works in profiles, Send To and the command line (`--quality`)
- Files are named by their level, like `clip_tucked_CRF23.mp4`

### Added

- Add a whole folder of videos
- Compress only the videos you chose in the Library
- Codec and CPU or GPU buttons on the Export card
- Show in folder and Copy file in the Library's right-click menu
- Option to copy a video when its export finishes

### Changed

- Target size is now called Size
- Faster opening and closing, especially after a reboot or update
- Timeline frames and waveforms appear sooner
- Faster exports to a size limit, usually one encode instead of two
- Videos sent to an open Tuck are shown right away
- Starting and closing screens only appear when Tuck is slow

### Fixed

- Black window with hardware playback on NVIDIA on Linux
- White flash when Tuck opens

## [0.7.0] - 2026-10-28

### Hardware playback

The preview now plays on your graphics card. Big and high frame rate videos play smoothly, and some files the old preview couldn't show now play too. If one doesn't play right, turn off Hardware playback in Settings > General and restart Tuck.

### Added

- Join several Library videos into one new video
- Copy and paste edits between Library videos
- Compare the video with and without its LUT in a split preview
- Export audio as one mixed track or as separate tracks
- Even out loudness when exporting
- Mute part of the audio by marking it with `Shift+I` and `Shift+O`
- Hold Alt and drag a timeline clip to change which part of the video it shows
- Encode with your graphics card on Linux: Intel, AMD, or NVIDIA (VAAPI and NVENC)
- Copy and open finished exports, and drag them out on Linux
- Retry all failed and canceled exports
- Paste videos and audio files with `Ctrl+V`
- Search in the profile menu, which now shows profiles for every task
- Switch to a profile straight from Settings with its Use button
- Crop with exact numbers or the arrow keys
- Up to three keys for each keyboard shortcut
- Warning when a Discord profile makes a file Discord can't play

### Changed

- Exports mix all audio tracks into one by default, including from the command line and Send To
- Export button moved to the bottom bar
- Export progress shows speed and time left
- Unfinished exports come back paused when Tuck opens again
- Resolution presets like 1080p now work for portrait videos too
- Smooth scaling by default, with Sharp pixels for pixel art
- Clearer error messages, and a note under Target size when the video can't fit
- Lossless cut shows what it will make before you export
- Moving a timeline clip takes its footage with it, instead of showing another part of the video
- Deeper timeline zoom that follows the pointer
- Clearer start screen, task switch and rotate buttons
- Variable frame rate videos show their average frame rate
- More accurate target sizes
- Dropped files that aren't videos or audio are skipped
- Tuck remembers its window size and position

### Fixed

- Memory use growing during playback on Linux
- Crash when entering fullscreen on Linux
- Tuck not reopening after a restart or update on Linux
- Show in folder failing for videos sent from Send To
- Retry showing the same export twice in Exports
- Videos already under the target size growing to fill it
- File dialogs opening behind Tuck or on another screen
- Player buttons covering cut points
- Page slightly cut off at the smallest window size on Windows

## [0.6.2] - 2026-10-16

### Added

- Video frames on the timeline
- Save video frames as PNG

### Changed

- Faster frame blending
- GPU decoding for AV1 frame blending on supported NVIDIA and AMD GPUs
- Less memory used during frame blending
- Separate layout density and text size controls

### Fixed

- Export settings resetting after saving preferences
- Exports failing to retry after encoder errors
- Preview playback and waveforms for videos with multiple audio tracks
- Windows command-line lookup
- Compatibility with older profiles

## [0.6.1] - 2026-10-13

### Added

- Separate timeline rows for each audio track, with their own mute and volume
- Frame blending speed in export progress

### Changed

- Exports keep all audio tracks instead of only the first

## [0.6.0] - 2026-10-12

### Lossless cut

Cut the parts you don't want out of a video without re-encoding it. Pick Lossless cut at the
bottom of the window, keep the parts you want on the timeline, and export. The video keeps its
full quality and saves much faster than a compressed export.

- Works with MP4, MOV, MKV, WebM, MPEG-TS and AVI
- Keeps audio tracks, subtitles and chapters
- Keyframes on the timeline, with `[` and `]` to jump between them
- Exact cuts (Beta) for cuts that don't land on a keyframe

### Added

- Custom keyboard shortcuts
- Shortcuts for cut points, playback speed and removing videos
- Search in Settings
- Accent colors and interface size
- Option to turn off animations
- Graphite and Violet timeline styles
- Time shown as seconds, timecode or frames
- More choices for where exports are saved
- Keep original file dates
- Replace files with the same name
- Notifications when exports finish
- Export progress on the Windows taskbar
- Keep the PC awake while exporting
- Run exports in the background
- Reopen last videos on start
- Choose which task Tuck opens with
- Choose how far the arrow keys skip
- Loop playback toggle
- Pinned and hidden profiles
- Hide tasks and panels
- Choose which Send To shortcuts to add
- Back up, restore and reset settings
- HDR to SDR conversion
- Undo for removing videos
- Remove videos from the Library after they export
- Remove failed exports from the queue
- Warning before closing or updating during exports
- Export warnings for parts of a video that can't be kept
- Restart option after a crash

### Changed

- Updated editor layout
- Updated Settings layout
- New title bar on Windows with Snap Layouts
- Clearer timeline waveform, toolbar and trim handles
- Faster loading of videos and thumbnails
- Faster NVIDIA exports
- Faster frame blending
- Unreadable videos grouped under Needs attention
- Better quality at the same file size
- Clearer error messages
- Clearer export progress in the queue
- Undo and Redo only change the selected video
- Notice when exports fall back to the CPU
- Exports keep text subtitles
- Only the first audio track of a video is exported
- More video formats play in the preview
- Smoother video previews on Linux
- Faster first video import after starting Tuck on Linux
- Preview note when a video's picture can't be shown, such as HEVC on Windows

### Fixed

- Settings not saving with profiles from another Tuck version
- Exports failing on file names with letters like ą, ж or あ
- Cancel sometimes needing a second click
- Numbered file names after a crash
- Clear done removing videos from the Library
- One unreadable video blocking Compress all
- Deleted profiles coming back
- Repeated frames in phone videos when limiting frame rate
- Tuck not coming to the front from Send To
- AV1 videos failing to export on Linux

## [0.5.2] - 2026-09-19

### Added

- Frame blending
- Color LUT support

### Changed

- Updated resolution and frame rate controls
- Replaced checkboxes with toggles

### Fixed

- Clips dropping in the wrong position in Library
- Preview freezing when scrubbing through videos
- Incorrect rotation in some videos

## [0.5.1] - 2026-09-14

- Fixed an arrow

## [0.5.0] - 2026-09-14

### Added

- Linux support (AppImage)
- Linux installer script

### Changed

- Updated editor layout
- Bundled FFmpeg and ffprobe on Windows
- Signed in-app updates on Windows and Linux
- Estimated output sizes in Library
- Updated quick size presets: 20, 50, 200, and 500 MB
- Show exported files in their folder

### Fixed

- Repeated encoding when the output was already below the size limit
- Editor freezing when changing export settings after an encode
- Audio waveforms disappearing after edits or undo

## [0.4.0] - 2026-08-27

### Added

- Keyboard shortcuts modal
- Multiple segments support
- Retry files that Tuck could not read
- Collapsible Library and Inspector panels
- Add new audio tracks (songs for example)
- Add or remove audio, change volume, mute fragments

### Changed

- New logo
- UI redesign
- Timeline rework
- Simplified descriptions and texts
- Split Windows Send To into Tuck and Tuck Compress

## [0.3.2] - 2026-08-15

### Added

- Option to open the output folder when the queue finishes

### Fixed

- Stretch now works correctly on cropped videos

## [0.3.1] - 2026-08-14

### Changed

- Improved the update notes and installation flow

### Fixed

- Fixed crop controls and aspect-ratio handling
- Fixed transform tooltips

## [0.3.0] - 2026-08-14

### Added

- Crop videos directly in the preview using a freeform selection or fixed aspect ratio
- Rotate videos in 90-degree steps, flip them horizontally or vertically, and preview Fit, Fill, or Stretch output sizing from the new transform toolbar
- Save aspect ratio, sizing mode, and rotation in profiles without carrying crop regions from one video to another
- Open the logs and configuration folders from Settings

### Changed

- Reorganized Settings, moved output options into their own section, and grouped system and support tools
- Changed profile export in Settings to save one profile at a time
- Updated the Discord Free profile from 10 MB to 20 MB to match Discord's current upload limit
- Reused file details while preparing previews and queued jobs instead of running FFprobe again

### Fixed

- Fixed width and height detection for phone videos that store rotation as metadata
- Fixed target-size bitrate calculations when using Auto (fastest available)
- Fixed Windows Send To shortcuts showing an unknown status in Settings

## [0.2.1] - 2026-08-09

### Fixed

- Send To compression progress

## [0.2.0] - 2026-08-09

### Added

- Video trimming with a two-handle timeline
- Copy path-sanitized diagnostics for issue reports
- Auto (best compression) and Auto (fastest available) encoder modes with usable hardware detection
- Persistent encoder-capability cache, with manual refresh in Settings
- Automatic and manual update checks, with the last-check time in Settings
- Custom FFmpeg and FFprobe executable paths in Settings
- Cancel individual pending or running queue jobs
- Stop the queue after the current job and optionally clear completed jobs automatically
- A 2 MB minimum target size for new compression requests
- Drag-and-drop feedback for accepted and rejected files

### Changed

- Queue status with encode stage, pass, speed, ETA, and retry details
- Drag to reorder clips before encoding
- Target-size bitrate planning and retry policy
- Output name handling after interrupted or in-progress encodes
- Clear completed jobs removes completed clips from Files while keeping failed and cancelled jobs available for inspection or retry
- Show a completion notification for each finished video

### Fixed

- Retry failed or cancelled jobs with their original requested trim and encode settings
- Keep failed and cancelled job history unchanged while retrying

## [0.1.0]

First public release.

- Windows video compressor and upscaler built on FFmpeg
- Discord presets for 10 MB, 50 MB, and 500 MB files
- 1440p, 4K, and custom-resolution upscaling
- Two-pass compression with automatic retry for files over the target size
- CPU, NVIDIA, and AMD H.264/H.265 encoders
- Profile editor with import, export, copy, and delete
- Queue multiple files and preview output settings before encoding
- Drag and drop and File Explorer Send To shortcuts
- CLI for compression, upscaling, probing, and profile management
- In-app updates through GitHub Releases with SHA-256 verification
- Windows installer built and released through GitHub Actions
