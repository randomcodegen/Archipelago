# ZALiA (Zelda Again: Link is Adventuresome)

ZALiA with Archipelago built in.

Use a seed made with the current ZALiA APWorld. The game refuses older seeds and tells you why.

## Features

- Connects directly, no separate client needed
- In-game console (F1) for connecting, chat and hints
- In-game Archipelago messages, item types and check markers on the map
- Hint givers and an optional Zelda hint
- Towns, palaces, bosses, spells, keys and other settings come from your seed
- Optional new overworlds, shuffled cave entrances and shuffled rooms
- Optional checks for bosses and for each Gold Slime (Kakusu)
- DeathLink
- Universal Tracker support without a YAML

## Game Options

### Item Options

- **randomize_item_locations** — Shuffle main items, quest items, maps, container pieces and 1-Up Dolls (default: on)
- **randomize_pbag_locations** — Shuffle P-Bags too (default: off)
- **randomize_key_locations** — Shuffle the six palaces' small keys. Off keeps each key in its own palace (default: off)
- **randomize_allkey_location** — Shuffle the Magical Key. Off keeps it in the Great Palace (default: off)
- **limit_obscure_locations** — Progression items are less likely at out-of-the-way spots (default: off)
- **dark_room_difficulty** — When dark rooms need Candle or Fire: 0 = all of them, 1 = only the harder ones, 2 = none (default: 0)
- **hard_logic_tricks** — Logic may expect tricky moves, like crossing fire pillars or breaking blocks without the usual items (default: off)
- **item_location_hints** — Marked NPCs and objects give hints (default: on)
- **zelda_hint** — Zelda tells you where an item is: none, Flute, Magical Key or Jump (default: none)
- **hint_giver_percent** — How many hint givers give a useful hint, in percent (0-100, default: 25)

### Spell Options

- **shuffle_spells_among_wise_men** — Wise Men teach each other's spells (default: off)
- **randomize_spell_locations** — Spells can be anywhere. Overrides the option above (default: off)
- **randomize_spell_cost** — Spell MP costs change by -25% to +10% (default: on)

### Dungeon Options

- **room_shuffle_type** — Shuffle the rooms inside palaces, towns and caves: off, within_dungeon, across_dungeons or global (default: off).  
The other `room_shuffle_*` options fine-tune it, see the [Room Shuffle Guide](room_shuffle.md).
- **randomize_dungeon_locations** — The seven Quest 1 palaces swap places on the map (default: off)
- **randomize_dungeon_boss** — The six crystal bosses swap palaces (default: off)
- **boss_item_locations** — Each crystal boss and Thunderbird drops a check (default: off)
- **randomize_town_locations** — The eight Quest 1 towns swap places on the map (default: off)
- **randomize_dungeon_tileset** — Palaces get random original or custom graphics (default: off)

### Overworld Options

- **randomize_overworld** — vanilla, native (new terrain, same continents) or procedural (new continents) (default: vanilla). See the [Overworld Guide](overworld.md).

### Enemy Options

- **enemy_difficulty** — How tough random enemies can be (1-4, default: 1)
- **enemy_randomization_method** — Vanilla, Random Spawns or Random Types (default: Vanilla)
- **randomize_enemy_spawners** — Move enemy spawners and change what drop spawners make (default: off)
- **enemy_enigma** — Enigma turns enemies into random enemies instead of Blue Slimes (default: off)
- **randomize_enemy_hp** — Enemy HP changes by -25% to +25% (default: off)
- **randomize_enemy_damage** — Enemy damage changes by -25% to +25% (default: off)

### Other Options

