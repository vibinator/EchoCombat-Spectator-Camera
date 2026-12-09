"""What the app, the engine and the installer share: names, folders, the settings file, the engine's status file
and a few Windows calls (ctypes only - nothing to install).

Folders (each can be moved with an environment variable, which the tests do):
    data      %LOCALAPPDATA%\\EchoCombatSpectatorBot            ECSB_DATA_DIR      settings.json, status-<port>.json, logs\\
    program   %LOCALAPPDATA%\\Programs\\EchoCombatSpectatorBot  ECSB_INSTALL_DIR   EchoCombatSpectatorBot.exe
"""
import ctypes
import json
import os
import sys
import time
from ctypes import wintypes

APP_NAME = "Echo Combat Spectator Bot"
APP_ID = "EchoCombatSpectatorBot"
VERSION = "1.0.4"
EXE_NAME = APP_ID + ".exe"
DEFAULT_PORT = 6721          # the game's API port unless it was started with -httpport
FROZEN = bool(getattr(sys, "frozen", False))

# The camera's own settings (the same keys the camera code reads from its settings file every 5 seconds) and the
# app's. One flat JSON object, so the Echo VR launcher's settings sheet can write the same file for the nEVR mod.
CAMERA_KEYS = ("camera_behind", "camera_fixed", "camera_war_rooms", "camera_war_own", "camera_room")
DEFAULTS = {
    "camera": "director",       # "director": the bot directs; "room": only the celebration room; "game": nothing
    "camera_behind": True,
    "camera_fixed": True,
    "camera_war_rooms": True,
    "camera_war_own": True,
    "camera_room": True,
    "port": DEFAULT_PORT,
    "game_dir": "",             # ...\ready-at-dawn-echo-arena, when it was found or picked
    "launch_args": "-spectatorstream echo_combat -noovr",
    "theme": "dark",            # the window's colours: "dark" or "light"
}

# What the engine says it is doing (status file "state") and how the window words it.
STATES = {
    "starting": "Starting",
    "no_game": "Waiting for Echo VR",
    "no_match": "Echo VR is running - waiting for it to be in a match",
    "not_combat": "This match is not Echo Combat - the camera is left to the game",
    "playing": "You are playing in this match - the camera is not touched",
    "off": "Echo Combat match - the camera is left to the game (switched off under Camera)",
    "directing": "Directing the camera",
    "fault": "The camera hit a fault in this match and was left to the game (see the log)",
    "stopped": "Stopped",
}


def data_dir():
    return os.environ.get("ECSB_DATA_DIR") or os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), APP_ID)


def install_dir():
    return os.environ.get("ECSB_INSTALL_DIR") or os.path.join(
        os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Programs", APP_ID)


def settings_path():
    return os.path.join(data_dir(), "settings.json")


def status_path(port):
    return os.path.join(data_dir(), f"status-{port}.json")


def log_path(port):
    return os.path.join(data_dir(), "logs", f"engine-{port}.log")


def write_atomic(path, text):
    """Write a small text file so that a reader never sees half of it."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:   # a reader has it open this instant (Windows): try again
            if attempt == 4:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise
            time.sleep(0.02)


def read_json(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            value = json.load(f)
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def load_settings(path=None):
    """The settings with every key present (what the file leaves out or gets wrong is the default)."""
    settings = dict(DEFAULTS)
    stored = read_json(path or settings_path()) or {}
    for key, default in DEFAULTS.items():
        value = stored.get(key)
        if isinstance(default, bool):
            if isinstance(value, bool):
                settings[key] = value
        elif isinstance(default, int):
            if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535:
                settings[key] = value
        elif isinstance(value, str):
            settings[key] = value
    if settings["camera"] not in ("director", "room", "game"):
        settings["camera"] = DEFAULTS["camera"]
    if settings["theme"] not in ("dark", "light"):
        settings["theme"] = DEFAULTS["theme"]
    return settings


def save_settings(settings, path=None):
    path = path or settings_path()
    stored = read_json(path) or {}   # keys this version does not know stay as they are
    stored.update(settings)
    write_atomic(path, json.dumps(stored, indent=2) + "\n")


def read_status(port):
    """The engine's last status for this port, or None; "alive" says whether that engine is still running."""
    status = read_json(status_path(port))
    if not status:
        return None
    status["alive"] = (bool(status.get("pid")) and pid_alive(status["pid"])
                       and time.time() - float(status.get("updated") or 0) < 15)
    return status


def own_command(*args):
    """The command line that starts this program again with other arguments (the exe, or python + the script)."""
    if FROZEN:
        return [sys.executable, *args]
    return [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "ecsb_main.py"), *args]


