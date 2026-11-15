"""The installer's steps, run in a scratch folder: nothing of the real PC is touched (no real program folder,
shortcut, Apps entry, Run key, game setting or nEVR folder). A few seconds.

    python test_install.py

Every place the installer writes to is moved into a temporary folder with the environment variables ecsb_install.py
names, and its registry keys go under HKCU\\Software\\EchoCombatSpectatorBot-Test-<pid> (removed at the end).
The "program" installed is a stand-in file; the built program is tested by test_built.py.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import winreg

HERE = os.path.dirname(os.path.abspath(__file__))
BOT = os.path.dirname(HERE)
sys.path.insert(0, BOT)

box = tempfile.mkdtemp(prefix="ecsb-install-test-")
PREFIX = f"Software\\EchoCombatSpectatorBot-Test-{os.getpid()}"
os.environ.update({
    "ECSB_INSTALL_DIR": os.path.join(box, "program"),
    "ECSB_DATA_DIR": os.path.join(box, "data"),
    "ECSB_STARTMENU_DIR": os.path.join(box, "startmenu"),
    "ECSB_DESKTOP_DIR": os.path.join(box, "desktop"),
    "ECSB_GAME_SETTINGS": os.path.join(box, "rad", "loneecho", "settings_mp_v2.json"),
    "ECSB_NEVR_ROOT": os.path.join(box, "nevr", "echovr"),
    "ECSB_LAUNCHER_DIR": os.path.join(box, "EchoVR_Launcher"),
    "ECSB_REG_PREFIX": PREFIX,
    "ECSB_NO_SYSTEM_SEARCH": "1",
})
import ecsb_common as C  # noqa: E402
import ecsb_install as I  # noqa: E402

ok = True


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""), flush=True)


def write(path, text, encoding="utf-8", newline="\n"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding=encoding, newline=newline) as f:
        f.write(text)


def read(path):
    with open(path, "rb") as f:
        return f.read()


def reg(key, value):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, value)[0]
    except OSError:
        return None


def shortcut(lnk):
    """(target, arguments) of a .lnk, read back by Windows' own script host - not by the code that wrote it."""
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}'); $s.TargetPath; $s.Arguments"],
                         capture_output=True, text=True, timeout=60).stdout.splitlines()
    return (out[0] if out else ""), (out[1] if len(out) > 1 else "")


GAME_SETTINGS = """{
    "game": {
        "EnableAPIAccess": false,
        "EnableGhostAll": false,
        "HUD": true,
        "announcer": 10
    },
    "graphics": {
        "fullscreen": false
    }
}"""

# ---- a made-up PC: a game, its settings, the Echo VR launcher with one version, nEVR managed by the launcher ----
game = os.path.join(box, "Library", "Software", "ready-at-dawn-echo-arena")
write(os.path.join(game, "bin", "win10", "echovr.exe"), "not a real game")
write(os.environ["ECSB_GAME_SETTINGS"], GAME_SETTINGS)
launcher = os.environ["ECSB_LAUNCHER_DIR"]
write(os.path.join(launcher, "launcher.json"), json.dumps({"library": game.replace("\\", "/"), "versions": [
    {"id": "pc-latest", "root": os.path.join(box, "Library", "Software").replace("\\", "/")}]}))
version = os.path.join(launcher, "nevr", "pc-latest")
write(os.path.join(version, "structure.json"), json.dumps({"bin": os.path.join(game, "bin", "win10").replace("\\", "/"), "id": "pc-latest"}))
LAUNCHER_YAML = ('# Written by the Echo VR launcher before every start, from its Mods page.\nplugins:\n'
                 '  - name: "NvrAssetPatches"\n    file: "NvrAssetPatches.dll"\n    enabled: true\n    args: {"logging":"normal"}\n')
write(os.path.join(version, "config.yaml"), LAUNCHER_YAML)
root = os.environ["ECSB_NEVR_ROOT"]
write(os.path.join(root, "nevr-runtime.dll"), "not a real runtime")
write(os.path.join(root, "config.yaml"), LAUNCHER_YAML)
write(os.path.join(root, "installer", "nevr-install.txt"),
      f"runtime_root={root}\ngame_dir={os.path.join(game, 'bin', 'win10')}\nrelease=6.17.0\nowner=launcher\n")
