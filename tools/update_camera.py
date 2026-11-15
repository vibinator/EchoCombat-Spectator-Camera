"""Brings the camera in this repository (the folder camera) up to date with the ECRanked recorder's camera.

    python tools\\update_camera.py [the recorder's folder]        (default: the folder EchoRecorder beside this
                                                                  repository, or the environment variable
                                                                  ECRANKED_RECORDER)

The camera is written in the recorder and only copied here, so the two are the same camera. This script

  1. runs the recorder's own export (app\\export_camera_project.py) into a scratch folder - it reads the recorder
     and writes nothing there;
  2. runs the camera's tests in that scratch folder (camera_test.py --quick, and live_test.py when the recorder's
     saved matches are found - set ECRANKED_DIR to the folder that holds Replays);
  3. copies the four files the camera runs on into the folder camera: spectator_camera.py, camera_director.py,
     map_geometry.py, map_free.py.

Then: raise VERSION in bot\\ecsb_common.py, commit, push, and build the program (docs/developing.md).
Nothing is copied when a test fails. --no-tests skips step 2.
"""
import filecmp
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAMERA = os.path.join(ROOT, "camera")
FILES = ("spectator_camera.py", "camera_director.py", "map_geometry.py", "map_free.py")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    recorder = args[0] if args else (os.environ.get("ECRANKED_RECORDER")
                                     or os.path.join(os.path.dirname(ROOT), "EchoRecorder"))
    export = os.path.join(recorder, "app", "export_camera_project.py")
    if not os.path.isfile(export):
        raise SystemExit(f"the recorder's export script is not at {export}\n(name the recorder's folder: "
                         f"python tools\\update_camera.py FOLDER)")
    work = tempfile.mkdtemp(prefix="ecsb-camera-")
    try:
        print(f"Exporting the recorder's camera ({recorder}) into {work}")
        if subprocess.run([sys.executable, export, work]).returncode != 0:
            raise SystemExit("the export failed - nothing was changed here")
        if "--no-tests" not in sys.argv:
            tests = [["camera_test.py", "--quick"], ["live_test.py"]]
            for test in tests:
                print(f"Running {' '.join(test)}")
                done = subprocess.run([sys.executable] + test, cwd=work, capture_output=True, text=True,
                                      encoding="utf-8", errors="replace")
                tail = [line for line in done.stdout.splitlines() if line.strip()][-3:]
                print("   " + "\n   ".join(tail))
                if done.returncode != 0:
                    print(done.stdout[-4000:], done.stderr[-2000:])
                    raise SystemExit(f"{test[0]} failed - nothing was changed here")
        changed = []
        os.makedirs(CAMERA, exist_ok=True)
        for name in FILES:
            target = os.path.join(CAMERA, name)
            if not os.path.isfile(target) or not filecmp.cmp(os.path.join(work, name), target, shallow=False):
                shutil.copyfile(os.path.join(work, name), target)
                changed.append(name)
        print("The camera here was already the recorder's: nothing to do." if not changed
              else "Updated in camera\\: " + ", ".join(changed)
              + "\nNext: raise VERSION in bot\\ecsb_common.py, commit, push, build (docs/developing.md).")
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
