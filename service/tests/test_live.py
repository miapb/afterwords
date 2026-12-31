"""The transcript of a running recording: reading the growing tracks, the pieces, and the hand over to
the transcribe step."""
import sqlite3
from dataclasses import replace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from fakes import FakeClock, FakeTranscriber, make_ctx, make_deps
from meetingnotes import api, jobqueue, pipeline, store
from meetingnotes.core.word_times import packed
from meetingnotes.live import (
    DETECT_SPEECH_S,
    LOOK_S,
    NEWEST_EVERY_S,
    PAUSE_S,
    SLOW_PASS_S,
    LiveTranscript,
    NewestPace,
    read_track,
    recorded_s,
)
from meetingnotes.models import Segment
from meetingnotes.ports import LivePiece, LiveTranscriber
from meetingnotes.recorder.core import TARGET_RATE, TrackWriter


class FakeLive(FakeTranscriber):
    """Every 10 s of sound is a finished stretch with one line. What is left are the newest words: one
    line that says up to where it was heard."""

    def __init__(self, **kwargs):
        super().__init__(segments={}, **kwargs)
        self.pieces = []
        self.gains = []
        self.wanted_speech = []
        # What the language was asked for: the seconds of the longest piece, known and current.
        self.asked = []
        self.slow_pass_s = []
        self.starts = {}
        self.fail = False
        self.passes = 0
        # The seconds at the end of a finished stretch that are left for the next one.
        self.held_back = 0
        self.on_language = lambda: None
        # Called when the model runs, as time goes by.
        self.on_pass = lambda: None

    def live_language(self, tracks, speech_s, known=(), current=None, slow_pass_s=None):
        self.wanted_speech.append(speech_s)
        heard = max((len(a) / TARGET_RATE for a, _ in tracks if a.any()), default=0)
        self.asked.append((heard, list(known), current))
        self.slow_pass_s.append(slow_pass_s)
        self.on_language()
        return self.language if heard and heard >= speech_s else None

    def transcribe_next(
        self, audio, track, *, language, hotwords=None, gain=1.0, heard=None, on_model=lambda: None
    ):
        if len(audio):
            self.gains.append((track, gain))
        if self.fail:
            raise RuntimeError("driver")
        seconds = len(audio) / TARGET_RATE
        self.pieces.append((track, seconds, language))
        if not audio.any():
            return LivePiece([], max(0.0, seconds - 2), transcribed=False)
        finished = seconds >= 10
        if not finished and (heard is None or seconds - heard < 0.5):
            return LivePiece([], 0.0, transcribed=False)
        on_model()
        self.passes += 1
        self.on_pass()
        if finished:
            line = Segment(1000, 9000, f"{track} line", track)
            return LivePiece([line], 10.0 - self.held_back, transcribed=True, heard=10.0)
        newest = [Segment(500, round(seconds * 1000), f"{track} to {seconds:g}", track)]
        return LivePiece([], 0.0, transcribed=False, newest=newest, heard=seconds)

    def transcribe(self, audio_path, track, *, start_s=0.0, **kwargs):
        self.starts[track] = start_s
        done = super().transcribe(audio_path, track, **kwargs)
        after = Segment(round(start_s * 1000), round(start_s * 1000) + 500, "after", track)
        return type(done)(track, done.language, [after])


class Recording:
    """A meeting whose tracks are still open, as the recorder has them."""

    def __init__(self, conn, folder):
        folder.mkdir()
        self.conn = conn
        self.writers = {t: TrackWriter(folder / f"{t}.wav") for t in ("mic", "system")}
        self.meeting = store.create_meeting(conn, title="Sync", space="work", engine="ollama")
        store.update_meeting(conn, self.meeting.id, audio_dir=str(folder))

    def add(self, seconds, *, mic=0.2, system=0.0):
        for track, value in (("mic", mic), ("system", system)):
            block = np.full(round(seconds * TARGET_RATE), value, dtype=np.float32)
            self.writers[track].write(block, TARGET_RATE)

    def stop(self):
        for writer in self.writers.values():
            writer.close()
        store.update_meeting(self.conn, self.meeting.id, status="queued")
        return store.enqueue_job(self.conn, self.meeting.id)

    @property
    def lines(self):
        return [(s.start_ms, s.text) for s in store.get_segments(self.conn, self.meeting.id)]

    @property
    def newest(self):
        return [s.text for s in store.live_newest(self.conn, self.meeting.id)]

    @property
    def done(self):
        return store.live_transcript(self.conn, self.meeting.id)


@pytest.fixture
def recording(conn, tmp_path):
    made = Recording(conn, tmp_path / "audio")
    yield made
    for writer in made.writers.values():
        writer.close()


def test_the_fakes_are_told_apart():
    assert isinstance(FakeLive(), LiveTranscriber)
    assert not isinstance(FakeTranscriber(), LiveTranscriber)


def test_a_track_is_read_while_the_recorder_has_it_open(tmp_path):
    writer = TrackWriter(tmp_path / "mic.wav")
    try:
        writer.write(np.full(TARGET_RATE, 0.25, dtype=np.float32), TARGET_RATE)
        writer.write(np.full(TARGET_RATE, -0.5, dtype=np.float32), TARGET_RATE)
        assert recorded_s(writer.path) == pytest.approx(2.0, abs=0.001)
        assert read_track(writer.path, 0, 0.5) == pytest.approx(np.full(8000, 0.25), abs=1e-3)
        assert read_track(writer.path, 1.5, 60) == pytest.approx(np.full(8000, -0.5), abs=1e-3)
        assert len(read_track(writer.path, 5, 60)) == 0
    finally:
        writer.close()
    assert recorded_s(writer.path) == 2.0