plugin = os.path.join(box, "plugin-source")
write(os.path.join(plugin, I.PLUGIN_DLL), "not a real dll")
shutil.copyfile(os.path.join(BOT, "nevr_plugin", I.PLUGIN_SHEET), os.path.join(plugin, I.PLUGIN_SHEET))
program = os.path.join(box, "download", "EchoCombatSpectatorBot-Setup.exe")
write(program, "stand-in for the built program " * 100)

try:
    # ---- finding the game ----------------------------------------------------------------------------------------
    games = I.find_games()
    check("the game is found through the launcher", len(games) == 1 and os.path.samefile(games[0]["dir"], game), repr(games))
    for label, path in (("the folder itself", game), ("its bin\\win10", os.path.join(game, "bin", "win10")),
                        ("the exe", os.path.join(game, "bin", "win10", "echovr.exe")),
                        ("the library it is in", os.path.join(box, "Library")),
                        ("the library's Software folder", os.path.join(box, "Library", "Software"))):
        found = I.game_root(path)
        check(f"game_root: {label}", bool(found) and os.path.samefile(found, game), repr(found))
    check("game_root: a folder with no game", I.game_root(box) is None)
    info = I.nevr_info()
    check("nEVR is recognised, with its release, its owner and the launcher's version folder",
          bool(info) and info["release"] == "6.17.0" and info["owner"] == "launcher"
          and [v["id"] for v in info["versions"]] == ["pc-latest"], repr(info))

    # ---- the game's API switch -----------------------------------------------------------------------------------
    settings = os.environ["ECSB_GAME_SETTINGS"]
    check("API access reads as off", I.api_access() is False)
    state, note = I.set_api_access()
    check("switching it on: changed", state == "changed", f"{state} {note}")
    check("... only that value changed, the rest byte for byte",
          read(settings).decode() == GAME_SETTINGS.replace('"EnableAPIAccess": false', '"EnableAPIAccess": true'))
    check("... a copy of the file as it was is beside it", read(settings + ".before-" + C.APP_ID).decode() == GAME_SETTINGS)
    check("... and it reads as on", I.api_access() is True)
    check("switching it on again: nothing to do", I.set_api_access()[0] == "on")
    other = os.path.join(box, "other.json")
    write(other, GAME_SETTINGS.replace('        "EnableAPIAccess": false,\n', ""))
    check("a settings file without the key: it is added", I.set_api_access(other)[0] == "changed" and I.api_access(other) is True
          and json.loads(read(other))["game"]["HUD"] is True, read(other).decode()[:120])
    write(other, GAME_SETTINGS.replace("\n", "\r\n"), encoding="utf-8-sig", newline="")
    before = read(other)
    check("a file with a byte order mark and Windows line ends keeps both",
          I.set_api_access(other)[0] == "changed" and read(other) == before.replace(b"false,\r\n        \"EnableGhostAll\"", b"true,\r\n        \"EnableGhostAll\""),
          repr(read(other)[:80]))
    check("no settings file yet: says so, writes nothing",
          I.set_api_access(os.path.join(box, "none.json"))[0] == "missing" and not os.path.exists(os.path.join(box, "none.json")))
    write(other, "this is not JSON")
    check("a file that is not JSON is left as it is", I.set_api_access(other)[0] == "failed" and read(other) == b"this is not JSON")
    write(settings, GAME_SETTINGS)   # (off again, for the install below)
    os.remove(settings + ".before-" + C.APP_ID)

    # ---- nEVR's plugin list ---------------------------------------------------------------------------------------
    entry = I._plugin_entry()
    cases = {
        "an empty file": "",
        "a list followed by other keys": 'plugins:\n  - name: "A"\n    file: "A.dll"\n    args:\n      x: 1\n\nservices:\n  socket_uri: "ws://x"\n',
        "a list at the end, no last line end": 'x-local-plugins: true\nplugins:\n  - name: "A"\n    file: "A.dll"',
        "an empty list written as []": "arena:\n  round_time: 300\nplugins: []\n",
        "no list at all": "arena:\n  round_time: 300\n",
        "a list with comments in it": 'plugins:\n  # the first\n  - name: "A"\n  # the last\n\nupdate:\n  enabled: false\n',
    }
    for label, text in cases.items():
        added = I.add_to_plugin_list(text)
        check(f"plugin list, {label}: the mod is added once", added.count(I.PLUGIN_DLL) == 1 and entry in added
              and I.add_to_plugin_list(added) == added, repr(added))
        position = added.index(entry)
        check("... inside the list (after `plugins:`, before the next key)",
              "plugins:" in added[:position] and not any(k in added[:position] for k in ("services:", "update:")), repr(added))
        check("... every line that was there is still there", all(line in added for line in text.splitlines() if line.strip() and "[]" not in line), repr(added))
        back = I.remove_from_plugin_list(added)
        check("... and taking it out again leaves no trace of it", I.PLUGIN_STEM not in back, repr(back))
    try:
        import yaml
        for label, text in cases.items():
            parsed = yaml.safe_load(I.add_to_plugin_list(text))
            names = [p.get("name") for p in parsed["plugins"]]
            check(f"plugin list, {label}: still YAML, the mod in the list", names[-1:] == [I.PLUGIN_STEM]
                  and parsed["plugins"][-1]["file"] == I.PLUGIN_DLL, repr(parsed))
    except ImportError:
        print("NOTE PyYAML is not installed: the lists were checked as text only")

    # ---- install ----------------------------------------------------------------------------------------------------
    said = []
    # (a build with a C compiler leaves the real DLL in nevr_plugin\build, where bundled_plugin() finds it: this
    # first install is of a build without the mod, wherever the test runs)
    found_plugin, I.bundled_plugin = I.bundled_plugin, lambda: None
    try:
        done = I.install(source=program, desktop=True, autostart=True, say=said.append)
    finally:
        I.bundled_plugin = found_plugin
    exe = os.path.join(os.environ["ECSB_INSTALL_DIR"], C.EXE_NAME)
    check("install: the program is in its folder", os.path.isfile(exe) and read(exe) == read(program))
    check("... it says it is installed", I.is_installed() and I.installed_version() == C.VERSION)
    start_lnk, desk_lnk = I.shortcut_paths()
    check("... Start menu shortcut points at it", os.path.isfile(start_lnk) and os.path.samefile(shortcut(start_lnk)[0], exe),
          repr(shortcut(start_lnk)) if os.path.isfile(start_lnk) else "no file")
    check("... desktop shortcut too", os.path.isfile(desk_lnk) and os.path.samefile(shortcut(desk_lnk)[0], exe))
    check("... starts with Windows: the engine, no window", reg(I.run_key(), C.APP_ID) == f'"{exe}" --engine --owner autostart'
          and I.autostart_enabled(), repr(reg(I.run_key(), C.APP_ID)))
    check("... Apps entry with an uninstaller", reg(I.uninstall_key(), "DisplayName") == C.APP_NAME
          and reg(I.uninstall_key(), "UninstallString") == f'"{exe}" --uninstall'
          and reg(I.uninstall_key(), "DisplayVersion") == C.VERSION and reg(I.uninstall_key(), "NoModify") == 1)
    check("... API access switched on, the old file kept", I.api_access() is True and done["api"] == "changed"
          and read(settings + ".before-" + C.APP_ID).decode() == GAME_SETTINGS)
    stored = C.load_settings()
    check("... its settings: the game's folder, the camera on", os.path.samefile(stored["game_dir"], game)
          and stored["camera"] == "director" and stored["port"] == 6721, repr(stored))
    check("... no nEVR mod without a DLL in the build", done["nevr"] == [] and not I.nevr_plugin_installed())

    # ---- the nEVR mod, launcher-managed ------------------------------------------------------------------------------
    written = I.install_nevr_plugin(said.append, source=plugin)
    plugins = os.path.join(version, "plugins")
    check("nEVR mod with the launcher: DLL, settings sheet and settings file in the launcher's version folder",
          written == [os.path.join(plugins, I.PLUGIN_DLL)] and all(os.path.isfile(os.path.join(plugins, n))
                                                                 for n in (I.PLUGIN_DLL, I.PLUGIN_SHEET, I.PLUGIN_SETTINGS)), repr(written))
    yaml_text = read(os.path.join(version, "config.yaml")).decode()
    check("... mods from this computer switched on, the launcher's file otherwise as it was",
          yaml_text == I.LOCAL_PLUGINS_LINE + "\n" + LAUNCHER_YAML, repr(yaml_text))
    check("... nEVR's own folder and plugin list not touched (the launcher writes them before each start)",
          read(os.path.join(root, "config.yaml")).decode() == LAUNCHER_YAML and not os.path.exists(os.path.join(root, "plugins", I.PLUGIN_DLL)))
    check("... the mod's settings file has the camera's defaults",
          json.loads(read(os.path.join(plugins, I.PLUGIN_SETTINGS))) == {k: C.DEFAULTS[k] for k in ("camera",) + C.CAMERA_KEYS})
    I.install_nevr_plugin(said.append, source=plugin)
    check("... installing it again changes nothing more", read(os.path.join(version, "config.yaml")).decode() == yaml_text)
    I.uninstall_nevr_plugin(said.append)
    check("... removing it takes its three files out", not any(os.path.exists(os.path.join(plugins, n))
                                                             for n in (I.PLUGIN_DLL, I.PLUGIN_SHEET, I.PLUGIN_SETTINGS)))

    # ---- the nEVR mod, nEVR without the launcher ----------------------------------------------------------------------
    shutil.rmtree(os.path.join(launcher, "nevr"))
    write(os.path.join(root, "installer", "nevr-install.txt"), f"runtime_root={root}\nrelease=6.16.4\n")
    written = I.install_nevr_plugin(said.append, source=plugin)
    check("nEVR mod without the launcher: DLL in nEVR's plugins folder", written == [os.path.join(root, "plugins", I.PLUGIN_DLL)]
          and os.path.isfile(written[0]), repr(written))
    yaml_text = read(os.path.join(root, "config.yaml")).decode()
    check("... and in nEVR's plugin list", yaml_text == LAUNCHER_YAML + entry, repr(yaml_text))
    check("... the list as it was is kept beside it", read(os.path.join(root, "config.yaml.before-" + C.APP_ID)).decode() == LAUNCHER_YAML)

    # ---- install again with other choices -------------------------------------------------------------------------------
    I.install(source=program, desktop=False, autostart=False, nevr_mod=False, say=said.append)
    check("install again without desktop shortcut and autostart: both gone", not os.path.exists(desk_lnk)
          and reg(I.run_key(), C.APP_ID) is None and not I.autostart_enabled() and os.path.isfile(start_lnk))

    # ---- uninstall -----------------------------------------------------------------------------------------------------
    I.set_autostart(True)
    I.uninstall(said.append)
    check("uninstall: program folder gone", not os.path.exists(os.environ["ECSB_INSTALL_DIR"]))
    check("... shortcuts gone", not os.path.exists(start_lnk) and not os.path.exists(desk_lnk))
    check("... Run value and Apps entry gone", reg(I.run_key(), C.APP_ID) is None and reg(I.uninstall_key(), "DisplayName") is None
          and not I.is_installed())
    check("... its settings and logs gone", not os.path.exists(os.environ["ECSB_DATA_DIR"]))
    check("... the nEVR mod gone from the folder and from the plugin list",
          not os.path.exists(os.path.join(root, "plugins", I.PLUGIN_DLL))
          and read(os.path.join(root, "config.yaml")).decode() == LAUNCHER_YAML, repr(read(os.path.join(root, "config.yaml")).decode()))
    check("... the game's API switch left on", I.api_access() is True)
finally:
    def drop(key):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                while True:
                    try:
                        drop(key + "\\" + winreg.EnumKey(k, 0))
                    except OSError:
                        break
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
        except OSError:
            pass
    drop(PREFIX)
    shutil.rmtree(box, ignore_errors=True)

print("\nALL PASSED" if ok else "\nFAILURES - see above")
sys.exit(0 if ok else 1)
