# Telling what you tried

A report is useful when somebody else can compare it with their own console. Please write:

- **Console and firmware**, for example "PS5 Slim, 9.60".
- **Game**: name, title ID (CUSA… or PPSA…) and version.
- **Mod**: a link to its page, and which file you took.
- **What ModShuttle said** when you added it.
- **What you saw in the game**: works, no change, scrambled, hangs, doesn't start.
- **Your computer** (Windows or Linux) and the ModShuttle version (at the bottom of Settings).

Please don't send:

- game files, mods, dumps or keys;
- downloaded copies of games: reports are only for games you own and dumped yourself;
- your page address with `?key=` in it.

# Changing the code

`./run-tests.sh` runs all tests against made-up consoles, in a few seconds. No console is needed.

- New converter: start from what the console's own files look like, and add a test with made-up data.
- Never put real game data in a test.
- Text on the page: short and plain. Say what to do next.
- In the tables of the README, only write what somebody saw on a real console.
