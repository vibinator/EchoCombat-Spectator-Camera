"""The nEVR mod's DLL, loaded the way nEVR loads a plugin and called through its exports - outside the game.

    python test_plugin.py [EchoCombatSpectatorBot.dll] [--exe PATH\\EchoCombatSpectatorBot.exe]
        (defaults: ..\\nevr_plugin\\build\\EchoCombatSpectatorBot.dll and the built program in ..\\dist)

Each case runs in a process of its own whose command line is what a game's would be (this file starts itself
again as "the game": python test_plugin.py --host DLL ... -spectatorstream ...), because the plugin reads the
command line of the process it is in. What is checked: the DLL's exports (both spellings) and what it needs; what
it says of itself; that it does nothing in a game that is not a spectator, in one started with -httpport, and
with ECSB_DISABLE set; that it fails cleanly when the engine is not installed; that with a host that knows no log
(a v5 context with rubbish after it) it still works; and - with the built program at hand - that it starts the
engine for a spectator game, that the engine directs the stand-in game, and that Shutdown stops it.

What this cannot show: the DLL inside a real game under a real nEVR. That needs a game.
"""
import ctypes
import glob
import json
import os
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes

HERE = os.path.dirname(os.path.abspath(__file__))
BOT = os.path.dirname(HERE)
sys.path.insert(0, BOT)
sys.path.insert(0, HERE)
PORT = 6798


class Info(ctypes.Structure):
    _fields_ = [("name", ctypes.c_char_p), ("description", ctypes.c_char_p), ("version_major", ctypes.c_uint32),
                ("version_minor", ctypes.c_uint32), ("version_patch", ctypes.c_uint32)]


LOGFN = ctypes.CFUNCTYPE(None, ctypes.c_char_p, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_uint32)


class Context(ctypes.Structure):
    _fields_ = [("base_addr", ctypes.c_size_t), ("net_game", ctypes.c_void_p), ("game_state", ctypes.c_uint32),
                ("flags", ctypes.c_uint32), ("ctx_size", ctypes.c_uint32), ("get_plugin_count", ctypes.c_void_p),
                ("get_plugin_info", ctypes.c_void_p), ("plugin_id", ctypes.c_char_p), ("log", LOGFN)]


