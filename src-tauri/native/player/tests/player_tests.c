/* Tests for the native player core, run from the Rust test suite through
   tuck_player_test_failures() so they run wherever the app's tests do. */
#include <math.h>
#include <stdio.h>

#include "../audio_timing.h"
#include "../edits.h"
#include "../engine.h"
#include "../framebuffer_cache.h"
#include "../lut_blend.h"
#include "../lut_split.h"
#include "../mix.h"
#include "../playback_state.h"
#include "../seek_request.h"
#include "../shared_file.h"
#include "../view.h"

#ifdef _WIN32
#include <string.h>
#include <wchar.h>
#include <windows.h>
#endif

static int failures;

#define CHECK(condition)                                                        \
    do {                                                                        \
        if (!(condition)) {                                                     \
            failures++;                                                         \
            fprintf(stderr, "%s:%d: check failed: %s\n", __FILE__, __LINE__, #condition); \
        }                                                                       \
    } while (0)

static int close_to(double a, double b) {
    return fabs(a - b) < 1e-9;
}

static void source_delta(void) {
    const double cases[][3] = {
        {19.163333333333334, 19.17, -6.666666666667},
        {2.0, 21.166666666666668, -19166.666666666668},
        {2.0, 40.333333333333336, -38333.333333333336},
        {12.0, 42.2, -30200.0},
        {5.003333333333333, 5.0, 3.333333333333},
    };
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i)
        CHECK(fabs(playback_source_delta_ms(cases[i][0], cases[i][1]) - cases[i][2]) < 1e-7);
    PlaybackClock seek = {0};
    clock_reset(&seek, 4.6, 1);
    clock_update(&seek, 0.75);
    CHECK(fabs(playback_source_delta_ms(5.1, clock_source(&seek)) + 250.0) < 1e-7);
}

static float source[PCM_CAPACITY * 2], result[PCM_CAPACITY * 2];

static void pcm_queue(void) {
    PcmQueue q = {0};
    for (size_t i = 0; i < PCM_CAPACITY * 2; i++) source[i] = (float)i;
    pcm_reset(&q, 7);
    CHECK(pcm_write(&q, source, PCM_CAPACITY, 7) == PCM_CAPACITY);
    CHECK(pcm_write(&q, source, 1, 7) == 0);
    CHECK(pcm_read(&q, result, 23) == 23);
    for (int i = 0; i < 46; i++) CHECK(result[i] == source[i]);
    CHECK(pcm_write(&q, source, 23, 7) == 23);
    CHECK(pcm_read(&q, result, PCM_CAPACITY) == PCM_CAPACITY);
    CHECK(result[0] == source[46]);
    CHECK(result[(PCM_CAPACITY - 23) * 2] == source[0]);
    pcm_reset(&q, 8);
    CHECK(q.count == 0);
    CHECK(pcm_write(&q, source, 20, 7) == 0);
    CHECK(pcm_write(&q, source, 20, 8) == 20);
    pcm_reset(&q, 9);
    pcm_note_underrun(&q, 7);
    CHECK(q.late_debt == 7);
    CHECK(pcm_write(&q, source, 5, 9) == 5 && q.count == 0 && q.late_debt == 2);
    CHECK(pcm_write(&q, source + 10, 6, 9) == 6 && q.count == 4 && q.late_debt == 0);
    CHECK(pcm_read(&q, result, 4) == 4 && result[0] == source[14]);
    CHECK(q.late_dropped == 7);
    pcm_note_underrun(&q, 4);
    pcm_reset(&q, 10);
    CHECK(q.late_debt == 0);
    /* a drop empties only its own generation and keeps the debt of a device that ran dry */
    CHECK(pcm_write(&q, source, 30, 10) == 30);
    CHECK(pcm_drop(&q, 9) == 0 && q.count == 30);
    pcm_note_underrun(&q, 3);
    CHECK(pcm_drop(&q, 10) == 30 && q.count == 0 && q.late_debt == 3);
    CHECK(pcm_read(&q, result, 4) == 0);
    CHECK(pcm_write(&q, source, 8, 10) == 8 && q.count == 5);
    CHECK(pcm_read(&q, result, 5) == 5 && result[0] == source[6]);
}

static void capacities(void) {
    CHECK(playback_video_capacity(60) == 14);
    CHECK(playback_video_capacity(300) == 40);
    CHECK(playback_video_capacity(360) == 40);
    /* a 24 fps video on a 360 Hz display queues 200 ms of its own frames, not 40 */
    CHECK(playback_queue_capacity(360, 24) == 7);
    CHECK(playback_queue_capacity(60, 60) == 14);
    CHECK(playback_queue_capacity(60, 120) == 14);
    CHECK(playback_queue_capacity(360, 0) == 40);
    CHECK(playback_queue_capacity(0, 24) == 7);
    CHECK(playback_queue_capacity(0, 0) == 14);
    CHECK(playback_audio_prebuffer(1920) == 4800);
    CHECK(playback_audio_prebuffer(4800) == 4800);
    CHECK(playback_audio_prebuffer(0) == 0);
    CHECK(playback_audio_prebuffer(4801) == 0);
}

