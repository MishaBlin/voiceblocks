"""Per-speaker, opt-in streaming recognition. No audio files or transcript logs."""
from __future__ import annotations

import audioop
import json
import logging
import queue
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable

from voiceblocks.matching import CommandMatcher, Match

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class CommandEvent:
    event_id: str
    user_id: int
    generation: int
    group_id: str
    canonical: str
    match_type: str
    created_at: float


@dataclass
class Speaker:
    recognizer: object
    rate_state: object = None
    packets: int = 0
    nonempty: int = 0
    matches: int = 0
    last_audio: float = 0.0
    utterance_started: float = 0.0
    pending: bool = False
    utterance: int = 0
    partial_samples: int = 0
    previous: dict[tuple[str, int], Match] = field(default_factory=dict)
    emitted: set[tuple[str, int]] = field(default_factory=set)


class RecognitionEngine:
    """One shared model, separate decoder/resampler state for every opt-in speaker.

    The sink callback never runs recognition. A bounded queue transfers PCM to a
    worker; consent is checked both before enqueue and immediately before decode.
    Revoking consent invalidates already queued packets using a generation token.
    """

    def __init__(self, model, matcher: CommandMatcher, on_command: Callable,
                 *, recognizer_factory=None, clock=time.monotonic,
                 consent_seconds=600, max_speakers=12):
        self.model = model
        self.matcher = matcher
        self.realtime = matcher.settings.get("realtime") is True
        self.on_command = on_command
        self.clock = clock
        self.consent_seconds = consent_seconds
        self.max_speakers = max_speakers
        if recognizer_factory is None:
            from vosk import KaldiRecognizer
            recognizer_factory = KaldiRecognizer
        self.factory = recognizer_factory
        self.lock = threading.RLock()
        self.consents: dict[int, tuple[float, int]] = {}
        self.generation = 0
        self.session_id = uuid.uuid4().hex
        self.fragments = 0
        self.speakers: dict[int, Speaker] = {}
        self.packets: queue.Queue = queue.Queue(maxsize=500)
        self.stopping = threading.Event()
        self.thread: threading.Thread | None = None
        self.received = 0
        self.dropped = 0
        self.matches = 0
        self.decode_errors = 0

    def start(self):
        self.thread = threading.Thread(target=self._run, name="vosk-worker", daemon=True)
        self.thread.start()

    def opt_in(self, user_id: int):
        with self.lock:
            self._expire()
            if user_id not in self.consents and len(self.consents) >= self.max_speakers:
                raise ValueError(f"Одновременно поддерживается до {self.max_speakers} участников.")
            self.generation += 1
            self.consents[user_id] = (self.clock() + self.consent_seconds, self.generation)
            self.speakers.pop(user_id, None)

    def opt_out(self, user_id: int):
        with self.lock:
            self.consents.pop(user_id, None)
            self.speakers.pop(user_id, None)

    def _expire(self):
        now = self.clock()
        for user_id, (expires, _) in list(self.consents.items()):
            if now >= expires:
                self.consents.pop(user_id, None)
                self.speakers.pop(user_id, None)

    def feed(self, user_id: int, pcm: bytes):
        if self.stopping.is_set() or not pcm:
            return
        with self.lock:
            consent = self.consents.get(user_id)
            if not consent or self.clock() >= consent[0]:
                return
            generation = consent[1]
        try:
            self.packets.put_nowait((user_id, generation, self.clock(), bytes(pcm)))
        except queue.Full:
            self.dropped += 1

    def _result(self, user_id: int, speaker: Speaker, raw: str, *, partial=False):
        text = json.loads(raw).get("partial" if partial else "text", "")
        matches = self.matcher.match_all(text, partial=partial) if text else ()
        with self.lock:
            if self.speakers.get(user_id) is not speaker:
                return
            expires, generation = self.consents[user_id]
            if self.clock() >= expires:
                return
            utterance = speaker.utterance + 1
            if not partial:
                speaker.utterance = utterance
                self.fragments += 1
                if text.strip():
                    speaker.nonempty += 1

        # Vosk may revise earlier words, moving character offsets. Count each
        # group independently so a repeated noun is a new mention, not a replay.
        counts = {}
        current = {}
        for match in matches:
            group = match.group_id
            counts[group] = counts.get(group, 0) + 1
            key = (group, counts[group])
            if key in speaker.emitted:
                continue
            if partial:
                if speaker.previous.get(key) != match:
                    current[key] = match
                    continue
                speaker.emitted.add(key)
            self.matches += 1
            speaker.matches += 1
            event = CommandEvent(
                f"{self.session_id}:{user_id}:{generation}:{utterance}:{counts[group]}:{group}",
                user_id, generation, group, match.canonical, match.match_type, self.clock())
            self.on_command(event)
        speaker.previous = current
        if not partial:
            speaker.emitted.clear()
            speaker.partial_samples = 0

    def _process(self, packet):
        user_id, generation, captured, pcm = packet
        with self.lock:
            self._expire()
            consent = self.consents.get(user_id)
            if not consent or generation != consent[1]:
                return
            if self.clock() - captured > 2.0:
                self.dropped += 1
                return
            if len(pcm) % 4:
                self.decode_errors += 1
                return
            self.received += 1
            speaker = self.speakers.get(user_id)
            if speaker is None:
                speaker = self.speakers[user_id] = Speaker(self.factory(self.model, 16000))
        # Only the worker owns the decoder. Do not stall Discord's receive
        # thread while Vosk decodes another speaker.
        mono = audioop.tomono(pcm, 2, 0.5, 0.5)
        audio, speaker.rate_state = audioop.ratecv(
            mono, 2, 1, 48000, 16000, speaker.rate_state)
        # Preserve Discord's signal levels, including soft consonants and pauses.
        speaker.packets += 1
        if not speaker.pending:
            speaker.utterance_started = captured
        speaker.last_audio = captured
        speaker.pending = True
        if speaker.recognizer.AcceptWaveform(audio):
            self._result(user_id, speaker, speaker.recognizer.Result())
            speaker.pending = False
        elif captured - speaker.utterance_started >= 8.0:
            self._result(user_id, speaker, speaker.recognizer.FinalResult())
            speaker.recognizer.Reset()
            speaker.pending = False
        elif self.realtime:
            # Count decoded samples, not wall time: queued Discord packets
            # can arrive in bursts. 1600 mono samples at 16 kHz = 100 ms.
            speaker.partial_samples += len(audio) // 2
            if speaker.partial_samples >= 1600:
                speaker.partial_samples %= 1600
                self._result(user_id, speaker, speaker.recognizer.PartialResult(), partial=True)

    def _flush_silence(self, captured=None):
        now = self.clock() if captured is None else captured
        with self.lock:
            self._expire()
            pending = [(uid, s) for uid, s in self.speakers.items()
                       if s.pending and now - s.last_audio >= 0.45]
        for user_id, speaker in pending:
            self._result(user_id, speaker, speaker.recognizer.FinalResult())
            speaker.recognizer.Reset()
            speaker.pending = False

    def _run(self):
        while not self.stopping.is_set():
            try:
                packet = self.packets.get(timeout=0.05)
            except queue.Empty:
                packet = None
            try:
                if packet is not None:
                    self._process(packet)
                # A slow decode isn't silence if more audio is already queued.
                self._flush_silence(packet[2] if packet is not None else None)
            except Exception:
                self.decode_errors += 1
                # Avoid logging packet contents, transcripts, or decoder exceptions
                # that could include speech text.
                LOG.error("Speech processing failed; see /status counters.")
                if packet is not None:
                    self.opt_out(packet[0])

    def speaker_status(self, user_id):
        with self.lock:
            self._expire()
            if user_id not in self.consents:
                return None
            speaker = self.speakers.get(user_id)
            if not speaker:
                return (0, 0, 0, 0)
            return speaker.packets, speaker.utterance, speaker.nonempty, speaker.matches

    def status(self):
        with self.lock:
            self._expire()
            return {"opted_in": len(self.consents), "packets": self.received,
                    "dropped": self.dropped, "matches": self.matches,
                    "errors": self.decode_errors, "fragments": self.fragments}

    def close(self):
        self.stopping.set()
        with self.lock:
            self.consents.clear()
            self.speakers.clear()
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(timeout=5)
        while True:
            try:
                self.packets.get_nowait()
            except queue.Empty:
                break
