"""Discord Russian voice game with a local Minecraft WebSocket bridge."""
from __future__ import annotations

import asyncio
import ctypes.util
import json
import logging
import os
import signal
from pathlib import Path

import discord
from vosk import Model, SetLogLevel

from voiceblocks.recognition import CommandMatcher, RecognitionEngine
from voiceblocks.bridge import MinecraftBridge

ROOT = Path(__file__).resolve().parent.parent
LOG = logging.getLogger("voicebot")


async def _human_voice_ids(channel):
    # Voice states include people present before login, even without the
    # privileged members intent. Pycord's channel.members omits cache misses.
    guild = channel.guild
    resolved = {}
    for user_id in tuple(channel.voice_states):
        if guild.get_member(user_id) is None:
            try:
                resolved[user_id] = await guild.fetch_member(user_id)
            except discord.NotFound:
                continue
    # Membership can change while Discord answers the lookups.
    return [uid for uid in channel.voice_states
            if (member := guild.get_member(uid) or resolved.get(uid)) and not member.bot]


class StreamingSink(discord.sinks.Sink):
    def __init__(self, engine):
        super().__init__()
        self.engine = engine

    def write(self, data, user):
        # Unknown attribution is discarded, never merged into another speaker.
        if user is None or getattr(user, "bot", False):
            return
        user_id = user if isinstance(user, int) else user.id
        pcm = getattr(data, "pcm", data)
        if isinstance(pcm, (bytes, bytearray)):
            self.engine.feed(user_id, pcm)

    def cleanup(self):
        self.finished = True
        self.engine.close()