static void clock_and_preview(void) {
    PreviewState preview = {0};
    preview_begin(&preview, 7);
    CHECK(preview_needs_frame(&preview, 0, 0));
    CHECK(!preview_needs_frame(&preview, 1, 7));
    CHECK(!preview_complete(&preview, RENDER_DEFERRED, 7));
    CHECK(preview.pending && !preview_needs_frame(&preview, 1, 7));
    CHECK(!preview_complete(&preview, RENDER_SUBMITTED, 6));
    CHECK(!preview_complete(&preview, RENDER_FAILED, 7));
    CHECK(preview.pending);
    CHECK(preview_complete(&preview, RENDER_SUBMITTED, 7));
    CHECK(!preview.pending);

    PlaybackClock c = {0};
    clock_reset(&c, 5.25, 8);
    clock_update(&c, 0.125);
    CHECK(close_to(clock_source(&c), 5.375));
    clock_pause(&c, 1);
    clock_update(&c, 0.9);
    CHECK(close_to(clock_source(&c), 5.375));
    clock_pause(&c, 0);
    clock_update(&c, 0.25);
    CHECK(close_to(clock_source(&c), 5.5));
    clock_update(&c, 0.2);
    CHECK(close_to(clock_source(&c), 5.5));
    double elapsed = c.elapsed;
    clock_reset(&c, 1.0, 9);
    CHECK(c.generation == 9 && clock_source(&c) == 1.0);
    CHECK(c.elapsed == elapsed);
    CHECK(!frame_current(8, 9) && frame_current(9, 9));

    /* a seek holds the clock until its own generation's frame is shown */
    clock_pause(&c, 1);
    clock_reset(&c, 8.2, 10);
    preview_begin(&preview, 10);
    clock_update(&c, .194);
    CHECK(clock_source(&c) == 8.2);
    CHECK(!preview_complete(&preview, RENDER_DEFERRED, 10));
    CHECK(!preview_complete(&preview, RENDER_SUBMITTED, 9));
    CHECK(preview.pending && c.paused);
    if (preview_complete(&preview, RENDER_SUBMITTED, 10)) clock_pause(&c, 0);
    clock_update(&c, .01);
    CHECK(!preview.pending && !c.paused && close_to(clock_source(&c), 8.21));
}

static void seek_requests(void) {
    SeekRequest state = {0};
    CHECK(seek_request_accept(&state, 1, 2));
    CHECK(state.requested == 1 && state.confirmed == 0);
    CHECK(seek_request_accept(&state, 2, 3));
    /* the older seek's frame must not confirm the newer request */
    CHECK(!seek_request_confirm(&state, 2));
    CHECK(state.requested == 2 && state.confirmed == 0);
    CHECK(seek_request_confirm(&state, 3));
    CHECK(state.confirmed == 2);
    CHECK(!seek_request_accept(&state, 1, 4));
    CHECK(!seek_request_accept(&state, 2, 4));
    CHECK(!seek_request_accept(&state, 0, 4));
    CHECK(!seek_request_accept(&state, SEEK_REQUEST_MAX + 1, 4));
    for (unsigned i = 3; i <= 100; i++) CHECK(seek_request_accept(&state, i, i + 1));
    CHECK(!seek_request_confirm(&state, 100));
    CHECK(state.confirmed == 2);
    CHECK(seek_request_confirm(&state, 101));
    CHECK(state.confirmed == 100);
    /* a restart before the seek's frame showed moves the seek to the restart's generation */
    CHECK(seek_request_accept(&state, 101, 103));
    seek_request_follow(&state, 104);
    CHECK(!seek_request_confirm(&state, 103));
    CHECK(seek_request_confirm(&state, 104) && state.confirmed == 101);
    /* a confirmed seek stays where it was */
    seek_request_follow(&state, 105);
    CHECK(state.generation == 104);
}

static void audio_timing(void) {
    AudioTimingInput t = {.submitted = 48000, .queued = 480, .buffered = 240, .delay = 480,
                          .rate_num = 1, .rate_denom = 48000, .report_ns = 1000000000, .now_ns = 1000000000};
    double seconds = 0;
    CHECK(audio_timing_position(&t, &seconds) && close_to(seconds, .975));
    t.now_ns += 5000000;
    CHECK(audio_timing_position(&t, &seconds) && close_to(seconds, .980));
    t.rate_denom = 96000;
    t.delay = 960;
    CHECK(audio_timing_position(&t, &seconds) && close_to(seconds, .980));
    t.delay = -960;
    CHECK(audio_timing_position(&t, &seconds) && close_to(seconds, .990));
    t.submitted = 240;
    CHECK(audio_timing_position(&t, &seconds) && seconds == 0);
    t.queued = 0;
    t.buffered = 0;
    t.delay = 0;
    t.now_ns += 20000000;
    CHECK(audio_timing_position(&t, &seconds) && seconds == .005);
    t.rate_denom = 0;
    CHECK(!audio_timing_position(&t, &seconds));
    t.rate_denom = 48000;
    t.report_ns = 0;
    CHECK(!audio_timing_position(&t, &seconds));
    t.report_ns = 2000000000;
    t.now_ns = 1000000000;
    CHECK(!audio_timing_position(&t, &seconds));
    t.report_ns = 1000000000;
    t.now_ns = 1300000000;
    CHECK(!audio_timing_position(&t, &seconds));
}

static void audio_frame_starts(void) {
    /* AAC frames are 1024 samples; Matroska stores where each starts rounded to the millisecond */
    double end = 1024.0 / 48000;
    CHECK(audio_frame_start(0.021, end, 1) == end);
    CHECK(audio_frame_start(0.022, end, 1) == end);
    /* a frame missing from the recording keeps its silence */
    CHECK(audio_frame_start(end + 1024.0 / 48000, end, 1) == end + 1024.0 / 48000);
    /* the first frame after a seek or the file's start goes where it is stamped */
    CHECK(audio_frame_start(0.021, end, 0) == 0.021);
}

static TuckPlayerStatus status_at(TuckPlayer *player, double now) {
    TuckPlayerStatus status = {0};
    tuck_player_status(player, now, &status);
    return status;
}

