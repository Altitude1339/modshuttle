# Your first mod on a PS4

About 15 minutes. The games in the pictures are made up, and the pictures of the PS4 are drawings: yours can look a little different.

On a PS5? Use the [PS5 guide](guide-ps5.md).

## Before you start

Check these five. If one is missing, sort that out first: the rest won't work without it.

| You need | How to check |
|---|---|
| A jailbroken PS4 with GoldHEN running | GoldHEN's menu opens on the PS4. After a restart of the PS4 it may have to be loaded again |
| The AFR plugin | the file `/data/GoldHEN/plugins/afr.prx` is on the PS4. Missing? Update the plugins in GoldHEN Cheat Manager |
| Plugin loading switched on | in GoldHEN's menu, under **Plugin Settings** |
| A game you own, installed on that PS4 | an RE Engine or Unreal Engine 4 game; other engines have no converter |
| A mod that can work | look at [what does not work](what-does-not-work.md) before you download |

The PC and the PS4 must be on the same network. You don't need Remote Package Installer.

Tested on a PS4 Pro with firmware 12.00. Other models and firmware may work, but nobody has tried.
Back up your saves first.

## 1. Start ModShuttle

Download it and start it as the [README](../README.md#install) shows. It opens in its own window, and closing that window stops it.
If you prefer your normal browser, start it with `--browser`.

## 2. Connect the PS4

1. On the PS4, open GoldHEN's menu, then **Servers Settings**, and turn on **Enable FTP Server**.

   ![GoldHEN's menu, Servers Settings](pictures/goldhen-menu.png)
   ![Enable FTP Server is ticked](pictures/goldhen-ftp.png)
2. Look up the PS4's address (IP address): the PS4's own **Settings**, **Network**, **View Connection Status**.
3. In ModShuttle, open **Settings**, type that address and press **Save**. The port is already right.
4. The dot at the top right turns green: **PS4 connected**. This only reads from the PS4.

![Settings](pictures/settings.png)

## 3. Add your game

Open **PS4 games** and click your game. ModShuttle reads the games and covers from your PS4, so the title ID is
always the right one for your region.

![The games on the PS4](pictures/games.png)

Your game isn't there? Press **Not in the list?** and enter it yourself.

## 4. Put a mod on it

1. Press **Add a mod** and choose the download, as it came from the website.
2. If the page asks for it, start the game on the PS4 and press **Try converting**.
3. **Close the game on the PS4.**
4. Switch the mod on and press **Apply**.
5. Start the game.

![Mods of a game](pictures/ps4-mods.png)

Several mods at once is fine. Under **Sort**, choose your own order: when two mods change the same thing, the lower one wins.

## 5. Back to the original game

Close the game and press **Undo all mods**. The game's own files were never changed.

Does it hang or look wrong? [What to do](what-does-not-work.md#if-your-game-hangs-or-looks-wrong)