def host(dll, options):
    """Be the game: load the plugin as nEVR does, call it, print what happened as one JSON line."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LoadLibraryExW.restype = wintypes.HMODULE
    kernel32.LoadLibraryExW.argtypes = (wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD)
    handle = kernel32.LoadLibraryExW(os.path.abspath(dll), None, 0x00000100 | 0x00000800)   # its folder + System32 only
    if not handle:
        print(json.dumps({"loaded": False, "error": ctypes.get_last_error()}))
        return 1
    lib = ctypes.CDLL(dll, handle=handle)
    prefix = "Nvr" if "old-names" in options else "Nevr"
    get_info = getattr(lib, prefix + "PluginGetInfo")
    get_info.restype = Info
    info = get_info()
    api = getattr(lib, prefix + "PluginGetApiVersion")
    api.restype = ctypes.c_uint32
    caps = getattr(lib, prefix + "PluginGetCapabilities")
    caps.restype = ctypes.c_uint32
    logs = []

    def log(plugin_id, level, message, _fields, _count):
        logs.append([(plugin_id or b"").decode(errors="replace"), level, (message or b"").decode(errors="replace")])

    keep = LOGFN(log)
    ctx = Context(base_addr=0x140000000, flags=0x04, ctx_size=ctypes.sizeof(Context), plugin_id=b"host-given-id", log=keep)
    if "v5" in options:   # a host from before ctx->log: 48 bytes count, what follows is rubbish it must not touch
        ctx.ctx_size = 48
        ctypes.memset(ctypes.byref(ctx, 48), 0xEE, ctypes.sizeof(Context) - 48)
    init = getattr(lib, prefix + ("PluginInit" if "plain-init" in options else "PluginInitEx"))
    init.restype = ctypes.c_int
    args = json.dumps({"any_port": "true"}).encode() if "any-port" in options else b"{}"
    result = init(ctypes.byref(ctx)) if "plain-init" in options else init(ctypes.byref(ctx), args)
    again = init(ctypes.byref(ctx)) if "plain-init" in options else init(ctypes.byref(ctx), args)
    out = {"loaded": True, "name": info.name.decode(), "description": info.description.decode(),
           "version": f"{info.version_major}.{info.version_minor}.{info.version_patch}", "api": api(), "caps": caps(),
           "init": result, "init_again": again, "logs": logs, "pid": os.getpid()}
    if "wait" in options:   # stay "running" until the test has seen the engine at work, then shut down as nEVR does
        print(json.dumps(out), flush=True)
        sys.stdin.readline()
        getattr(lib, prefix + "PluginShutdown")()
        print(json.dumps({"shutdown": True}), flush=True)
        time.sleep(0.5)
        return 0
    getattr(lib, prefix + "PluginShutdown")()
    print(json.dumps(out), flush=True)
    return 0


if "--host" in sys.argv:
    at = sys.argv.index("--host")
    sys.exit(host(sys.argv[at + 1], sys.argv[at + 2].split(",")))

# ---- the test ---------------------------------------------------------------------------------------------------
import build  # noqa: E402
import ecsb_common as C  # noqa: E402
import fake_game  # noqa: E402

args = [a for a in sys.argv[1:] if not a.startswith("--")]
exe = sys.argv[sys.argv.index("--exe") + 1] if "--exe" in sys.argv else next(
    iter(sorted(glob.glob(os.path.join(BOT, "dist", "*-Setup-*.exe")))), None)
if "--exe" in sys.argv:
    args = [a for a in args if a != exe]
dll = args[0] if args else os.path.join(BOT, "nevr_plugin", "build", C.APP_ID + ".dll")
if not os.path.isfile(dll):
    print(f"SKIP: no DLL at {dll} (build.py builds it when a C compiler is found)")
    sys.exit(0)
ok = True
box = tempfile.mkdtemp(prefix="ecsb-plugin-test-")


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""), flush=True)


def game(options, *command_line, env=None, wait=False):
    """Start "a game" with that command line; returns what the plugin did in it (or the process, with wait)."""
    full = dict(os.environ, LOCALAPPDATA=os.path.join(box, "empty-localappdata"), ECSB_DATA_DIR=os.path.join(box, "data"))
    full.pop("ECSB_ENGINE", None)
    full.pop("ECSB_DISABLE", None)
    full.update(env or {})
    cmd = [sys.executable, os.path.abspath(__file__), "--host", dll, options or "-", *command_line]
    if wait:
        return subprocess.Popen(cmd, env=full, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    done = subprocess.run(cmd, env=full, capture_output=True, text=True, timeout=120)
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"loaded": False, "error": f"exit {done.returncode}: {done.stdout[-300:]} {done.stderr[-300:]}"}


def said(result, text):
    return any(text in line[2] for line in result.get("logs") or [])


print(f"DLL under test: {dll}\nprogram: {exe or '(none built: the part that starts the engine is skipped)'}")
check("the file: 64-bit, exports under both spellings, needs only Windows' own DLLs", build.check_plugin(dll) is None,
      str(build.check_plugin(dll)))

r = game("", "-noovr")
check("loads the way nEVR loads a plugin", r.get("loaded"), repr(r))
check("says what it is", r.get("name") == "combat-spectator-bot" and r.get("version") == C.VERSION.split("-")[0]
      and "spectator" in (r.get("description") or "").lower(), repr(r))
check("api version 5, capabilities cosmetic + network", r.get("api") == 5 and r.get("caps") == 0x12, repr(r))
check("a game that is not a spectator: init succeeds and it does nothing",
      r.get("init") == 0 and said(r, "not a spectator") and not said(r, "engine started"), repr(r))
check("... its lines reach the host's log under the id the host gave it",
      bool(r.get("logs")) and all(line[0] == "host-given-id" for line in r["logs"]), repr(r.get("logs")))
check("... a second init call does nothing more", r.get("init_again") == 0)

r = game("old-names", "-noovr")
check("the earlier export names (NvrPlugin...) work the same", r.get("loaded") and r.get("name") == "combat-spectator-bot"
      and r.get("init") == 0, repr(r))
r = game("plain-init", "-noovr")
check("the init without arguments works too", r.get("loaded") and r.get("init") == 0, repr(r))

r = game("", "-spectatorstream", "echo_combat", "-noovr", "-httpport", "6722")
check("a spectator started with -httpport (another tool's game): left alone",
      r.get("init") == 0 and said(r, "-httpport") and not said(r, "engine started"), repr(r))
r = game("", "-SpectatorStream", "-noovr", env={"ECSB_DISABLE": "1"})
check("ECSB_DISABLE set: left alone", r.get("init") == 0 and said(r, "ECSB_DISABLE") and not said(r, "engine started"), repr(r))
r = game("", "-spectatorstream", "-noovr")
check("a spectator, but the engine is not installed: init fails and says why",
      r.get("init") == 1 and said(r, "not found"), repr(r))
r = game("v5", "-spectatorstream", "-noovr")
check("a host without a log (v5 context, rubbish after it): no crash, the same answer", r.get("loaded") and r.get("init") == 1
      and r.get("logs") == [], repr(r))

if exe and os.path.isfile(exe):
    os.environ["ECSB_DATA_DIR"] = os.path.join(box, "data")
    stand_in = fake_game.FakeGame(PORT).start()
    stand_in.set(mode="match", phase="play")
    proc = game("any-port,wait", "-spectatorstream", "echo_combat", "-noovr", "-httpport", str(PORT),
                env={"ECSB_ENGINE": os.path.abspath(exe)}, wait=True)
    first = json.loads(proc.stdout.readline())
    check("a spectator game, the engine at hand: init succeeds and starts it", first.get("init") == 0
          and said(first, "engine started"), repr(first))
    end = time.time() + 40
    while time.time() < end and (C.read_json(C.status_path(PORT)) or {}).get("state") != "directing":
        time.sleep(0.3)
    status = C.read_status(PORT) or {}
    check("... the engine directs that game's camera", status.get("state") == "directing" and status.get("alive"), repr(status))
    check("... it knows it was started by the mod, for that game's process", status.get("owner") == "nevr"
          and status.get("game_pid") == first.get("pid"), repr(status))
    end = time.time() + 10   # ("directing" is said as the camera is taken; its first place follows within moments)
    while time.time() < end and not any(p[1] == "/camera_transform" for p in list(stand_in.posts)):
        time.sleep(0.2)
    check("... and the stand-in game is being sent a camera", any(p[1] == "/camera_transform" for p in list(stand_in.posts)))
    proc.stdin.write("\n")
    proc.stdin.flush()
    proc.stdout.readline()
    end = time.time() + 12
    while time.time() < end and C.pid_alive(status.get("pid") or 0):
        time.sleep(0.2)
    check("Shutdown: the engine stops", not C.pid_alive(status.get("pid") or 0))
    proc.wait(10)
    stand_in.stop()
    C.stop_engine(PORT)

print("\nALL PASSED" if ok else "\nFAILURES - see above")
sys.exit(0 if ok else 1)