class VoiceBot(discord.Bot):
    def __init__(self, config, model, matcher):
        intents = discord.Intents.none()
        intents.guilds = True
        intents.voice_states = True
        super().__init__(intents=intents, debug_guilds=[config["guild_id"]],
                         allowed_mentions=discord.AllowedMentions.none())
        self.guild_id = config["guild_id"]
        self.model = model
        self.matcher = matcher
        self.engine = None
        self.control_lock = asyncio.Lock()
        self.pending_commands = set()
        self.bridge = MinecraftBridge()
        self.bridge_task = None
        self.add_commands()

    async def on_ready(self):
        LOG.info("Bot connected. Guild-scoped slash commands are ready for sync.")
        # Reconnecting must not silently resume consent from an earlier session.
        if self.engine:
            self.engine.close()
            self.engine = None
        for vc in list(self.voice_clients):
            await vc.disconnect(force=True)
        await self.bridge.set_active(False)

    async def on_application_command_error(self, ctx, error):
        # Do not dump API request headers or arbitrary exceptions into logs.
        original = getattr(error, "original", error)
        LOG.error("Slash command failed: %s; cause=%s; HTTP status=%s; Discord code=%s",
                  type(error).__name__, type(original).__name__,
                  getattr(original, "status", "n/a"), getattr(original, "code", "n/a"))
        message = (f"Команда не выполнена ({type(original).__name__}). "
                   "Проверьте права бота и /status; журнал не содержит аудио.")
        try:
            await ctx.respond(message, ephemeral=True)
        except discord.DiscordException:
            pass

    async def on_voice_state_update(self, member, before, after):
        if not self.engine or member.guild.id != self.guild_id:
            return
        vc = member.guild.voice_client
        if member.id == self.user.id:
            if before.channel and before.channel != after.channel:
                self.engine.close()
                self.engine = None
            return
        if not vc or after.channel != vc.channel:
            self.engine.opt_out(member.id)
        elif before.channel != after.channel and not member.bot:
            engine = self.engine
            await vc.channel.send(
                f"🎙️ <@{member.id}>: в этом канале включена голосовая игра. "
                "Речь обрабатывается локально; блоки, включая бедрок, удаляются у ВСЕХ игроков. /stop — остановить.",
                allowed_mentions=discord.AllowedMentions.none())
            if self.engine is not engine or member.id not in vc.channel.voice_states:
                return
            try:
                self.engine.opt_in(member.id)
            except ValueError:
                LOG.warning("Channel participant limit reached.")
        if vc and before.channel == vc.channel and after.channel != vc.channel:
            async with self.control_lock:
                if (self.engine and member.guild.voice_client is vc
                        and vc.channel and not await _human_voice_ids(vc.channel)):
                    await self.stop_voice(vc)

    async def stop_voice(self, vc):
        await self.bridge.set_active(False)
        if self.engine:
            self.engine.close()
            self.engine = None
        if vc:
            if vc.is_recording():
                vc.stop_recording()
            await vc.disconnect(force=True)

    def same_channel(self, ctx):
        vc = ctx.guild.voice_client if ctx.guild else None
        voice = getattr(ctx.author, "voice", None)
        return vc and vc.is_connected() and voice and voice.channel == vc.channel

    def command_detected(self, event):
        # Backpressure is checked before scheduling into the event loop.
        self.loop.call_soon_threadsafe(self._schedule_command, event)

    def _schedule_command(self, event):
        if len(self.pending_commands) >= 100:
            LOG.warning("Minecraft command queue full; command dropped.")
            return
        task = asyncio.create_task(self.publish_command(event))
        self.pending_commands.add(task)
        task.add_done_callback(self.pending_commands.discard)

    async def publish_command(self, event):
        engine = self.engine
        if not engine:
            return
        with engine.lock:
            consent = engine.consents.get(event.user_id)
            if (not consent or engine.clock() >= consent[0]
                    or consent[1] != event.generation
                    or not event.event_id.startswith(engine.session_id + ":")
                    or engine.clock() - event.created_at > 5):
                return
        await self.bridge.enqueue(event)

    def add_commands(self):
        @self.slash_command(name="start", description="Включить голосовую игру для всего вашего канала")
        async def join(ctx: discord.ApplicationContext):
            if not ctx.guild or ctx.guild.id != self.guild_id:
                return await ctx.respond("Этот сервер не разрешён в конфигурации.", ephemeral=True)
            voice = getattr(ctx.author, "voice", None)
            if not voice or not isinstance(voice.channel, discord.VoiceChannel):
                return await ctx.respond("Сначала войдите в обычный голосовой канал.", ephemeral=True)
            await ctx.defer(ephemeral=True)
            async with self.control_lock:
                vc = ctx.guild.voice_client
                if vc and vc.channel != voice.channel:
                    return await ctx.followup.send("Бот уже занят в другом канале. Сначала /leave.", ephemeral=True)
                if not vc:
                    permissions = voice.channel.permissions_for(ctx.guild.me)
                    if not (permissions.view_channel and permissions.connect and permissions.send_messages):
                        return await ctx.followup.send(
                            "Нужны права View Channel, Connect и Send Messages в чате голосового канала.", ephemeral=True)
                    LOG.info("Starting voice connection (35-second outer timeout).")
                    try:
                        vc = await asyncio.wait_for(
                            voice.channel.connect(timeout=25, reconnect=False), timeout=35)
                        await ctx.guild.change_voice_state(channel=voice.channel, self_deaf=False, self_mute=True)
                    except Exception:
                        failed_vc = ctx.guild.voice_client
                        if failed_vc:
                            try:
                                await asyncio.wait_for(failed_vc.disconnect(force=True), timeout=8)
                            except Exception:
                                LOG.warning("Voice cleanup did not finish normally.")
                        raise
                    LOG.info("Voice connection established.")
                if self.engine and not self.engine.stopping.is_set():
                    return await ctx.followup.send("Игра в этом канале уже включена. /stop — остановить.", ephemeral=True)
                await voice.channel.send(
                    "🎮 Голосовая игра ВКЛЮЧЕНА для всех участников этого канала. "
                    "Речь обрабатывается локально без сохранения аудио. Названия, словоформы и созвучия "
                    "могут удалять блоки вокруг ВСЕХ игроков подключённого мира. /stop — остановить игру. "
                    "Название моба — дружелюбные погибают (включая питомцев), враждебные появляются рядом с каждым игроком. Эндер-дракон защищён. "
                    "Бедрок тоже удаляется: можно упасть в пустоту. Сделайте резервную копию мира.")
                engine = RecognitionEngine(self.model, self.matcher, self.command_detected,
                                           consent_seconds=86400, max_speakers=32)
                try:
                    for user_id in await _human_voice_ids(vc.channel):
                        engine.opt_in(user_id)
                    vc.start_recording(StreamingSink(engine))
                    engine.start()
                    self.engine = engine
                    await self.bridge.set_active(True)
                except Exception:
                    engine.close()
                    raise
            await ctx.followup.send("Игра включена для канала. /status — состояние мода, /stop — остановить.", ephemeral=True)

        @self.slash_command(name="stop", description="Остановить голосовую игру всего канала")
        async def stop(ctx: discord.ApplicationContext):
            if not ctx.guild or ctx.guild.id != self.guild_id or (
                    not self.same_channel(ctx) and not ctx.author.guild_permissions.manage_guild):
                return await ctx.respond("Нужно быть в канале с ботом или иметь Manage Server.", ephemeral=True)
            await ctx.defer(ephemeral=True)
            async with self.control_lock:
                await self.bridge.set_active(False)
                engine = self.engine
                self.engine = None
                if engine:
                    engine.close()
                vc = ctx.guild.voice_client
                if vc and vc.is_recording():
                    vc.stop_recording()
            await ctx.followup.send("Игра остановлена для всего канала. /start — включить снова.", ephemeral=True)

        @self.slash_command(name="leave", description="Отключить бота и распознавание всех участников")
        async def leave(ctx: discord.ApplicationContext):
            if not ctx.guild or ctx.guild.id != self.guild_id:
                return await ctx.respond("Команда доступна только на настроенном сервере.", ephemeral=True)
            if not self.same_channel(ctx) and not ctx.author.guild_permissions.manage_guild:
                return await ctx.respond("Нужно быть в канале с ботом или иметь Manage Server.", ephemeral=True)
            await ctx.defer(ephemeral=True)
            async with self.control_lock:
                await self.stop_voice(ctx.guild.voice_client)
            await ctx.followup.send("Бот отключён; согласия и буферы сброшены.", ephemeral=True)

        @self.slash_command(name="status", description="Статус голосового теста и счётчики без расшифровок")
        async def status(ctx: discord.ApplicationContext):
            if not ctx.guild or ctx.guild.id != self.guild_id:
                return await ctx.respond("Этот сервер не настроен.", ephemeral=True)
            vc = ctx.guild.voice_client
            details = self.engine.status() if self.engine else {
                "opted_in": 0, "packets": 0, "dropped": 0, "matches": 0, "errors": 0}
            receiver = bool(vc and vc.is_recording())
            personal = self.engine.speaker_status(ctx.author.id) if self.engine else None
            microphone = ""
            if personal is not None:
                packets, segments, recognized, matches = personal
                microphone = (f"Ваш микрофон: пакетов {packets}, фрагментов {segments}, "
                              f"с речью {recognized}, команд {matches}.\n")
            bridge_session = self.bridge.session()
            await ctx.respond(
                f"Модель: Russian Vosk, локально в Docker.\n{microphone}"
                f"Голос: {'подключён' if vc and vc.is_connected() else 'отключён'}. "
                f"Приём аудио: {'работает' if receiver else 'выключен'}.\n"
                f"Участников игрового канала: {details['opted_in']}. "
                f"Обработано пакетов: {details['packets']}.\n"
                f"Команд: {details['matches']}; отброшено пакетов: {details['dropped']}; "
                f"ошибок: {details['errors']}.\n"
                f"Minecraft 26.3: {'мод подключён, радиус 16, вся высота, ВСЕ игроки' if bridge_session else 'нет открытого мира с модом'}.\n"
                f"Последнее действие: удалено {self.bridge.last_result['removed'] if self.bridge.last_result else '—'}. "
                "Аудиозаписи и полные расшифровки не сохраняются.", ephemeral=True)

    async def close(self):
        await self.bridge.close()
        if self.engine:
            self.engine.close()
            self.engine = None
        for task in list(self.pending_commands):
            task.cancel()
        if self.pending_commands:
            await asyncio.gather(*self.pending_commands, return_exceptions=True)
        await super().close()


