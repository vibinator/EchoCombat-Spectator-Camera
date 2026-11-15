"""Installing and removing the bot, for this Windows user only (nothing needs administrator rights):

    the program      %LOCALAPPDATA%\\Programs\\EchoCombatSpectatorBot\\EchoCombatSpectatorBot.exe
    its data         %LOCALAPPDATA%\\EchoCombatSpectatorBot\\ (settings.json, logs)
    shortcuts        Start menu, and the desktop if wanted
    start with Windows (if wanted): the engine, without a window, from the user's Run key
    Apps list        an entry with an uninstaller ("Installed apps" in Windows' settings)
    the game         "EnableAPIAccess": true in %LOCALAPPDATA%\\rad\\loneecho\\settings_mp_v2.json (a copy of the file
                     as it was is kept beside it) - the one thing it changes that is the game's
    nEVR (if the game runs on nEVR runtime and this build carries the mod's DLL, and it is asked for):
                     EchoCombatSpectatorBot.dll into the plugins folder(s) nEVR / the Echo VR launcher load from

Removing takes all of that away again except the game's API switch (other tools use it too) and its backup.

Every place can be moved with an environment variable; the tests use that to install into a scratch folder:
    ECSB_INSTALL_DIR, ECSB_DATA_DIR (ecsb_common), ECSB_STARTMENU_DIR, ECSB_DESKTOP_DIR, ECSB_GAME_SETTINGS,
    ECSB_NEVR_ROOT, ECSB_LAUNCHER_DIR, ECSB_REG_PREFIX (registry keys under HKCU\\<prefix>\\ instead of the real
    ones), ECSB_NO_SYSTEM_SEARCH=1 (look for the game only where the settings and those folders say).
"""
import ctypes
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import winreg
from ctypes import wintypes

import ecsb_common as C

PLUGIN_STEM = C.APP_ID                      # EchoCombatSpectatorBot.dll, EchoCombatSpectatorBot.plugin.json
PLUGIN_DLL = PLUGIN_STEM + ".dll"
PLUGIN_SHEET = PLUGIN_STEM + ".plugin.json"
PLUGIN_SETTINGS = PLUGIN_STEM + ".json"     # the mod's settings file (the launcher's settings sheet writes it)
LOCAL_PLUGINS_LINE = "x-local-plugins: true"
APP_QUIT_EVENT = f"Local\\{C.APP_ID}-app-quit"
GAME_FOLDER = "ready-at-dawn-echo-arena"


# ---- where things are -----------------------------------------------------------------------------------------

def _reg(path_real, path_test):
    prefix = os.environ.get("ECSB_REG_PREFIX")
    return f"{prefix}\\{path_test}" if prefix else path_real


def uninstall_key():
    return _reg(r"Software\Microsoft\Windows\CurrentVersion\Uninstall" + "\\" + C.APP_ID, "Uninstall\\" + C.APP_ID)


def run_key():
    return _reg(r"Software\Microsoft\Windows\CurrentVersion\Run", "Run")


def _known_folder(guid):
    path = ctypes.c_wchar_p()
    try:
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(_guid(guid)), 0, None, ctypes.byref(path)) != 0:
            return None
        return path.value
    finally:
        ctypes.windll.ole32.CoTaskMemFree(path)


