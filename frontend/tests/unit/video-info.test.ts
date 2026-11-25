import assert from "node:assert/strict";
import { test } from "node:test";

import { videoInfoRows } from "../../src/features/player/video-info.ts";

test("video info lists a game recording the way people talk about it", () => {
  const rows = videoInfoRows({
    video_codec: "hevc",
    width: 2560,
    height: 1440,
    fps: 300,
    bitrate_kbps: 62400,
    pixel_format: "yuv420p",
    color_range: "pc",
    color_space: "bt709",
    file_size: 245 * 1024 * 1024,
    audio_streams: [
      { codec: "aac", channels: 2, sample_rate: 48000, title: "Game" },
      { codec: "aac", channels: 1, sample_rate: 48000, title: "Mic" },
      { codec: "opus", channels: 2, sample_rate: 48000, title: "" },
    ],
  });
  assert.deepEqual(rows, [
    { label: "Video", value: "H.265 · 2560x1440" },
    { label: "Frame rate", value: "300 fps" },
    { label: "Bitrate", value: "62.4 Mbps" },
    { label: "Color", value: "8-bit · full range · BT.709" },
    { label: "Sound 1", value: "Game · AAC · stereo · 48 kHz" },
    { label: "Sound 2", value: "Mic · AAC · mono · 48 kHz" },
    { label: "Sound 3", value: "Opus · stereo · 48 kHz" },
    { label: "File size", value: "245.0 MB" },
  ]);
});

test("video info names variable rates, HDR and a video without sound", () => {
  const rows = videoInfoRows({
    video_codec: "av1",
    width: 1920,
    height: 1080,
    fps: 120,
    variable_frame_rate: true,
    average_fps: 59.94,
    bitrate_kbps: 850,
    pixel_format: "yuv420p10le",
    color_transfer: "smpte2084",
    color_range: "tv",
    color_space: "bt2020nc",
    hdr: true,
    has_audio: false,
    audio_streams: [],
  });
  assert.deepEqual(rows, [
    { label: "Video", value: "AV1 · 1920x1080" },
    { label: "Frame rate", value: "Variable · about 59.94 fps" },
    { label: "Bitrate", value: "850 kbps" },
    // HDR says more than the range, which every HDR recording shares
    { label: "Color", value: "10-bit · HDR (PQ) · BT.2020" },
    { label: "Sound", value: "None" },
  ]);
});

test("video info leaves out what the reader didn't report", () => {
  assert.deepEqual(videoInfoRows({ video_codec: "h264" }), [{ label: "Video", value: "H.264" }]);
  // one track needs no number
  assert.deepEqual(videoInfoRows({ audio_streams: [{ codec: "aac", channels: 2 }] }), [{ label: "Sound", value: "AAC · stereo" }]);
});