static void engine(void) {
    CHECK(!tuck_player_create(0, 0));
    CHECK(!tuck_player_create(NAN, 0));
    TuckPlayer *player = tuck_player_create(10, 100);
    CHECK(player != NULL);
    if (!player) return;

    /* opening waits for the first frame, paused at the start */
    TuckPlayerStatus s = status_at(player, 100);
    CHECK(s.paused && s.seek_pending && s.position_seconds == 0 && s.generation == 1);
    tuck_player_frame_presented(player, 1, 100);
    CHECK(!status_at(player, 100).seek_pending);

    /* the clock runs only while playing */
    tuck_player_play(player, 101);
    CHECK(close_to(status_at(player, 102.5).position_seconds, 1.5));
    tuck_player_pause(player, 103);
    CHECK(close_to(status_at(player, 105).position_seconds, 2));
    tuck_player_play(player, 106);
    CHECK(close_to(status_at(player, 106.5).position_seconds, 2.5));

    /* a playing seek holds the clock until its frame is shown, then runs from that moment */
    CHECK(tuck_player_seek(player, 1, 4, 107));
    s = status_at(player, 107.2);
    CHECK(s.seek_pending && !s.paused && s.position_seconds == 4 && s.seek_request_id == 1 && s.confirmed_seek_request_id == 0);
    tuck_player_frame_presented(player, s.generation, 107.25);
    s = status_at(player, 107.5);
    CHECK(!s.seek_pending && s.confirmed_seek_request_id == 1 && close_to(s.position_seconds, 4.25));

    /* rapid seeks: only the newest request is confirmed, by its own frame */
    CHECK(tuck_player_seek(player, 2, 1, 108));
    uint64_t older = status_at(player, 108).generation;
    CHECK(tuck_player_seek(player, 3, 6, 108));
    tuck_player_frame_presented(player, older, 108.1);
    s = status_at(player, 108.1);
    CHECK(s.seek_pending && s.confirmed_seek_request_id == 1 && s.position_seconds == 6);
    tuck_player_frame_presented(player, s.generation, 108.1);
    CHECK(status_at(player, 108.1).confirmed_seek_request_id == 3);

    /* stale or repeated request IDs and positions outside the video are refused */
    CHECK(!tuck_player_seek(player, 3, 2, 109));
    CHECK(!tuck_player_seek(player, 2, 2, 109));
    CHECK(!tuck_player_seek(player, 4, -1, 109));
    CHECK(!tuck_player_seek(player, 4, 10.5, 109));
    CHECK(!tuck_player_seek(player, 4, NAN, 109));

    /* playback stops on the last frame and starts over when played again */
    s = status_at(player, 120);
    CHECK(s.ended && s.paused && s.position_seconds == 10);
    tuck_player_play(player, 121);
    s = status_at(player, 121);
    CHECK(!s.ended && !s.paused && s.seek_pending && s.position_seconds == 0);
    tuck_player_frame_presented(player, s.generation, 121);
    CHECK(close_to(status_at(player, 122).position_seconds, 1));

    /* a monotonic clock that goes backwards never moves the position back */
    double before = status_at(player, 123).position_seconds;
    CHECK(status_at(player, 122.5).position_seconds == before);
    tuck_player_destroy(player);
}

/* a new speed restarts at the same spot and the clock then runs at that speed */
static void playback_rate(void) {
    TuckPlayer *player = tuck_player_create(10, 100);
    CHECK(player != NULL);
    if (!player) return;
    tuck_player_frame_presented(player, 1, 100);
    CHECK(status_at(player, 100).rate == 1);
    CHECK(!tuck_player_set_rate(player, 0, 100));
    CHECK(!tuck_player_set_rate(player, 0.2, 100));
    CHECK(!tuck_player_set_rate(player, 4.5, 100));
    CHECK(!tuck_player_set_rate(player, NAN, 100));
    CHECK(status_at(player, 100).rate == 1);

    tuck_player_play(player, 101);
    CHECK(tuck_player_set_rate(player, 2, 102));
    TuckPlayerStatus s = status_at(player, 102.5);
    /* held on the spot it was playing until the new generation's frame is shown */
    CHECK(s.generation == 2 && s.seek_pending && !s.paused && close_to(s.position_seconds, 1) && s.rate == 2);
    tuck_player_frame_presented(player, 2, 103);
    CHECK(close_to(status_at(player, 104).position_seconds, 3));
    /* the same speed again changes nothing */
    CHECK(tuck_player_set_rate(player, 2, 104));
    CHECK(status_at(player, 104).generation == 2);

    /* slower than normal, paused: the spot stays and playing later runs at a quarter */
    tuck_player_pause(player, 104);
    CHECK(tuck_player_set_rate(player, 0.25, 105));
    s = status_at(player, 105);
    CHECK(s.generation == 3 && s.paused && close_to(s.position_seconds, 3));
    tuck_player_frame_presented(player, 3, 105);
    tuck_player_play(player, 106);
    CHECK(close_to(status_at(player, 108).position_seconds, 3.5));

    /* at the end it stays at the end */
    tuck_player_set_rate(player, 4, 108);
    tuck_player_frame_presented(player, 4, 108);
    tuck_player_play(player, 108);
    CHECK(status_at(player, 110).ended);
    uint64_t ended_generation = status_at(player, 110).generation;
    CHECK(tuck_player_set_rate(player, 1, 110));
    s = status_at(player, 110);
    CHECK(s.ended && s.generation == ended_generation && s.position_seconds == 10);
    tuck_player_destroy(player);
}

/* a made-up sound: each frame's left sample is its own file second, the right one is 1 */
static int position_read(void *opaque, int voice, double source_seconds, float *samples, size_t frames) {
    (void)voice;
    if (opaque) return 0;
    for (size_t i = 0; i < frames; i++) {
        samples[i * 2] = (float)(source_seconds + (double)i / MIX_RATE);
        samples[i * 2 + 1] = 1;
    }
    return 1;
}

