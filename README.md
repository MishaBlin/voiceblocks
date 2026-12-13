# VoiceBlocks

VoiceBlocks is a split Mac/Windows voice game:

```text
Discord voice on Mac
  → Docker + Russian Vosk ru-large
  → WebSocket over an SSH tunnel
  → Fabric mod in Minecraft 26.3 on Windows
  → block and mob removal around every player
```

The Mac Docker host runs the bot, model, and Discord networking. The Windows mod
keeps its localhost-only WebSocket at `127.0.0.1:8765`. Follow the
[deployment guide](docs/README.minecraft.md) to configure local secrets,
dependencies, the Minecraft mod, and the start/stop shortcuts.

Use a new Minecraft test world first. The automated pipeline check parses a real
Russian WAV with the selected Vosk model and delivers the generated event to a
WebSocket mod stub:

```sh
docker compose run --rm --no-deps \
  -v "$PWD/russian-voice.wav:/test/russian-voice.wav:ro" \
  --entrypoint python voicebot -m tests.pipeline_stub_test /test/russian-voice.wav
```

The WAV must be mono, signed 16-bit PCM, 16 kHz. Audio and full transcripts
are not stored by the bot.

## Layout

```text
voiceblocks/   bot, bridge, recognition, matching, model selection, entry point
tests/         unit tests and the one-shot pipeline E2E runner
config/        runtime configuration (config.json, commands.json, matching.json)
docker/        Dockerfile and container requirements
docs/          deployment guide (README.minecraft.md)
scripts/       macOS launcher and manual Windows SSH forward
models/        Vosk models (mounted, not baked into the image)
vendor/        locally supplied Pycord wheel (not tracked)
minecraft-mod/ Fabric mod source
```
