"""Local runtime checks; does not log in to Discord or receive audio."""
import asyncio
import json
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import discord
from vosk import Model, SetLogLevel
from voiceblocks.bot import VoiceBot, load_opus
from voiceblocks.recognition import CommandMatcher

root = Path(__file__).resolve().parent.parent
SetLogLevel(-1)
load_opus()
start = time.monotonic()
from voiceblocks.model_config import resolve_model
config = json.loads(Path(os.environ.get("CONFIG_FILE", root / "config" / "config.json")).read_text(encoding="utf-8-sig"))
model_path = resolve_model(config)
print("Selected model:", model_path.name)
model = Model(str(model_path))
commands = Path(os.environ.get("COMMANDS_FILE", root / "config" / "commands.json"))
settings_path = commands.with_name("matching.json")
settings = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.exists() else {}
matcher = CommandMatcher(json.loads(commands.read_text(encoding="utf-8-sig")), settings)
print("Vocabulary groups:", len(matcher.groups))
print("Model load seconds:", round(time.monotonic() - start, 2))
print("Opus loaded:", discord.opus.is_loaded())
print("Pycord:", discord.__version__)

async def check():
    bot = VoiceBot(json.loads(Path(os.environ.get("CONFIG_FILE", root / "config" / "config.json")).read_text()), model, matcher)
    from voiceblocks.bridge import MinecraftBridge
    bot.bridge = MinecraftBridge()
    print("Commands:", ", ".join(c.name for c in bot.pending_application_commands))
    await bot.close()

asyncio.run(check())