static void mix_rules(void) {
    MixPiece faded = {.voice = 0, .start = 2, .end = 6, .source_in = 10, .gain = 0.5, .fade_in = 1, .fade_out = 2};
    CHECK(mix_piece_valid(&faded));
    CHECK(fabs(mix_piece_level(&faded, 2) - 0) < 1e-9);
    CHECK(fabs(mix_piece_level(&faded, 2.5) - 0.25) < 1e-9);
    CHECK(fabs(mix_piece_level(&faded, 3.5) - 0.5) < 1e-9);
    CHECK(fabs(mix_piece_level(&faded, 5) - 0.25) < 1e-9);
    CHECK(fabs(mix_piece_source(&faded, 3.25) - 11.25) < 1e-9);

    /* fades on a short piece: the lower of the two ramps, as the export's afade chain gives */
    MixPiece both = {.voice = 0, .start = 0, .end = 1, .gain = 1, .fade_in = 0.6, .fade_out = 0.4};
    CHECK(fabs(mix_piece_level(&both, 0.3) - 0.5) < 1e-9);
    CHECK(fabs(mix_piece_level(&both, 0.8) - 0.5) < 1e-9);

    /* a loop of the file's 2 to 2.5 s, starting 0.25 s into it */
    MixPiece loop = {.voice = 0, .start = 0, .end = 3, .source_in = 2.25, .gain = 1, .loop_start = 2, .loop_span = 0.5};
    CHECK(fabs(mix_piece_source(&loop, 0) - 2.25) < 1e-9);
    CHECK(fabs(mix_piece_source(&loop, 0.3) - 2.05) < 1e-9);
    CHECK(fabs(mix_piece_source(&loop, 1.0) - 2.25) < 1e-9);

    MixPiece broken[] = {
        {.voice = -1, .start = 0, .end = 1, .gain = 1},
        {.voice = 0, .start = 1, .end = 1, .gain = 1},
        {.voice = 0, .start = 0, .end = 1, .gain = NAN},
        {.voice = 0, .start = 0, .end = 1, .gain = 1, .fade_in = -1},
        {.voice = 0, .start = 0, .end = 1, .gain = 1, .loop_span = INFINITY},
    };
    for (size_t i = 0; i < sizeof(broken) / sizeof(broken[0]); i++) CHECK(!mix_piece_valid(&broken[i]));
}

static void mix_blocks(void) {
    enum { FRAMES = MIX_RATE };
    static float out[FRAMES * 2], scratch[FRAMES * 2];
    /* a piece from 1.25 s to 1.75 s at half level and a full one under all of it */
    MixPiece pieces[] = {
        {.voice = 0, .start = 1.25, .end = 1.75, .source_in = 4, .gain = 0.5},
        {.voice = 1, .start = 0, .end = 30, .source_in = 0, .gain = 1},
    };
    Mix mix = {pieces, 2};
    CHECK(mix_render(&mix, 1.0, FRAMES, position_read, NULL, out, scratch));
    /* before the first piece only the full one plays */
    CHECK(fabs(out[0] - 1.0f) < 1e-4 && fabs(out[1] - 1.0f) < 1e-6);
    /* inside both: the full one at its own second plus half of the other at file second 4 */
    size_t at = (size_t)(0.5 * MIX_RATE);
    CHECK(fabs(out[at * 2] - (1.5f + 0.5f * 4.25f)) < 1e-3);
    CHECK(fabs(out[at * 2 + 1] - 1.5f) < 1e-6);
    /* the piece ends exactly at its end */
    size_t end = (size_t)(0.75 * MIX_RATE);
    CHECK(fabs(out[(end - 1) * 2 + 1] - 1.5f) < 1e-6 && fabs(out[end * 2 + 1] - 1.0f) < 1e-6);

    /* a loop reads the file again from the loop start at the wrap */
    MixPiece loop = {.voice = 0, .start = 0, .end = 2, .source_in = 2, .gain = 1, .loop_start = 2, .loop_span = 0.5};
    Mix looped = {&loop, 1};
    CHECK(mix_render(&looped, 0, FRAMES, position_read, NULL, out, scratch));
    size_t wrap = (size_t)(0.5 * MIX_RATE);
    CHECK(fabs(out[(wrap - 1) * 2] - 2.5f) < 1e-3 && fabs(out[wrap * 2] - 2.0f) < 1e-4);

    /* nothing in a gap, and a sound that can't be read stops the block */
    MixPiece late = {.voice = 0, .start = 5, .end = 6, .gain = 1};
    Mix gap = {&late, 1};
    CHECK(mix_render(&gap, 0, FRAMES, position_read, NULL, out, scratch));
    CHECK(out[FRAMES] == 0 && out[FRAMES * 2 - 1] == 0);
    Mix unreadable = {pieces, 2};
    int marker = 1;
    CHECK(!mix_render(&unreadable, 0, FRAMES, position_read, &marker, out, scratch));
}

/* moved footage: segments show the file from their own place, black between them */
static void timeline_edits(void) {
    EditSegment segments[] = {{0, 5, 5}, {7, 15, 12}};
    CHECK(edits_valid(segments, 2, 15));
    CHECK(edits_valid(NULL, 0, 15));
    CHECK(!edits_valid(segments, 2, 14));
    CHECK(!edits_valid(segments, 2, 0));
    EditSegment overlapping[] = {{0, 5, 0}, {4, 8, 0}};
    CHECK(!edits_valid(overlapping, 2, 10));
    EditSegment backwards[] = {{3, 2, 0}};
    CHECK(!edits_valid(backwards, 1, 10));
    EditSegment before_file[] = {{0, 2, -1}};
    CHECK(!edits_valid(before_file, 1, 10));

    CHECK(edits_segment_at(segments, 2, 0) == 0);
    CHECK(edits_segment_at(segments, 2, 4.999) == 0);
    CHECK(edits_segment_at(segments, 2, 5) == EDITS_GAP);
    CHECK(edits_segment_at(segments, 2, 7) == 1);
    CHECK(edits_segment_at(segments, 2, 15) == EDITS_GAP);
    CHECK(edits_segment_at(NULL, 0, 3) == EDITS_WHOLE_FILE);
    CHECK(close_to(edits_source(segments, 0, 2), 7));
    CHECK(close_to(edits_source(segments, 1, 9.5), 14.5));
    CHECK(close_to(edits_source(NULL, EDITS_WHOLE_FILE, 3.25), 3.25));
}

/* edits make the timeline longer or shorter while it plays */
static void timeline_length(void) {
    TuckPlayer *player = tuck_player_create(10, 100);
    CHECK(player != NULL);
    if (!player) return;
    tuck_player_frame_presented(player, 1, 100);
    tuck_player_play(player, 100);
    CHECK(!tuck_player_set_duration(player, 0, 101));
    CHECK(!tuck_player_set_duration(player, NAN, 101));
    CHECK(tuck_player_set_duration(player, 20, 104));
    TuckPlayerStatus s = status_at(player, 112);
    CHECK(!s.ended && s.duration_seconds == 20 && close_to(s.position_seconds, 12));
    /* shorter than where it is: it stops at the new end */
    CHECK(tuck_player_set_duration(player, 8, 112));
    s = status_at(player, 113);
    CHECK(s.ended && s.paused && s.position_seconds == 8 && s.duration_seconds == 8);
    tuck_player_destroy(player);
}