def test_a_missing_track_reads_as_empty(tmp_path):
    assert recorded_s(tmp_path / "mic.wav") == 0.0
    assert len(read_track(tmp_path / "mic.wav", 0, 1)) == 0


def test_lines_come_while_recording_with_times_of_the_whole_recording(conn, recording):
    live = LiveTranscript(make_ctx(conn, FakeLive()))
    before = store.revision(conn)
    recording.add(25)
    assert live.step() is True
    assert store.get_meeting(conn, recording.meeting.id).language == "no"
    assert live.step() is True
    assert recording.lines == [(1000, "mic line"), (11_000, "mic line")]
    assert live.step() is False
    recording.add(10)
    assert live.step() is True
    assert recording.lines[-1] == (21_000, "mic line")
    assert recording.done.mic_ms == 30_000
    assert store.revision(conn) > before


def test_silence_is_passed_over(conn, recording):
    live = LiveTranscript(make_ctx(conn, FakeLive()))
    recording.add(60)
    while live.step():
        pass
    assert recording.done.system_ms == 55_000
    assert {track for track, _, _ in live.ctx.transcriber.pieces} == {"mic", "system"}


def hold_back(writer, seconds):
    """A device gives nothing for so long, and the recorder puts in silence."""
    writer.pad_to(writer.frames + round(seconds * TARGET_RATE))


def deliver_late(writer, seconds):
    block = np.full(round(seconds * TARGET_RATE), 0.2, dtype=np.float32)
    writer.write(block, TARGET_RATE, end_at=writer.frames)


def test_silence_is_not_passed_over_where_late_sound_can_still_come(conn, recording):
    live = LiveTranscript(make_ctx(conn, FakeLive()))
    store.update_meeting(conn, recording.meeting.id, language="en")
    hold_back(recording.writers["system"], 30)
    live.step()
    deliver_late(recording.writers["system"], 3.5)
    assert recording.done.system_ms == 25_000
    late = read_track(recording.writers["system"].path, 25.0, 5.0)
    assert np.flatnonzero(late)[0] == 1.5 * TARGET_RATE


def test_a_stretch_does_not_end_after_a_silence_where_late_sound_can_still_come(conn, recording):
    transcriber = FakeLive()
    # The cut is where the first part of the late sound begins, or a little after it.
    transcriber.held_back = 0.4
    live = LiveTranscript(make_ctx(conn, transcriber))
    store.update_meeting(conn, recording.meeting.id, language="en")
    recording.add(6)
    hold_back(recording.writers["mic"], 3.5)
    recording.add(0.5)
    assert live.step() is True
    deliver_late(recording.writers["mic"], 3.5)
    assert recording.done.mic_ms == 6_000
    assert read_track(recording.writers["mic"].path, 6.0, 4.0).all()


@pytest.mark.parametrize("newest", [None, [Segment(9600, 10_000, "and", "mic")]])
def test_words_on_the_screen_go_with_a_stretch_that_ends_in_a_silence(conn, recording, newest):
    transcriber = FakeLive()
    lines = [said("we start", 1000)]
    piece = LivePiece(lines, 9.6, transcribed=True, newest=newest, newest_from=9.6, heard=10)
    transcriber.transcribe_next = lambda audio, track, **kwargs: (
        piece if track == "mic" else LivePiece([], 0.0, transcribed=False)
    )
    live = LiveTranscript(make_ctx(conn, transcriber))
    store.update_meeting(conn, recording.meeting.id, language="en")
    # An earlier look took the lines on both sides of the silence for one.
    before = [Segment(5000, 10_000, "we start and", "mic")]
    store.set_live_newest(conn, recording.meeting.id, "mic", before, (0, 10_000), keeps_up=True)
    recording.add(6)
    hold_back(recording.writers["mic"], 3.5)
    recording.add(0.5)
    assert live.step() is True
    assert recording.done.mic_ms == 6_000
    assert recording.newest == [line.text for line in newest or []]


def test_silence_is_not_passed_over_after_other_sound_came_first(conn, recording):
    transcriber = FakeLive()
    # Voice detection finds nobody speaking in what came first.
    transcriber.transcribe_next = lambda audio, track, **kwargs: LivePiece(
        [], max(0.0, len(audio) / TARGET_RATE - 2), transcribed=False
    )
    live = LiveTranscript(make_ctx(conn, transcriber))
    store.update_meeting(conn, recording.meeting.id, language="en")
    recording.add(20)
    hold_back(recording.writers["mic"], 2)
    recording.add(3)
    live.step()
    assert recording.done.mic_ms == 20_000


@pytest.mark.parametrize(
    "parts, held_back",
    [
        ([(3, 0.2), (2, 0.0), (5, 0.2)], 5),  # too long ago for late sound
        ([(6, 0.2), (0.4, 0.0), (3.6, 0.2)], 3.6),  # a pause between words
        ([(6, 0.2), (3.5, 0.0005), (0.5, 0.2)], 0.5),  # a quiet room, which the device did deliver
    ],
)
def test_a_stretch_ends_after_a_silence_where_no_late_sound_can_come(conn, recording, parts, held_back):
    transcriber = FakeLive()
    transcriber.held_back = held_back
    live = LiveTranscript(make_ctx(conn, transcriber))
    store.update_meeting(conn, recording.meeting.id, language="en")
    for seconds, value in parts:
        recording.add(seconds, mic=value)
    assert live.step() is True
    assert recording.done.mic_ms == round((10 - held_back) * 1000)


