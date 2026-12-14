# Plugging the rebuilt domain model into the mod (`main` / `v2`)

The rebuilt model is a drop-in Vosk model: the bot code needs **no change**. The
only integration points are the model folder, `config/config.json`, and the
alias settings the matcher already supports.

## What already lines up

| Piece | Status |
|---|---|
| `voiceblocks/model_config.py` | `resolve_model()` accepts any folder name matching `[A-Za-z0-9][A-Za-z0-9_-]*` and only requires `am/final.mdl` + `conf/model.conf`. The rebuilt model has both. |
| `compose.yaml` | mounts `./models` read-only at `/models` (`MODEL_ROOT`), so a new folder appears with no compose edit. |
| `docker/Dockerfile` | Vosk is pinned to `vosk==0.3.45`, the same runtime the model was validated with. |
| `config/matching.json` | both branches already read `settings["aliases"]` (group id or canonical trigger → alias list), so alias canonicalization needs no code. |
| `minecraft-mod` | speaks the WebSocket protocol only; it never sees the model. No mod rebuild is needed for a model change. |

## Steps

### 1. Install the model next to the others

Copy the folder (584 MB, `am/` + `graph/HCLG.fst` + `conf/` + `ivector/`) into
`models/` on the bot host:

```sh
cp -r output/vosk-model-ru-0.42-domain models/ru-large-domain
```

The folder name is the model name; it is mounted at `/models/ru-large-domain`. It must match `[A-Za-z0-9][A-Za-z0-9_-]*` (no dots), so `ru-0.42-domain` would be rejected by `resolve_model()` with a ValueError.

### 2. Select it in `config/config.json`

```json
{"guild_id": 123, "model": "ru-large-domain"}
```

`resolve_model()` fails loudly if the folder is missing or incomplete; there is
no silent fallback to another model.

### 3. Merge the aliases (optional but recommended)

`data/domain/aliases.json` maps split-word spellings to the canonical trigger
(`"бед рок" → "бедрок"`). The matcher applies aliases **after** recognition, so
the lexicon never contains the split form. It reads
`settings["aliases"].get(group_or_canonical, [])`, so the settings need
`{canonical: [split, ...]}`. Merge only the entries that are safe for the
branch's vocabulary: drop an alias when it is already a trigger, or when its
canonical form is not a trigger on that branch.

```python
import json, subprocess
aliases = json.load(open("data/domain/aliases.json", encoding="utf-8"))
commands = json.loads(subprocess.check_output(["git", "show", "v2:config/commands.json"]))
triggers = {t for e in commands["voiceCommands"] for t in e["triggers"]}
canonical = {e["triggers"][0] for e in commands["voiceCommands"]}
merged = {}
for alias, target in aliases.items():
    if alias not in triggers and target in canonical:
        merged.setdefault(target, []).append(alias)
settings = json.load(open("config/matching.json", encoding="utf-8"))
settings["aliases"] = merged
json.dump(settings, open("config/matching.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
```

That keeps 31 aliases under 24 canonical keys on `main` and 30 under 22 on `v2`.
Verified with `CommandMatcher(commands, {"aliases": merged}).match("дио рит")`
returning `диорит` (without aliases it returns `None`), and `камне рез`
returning `камнерез` instead of `камень`.

### 4. Rebuild the mod only if `config/commands.json` changed

The Fabric mod embeds `config/commands.json` as `voiceblocks-groups.json` at
build time (`minecraft-mod/build.gradle`). A model change alone needs no mod
rebuild; a vocabulary change does:

```sh
docker build -f minecraft-mod/Dockerfile --output type=local,dest=dist .
```

## Fastest path

1. Copy the model, set `"model": "ru-large-domain"`, restart the bot
   (`./scripts/voiceblocks.sh stop && ./scripts/voiceblocks.sh start`).
2. Optionally merge aliases and restart.
3. Nothing else: the mod JAR, the WebSocket bridge and the Discord commands are
   untouched.

## Branch notes

- `main` and `v2` share `model_config.py`, `compose.yaml` and the matcher's
  alias support, so all steps are identical.
- `v2` has the slimmer `commands.json` (239 groups vs 1381) and a `mobs`-list
  schema in the mod; the model vocabulary already covers both trigger sets (the
  411 trigger strings are identical on both branches).
- Do **not** pass a runtime grammar (`KaldiRecognizer(model, rate, grammar)`):
  a compiled-HCLG model does not support one, and the bot never passes one.

## Verify after switching

```sh
docker compose run --rm --no-deps --entrypoint python voicebot -m voiceblocks.smoke_check
```

It loads the configured model, checks the bridge, and prints the vocabulary
size. Then say a few commands in Discord: a domain word that the original model
missed (`незерит`, `скалк`, `глоустоун`) should now be recognized, and ordinary
Russian should still work, with the caveat below.

## Known limitations

- Ordinary-Russian accuracy is slightly lower than the original 0.42 model on
  the shipped test WAV (`вершок` → `вейр шок`) because the vocabulary is pruned
  to the top 100k general words plus the domain vocabulary. Domain words are
  never pruned.
- The rebuilt model has no `rescore/` or `rnnlm/` directory, so the RNNLM
  rescoring pass of the original model is not used.
- Domain-word recall was checked on TTS audio and the shipped WAV only; there
  are no natural Russian recordings in the repo yet.
