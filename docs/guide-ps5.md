# Your first mod on a PS5

On a PS4? Use the [PS4 guide](guide-ps4.md).

## Before you start

Check these six. If one is missing, sort that out first: the rest won't work without it.

| You need | How to check |
|---|---|
| A jailbroken PS5 | your payloads are loaded. After a restart of the PS5 they may have to be loaded again |
| ShadowMount+ running on the PS5 | your unpacked game starts from the PS5's home screen |
| [ps5upload](https://github.com/phantomptr/ps5upload) open on this PC | it shows your PS5 as connected, with its helper running |
| A game you own, as an **unpacked folder** on the PS5 | not an installed package: mods don't load there |
| A copy of that same folder on the PC | the folder has `eboot.bin` in it. ModShuttle only reads it |
| The right kind of game | its `paks` folder has `.pak`, `.ucas` and `.utoc` files (Unreal Engine 4) |

The mod also needs exactly those three files: one `.pak`, one `.ucas` and one `.utoc`. See [what does not work](what-does-not-work.md).

Tested on a PS5 Pro with firmware 12.20. Other models and firmware may work, but nobody has tried.
Back up your saves first.

## 1. Start ModShuttle

Download it and start it as the [README](../README.md#install) shows. It opens in its own window, and closing that window stops it.

## 2. Connect the PS5

1. In ModShuttle, open **Settings**.
2. Type the **PS5 address**. It looks like `192.168.1.21`, and ps5upload shows it too.
3. Under **Folder with your unpacked PS5 games**, enter the folder on the PC that holds your game folders.
4. Press **Save**.

Leave **More** alone when ps5upload runs on this PC. Does it run in a container?
See [ps5upload in a container](how-it-works.md#ps5upload-in-a-container).

## 3. Put a mod on the game

Open **PS5 mods** and choose your game. The page shows four steps, and each gets a ✓ when it is done:

1. **Add a mod.** Choose the download, as it came from the website.
2. **Start the game, once.** The PS5 only shows a game's files while it runs. Wait for the ✓. You do this once per game.
3. **Close the game.** PS button, then Options on the game, then **Close game**.
4. Press **Put on the PS5**.

Now start the game and have a look. Try one mod first, and add more when it works.

## 4. Back to the original game

Close the game and press **Take all off**. The game's own files were never changed.

## It doesn't work?

| What you see | What to do |
|---|---|
| **PS5 not reachable** | turn on the PS5, and send the helper again in ps5upload |
| **No game that can take these mods** | check the folder in **Settings**, and the kind of game in the table above |
| **Something else is laid over this game** | there are files in `/data/homebrew/backports/<ID>/` that ModShuttle did not put there, and it won't touch them |
| The game hangs or looks wrong | [what to do](what-does-not-work.md#if-your-game-hangs-or-looks-wrong) |
