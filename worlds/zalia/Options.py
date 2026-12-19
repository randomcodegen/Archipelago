from dataclasses import dataclass
from typing import Dict, Any

from Options import (
    PerGameCommonOptions,
    DeathLink,
    StartInventoryPool,
    Choice,
    DefaultOnToggle,
    Range,
    Toggle,
    OptionGroup,
    OptionSet,
)


class RandomizeItemLocations(DefaultOnToggle):
    """Items included in the mix: Main Items, Quest Items, Treasure Maps, Container Pieces, 1-Up Dolls."""

    display_name = "Randomize Item Locations"


class ShuffledItems(OptionSet):
    """Extra items to shuffle into the pool. List any of:
    pbags: P-Bags.
    small_keys: each palace's small keys. If removed, they stay in their own palace.
    magical_key: shuffle the Magical Key away from its vanilla location.
    Example: ['pbags', 'small_keys']"""

    display_name = "Shuffled Extras"
    valid_keys = frozenset({"pbags", "small_keys", "magical_key"})


class RemoveMagicalKey(Toggle):
    """Replace the Magical Key with a P-Bag in the item pool.
    Key doors in areas without their own small keys open freely.
    """

    display_name = "Remove Magical Key"


class MagicContainerLogic(DefaultOnToggle):
    """Fairy and Thunder only count in logic once you have enough Magic pieces
    to cast them at your starting Magic level.
    Off: spells count as soon as you have them, which may need Magic level grinding."""

    display_name = "Magic Container Logic"


class LimitObscureLocations(Toggle):
    """Some item locations are obscure, making the time it takes to get to one fairly lengthy.\n
    Enabling this limits the chance a progression item will be placed at an obscure location.
    """

    display_name = "Limit Obscure Locations"


class DarkRoomDifficulty(Range):
    """Controls whether dark rooms can be traversed without a light source.\n\n
    0: CANDLE or FIRE required for every dark room — most restrictive.\n
    1: dark rooms of moderate difficulty can be traversed without light;\n
        only the hardest dark rooms require CANDLE or FIRE.\n
    2: CANDLE or FIRE is never required — all dark rooms passable without light."""

    display_name = "Dark Room Difficulty"
    range_start = 0
    range_end = 2
    default = 0


class HardLogicTricks(Toggle):
    """Allow precise/difficult tricks in the logic.\n\n
    Off (default): locations that can only be reached itemlessly through a very
    precise trick instead require the intended item.\n
    On: precise alternatives are assumed, including itemless fire-pillar crossings
    and upthrust-less routes where GLOVE and JUMP are still required. Only enable if
    you are comfortable executing precise movement."""

    display_name = "Hard Logic Tricks"


class ZeldaHint(Choice):
    """Zelda gives a hint to the location of an item.\n
    To view found hints: open the spell menu and hold the B button."""

    display_name = "Zelda Hint"
    option_none = 0
    option_flute = 1
    option_magical_key = 2
    option_jump_town = 3
    default = option_none


class HintGiverPercent(Range):
    """Percent of hint givers (NPCs and objects marked with a '?') that give a useful item hint.
    The rest say they know nothing. 0 turns hint givers off.
    To view found hints: open the spell menu and hold the B button."""

    display_name = "Hint Giver Percent"
    range_start = 0
    range_end = 100
    default = 25


class SpellShuffle(Choice):
    """Vanilla: each Wise Man teaches his usual spell.
    Wise men: Wise Men teach each other's spells.
    Anywhere: spells go into the item pool, and Wise Men can give any item."""

    display_name = "Spell Shuffle"
    option_vanilla = 0
    option_wise_men = 1
    option_anywhere = 2
    default = 0


class StatVariation(OptionSet):
    """Stats that vary by seed. List any of:
    level_cost: XP needed per level, -25% to +25%.
    xp: XP from enemies and P-Bags, -25% to +25%.
    spell_cost: magic cost of spells, -25% to +10%.
    enemy_hp: enemy health, -25% to +25%.
    enemy_damage: damage enemies deal, -25% to +25%."""

    display_name = "Stat Variation"
    valid_keys = frozenset(
        {"level_cost", "xp", "spell_cost", "enemy_hp", "enemy_damage"}
    )
    default = frozenset({"level_cost", "xp", "spell_cost"})