/* sound added while playing: the same spot starts again so sound and clock begin together */
static void restart_in_place(void) {
    TuckPlayer *player = tuck_player_create(10, 100);
    CHECK(player != NULL);
    if (!player) return;
    tuck_player_frame_presented(player, 1, 100);
    tuck_player_play(player, 100);
    tuck_player_restart(player, 102);
    TuckPlayerStatus s = status_at(player, 102.5);
    CHECK(s.generation == 2 && s.seek_pending && !s.paused && close_to(s.position_seconds, 2));
    tuck_player_follow_sound(player, 1, 102.5);
    tuck_player_frame_presented(player, 2, 102.5);
    tuck_player_sound_played(player, 2, 0.5, 103);
    CHECK(close_to(status_at(player, 103).position_seconds, 2.5));
    /* the end stays the end */
    tuck_player_sound_played(player, 2, 9, 104);
    CHECK(status_at(player, 104).ended);
    tuck_player_restart(player, 105);
    s = status_at(player, 105);
    CHECK(s.ended && s.generation == 2);
    tuck_player_destroy(player);
}

/* a restart before a seek's frame is shown (a new speed, sound added, a shorter timeline) still
   confirms the seek once the restart's own frame is shown, so the page's playhead moves on */
static void seek_through_restart(void) {
    TuckPlayer *player = tuck_player_create(10, 100);
    CHECK(player != NULL);
    if (!player) return;
    tuck_player_frame_presented(player, 1, 100);
    tuck_player_play(player, 100);

    CHECK(tuck_player_seek(player, 1, 4, 101));
    CHECK(tuck_player_set_rate(player, 2, 101.01));
    TuckPlayerStatus s = status_at(player, 101.02);
    CHECK(s.seek_pending && s.confirmed_seek_request_id == 0 && close_to(s.position_seconds, 4) && s.rate == 2);
    /* the frame of the seek's own generation came too late to count */
    tuck_player_frame_presented(player, s.generation - 1, 101.03);
    CHECK(status_at(player, 101.03).confirmed_seek_request_id == 0);
    tuck_player_frame_presented(player, s.generation, 101.04);
    s = status_at(player, 101.04);
    CHECK(!s.seek_pending && s.confirmed_seek_request_id == 1);

    CHECK(tuck_player_seek(player, 2, 6, 102));
    tuck_player_restart(player, 102.01);
    s = status_at(player, 102.02);
    CHECK(s.seek_pending && s.confirmed_seek_request_id == 1 && close_to(s.position_seconds, 6));
    tuck_player_frame_presented(player, s.generation, 102.03);
    CHECK(status_at(player, 102.03).confirmed_seek_request_id == 2);

    /* past the new end: the seek is confirmed by the end's frame */
    CHECK(tuck_player_seek(player, 3, 8, 103));
    CHECK(tuck_player_set_duration(player, 5, 103.01));
    s = status_at(player, 103.02);
    CHECK(s.ended && s.seek_pending && s.position_seconds == 5 && s.confirmed_seek_request_id == 2);
    tuck_player_frame_presented(player, s.generation, 103.03);
    CHECK(status_at(player, 103.03).confirmed_seek_request_id == 3);

    /* once confirmed, a later restart's frame doesn't confirm anything again */
    tuck_player_play(player, 104);
    s = status_at(player, 104);
    CHECK(s.seek_pending && s.seek_request_id == 3 && s.confirmed_seek_request_id == 3);
    tuck_player_frame_presented(player, s.generation, 104.01);
    CHECK(status_at(player, 104.01).confirmed_seek_request_id == 3);
    CHECK(tuck_player_seek(player, 4, 1, 105));
    tuck_player_destroy(player);
}

/* whatever the phase between source frames, the keep grid and the refreshes, every refresh window
   holds a kept frame, at every speed, as long as the source has a frame for each refresh */
static void keep_grid(void) {
    const double fps[] = {24, 30, 50, 60, 120, 300};
    const double rates[] = {1, 1.25, 1.5, 2, 3, 4};
    uint32_t state = 99;
    for (size_t a = 0; a < sizeof(fps) / sizeof(fps[0]); a++)
        for (size_t b = 0; b < sizeof(rates) / sizeof(rates[0]); b++)
            for (int trial = 0; trial < 20; trial++) {
                double frame = 1 / fps[a], window = rates[b] / 60;
                if (frame > window) continue;
                state = state * 1103515245u + 12345u;
                double target = (state >> 8) % 1000 / 1000.0 * frame * 3;
                state = state * 1103515245u + 12345u;
                double refresh_phase = (state >> 8) % 1000 / 1000.0 * window;
                double step = playback_keep_step(window, frame);
                double kept[4000];
                size_t count = 0;
                double next = target;
                for (int k = 0; k < 2000 && count < 4000; k++) {
                    double time = k * frame;
                    if (time + 1e-6 < target) continue;
                    if (count && time + 1e-6 < next) continue;
                    kept[count++] = time;
                    next = playback_next_keep(next, time, step);
                }
                double end = 1999 * frame - window;
                size_t i = 0;
                for (double start = target + refresh_phase; start + window < end; start += window) {
                    while (i < count && kept[i] <= start) i++;
                    if (!(i < count && kept[i] <= start + window)) {
                        printf("no kept frame at %.0f fps, %.2fx, window from %.4f\n", fps[a], rates[b], start);
                        CHECK(0);
                        return;
                    }
                }
            }
    CHECK(playback_keep_step(0, 1 / 60.0) == 0);
    CHECK(playback_keep_step(1 / 60.0, 1 / 60.0) == 0);
    CHECK(close_to(playback_keep_step(4 / 60.0, 1 / 60.0), 3 / 60.0));
}

/* playing, a frame due within a millisecond is shown now; paused, a seek half a millisecond
   before frame 45 keeps frame 44, as the decoder picked it, while a seek onto frame 45's own time
   shows it whatever the rounding */
