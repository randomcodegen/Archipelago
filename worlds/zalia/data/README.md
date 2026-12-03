# ZALiA data files

Data the apworld reads at generation.  
All of it is exported from the game project(`ZALiA_ap`).  
Never edit these by hand: IDs come from the order in the game, and a mismatch silently breaks seeds.

| File | What it holds | How to refresh |
|---|---|---|
| `zalia_data.json` | Items, spells, skills, towns and every location. AP IDs follow the location numbers | Run the game in debug mode in GameMaker:Studio 1.4, call `dev_ap_export_data()` after the randomizer data is set up, then copy `%LOCALAPPDATA%\ZALiA\ap_export_data.json` here as `zalia_data.json`. |
| `room_logic.json` | Room rules and connections for room shuffle | `python tools/export_ap_room_logic.py --install` in the game project. |
| `overworld.json` | The vanilla overworld map | `python tools/export_ap_overworld.py` in the game project, then copy `build/overworld_stage/overworld.json` here. |
| `procedural_overworld.json` | Inputs for procedural maps | `python tools/export_procedural_catalog.py` in the game project, then copy `build/procedural_integration/data/procedural_overworld.json` here. |
