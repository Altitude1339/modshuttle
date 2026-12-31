# ModShuttle

ModShuttle brings PC mods to your own jailbroken PS4 and PS5, from one window. For Windows and Linux, open source.

Drop a mod on the page. ModShuttle looks inside, finds the game it belongs to, converts what the console stores
differently, and switches it on. The game's own files are never changed, so off is really off.

> **Early test version.** So far it has been tried with four games, on one PS4 Pro and one PS5 Pro: [see the list](#what-has-been-tested).
> Other games may work, but nobody has tried them. Back up your saves first. No support is promised, but reports are very welcome.

## Made by AI

**ModShuttle is 100% made by AI.** All of the code, this page and the guides were written by Claude, an AI model made by Anthropic.
A person came up with the idea, decided what it should do, and tried it on real consoles. What was tried is [listed below](#what-has-been-tested).

No programmer has checked the code. It is all open, so you can read it before you use it. Found a mistake? [Please tell](CONTRIBUTING.md).

## Check this first

ModShuttle needs a console that is **already jailbroken**. It does not jailbreak one and gives no help with that.
Can't tick every line for your console? Then it won't work yet.

**For everyone**

- [ ] A Windows or Linux PC, 64-bit, with about 1 GB free, on the same network as the console.
- [ ] **A game you own, dumped by yourself from your own console.** ModShuttle contains no games, no game files and no mods.
      Please don't ask for them or report problems with downloaded copies.
- [ ] A mod that can work on a console. Many can't: [what does not work](docs/what-does-not-work.md).

| | **PS4** | **PS5** |
|---|---|---|
| Must be running on the console | [GoldHEN](https://github.com/GoldHEN/GoldHEN) | ShadowMount+ and the helper of [ps5upload](https://github.com/phantomptr/ps5upload) |
| Switched on or installed there | GoldHEN's **FTP Server**, plugin loading, and the **AFR plugin** | |
| Extra program on the PC | none | ps5upload, open while you use ModShuttle |
| Form of the game | installed on the PS4 | an **unpacked folder**, on the PS5 **and** a copy on the PC |
| Kind of game | RE Engine or Unreal Engine 4 | Unreal Engine 4 with `.pak`, `.ucas` and `.utoc` files |
| Tested on | PS4 Pro, 12.00 | PS5 Pro, 12.20 |
| **Then follow** | **[PS4 guide](docs/guide-ps4.md)** | **[PS5 guide](docs/guide-ps5.md)** |

Each guide starts by showing how to check these on your console.

## Install

Download **one file** from the [Releases](../../releases/latest) page. You don't need Python or anything else.

| Your PC | File | What to do |
|---|---|---|
| **Windows** | `ModShuttle-Setup.exe` | Double-click it and follow the steps. It lands in the Start menu, and on your desktop if you like |
| **Linux** | `ModShuttle-x86_64.AppImage` | Right-click, **Properties**, **Permissions**, allow it to run as a program. Then double-click it |

- **Windows says "Windows protected your PC"?** Windows shows this for new programs it doesn't know yet. Click **More info**,
  then **Run anyway**. Only do that with a download from this project's own page.
- **Nothing happens on Linux?** Try `sudo apt install libxcb-cursor0`. The download is built on Ubuntu 22.04, so an older system can't run it.
- **Updating:** install the new version over the old one, or replace the AppImage. Your mods and settings stay.
- **Removing:** Windows: **Settings**, **Apps**. Linux: delete the file. Take the mods off your console first.

## Use it

1. Open **Settings** and enter the address of your console.
2. Choose your game and add a mod (`.zip`, `.rar` or `.7z`, as you downloaded it).
3. **Close the game**, then press **Apply** (PS4) or **Put on the PS5**.

To go back: **Undo all mods** (PS4) or **Take all off** (PS5).

## What has been tested

Only what somebody saw working on a real console. "Not tested" means nobody tried, not that it fails.

| Game | Console | Seen working |
|---|---|---|
| Monster Hunter Rise (CUSA34119) | PS4 Pro, 12.00 | models, pictures, text, gameplay, several mods at once |
| Crisis Core: Final Fantasy VII Reunion (CUSA31349) | PS4 Pro, 12.00 | voices, outfits, a shop mod |
| Persona 3 Reload (PPSA10872) | PS5 Pro, 12.20 | a text mod, and an outfit with converted pictures |
| Final Fantasy VII Rebirth (PPSA08668) | PS5 Pro, 12.20 | a single mod, a mod loader with a mod that needs it, and everything off again |

Not tested: every other game, the PS4, PS4 Slim, PS5 and PS5 Slim, and other firmware. Did you try one? [Tell what happened](CONTRIBUTING.md).

| Computer | State |
|---|---|
| Linux (Debian 12) | automatic tests pass, with made-up consoles; the packed app starts and converts |
| Linux Mint laptop | the AppImage opens its own window with a double-click. An app built with `build-linux.sh` connected to a real PS4 Pro, a model mod seen in the game |
| Windows 11 | the installer works, and the app opens in its own window. An app built with `build-windows.bat` converted a packed RE Engine mod. Connecting to a console from Windows is not tested yet |

**Many mods can't work on a console.** Read [what does not work](docs/what-does-not-work.md) first; it saves time.

## Safety

- Only the computer it runs on can open the page. `modshuttle --lan` also lets in other devices at home, with a key in the address.
  Traffic is plain http: use it at home only, and never open the port to the internet.
- **PS4:** mods live in GoldHEN's `AFR` folder. **PS5:** in `/data/homebrew/backports/<ID>/`. ModShuttle stops when it
  finds files there that it did not put there.
- Removed mods go to a `.removed` folder on your PC. ModShuttle doesn't delete them.
- It goes online only when you press **Get the list and convert**: that downloads a list of file names from GitHub. It never sends anything about you or your games.

## Build it yourself

With Python 3.10 or newer: `pip install .`, then `modshuttle`. It opens in your browser.

To make the same app as the download: `./build-linux.sh` on Linux (first `sudo apt install python3-venv binutils libxcb-cursor0`), or
double-click `build-windows.bat` on Windows. It ends up in `dist/ModShuttle`. The installer and the AppImage are made from that folder by the files in `packaging`.

## Help

Try a mod and [tell what happened](CONTRIBUTING.md), also when it failed.

## Licence

GPL-3.0-or-later, see [LICENSE](LICENSE). The font is Onest (SIL Open Font License). Unpacking Oodle data uses
[pyooz](https://pypi.org/project/pyooz/) (GPL-3.0-or-later).

The file names of RE Engine games come from [REE.PAK.Tool](https://github.com/Ekey/REE.PAK.Tool) by Ekey and its contributors.
ModShuttle doesn't include those lists; it downloads one when you ask for it.

Not connected with Sony or any game maker. Names of games and consoles belong to their owners.
