#!/usr/bin/env python3
"""Audit config/commands.json against the official Minecraft registry.

Registry source: the ``ru_ru.json`` language file of the target game
version, fetched from Mojang's asset index (same source the launcher
uses). Block/entity IDs come from ``block.minecraft.*`` /
``entity.minecraft.*`` translation keys; the Russian names are kept for
reporting and for generating triggers for missing entries.

Checks: unknown block/mob IDs, blocks/mobs present in the game but not
configured, duplicate triggers (the matcher raises on those), and
protected entities. Exit code 1 on any finding.

Usage: python scripts/audit_commands.py [--version 26.3] [--commands PATH]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request

MANIFEST = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"

# Never voice-removable: air-like blocks, and entities the mod cannot
# remove (it scans Mob instances only) or that are pure effects.
IGNORE_BLOCKS = {
    # Deliberately excluded by the owner (removable in principle, so
    # the audit result below is NOT full coverage while these remain).
    "grass", "set_spawn",
    # Creative/technical only; do not occur in survival (owner).
    "command_block", "chain_command_block", "repeating_command_block",
    "jigsaw", "structure_block", "test_block", "test_instance_block",
    "air", "cave_air", "void_air",
    "structure_void", "light", "moving_piston", "piston_head",
}
IGNORE_ENTITIES = {
    "player", "ender_dragon",  # protected in the matcher/mod
    # Vehicles (not Mob): boats, chest boats, minecarts and variants.
    "acacia_boat", "acacia_chest_boat", "bamboo_boat", "bamboo_chest_boat",
    "bamboo_raft", "bamboo_chest_raft", "birch_boat", "birch_chest_boat",
    "cherry_boat", "cherry_chest_boat", "dark_oak_boat", "dark_oak_chest_boat",
    "jungle_boat", "jungle_chest_boat", "mangrove_boat", "mangrove_chest_boat",
    "oak_boat", "oak_chest_boat", "pale_oak_boat", "pale_oak_chest_boat",
    "spruce_boat", "spruce_chest_boat", "poplar_boat", "poplar_chest_boat",
    "minecart", "chest_minecart", "command_block_minecart", "furnace_minecart",
    "hopper_minecart", "spawner_minecart", "tnt_minecart",
    # Projectiles, effects and display/misc entities (not Mob).
    "arrow", "spectral_arrow", "trident", "snowball", "egg", "ender_pearl",
    "experience_bottle", "fireball", "small_fireball", "dragon_fireball",
    "shulker_bullet", "llama_spit", "evoker_fangs", "vex",  # vex is a Mob, kept below
    "area_effect_cloud", "experience_orb", "item", "lightning_bolt",
    "falling_block", "block_display", "item_display", "text_display",
    "interaction", "marker", "firework_rocket", "end_crystal",
    "armor_stand", "painting", "item_frame", "glow_item_frame",
    "lead", "tadpole",  # tadpole is a Mob, kept below
    "boat", "chest_boat",
    "breeze_wind_charge", "wind_charge", "eye_of_ender", "fishing_bobber",
    "leash_knot", "potion", "splash_potion", "lingering_potion", "tnt",
    "wither_skull", "ice_ball",
    "cushion", "mannequin", "creaking_transient", "ominous_item_spawner",
    "falling_block_type",
    # Lang key only; no such EntityType in the registry (Prismarine
    # 26.1/1.21.x). Its triggers live on minecraft:rabbit.
    "killer_bunny",
}
# ``vex``/``tadpole`` above are real mobs; remove them from the ignore set.
IGNORE_ENTITIES -= {"vex", "tadpole"}
IGNORE_ENTITIES -= {"vex", "tadpole"}

# Wall banners exist in the registry (verified in PrismarineJS
# minecraft-data 26.1) but reuse the standing banner's translation key,
# so they never appear in ru_ru.json.
_BANNER_COLORS = ["black", "blue", "brown", "cyan", "gray", "green", "light_blue",
                  "light_gray", "lime", "magenta", "orange", "pink", "purple",
                  "red", "white", "yellow"]
NO_LANG_KEY_BLOCKS = {f"{c}_wall_banner" for c in _BANNER_COLORS}

# The owner keeps shulker boxes: «шалкер» means the mob, the block stays.
IGNORE_BLOCKS |= {"shulker_box"} | {f"{c}_shulker_box" for c in _BANNER_COLORS}


def fetch_json(url: str):
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.load(r)


def fetch_registry(version: str) -> tuple[dict[str, str], dict[str, str]]:
    """Return (blocks, entities): id -> official Russian name."""
    manifest = fetch_json(MANIFEST)
    entry = next((v for v in manifest["versions"] if v["id"] == version), None)
    if entry is None:
        raise SystemExit(f"version {version!r} not in Mojang manifest")
    vjson = fetch_json(entry["url"])
    index = fetch_json(vjson["assetIndex"]["url"])
    h = index["objects"]["minecraft/lang/ru_ru.json"]["hash"]
    lang = fetch_json(f"https://resources.download.minecraft.net/{h[:2]}/{h}")
    blocks, entities = {}, {}
    for key, name in lang.items():
        if key.startswith("block.minecraft."):
            blocks[key[len("block.minecraft."):]] = name
        elif key.startswith("entity.minecraft."):
            entities[key[len("entity.minecraft."):]] = name
    # Keys whose id contains a dot are not registry IDs (banner
    # patterns, villager professions, tropical fish variants, ...).
    blocks = {k: v for k, v in blocks.items() if "." not in k}
    entities = {k: v for k, v in entities.items() if "." not in k}
    return blocks, entities


def bare(identifier: str) -> str:
    return identifier.split(":", 1)[-1]


def normalize(trigger: str) -> str:
    return " ".join(re.findall(r"[\w]+", trigger.casefold().replace("ё", "е")))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--version", default="26.3", help="Minecraft version (default: 26.3, the mod target)")
    ap.add_argument("--commands", default="config/commands.json")
    args = ap.parse_args()

    commands = json.load(open(args.commands, encoding="utf-8-sig"))
    entries = commands["voiceCommands"]
    reg_blocks, reg_entities = fetch_registry(args.version)

    configured_blocks: dict[str, int] = {}
    configured_mobs: dict[str, int] = {}
    trigger_owners: dict[str, int] = {}
    errors: list[str] = []

    for i, entry in enumerate(entries):
        if "mobs" in entry:
            for m in entry["mobs"]:
                configured_mobs[bare(m)] = i
        else:
            for b in entry.get("blocks", []):
                configured_blocks.setdefault(bare(b), i)
        seen_here: set[str] = set()
        for t in entry.get("triggers", []):
            n = normalize(t)
            if not n:
                continue
            if n in seen_here:
                errors.append(f"entry {i}: duplicate trigger {t!r} within entry")
            seen_here.add(n)
            if n in trigger_owners and trigger_owners[n] != i:
                errors.append(f"ambiguous trigger {t!r}: entries {trigger_owners[n]} and {i}")
            trigger_owners[n] = i

    unknown_blocks = sorted(set(configured_blocks) - set(reg_blocks) - NO_LANG_KEY_BLOCKS)
    unknown_mobs = sorted(set(configured_mobs) - set(reg_entities))
    missing_blocks = sorted((set(reg_blocks) - IGNORE_BLOCKS) - set(configured_blocks))
    missing_mobs = sorted((set(reg_entities) - IGNORE_ENTITIES) - set(configured_mobs))
    for b in unknown_blocks:
        errors.append(f"unknown block configured: minecraft:{b}")
    for m in unknown_mobs:
        errors.append(f"unknown mob configured: minecraft:{m}")
    for p in ("player", "ender_dragon"):
        if p in configured_mobs:
            errors.append(f"protected entity configured: minecraft:{p}")

    print(f"version {args.version}: registry blocks={len(reg_blocks)} entities={len(reg_entities)}")
    print(f"configured: entries={len(entries)} blocks={len(configured_blocks)} mobs={len(configured_mobs)} triggers={len(trigger_owners)}")
    if unknown_blocks:
        print("\nUNKNOWN BLOCKS (configured, not in game):")
        print("\n".join(f"  minecraft:{b}" for b in unknown_blocks))
    if unknown_mobs:
        print("\nUNKNOWN MOBS (configured, not in game):")
        print("\n".join(f"  minecraft:{m}" for m in unknown_mobs))
    if missing_blocks:
        print(f"\nMISSING BLOCKS ({len(missing_blocks)}, in game, not configured):")
        print("\n".join(f"  minecraft:{b}  ({reg_blocks[b]})" for b in missing_blocks))
    if missing_mobs:
        print(f"\nMISSING MOBS ({len(missing_mobs)}, in game, not configured):")
        print("\n".join(f"  minecraft:{m}  ({reg_entities[m]})" for m in missing_mobs))
    if errors:
        print("\nERRORS:")
        print("\n".join(f"  {e}" for e in errors))

    bad = bool(errors or unknown_blocks or unknown_mobs or missing_blocks or missing_mobs)
    print("\nRESULT:", "FAIL" if bad else f"OK — no findings outside documented exclusions "
          f"({len(IGNORE_BLOCKS)} blocks, {len(IGNORE_ENTITIES)} entities ignored)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