def start_menu_dir():
    return (os.environ.get("ECSB_STARTMENU_DIR") or _known_folder("{A77F5D77-2E2B-44C3-A6A2-ABA601054A51}")
            or os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs"))


def desktop_dir():
    return (os.environ.get("ECSB_DESKTOP_DIR") or _known_folder("{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}")
            or os.path.join(os.path.expanduser("~"), "Desktop"))


def game_settings_file():
    return os.environ.get("ECSB_GAME_SETTINGS") or os.path.join(
        os.environ.get("LOCALAPPDATA", ""), "rad", "loneecho", "settings_mp_v2.json")


def nevr_root():
    return os.environ.get("ECSB_NEVR_ROOT") or os.path.join(os.environ.get("LOCALAPPDATA", ""), "nevr", "echovr")


def launcher_dir():
    return os.environ.get("ECSB_LAUNCHER_DIR") or os.path.join(os.environ.get("LOCALAPPDATA", ""), "EchoVR_Launcher")


def installed_exe():
    return os.path.join(C.install_dir(), C.EXE_NAME)


def installed_version():
    """The version in the Apps list entry, or None when it is not installed."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, uninstall_key()) as key:
            return str(winreg.QueryValueEx(key, "DisplayVersion")[0])
    except OSError:
        return None


def is_installed():
    return installed_version() is not None and os.path.isfile(installed_exe())


def running_installed():
    """This program is the installed copy (not a download being run from somewhere else)."""
    return C.FROZEN and os.path.normcase(os.path.abspath(sys.executable)) == os.path.normcase(os.path.abspath(installed_exe()))


# ---- the game -------------------------------------------------------------------------------------------------

def game_root(path):
    """The folder that holds bin\\win10\\echovr.exe for a path that is that folder, something inside it, or a
    library it is in. None when there is no game there."""
    if not path:
        return None
    path = os.path.normpath(os.path.expandvars(str(path).strip().strip('"')))
    if os.path.isfile(path):
        path = os.path.dirname(path)
    tries = [path, os.path.dirname(path), os.path.dirname(os.path.dirname(path)),
             os.path.join(path, GAME_FOLDER), os.path.join(path, "Software", GAME_FOLDER),
             os.path.join(path, "Software", "Software", GAME_FOLDER)]
    for folder in tries:
        if os.path.isfile(os.path.join(folder, "bin", "win10", "echovr.exe")):
            return folder
    return None


def game_exe(root):
    return os.path.join(root, "bin", "win10", "echovr.exe")


def _launcher_paths():
    paths = []
    base = launcher_dir()
    state = C.read_json(os.path.join(base, "launcher.json")) or {}
    if isinstance(state.get("library"), str):
        paths.append(state["library"])
    for version in state.get("versions") or []:
        if isinstance(version, dict) and isinstance(version.get("root"), str):
            paths.append(version["root"])
    for structure in glob.glob(os.path.join(base, "nevr", "*", "structure.json")):
        found = (C.read_json(structure) or {}).get("bin")
        if isinstance(found, str):
            paths.append(found)
    return paths


def _oculus_paths():
    paths = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Oculus VR, LLC\Oculus\Libraries") as libs:
            for i in range(64):
                try:
                    name = winreg.EnumKey(libs, i)
                except OSError:
                    break
                with winreg.OpenKey(libs, name) as lib:
                    for value in ("OriginalPath", "Path"):
                        try:
                            paths.append(str(winreg.QueryValueEx(lib, value)[0]))
                        except OSError:
                            pass
    except OSError:
        pass
    for key in (r"SOFTWARE\WOW6432Node\Oculus VR, LLC\Oculus", r"SOFTWARE\Oculus VR, LLC\Oculus"):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
                paths.append(str(winreg.QueryValueEx(k, "Base")[0]))
        except OSError:
            pass
    return paths


def _common_paths():
    paths = []
    for drive in "CDEFGH":
        root = drive + ":\\"
        if not os.path.isdir(root):
            continue
        paths += [root + r"Program Files\Oculus", root + r"Program Files\Meta Horizon", root + "Oculus",
                  root + r"Oculus\Software", root + "EchoVR", root + r"Games\Oculus"]
        paths += glob.glob(root + r"EchoVR\versions\*")
    return paths


def find_games():
    """The Echo VR installs on this PC, the likeliest first: [{"dir", "exe", "found"}] ("found": how it was found)."""
    sources = [("the bot's settings", [C.load_settings().get("game_dir")])]
    nevr = nevr_info()
    if os.environ.get("ECSB_NO_SYSTEM_SEARCH") != "1":
        sources.append(("a running game", [path for _pid, path in C.game_processes() if path]))
    sources.append(("the Echo VR launcher", _launcher_paths()))
    sources.append(("nEVR's install record", [nevr["game_dir"]] if nevr and nevr.get("game_dir") else []))
    if os.environ.get("ECSB_NO_SYSTEM_SEARCH") != "1":
        sources.append(("the Meta / Oculus library", _oculus_paths()))
        sources.append(("the usual folders", _common_paths()))
    games, seen = [], set()
    for found, paths in sources:
        for path in paths:
            try:
                root = game_root(path)
            except OSError:
                root = None
            if root and os.path.normcase(root) not in seen:
                seen.add(os.path.normcase(root))
                games.append({"dir": root, "exe": game_exe(root), "found": found})
    return games


def nevr_info():
    """What is known of nEVR runtime on this PC, or None when it is not installed:
    {"root", "release", "owner" ("launcher" when the Echo VR launcher manages it), "game_dir",
     "versions": [{"id", "dir", "bin"}] (the launcher's folder for each game version, where its mods are kept)}"""
    root = nevr_root()
    if not os.path.isfile(os.path.join(root, "nevr-runtime.dll")):
        return None
    info = {"root": root, "release": "", "owner": "", "game_dir": "", "versions": []}
    try:
        with open(os.path.join(root, "installer", "nevr-install.txt"), encoding="utf-8", errors="replace") as f:
            for line in f:
                key, _, value = line.strip().partition("=")
                if key in ("release", "owner", "game_dir"):
                    info[key] = value
    except OSError:
        pass
    for structure in sorted(glob.glob(os.path.join(launcher_dir(), "nevr", "*", "structure.json"))):
        folder = os.path.dirname(structure)
        info["versions"].append({"id": os.path.basename(folder), "dir": folder,
                                 "bin": (C.read_json(structure) or {}).get("bin") or ""})
    return info


def api_access(path=None):
    """True / False: what the game's settings say of API access. None: no settings file yet (the game has not been
    started on this PC), or it cannot be read."""
    try:
        with open(path or game_settings_file(), encoding="utf-8-sig") as f:
            settings = json.load(f)
        value = (settings.get("game") or {}).get("EnableAPIAccess")
        return value if isinstance(value, bool) else False
    except (OSError, ValueError, AttributeError):
        return None


def set_api_access(path=None):
    """Switch API access on in the game's settings. Only that one value is changed: the rest of the file stays
    byte for byte, and a copy of it as it was is kept beside it. Returns (state, note): state "on" (it was on
    already), "changed", "missing" (no settings file yet) or "failed"."""
    path = path or game_settings_file()
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return "missing", "the game has not written its settings file yet: start Echo VR once, then open the bot again"
    try:
        text = raw.decode("utf-8-sig")
        settings = json.loads(text)
    except ValueError:
        return "failed", "the game's settings file could not be read as JSON - left as it is"
    if isinstance(settings.get("game"), dict) and settings["game"].get("EnableAPIAccess") is True:
        return "on", ""
    found = re.search(r'("EnableAPIAccess"\s*:\s*)(false|0|null)', text)
    if found:
        changed = text[:found.start(2)] + "true" + text[found.end(2):]
    else:
        opened = re.search(r'"game"\s*:\s*\{(\s*)', text)
        if not opened:
            return "failed", 'the game\'s settings file has no "game" section - left as it is'
        changed = text[:opened.end()] + '"EnableAPIAccess": true,' + opened.group(1) + text[opened.end():]
    try:
        check = json.loads(changed)
        assert check["game"]["EnableAPIAccess"] is True
    except (ValueError, KeyError, AssertionError, TypeError):
        return "failed", "could not switch API access on without disturbing the file - left as it is"
    backup = path + ".before-" + C.APP_ID
    try:
        if not os.path.exists(backup):
            shutil.copy2(path, backup)
        bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
        tmp = path + ".ecsb.tmp"
        with open(tmp, "wb") as f:
            f.write(bom + changed.encode("utf-8"))
        os.replace(tmp, path)
    except OSError as e:
        return "failed", f"the game's settings file could not be written ({e})"
    note = "Echo VR is running: API access is on from its next start" if C.game_processes() else ""
    return "changed", note


# ---- shortcuts (the shell's own ShellLink object, through ctypes) ------------------------------------------------

class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


def _guid(text):
    g = GUID()
    ctypes.windll.ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(g))
    return g


def _com(obj, index, *args, argtypes=(), restype=ctypes.HRESULT):
    """Call method number `index` of a COM object (a failed HRESULT raises OSError)."""
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(table[index])(obj, *args)


def create_shortcut(lnk, target, arguments="", description="", workdir=None, icon=None):
    """Write a .lnk shortcut."""
    ole32 = ctypes.windll.ole32
    ole32.CoCreateInstance.argtypes = (ctypes.POINTER(GUID), ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(GUID),
                                       ctypes.POINTER(ctypes.c_void_p))
    started = ole32.CoInitializeEx(None, 2) in (0, 1)   # (already initialised another way on this thread: fine too)
    link, persist = ctypes.c_void_p(), ctypes.c_void_p()
    try:
        hr = ole32.CoCreateInstance(ctypes.byref(_guid("{00021401-0000-0000-C000-000000000046}")), None, 1,
                                    ctypes.byref(_guid("{000214F9-0000-0000-C000-000000000046}")), ctypes.byref(link))
        if hr != 0 or not link:
            raise OSError(f"could not create a shortcut object (0x{hr & 0xFFFFFFFF:08X})")
        text = (ctypes.c_wchar_p,)
        _com(link, 20, target, argtypes=text)                                   # SetPath
        _com(link, 11, arguments, argtypes=text)                                # SetArguments
        _com(link, 7, description[:259], argtypes=text)                         # SetDescription
        _com(link, 9, workdir or os.path.dirname(target), argtypes=text)        # SetWorkingDirectory
        _com(link, 17, icon or target, 0, argtypes=(ctypes.c_wchar_p, ctypes.c_int))   # SetIconLocation
        _com(link, 0, ctypes.byref(_guid("{0000010B-0000-0000-C000-000000000046}")), ctypes.byref(persist),
             argtypes=(ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)))   # QueryInterface(IPersistFile)
        os.makedirs(os.path.dirname(lnk), exist_ok=True)
        _com(persist, 6, lnk, True, argtypes=(ctypes.c_wchar_p, wintypes.BOOL))  # Save
    finally:
        for obj in (persist, link):
            if obj:
                _com(obj, 2, restype=ctypes.c_ulong)                             # Release
        if started:
            ole32.CoUninitialize()


def shortcut_paths():
    name = C.APP_NAME + ".lnk"
    return os.path.join(start_menu_dir(), name), os.path.join(desktop_dir(), name)


# ---- start with Windows ----------------------------------------------------------------------------------------

def autostart_command(exe=None):
    return f'"{exe or installed_exe()}" --engine --owner autostart'


def autostart_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run_key()) as key:
            return bool(winreg.QueryValueEx(key, C.APP_ID)[0])
    except OSError:
        return False


