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


def test_partial_defers_unfinished_compounds_and_bedrock():
    matcher = CommandMatcher({"voiceCommands": [
        *DEFS["voiceCommands"],
        {"triggers": ["камень края"], "blocks": ["minecraft:end_stone"]},
        {"triggers": ["руда красного камня"], "blocks": ["minecraft:redstone_ore"]},
        {"triggers": ["руда"], "blocks": ["minecraft:iron_ore"]},
        {"triggers": ["бедрок", "коренная порода"], "blocks": ["minecraft:bedrock"]},
    ]})
    def early(text):
        return [m.canonical for m in matcher.match_all(text, partial=True)]

    assert early("земля камень") == ["земля"]
    assert early("камня") == []
    assert early("камень края") == ["камень края"]
    assert early("камень и земля") == ["камень", "земля"]
    assert early("руда красного") == []
    assert early("руда красного камня и") == ["руда красного камня"]
    for text in ("бедрок", "коренная порода", "булыжнек", "камень"):
        assert not early(text)
        assert matcher.match(text)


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
        ("стол зачарований", "enchanting_table"), ("спавнер", "spawner"),
        ("бед рок", "bedrock"), ("коренную породу", "bedrock"),
    ]:
        match, = matcher.match_all(phrase)
        assert matcher.groups[match.group_id]["blocks"] == ["minecraft:" + block]
    # No per-variant entries: a qualified phrase resolves to the generic concept.
    for phrase, block in [("дубовыми дверями", "oak_door"), ("красную кровать", "red_bed")]:
        match, = matcher.match_all(phrase)
        blocks = matcher.groups[match.group_id]["blocks"]
        assert len(blocks) > 1 and "minecraft:" + block in blocks
    assert not matcher.match_all("бедром")
    match, = matcher.match_all("шалкер")
    assert match.group_id == "mob_minecraft:shulker"
    match, = matcher.match_all("пещерный паук")
    assert {m.split(":")[1] for m in matcher.groups[match.group_id]["mobs"]} == {"spider", "cave_spider"}
    # Compound variant names segment into generic matches; union covers the variant.
    union = set()
    for match in matcher.match_all("зомби житель"):
        union.update(m.split(":")[1] for m in matcher.groups[match.group_id]["mobs"])
    assert {"zombie", "zombie_villager", "villager"} <= union
    # Bare head words are generic concepts covering related mob types.
    zombie_mobs = {"zombie", "drowned", "husk", "zombie_villager", "frostbite"}
    for phrase, mobs in [("зомби", zombie_mobs), ("мерзляк", zombie_mobs),
                         ("корову", {"cow", "mooshroom"}), ("пиглин", {"piglin", "piglin_brute"}),
                         ("скелет", {"skeleton", "stray", "wither_skeleton", "bogged", "parched"}),
                         ("паук", {"spider", "cave_spider"}), ("голем", {"iron_golem", "snow_golem", "copper_golem"}),
                         ("разбойник", {"pillager", "vindicator", "evoker", "illusioner", "ravager"}),
                         ("хоглин", {"hoglin", "zoglin"}), ("эндермен", {"enderman", "endermite"})]:
        match, = matcher.match_all(phrase)
        assert {m.split(":")[1] for m in matcher.groups[match.group_id]["mobs"]} == mobs
    # Variant names nobody uses for a raid still resolve to the generic group.
    illager_group = matcher.match_all("разбойник")[0].group_id
    for phrase in ["иллюзионист", "пилладжер", "заклинатель"]:
        assert matcher.match_all(phrase)[0].group_id == illager_group
    trader, = matcher.match_all("торговец")
    assert matcher.groups[trader.group_id]["mobs"] == ["minecraft:wandering_trader"]
    assert not matcher.match_all("эндер дракон дракон края")
    box, = matcher.match_all("шалкеровый ящик")
    assert "minecraft:shulker_box" in matcher.groups[box.group_id]["blocks"]

def test_generic_and_specific_concepts():
    import json
    from pathlib import Path
    config = Path(__file__).resolve().parents[1] / "config"
    matcher = CommandMatcher(json.loads((config / "commands.json").read_text(encoding="utf-8")))

    def blocks(phrase):
        match, = matcher.match_all(phrase)
        return matcher.groups[match.group_id]["blocks"]

    # Only generalized concepts: every variant phrase resolves to the same group.
    copper = blocks("медный блок")
    assert {"minecraft:copper_block", "minecraft:waxed_copper_block",
            "minecraft:exposed_copper", "minecraft:waxed_oxidized_copper"} <= set(copper)
    assert blocks("вощеный медный блок") == copper
    assert blocks("потемневший медный блок") == copper
    assert blocks("нажимная плита") == blocks("нажимная пластина") == blocks("дубовая нажимная плита")
    assert len(blocks("нажимная плита")) > 1
    assert blocks("кирпичная стена") == blocks("кирпичная ограда")
    assert "minecraft:brick_wall" in blocks("кирпичная стена")
    assert blocks("акациевые калитки") == blocks("акациевые ворота")
    assert "minecraft:acacia_fence_gate" in blocks("акациевые ворота")
    assert "minecraft:infested_cracked_stone_bricks" in blocks("зараженные потрескавшиеся каменные кирпичи")
    assert "minecraft:oak_shelf" in blocks("полка")
    assert "minecraft:dandelion" in blocks("цветы")
    assert len(blocks("торт со свечой")) > 10
    match, = matcher.match_all("пиглин брут")
    assert {m.split(":")[1] for m in matcher.groups[match.group_id]["mobs"]} == {"piglin", "piglin_brute"}