def test_a_quiet_track_waits_until_it_is_clear_that_it_is_quiet(conn, recording):
    transcriber = FakeLive()
    live = LiveTranscript(make_ctx(conn, transcriber))
    recording.add(60, mic=0.002, system=0.2)
    while live.step():
        pass
    # Read as it was recorded until then, and only for the screen.
    assert {gain for _, gain in transcriber.gains} == {1.0}
    assert {text for _, text in recording.lines} == {"system line"}
    assert recording.done.mic_ms == 0
    recording.add(70, mic=0.002, system=0.2)
    while live.step():
        pass
    assert max(gain for track, gain in transcriber.gains if track == "mic") > 20
    assert recording.done.mic_ms == 130_000


def test_a_pause_in_a_loud_track_is_not_raised(conn, recording):
    transcriber = FakeLive()
    live = LiveTranscript(make_ctx(conn, transcriber))
    recording.add(30, mic=0.2, system=0.2)
    while live.step():
        pass
    recording.add(120, mic=0.002, system=0.2)
    while live.step():
        pass
    assert {gain for _, gain in transcriber.gains} == {1.0}


def test_the_language_waits_for_enough_speech(conn, recording):
    transcriber = FakeLive()
    live = LiveTranscript(make_ctx(conn, transcriber))
    recording.add(12)
    live.step()
    assert transcriber.wanted_speech == [DETECT_SPEECH_S]
    # Not looked at again before there is clearly more to hear.
    recording.add(1)
    live.step()
    assert len(transcriber.wanted_speech) == 1
    assert recording.lines == [] and store.get_meeting(conn, recording.meeting.id).language is None
    recording.add(10)
    assert live.step() is True
    assert recording.lines == [(1000, "mic line")]


def test_a_long_silent_start_is_passed_over(conn, recording):
    transcriber = FakeLive()
    live = LiveTranscript(make_ctx(conn, transcriber))
    recording.add(130, mic=0.0)
    assert live.step() is False
    assert (recording.done.mic_ms, recording.done.system_ms) == (110_000, 110_000)
    assert recording.lines == []


@pytest.mark.parametrize("why", ["setting", "model", "transcriber", "not recording"])
def test_nothing_happens(conn, recording, why):
    transcriber = FakeTranscriber() if why == "transcriber" else FakeLive()
    transcriber.model_present = why != "model"
    live = LiveTranscript(make_ctx(conn, transcriber, live_transcript=why != "setting"))
    recording.add(30)
    if why == "not recording":
        recording.stop()
    assert live.step() is False
    assert recording.done is None and recording.lines == []


def test_a_pc_that_does_not_keep_up_stops_trying(conn, recording):
    clock = FakeClock()
    live = LiveTranscript(make_ctx(conn, FakeLive()), clock)
    recording.add(200)
    assert live.step() is True
    for _ in range(3):
        # Each stretch of 10 s takes a minute.
        clock.t += 60
        recording.add(60)
        live.step()
    assert recording.done.state == "off"
    lines = recording.lines
    assert lines and live.step() is False and recording.lines == lines


def test_catching_up_after_another_job_is_not_too_slow(conn, recording):
    clock = FakeClock()
    live = LiveTranscript(make_ctx(conn, FakeLive()), clock)
    recording.add(600)
    for _ in range(50):
        clock.t += 5
        assert live.step() is True
    assert recording.done.state == "on"


def test_it_ends_after_failing_again_and_again(conn, recording, caplog):
    transcriber = FakeLive()
    live = LiveTranscript(make_ctx(conn, transcriber))
    recording.add(30)
    transcriber.fail = True
    for _ in range(3):
        assert recording.done is None or recording.done.state == "on"
        assert live.step() is False
    assert recording.done.state == "off" and not recording.done.busy


def test_the_model_is_loaded_when_the_recording_starts(conn, recording):
    """Nobody has spoken yet: the first words need not wait for it."""
    transcriber = FakeLive()
    busy = []
    transcriber.load = lambda: busy.append(recording.done.busy)
    live = LiveTranscript(make_ctx(conn, transcriber))
    live.step()
    live.step()
    # Busy, so that a model that ends the worker is not loaded again in this recording.
    assert busy == [True]
    assert not recording.done.busy and transcriber.passes == 0


def test_a_model_that_ended_the_worker_is_not_run_again_in_this_recording(conn, recording):
    recording.add(30)
    store.set_live_busy(conn, recording.meeting.id, True)
    transcriber = FakeLive()
    assert LiveTranscript(make_ctx(conn, transcriber)).step() is False
    assert recording.done.state == "off" and transcriber.pieces == []


def watch(conn, transcriber, clock, **settings):
    return LiveTranscript(make_ctx(conn, transcriber, **settings), clock)


def test_the_newest_words_are_on_the_screen_until_the_line_takes_over(conn, recording):
    clock = FakeClock()
    live = watch(conn, FakeLive(), clock)
    store.update_meeting(conn, recording.meeting.id, language="no")
    before = store.revision(conn)
    recording.add(3)
    assert live.step() is False
    assert recording.newest == ["mic to 3"]
    clock.t += NEWEST_EVERY_S
    recording.add(2)
    live.step()
    # Written again, not added; the transcript, and so everything made from it, does not have them.
    assert recording.newest == ["mic to 5"]
    assert recording.lines == [] and store.revision(conn) == before
    assert not store.has_transcript(conn, recording.meeting.id)
    clock.t += NEWEST_EVERY_S
    recording.add(6)
    assert live.step() is True
    assert recording.lines == [(1000, "mic line")] and recording.newest == []
    assert live.step() is False
    (line,) = store.live_newest(conn, recording.meeting.id)
    assert (line.text, line.start_ms, line.end_ms) == ("mic to 1", 10_500, 11_000)