def set_autostart(on, exe=None):
    if on:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, run_key()) as key:
            winreg.SetValueEx(key, C.APP_ID, 0, winreg.REG_SZ, autostart_command(exe))
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run_key(), 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, C.APP_ID)
        except OSError:
            pass


# ---- running copies ----------------------------------------------------------------------------------------------

def engine_ports():
    """The ports engines have reported on (status files in the data folder)."""
    ports = []
    for path in glob.glob(os.path.join(C.data_dir(), "status-*.json")):
        try:
            ports.append(int(os.path.basename(path)[7:-5]))
        except ValueError:
            pass
    return ports


def stop_everything(say=lambda text: None):
    """Stop the engines and any window of the installed program, so that its file can be replaced or removed."""
    for port in set(engine_ports()) | {C.load_settings()["port"]}:
        status = C.read_status(port)
        if status and status.get("alive"):
            say(f"Stopping the camera engine on port {port}")
            C.stop_engine(port)
    handle = C.kernel32.OpenEventW(C.EVENT_MODIFY_STATE, False, APP_QUIT_EVENT)
    if handle:
        C.kernel32.SetEvent(handle)
        C.kernel32.CloseHandle(handle)
    target = os.path.normcase(os.path.abspath(installed_exe()))
    # (a built program runs as two processes - a small one that unpacks it, and the program: both are "us")
    us = {os.getpid(), os.getppid()}
    deadline = time.time() + 6.0
    while True:
        others = [pid for pid, name in C.processes() if name.lower() == C.EXE_NAME.lower() and pid not in us
                  and os.path.normcase(C.process_path(pid) or "") == target]
        if not others:
            return True
        if time.time() > deadline:
            break
        time.sleep(0.2)
    for pid in others:   # still there: end them (their work is done - the engines have handed the camera back)
        handle = C.kernel32.OpenProcess(0x0001, False, pid)   # PROCESS_TERMINATE
        if handle:
            C.kernel32.TerminateProcess(handle, 1)
            C.kernel32.CloseHandle(handle)
    time.sleep(0.5)
    return True


