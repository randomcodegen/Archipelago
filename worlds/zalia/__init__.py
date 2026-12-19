import json
from typing import ClassVar, Dict, Any, Type, List
from BaseClasses import ItemClassification as ItemClass, Tutorial
from Options import PerGameCommonOptions
from worlds.AutoWorld import World, WebWorld

from . import Options, Items, Locations
from .Constants import *


class ZALiAWeb(WebWorld):
    theme = "grass"
    setup_en = Tutorial(
        "Multiworld Setup Guide",
        "A guide to setting up ZALiA for Archipelago multiworld.",
        "English",
        "setup_en.md",
        "setup/en",
        ["Rando"],
    )
    overworld_en = Tutorial(
        "Overworld Guide",
        "Vanilla, native and procedural maps, plus cave shuffle.",
        "English",
        "overworld.md",
        "overworld/en",
        ["Rando"],
    )
    room_shuffle_en = Tutorial(
        "Room Shuffle Guide",
        "How dungeon, town and wilderness rooms get shuffled.",
        "English",
        "room_shuffle.md",
        "room_shuffle/en",
        ["Rando"],
    )
    tutorials = [setup_en, overworld_en, room_shuffle_en]
    options_presets = Options.presets
    option_groups = Options.groups


class ZALiAWorld(World):
    game = GAME_NAME
    web = ZALiAWeb()
    required_client_version = (0, 6, 8)
    explicit_indirect_conditions = False

    topology_present = False
    ut_can_gen_without_yaml = True

    item_name_to_id = {
        key: value.code
        for key, value in (Items.item_dict.items() - Items.item_dict_events.items())
    }
    location_name_to_id = {
        key: value.code
        for key, value in (
            Locations.location_dict.items() - Locations.location_dict_events.items()
        )
    }

    item_name_groups = {
        "Tools": {key for key in Items.item_dict_tools.keys()},
        "Spells": {key for key in Items.item_dict_spells.keys()},
        "Skills": {key for key in Items.item_dict_skills.keys()},
        "Keys": {key for key in Items.item_dict_keys.keys()},
        "Containers": {key for key in Items.item_dict_useful.keys()},
        "Crystals": {key for key in Items.item_dict_crystals.keys()},
        "Filler": {key for key in Items.item_dict_filler.keys()},
    }

    options_dataclass: ClassVar[Type[PerGameCommonOptions]] = Options.ZALiAOptions
    options: Options.ZALiAOptions

    def __init__(self, multiworld, player: int):
        super().__init__(multiworld, player)
        # Universal Tracker regen: reuse the original seed from slot data

        import random

        passthrough = getattr(multiworld, "re_gen_passthrough", {}).get(GAME_NAME, None)
        if isinstance(passthrough, dict):
            self._ut_seed = passthrough.get("ut_seed", 0)
        elif passthrough is not None:
            self._ut_seed = passthrough
        else:
            self._ut_seed = self.random.getrandbits(64)
        self.random = random.Random(self._ut_seed)

    def _restore_options_from_slot_data(self, slot_data: Dict[str, Any]) -> None:
        """Overwrite this world's options with the values recorded in slot_data.
        Required for Universal Tracker."""
        option_hints = self.options_dataclass.type_hints
        for key, value in slot_data.items():
            opt_type = option_hints.get(key)
            if opt_type is not None:
                setattr(self.options, key, opt_type.from_any(value))

    @staticmethod
    def interpret_slot_data(slot_data: Dict[str, Any]) -> Dict[str, Any]:
        """Pass server slot data to generate_early"""
        return slot_data

    def generate_early(self) -> None:
        # Universal Tracker regen: restore the seed's options
        passthrough = getattr(self.multiworld, "re_gen_passthrough", {}).get(
            GAME_NAME, None
        )
        if isinstance(passthrough, dict):
            self._restore_options_from_slot_data(passthrough)

        level = self.options.starting_magic_level.value
        self.spell_mp_pieces = {
            spell: pieces
            for spell, (costs, cap) in SPELL_MP_COSTS.items()
            if self.options.magic_container_logic.value
            and (pieces := spell_mp_pieces(min(cap, costs[level - 1])))
        }

        from .Overworld import prepare_world as prepare_overworld

        prepare_overworld(self)
        from .RoomShuffle import prepare_world

        prepare_world(self)

        # Town shuffle
        self.town_position: dict = {t: t for t in TOWN_POSITIONS}
        if (
            self.options.randomize_town_locations.value
            and self.options.randomize_overworld.value != 2
        ):
            # Bulblin is fixed (not in SHUFFLE_TOWNS)
            shuffled = list(SHUFFLE_TOWNS)
            self.random.shuffle(shuffled)
            for pos, town in zip(SHUFFLE_TOWNS, shuffled):
                self.town_position[town] = pos

        # Old Kasuto's invisible enemies need CROSS

        self.town_needs_cross: set = {self.town_position["Old Kasuto"]}

        # town → parent region of the position it occupies
        self.town_to_parent: dict = {
            town: TOWN_POSITION_PARENT[pos] for town, pos in self.town_position.items()
        }

        # Build dungeon → parent region mapping

        positions = list(DUNGEON_POSITION_PARENT.keys())
        shuffled_dungeons = list(positions)
        if (
            self.options.randomize_dungeon_locations.value
            and self.options.randomize_overworld.value != 2
        ):
            self.random.shuffle(shuffled_dungeons)
        self.dungeon_to_parent = {
            dungeon: DUNGEON_POSITION_PARENT[pos]
            for dungeon, pos in zip(positions, shuffled_dungeons)
        }
        # content→position palace layout
        self.dungeon_position = dict(zip(positions, shuffled_dungeons))
        if isinstance(passthrough, dict):
            recorded = passthrough.get("dungeon_position")
            if isinstance(recorded, str):
                try:
                    recorded = json.loads(recorded)
                except (TypeError, ValueError):
                    recorded = None
            if (
                isinstance(recorded, dict)
                and set(recorded) == set(positions)
                and all(isinstance(position, str) for position in recorded.values())
                and set(recorded.values()) == set(positions)
            ):
                self.dungeon_position = dict(recorded)
                self.dungeon_to_parent = {
                    dungeon: DUNGEON_POSITION_PARENT[position]
                    for dungeon, position in recorded.items()
                }

        # Rauru Pass version currently fixed to 3
        self.ruaru_pass_version: int = 3

        # Spell-sequence puzzles
        self.spell_sequences: Dict[str, List[str]] = self._generate_spell_sequences()

        # Individual Kakusu checks: pick a RANDOM subset of the 12
        _kakusu_count = min(
            max(self.options.kakusu_individual_location_count.value, 0),
            len(KAKUSU_LOCATION_NAMES),
        )
        self.kakusu_selected_indices: List[int] = sorted(
            self.random.sample(range(1, len(KAKUSU_LOCATION_NAMES) + 1), _kakusu_count)
        )

    # spell sequence puzzles, as in the game: a fixed anchor spell plus picks from these groups
    _SPELL_SEQ_COUNT: int = 3
    _SPELL_SEQ_GROUP1 = (SPELL_PROTECT, SPELL_JUMP, SPELL_FIRE)
    _SPELL_SEQ_GROUP2 = (SPELL_HEAL, SPELL_FAIRY)
    _SPELL_SEQ_GROUP3 = (SPELL_REFLECT, SPELL_ENIGMA)
    # "01": Kings Tomb, "02": Carock 2, "03": Kasuto Cemetery
    _SPELL_SEQ_ANCHORS = {"01": SPELL_REFLECT, "02": SPELL_ENIGMA, "03": SPELL_ENIGMA}

    def _generate_spell_sequences(self) -> Dict[str, List[str]]:
        count = self._SPELL_SEQ_COUNT
        sequences: Dict[str, List[str]] = {}
        for key, anchor in self._SPELL_SEQ_ANCHORS.items():
            g1 = list(self._SPELL_SEQ_GROUP1)
            g2 = list(self._SPELL_SEQ_GROUP2)
            g3 = list(self._SPELL_SEQ_GROUP3)
            self.random.shuffle(g1)
            self.random.shuffle(g2)
            self.random.shuffle(g3)
            seq = [anchor]
            if count > 1:
                seq.append(g1[0])
            if count > 2:
                seq.append(g2[0])
            if count > 3:
                seq.append(g1[1] if key in ("01", "02") else g3[0])
            self.random.shuffle(seq)
            sequences[key] = seq
        return sequences

    def create_regions(self) -> None:
        from .Regions import create_regions

        create_regions(self, self.player)

    def create_items(self) -> None:
        items_made: int = 0
        preplaced_count: int = 0

        keys_to_preplace = set()
        preplace_allkey = False
        spells_to_preplace = {}

        is_quest2 = (
            self.options.starting_quest.value == Options.StartingQuest.option_quest_2
        )

        for item_name, item_data in Items.item_dict.items():
            if item_data.code is None:
                continue
            if item_name in (ITEM_MASK, ITEM_BOTTLE, SPELL_SUMMON) and not is_quest2:
                # These are only used by the quest-2 route and ending.
                continue
            if item_name in Items.item_dict_crystals:
                # Crystals are force-locked to their palace boss locs
                preplaced_count += item_data.count
                continue
            if (
                item_name in Items.item_dict_keys
                and "small_keys" not in self.options.shuffled_items.value
            ):
                keys_to_preplace.add(item_name)
                preplaced_count += item_data.count
                continue
            if item_name == ITEM_KEY:
                if self.options.remove_magical_key.value:
                    self.multiworld.itempool.append(self.create_item(FILLER_ITEM_PBAG))
                    items_made += 1
                    continue
                if "magical_key" not in self.options.shuffled_items.value:
                    preplace_allkey = True
                    preplaced_count += 1
                    continue
            if (
                item_name in Items.item_dict_spells
                and self.options.spell_shuffle.value
                != Options.SpellShuffle.option_anywhere
            ):
                spells_to_preplace[item_name] = item_data
                preplaced_count += item_data.count
                continue
            for i in range(item_data.count):
                self.multiworld.itempool.append(self.create_item(item_name))
                items_made += 1
            for i in range(item_data.count_extra):
                self.multiworld.itempool.append(self.create_item(item_name))
                items_made += 1

        if "small_keys" not in self.options.shuffled_items.value:
            self._preplace_keys(keys_to_preplace)
        if preplace_allkey:
            preplaced_count = self._preplace_allkey(preplaced_count)

        if self.options.spell_shuffle.value != Options.SpellShuffle.option_anywhere:
            preplaced_count = self._preplace_spells(spells_to_preplace, preplaced_count)

        location_count = sum(
            1
            for loc in self.multiworld.get_locations(self.player)
            if loc.address is not None
        )
        junk_count = location_count - items_made - preplaced_count

        for i in range(junk_count):
            self.multiworld.itempool.append(
                self.create_item(self.get_filler_item_name())
            )

        # only the MP pieces that Fairy or Thunder need stay progression
        needed = max(self.spell_mp_pieces.values(), default=0)
        pieces = [
            item
            for item in self.multiworld.itempool
            if item.player == self.player and item.name == ITEM_CONTAINER_MP
        ]
        for item in pieces[needed:]:
            item.classification = ItemClass.useful

    def _preplace_keys(self, key_names: set) -> None:
        palace_key_map = {
            "P1": KEY_PARAPA,
            "P2": KEY_MIDORO,
            "P3": KEY_ISLAND,
            "P4": KEY_MAZE,
            "P5": KEY_SEA,
            "P6": KEY_THREE_EYE,
        }
        for region in self.multiworld.get_regions(self.player):
            for loc in region.locations:
                if loc.address is None:
                    continue
                for prefix, key_name in palace_key_map.items():
                    if loc.name.startswith(prefix + " Key") and key_name in key_names:
                        item = self.create_item(key_name)
                        loc.place_locked_item(item)
                        break

    def _preplace_allkey(self, preplaced_count: int) -> int:
        """Place AllKey at its vanilla location: Great Palace SKELETON KEY room.
        Returns updated preplaced_count (reduces by 1 if location missing)."""
        loc_name = "Great Palace Item location (SKELETON KEY)"
        try:
            loc = self.multiworld.get_location(loc_name, self.player)
        except KeyError:
            # loc missing: AllKey becomes a normal pool item.
            self.multiworld.itempool.append(self.create_item(ITEM_KEY))
            return preplaced_count
        item = self.create_item(ITEM_KEY)
        loc.place_locked_item(item)
        return preplaced_count

    def _preplace_spells(self, spell_items: dict, preplaced_count: int) -> int:
        spell_names = [name for name in SPELL_TO_TOWN if name in spell_items]
        town_names = [SPELL_TO_TOWN[name] for name in spell_names]
        if self.options.spell_shuffle.value == Options.SpellShuffle.option_wise_men:
            # Wiseman requires jump to access in Nabooru
            _WISEMAN_REQUIRED_SPELLS = {"Nabooru": {SPELL_JUMP}}
            # Keep Summon fixed at the Bulblin wise-man (quest 2)
            _free = [i for i, t in enumerate(town_names) if t != "Bulblin"]
            _towns = [town_names[i] for i in _free]

            def _self_stranded(assignment) -> bool:
                return any(
                    spell_names[_i] in _WISEMAN_REQUIRED_SPELLS.get(_t, ())
                    for _i, _t in zip(_free, assignment)
                )

            for _ in range(100):
                self.random.shuffle(_towns)
                if not _self_stranded(_towns):
                    break

            for _a in range(len(_free)):
                if spell_names[_free[_a]] not in _WISEMAN_REQUIRED_SPELLS.get(
                    _towns[_a], ()
                ):
                    continue
                for _b in range(len(_free)):
                    if _b == _a:
                        continue
                    if spell_names[_free[_a]] not in _WISEMAN_REQUIRED_SPELLS.get(
                        _towns[_b], ()
                    ) and spell_names[_free[_b]] not in _WISEMAN_REQUIRED_SPELLS.get(
                        _towns[_a], ()
                    ):
                        _towns[_a], _towns[_b] = _towns[_b], _towns[_a]
                        break

            for _i, _t in zip(_free, _towns):
                town_names[_i] = _t
        for spell_name, town_name in zip(spell_names, town_names):
            loc_name = f"_Spell_Location_{town_name.replace(' ', '_')}"
            try:
                loc = self.multiworld.get_location(loc_name, self.player)
            except KeyError:
                # Spell loc missing from data, add to pool instead
                self.multiworld.itempool.append(self.create_item(spell_name))
                continue
            item = self.create_item(spell_name)
            loc.place_locked_item(item)
        return preplaced_count

    def create_item(self, name: str) -> Items.ZALiAItem:
        item = Items.item_dict[name].create_item(self.player)
        # Bottle: useful in Quest 1, progression in Quest 2
        if (
            name == ITEM_BOTTLE
            and self.options.starting_quest.value
            == Options.StartingQuest.option_quest_2
        ):
            item.classification = ItemClass.progression
        if name == ITEM_CONTAINER_MP and getattr(self, "spell_mp_pieces", None):
            item.classification = ItemClass.progression
        return item

    # a spell only counts once there is enough max MP to cast it, so every rule sees that
    def collect_item(self, state, item, remove=False):
        name = super().collect_item(state, item, remove)
        if name in getattr(self, "spell_mp_pieces", {}):
            return name + OWNED_SPELL
        return name

    def collect(self, state, item) -> bool:
        changed = super().collect(state, item)
        if changed:
            self._update_castable(state)
        return changed

    def remove(self, state, item) -> bool:
        changed = super().remove(state, item)
        if changed:
            self._update_castable(state)
        return changed

    def _update_castable(self, state) -> None:
        items = state.prog_items[self.player]
        for spell, pieces in getattr(self, "spell_mp_pieces", {}).items():
            if items[spell + OWNED_SPELL] and items[ITEM_CONTAINER_MP] >= pieces:
                items[spell] = 1
            else:
                items.pop(spell, None)

    def get_filler_item_name(self) -> str:
        filler_list = list(Items.item_dict_filler.keys())
        return self.random.choice(filler_list)

    def set_rules(self):
        from .Rules import set_rules

        set_rules(self)
        if self.options.randomize_overworld.value == 2:
            from .Overworld import apply_procedural_rules

            apply_procedural_rules(self)
        elif (
            self.room_shuffle_settings["room_shuffle_type"]
            and self.room_shuffle_settings["room_shuffle_percent"]
        ):
            from .RoomLogic import validate_and_apply

            validate_and_apply(self)

    @classmethod
    def stage_write_spoiler(cls, multiworld, spoiler_handle):
        from .OverworldProgression import write_progression_spoilers

        write_progression_spoilers(multiworld, spoiler_handle)

    def extend_hint_information(self, hint_data: Dict[int, Dict[int, str]]) -> None:
        """Attach "<content> @ <tile>" context to relocated palace/dungeon and town checks.
        This is the hint-tab counterpart to the UT region relabel in Rules.set_rules.
        """
        from .Regions import INTERIOR_TOWN_LOCATIONS

        info: Dict[int, str] = {}

        if getattr(self, "room_nodes", None):
            from .RoomLogic import anchor_region, PALACES

            inverse = {v: k for k, v in self.room_layout.items()}
            for loc in self.multiworld.get_locations(self.player):
                if loc.address is None or not loc.parent_region.name.startswith(
                    ("RoomItem:", "RoomEvent:")
                ):
                    continue
                rid = loc.parent_region.name.split(":")[1]
                position = inverse.get(rid, rid)
                room = self.room_catalog["rooms"][position]
                context = anchor_region(self, room)
                if room["area"] in PALACES:
                    tile = self.dungeon_position.get(context, context)
                    if tile != context:
                        context += " @ " + tile
                info[loc.address] = context + ": " + position
            hint_data[self.player] = info
            return

        # Palaces: label every check in a relocated palace
        for content_region in self.dungeon_to_parent:
            tile = self.dungeon_position.get(content_region)
            if tile is None or tile == content_region:
                continue  # palace on its home tile
            label = f"{content_region} @ {tile}"
            for loc in self.multiworld.get_region(
                content_region, self.player
            ).locations:
                if loc.address is not None:
                    info[loc.address] = label

        # Towns: label only the moved interiors
        content_at = {pos: content for content, pos in self.town_position.items()}
        for position, content in content_at.items():
            if content == position:
                continue  # town on its home tile
            label = f"{content} @ {position}"
            tile_region = self.multiworld.get_region(
                TOWN_TO_REGION[position], self.player
            )
            for loc in tile_region.locations:
                if loc.address is not None and loc.name in INTERIOR_TOWN_LOCATIONS:
                    info[loc.address] = label

        if info:
            hint_data[self.player] = info

    def fill_slot_data(self) -> Dict[str, Any]:
        slot_data = self.options.as_dict(
            "death_link",
            "randomize_item_locations",
            "shuffled_items",
            "remove_magical_key",
            "magic_container_logic",
            "spell_shuffle",
            "stat_variation",
            "limit_obscure_locations",
            "dark_room_difficulty",
            "hard_logic_tricks",
            "zelda_hint",
            "hint_giver_percent",
            "enemy_difficulty",
            "enemy_randomization_method",
            "randomize_enemy_spawners",
            "enemy_enigma",
            "randomize_palette",
            "randomize_dungeon_tileset",
            "randomize_dungeon_locations",
            "randomize_dungeon_boss",
            "boss_item_locations",
            "randomize_town_locations",
            "randomize_overworld",
            "death_mountain_layout",
            "maze_island_layout",
            "entrance_shuffle",
            "entrance_shuffle_preserve_gates",
            "overworld_west_style",
            "overworld_east_style",
            "overworld_death_mountain_style",
            "overworld_maze_island_style",
            "overworld_climate",
            "overworld_opening",
            "overworld_encounter_scaling",
            "force_quit_penalty",
            "starting_quest",
            "starting_attack_level",
            "starting_magic_level",
            "starting_life_level",
            "kakusu_required_count",
            "kakusu_individual_location_count",
            "crystals_required_count",
        )
        slot_data.update(Options.legacy_slot_data(self.options))
        from .RoomShuffle import options_as_slot_data

        slot_data.update(options_as_slot_data(self.options))
        from .RoomShuffle import layout_slot_data

        slot_data.update(layout_slot_data(self))
        slot_data["overworld_layout"] = self.overworld_json

        # Store seed for UT re-gen passthrough
        slot_data["ut_seed"] = self._ut_seed
        # Legacy seed for game-side gen (matches GML rando)
        slot_data["seed"] = (self.multiworld.seed + self.player) & 0xFFFFFFFF

        # Lets the client verify its live loc table
        slot_data["location_data_checksum"] = Locations.LOCATION_DATA_CHECKSUM

        # which catalog locations exist in this seed, as hex. each digit holds 4, lowest bit first
        _created_offsets = {
            loc.address - BASE_ID
            for loc in self.multiworld.get_locations(self.player)
            if loc.address is not None and loc.address >= BASE_ID
        }
        _catalog_size = max(
            (
                location_id - BASE_ID + 1
                for location_id in self.location_name_to_id.values()
            ),
            default=0,
        )
        _hex_digits = "0123456789abcdef"
        _created_nibbles = []
        for _nibble_start in range(0, _catalog_size, 4):
            _nibble = 0
            for _bit in range(4):
                if _nibble_start + _bit in _created_offsets:
                    _nibble |= 1 << _bit
            _created_nibbles.append(_hex_digits[_nibble])
        slot_data["location_manifest_version"] = 2
        slot_data["location_catalog_size"] = _catalog_size
        slot_data["created_location_bits"] = "".join(_created_nibbles)

        from .MapLogic import export_map_logic, serialize_map_logic

        slot_data["map_logic"] = serialize_map_logic(export_map_logic(self))
        from .MapMarkers import export_map_markers

        markers = export_map_markers(self)
        if markers is not None:
            slot_data["map_markers"] = json.dumps(markers, separators=(",", ":"))

        # the game has no location records for the 7 boss checks, so send their ids
        slot_data["boss_item_location_ids"] = json.dumps(
            {
                str(dungeon_num): self.location_name_to_id[location_name]
                for dungeon_num, location_name in enumerate(
                    PALACE_BOSS_ITEM.values(), start=1
                )
            }
        )

        # Expose dynamically-generated mappings for tracker logic
        slot_data["town_position"] = json.dumps(self.town_position)
        slot_data["town_to_parent"] = json.dumps(self.town_to_parent)
        slot_data["dungeon_to_parent"] = json.dumps(self.dungeon_to_parent)
        # dungeon_position is content→position mapping
        slot_data["dungeon_position"] = json.dumps(self.dungeon_position)
        slot_data["town_needs_cross"] = json.dumps(list(self.town_needs_cross))
        slot_data["ruaru_pass_version"] = self.ruaru_pass_version

        # Spell-sequence puzzles
        slot_data["spell_sequences"] = json.dumps(
            {key: "|".join(seq) for key, seq in self.spell_sequences.items()}
        )

        # Which of the 12 Gold Slimes (by fixed 1..12 index) were randomly picked
        slot_data["kakusu_selected_indices"] = json.dumps(
            {str(i): 1 for i in self.kakusu_selected_indices}
        )
        slot_data["kakusu_location_ids"] = json.dumps(
            {
                str(i + 1): self.location_name_to_id[name]
                for i, name in enumerate(KAKUSU_LOCATION_NAMES)
            }
        )

        # Zelda's hint (zelda_hint option) reveals one target
        _zelda_target = {1: ITEM_FLUTE, 2: ITEM_KEY, 3: SPELL_JUMP}.get(
            self.options.zelda_hint.value
        )
        if _zelda_target is not None:
            for loc in self.multiworld.get_locations():
                if (
                    loc.item is not None
                    and loc.item.player == self.player
                    and loc.item.name == _zelda_target
                ):
                    slot_data["zelda_hint_item"] = _zelda_target
                    slot_data["zelda_hint_location"] = loc.name
                    slot_data["zelda_hint_player"] = loc.player
                    # id in the location's own world. other worlds are hinted via CreateHints
                    slot_data["zelda_hint_location_id"] = loc.address
                    break

        return slot_data