class RoomShuffleType(Choice):
    """Off, or shuffle rooms within each palace, across palaces, or globally.
    Global lets all areas from room_shuffle_areas mix.
    Boss rooms stay fixed unless randomize_dungeon_boss is on."""

    display_name = "Room Shuffle Type"
    option_off = 0
    option_within_dungeon = 1
    option_across_dungeons = 2
    option_global = 3
    default = 0


class RoomShuffleAreas(OptionSet):
    """Which rooms room shuffle may move. List any of:
    palaces, great_palace, dragmire, towns, caves, death_mountain, maze_island.
    dragmire is Quest-2-only"""

    display_name = "Room Shuffle: Areas"
    valid_keys = frozenset(
        {
            "palaces",
            "great_palace",
            "dragmire",
            "towns",
            "caves",
            "death_mountain",
            "maze_island",
        }
    )
    default = frozenset({"palaces", "great_palace", "dragmire"})


class RoomShuffleOwnPool(OptionSet):
    """Areas that only swap rooms among themselves, even in global mode. List any of:
    palaces, towns, caves, death_mountain, maze_island.
    Example: ['towns']"""

    display_name = "Room Shuffle: Own Pool"
    valid_keys = frozenset(
        {"palaces", "towns", "caves", "death_mountain", "maze_island"}
    )


class RoomShuffleLayoutMode(Choice):
    """Compatible swaps rooms only with rooms that have the same exits.
    Unrestricted rewires exits freely, so different room shapes can connect."""

    display_name = "Room Shuffle: Layout Mode"
    option_compatible = 0
    option_unrestricted = 1
    default = 0


class RoomShuffleConnections(Choice):
    """Matching pairs opposite sides (left/right, up/down, door/door).
    Chaos allows any side and transition type."""

    display_name = "Room Shuffle: Connections"
    option_matching = 0
    option_chaos = 1
    default = 0


class RoomShuffleNonDungeonType(Choice):
    """Without global: within_region shuffles each town or cave area on its own.
    across_regions mixes all towns together and all cave areas together.
    Palaces stay separate."""

    display_name = "Room Shuffle: Town/Wilderness Type"
    option_within_region = 0
    option_across_regions = 1
    default = 0


class RoomShuffleKeepEntrances(DefaultOnToggle):
    """Keep rooms that open onto the overworld in place."""

    display_name = "Room Shuffle: Keep Entrances"


class RoomShufflePercent(Range):
    """Percent of eligible rooms that get shuffled."""

    display_name = "Room Shuffle: Percentage"
    range_start = 0
    range_end = 100
    default = 100


class RoomShuffleExcludedRegions(OptionSet):
    """Keep every room in these regions fixed. List any of:
    WestA / EastA (west / east caves), TownA / TownB (west / east towns),
    DthMt (Death Mountain), MazIs (Maze Island), PalcA to PalcF (palaces 1 to 6),
    PalcG (Great Palace), PalcH (Dragmire).
    Example: ['DthMt', 'PalcG']"""

    display_name = "Room Shuffle: Excluded Regions"
    valid_keys = frozenset(
        {
            "WestA",
            "EastA",
            "DthMt",
            "MazIs",
            "TownA",
            "TownB",
            "PalcA",
            "PalcB",
            "PalcC",
            "PalcD",
            "PalcE",
            "PalcF",
            "PalcG",
            "PalcH",
        }
    )


class RoomShuffleExcludedRooms(OptionSet):
    """Keep specific rooms fixed. List room IDs.
    Example: ['PalcA_03', 'TownA_54']"""

    display_name = "Room Shuffle: Excluded Rooms"


class RandomizeDungeonLocations(Toggle):
    """Assigns each overworld dungeon tile a dungeon from a shuffled list.\n
    Includes all 7 1st Quest dungeons in the shuffle. Requires Item Rando enabled."""

    display_name = "Randomize Dungeon Locations"


class RandomizeDungeonBoss(Toggle):
    """Assigns each of the 6 crystal dungeons a boss from a shuffled list.\n
    Includes all 6 crystal dungeon bosses in the shuffle."""

    display_name = "Randomize Dungeon Boss"


class BossItemLocations(Toggle):
    """Add an extra randomized AP check at each palace boss, including Thunderbird.
    Crystal-palace checks trigger when the crystal is placed and on Thunderbird's death.
    """

    display_name = "Boss Item Locations"