# ---- the nEVR mod -------------------------------------------------------------------------------------------------

def bundled_plugin():
    """The folder with the nEVR mod's files inside this program (EchoCombatSpectatorBot.dll and its settings
    sheet), or None when this build does not carry the DLL."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    for folder in (os.path.join(base, "nevr_plugin"), os.path.join(base, "nevr_plugin", "build")):
        if os.path.isfile(os.path.join(folder, PLUGIN_DLL)):
            return folder
    return None


def _yaml_has_local_plugins(text):
    return any(re.match(r"x-local-plugins\s*:\s*[\"']?(true|yes|on)\b", line, re.I) for line in text.splitlines())


def _plugin_entry():
    return f'  - name: "{PLUGIN_STEM}"\n    file: "{PLUGIN_DLL}"\n    enabled: true\n'


def add_to_plugin_list(text):
    """nEVR's config.yaml with this mod added to its `plugins:` list (unchanged when it is there already)."""
    if re.search(r"^\s*file\s*:\s*[\"']?" + re.escape(PLUGIN_DLL), text, re.M | re.I):
        return text
    lines = text.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if re.match(r"plugins\s*:\s*(#.*)?$", line.rstrip("\r\n"))), None)
    if start is None:
        empty = next((i for i, line in enumerate(lines) if re.match(r"plugins\s*:\s*\[\s*\]\s*(#.*)?$", line.rstrip("\r\n"))), None)
        if empty is not None:
            lines[empty] = "plugins:\n" + _plugin_entry()
            return "".join(lines)
        if text and not text.endswith("\n"):
            text += "\n"
        return text + "plugins:\n" + _plugin_entry()
    end = start + 1   # the list goes on while lines are indented, blank or comments
    last = start
    while end < len(lines):
        bare = lines[end].rstrip("\r\n")
        if bare.strip() == "" or bare.lstrip().startswith("#"):
            end += 1
            continue
        if bare[:1] in (" ", "\t") or bare.startswith("- "):
            last = end
            end += 1
            continue
        break
    if not lines[last].endswith("\n"):
        lines[last] += "\n"
    lines.insert(last + 1, _plugin_entry())
    return "".join(lines)


