"""The built program, installed and removed for real - but into a scratch folder: its program folder, data,
shortcuts, registry keys and the "game's" settings file are all moved there with the environment variables
ecsb_install.py names, so nothing of the real PC is touched. About half a minute.

    python test_built.py [PATH\\EchoCombatSpectatorBot-Setup-<version>.exe]     (default: the one in ..\\dist)
"""
import glob
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import winreg

HERE = os.path.dirname(os.path.abspath(__file__))
BOT = os.path.dirname(HERE)
sys.path.insert(0, BOT)

built = sys.argv[1] if len(sys.argv) > 1 else next(iter(sorted(glob.glob(os.path.join(BOT, "dist", "*-Setup-*.exe")))), None)
if not built or not os.path.isfile(built):
    print("SKIP: no built program (run build.py first)")
    sys.exit(0)

box = tempfile.mkdtemp(prefix="ecsb-built-test-")
PREFIX = f"Software\\EchoCombatSpectatorBot-Test-{os.getpid()}"
PORT = 6797
os.environ.update({
    "ECSB_INSTALL_DIR": os.path.join(box, "program"), "ECSB_DATA_DIR": os.path.join(box, "data"),
    "ECSB_STARTMENU_DIR": os.path.join(box, "startmenu"), "ECSB_DESKTOP_DIR": os.path.join(box, "desktop"),
    "ECSB_GAME_SETTINGS": os.path.join(box, "settings_mp_v2.json"), "ECSB_NEVR_ROOT": os.path.join(box, "nevr"),
    "ECSB_LAUNCHER_DIR": os.path.join(box, "launcher"), "ECSB_REG_PREFIX": PREFIX, "ECSB_NO_SYSTEM_SEARCH": "1",
})
import ecsb_common as C  # noqa: E402
import ecsb_install as I  # noqa: E402

ok = True


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""), flush=True)


def digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def reg(key, value):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, value)[0]
    except OSError:
        return None


def wait_for(cond, seconds):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.25)
    return cond()


with open(os.environ["ECSB_GAME_SETTINGS"], "w", encoding="utf-8", newline="\n") as f:
    f.write('{\n    "game": {\n        "EnableAPIAccess": false,\n        "HUD": true\n    }\n}')
download = os.path.join(box, "Downloads", os.path.basename(built))
os.makedirs(os.path.dirname(download))
shutil.copyfile(built, download)
print(f"program under test: {built}\nscratch folder: {box}")

try:
    code = subprocess.run([download, "--install", "--quiet"], timeout=180).returncode
    exe = I.installed_exe()
    check("--install --quiet: exit code 0", code == 0, repr(code))
    check("... the program is in its folder, the same file as the download", os.path.isfile(exe) and digest(exe) == digest(download))
    check("... Apps entry, uninstaller, version", I.is_installed() and reg(I.uninstall_key(), "UninstallString") == f'"{exe}" --uninstall'
          and reg(I.uninstall_key(), "DisplayVersion") == C.VERSION)
    start_lnk, desk_lnk = I.shortcut_paths()
    check("... Start menu and desktop shortcuts", os.path.isfile(start_lnk) and os.path.isfile(desk_lnk))
    check("... starts with Windows", reg(I.run_key(), C.APP_ID) == I.autostart_command(exe))
    check("... API access switched on in the (scratch) game settings", I.api_access() is True)

    out = os.path.join(box, "selftest.txt")
    code = subprocess.run([exe, "--selftest"], env=dict(os.environ, ECSB_SELFTEST_OUT=out), timeout=180).returncode
    line = open(out, encoding="utf-8").read().strip() if os.path.exists(out) else ""
    check("the installed program's self-test", code == 0 and ": OK" in line, line)

    # the command Windows would run at sign-in (on a port of its own, so that no real game can be near it)
    C.save_settings({"port": PORT})
    command = reg(I.run_key(), C.APP_ID)
    engine = subprocess.Popen(command)
    check("the start-with-Windows command runs the engine: it waits for Echo VR",
          wait_for(lambda: (C.read_json(C.status_path(PORT)) or {}).get("state") == "no_game", 30),
          repr(C.read_json(C.status_path(PORT))))
    status = C.read_status(PORT) or {}
    check("... as its own process, started by autostart", status.get("alive") and status.get("owner") == "autostart", repr(status))

    code = subprocess.run([exe, "--uninstall", "--quiet"], timeout=180).returncode
    check("--uninstall --quiet (run from the installed copy): exit code 0", code == 0, repr(code))
    check("... it stopped the engine first", wait_for(lambda: engine.poll() is not None, 10))
    check("... shortcuts, Run value and Apps entry gone", not os.path.exists(start_lnk) and not os.path.exists(desk_lnk)
          and reg(I.run_key(), C.APP_ID) is None and reg(I.uninstall_key(), "DisplayName") is None)
    check("... settings and logs gone", not os.path.exists(C.data_dir()))
    check("... the program folder goes a few seconds after it has ended",
          wait_for(lambda: not os.path.exists(os.environ["ECSB_INSTALL_DIR"]), 25))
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
    C.stop_engine(PORT)
    drop(PREFIX)
    time.sleep(1)
    shutil.rmtree(box, ignore_errors=True)

print("\nALL PASSED" if ok else "\nFAILURES - see above")
sys.exit(0 if ok else 1)