static void frame_due(void) {
    const double frame = 45 / 30.0;
    CHECK(playback_frame_due_by(frame - 0.0005, 1) >= frame);
    CHECK(playback_frame_due_by(frame - 0.002, 1) < frame);
    CHECK(playback_frame_due_by(frame - 0.0005, 0) < frame);
    CHECK(playback_frame_due_by(frame - 1e-9, 0) >= frame);
    CHECK(playback_frame_due_by(1.5, 0) >= 1.5000000001);
}

static int same_rect(SplitRect a, SplitRect b) {
    return fabsf(a.x0 - b.x0) < 1e-4f && fabsf(a.y0 - b.y0) < 1e-4f && fabsf(a.x1 - b.x1) < 1e-4f &&
           fabsf(a.y1 - b.y1) < 1e-4f;
}

/* comparing the LUT a quarter of the way in: the screen is cut along x, and the image along the
   axis its clockwise turn lays across the screen, so the LUT's part shows the right of the picture */
static void lut_split(void) {
    const SplitRect target = {100, 10, 500, 235}, image = {0, 0, 1920, 1080};
    SplitRect on_screen, from_image;
    lut_split_right(target, image, 0, 0.25, &on_screen, &from_image);
    CHECK(same_rect(on_screen, (SplitRect){200, 10, 500, 235}));
    CHECK(same_rect(from_image, (SplitRect){480, 0, 1920, 1080}));
    /* turned right, the image's top shows on the right of the screen */
    lut_split_right(target, image, 1, 0.25, &on_screen, &from_image);
    CHECK(same_rect(on_screen, (SplitRect){200, 10, 500, 235}));
    CHECK(same_rect(from_image, (SplitRect){0, 0, 1920, 810}));
    lut_split_right(target, image, 2, 0.25, &on_screen, &from_image);
    CHECK(same_rect(from_image, (SplitRect){0, 0, 1440, 1080}));
    lut_split_right(target, image, 3, 0.25, &on_screen, &from_image);
    CHECK(same_rect(from_image, (SplitRect){0, 270, 1920, 1080}));
    /* a turn counted past a full one, or backwards, is the same turn */
    lut_split_right(target, image, -3, 0.25, &on_screen, &from_image);
    CHECK(same_rect(from_image, (SplitRect){0, 0, 1920, 810}));
    /* OpenGL's upside-down target keeps its rows; only x is cut */
    lut_split_right((SplitRect){0, 235, 400, 10}, image, 0, 0.5, &on_screen, &from_image);
    CHECK(same_rect(on_screen, (SplitRect){200, 235, 400, 10}));
}

static int same_view_rect(ViewRect a, ViewRect b) {
    return fabsf(a.x0 - b.x0) < 1e-3f && fabsf(a.y0 - b.y0) < 1e-3f && fabsf(a.x1 - b.x1) < 1e-3f &&
           fabsf(a.y1 - b.y1) < 1e-3f;
}

/* the editor's crop, turn and flips: the part of the decoded planes to draw and its turn */
static void view_geometry(void) {
    const ViewRect planes = {0, 0, 1920, 1080};
    int rotation = -1;
    TuckVideoView whole = VIEW_WHOLE;
    /* no view draws the whole picture as the file turns it, as before views existed */
    CHECK(same_view_rect(view_image_crop(planes, 0, &whole, &rotation), planes) && rotation == 0);
    CHECK(same_view_rect(view_image_crop(planes, 1, &whole, &rotation), planes) && rotation == 1);

    TuckVideoView crop = {0.25, 0, 0.5, 0.5, 0, 0, 0, 0};
    CHECK(same_view_rect(view_image_crop(planes, 0, &crop, &rotation), (ViewRect){480, 0, 1440, 540}));
    /* a phone video stored sideways: the top half the editor sees is the planes' left half */
    TuckVideoView top = {0, 0, 1, 0.5, 0, 0, 0, 0};
    CHECK(same_view_rect(view_image_crop(planes, 1, &top, &rotation), (ViewRect){0, 0, 960, 1080}));
    /* turned the other way, the left half the editor sees is the planes' top half */
    TuckVideoView left = {0, 0, 0.5, 1, 0, 0, 0, 0};
    CHECK(same_view_rect(view_image_crop(planes, 3, &left, &rotation), (ViewRect){0, 0, 1920, 540}));
    CHECK(same_view_rect(view_image_crop(planes, 2, &left, &rotation), (ViewRect){960, 0, 1920, 1080}));

    /* the editor's turn adds to the file's */
    TuckVideoView turned = {0, 0, 1, 1, 1, 0, 0, 0};
    view_image_crop(planes, 1, &turned, &rotation);
    CHECK(rotation == 2);
    /* flips mirror the picture as shown: across the planes' x unturned, across their y turned */
    TuckVideoView mirrored = {0, 0, 1, 1, 0, 1, 0, 0};
    CHECK(same_view_rect(view_image_crop(planes, 0, &mirrored, &rotation), (ViewRect){1920, 0, 0, 1080}));
    mirrored.quarter_turns = 1;
    CHECK(same_view_rect(view_image_crop(planes, 0, &mirrored, &rotation), (ViewRect){0, 1080, 1920, 0}));
    TuckVideoView upside = {0, 0, 1, 1, 0, 0, 1, 0};
    CHECK(same_view_rect(view_image_crop(planes, 0, &upside, &rotation), (ViewRect){0, 1080, 1920, 0}));
    CHECK(same_view_rect(view_image_crop(planes, 3, &upside, &rotation), (ViewRect){1920, 0, 0, 1080}));
    /* a plane rectangle that starts inside the texture, as a decoder's crop does */
    CHECK(same_view_rect(view_image_crop((ViewRect){8, 4, 1928, 1084}, 0, &crop, &rotation),
                         (ViewRect){488, 4, 1448, 544}));
    CHECK(fabsf(view_crop_aspect((ViewRect){1920, 0, 0, 1080}) - 16.0f / 9) < 1e-5f);

    CHECK(view_valid(&whole) && view_valid(&crop) && view_valid(&mirrored));
    TuckVideoView bad = crop;
    bad.width = 0;
    CHECK(!view_valid(&bad));
    bad = crop;
    bad.x = 0.6;
    CHECK(!view_valid(&bad));
    bad = crop;
    bad.y = NAN;
    CHECK(!view_valid(&bad));
    bad = crop;
    bad.quarter_turns = 4;
    CHECK(!view_valid(&bad));
    bad = crop;
    bad.flip_vertical = 2;
    CHECK(!view_valid(&bad));
    CHECK(!view_valid(NULL));
}

