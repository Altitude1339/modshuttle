# What does not work

Most PC mods you find will **not** work on a console. This page says which ones, so you don't lose an evening on them.
ModShuttle checks a download when you add it and gives the reason when it can't be used.

Three kinds of "no":

- **Never** – the mod needs something only a PC has.
- **Not yet** – ModShuttle can't do it; somebody could teach it.
- **Seen** – it was tried on a real console and failed.

## Never: programs for Windows

A console can't run Windows programs, and a jailbreak doesn't change that. Mods in this group hook into the PC version of a game.

| Mod needs or contains | How you see it |
|---|---|
| REFramework (RE Engine games) | a `reframework` or `autorun` folder, `.lua` scripts, `dinput8.dll` |
| UE4SS (Unreal games) | a `ue4ss` folder, `scripts/main.lua`, `xinput1_3.dll`, `dwmapi.dll` |
| Reloaded II | a `ModConfig.json` |
| BepInEx, MelonLoader (Unity games) | folders with those names, `winhttp.dll` |
| ReShade, ENB, DirectX and upscaler add-ons | `dxgi.dll`, `d3d11.dll`, `.fx`, `.addon64` |
| Script extenders, ASI loaders, trainers | `.asi`, `.dll`, `.exe` |
| Cheat Engine tables | `.ct` |

Some downloads contain both a program and normal game files. **Try anyway** leaves the program out and converts the rest.
The mod may then do nothing, or hang the game.

A mod page that says "install with Fluffy Mod Manager" or "with Vortex" is fine: that is only how it is installed on a PC.

## Never: made for one exact PC file

- Patches (`.xdelta`, `.bps`, `.ips`, `.ppf`): they need the PC file they were made from.
- Save games. They are not mods, and a console save belongs to a user.
- Mods for another version of the game. File formats change with game updates.

## Not yet

| What | Why |
|---|---|
| Pictures (`.tex`) in RE Engine games other than Monster Hunter Rise (CUSA34119) | every game has its own picture version, and only this one was compared |
| Unreal materials, maps, blueprints | can hold programs for the PC's graphics card; the author has to build them for the console |
| Unreal `.uasset` files loose or inside a plain `.pak` | only `.pak` + `.ucas` + `.utoc` sets are understood |
| Unreal Engine 5 containers | another form than Unreal 4.27 |
| Older Unreal games on the PS5 (`.pak` only) | the PS5 page needs all three files |
| Locked (encrypted) mods with models or pictures | they can't be opened, so they can't be converted. A locked mod with only text can work |
| Unity `.assets` / `.bundle`, Bethesda `.esp` / `.bsa`, loose `.dds` pictures | no converter |
| Pictures with an unusual pixel format or size | the console's order for them is not known here |
| Unreal models and pictures on the PS4, for a game nobody compared yet | refused unless you choose **Try anyway** |
| New sounds in another format, or another number of sounds, than the game has | the game would read them wrongly |
| Games that only accept signed packs | a changed pack is refused by the game |

## Seen on a real console

| Tried | What happened |
|---|---|
| A PC outfit on the PS5 without converting its pictures | game starts, outfit is scrambled. Fixed by the converter |
| A mod file in an Unreal PS4 game's own `content/paks` folder | the game doesn't start: that one file hides all the others. ModShuttle uses `engine/content/paks` |
| A ShadowMount+ overlay on an **installed** PS4 package, on the PS5 | skipped without a message |
| A PS4 game as an unpacked folder on the PS5 | error 0x80551618, never starts |
| A PS4 mod as a small update package on the PS5 | installation refused (0x80F00200, 0x80F00611) |
| An old full-body replacement mod from 2022, on the PS4 | endless loading, cause unknown. Switching it off fixed it |

## If your game hangs or looks wrong

1. Close the game.
2. PS4: **Undo all mods**. PS5: **Take all off**. The game's own files were never changed.
3. Switch the mods on again one at a time to find the one that does it.
4. Please [report it](../CONTRIBUTING.md): a clear "does not work" is as useful as a success.