def load_opus():
    if discord.opus.is_loaded():
        return
    candidates = [os.environ.get("OPUS_LIBRARY"), ctypes.util.find_library("opus"),
                  str(Path(discord.__file__).parent / "bin" / "libopus-0.x64.dll") if os.name == "nt" else None,
                  "/opt/homebrew/opt/opus/lib/libopus.dylib", "/usr/local/opt/opus/lib/libopus.dylib"]
    for candidate in candidates:
        if candidate:
            try:
                discord.opus.load_opus(candidate)
                return
            except OSError:
                pass
    raise RuntimeError("Opus not found; install it with brew install opus")


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # DEBUG logs must not be enabled: gateway traffic contains speech/session data.
    logging.getLogger("discord").setLevel(logging.WARNING)
    SetLogLevel(-1)
    config = json.loads(Path(os.environ.get("CONFIG_FILE", ROOT / "config" / "config.json")).read_text(encoding="utf-8"))
    token_path = Path(os.environ.get("TOKEN_FILE", ROOT / "token"))
    # Docker Compose file secrets on Desktop can appear mode 0444; the mount
    # remains read-only and the host token file has its Windows ACL protection.
    is_secret_mount = str(token_path).startswith("/run/secrets/")
    if os.name != "nt" and not is_secret_mount and token_path.stat().st_mode & 0o077:
        raise RuntimeError("Token permissions too broad; chmod 600 token")
    token = token_path.read_text(encoding="utf-8").strip()
    load_opus()
    from voiceblocks.model_config import resolve_model
    model_path = resolve_model(config)
    LOG.info("Loading Russian model: %s", model_path.name)
    model = await asyncio.to_thread(Model, str(model_path))
    commands_path = Path(os.environ.get("COMMANDS_FILE", ROOT / "config" / "commands.json"))
    settings_path = commands_path.parent / "matching.json"
    settings = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.exists() else {}
    matcher = CommandMatcher(json.loads(commands_path.read_text(encoding="utf-8-sig")), settings)
    LOG.info("Vocabulary ready: %d groups. Realtime: %s.", len(matcher.groups),
             matcher.settings.get("realtime") is True)
    bot = VoiceBot(config, model, matcher)
    loop = asyncio.get_running_loop()
    if os.name != "nt":
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, lambda: asyncio.create_task(bot.close()))
    LOG.info("Model loaded. Starting local WebSocket bridge and Discord; /start enables voice.")
    try:
        await bot.bridge.start(os.environ.get("BRIDGE_BIND", "127.0.0.1"), 8765)
        await bot.start(token)
    finally:
        await bot.close()


if __name__ == "__main__":
    asyncio.run(main())