def test_the_newest_words_are_written_every_two_seconds_while_somebody_speaks(conn, recording):
    clock = FakeClock()
    transcriber = FakeLive()
    live = watch(conn, transcriber, clock)
    store.update_meeting(conn, recording.meeting.id, language="no")
    recording.add(2)
    live.step()
    # The first one tells nothing about this PC yet, as it loads the model too.
    assert (transcriber.passes, live.rest_s()) == (1, 0)
    recording.add(1)
    live.step()
    assert (transcriber.passes, live.rest_s()) == (2, NEWEST_EVERY_S)
    recording.add(1)
    live.step()
    assert transcriber.passes == 2
    clock.t += NEWEST_EVERY_S
    assert live.rest_s() == 0
    live.step()
    assert transcriber.passes == 3
    # Nobody has spoken since: a look, no work for the model, and nothing written to the disk.
    clock.t += NEWEST_EVERY_S
    commits = []
    conn.set_trace_callback(lambda sql: commits.append(sql) if sql.startswith("COMMIT") else None)
    live.step()
    conn.set_trace_callback(None)
    assert (transcriber.passes, live.rest_s(), commits) == (3, LOOK_S, [])


def test_the_first_words_do_not_wait_for_the_language(conn, recording):
    clock = FakeClock()
    transcriber = FakeLive()
    live = watch(conn, transcriber, clock)
    recording.add(3)
    live.step()
    assert recording.newest == ["mic to 3"]
    assert ("mic", 3.0, None) in transcriber.pieces
    # Lines that are finished are kept on the screen, and go into the transcript once it is known.
    clock.t += NEWEST_EVERY_S
    recording.add(9)
    assert live.step() is True
    clock.t += NEWEST_EVERY_S
    assert live.step() is False
    assert recording.newest == ["mic line", "mic to 2"] and recording.lines == []
    clock.t += NEWEST_EVERY_S
    recording.add(10)
    while live.step():
        pass
    assert recording.lines == [(1000, "mic line"), (11_000, "mic line")]
    assert recording.newest == ["mic to 2"]


def test_a_quiet_microphone_is_on_the_screen_at_once_when_nobody_else_is_heard(conn, recording):
    clock = FakeClock()
    transcriber = FakeLive()
    live = watch(conn, transcriber, clock)
    store.update_meeting(conn, recording.meeting.id, language="no")
    recording.add(4, mic=0.002)
    live.step()
    assert recording.newest == ["mic to 4"]
    assert dict(transcriber.gains)["mic"] == pytest.approx(25, abs=0.5)
    recording.add(4, mic=0.002, system=0.2)
    clock.t += NEWEST_EVERY_S
    live.step()
    # Now it may be the others that it hears.
    assert ("mic", 1.0) in transcriber.gains and recording.lines == []


def test_a_sound_from_the_pc_does_not_hold_a_quiet_microphone_back_for_long(conn, recording):
    clock = FakeClock()
    transcriber = FakeLive()
    live = watch(conn, transcriber, clock)
    store.update_meeting(conn, recording.meeting.id, language="no")
    # Such as the chime of a call that starts.
    recording.add(3, mic=0.002, system=0.2)
    live.step()
    recording.add(8, mic=0.002)
    clock.t += NEWEST_EVERY_S
    while live.step():
        pass
    assert dict(reversed(transcriber.gains))["mic"] == 1.0
    recording.add(3, mic=0.002)
    clock.t += NEWEST_EVERY_S
    live.step()
    assert dict(transcriber.gains)["mic"] == pytest.approx(25, abs=0.5)


def test_a_pc_too_slow_for_the_newest_words_leaves_them_for_a_while(conn, recording):
    clock = FakeClock()
    transcriber = FakeLive()
    transcriber.on_pass = lambda: setattr(clock, "t", clock.t + 5)
    live = watch(conn, transcriber, clock)
    store.update_meeting(conn, recording.meeting.id, language="no")
    for rest_s in (0, 10):
        recording.add(2)
        live.step()
        assert recording.done.keeps_up is True and live.rest_s() == rest_s
        clock.t += rest_s
    recording.add(2)
    live.step()
    assert recording.done.keeps_up is False and live.rest_s() == PAUSE_S
    # The finished lines come as before, and do not end the pause.
    recording.add(10)
    assert live.step() is True and recording.lines == [(1000, "mic line")]
    assert transcriber.passes == 4 and live.rest_s() == PAUSE_S - 5
    assert live.step() is False and transcriber.passes == 4
    transcriber.on_pass = lambda: None
    clock.t += PAUSE_S
    live.step()
    assert transcriber.passes == 5 and recording.done.keeps_up is True


def slow_pc(conn, recording, *, mic):
    """A PC that has just begun a pause, with 6 seconds recorded."""
    clock = FakeClock()
    transcriber = FakeLive()
    transcriber.on_pass = lambda: setattr(clock, "t", clock.t + 5)
    live = watch(conn, transcriber, clock)
    for _ in range(3):
        recording.add(2, mic=mic)
        live.step()
        clock.t += min(live.rest_s(), 10)
    assert recording.done.keeps_up is False and live.rest_s() == PAUSE_S - 10
    return live, transcriber


def test_a_slow_pc_shows_what_a_quiet_microphone_heard_one_stretch_at_a_time(conn, recording):
    store.update_meeting(conn, recording.meeting.id, language="no")
    live, transcriber = slow_pc(conn, recording, mic=0.002)
    # A stretch does not wait for the end of the pause, and does not end it.
    recording.add(4, mic=0.002)
    assert live.step() is True
    assert recording.newest == ["mic line"] and recording.lines == []
    assert live.step() is False and transcriber.passes == 4
    assert recording.done.keeps_up is False and live.rest_s() == PAUSE_S - 15