/* a draw picks its frame for when it reaches the screen, without moving the clock there */
static void position_ahead(void) {
    TuckPlayer *player = tuck_player_create(10, 100);
    CHECK(player != NULL);
    if (!player) return;
    tuck_player_frame_presented(player, 1, 100);
    CHECK(tuck_player_position_at(player, 100.016) == 0);
    tuck_player_play(player, 101);
    CHECK(close_to(status_at(player, 102).position_seconds, 1));
    CHECK(close_to(tuck_player_position_at(player, 102.016), 1.016));
    CHECK(close_to(status_at(player, 102).position_seconds, 1));
    tuck_player_set_rate(player, 2, 102);
    tuck_player_frame_presented(player, 2, 102);
    CHECK(close_to(status_at(player, 103).position_seconds, 3));
    CHECK(close_to(tuck_player_position_at(player, 103.01), 3.02));
    CHECK(tuck_player_position_at(player, 200) == 10);
    tuck_player_pause(player, 103);
    CHECK(close_to(tuck_player_position_at(player, 104), 3));

    /* on sound, not before the sound of this start has been heard, after a pause too */
    tuck_player_follow_sound(player, 1, 104);
    tuck_player_play(player, 104);
    tuck_player_restart(player, 104);
    TuckPlayerStatus s = status_at(player, 104);
    tuck_player_frame_presented(player, s.generation, 104);
    CHECK(close_to(tuck_player_position_at(player, 104.05), s.position_seconds));
    tuck_player_sound_played(player, s.generation, 0.1, 104.1);
    s = status_at(player, 104.1);
    CHECK(close_to(tuck_player_position_at(player, 104.11), s.position_seconds + 0.02));
    tuck_player_pause(player, 104.2);
    tuck_player_play(player, 104.3);
    s = status_at(player, 104.3);
    CHECK(close_to(tuck_player_position_at(player, 104.32), s.position_seconds));
    tuck_player_sound_played(player, s.generation, 0.15, 104.35);
    s = status_at(player, 104.35);
    CHECK(close_to(tuck_player_position_at(player, 104.36), s.position_seconds + 0.02));
    tuck_player_destroy(player);
}

/* with sound, the clock follows what the listener has heard instead of the monotonic clock */
static void sound_clock(void) {
    TuckPlayer *player = tuck_player_create(10, 100);
    CHECK(player != NULL);
    if (!player) return;
    tuck_player_follow_sound(player, 1, 100);
    tuck_player_frame_presented(player, 1, 100);
    tuck_player_play(player, 101);

    /* only heard sound moves the clock; time passing without it doesn't */
    CHECK(status_at(player, 101.5).position_seconds == 0);
    tuck_player_sound_played(player, 1, 0.5, 101.6);
    CHECK(close_to(status_at(player, 105).position_seconds, 0.5));
    /* the device's report never moves the clock back */
    tuck_player_sound_played(player, 1, 0.4, 105.1);
    CHECK(close_to(status_at(player, 105.1).position_seconds, 0.5));

    /* a seek's sound counts only once its frame is shown, and old sound never counts */
    CHECK(tuck_player_seek(player, 1, 4, 106));
    TuckPlayerStatus s = status_at(player, 106);
    tuck_player_sound_played(player, s.generation - 1, 2, 106.1);
    tuck_player_sound_played(player, s.generation, 0.1, 106.1);
    CHECK(status_at(player, 106.1).position_seconds == 4);
    tuck_player_frame_presented(player, s.generation, 106.2);
    CHECK(status_at(player, 106.3).position_seconds == 4);
    tuck_player_sound_played(player, s.generation, 0.25, 106.5);
    CHECK(close_to(status_at(player, 106.5).position_seconds, 4.25));

    /* sound heard after a pause took effect doesn't move the paused clock */
    tuck_player_pause(player, 107);
    tuck_player_sound_played(player, s.generation, 0.3, 107.1);
    CHECK(close_to(status_at(player, 108).position_seconds, 4.25));
    tuck_player_play(player, 108);
    tuck_player_sound_played(player, s.generation, 0.5, 108.2);
    CHECK(close_to(status_at(player, 108.2).position_seconds, 4.5));

    /* heard sound reaching the end stops playback there */
    tuck_player_sound_played(player, s.generation, 6.5, 110);
    s = status_at(player, 110);
    CHECK(s.ended && s.paused && s.position_seconds == 10);

    /* when the device fails, the clock carries on in monotonic time from where the sound left it */
    tuck_player_play(player, 111);
    s = status_at(player, 111);
    tuck_player_frame_presented(player, s.generation, 111);
    tuck_player_sound_played(player, s.generation, 1, 111.5);
    tuck_player_follow_sound(player, 0, 112);
    CHECK(close_to(status_at(player, 113).position_seconds, 2));
    tuck_player_destroy(player);
}

