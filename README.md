# Echo Combat Spectator Bot

A Windows program that works the spectator camera for you in **Echo VR's Echo Combat** matches.

When you watch a match as a spectator, the game's own camera cuts every few seconds, often shows nobody, and
stays in the empty map when the match ends. The bot takes the camera instead:

* **During the match** it follows the action from behind the player worth watching, and keeps as much of the
  fight in the picture as it can.
* **Before the match and between rounds** it goes to the war rooms and shows the players there.
* **When the match is over** it shows the players in the celebration room, then the scoreboard close up.

It is one file. You need no Python and no other downloads.

## What you need

* A PC with Windows 10 or 11.
* Echo VR installed on it - the game as it is, or the game on
  [nEVR runtime](https://github.com/EchoTools/nevr-runtime). Both work.

## Install

1. Open the [latest release](../../releases/latest) and download
   **`EchoCombatSpectatorBot-Setup-<version>.exe`**.
2. Run it and click **Install**.

That is all. It installs for your Windows user only and needs no administrator rights.

> **Windows says "Windows protected your PC"?** The file is not signed, so Windows does not know its publisher.
> Click **More info**, then **Run anyway**.

## Use

1. Open **Echo Combat Spectator Bot** (Start menu, or the desktop shortcut).
2. Get into a match, one of three ways:
   * Click **Watch the fullest match**. The bot looks up the public Echo Combat matches that are on and starts
     the game as a spectator of the one with the most players.
   * Or **join a match by its ID**: paste the match ID into the box (it looks like
     `66BD0F45-BAB2-49E0-9FAF-9F4263E0F492`; a Spark link or any line that has the ID in it works too) and click
     **Join**. The bot tells you first if that match is not on any more, or is not Echo Combat.
   * Or start the game as a spectator the way you always do (`echovr.exe -spectatorstream`, the Echo VR
     launcher's spectator option, Spark).
3. Watch. As soon as the game is in an Echo Combat match, the bot takes the camera.

The window always says what the bot is doing:

| The window says | What it means |
|---|---|
| Waiting for Echo VR | No game is running, or it is not answering yet. |
| Echo VR is running - waiting for it to be in a match | The game is in the lobby or loading. |
| Directing the camera: ... | The camera is the bot's. |
| This match is not Echo Combat | Echo Arena or the social lobby: the bot leaves the camera to the game. |
| You are playing in this match | You are on a team yourself: the bot does not touch the camera. |
| Echo Combat match - the camera is left to the game | You switched the bot off under **Camera**. |

Two things to know:

* **One account cannot be in a match twice.** Do not start a second spectator of a match that another program
  on the same account is already watching.
* The bot only talks to the game on your own PC. The one thing it asks the internet for is the list of public
  matches, when you click **Watch the fullest match** or **Join**.
* The window is dark by default. **Light mode** in its top corner switches it, and it remembers.

## Choose what the bot does

On the **Camera** tab of the window. A change takes effect within 5 seconds, also in the middle of a match.

| Choice | What you get |
|---|---|
| **The bot directs the whole match** | Everything above. Four parts of it can be switched off one by one: staying behind the player, the game's fixed cameras for group fights, going to the war rooms, and the bot's own steady camera there. |
| **Only the end of the match** | The game's own camera during the match; the bot only shows the celebration room and the scoreboard. |
| **Off** | The bot never takes the camera. |

**Start with Windows** (a box on the **Setup** tab): with it on, the bot runs in the background from sign-in and the
window need not be open. It does nothing until a spectator game is in an Echo Combat match. With it off, the bot
works while its window is open.

## If your game runs on nEVR: the mod (optional)

The bot works with a game on nEVR without anything extra.

There is also a small nEVR mod, which the installer offers when it finds nEVR on your PC. With the mod, the
camera starts by itself when Echo VR starts as a spectator and stops when the game closes, and its options appear
on the Echo VR launcher's **Mods** page. The mod does nothing in a game that is not a spectator.

To add the mod by hand instead, download `EchoCombatSpectatorBot-nEVR-mod-<version>.zip` from the same release;
the `README.txt` inside says where its two files go.

## Update

Download the newer `EchoCombatSpectatorBot-Setup-<version>.exe`, run it, click **Update**. Your settings stay.

## Uninstall

Windows **Settings -> Apps -> Installed apps -> Echo Combat Spectator Bot -> Uninstall**, or **Uninstall...** on
the **Setup** tab of the bot's window.

## If something is wrong

| What you see | What to do |
|---|---|
| **"Waiting for Echo VR" although the game is running** | Close the game and start it again. The bot switches on the game's API access when it is installed, but the game only reads that setting as it starts. |
| **The game stops with "Failed to initialize the Oculus VR session"** after the bot started it | There is no Meta app on this PC. Add `-windowed` to **Start options** on the **Setup** tab. (This option needs nEVR or the community patch.) |
| **The camera does something odd** | Switch that part off on the **Camera** tab, or choose **Off**: the game has its own camera back within 5 seconds. The **Log** tab shows what the bot did and why. |
| **"That match is not in the list"** when you join by ID | The match is over, or it is private. You can still try to join it; the game says so if it cannot. |
| **An antivirus program objects** | The file is new and not signed, which alone trips some of them. The source is in this repository and the file is built from it. |

## What installing puts on your PC

| What | Where |
|---|---|
| The program | `%LOCALAPPDATA%\Programs\EchoCombatSpectatorBot\` |
| Its settings and logs | `%LOCALAPPDATA%\EchoCombatSpectatorBot\` |
| Shortcuts | Start menu, and the desktop if you leave that box ticked |
| An entry in Windows' list of installed apps | with its uninstaller |
| Start with Windows, if you leave that box ticked | your user's Run key |
| API access in the game's settings | `"EnableAPIAccess": true` in `%LOCALAPPDATA%\rad\loneecho\settings_mp_v2.json`. Only that value is changed, and a copy of the file as it was is kept beside it. |
| The nEVR mod, if you leave that box ticked | nEVR's (or the Echo VR launcher's) plugins folder |

No game file is changed and nothing is put into the game's folder. Uninstalling removes all of it except the
game's API switch, which other tools use too.

## More

* [How the camera decides what to show](docs/camera.md)
* [For developers: building it, the tests, what is in this repository](docs/developing.md)

Not affiliated with Ready At Dawn, Meta, or the nEVR and Echo VR launcher projects. No licence has been chosen
for this project yet.