def test_a_slow_pc_shows_a_stretch_before_the_language_is_known(conn, recording):
    live, _ = slow_pc(conn, recording, mic=0.2)
    recording.add(4)
    assert live.step() is True
    assert recording.newest == ["mic line"] and recording.lines == []


def test_a_stretch_in_a_pause_leaves_the_words_after_it_on_the_screen(conn, recording):
    store.update_meeting(conn, recording.meeting.id, language="no")
    live, transcriber = slow_pc(conn, recording, mic=0.002)
    # The last words the model wrote before the pause, in a line that it leaves for the next stretch.
    last = [Segment(7000, 9500, "said last", "mic")]
    store.set_live_newest(conn, recording.meeting.id, "mic", last, (0, 9500), keeps_up=False)
    transcriber.held_back = 4
    recording.add(4, mic=0.002)
    assert live.step() is True
    assert recording.newest == ["mic line", "said last"]


def test_lines_for_the_transcript_come_before_those_of_a_quiet_microphone(conn, recording):
    live = watch(conn, FakeLive(), FakeClock())
    store.update_meeting(conn, recording.meeting.id, language="no")
    recording.add(11, mic=0.002, system=0.2)
    assert live.step() is True
    assert recording.lines == [(1000, "system line")] and recording.newest == []
    while live.step():
        pass
    assert recording.lines == [(1000, "system line")] and "mic line" in recording.newest


def test_the_pause_gets_longer_while_the_pc_stays_slow():
    pace = NewestPace()
    pace.look(0.0)
    pace.passed(0.1)
    now, waits = 0.1, []
    for _ in range(4):
        assert pace.look(now) and not pace.look(now)
        pace.passed(5.0)
        waits.append(pace.due_at - now - 5)
        now = pace.due_at
    assert waits == pytest.approx([10, PAUSE_S, 2 * PAUSE_S, 4 * PAUSE_S])
    # Two tracks in one look are one pause.
    pace.look(now)
    pace.passed(5.0)
    pace.passed(5.0)
    assert pace.due_at - now - 10 == pytest.approx(8 * PAUSE_S)


def test_the_model_rests_two_thirds_of_the_time():
    pace = NewestPace()
    pace.look(0.0)
    pace.passed(9.0)
    # That one had to load the model as well: the next can come at once.
    assert (pace.due_at, pace.keeps_up) == (9.0, True)
    pace.look(100.0)
    pace.passed(0.5)
    assert pace.due_at == 102.0
    # The other track, in the same look.
    pace.passed(1.0)
    assert pace.due_at == 104.5


def test_taking_the_call_out_of_the_microphone_leaves_the_pc_time_for_other_work():
    pace = NewestPace()
    for now, took, due in ((100, 0.0, LOOK_S), (200, 0.2, 1.6), (300, 0.5, NEWEST_EVERY_S), (400, 1.0, 3.0)):
        pace.look(now)
        pace.cleaned(took)
        assert pace.due_at == pytest.approx(now + due)
    # It counts with the time of the model.
    pace.look(500)
    pace.passed(0.1)
    pace.look(600)
    pace.cleaned(0.5)
    pace.passed(0.5)
    assert pace.due_at == 603


def test_how_late_the_call_is_heard_is_remembered_within_one_recording(conn, tmp_path, monkeypatch):
    known = []

    def read(paths, track, start_s, delay):
        known.append(delay)
        return np.full(30 * TARGET_RATE, 0.2, dtype=np.float32), 640

    monkeypatch.setattr("meetingnotes.live.read_own", read)
    live = LiveTranscript(make_ctx(conn, FakeLive()))
    for name in ("one", "two"):
        known.clear()
        made = Recording(conn, tmp_path / name)
        made.add(40)
        live.step()
        made.stop()
        assert known[0] is None and set(known[1:]) == {640}


def test_a_recording_with_the_id_of_a_deleted_one_starts_afresh(conn, tmp_path, monkeypatch):
    times = iter(["2026-01-05T10:00:00+00:00", "2026-01-05T10:05:00+00:00"])
    clock = FakeClock()
    live = watch(conn, FakeLive(), clock)
    made = []
    for name in ("one", "two"):
        with monkeypatch.context() as patch:
            now = next(times)
            patch.setattr(store, "now_iso", lambda now=now: now)
            recording = Recording(conn, tmp_path / name)
        made.append(recording.meeting.id)
        # The deleted one was longer, and its newest words were written further on than the new one is.
        recording.add(9 if name == "one" else 3)
        clock.t += 60
        live.step()
        assert recording.newest == [f"mic to {9 if name == 'one' else 3}"]
        recording.stop()
        store.delete_meeting(conn, recording.meeting.id)
    assert made[0] == made[1]


@pytest.mark.parametrize("end", ["stop", "give up", "delete"])
def test_the_newest_words_go_when_the_recording_ends(conn, recording, end):
    live = watch(conn, FakeLive(), FakeClock())
    recording.add(3)
    live.step()
    meeting_id = recording.meeting.id
    assert recording.newest
    if end == "stop":
        recording.stop()
        # A pass that was under way when the recording was stopped.
        store.set_live_newest(
            conn, meeting_id, "mic", [Segment(0, 900, "late", "mic")], (0, 900), keeps_up=True
        )
    elif end == "delete":
        store.delete_meeting(conn, meeting_id)
    else:
        store.end_live_transcript(conn, meeting_id)
    assert conn.execute("SELECT COUNT(*) FROM live_newest").fetchone()[0] == 0