class RandomizeTownLocations(Toggle):
    """Assigns each overworld town tile a town from a shuffled list.\n
    Includes all 8 1st Quest towns in the shuffle."""

    display_name = "Randomize Town Locations"


class RandomizeOverworld(Choice):
    """Vanilla keeps the original map.
    Native varies terrain inside existing access boundaries.
    Procedural creates two random continents.
    Native and procedural each have their own settings group."""

    display_name = "Overworld Generation"
    option_vanilla = 0
    option_native = 1
    option_procedural = 2
    default = 0


class DeathMountainLayout(Choice):
    """Procedural maps only. Ignored on other maps.
    Vanilla keeps Death Mountain as is.
    Scattered spreads its entrances over West Hyrule, worldwide over both continents."""

    display_name = "Death Mountain Layout"
    option_vanilla = 0
    option_scattered = 1
    alias_regional = 1
    option_worldwide = 2
    default = 0


class MazeIslandLayout(Choice):
    """Procedural maps only. Ignored on other maps.
    Vanilla keeps Maze Island as is.
    Scattered spreads its entrances over East Hyrule, worldwide over both continents."""

    display_name = "Maze Island Layout"
    option_vanilla = 0
    option_scattered = 1
    alias_regional = 1
    option_worldwide = 2
    default = 0


class EntranceShuffle(Choice):
    """Moves entrances to other places on the map.
    Procedural maps:
    - death_mountain: shuffles Death Mountain caves.
    - caves: shuffles all caves.
    - all: also mixes in towns and palaces.
    Vanilla and native maps:
    - caves and all: swap dead-end caves and secret tiles between regions.
    - death_mountain: no effect.
    """

    display_name = "Overworld Entrance Shuffle"
    option_vanilla = 0
    option_death_mountain = 1
    option_caves = 2
    option_all = 3
    default = 0


class EntranceShufflePreserveGates(Toggle):
    """Procedural maps only. Ignored on other maps.
    Keeps each shuffled destination in its walking area, so entrances don't bypass item gates."""

    display_name = "Entrance Shuffle: Preserve Overworld Gates"


class OverworldStyle(Choice):
    """Native maps only. Ignored on other maps.
    Vanilla: unchanged.
    Cave shuffle: caves swap places within each walking area.
    Terrain shuffle: caves swap too, and terrain and paths are redrawn."""

    option_vanilla = 0
    option_cave_shuffle = 1
    option_terrain_shuffle = 2
    default = 2


class OverworldWestStyle(OverworldStyle):
    """Native maps only. Ignored on other maps.
    How much West Hyrule changes.
    Vanilla: unchanged.
    Cave shuffle: caves swap places within each walking area.
    Terrain shuffle: caves swap too, and terrain and paths are redrawn.
    Towns, palaces, gates, coasts and water crossings stay vanilla."""

    display_name = "Native Overworld: West Hyrule"


class OverworldEastStyle(OverworldStyle):
    """Native maps only. Ignored on other maps.
    How much East Hyrule changes.
    Vanilla: unchanged.
    Cave shuffle: caves swap places within each walking area.
    Terrain shuffle: caves swap too, and terrain and paths are redrawn.
    Towns, palaces, gates, coasts and water crossings stay vanilla."""

    display_name = "Native Overworld: East Hyrule"


class OverworldDeathMountainStyle(OverworldStyle):
    """Native maps only. Ignored on other maps.
    How much Death Mountain changes.
    Vanilla: unchanged.
    Cave shuffle: caves swap places within each walking area.
    Terrain shuffle: caves swap too, and terrain and paths are redrawn."""

    display_name = "Native Overworld: Death Mountain"


class OverworldMazeIslandStyle(OverworldStyle):
    """Native maps only. Ignored on other maps.
    How much Maze Island changes.
    Vanilla: unchanged.
    Cave shuffle: caves swap places within each walking area.
    Terrain shuffle: caves swap too, and terrain and paths are redrawn."""

    display_name = "Native Overworld: Maze Island"


class OverworldClimate(Choice):
    """Native (terrain shuffle) and procedural maps. Ignored on vanilla maps.
    Terrain mix of generated land.
    Classic: mixed regions.
    Chaos: a random terrain for every tile.
    Wetlands: mostly swamp and forest.
    Scrubland: mostly desert, grass and graves."""

    display_name = "Overworld Climate"
    option_classic = 0
    option_chaos = 1
    option_wetlands = 2
    option_scrubland = 3
    default = 0


