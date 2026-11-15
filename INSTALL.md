# Installing Echo Combat Spectator Bot

The bot is one Windows program that directs the spectator camera in Echo Combat matches. You need Echo VR on a
Windows 10 or 11 PC, and nothing else: no Python and no other files.

1. Download `EchoCombatSpectatorBot-Setup-<version>.exe` (from this project's releases, or build it:
   `python bot\build.py`).
2. Run it and click **Install**. Windows may say the publisher is unknown (the file is not signed): **More info**,
   then **Run anyway**.
3. Start Echo VR as a spectator - with the button in the bot's window, or the way you always do. When the game
   is in an Echo Combat match, the bot takes the camera. The window says what it is doing.

It works with the game as it is and with the game on [nEVR runtime](https://github.com/EchoTools/nevr-runtime);
for nEVR there is also a mod that starts and stops the camera with the game.

What it puts on your PC, how to switch parts of the camera off, the nEVR mod, uninstalling and what to do when
something is wrong: [bot/README.md](bot/README.md).

The Python program in this folder (`spectator_camera.py`, see [README.md](README.md)) is the same camera for
people who would rather run it from source.