def make_runner(ctx):
    return jobqueue.JobRunner(ctx, set_low_priority=lambda low: None)


def said(text, start_ms, track="mic"):
    """A line of which each word takes 300 ms."""
    starts = [start_ms / 1000 + 0.3 * i for i in range(len(text.split()))]
    words = [(f" {word}", start, start + 0.3) for word, start in zip(text.split(), starts, strict=True)]
    return Segment(start_ms, start_ms + 300 * len(words), text, track, words=packed(words, text, start_ms))


class EarlyLive(FakeLive):
    """What the microphone hears from 8 s on: "we start on Friday" and "then we rest". The first stretch is
    said to end 600 ms too early, so its last two words are in the next one too."""

    cut = False

    def transcribe_next(self, audio, track, **kwargs):
        piece = super().transcribe_next(audio, track, **kwargs)
        first = not self.cut
        if piece.transcribed:
            self.cut = True
            text, start_ms = ("we start on Friday", 8000) if first else ("On Friday then we rest", 0)
            return replace(piece, segments=[said(text, start_ms)], seconds=8.6 if first else 10.0)
        if piece.newest and not first:
            return replace(piece, newest=[said("On Friday then", 0)])
        return piece

    def transcribe(self, audio_path, track, *, start_s=0.0, **kwargs):
        done = super().transcribe(audio_path, track, start_s=start_s, **kwargs)
        return replace(done, segments=[said("On Friday then we rest", round(start_s * 1000), track)])


def test_words_at_the_cut_that_were_heard_twice_stand_there_once(conn, recording):
    clock = FakeClock()
    live = watch(conn, EarlyLive(), clock)
    store.update_meeting(conn, recording.meeting.id, language="en")
    recording.add(12)
    assert live.step() is True
    # The line before it is the last one of the same track.
    other = said("we start on Monday", 8900, "system")
    store.add_live_segments(conn, recording.meeting.id, "system", [other], 12_000)
    live.step()
    assert recording.newest == ["then"]
    recording.add(8)
    clock.t += NEWEST_EVERY_S
    assert live.step() is True
    assert recording.lines == [
        (8000, "we start on Friday"),
        (8900, "we start on Monday"),
        (9200, "then we rest"),
    ]


def test_nor_twice_where_the_transcribe_step_goes_on(conn, recording):
    transcriber = EarlyLive(language="en")
    recording.add(12)
    live = watch(conn, transcriber, FakeClock())
    store.update_meeting(conn, recording.meeting.id, language="en", label_speakers=False)
    live.step()
    recording.stop()
    make_runner(make_ctx(conn, transcriber)).run_next()
    mic = [s.text for s in store.get_segments(conn, recording.meeting.id, track="mic")]
    assert mic == ["we start on Friday", "then we rest"]


def test_the_transcribe_step_goes_on_where_the_recording_ended(conn, recording):
    transcriber = FakeLive()
    live = LiveTranscript(make_ctx(conn, transcriber))
    recording.add(24)
    while live.step():
        pass
    # A run that was cut off after writing its lines: they are not written twice.
    store.replace_segments(
        conn,
        recording.meeting.id,
        [
            *store.get_segments(conn, recording.meeting.id, track="mic"),
            Segment(20_000, 20_500, "after", "mic"),
        ],
        track="mic",
    )
    recording.stop()
    make_runner(make_ctx(conn, transcriber)).run_next()
    assert transcriber.starts["mic"] == 20.0 and transcriber.detect_calls == []
    assert [line for line in recording.lines if line[1] != "after" or line[0] == 20_000] == [
        (1000, "mic line"), (11_000, "mic line"), (20_000, "after"),
    ]
    assert {s.speaker for s in store.get_segments(conn, recording.meeting.id)} == {"me", "others"}
    assert store.get_meeting(conn, recording.meeting.id).status == "done"
    assert recording.done is None


@pytest.mark.parametrize("seems", ["begin in a silence", "go on in it"])
def test_a_line_that_seems_to_be_in_a_silence_is_still_there_afterwards(conn, recording, seems):
    transcriber = FakeLive(language="en")
    lines, before = [said("we start", 1000), said("yes", 6000)], []
    if seems == "go on in it":
        # The first word was heard twice and goes. What is left begins in the silence.
        lines, before = [said("start yes", 5800)], [said("we start", 5500)]
    transcriber.transcribe_next = lambda audio, track, **kwargs: LivePiece(lines, 9.6, transcribed=True)
    live = LiveTranscript(make_ctx(conn, transcriber))
    store.update_meeting(conn, recording.meeting.id, language="en")
    store.add_live_segments(conn, recording.meeting.id, "mic", before, 0)
    recording.add(6)
    hold_back(recording.writers["mic"], 3.5)
    recording.add(0.5)
    assert live.step() is True
    recording.stop()
    make_runner(make_ctx(conn, transcriber)).run_next()
    mic = [s.text for s in store.get_segments(conn, recording.meeting.id, track="mic")]
    assert mic == ["we start", "yes", "after"]


def test_a_transcriber_that_cannot_go_on_does_the_whole_recording(conn, recording):
    recording.add(10)
    store.add_live_segments(conn, recording.meeting.id, "mic", [Segment(0, 1, "old", "mic")], 5000)
    recording.stop()
    make_runner(make_ctx(conn, FakeTranscriber({"mic": [Segment(0, 1, "new", "mic")]}))).run_next()
    assert recording.lines == [(0, "new")]