class OverworldOpening(Choice):
    """Procedural maps only. Ignored on other maps.
    How many checks the start offers before any items.
    Tight aims for 8 or fewer, wide for 12 or more, normal has no preference.
    A target, not a guarantee."""

    display_name = "Overworld Opening Size"
    option_tight = 0
    option_normal = 1
    option_wide = 2
    default = 1


class OverworldEncounterScaling(Toggle):
    """Procedural maps only. Ignored on other maps.
    West Hyrule areas behind an item gate (Hammer, Flute, Boots)
    use the stronger East Hyrule encounter scenes."""

    display_name = "Overworld Encounter Scaling"


class EnemyDifficulty(Range):
    """Difficulty rank of enemies that get randomized (1-4)."""

    display_name = "Enemy Difficulty"
    range_start = 1
    range_end = 4
    default = 1


class EnemyRandomizationMethod(Choice):
    """How enemies are randomized:\n
    Vanilla: no enemy randomization.\n
    Spawns: shuffle enemy spawn locations (recommended).\n
    Types: shuffle enemy types (may turn common enemies into much harder ones)."""

    display_name = "Enemy Randomization Method"
    option_vanilla = 0
    option_random_spawns = 1
    option_random_types = 2
    default = option_vanilla


class RandomizeEnemySpawners(Toggle):
    """Shuffle the spawn locations of enemy spawners.\n
    Drop spawners keep their vanilla locations, but the enemy that spawns from each drop is randomized.
    """

    display_name = "Randomize Enemy Spawners"


class EnemyEnigma(Toggle):
    """Enemies transform into a random enemy instead of a basic Blue Slime when under the Enigma spell."""

    display_name = "Enemy Enigma"


class RandomizePalette(Toggle):
    """Randomize color palettes. Can be adjusted in the options menu once in-game."""

    display_name = "Randomize Palettes"


class RandomizeDungeonTileset(Toggle):
    """Assigns each dungeon graphics from a shuffled list.\n
    Includes all original and custom dungeon graphics in the shuffle."""

    display_name = "Randomize Dungeon Tileset"


class StartingQuest(Choice):
    """Which quest to start on (Quest 1 or Quest 2)."""

    display_name = "Starting Quest"
    option_quest_1 = 1
    option_quest_2 = 2
    default = option_quest_1


class StartingAttackLevel(Range):
    """What Attack level to start at.\n\nNote: this is a handicap and does not affect randomization logic."""

    display_name = "Starting Attack Level"
    range_start = 1
    range_end = 9
    default = 1


class StartingMagicLevel(Range):
    """What Magic level to start at.

    With Magic Container Logic on, logic uses it for spell costs:
    Fairy needs 3 extra Magic pieces below level 5,
    Thunder needs 6 below level 8 and 3 at level 8."""

    display_name = "Starting Magic Level"
    range_start = 1
    range_end = 9
    default = 1


class StartingLifeLevel(Range):
    """What Life level to start at.\n\nNote: this is a handicap and does not affect randomization logic."""

    display_name = "Starting Life Level"
    range_start = 1
    range_end = 9
    default = 1


class DisableTownTunnels(Toggle):
    """Close the town tunnel doors and remove them from logic.
    Recommended with entrance shuffle, so tunnels can't skip overworld gates."""

    display_name = "Disable Town Tunnels"


class ForceQuitPenalty(DefaultOnToggle):
    """Penalty for game-over warping:\n
    On (Vanilla): XP loss of 75%.\n
    Off (Recommended): no penalty.\n\n
    Game-over warping is when a game over is forced by holding LT+RT+SELECT.\n
    Backtracking is much more likely in rando, so freely warping back to town saves time.\n
    Note: losing all lives still incurs the vanilla 75% penalty."""

    display_name = "Force Quit Penalty"


class KakusuRequiredCount(Range):
    """Number of Gold Slimes (Kakusu) required for their reward."""

    display_name = "Required Kakusu Count"
    range_start = 0
    range_end = 12
    default = 7


