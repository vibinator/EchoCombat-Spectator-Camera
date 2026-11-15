"""The engine, run as its own process against a stand-in for a game (fake_game.py). No game and no saved matches
needed; about a minute and a half.

    python test_engine.py [--port N] [--exe PATH\\EchoCombatSpectatorBot.exe] [--replay FILE.echoreplay]

--exe tests the built program instead of the source. --replay adds a part that plays a saved match's frames.

What is checked: nothing is sent while there is no match, in a match that is not Echo Combat, or when the person at
this PC plays in the match; in an Echo Combat match being watched the camera is taken (war rooms, play); "camera":
"game" in the settings file makes it let go and "director" take it again; asked to stop it hands the game its follow
view back and ends; a second engine for the same port leaves; --game-pid ends it with the game.
"""
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(os.path.dirname(BOT), "camera"))   # (spectator_camera.py, for the part with a saved match)
sys.path.insert(0, BOT)
sys.path.insert(0, HERE)
import ecsb_common as C  # noqa: E402
import fake_game  # noqa: E402

ok = True
KEYS = {"px", "py", "pz", "qx", "qy", "qz", "qw", "fovy"}


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""), flush=True)


def arg(name, default=None):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


port = int(arg("--port", 6795))
exe = arg("--exe")
replay = arg("--replay")
data = tempfile.mkdtemp(prefix="ecsb-test-")
env = dict(os.environ, ECSB_DATA_DIR=data)
os.environ["ECSB_DATA_DIR"] = data          # (so that C.status_path etc. here mean the same files)
settings = C.settings_path()


def engine(*more):
    cmd = ([exe, "--engine"] if exe else [sys.executable, os.path.join(BOT, "ecsb_main.py"), "--engine"])
    return subprocess.Popen(cmd + ["--port", str(port), *more], env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)


def state():
    return (C.read_json(C.status_path(port)) or {}).get("state")


def wait_for(cond, seconds):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.2)
    return cond()


def modes(posts):
    return [p[2].get("mode") for p in posts if p[1] == "/camera_mode"]


def transforms(posts):
    return [p for p in posts if p[1] == "/camera_transform"]


print(f"engine under test: {exe or 'source'}; stand-in game on port {port}; data folder {data}")

# ---- no game at all ------------------------------------------------------------------------------------------
C.save_settings({"camera": "director"}, settings)
proc = engine()
check("no game: says it is waiting for Echo VR", wait_for(lambda: state() == "no_game", 12), state())

# ---- a game that is not in a match ---------------------------------------------------------------------------
game = fake_game.FakeGame(port).start()
check("game in the lobby: waits for a match", wait_for(lambda: state() == "no_match", 10), state())
time.sleep(2)
check("... and has sent the game nothing", not game.posts, repr(game.posts[:3]))

# ---- a match that is not Echo Combat -------------------------------------------------------------------------
game.set(mode="match", mapname="mpl_arena_a", phase="play")
check("Echo Arena match: left to the game", wait_for(lambda: state() == "not_combat", 8), state())
time.sleep(3)
check("... and nothing sent", not game.posts, repr(game.posts[:3]))

# ---- an Echo Combat match the person at this PC plays in ------------------------------------------------------
game.set(mapname="mpl_combat_combustion", client_plays=True)
check("playing in the match: camera not touched", wait_for(lambda: state() == "playing", 9), state())
time.sleep(3)
check("... and nothing sent", not game.posts, repr(game.posts[:3]))

# ---- an Echo Combat match being watched: war rooms, then play ---------------------------------------------------
t = time.time()
game.set(client_plays=False, phase="wait")
check("watching, everybody in the war rooms: directing", wait_for(lambda: state() == "directing", 9), state())
check("... the camera is taken there (its own camera or the game's follow view)",
      wait_for(lambda: modes(game.since(t)), 6), repr(game.since(t)[:3]))
t = time.time()
game.set(phase="play")
check("play: the camera is handed over (mode api)", wait_for(lambda: "api" in modes(game.posts), 15),
      repr(modes(game.posts)))
check("... and placed, again and again", wait_for(lambda: len(transforms(game.since(t))) >= 30, 15),
      f"{len(transforms(game.since(t)))} transforms")
sent = transforms(game.since(t))
check("... every placing has a position, a rotation and a field of view",
      bool(sent) and all(set(p[2]) == KEYS and all(isinstance(p[2][k], (int, float)) for k in KEYS) for p in sent),
      repr(sent[:1]))
check("... rotations are unit quaternions",
      bool(sent) and all(abs(sum(p[2][k] ** 2 for k in ("qx", "qy", "qz", "qw")) - 1.0) < 1e-3 for p in sent))