# ---- Windows ---------------------------------------------------------------------------------------------------

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
SYNCHRONIZE = 0x00100000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
WAIT_OBJECT_0, WAIT_TIMEOUT = 0, 0x102
ERROR_ALREADY_EXISTS = 183
EVENT_MODIFY_STATE = 0x0002
TH32CS_SNAPPROCESS = 0x2

kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
kernel32.CreateEventW.restype = wintypes.HANDLE
kernel32.CreateEventW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
kernel32.OpenEventW.restype = wintypes.HANDLE
kernel32.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
kernel32.SetEvent.argtypes = (wintypes.HANDLE,)
kernel32.ResetEvent.argtypes = (wintypes.HANDLE,)
kernel32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD))
kernel32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]


kernel32.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
kernel32.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W))


def pid_alive(pid):
    """Is that process still running? (A process this user may not open counts as running.)"""
    handle = kernel32.OpenProcess(SYNCHRONIZE, False, int(pid))
    if not handle:
        return ctypes.get_last_error() == 5   # access denied: it is there
    try:
        return kernel32.WaitForSingleObject(handle, 0) == WAIT_TIMEOUT
    finally:
        kernel32.CloseHandle(handle)


def processes():
    """[(pid, exe file name)] of every running process."""
    found = []
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == wintypes.HANDLE(-1).value:
        return found
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        more = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while more:
            found.append((entry.th32ProcessID, entry.szExeFile))
            more = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)
    return found


def process_path(pid):
    """The full path of a running process's exe, or None."""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return None
    try:
        size = wintypes.DWORD(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
        return None
    finally:
        kernel32.CloseHandle(handle)


def game_processes():
    """[(pid, path or None)] of the Echo VR games that are running (echovr.exe, and copies named echovr1.exe ...)."""
    games = []
    for pid, name in processes():
        low = name.lower()
        if low.startswith("echovr") and low.endswith(".exe") and (low == "echovr.exe" or low[6:-4].isdigit()):
            games.append((pid, process_path(pid)))
    return games


class Mutex:
    """A named mutex held for as long as this object lives: one engine a port."""

    def __init__(self, name):
        self.handle = kernel32.CreateMutexW(None, False, name)
        self.first = bool(self.handle) and ctypes.get_last_error() != ERROR_ALREADY_EXISTS

    def close(self):
        if self.handle:
            kernel32.CloseHandle(self.handle)
            self.handle = None


def engine_mutex_name(port):
    return f"Local\\{APP_ID}-engine-{port}"


def stop_event_name(port):
    return f"Local\\{APP_ID}-stop-{port}"


class StopEvent:
    """The engine's side of "please stop": a named event somebody else can set."""

    def __init__(self, port):
        self.handle = kernel32.CreateEventW(None, True, False, stop_event_name(port))
        if self.handle:
            kernel32.ResetEvent(self.handle)

    def is_set(self):
        return bool(self.handle) and kernel32.WaitForSingleObject(self.handle, 0) == WAIT_OBJECT_0


def ask_engine_to_stop(port):
    """Tell the engine on this port to stop (it hands the camera back to the game first). False: there is none."""
    handle = kernel32.OpenEventW(EVENT_MODIFY_STATE, False, stop_event_name(port))
    if not handle:
        return False
    try:
        return bool(kernel32.SetEvent(handle))
    finally:
        kernel32.CloseHandle(handle)


def stop_engine(port, wait=6.0):
    """Stop the engine on this port and wait until it is gone. True when no engine is left."""
    status = read_json(status_path(port)) or {}
    pid = status.get("pid")
    ask_engine_to_stop(port)
    deadline = time.time() + wait
    while time.time() < deadline:
        if not pid or not pid_alive(pid):
            return True
        time.sleep(0.1)
    return not pid_alive(pid)