def test_starting_again_after_a_stop_is_from_the_beginning(conn, recording):
    recording.add(10)
    store.add_live_segments(conn, recording.meeting.id, "mic", [Segment(0, 1, "old", "mic")], 5000)
    recording.stop()
    jobqueue.stop_transcription(conn, recording.meeting.id)
    assert recording.done is not None
    jobqueue.retry(conn, recording.meeting.id)
    transcriber = FakeLive()
    make_runner(make_ctx(conn, transcriber)).run_next()
    assert transcriber.starts == {"mic": 0.0, "system": 0.0}
    assert "old" not in [text for _, text in recording.lines]


def test_the_worker_follows_a_recording_between_jobs(conn, recording):
    recording.add(25)
    priorities = []
    ctx = make_ctx(conn, FakeLive())
    runner = jobqueue.JobRunner(ctx, set_low_priority=priorities.append)

    class Stop:
        looks = 0

        def is_set(self):
            self.looks += 1
            return self.looks > 4

        def wait(self, _seconds):
            return False

    runner.run_forever(Stop())
    assert len(recording.lines) == 2
    assert priorities == [True]


def test_the_worker_looks_more_often_while_it_follows_a_recording(conn, recording):
    recording.add(3)
    runner = make_runner(make_ctx(conn, FakeLive()))
    waits = []

    class Stop:
        def is_set(self):
            return len(waits) == 2

        def wait(self, seconds):
            waits.append(seconds)
            if len(waits) == 1:
                recording.stop()
                conn.execute("DELETE FROM jobs")

    runner.run_forever(Stop())
    assert waits[0] <= NEWEST_EVERY_S and waits[1] == 5.0


def test_the_worker_waits_after_an_error_while_recording(conn, recording, monkeypatch):
    recording.add(3)
    runner = make_runner(make_ctx(conn, FakeLive()))
    waits = []

    class Stop:
        def is_set(self):
            return len(waits) == 3

        def wait(self, seconds):
            waits.append(seconds)
            monkeypatch.setattr(runner, "run_next", full)

    def full():
        raise sqlite3.OperationalError("database or disk is full")

    runner.run_forever(Stop())
    assert waits[1:] == [5.0, 5.0]


def test_lines_of_a_deleted_meeting_are_dropped(conn, recording):
    meeting_id = recording.meeting.id
    store.set_live_busy(conn, meeting_id, True)
    store.delete_meeting(conn, meeting_id)
    store.set_live_busy(conn, meeting_id, False)
    assert store.live_transcript(conn, meeting_id) is None


def test_the_api_says_how_the_live_transcript_comes_along(tmp_path, monkeypatch):
    transcriber = FakeLive()
    deps = make_deps(tmp_path, monkeypatch, transcriber=transcriber)

    def state():
        return client.get("/recording/status").json()["live_transcript"]

    app = api.create_app(deps, "test-token-0123456789", run_jobs=False)
    with TestClient(app, headers={"Authorization": "Bearer test-token-0123456789"}) as client:
        assert state() == "off"
        meeting_id = client.post("/recording/start").json()["meeting_id"]
        assert state() == "starting"
        transcriber.model_present = False
        assert state() == "off"
        transcriber.model_present = True
        conn = deps.connect()
        word = Segment(0, 400, "hel", "system")
        store.set_live_newest(conn, meeting_id, "system", [word], (0, 400), keeps_up=False)
        snapshot = client.get("/events/state").json()
        assert snapshot["recording"]["live_transcript"] == "on"
        assert snapshot["recording"]["live_newest"] == [
            {"start_ms": 0, "end_ms": 400, "text": "hel", "track": "system", "speaker": "others"}
        ]
        assert snapshot["recording"]["live_keeps_up"] is False
        transcript = client.get(f"/meetings/{meeting_id}/transcript").json()
        assert (transcript["segments"], transcript["text"]) == ([], "")
        assert transcript["revision"] == snapshot["revision"]
        store.add_live_segments(conn, meeting_id, "system", [Segment(0, 900, "hello", "system")], 1000)
        assert state() == "on"
        transcript = client.get(f"/meetings/{meeting_id}/transcript").json()
        assert [(s["speaker"], s["text"]) for s in transcript["segments"]] == [("others", "hello")]
        assert client.get("/recording/status").json()["live_newest"] == []
        assert client.patch("/settings", json={"live_transcript": False}).json()["live_transcript"] is False
        assert state() == "off"
        store.end_live_transcript(conn, meeting_id)
        assert state() == "ended"
        conn.close()
        client.post("/recording/stop")


