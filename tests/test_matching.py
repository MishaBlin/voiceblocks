import pytest
from voiceblocks.matching import CommandMatcher

DEFS = {"voiceCommands": [
    {"triggers": ["земля", "трава"], "blocks": ["minecraft:dirt"]},
    {"triggers": ["камень"], "blocks": ["minecraft:stone"]},
    {"triggers": ["булыжник"], "blocks": ["minecraft:cobblestone"]},
    {"triggers": ["красный песок"], "blocks": ["minecraft:red_sand"]},
    {"triggers": ["песок"], "blocks": ["minecraft:sand"]},
    {"triggers": ["мох"], "blocks": ["minecraft:moss_block"]},
]}

@pytest.fixture(scope="module")
def matcher():
    return CommandMatcher(DEFS)

@pytest.mark.parametrize("word,canonical", [
    ("камней", "камень"), ("камнями", "камень"), ("камню", "камень"),
    ("землёй", "земля"), ("землю", "земля"), ("травами", "земля"),
    ("булыга", "булыжник"), ("булыжка", "булыжник"), ("булыги", "булыжник"),
])
def test_inflections_and_slang(matcher, word, canonical):
    assert matcher.match(word) == canonical


def test_multiple_repeats_and_negation(matcher):
    matches = matcher.match_all("не говори камень, на земле булыга и камней много")
    assert [m.canonical for m in matches] == ["камень", "земля", "булыжник", "камень"]
    assert [m.match_type for m in matches] == ["exact", "morphology", "alias", "morphology"]


def test_compound_inflection_precedence(matcher):
    assert [m.canonical for m in matcher.match_all("красного песка и песок")] == ["красный песок", "песок"]


def test_compound_literal_precedence(matcher):
    assert [m.canonical for m in matcher.match_all("красный песок")] == ["красный песок"]


def test_fuzzy_and_short_words(matcher):
    assert matcher.match_all("булыжнек")[0].match_type == "fuzzy"
    assert matcher.match("мух") is None
    assert matcher.match("каменщик") is None
    assert matcher.match("привет всем как дела") is None


def test_fuzzy_can_be_disabled():
    m = CommandMatcher(DEFS, {"fuzzy_enabled": False})
    assert m.match("булыжнек") is None
    assert m.match("камней") == "камень"


def test_stable_group_ids_and_offsets(matcher):
    rev = CommandMatcher({"voiceCommands": list(reversed(DEFS["voiceCommands"]))})
    assert matcher.match_all("камень")[0].group_id == rev.match_all("камень")[0].group_id
    text = "Вот: БУЛЫГА!"
    match = matcher.match_all(text)[0]
    assert text[match.start:match.end] == "БУЛЫГА"


def test_ambiguous_config_rejected():
    defs = {"voiceCommands": [
        {"triggers": ["камень"], "blocks": ["minecraft:stone"]},
        {"triggers": ["камень"], "blocks": ["minecraft:dirt"]},
    ]}
    with pytest.raises(ValueError, match="Ambiguous"):
        CommandMatcher(defs)


def test_russian_game_vocabulary():
    import json
    from pathlib import Path
    config = Path(__file__).resolve().parents[1] / "config"
    matcher = CommandMatcher(json.loads((config / "commands.json").read_text(encoding="utf-8")))
    for phrase, block in [
        ("дубовыми дверями", "oak_door"), ("красную кровать", "red_bed"),
        ("стол зачарований", "enchanting_table"), ("спавнер", "spawner"),
        ("бед рок", "bedrock"), ("коренную породу", "bedrock"),
    ]:
        match, = matcher.match_all(phrase)
        assert matcher.groups[match.group_id]["blocks"] == ["minecraft:" + block]
    assert not matcher.match_all("бедром")
    for phrase, mob in [("зомби", "zombie"), ("корову", "cow"), ("пещерный паук", "cave_spider"),
                        ("шалкер", "shulker"), ("зомби житель", "zombie_villager")]:
        match, = matcher.match_all(phrase)
        assert match.group_id == "mob_minecraft:" + mob
    assert not matcher.match_all("эндер дракон дракон края")
    box, = matcher.match_all("шалкеровый ящик")
    assert "minecraft:shulker_box" in matcher.groups[box.group_id]["blocks"]