class KakusuIndividualLocationCount(Range):
    """Exposes this many of the 12 Gold Slime (Kakusu) kills as their own individual AP locations.\n
    The remaining (unexposed) kills still count toward the bundled
    kakusu_required_count reward as before --\n
    this option only adds extra locations, it never
    removes anything from the bundled reward's requirement."""

    display_name = "Individual Kakusu Locations"
    range_start = 0
    range_end = 12
    default = 0


class CrystalsRequiredCount(Range):
    """Number of crystals required to enter the Great Palace."""

    display_name = "Required Crystal Count"
    range_start = 0
    range_end = 6
    default = 6


@dataclass
class ZALiAOptions(PerGameCommonOptions):
    start_inventory_from_pool: StartInventoryPool

    # Items and spells
    randomize_item_locations: RandomizeItemLocations
    shuffled_items: ShuffledItems
    remove_magical_key: RemoveMagicalKey
    magic_container_logic: MagicContainerLogic
    spell_shuffle: SpellShuffle
    limit_obscure_locations: LimitObscureLocations
    dark_room_difficulty: DarkRoomDifficulty
    hard_logic_tricks: HardLogicTricks
    hint_giver_percent: HintGiverPercent
    zelda_hint: ZeldaHint

    # Palaces and towns
    randomize_dungeon_locations: RandomizeDungeonLocations
    randomize_dungeon_boss: RandomizeDungeonBoss
    boss_item_locations: BossItemLocations
    randomize_town_locations: RandomizeTownLocations
    randomize_dungeon_tileset: RandomizeDungeonTileset

    # Overworld
    randomize_overworld: RandomizeOverworld
    entrance_shuffle: EntranceShuffle
    entrance_shuffle_preserve_gates: EntranceShufflePreserveGates
    disable_town_tunnels: DisableTownTunnels
    death_mountain_layout: DeathMountainLayout
    maze_island_layout: MazeIslandLayout
    overworld_west_style: OverworldWestStyle
    overworld_east_style: OverworldEastStyle
    overworld_death_mountain_style: OverworldDeathMountainStyle
    overworld_maze_island_style: OverworldMazeIslandStyle
    overworld_climate: OverworldClimate
    overworld_opening: OverworldOpening
    overworld_encounter_scaling: OverworldEncounterScaling

    # Room shuffle
    room_shuffle_type: RoomShuffleType
    room_shuffle_areas: RoomShuffleAreas
    room_shuffle_percent: RoomShufflePercent
    room_shuffle_layout_mode: RoomShuffleLayoutMode
    room_shuffle_connections: RoomShuffleConnections
    room_shuffle_own_pool: RoomShuffleOwnPool
    room_shuffle_non_dungeon_type: RoomShuffleNonDungeonType
    room_shuffle_keep_entrances: RoomShuffleKeepEntrances
    room_shuffle_excluded_regions: RoomShuffleExcludedRegions
    room_shuffle_excluded_rooms: RoomShuffleExcludedRooms

    # Enemies
    enemy_difficulty: EnemyDifficulty
    enemy_randomization_method: EnemyRandomizationMethod
    randomize_enemy_spawners: RandomizeEnemySpawners
    enemy_enigma: EnemyEnigma

    # Other
    stat_variation: StatVariation
    randomize_palette: RandomizePalette
    force_quit_penalty: ForceQuitPenalty
    starting_quest: StartingQuest
    starting_attack_level: StartingAttackLevel
    starting_magic_level: StartingMagicLevel
    starting_life_level: StartingLifeLevel
    kakusu_required_count: KakusuRequiredCount
    kakusu_individual_location_count: KakusuIndividualLocationCount
    crystals_required_count: CrystalsRequiredCount
    death_link: DeathLink


def legacy_slot_data(options) -> Dict[str, Any]:
    """old flat option keys, still read by the game client"""
    items, stats = options.shuffled_items.value, options.stat_variation.value
    return {
        "randomize_pbag_locations": int("pbags" in items),
        "randomize_key_locations": int("small_keys" in items),
        "randomize_allkey_location": int(
            "magical_key" in items and not options.remove_magical_key.value
        ),
        "shuffle_spells_among_wise_men": int(options.spell_shuffle.value == 1),
        "randomize_spell_locations": int(options.spell_shuffle.value == 2),
        "item_location_hints": int(options.hint_giver_percent.value > 0),
        "randomize_level_cost": int("level_cost" in stats),
        "randomize_xp": int("xp" in stats),
        "randomize_spell_cost": int("spell_cost" in stats),
        "randomize_enemy_hp": int("enemy_hp" in stats),
        "randomize_enemy_damage": int("enemy_damage" in stats),
    }