def remove_from_plugin_list(text):
    """The reverse of add_to_plugin_list: our entry (its `- name:` line and the lines that belong to it) taken out."""
    lines = text.splitlines(keepends=True)
    out, i = [], 0
    while i < len(lines):
        if re.match(r"\s*-\s*name\s*:\s*[\"']?" + re.escape(PLUGIN_STEM) + r"[\"']?\s*$", lines[i].rstrip("\r\n")):
            indent = len(lines[i]) - len(lines[i].lstrip())
            i += 1
            while i < len(lines) and lines[i].strip() and (len(lines[i]) - len(lines[i].lstrip())) > indent:
                i += 1
            continue
        out.append(lines[i])
        i += 1
    return "".join(out)


def nevr_plugin_targets(info):
    """Where the mod's DLL goes: [(plugins folder, config.yaml beside it, kind)].
    The Echo VR launcher keeps each game version's mods in a folder of its own and copies them into nEVR's root
    before every start, writing nEVR's plugin list itself: there the DLL goes into those folders and "mods from
    your computer" is switched on (x-local-plugins: true, a line the launcher keeps). Without the launcher the
    DLL goes into nEVR's own plugins folder and is added to its plugin list."""
    targets = [(os.path.join(v["dir"], "plugins"), os.path.join(v["dir"], "config.yaml"), "launcher")
               for v in info.get("versions") or []]
    if not targets or info.get("owner") != "launcher":
        targets.append((os.path.join(info["root"], "plugins"), os.path.join(info["root"], "config.yaml"), "nevr"))
    return targets


def install_nevr_plugin(say=lambda text: None, source=None):
    """Put the mod where nEVR loads plugins from. Returns the list of DLLs written ([] when there is nothing to do:
    no nEVR here, or no DLL in this build)."""
    info = nevr_info()
    source = source or bundled_plugin()
    if not info or not source:
        return []
    written = []
    for plugins, config, kind in nevr_plugin_targets(info):
        os.makedirs(plugins, exist_ok=True)
        shutil.copyfile(os.path.join(source, PLUGIN_DLL), os.path.join(plugins, PLUGIN_DLL))
        sheet = os.path.join(source, PLUGIN_SHEET)
        if os.path.isfile(sheet):
            shutil.copyfile(sheet, os.path.join(plugins, PLUGIN_SHEET))
        settings = os.path.join(plugins, PLUGIN_SETTINGS)
        if not os.path.exists(settings):   # the mod's settings, with the defaults (the launcher's sheet edits it)
            C.write_atomic(settings, json.dumps({k: C.DEFAULTS[k] for k in ("camera",) + C.CAMERA_KEYS}, indent=2) + "\n")
        try:
            with open(config, encoding="utf-8") as f:
                text = f.read()
        except OSError:
            text = ""
        if kind == "launcher":
            if not _yaml_has_local_plugins(text):
                if not os.path.exists(config + ".before-" + C.APP_ID) and text:
                    shutil.copyfile(config, config + ".before-" + C.APP_ID)
                C.write_atomic(config, LOCAL_PLUGINS_LINE + "\n" + text)
                say(f"Switched on mods from this computer for the launcher's game version {os.path.basename(os.path.dirname(plugins))}")
        else:
            changed = add_to_plugin_list(text)
            if changed != text:
                if not os.path.exists(config + ".before-" + C.APP_ID) and text:
                    shutil.copyfile(config, config + ".before-" + C.APP_ID)
                C.write_atomic(config, changed)
        written.append(os.path.join(plugins, PLUGIN_DLL))
        say(f"nEVR mod installed: {os.path.join(plugins, PLUGIN_DLL)}")
    return written


