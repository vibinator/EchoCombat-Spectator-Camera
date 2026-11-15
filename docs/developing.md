# For developers

How Echo Combat Spectator Bot is put together, built, tested and released. To install and use it, see the
[README](../README.md).

## What is in this repository

| Folder or file | What it is |
|---|---|
| `camera\` | The camera itself and the map data: `spectator_camera.py`, `camera_director.py`, `map_geometry.py`, `map_free.py`. Copied from the ECRanked recorder; **not changed here** (see "Updating the camera"). How it works: [camera.md](camera.md). |
| `bot\ecsb_main.py` | The program's start: window, engine, installer or self-test, by its arguments. |
| `bot\ecsb_engine.py` | The engine: watches one game's API, decides whether the camera may be taken (an Echo Combat match being watched), runs the camera code, says what it is doing. |
| `bot\ecsb_app.py` | The window, and the installer's page. |
| `bot\ecsb_install.py` | Finding the game and nEVR, the game's API switch, shortcuts, start with Windows, the Apps entry, the nEVR mod's files, uninstalling. |
| `bot\ecsb_common.py` | Names, the version, folders, the settings and status files, a few Windows calls. |
| `bot\nevr_plugin\` | The nEVR mod: `plugin.c` (about 300 lines of C), its settings sheet for the Echo VR launcher, and the `README.txt` that goes into the mod's zip. |
| `bot\build.py`, `bot\make_icon.py`, `bot\icon.ico` | The build; the icon and the code that drew it. |
| `bot\tests\` | The tests (below). |
| `tools\update_camera.py` | Brings `camera\` up to date with the recorder. |
| `.github\workflows\build-bot.yml` | Builds and tests everything on a GitHub Windows machine. |

The program is one PyInstaller exe that is its own installer. Installed, it runs as two kinds of process: the
window, and a windowless engine (`--engine`) for each game port, which the window, the Run key or the nEVR mod
starts. The engine imports `spectator_camera` unchanged and calls it for every `/session` frame.

## Building

The usual way is on GitHub, because the nEVR mod needs a C compiler. **Every push to `main` that changes `camera/`
or `bot/` is built and tested there by itself** (the "Build bot" workflow): it builds the mod's DLL with MinGW gcc,
puts it inside the Setup exe, and runs all the tests against both. By hand:

```
gh workflow run build-bot.yml          # or: Actions -> Build bot -> Run workflow
gh run download <run id> -n bot        # the Setup exe, the nEVR mod's zip, SHA256SUMS.txt
```

On your own PC (Python 3.9 or newer, Windows):

```
pip install pyinstaller
python bot\build.py
```

The result is `bot\dist\EchoCombatSpectatorBot-Setup-<version>.exe` (about 13 MB), with Python, the camera code
and the map data inside. The build runs the exe's own self-test. For the nEVR mod `build.py` uses the first C
compiler it finds: the command in the environment variable `ECSB_CC`, `zig` on the PATH (`zig cc`),
`x86_64-w64-mingw32-gcc`, `gcc`, or `cl` (run the build from an "x64 Native Tools" prompt). Without one it builds
the program without the mod and says so (`--require-plugin` makes that an error).

## Releasing

Raise `VERSION` in `bot\ecsb_common.py` (and the three `ECSB_VERSION` lines at the top of
`bot\nevr_plugin\plugin.c`), commit, push. When the build of that push passes, the workflow publishes the release
`v<version>` by itself, with the Setup exe, the mod's zip and the checksums. A version that has a release already is
built and tested but not released twice. The README's install step points at the latest release.

## Updating the camera

The camera is written in the recorder (`APICapture.py`, `camera_director.py` and the map data in `EchoRecorder\app`)
and only copied here. After a camera change there, one command does all of it:

```
python tools\update_camera.py --release     # the recorder's folder is looked for beside this repository
```

It runs the recorder's own export into a scratch folder, runs the camera's tests there (`camera_test.py --quick`,
and `live_test.py` when saved matches are found: set `ECRANKED_DIR` to the folder that holds `Replays`; `--no-live`
leaves that one out), and copies the four files into `camera\` only when the tests pass. With `--release` it then
raises the version's last number, commits and pushes, and GitHub builds, tests and publishes the release. Without
`--release` it only copies.

From the recorder's side the same is the last step of `python app\release.py` there, which also builds the
recorder and hands the new build to the running one.

Do not run the recorder's `export_camera_project.py` with this repository as its target: it writes its test and
data-building scripts and its own README into the top folder, which this repository no longer keeps.

## Tests

None of them needs a game or saved matches, and none touches the real PC: the game is a stand-in
(`bot\tests\fake_game.py`, an HTTP server that answers like the game's API with a made-up match), and every folder
and registry key the installer writes to is moved into a scratch folder (the `ECSB_*` environment variables).

| Test | What it checks |
|---|---|
| `python bot\tests\test_engine.py [--exe built.exe] [--replay file]` | The engine as a process of its own: sends nothing without a match, in Echo Arena, or when you play in the match; takes the camera in a watched Echo Combat match; lets go and takes again by the settings file; hands the camera back when stopped; one engine a port; ends with its game. About 90 s. |
| `python bot\tests\test_install.py` | Finding the game; the API switch (only that value changes); shortcuts; start with Windows; the Apps entry; the nEVR mod's placing for both kinds of nEVR install and its entry in nEVR's plugin list; install again with other choices; uninstall. |
| `python bot\tests\test_built.py` | The built exe: installs itself (`--install --quiet`), passes its self-test from its folder, the start-with-Windows command runs the engine, uninstalls itself and removes its own folder. |
| `python bot\tests\test_plugin.py` | The nEVR mod's DLL loaded the way nEVR loads a plugin: what it exports and needs, what it does for each kind of command line, and - with the built exe - that it starts the engine and that the engine directs the stand-in game. Skipped while there is no DLL. |

## Command line

```
EchoCombatSpectatorBot.exe                      the window (or, when it is not installed yet, the installer)
EchoCombatSpectatorBot.exe --spectate           the window, and Echo VR started as a spectator of the fullest match
EchoCombatSpectatorBot.exe --join MATCH-ID      the window, and Echo VR started as a spectator of that match
EchoCombatSpectatorBot.exe --portable           the window of a copy that is not installed, without installing
EchoCombatSpectatorBot.exe --install [--quiet] [--no-desktop] [--no-autostart] [--no-nevr]
EchoCombatSpectatorBot.exe --uninstall [--quiet]
EchoCombatSpectatorBot.exe --engine [--port 6721] [--game-pid N] [--settings FILE] [--owner NAME]
EchoCombatSpectatorBot.exe --selftest           checks that everything it needs is inside it
```

The settings are in `%LOCALAPPDATA%\EchoCombatSpectatorBot\settings.json` (`"port"` there is the game's API port,
6721 unless the game was started with `-httpport`). The engine reads the file again every 5 seconds.

The camera can also be run without the program, from Python 3.9 or newer:
`python camera\spectator_camera.py [--port 6722]` (`--help` lists its switches; `--replay FILE` runs it over a
saved `.echoreplay` and lists what it would show).

## The nEVR mod

`EchoCombatSpectatorBot.dll` is a nEVR plugin. It reads the game's command line and, when the game is a spectator
(`-spectatorstream`), starts the installed engine for that game and stops it when the game closes. It hooks
nothing. Where the installer puts it:

* **With the Echo VR launcher** (it manages nEVR and its mods): the DLL, its settings sheet and its settings file
  go into the launcher's folder for each game version (`%LOCALAPPDATA%\EchoVR_Launcher\nevr\<version>\plugins`),
  and "mods from this computer" is switched on for that version (the line `x-local-plugins: true` in that
  folder's `config.yaml`). The launcher copies the mod into nEVR's folder before every start.
* **nEVR without the launcher**: the DLL goes into `%LOCALAPPDATA%\nevr\echovr\plugins` and is added to the
  `plugins:` list of `%LOCALAPPDATA%\nevr\echovr\config.yaml` (a copy of the file as it was is kept beside it).

The mod stays out of a game that was started with `-httpport`: such a game was started by another tool that
directs it (the ECRanked recorder gives each of its games a port of its own). The option `any_port` = `true` (in
the mod's **Settings** on the launcher's Mods page, under **Show advanced**) makes it direct such a game too.

## What has and has not been tried

Tried with the tests above, on GitHub's Windows machine (2026-11-15): the engine from source and as the built exe,
against the stand-in game; the installer's steps; the built exe installing, running and removing itself in a
scratch folder; the nEVR mod's DLL loaded the way nEVR loads a plugin.

Tried with a real game, briefly (2026-11-15, public matches, the game on nEVR 6.17.0): the Setup exe installed
itself; `--spectate` found a match and started Echo VR, which was in the match as a spectator 73 s later (it plays
its intro first); the engine took the camera in the same second and the game reported its camera exactly where it
had been put; for the 27 s that run lasted the camera stood 2.4 to 5 m from a player with two to six players in
the picture. Two more starts took the camera the same way and were ended after seconds.

Not tried with a real game yet:

* **More than half a minute of it**: switching the bot off and on in the middle of a match, closing the window
  (the camera handed back), the war rooms and the end of a match. The camera code that does these is the
  recorder's, which does them in real matches every day; the engine around it has only done them against the
  stand-in.
* **The nEVR mod in a game.** It has not been loaded by nEVR itself.

## Credits

The nEVR plugin interface is nevr-runtime's (Apache-2.0); how the Echo VR launcher handles mods is from its
documentation ([marshmallow-mia/EchoVR_Launcher](https://github.com/marshmallow-mia/EchoVR_Launcher)). The map
data is derived from Echo VR's maps (Ready At Dawn / Meta).