groups = [
    OptionGroup(
        "Items and Spells",
        [
            RandomizeItemLocations,
            ShuffledItems,
            RemoveMagicalKey,
            MagicContainerLogic,
            SpellShuffle,
            LimitObscureLocations,
            DarkRoomDifficulty,
            HardLogicTricks,
            HintGiverPercent,
            ZeldaHint,
        ],
    ),
    OptionGroup(
        "Palaces and Towns",
        [
            RandomizeDungeonLocations,
            RandomizeDungeonBoss,
            BossItemLocations,
            RandomizeTownLocations,
            RandomizeDungeonTileset,
        ],
    ),
    OptionGroup(
        "Overworld",
        [
            RandomizeOverworld,
            EntranceShuffle,
            DisableTownTunnels,
            OverworldClimate,
        ],
    ),
    OptionGroup(
        "Native Overworld",
        [
            OverworldWestStyle,
            OverworldEastStyle,
            OverworldDeathMountainStyle,
            OverworldMazeIslandStyle,
        ],
        start_collapsed=True,
    ),
    OptionGroup(
        "Procedural Overworld",
        [
            DeathMountainLayout,
            MazeIslandLayout,
            EntranceShufflePreserveGates,
            OverworldOpening,
            OverworldEncounterScaling,
        ],
        start_collapsed=True,
    ),
    OptionGroup(
        "Room Shuffle",
        [RoomShuffleType, RoomShuffleAreas, RoomShufflePercent],
    ),
    OptionGroup(
        "Room Shuffle (Advanced)",
        [
            RoomShuffleLayoutMode,
            RoomShuffleConnections,
            RoomShuffleOwnPool,
            RoomShuffleNonDungeonType,
            RoomShuffleKeepEntrances,
            RoomShuffleExcludedRegions,
            RoomShuffleExcludedRooms,
        ],
        start_collapsed=True,
    ),
    OptionGroup(
        "Enemies",
        [
            EnemyDifficulty,
            EnemyRandomizationMethod,
            RandomizeEnemySpawners,
            EnemyEnigma,
        ],
    ),
    OptionGroup(
        "Other",
        [
            StatVariation,
            RandomizePalette,
            ForceQuitPenalty,
            StartingQuest,
            StartingAttackLevel,
            StartingMagicLevel,
            StartingLifeLevel,
            KakusuRequiredCount,
            KakusuIndividualLocationCount,
            CrystalsRequiredCount,
            DeathLink,
        ],
    ),
]

presets = {
    "Vanilla-like": {
        "randomize_item_locations": True,
        "shuffled_items": [],
        "spell_shuffle": "vanilla",
        "limit_obscure_locations": False,
        "dark_room_difficulty": 0,
        "death_link": False,
    },
    "Full Randomizer": {
        "randomize_item_locations": True,
        "shuffled_items": ["pbags", "small_keys"],
        "spell_shuffle": "anywhere",
        "randomize_dungeon_locations": True,
        "randomize_dungeon_boss": True,
        "randomize_town_locations": True,
        "limit_obscure_locations": True,
        "dark_room_difficulty": 2,
        "death_link": False,
    },
    "Gentle Procedural": {
        "randomize_item_locations": True,
        "randomize_overworld": "procedural",
        "overworld_opening": "wide",
        "overworld_encounter_scaling": False,
        "entrance_shuffle": "vanilla",
        "death_mountain_layout": "vanilla",
        "maze_island_layout": "vanilla",
        "overworld_climate": "classic",
    },
    "Wild Procedural": {
        "randomize_item_locations": True,
        "shuffled_items": ["pbags"],
        "randomize_overworld": "procedural",
        "overworld_opening": "tight",
        "overworld_encounter_scaling": True,
        "entrance_shuffle": "caves",
        "entrance_shuffle_preserve_gates": True,
        "death_mountain_layout": "scattered",
        "maze_island_layout": "scattered",
        "randomize_town_locations": True,
        "randomize_dungeon_locations": True,
        "overworld_climate": "classic",
    },
}
