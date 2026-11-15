"""Brings the camera in this repository (the folder camera) up to date with the ECRanked recorder's camera - and,
with --release, makes a new version of the bot out of it in one go.

    python tools\\update_camera.py [the recorder's folder] [--release] [--no-live] [--no-tests]

    the recorder's folder     default: the folder EchoRecorder beside this repository, or the environment variable
                              ECRANKED_RECORDER
    --release                 when the camera changed: raise the version's last number (bot\\ecsb_common.py and the
                              nEVR mod), commit and push. The push starts the "Build bot" workflow on GitHub, which
                              builds, tests and publishes the release - nothing more to do here.
    --no-live                 leave out live_test.py (it plays a saved match as a stand-in game and checks timing:
                              about 100 s, and it needs a quiet PC)
    --no-tests                leave out both tests

The camera is written in the recorder and only copied here, so the two are the same camera. This script

  1. runs the recorder's own export (app\\export_camera_project.py) into a scratch folder - it reads the recorder
     and writes nothing there;
  2. runs the camera's tests in that scratch folder (camera_test.py --quick, and live_test.py when the recorder's
     saved matches are found - set ECRANKED_DIR to the folder that holds Replays);
  3. copies the four files the camera runs on into the folder camera: spectator_camera.py, camera_director.py,
     map_geometry.py, map_free.py.

Nothing is copied when a test fails.
"""
import filecmp
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAMERA = os.path.join(ROOT, "camera")
FILES = ("spectator_camera.py", "camera_director.py", "map_geometry.py", "map_free.py")
COMMON = os.path.join(ROOT, "bot", "ecsb_common.py")
PLUGIN = os.path.join(ROOT, "bot", "nevr_plugin", "plugin.c")


def tool(name, recorder):
    """git or gh: on the PATH, or the portable copy in the recorder's build\\tools."""
    found = shutil.which(name)
    if found:
        return found
    for path in (os.path.join(recorder, "build", "tools", "mingit", "cmd", "git.exe"),
                 os.path.join(recorder, "build", "tools", "gh", "bin", "gh.exe")):
        if os.path.basename(path) == name + ".exe" and os.path.isfile(path):
            return path
    return None


def rewrite(path, pattern, repl):
    """Replace `pattern` (exactly once) in a text file, keeping its line endings and writing no byte order mark."""
    with open(path, encoding="utf-8", newline="") as f:
        text = f.read()
    new, n = re.subn(pattern, repl, text)
    if n != 1:
        raise SystemExit(f"{path}: expected one place matching {pattern!r}, found {n}")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(new)


def raise_version():
    """1.0.2 -> 1.0.3 in ecsb_common.py and the nEVR mod's source; returns the new version."""
    with open(COMMON, encoding="utf-8") as f:
        major, minor, patch = (int(x) for x in re.search(r'^VERSION = "(\d+)\.(\d+)\.(\d+)"', f.read(), re.M).groups())
    new = f"{major}.{minor}.{patch + 1}"
    rewrite(COMMON, r'(?m)^VERSION = "[\d.]+"', f'VERSION = "{new}"')
    rewrite(PLUGIN, r'#define ECSB_VERSION "[\d.]+"', f'#define ECSB_VERSION "{new}"')
    rewrite(PLUGIN, r"#define ECSB_VERSION_MAJOR \d+", f"#define ECSB_VERSION_MAJOR {major}")
    rewrite(PLUGIN, r"#define ECSB_VERSION_MINOR \d+", f"#define ECSB_VERSION_MINOR {minor}")
    rewrite(PLUGIN, r"#define ECSB_VERSION_PATCH \d+", f"#define ECSB_VERSION_PATCH {patch + 1}")
    return new


def release(recorder):
    git, gh = tool("git", recorder), tool("gh", recorder)
    if not git:
        raise SystemExit("git was not found (on the PATH or in the recorder's build\\tools): commit and push by hand")
    new = raise_version()
    base = [git, "-c", "safe.directory=*", "-C", ROOT]
    subprocess.run(base + ["add", "camera", "bot/ecsb_common.py", "bot/nevr_plugin/plugin.c"], check=True)
    subprocess.run(base + ["commit", "-q", "-m", f"Camera from the recorder; bot {new}"], check=True)
    push = base + (["-c", "credential.helper=", "-c", "credential.helper=!'" + gh.replace("\\", "/") + "' auth git-credential"]
                   if gh else []) + ["push", "-q", "origin", "HEAD"]
    subprocess.run(push, check=True)
    print(f"Pushed bot {new}. GitHub now builds, tests and releases it (a few minutes): "
          f"Actions -> Build bot, then Releases -> v{new}.")


def main():
    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    unknown = flags - {"--release", "--no-live", "--no-tests"}
    if unknown:
        raise SystemExit(f"unknown option {sorted(unknown)[0]}\n{__doc__}")
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    recorder = args[0] if args else (os.environ.get("ECRANKED_RECORDER")
                                     or os.path.join(os.path.dirname(ROOT), "EchoRecorder"))
    export = os.path.join(recorder, "app", "export_camera_project.py")
    if not os.path.isfile(export):
        raise SystemExit(f"the recorder's export script is not at {export}\n(name the recorder's folder: "
                         f"python tools\\update_camera.py FOLDER)")
    work = tempfile.mkdtemp(prefix="ecsb-camera-")
    try:
        print(f"Exporting the recorder's camera ({recorder}) into {work}", flush=True)
        if subprocess.run([sys.executable, export, work], stdout=subprocess.DEVNULL).returncode != 0:
            raise SystemExit("the export failed - nothing was changed here")
        changed = [name for name in FILES if not os.path.isfile(os.path.join(CAMERA, name))
                   or not filecmp.cmp(os.path.join(work, name), os.path.join(CAMERA, name), shallow=False)]
        if not changed:
            print("The camera here was already the recorder's: nothing to do.")
            return
        tests = [] if "--no-tests" in flags else [["camera_test.py", "--quick"]] + ([] if "--no-live" in flags else [["live_test.py"]])
        for test in tests:
            print(f"Running {' '.join(test)}", flush=True)
            done = subprocess.run([sys.executable] + test, cwd=work, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace")
            lines = [line for line in done.stdout.splitlines() if line.strip()]
            for line in [ln for ln in lines if ln.startswith("FAIL")] + lines[-1:]:
                print("   " + line[:400])
            if done.returncode != 0:
                raise SystemExit(f"{test[0]} failed - nothing was changed here"
                                 + (" (--no-live leaves this test out)" if test[0] == "live_test.py" else ""))
        os.makedirs(CAMERA, exist_ok=True)
        for name in changed:
            shutil.copyfile(os.path.join(work, name), os.path.join(CAMERA, name))
        print("Updated in camera\\: " + ", ".join(changed))
        if "--release" in flags:
            release(recorder)
        else:
            print("Next: python tools\\update_camera.py --release   (or raise VERSION in bot\\ecsb_common.py, commit, push)")
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
