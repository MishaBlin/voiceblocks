"""Parse a real Russian WAV and deliver its event to a mod-like WebSocket stub."""
from __future__ import annotations

import asyncio
import audioop
import json
import os
import sys
import time
import uuid
import wave
from pathlib import Path

from aiohttp import ClientSession
from aiohttp.test_utils import TestServer
from vosk import Model, SetLogLevel

from voiceblocks.bridge import MinecraftBridge
from voiceblocks.matching import CommandMatcher
from voiceblocks.model_config import resolve_model
from voiceblocks.recognition import RecognitionEngine

ROOT = Path(__file__).resolve().parent.parent


def load_audio(path: Path) -> bytes:
    with wave.open(str(path), "rb") as source:
        if source.getsampwidth() != 2 or source.getnchannels() != 1 or source.getframerate() != 16000:
            raise ValueError("WAV must be mono, signed 16-bit PCM at 16000 Hz")
        return source.readframes(source.getnframes())


def make_discord_pcm(mono_16k: bytes) -> bytes:
    stereo = audioop.tostereo(mono_16k, 2, 1.0, 1.0)
    pcm, _ = audioop.ratecv(stereo, 2, 2, 16000, 48000, None)
    return pcm


async def run(wav_path: Path) -> str:
    config_path = Path(os.environ.get("CONFIG_FILE", ROOT / "config" / "config.json"))
    config = json.loads(config_path.read_text(encoding="utf-8"))
    model_path = resolve_model(config)
    print(f"Model: {model_path.name}")
    model = Model(str(model_path))
    commands_path = Path(os.environ.get("COMMANDS_FILE", ROOT / "config" / "commands.json"))
    commands = json.loads(commands_path.read_text(encoding="utf-8-sig"))
    settings_path = commands_path.with_name("matching.json")
    settings = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.exists() else {}
    matcher = CommandMatcher(commands, settings)

    bridge = MinecraftBridge()
    server = TestServer(bridge.app)
    await server.start_server()
    events = []
    engine = RecognitionEngine(model, matcher, events.append)
    engine.opt_in(42)

    async with ClientSession() as client:
        ws = await client.ws_connect(server.make_url("/ws"))
        session = str(uuid.uuid4())
        await ws.send_json({"type": "hello", "version": 1, "session": session})
        await ws.receive_json(timeout=2)
        await bridge.set_active(True)
        await ws.receive_json(timeout=2)

        pcm = make_discord_pcm(load_audio(wav_path))
        for start in range(0, len(pcm), 3840):
            engine.feed(42, pcm[start:start + 3840])
            engine._process(engine.packets.get_nowait())
        time.sleep(0.9)
        engine._flush_silence()

        if not events:
            raise AssertionError("Russian audio produced no command event")
        await bridge.enqueue(events[0])
        message = await ws.receive_json(timeout=2)
        if message.get("type") != "event" or message.get("group_id") != events[0].group_id:
            raise AssertionError(f"unexpected mod-stub message: {message}")
        print(f"Recognized: {events[0].canonical} ({events[0].match_type})")
        print(f"Mod stub received: {message['event_id']}")
        await ws.close()

    engine.close()
    await bridge.close()
    await server.close()
    return events[0].canonical


def main() -> int:
    SetLogLevel(-1)
    if len(sys.argv) != 2:
        print("usage: python -m tests.pipeline_stub_test russian-voice.wav", file=sys.stderr)
        return 2
    asyncio.run(run(Path(sys.argv[1])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