- **randomize_level_cost** — Level-up costs change by -25% to +25% (default: on)
- **randomize_xp** — Enemy and P-Bag XP changes by -25% to +25% (default: on)
- **randomize_palette** — Random colors. You can still change them in-game (default: off)
- **force_quit_penalty** — Forcing a game over (hold LT+RT+SELECT, or Esc) to warp costs 75% of your XP. Losing all lives always does (default: on)
- **starting_quest** — Quest 1 or Quest 2 (default: Quest 1)
- **starting_attack_level**, **starting_magic_level**, **starting_life_level** — Starting levels. Logic ignores them (1-9, default: 1)
- **kakusu_required_count** — Gold Slimes needed for the Kakusu reward (0-12, default: 7)
- **kakusu_individual_location_count** — How many Gold Slimes are checks of their own (0-12, default: 0)
- **crystals_required_count** — Crystals needed to enter the Great Palace, and for the Quest 2 goal (0-6, default: 6)

### Presets

- **Vanilla-like** and **Full Randomizer**
- **Gentle Procedural** — new map, Death Mountain and Maze Island as usual, many early checks
- **Wild Procedural** — new map, scattered Death Mountain and Maze Island, shuffled caves, towns and palaces, few early checks, tougher West encounters

## Items

- **Major items:** Candle, Glove, Raft, Boots, Flute, Cross, Hammer, Bracelet, Mirror, Flower, Book, Meat, Shield, Magical Key (AllKey), Pendant, Sword, Trophy, Ring, Mask, Note, Map (Nabooru), Map (New Kasuto), Child, Rescue Fairy, Bottle
- **Spells:** Shield, Jump, Heal, Fairy, Fire, Reflect, Enigma, Thunder, Summon (Quest 2 only)
- **Skills:** Stab Down, Stab Up
- **Palace items:** small keys (3 to 6 per crystal palace), six crystals (each always at its boss)
- **Useful:** Heart and Magic container pieces (four make a container), 1-Up Dolls
- **Filler:** P-Bags

## What You Need Where

These are the rules on the vanilla map. Light means Candle or Fire. dark_room_difficulty 1 drops it
for easy dark rooms, 2 for all of them.

### West and Death Mountain

- Rauru Pass and Rauru Cave: Glove or Bracelet
- Jump Cave: Jump, and light (easy dark room)
- Mido: Hammer for the boulder, or Fire for the Fire Cave route
- Saria Bridge: Note, or Jump and Fairy
- Death Mountain, from any side: light (hard dark room)
- Midoro Field to Royal Cemetery: Hammer

### East

- Crossing to East: Raft
- North Islands: Raft, Hammer, and Jump or Fairy
- Kasuto Area: Flute, or Bracelet and Boots
- Ruto Mountains: Jump. The ruins also need Stab Down or Fairy, and light (easy dark room)
- Valley of Death: Cross, and Jump or Fairy (not needed with hard_logic_tricks)
- Maze Island: Stab Down
- Dragmire (Quest 2): Cross, Boots and Raft

### Palaces

When palaces swap places, needs split in two. What it takes to reach a spot on the map
stays with that spot. What it takes to clear a palace goes with the palace.

To reach the spot:

- Parapa: light (easy dark room)
- Midoro: nothing
- Island: Fairy, Jump, and light (easy dark room)
- Maze Island: Stab Down
- Palace on the Sea: Boots
- Three Eye Rock: Flute
- Great Palace: Cross, Jump or Fairy (not needed with hard_logic_tricks), light (hard dark room), and access to Kasuto Area

To clear the palace (key counts apply when keys are shuffled):

- Parapa: light (hard dark room), 3 keys
- Midoro: Glove, light (hard dark room), 4 keys
- Island: Glove, Stab Down, 4 keys
- Maze Island: Reflect, 6 keys
- Palace on the Sea: Fairy, 5 keys
- Three Eye Rock: Glove, Jump, Stab Down, Fairy, 6 keys
- Great Palace: the required crystals

The Magical Key counts as every small key.

## Goal

- **Quest 1:** Finish the Great Palace.
- **Quest 2:** Defeat Ganon in Dragmire Tower. You also need Bottle, Summon, Magical Key, Glove, Stab Down and the required crystals.