def nevr_plugin_installed():
    """The places the mod's DLL is in now."""
    info = nevr_info()
    if not info:
        return []
    folders = [p for p, _c, _k in nevr_plugin_targets(info)]
    root = os.path.join(info["root"], "plugins")
    if root not in folders:
        folders.append(root)
    return [os.path.join(p, PLUGIN_DLL) for p in folders if os.path.isfile(os.path.join(p, PLUGIN_DLL))]


def uninstall_nevr_plugin(say=lambda text: None):
    """Take the mod's files out again, and its entry out of nEVR's plugin list. "Mods from this computer" stays
    as it is: other mods may need it."""
    info = nevr_info()
    if not info:
        return
    folders = {p: (c, k) for p, c, k in nevr_plugin_targets(info)}
    folders.setdefault(os.path.join(info["root"], "plugins"), (os.path.join(info["root"], "config.yaml"), "nevr"))
    for plugins, (config, kind) in folders.items():
        for name in (PLUGIN_DLL, PLUGIN_SHEET, PLUGIN_SETTINGS):
            path = os.path.join(plugins, name)
            if os.path.isfile(path):
                try:
                    os.remove(path)
                    say(f"Removed {path}")
                except OSError as e:
                    say(f"Could not remove {path} ({e}) - is Echo VR running?")
        if kind == "nevr":
            try:
                with open(config, encoding="utf-8") as f:
                    text = f.read()
                changed = remove_from_plugin_list(text)
                if changed != text:
                    C.write_atomic(config, changed)
            except OSError:
                pass


# ---- install, uninstall --------------------------------------------------------------------------------------------

