# How it works

`python3 -m modshuttle` starts a small web server and opens the page. Each file starts with a longer explanation.

| File | What it does |
|---|---|
| `server.py` | the page's server, the PS4 library, load order, profiles, Apply |
| `page.html` | the page |
| `config.py` | settings, and the key for other devices |
| `window.py` | the window of its own, and stopping when it is closed |
| `archive.py` | opening downloads safely, FTP connection |
| `ps4.py` | copying to the PS4, GoldHEN's AFR folder |
| `re_engine.py` | RE Engine mods → a pak the PS4 game reads |
| `unreal.py` | sound, video and text in Unreal `.pak` files, and loose files |
| `unreal_assets.py` | Unreal models and pictures (`.utoc` + `.ucas`), for PS4 and PS5 |
| `old_data.py` | mods for the old game's data inside one remaster |
| `ps5.py`, `ps5_mods.py` | mods over an unpacked PS5 game, through ps5upload |

## Files in `modshuttle/data`

- `kinds-<ID>.bin.gz`: per file of one game half a checksum of its name, and one letter for what it is (armour, menu, sound).
- `old-data-<ID>.json`: checksums of the parts where the PC and PS4 versions of one game differ.

Neither holds file names or data of a game.

## A list of file names for RE Engine games

Loose files work without it. A mod that is one packed `.pak` holds only checksums of names, so ModShuttle needs a list of the
game's file names to translate them. Press **Get the list and convert** on the mod: it downloads the list from the
[REE.PAK.Tool](https://github.com/Ekey/REE.PAK.Tool) project to your settings folder (Windows: `%APPDATA%\ModShuttle`, Linux:
`~/.config/modshuttle`). Once per game. `LIST_FOR` in `re_engine.py` says which games it knows; please send in missing ones.

Only Monster Hunter Rise (CUSA34119) has been tried on a real console. For the other games opening the mod is tested, the result in the game is not.

Unreal games don't need a list: ModShuttle reads the names from the game itself while it runs.

## ps5upload in a container

ps5upload reads the files itself, so it must be able to open the folder where ModShuttle puts them. On one PC that is
automatic. When it runs in a container, share a folder with it and fill in both paths under Settings → More.
