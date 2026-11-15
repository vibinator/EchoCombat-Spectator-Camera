# Echo Combat Spectator Bot

A Windows program that directs the camera of an Echo VR spectator game in Echo Combat matches. It follows the
action from behind the players, goes to the war rooms before a match and between rounds, and shows the
celebration room and the scoreboard when the match is over. It replaces the game's own spectator camera, which
cuts every few seconds, often shows nobody, and stays in the empty map when a match ends.

It is one file, `EchoCombatSpectatorBot-Setup-<version>.exe`. Nothing else is needed: no Python, no other
downloads, no saved matches. It works with any Echo VR on PC - the game as it is, or the game on
[nEVR runtime](https://github.com/EchoTools/nevr-runtime) - because it sets the camera through the game's own API
(the one Spark uses), from outside the game.

## Install

1. Download `EchoCombatSpectatorBot-Setup-<version>.exe` and run it.
2. Click **Install**.

That is all. It installs for your Windows user only and needs no administrator rights. Windows may warn that the
file is from an unknown publisher (it is not signed): **More info**, then **Run anyway**.

What installing does, all of it:

| What | Where |
|---|---|
| The program | `%LOCALAPPDATA%\Programs\EchoCombatSpectatorBot\EchoCombatSpectatorBot.exe` |
| Its settings and logs | `%LOCALAPPDATA%\EchoCombatSpectatorBot\` |
| Shortcuts | Start menu; the desktop if you leave that box ticked |
| An entry in Windows' list of installed apps | with its uninstaller |
| Start with Windows (if you leave that box ticked) | the camera engine, without a window, from your user's Run key |
| API access in the game's settings | `"EnableAPIAccess": true` in `%LOCALAPPDATA%\rad\loneecho\settings_mp_v2.json`. Only that value is changed; a copy of the file as it was is kept beside it (`settings_mp_v2.json.before-EchoCombatSpectatorBot`) |
| The nEVR mod (only if the game runs on nEVR, the build carries the mod, and you leave that box ticked) | see "nEVR runtime" below |

No game file is changed and nothing is put into the game's folder.

To install without the window: `EchoCombatSpectatorBot-Setup-<version>.exe --install --quiet`
(`--no-desktop`, `--no-autostart`, `--no-nevr` leave those parts out). To use it without installing it:
`--portable`.

## Use

Start Echo VR as a spectator - with the button in the bot's window, or the way you always do
(`echovr.exe -spectatorstream`, the Echo VR launcher's spectator option, Spark). When the game is in an Echo Combat
match, the bot takes the camera. The window says what it is doing:

| The window says | What it means |
|---|---|
| Waiting for Echo VR | No game is answering on the API port (6721). |
| Echo VR is running - waiting for it to be in a match | The game is in the lobby or loading. |
| Directing the camera: a player / war rooms / ... | The camera is the bot's. |
| This match is not Echo Combat | Echo Arena or the social lobby: the camera is left to the game. |
| You are playing in this match | Your own name is on a team: the camera is not touched. |
| Echo Combat match - the camera is left to the game | You switched the bot off under **Camera**. |

**Start Echo VR as a spectator** looks up the public Echo Combat matches that are on (the community service's
match list) and starts the game as a spectator of the one with the most players. With no match on it offers to
start the game anyway. `EchoCombatSpectatorBot.exe --spectate` opens the window and does the same straight away
(for a shortcut that goes right into a match).

One account cannot be in a match twice: do not start a second spectator of a match that another program on the
same account is already watching (a recorder, say) - close that one first.

Under **Camera** you choose how much the bot does; changes apply within 5 seconds, also in the middle of a match:

* **The bot directs the whole match** - with four parts you can switch off one by one: staying behind the player,
  the game's fixed cameras for group fights, going to the war rooms, and a steady camera of its own there.
* **Only the end of the match** - the game's own camera during the match.
* **Off** - the bot never takes the camera.
* **When the match is over: the celebration room, then the scoreboard close up.**

With **Start with Windows** on, the camera engine runs in the background from sign-in (it does nothing until a
spectator game is in an Echo Combat match) and the window need not be open. With it off, the camera works while
the window is open.

The bot only ever talks to the game on this PC (`127.0.0.1`), plus one request for the public match list when
you click **Start Echo VR as a spectator**.

## nEVR runtime

The bot works with a game on nEVR as it is: nEVR keeps the game's API, and the bot uses it.

For nEVR there is also a **mod**: `EchoCombatSpectatorBot.dll`, a nEVR plugin. With it the camera engine starts
when Echo VR starts as a spectator and stops when the game closes - no window, nothing running in between - and
its options appear on the Echo VR launcher's **Mods** page (a **Settings** sheet with the same switches as the
window). The mod itself is small: it reads the game's command line and starts the engine. It hooks nothing and
does nothing at all in a game that is not a spectator.

The bot's installer puts the mod in place when it finds nEVR:

* **With the Echo VR launcher** (it manages nEVR and its mods): the DLL, its settings sheet and its settings file
  go into the launcher's folder for each game version (`%LOCALAPPDATA%\EchoVR_Launcher\nevr\<version>\plugins`),
  and "mods from this computer" is switched on for that version (the line `x-local-plugins: true` in that
  folder's `config.yaml`, which the launcher keeps). The launcher copies the mod into nEVR's folder before every
  start and lists it on its Mods page.
* **nEVR without the launcher**: the DLL goes into `%LOCALAPPDATA%\nevr\echovr\plugins` and is added to the
  `plugins:` list of `%LOCALAPPDATA%\nevr\echovr\config.yaml` (a copy of the file as it was is kept beside it).

The mod stays out of a game that was started with `-httpport`: such a game was started by another tool that
directs it (the ECRanked recorder gives each of its games a port of its own). The option `any_port` = `true`
(in the mod's **Settings** on the launcher's Mods page, under **Show advanced**) makes it direct such a game too.

**The DLL has to be compiled** (`nevr_plugin\plugin.c`, about 300 lines of C). `build.py` does that when it
finds a C compiler and then puts the mod inside the Setup exe; without a compiler it builds the program without
the mod and says so. See "Building".

## Uninstall

Windows' **Installed apps** -> Echo Combat Spectator Bot -> **Uninstall**, or **Uninstall...** in the bot's window,
or `EchoCombatSpectatorBot.exe --uninstall`. It removes everything in the table above except the game's API
switch (other tools use it too) and the copy of the game's settings file beside it.

## If something is wrong

* **"Waiting for Echo VR" although the game is running.** API access was off when the game started (the bot
  switches it on, but the game reads it at its start: close and start it again), or the game was started with
  another `-httpport` (the bot watches 6721; `"port"` in `settings.json` changes that).
* **The game stops with "Failed to initialize the Oculus VR session"** after **Start Echo VR as a spectator**:
  there is no Meta app on this PC. Add `-windowed` to **Start options** in the window. (`-windowed` is an option
  of nEVR and of the community patch, not of the game itself; the Echo VR launcher always passes it.)
* **The camera does something odd.** The log (**Open the log folder**) says what the bot did and why. Switch the
  part off under **Camera**, or the whole bot with **Off** - the game has its own camera back within 5 seconds.
* **An antivirus program objects.** The exe is not signed and is new; that alone trips some of them. The source
  is here, and `build.py` builds the same exe from it.

## Building

```
pip install pyinstaller
python bot\build.py
```

Python 3.9 or newer on Windows. The result is `bot\dist\EchoCombatSpectatorBot-Setup-<version>.exe` (about
14 MB), with Python, the camera code and the map data inside. The build runs the exe's own self-test.

For the nEVR mod `build.py` needs a C compiler and uses the first it finds: the command in the environment
variable `ECSB_CC`, `zig` on the PATH (`zig cc`), `x86_64-w64-mingw32-gcc`, `gcc`, or `cl` (run the build from an
"x64 Native Tools" prompt). It checks the DLL it gets (64-bit, the exports under both of nEVR's spellings, nothing
needed but Windows' own DLLs), puts it inside the Setup exe, and also writes
`EchoCombatSpectatorBot-nEVR-mod-<version>.zip` (the DLL and its settings sheet alone, for the launcher's
**Add DLL**).

### What is where

| File | What it is |
|---|---|
| `..\spectator_camera.py`, `camera_director.py`, `map_geometry.py`, `map_free.py` | The camera itself and the map data. Generated from the ECRanked recorder's camera; not changed here. |
| `ecsb_main.py` | The program's start: window, engine, installer or self-test, by its arguments. |
| `ecsb_engine.py` | The engine: watches one game's API, decides whether the camera may be taken (an Echo Combat match being watched), runs the camera code, says what it is doing. |
| `ecsb_app.py` | The window, and the installer's page. |
| `ecsb_install.py` | Finding the game and nEVR, the game's API switch, shortcuts, start with Windows, the Apps entry, the nEVR mod's files, uninstalling. |
| `ecsb_common.py` | Names, folders, the settings and status files, a few Windows calls. |
| `nevr_plugin\plugin.c`, `EchoCombatSpectatorBot.plugin.json` | The nEVR mod and its settings sheet for the Echo VR launcher. |
| `build.py`, `make_icon.py` | The build; the icon (drawn by code). |
| `tests\` | See below. |

### Tests

None of them needs a game or saved matches, and none touches the real PC: the game is a stand-in
(`tests\fake_game.py`, an HTTP server that answers like the game's API with a made-up match), and every folder
and registry key the installer writes to is moved into a scratch folder.

| Test | What it checks |
|---|---|
| `python tests\test_engine.py [--exe built.exe] [--replay file]` | The engine as a process of its own: sends nothing without a match, in Echo Arena, or when you play in the match; takes the camera in a watched Echo Combat match; lets go and takes again by the settings file; hands the camera back when stopped; one engine a port; ends with its game. About 90 s. |
| `python tests\test_install.py` | Finding the game; the API switch (only that value changes); shortcuts (read back by Windows' own script host); start with Windows; the Apps entry; the nEVR mod's placing for both kinds of nEVR install and its entry in nEVR's plugin list; install again with other choices; uninstall. |
| `python tests\test_built.py` | The built exe: installs itself (`--install --quiet`), passes its self-test from its folder, the start-with-Windows command runs the engine, uninstalls itself and removes its own folder. |
| `python tests\test_plugin.py` | The nEVR mod's DLL loaded the way nEVR loads a plugin: what it exports and needs, what it does for each kind of command line, and - with the built exe - that it starts the engine and that the engine directs the stand-in game. Skipped while there is no DLL. |
| `python tests\gui_shot.py folder` | Pictures of the window and of the installer's page, taken without showing the window. |

## What has and has not been tried

Tried, with the tests above (2026-11-15): the engine from source and as the built exe, against the stand-in game
and against the frames of a saved match; the installer's steps; the built exe installing, running and removing
itself in a scratch folder; the window and the installer's page, drawn by the built exe.

Tried with a real game, once and briefly (2026-11-15, a public match of 8 players on Fission, the game on nEVR
6.17.0): the Setup exe installed itself on the PC; `--spectate` found the match and started Echo VR, which was in
the match as a spectator 73 s later (it plays its intro first); the engine took the camera in the same second and
the game reported its camera exactly where it had been put ("Camera confirmed ... 0.00 m off"); for the 27 s the
test lasted the camera stood 2.4 to 5 m from a player with two to six players in the picture. The test was then
cut short (the game was closed from outside).

Not tried with a real game yet:

* **More than half a minute of it**: switching the bot off and on in the middle of a match, closing the window
  (the camera handed back), the war rooms and the end of a match. The camera code that does these is the
  recorder's, which does them in real matches every day; the engine around it has only done them against the
  stand-in.
* **The nEVR mod in a game.** Its DLL is compiled by the "Build bot" workflow on a GitHub Windows machine (MinGW
  gcc; the PC it was written on has no C compiler) and passes `tests\test_plugin.py` there (2026-11-15), which
  loads it the way nEVR loads a plugin. It has not been loaded by nEVR itself in a real game.

## Licence and credits

No licence has been chosen for this project yet. The map data is derived from Echo VR's maps (Ready At Dawn /
Meta). The nEVR plugin interface is nevr-runtime's (Apache-2.0); how the Echo VR launcher handles mods is from
its documentation ([marshmallow-mia/EchoVR_Launcher](https://github.com/marshmallow-mia/EchoVR_Launcher)).
Not affiliated with Ready At Dawn, Meta, or the nEVR and launcher projects.