def install(source=None, desktop=True, autostart=True, nevr_mod=True, say=lambda text: None):
    """Install (or update) the program for this user. `source`: the exe to install (this one, when it is a built
    program). Returns a dict of what was done; raises OSError when the program itself could not be put in place."""
    source = os.path.abspath(source or sys.executable)
    target = installed_exe()
    done = {"exe": target, "notes": []}
    stop_everything(say)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    if os.path.normcase(source) != os.path.normcase(os.path.abspath(target)):
        say(f"Copying the program to {os.path.dirname(target)}")
        shutil.copyfile(source, target + ".new")
        os.replace(target + ".new", target)

    settings = C.load_settings()
    games = find_games()
    if games and not game_root(settings.get("game_dir")):
        settings["game_dir"] = games[0]["dir"]
    C.save_settings(settings)
    done["game"] = settings.get("game_dir") or ""
    say(f"Echo VR: {done['game']}" if done["game"] else "Echo VR was not found on this PC (the bot still works once "
        "a game is running; pick the game's folder in the window to start it from there)")

    state, note = set_api_access()
    done["api"] = state
    say({"on": "API access was already on in the game's settings",
         "changed": "Switched API access on in the game's settings (a copy of the file as it was is beside it)",
         "missing": "API access could not be switched on yet: " + note,
         "failed": "API access could not be switched on: " + note}[state])
    if note and state == "changed":
        say(note)
        done["notes"].append(note)

    start_lnk, desk_lnk = shortcut_paths()
    for lnk, wanted in ((start_lnk, True), (desk_lnk, desktop)):
        try:
            if wanted:
                create_shortcut(lnk, target, description="Directs the spectator camera in Echo Combat matches")
            elif os.path.exists(lnk):
                os.remove(lnk)
        except OSError as e:
            done["notes"].append(f"shortcut {lnk}: {e}")
            say(f"Could not write the shortcut {lnk} ({e})")
    set_autostart(autostart, target)
    say("Starts with Windows: " + ("yes (the camera engine, without a window)" if autostart else "no"))

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, uninstall_key()) as key:
        for name, value in (("DisplayName", C.APP_NAME), ("DisplayVersion", C.VERSION), ("Publisher", "ECRanked"),
                            ("InstallLocation", os.path.dirname(target)), ("DisplayIcon", target),
                            ("UninstallString", f'"{target}" --uninstall'),
                            ("QuietUninstallString", f'"{target}" --uninstall --quiet'),
                            ("InstallDate", time.strftime("%Y%m%d"))):
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
        for name, value in (("NoModify", 1), ("NoRepair", 1), ("EstimatedSize", max(1, os.path.getsize(target) // 1024))):
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, value)

    done["nevr"] = []
    info = nevr_info()
    if info:
        say(f"nEVR runtime {info.get('release') or '(version unknown)'} is installed"
            + (" (managed by the Echo VR launcher)" if info.get("owner") == "launcher" else ""))
        if nevr_mod and bundled_plugin():
            try:
                done["nevr"] = install_nevr_plugin(say)
            except OSError as e:
                done["notes"].append(f"nEVR mod: {e}")
                say(f"The nEVR mod could not be installed ({e}) - is Echo VR running?")
    say("Installed.")
    return done


def uninstall(say=lambda text: None, keep_data=False):
    """Remove everything install() put there. The folder of the running program is removed a moment after it ends."""
    stop_everything(say)
    set_autostart(False)
    for lnk in shortcut_paths():
        try:
            if os.path.exists(lnk):
                os.remove(lnk)
        except OSError as e:
            say(f"Could not remove {lnk} ({e})")
    try:
        uninstall_nevr_plugin(say)
    except OSError as e:
        say(f"nEVR mod: {e}")
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, uninstall_key())
    except OSError:
        pass
    if not keep_data:
        shutil.rmtree(C.data_dir(), ignore_errors=True)
    folder = C.install_dir()
    if os.path.isdir(folder):
        inside = C.FROZEN and os.path.normcase(os.path.abspath(sys.executable)).startswith(
            os.path.normcase(os.path.abspath(folder)) + os.sep)
        if inside:
            # a running exe cannot delete itself: a hidden cmd does it once this program has ended (it tries every
            # second for ten seconds, then gives up)
            subprocess.Popen(f'cmd /c for /l %i in (1,1,10) do (ping 127.0.0.1 -n 2 >nul & rmdir /s /q "{folder}" 2>nul '
                             f'& if not exist "{folder}" exit)',
                             creationflags=0x08000000, close_fds=True, cwd=os.environ.get("TEMP") or None)
        else:
            shutil.rmtree(folder, ignore_errors=True)
    say("Removed. API access in the game's settings was left on (other tools use it too).")


def main(argv):
    quiet = "--quiet" in argv
    lines = []

    def say(text):
        lines.append(text)
        if sys.stdout is not None:
            try:
                print(text, flush=True)
            except (OSError, ValueError):
                pass

    if "--uninstall" in argv:
        if not quiet:
            import tkinter
            from tkinter import messagebox
            root = tkinter.Tk()
            root.withdraw()
            if not messagebox.askyesno(C.APP_NAME, f"Remove {C.APP_NAME} from this PC?\n\nIts settings and logs go too. "
                                       "API access in the game's settings stays on.", parent=root):
                return 1
        uninstall(say)
        if not quiet:
            messagebox.showinfo(C.APP_NAME, f"{C.APP_NAME} has been removed.", parent=root)
        return 0
    if not quiet:   # the window does it (with its one button)
        import ecsb_app
        return ecsb_app.main(["--install-page"] + [a for a in argv if a != "--install"])
    if not C.FROZEN and "--source" not in argv:
        say("--install --quiet needs the built program (or --source PATH to an exe to install)")
        return 2
    source = argv[argv.index("--source") + 1] if "--source" in argv else None
    try:
        install(source, desktop="--no-desktop" not in argv, autostart="--no-autostart" not in argv,
                nevr_mod="--no-nevr" not in argv, say=say)
    except OSError as e:
        say(f"Install failed: {e}")
        return 1
    return 0