status = C.read_status(port) or {}
check("status file: directing, this match, this map, engine alive",
      status.get("state") == "directing" and status.get("session") == fake_game.SESSION
      and status.get("map") == "mpl_combat_combustion" and status.get("alive"), repr(status))

# ---- switched off and on again in the settings file ------------------------------------------------------------
t = time.time()
C.save_settings({"camera": "game"}, settings)
check('"camera": "game": lets go - the game gets its follow view back',
      wait_for(lambda: "follow" in modes(game.since(t)), 10), repr(modes(game.since(t))))
check("... says so", wait_for(lambda: state() == "off", 4), state())
time.sleep(1.0)
t2 = time.time()
time.sleep(3.0)
check("... and places the camera no more", not transforms(game.since(t2)), f"{len(transforms(game.since(t2)))} sent")
t = time.time()
C.save_settings({"camera": "director"}, settings)
check('"camera": "director": takes it again', wait_for(lambda: len(transforms(game.since(t))) >= 10, 14),
      f"{len(transforms(game.since(t)))} transforms")

# ---- the game goes on to a match that is not Echo Combat while the camera is the bot's ---------------------------
t = time.time()
game.set(mapname="mpl_arena_a")
check("the game is now in an Echo Arena match: says so", wait_for(lambda: state() == "not_combat", 9), state())
check("... gives the game its follow view back", wait_for(lambda: "follow" in modes(game.since(t)), 4), repr(modes(game.since(t))))
time.sleep(1.0)
t2 = time.time()
time.sleep(2.5)
check("... and places the camera no more", not transforms(game.since(t2)), f"{len(transforms(game.since(t2)))} sent")
t = time.time()
game.set(mapname="mpl_combat_combustion")
check("back in an Echo Combat match: takes the camera again", wait_for(lambda: len(transforms(game.since(t))) >= 10, 14),
      f"{len(transforms(game.since(t)))} transforms")

# ---- a second engine for the same port --------------------------------------------------------------------------
second = engine()
try:
    code = second.wait(15)
except subprocess.TimeoutExpired:
    code = None
    second.kill()
check("a second engine for the same port leaves (exit code 3)", code == 3, repr(code))
check("... the first one is still running", proc.poll() is None)

# ---- asked to stop ----------------------------------------------------------------------------------------------
t = time.time()
check("asked to stop: the request reaches it", C.ask_engine_to_stop(port))
try:
    code = proc.wait(8)
except subprocess.TimeoutExpired:
    code = None
    proc.kill()
check("... it ends by itself (exit code 0)", code == 0, repr(code))
check("... having given the game its follow view back", modes(game.since(t))[-1:] == ["follow"], repr(modes(game.since(t))))
check("... status file says stopped", state() == "stopped", state())
time.sleep(0.5)
n = len(game.posts)
time.sleep(1.5)
check("... and nothing more is sent", len(game.posts) == n)

# ---- ends with the game it was started for ------------------------------------------------------------------------
dummy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
proc = engine("--game-pid", str(dummy.pid), "--owner", "nevr")
check("--game-pid: runs while that process runs", wait_for(lambda: state() in ("directing", "off"), 15)
      and proc.poll() is None, state())
dummy.kill()
dummy.wait()
try:
    code = proc.wait(8)
except subprocess.TimeoutExpired:
    code = None
    proc.kill()
check("... and ends when it has gone", code == 0, repr(code))

# ---- a saved match, if one was named --------------------------------------------------------------------------------
if replay:
    times, bodies = fake_game.load_replay(replay)
    places = []
    import spectator_camera as S  # noqa: E402  (only to find where play begins in the replay)
    for i in range(0, len(bodies), 30):
        places.append((times[i], S.players_place(json.loads(bodies[i]))[0]))
    start = next((tm for tm, place in places if place == "play"), None)
    if start is None:
        print("SKIP the saved match: no play found in it")
    else:
        game.set(replay=(times, bodies), replay_from=start, mode="match")
        t = time.time()
        proc = engine()
        check("saved match: the camera is taken and placed", wait_for(lambda: len(transforms(game.since(t))) >= 60, 30),
              f"{len(transforms(game.since(t)))} transforms, state {state()}")
        C.ask_engine_to_stop(port)
        try:
            proc.wait(8)
        except subprocess.TimeoutExpired:
            proc.kill()

log = C.log_path(port)
check("a log was written", os.path.exists(log) and os.path.getsize(log) > 200)
if os.path.exists(log):
    with open(log, encoding="utf-8") as f:
        text = f.read()
    check("... with no ERROR in it", "ERROR" not in text, text[text.find("ERROR"):][:600] if "ERROR" in text else "")
game.stop()
print("\nALL PASSED" if ok else "\nFAILURES - see above")
print(f"(log: {log})")
sys.exit(0 if ok else 1)
