from __future__ import annotations

import json
import struct

import pytest

from voiceblocks.recognition import CommandMatcher, RecognitionEngine


DEFINITIONS = {"voiceCommands": [
    {"triggers": ["трава", "земля"], "blocks": ["minecraft:dirt"]},
    {"triggers": ["камень"], "blocks": ["minecraft:stone"]},
    {"triggers": ["красный камень"], "blocks": ["minecraft:redstone_block"]},
]}


class FakeRecognizer:
    instances = []

    def __init__(self, model, rate):
        self.rate = rate
        self.inputs = []
        self.text = "камень"
        self.instances.append(self)

    def AcceptWaveform(self, audio):
        self.inputs.append(audio)
        return False

    def PartialResult(self):
        return json.dumps({"partial": self.text})

    def FinalResult(self):
        return json.dumps({"text": self.text})

    def Reset(self):
        pass


def make_engine(realtime=False):
    now = [10.0]
    results = []
    engine = RecognitionEngine(object(), CommandMatcher(DEFINITIONS, {"realtime": realtime}),
                               results.append,
                               recognizer_factory=FakeRecognizer, clock=lambda: now[0])
    return engine, now, results


def pcm(frames=960):
    return struct.pack("<hh", 1000, -500) * frames


def take(engine):
    engine._process(engine.packets.get_nowait())


def test_matches_complete_words_longest_first():
    matcher = CommandMatcher(DEFINITIONS)
    assert matcher.match("убери КРАСНЫЙ камень!") == "красный камень"
    assert matcher.match("земля") == "трава"
    assert matcher.match("каменщик") is None
    assert matcher.match("травами") == "трава"
    assert matcher.match("привет всем") is None


def test_no_audio_without_opt_in():
    engine, _, results = make_engine()
    engine.feed(1, pcm())
    assert engine.packets.empty()
    assert not engine.speakers
    assert not results


def test_separate_recognizers_and_resampling():
    engine, now, results = make_engine()
    for uid in (1, 2):
        engine.opt_in(uid)
        engine.feed(uid, pcm())
        take(engine)
    a, b = engine.speakers[1], engine.speakers[2]
    assert a.recognizer is not b.recognizer
    assert a.recognizer.rate == 16000
    assert len(a.recognizer.inputs[0]) == 640
    a.recognizer.text = "трава"
    now[0] += 0.9
    engine._flush_silence()
    assert [(r.user_id, r.canonical) for r in results] == [(1, "трава"), (2, "камень")]


def test_quiet_speaker_preserves_dynamics_and_personal_counts():
    engine, now, results = make_engine()
    for uid in (1, 2):
        engine.opt_in(uid)
        assert engine.speaker_status(uid) == (0, 0, 0, 0)
    for level in (150, 40, 1000, 32000):
        for uid, sample in ((1, level), (2, 20000)):
            engine.feed(uid, struct.pack("<hh", sample, sample) * 960)
            take(engine)
            audio = engine.speakers[uid].recognizer.inputs[-1]
            assert struct.unpack_from("<h", audio)[0] == sample
    engine.speakers[2].recognizer.text = ""
    now[0] += 0.35
    engine._flush_silence()
    assert not results
    now[0] += 0.15
    engine._flush_silence()
    assert engine.speaker_status(1) == (4, 1, 1, 1)
    assert engine.speaker_status(2) == (4, 1, 0, 0)
    engine.opt_out(1)
    assert engine.speaker_status(1) is None

def test_decoder_backlog_does_not_split_continuous_speech():
    engine, now, results = make_engine()
    engine.opt_in(1)
    engine.feed(1, pcm())
    take(engine)
    now[0] += 0.5
    engine._flush_silence(now[0] - 0.48)
    assert not results
    engine._flush_silence()
    assert len(results) == 1


def test_revocation_drops_queued_audio_even_after_new_opt_in():
    engine, _, results = make_engine()
    engine.opt_in(1)
    engine.feed(1, pcm())
    engine.opt_out(1)
    engine.opt_in(1)
    take(engine)
    assert not engine.speakers
    assert not results