def follow(live, clock, recording, seconds, **sound):
    """The recording goes on for this long, on a PC that is fast enough for the newest words."""
    for _ in range(seconds // 5):
        recording.add(5, **sound)
        clock.t += 5
        while live.step():
            pass


def test_a_language_found_wrong_from_the_first_words_is_put_right_while_recording(conn, recording):
    clock, transcriber = FakeClock(), FakeLive(language="sv")
    live = watch(conn, transcriber, clock)
    follow(live, clock, recording, 25)
    heard = [current for _, _, current in transcriber.asked]
    assert heard == [None] * len(heard) and store.get_meeting(conn, recording.meeting.id).language == "sv"
    listened = transcriber.asked[-1][0]
    lines = recording.lines
    # Heard again when the recording is twice as long, over all of it, and the lines are written once more.
    transcriber.language = "no"
    transcriber.pieces.clear()
    follow(live, clock, recording, 30)
    assert transcriber.asked[len(heard) :] == [(2 * listened, [], "sv")]
    # Time is short while recording.
    assert set(transcriber.slow_pass_s) == {SLOW_PASS_S}
    assert store.get_meeting(conn, recording.meeting.id).language == "no"
    assert max(seconds for _, seconds, language in transcriber.pieces if language == "no") >= 2 * listened
    starts = [start for start, _ in recording.lines]
    assert starts[: len(lines)] == [start for start, _ in lines] and len(starts) == len(set(starts))

def test_the_language_is_heard_again_only_until_it_is_sure(conn, recording):
    clock, transcriber = FakeClock(), FakeLive()
    live = watch(conn, transcriber, clock)
    follow(live, clock, recording, 900)
    again = [heard for heard, _, current in transcriber.asked if current]
    # Twice as much each time, in pieces of a minute when it is long.
    assert again == [30.0, 60.0, 120.0, 60.0, 60.0]
    assert len(recording.lines) == len(set(recording.lines))

def test_a_language_found_late_is_heard_again(conn, recording):
    clock, transcriber = FakeClock(), FakeLive(language="sv")
    live = watch(conn, transcriber, clock)
    # The worker was busy with the meeting before. Only the first two minutes are listened to at first.
    recording.add(400)
    live.step()
    assert transcriber.asked == [(120.0, [], None)]
    transcriber.language = "no"
    follow(live, clock, recording, 20)
    assert store.get_meeting(conn, recording.meeting.id).language == "no"

def test_a_silent_start_does_not_count_as_heard(conn, recording):
    clock, transcriber = FakeClock(), FakeLive()
    live = watch(conn, transcriber, clock)
    follow(live, clock, recording, 400, mic=0.0)
    follow(live, clock, recording, 300)
    first = max(heard for heard, _, current in transcriber.asked if not current)
    again = [heard for heard, _, current in transcriber.asked if current]
    # Twice as much as at first, and once more later: only what was listened to counts.
    assert again == [2 * first, 60.0]

def test_a_slow_pc_does_not_hear_the_language_again_while_recording(conn, recording):
    clock = FakeClock()
    transcriber = FakeLive(language="sv")

    def slow():
        clock.t += 17
        recording.add(17)

    transcriber.on_pass = transcriber.on_language = slow
    live = watch(conn, transcriber, clock)
    recording.add(3)
    while clock.t < 400:
        if not live.step():
            clock.t += 1
            recording.add(1)
    assert [current for _, _, current in transcriber.asked] == [None]


def test_the_finished_transcript_is_in_the_language_of_the_whole_recording(conn, recording):
    transcriber = FakeLive(language="sv")
    ctx = make_ctx(conn, transcriber)
    live = LiveTranscript(ctx)
    recording.add(40)
    while live.step():
        pass
    recording.add(600)
    recording.stop()
    transcriber.language = "no"
    pipeline.transcribe(ctx, recording.meeting.id, lambda p: None)
    # Three pieces of both tracks, not all of it, and as if there were no language yet.
    assert transcriber.asked[-1] == (60.0, [], None) and transcriber.slow_pass_s[-1] is None
    assert store.get_meeting(conn, recording.meeting.id).language == "no"
    # All of it again, also what was written while recording.
    assert transcriber.starts == {"mic": 0.0, "system": 0.0}
    assert {text for _, text in recording.lines} == {"after"}
    assert {call["language"] for call in transcriber.calls} == {"no"}


@pytest.mark.parametrize("why", ["stopped while the language was heard", "failed in the new language"])
def test_the_lines_from_while_recording_stay_until_the_new_ones_are_there(conn, recording, why):
    transcriber = FakeLive(language="sv")
    ctx = make_ctx(conn, transcriber)
    live = LiveTranscript(ctx)
    recording.add(40)
    while live.step():
        pass
    lines = recording.lines
    job = recording.stop()
    transcriber.language = "no"
    if why.startswith("stopped"):
        transcriber.on_language = lambda: jobqueue.stop_transcription(conn, recording.meeting.id)
    else:
        transcriber.hook = lambda track: 1 / 0
    runner = jobqueue.JobRunner(ctx)
    for _ in range(jobqueue.MAX_ATTEMPTS):
        runner.run_next()
    assert store.get_job(conn, job.id).state == "failed"
    assert lines and recording.lines == lines
    stopped = why.startswith("stopped")
    assert store.get_meeting(conn, recording.meeting.id).language == ("sv" if stopped else "no")
    # Started again, all of it is written in the right language.
    transcriber.on_language, transcriber.hook = lambda: None, None
    jobqueue.retry(conn, recording.meeting.id)
    runner.run_next()
    assert store.get_meeting(conn, recording.meeting.id).language == "no"
    assert transcriber.starts == {"mic": 0.0, "system": 0.0}
    assert {text for _, text in recording.lines} == {"after"}


def test_the_finished_transcript_goes_on_after_the_live_one_when_the_language_was_right(conn, recording):
    transcriber = FakeLive()
    ctx = make_ctx(conn, transcriber)
    live = LiveTranscript(ctx)
    recording.add(40)
    while live.step():
        pass
    before = recording.lines
    recording.stop()
    pipeline.transcribe(ctx, recording.meeting.id, lambda p: None)
    assert transcriber.starts["mic"] == 40.0
    assert recording.lines[: len(before)] == before


def test_the_languages_of_earlier_meetings_help_to_find_this_one(conn, recording):
    for language in ("no", "no", "en", "no", "en"):
        done = store.create_meeting(conn, title="Earlier", space="work", engine="ollama")
        store.update_meeting(conn, done.id, language=language, status="done")
        store.replace_segments(conn, done.id, [Segment(0, 900, "Hello", "mic")])
    transcriber = FakeLive()
    live = LiveTranscript(make_ctx(conn, transcriber))
    recording.add(25)
    live.step()
    assert transcriber.asked[0][1:] == (["no", "en"], None)
