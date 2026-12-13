import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from voiceblocks.bot import StreamingSink, VoiceBot, _human_voice_ids
from voiceblocks.recognition import CommandEvent


def test_voice_roster_includes_uncached_humans_but_not_bots_or_leavers():
    human = SimpleNamespace(bot=False)
    bot = SimpleNamespace(bot=True)
    states = {1: None, 2: None, 3: None, 4: None, 5: None}
    cached = {1: human, 2: bot}

    async def fetch(uid):
        if uid == 5:
            del states[3]
        return {3: human, 4: bot, 5: human}[uid]

    guild = SimpleNamespace(get_member=cached.get, fetch_member=fetch)
    channel = SimpleNamespace(guild=guild, voice_states=states)
    assert asyncio.run(_human_voice_ids(channel)) == [1, 5]


def test_sink_discards_unknown_and_bot_audio():
    received = []
    engine = SimpleNamespace(feed=lambda uid, data: received.append((uid, data)))
    sink = StreamingSink(engine)
    sink.write(b"a", None)
    sink.write(b"a", SimpleNamespace(id=2, bot=True))
    sink.write(SimpleNamespace(pcm=b"pcm"), SimpleNamespace(id=1, bot=False))
    assert received == [(1, b"pcm")]


def test_bot_drops_pending_event_after_revoke_and_reoptin(tmp_path):
    async def check():
        bot = VoiceBot({"guild_id": 123}, None, None)
        bot.bridge.enqueue = AsyncMock()
        from threading import RLock
        engine = SimpleNamespace(lock=RLock(), consents={1: (100, 2)}, clock=lambda: 10, session_id="session")
        bot.engine = engine
        old = CommandEvent("session:old", 1, 1, "stone", "камень", "exact", 9)
        await bot.publish_command(old)
        bot.bridge.enqueue.assert_not_awaited()
        fresh = CommandEvent("session:new", 1, 2, "stone", "камень", "exact", 9)
        await bot.publish_command(fresh)
        bot.bridge.enqueue.assert_awaited_once_with(fresh)
        bot.engine = None
        await bot.close()
    asyncio.run(check())