def test_expired_consent_drops_queued_audio():
    engine, now, results = make_engine()
    engine.opt_in(1)
    engine.feed(1, pcm())
    now[0] += 601
    take(engine)
    assert engine.status()["opted_in"] == 0
    assert not results


def test_stale_audio_is_dropped():
    engine, now, _ = make_engine()
    engine.opt_in(1)
    engine.feed(1, pcm())
    now[0] += 3
    take(engine)
    assert engine.status()["packets"] == 0


def test_repeated_real_mentions_not_suppressed_and_silence_flush_once():
    engine, now, results = make_engine()
    engine.opt_in(1)
    for _ in range(3):
        engine.feed(1, pcm())
        take(engine)
        now[0] += 0.5
        engine._flush_silence()
        engine._flush_silence()
    assert len(results) == 3
    assert len({r.event_id for r in results}) == 3


def test_all_mentions_in_one_segment_have_unique_events():
    engine, now, results = make_engine()
    engine.opt_in(1)
    engine.feed(1, pcm())
    take(engine)
    engine.speakers[1].recognizer.text = "земля камней камень"
    now[0] += 0.9
    engine._flush_silence()
    assert [r.canonical for r in results] == ["трава", "камень", "камень"]
    assert len({r.event_id for r in results}) == 3


def send_packets(engine, count, uid=1):
    for _ in range(count):
        engine.feed(uid, pcm())
        take(engine)


def test_realtime_requires_two_consecutive_readings_per_speaker():
    engine, now, results = make_engine(realtime=True)
    for uid in (1, 2):
        engine.opt_in(uid)
        send_packets(engine, 5, uid)
    speaker = engine.speakers[1]
    speaker.recognizer.text = ""
    send_packets(engine, 5)
    speaker.recognizer.text = "камень"
    send_packets(engine, 9)
    assert not results
    send_packets(engine, 1)
    assert [(e.user_id, e.canonical) for e in results] == [(1, "камень")]
    assert engine.speaker_status(1) == (20, 0, 0, 1)
    send_packets(engine, 5, 2)
    assert [e.user_id for e in results] == [1, 2]
    now[0] += 0.5
    engine._flush_silence()
    assert len(results) == 2


def test_realtime_counts_repeats_across_revisions_and_finals():
    engine, now, results = make_engine(realtime=True)
    engine.opt_in(1)
    send_packets(engine, 10)
    rec = engine.speakers[1].recognizer
    rec.text = "вот камень камень"
    send_packets(engine, 15)
    assert [e.canonical for e in results] == ["камень", "камень"]
    rec.text = "это камни камень трава"
    now[0] += 0.5
    engine._flush_silence()
    assert [e.canonical for e in results] == ["камень", "камень", "трава"]
    rec.text = "камень"
    send_packets(engine, 10)
    assert [e.canonical for e in results][-1] == "камень"
    assert len({e.event_id for e in results}) == 4


def test_realtime_disabled_waits_for_final():
    engine, now, results = make_engine()
    engine.opt_in(1)
    send_packets(engine, 20)
    assert not results
    now[0] += 0.5
    engine._flush_silence()
    assert [e.canonical for e in results] == ["камень"]


def test_queue_is_bounded_and_stop_discards_audio():
    engine, _, _ = make_engine()
    engine.opt_in(1)
    for _ in range(501):
        engine.feed(1, pcm())
    assert engine.packets.qsize() == 500
    assert engine.dropped == 1
    engine.close()
    assert engine.packets.empty()
    engine.feed(1, pcm())
    assert engine.packets.empty()


def test_limit_and_invalid_pcm():
    engine, _, _ = make_engine()
    engine.max_speakers = 1
    engine.opt_in(1)
    with pytest.raises(ValueError):
        engine.opt_in(2)
    engine.feed(1, b"123")
    take(engine)
    assert engine.decode_errors == 1
