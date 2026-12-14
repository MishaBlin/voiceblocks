# VoiceBlocks deployment

## Mac

The Mac is the only bot host. Install the `ru-large` model under
`models/ru-large`. Put the Discord bot token alone in `token` and create
`config/config.json` with `{"guild_id": 123, "model": "ru-large"}`, replacing
`123` with the numeric Discord server ID. Both files are ignored by Git.
Supply the [Pycord](https://github.com/Pycord-Development/pycord) voice build
from PR #3159 at `vendor/py_cord-2.8.2.dev168+g673a315f9-py3-none-any.whl`.
Configure `winbox` as an SSH alias for the Windows host, with a trusted host
key and key-based login. Double-click `Start VoiceBlocks.command`
on the Mac or run:

```sh
./scripts/voiceblocks.sh start
```

By default the launcher leaves routing untouched. If needed, set `VOICE_IP`
or put a single Discord voice server IPv4 address in `config/voice-ip.local`
to request a temporary direct Wi-Fi route while using a VPN.
Once ready, open Fabulously Optimized on Windows, load a world and use `/start`
in Discord. Double-click `Stop VoiceBlocks.command` or run
`./scripts/voiceblocks.sh stop` to close the tunnel, stop the container and
remove the launcher's temporary route. Docker Desktop and Minecraft stay open.

The container runs Vosk and Pycord without network administration privileges. The published
bridge port is loopback-only on the Mac:

```text
127.0.0.1:8765 → Docker bridge
```

The configured model is `ru-large` in `config/config.json`. The container fails when
that model is missing or incomplete; it does not silently fall back.

## Windows
From the repository root, build the mod with its matching block vocabulary:

```sh
docker build -f minecraft-mod/Dockerfile --output type=local,dest=dist .
```

With Minecraft closed, put the resulting JAR in the host instance's `mods`
folder alongside Fabric API. Restart Minecraft after changing `config/voiceblocks.json`.


The Fabric mod runs inside the Minecraft 26.3 client/server. Its configuration
must retain a localhost WebSocket:

```json
{
  "websocketUrl": "ws://127.0.0.1:8765/ws",
  "radius": 16,
  "checksPerTick": 80000,
  "changesPerTick": 5000
}
```

The Mac launcher already opens the tunnel. Only for a manual Docker-only
setup without that launcher, run this in Windows PowerShell:

```powershell
$env:VOICEBLOCKS_MAC_SSH = "mac-user@mac-host"
.\scripts\ssh-forward-windows.ps1
```

This makes Windows `127.0.0.1:8765` reach Mac `127.0.0.1:8765`. The SSH
connection must remain open while Minecraft is running. The Mac SSH server must
permit local forwarding; no public bridge port or firewall exception is needed.

## Discord commands

`/start` joins the selected voice channel and processes all non-bot speakers.
`/stop` disables events, `/leave` disconnects, and `/status` reports model,
voice, and bridge state. Matches remove the corresponding blocks around all
players. Explicit «бедрок» or «коренная порода» commands also remove bedrock,
opening holes into the void. Use a backed-up world. Unloaded chunks are not loaded.

Say a mob name such as «зомби», «корова» or «пещерный паук». Friendly mobs
die: the mention kills every matching mob in the area, all at once, even where
player areas overlap. Hostile mobs never die; each mention spawns a random
variant within 10 blocks of every player. Pets, named mobs and villagers count;
players and the Ender Dragon never do.

## Realtime voice commands

With `"realtime": true` in `config/matching.json`, the bot checks each speaker's
interim recognition every 100 ms of audio. Two consecutive matching readings
can trigger an action before the sentence ends. A phrase prefix such as
«камень» waits for more words or the final result because it could become
«камень края». Bedrock and fuzzy matches always wait for the final result.
Repeating a word can trigger another action. A later correction cannot undo
an action already sent to the game. Set `"realtime": false` and restart the
bot for final results only.

## Pipeline test

Run on the Mac with a real Russian speech WAV:

```sh
docker compose run --rm --no-deps \
  -v "$PWD/russian-voice.wav:/test/russian-voice.wav:ro" \
  --entrypoint python voicebot -m tests.pipeline_stub_test /test/russian-voice.wav
```

The test loads the selected model, parses audio, creates a command event, and
asserts that a WebSocket mod stub receives it. The WAV must be mono signed
16-bit PCM at 16 kHz. It does not connect to Discord or modify Minecraft.