/* sound that stops being heard while the clock runs is a stall, so the clock can leave it */
static void sound_stall(void) {
    TuckPlayer *player = tuck_player_create(10, 100);
    CHECK(player != NULL);
    if (!player) return;
    tuck_player_follow_sound(player, 1, 100);
    /* a clock waiting for its first frame, or paused, never stalls */
    tuck_player_play(player, 100);
    CHECK(!tuck_player_sound_stalled(player, 105, 1.5));
    tuck_player_frame_presented(player, 1, 105);
    /* running, it waits for sound from the moment it started */
    CHECK(!tuck_player_sound_stalled(player, 106.4, 1.5));
    CHECK(tuck_player_sound_stalled(player, 106.6, 1.5));
    /* and from the last sound it heard */
    tuck_player_sound_played(player, 1, 0.2, 106.7);
    CHECK(!tuck_player_sound_stalled(player, 108, 1.5));
    CHECK(tuck_player_sound_stalled(player, 108.3, 1.5));
    tuck_player_pause(player, 108.4);
    CHECK(!tuck_player_sound_stalled(player, 120, 1.5));
    /* playing again starts the wait over */
    tuck_player_play(player, 120);
    CHECK(!tuck_player_sound_stalled(player, 121, 1.5));
    CHECK(tuck_player_sound_stalled(player, 121.6, 1.5));
    /* a seek waits for its frame first, then for its own sound */
    CHECK(tuck_player_seek(player, 1, 5, 122));
    CHECK(!tuck_player_sound_stalled(player, 124, 1.5));
    tuck_player_frame_presented(player, status_at(player, 124).generation, 124);
    CHECK(!tuck_player_sound_stalled(player, 125, 1.5));
    CHECK(tuck_player_sound_stalled(player, 125.6, 1.5));
    /* on monotonic time there is no sound to wait for */
    tuck_player_follow_sound(player, 0, 126);
    CHECK(!tuck_player_sound_stalled(player, 140, 1.5));
    tuck_player_destroy(player);
}

/* the preview's LUT at a strength is the table blended with an identity table, as the export
   bakes it; R changes fastest */
static void lut_strength(void) {
    float table[2 * 2 * 2 * 3], out[2 * 2 * 2 * 3];
    for (int i = 0; i < 24; i++) table[i] = 0.25f;
    lut_blend(out, table, 2, 1);
    CHECK(out[0] == 0.25f && out[23] == 0.25f);
    lut_blend(out, table, 2, 0);
    /* sample 1 is r=1, g=0, b=0; sample 6 is r=0, g=1, b=1 */
    CHECK(out[3] == 1 && out[4] == 0 && out[5] == 0);
    CHECK(out[18] == 0 && out[19] == 1 && out[20] == 1);
    lut_blend(out, table, 2, 0.5);
    CHECK(fabs(out[3] - 0.625) < 1e-6 && fabs(out[4] - 0.125) < 1e-6);
}

/* GTK hands the same framebuffer every frame; a new wrapper is made only when it changes */
static void framebuffer_cache(void) {
    FramebufferCacheState state = {0};
    CHECK(!framebuffer_cache_matches(&state, 0, 1920, 1080));
    framebuffer_cache_created(&state, 0, 1920, 1080);
    for (unsigned frame = 0; frame < 100000; ++frame) CHECK(framebuffer_cache_matches(&state, 0, 1920, 1080));
    CHECK(state.wraps == 1);
    CHECK(!framebuffer_cache_matches(&state, 3, 1920, 1080));
    CHECK(!framebuffer_cache_matches(&state, 0, 960, 1080));
    CHECK(!framebuffer_cache_matches(&state, 0, 1920, 640));
    framebuffer_cache_reset(&state);
    CHECK(!framebuffer_cache_matches(&state, 0, 1920, 1080));
    CHECK(state.wraps == 1);
    framebuffer_cache_created(&state, 3, 960, 640);
    CHECK(framebuffer_cache_matches(&state, 3, 960, 640) && state.wraps == 2);
}

#ifdef _WIN32
/* the player reads a video that Tuck or Explorer renames, moves to the Recycle Bin or deletes */
static void shared_file(void) {
    wchar_t folder[MAX_PATH], path[MAX_PATH + 64], renamed[MAX_PATH + 64];
    CHECK(GetTempPathW(MAX_PATH, folder) > 0);
    unsigned long id = GetCurrentProcessId();
    swprintf(path, MAX_PATH + 64, L"%lstuck player ünïcode %lu.mp4", folder, id);
    swprintf(renamed, MAX_PATH + 64, L"%lstuck player renamed %lu.mp4", folder, id);
    HANDLE writer = CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    CHECK(writer != INVALID_HANDLE_VALUE);
    DWORD written = 0;
    CHECK(WriteFile(writer, "0123456789", 10, &written, NULL) && written == 10);
    CloseHandle(writer);
    char utf8[4 * (MAX_PATH + 64)];
    CHECK(WideCharToMultiByte(CP_UTF8, 0, path, -1, utf8, (int)sizeof(utf8), NULL, NULL) > 0);

    void *file = shared_file_open(utf8);
    CHECK(file != NULL);
    if (!file) {
        DeleteFileW(path);
        return;
    }
    unsigned char bytes[4];
    CHECK(shared_file_size(file) == 10);
    CHECK(shared_file_read(file, bytes, 4) == 4 && memcmp(bytes, "0123", 4) == 0);
    /* moving to the Recycle Bin is a rename too */
    CHECK(MoveFileW(path, renamed));
    CHECK(shared_file_seek(file, 6, SEEK_SET) == 6);
    CHECK(shared_file_read(file, bytes, 4) == 4 && memcmp(bytes, "6789", 4) == 0);
    CHECK(shared_file_read(file, bytes, 4) == 0);
    CHECK(shared_file_seek(file, -3, SEEK_END) == 7);
    CHECK(DeleteFileW(renamed));
    shared_file_close(file);
    CHECK(GetFileAttributesW(renamed) == INVALID_FILE_ATTRIBUTES);
    CHECK(shared_file_open(utf8) == NULL);
    DeleteFileW(path);
    DeleteFileW(renamed);
}
#endif

int tuck_player_test_failures(void) {
    failures = 0;
#ifdef _WIN32
    shared_file();
#endif
    source_delta();
    pcm_queue();
    capacities();
    clock_and_preview();
    seek_requests();
    audio_timing();
    audio_frame_starts();
    engine();
    playback_rate();
    restart_in_place();
    seek_through_restart();
    timeline_length();
    timeline_edits();
    mix_rules();
    mix_blocks();
    sound_clock();
    position_ahead();
    keep_grid();
    frame_due();
    sound_stall();
    lut_strength();
    lut_split();
    view_geometry();
    framebuffer_cache();
    return failures;
}
