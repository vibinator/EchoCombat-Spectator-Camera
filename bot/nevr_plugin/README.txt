Echo Combat Spectator Bot - the nEVR mod

EchoCombatSpectatorBot.dll is a nEVR runtime plugin. When Echo VR starts as a spectator (-spectatorstream) it
starts the bot's camera engine for that game, and stops it when the game closes. The engine directs the camera
in Echo Combat matches through the game's own API. The mod does nothing in a game that is not a spectator.

It needs the bot itself: install EchoCombatSpectatorBot-Setup-<version>.exe first. That installer also puts
this mod in place, so you only need this zip to add the mod by hand:

  With the Echo VR launcher
    1. Switch on mods from your computer for the game version: add the line
           x-local-plugins: true
       at the top of  %LOCALAPPDATA%\EchoVR_Launcher\nevr\<version>\config.yaml
    2. Mods -> Installed mods -> Add DLL, and pick EchoCombatSpectatorBot.dll
       (keep EchoCombatSpectatorBot.plugin.json beside it: it gives the mod its Settings sheet).

  nEVR without the launcher
    1. Copy both files into  %LOCALAPPDATA%\nevr\echovr\plugins
    2. Add to the plugins: list of  %LOCALAPPDATA%\nevr\echovr\config.yaml
           - name: "EchoCombatSpectatorBot"
             file: "EchoCombatSpectatorBot.dll"
             enabled: true

A game started with -httpport is left alone (another tool started it and directs it). The option
any_port = true makes the mod direct such a game too.

If the engine is not installed the mod says so in nEVR's log and shows as Failed on the launcher's Mods page.
