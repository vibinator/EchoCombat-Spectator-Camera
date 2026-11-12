"""Checks of the camera code in APICapture.py and camera_director.py.   python camera_test.py [--quick]

No game is needed and nothing is sent anywhere: frames (saved replays, or made up here) are fed through the
recorder's own camera tick, and the sender (CameraLink) is stepped by hand - what it would send is recorded and
"answered" as the game does. --quick leaves out the four whole replays (about 3 minutes).

What a whole replay cannot show is the picture itself and the timing of a real game's frames: those are looked at
live (see README, "Camera").
"""
import glob
import json
import math
import os
import random
import sys
import zipfile
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import APICapture as A  # noqa: E402  (in the recorder)
    # These checks must not add lines to a recorder log: a log left next to these scripts is taken for the
    # recorder's own by its other tools (decode_events.py, e2e_test.py) and hides the real one.
    A.LOG_FILE = None
except ImportError:
    import spectator_camera as A  # noqa: E402  (in the standalone project: the same camera code, see its README)

D = A.camera_director
G = D.map_geometry if D is not None else None
MAPS = {"dyson": "mpl_combat_dyson", "combustion": "mpl_combat_combustion", "fission": "mpl_combat_fission",
        "surge": "mpl_combat_gauss"}
ok = True
failed = []


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    if not cond:
        failed.append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))


def forward_of(p):
    return (2 * (p["qx"] * p["qz"] + p["qw"] * p["qy"]), 2 * (p["qy"] * p["qz"] - p["qw"] * p["qx"]),
            1 - 2 * (p["qx"] ** 2 + p["qy"] ** 2))


def rotate(q, v):
    x, y, z, w = q
    cx, cy, cz = y * v[2] - z * v[1], z * v[0] - x * v[2], x * v[1] - y * v[0]
    dx, dy, dz = y * cz - z * cy, z * cx - x * cz, x * cy - y * cx
    return (v[0] + 2 * (w * cx + dx), v[1] + 2 * (w * cy + dy), v[2] + 2 * (w * cz + dz))


def angle(a, b):
    """Degrees between two directions - by their cross product, which is exact for small angles and for vectors
    not quite of length 1 (the arc cosine of two nearly equal directions rounded to 5 places is out by 0.1-0.3
    degrees: over a 6 ms step that read as 90 deg/s)."""
    cx, cy, cz = a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]
    return math.degrees(math.atan2(math.sqrt(cx * cx + cy * cy + cz * cz), sum(x * y for x, y in zip(a, b))))


class FakeSlot:
    tag = "[test]"
    index = 0
    port = 1

    def __init__(self):
        self.posts = []
        self.logs = []
        # the camera fields of APICapture.Slot
        self.cam = None
        self.camTaken = self.camOff = self.camSeen = False
        self.camOffSince = None
        self.camAskAt = 0.0
        self.director = None
        self.roomSince = self.roomGone = self.waitSince = self.noPoseSince = None
        self.roomLeftAt = self.warLogAt = self.followAt = self.uiAskAt = self.followSince = 0.0
        self.followNum = -1
        self.uiHidden = self.followPlay = False
        self.matchPlayers = 0

    def log(self, m):
        self.logs.append(m)


class T:
    frames = 0


A.CameraLink.start = lambda self: None  # no thread: the sender is stepped here
errors = []
A.log_error = lambda msg: errors.append(msg)


class JsonShim:
    """Stands in for the json module inside APICapture, so that a replay frame that was parsed (and changed) here
    is not parsed a second time by the camera tick."""
    frame = None

    def loads(self, text):
        frame, self.frame = self.frame, None
        return frame if frame is not None else json.loads(text)

    def __getattr__(self, name):
        return getattr(json, name)


shim = A.json = JsonShim()


def step(slot, now, where=None):
    """What the sender thread does in one round: the next request, sent and answered at once. Each request is
    kept as (path, payload, time, where the players were, camera id, the time of the game's frame it is for)."""
    link = slot.cam
    if link is None:
        return
    for _ in range(4):
        what = link.next(now)
        if what is None:
            break
        slot.posts.append((what[0], dict(what[1]), now, where, link.cut, link.forFrame))
        link.answered(what, True, now)
        if what[0] == "/camera_transform":
            break


def player(name, uid, pos, look=(0.0, 0.0, 1.0), vel=(0.0, 0.0, 0.0), deaths=0, kills=0, damage=0.0):
    part = {"position": list(pos), "forward": list(look), "left": [1.0, 0.0, 0.0], "up": [0.0, 1.0, 0.0]}
    hand = {"pos": list(pos), "forward": list(look), "left": [1.0, 0.0, 0.0], "up": [0.0, 1.0, 0.0]}
    return {"name": name, "userid": uid, "playerid": uid, "head": part, "body": part, "lhand": hand, "rhand": hand,
            "velocity": list(vel), "Arm": "Right", "stats": {"deaths": deaths, "kills": kills, "damage": damage}}


def frame_of(blue, orange, mapname="mpl_made_up", kill=None):  # (a map without walls or fixed cameras)
    return {"map_name": mapname, "last_kill": kill or {"killer": "", "killed": "", "killed_with": ""},
            "player": {"vr_position": [0.0, 0.0, 0.0], "vr_forward": [0.0, 0.0, 1.0]},
            "teams": [{"team": "BLUE TEAM", "players": blue}, {"team": "ORANGE TEAM", "players": orange}]}


# ---- the modules and the numbers they are built on ----------------------------------------------------------

check("camera_director and map_geometry loaded", D is not None and G is not None)
check("wall grids for all four maps",
      all(G.grid(m) and len(G.grid(m)[2]) * 8 >= G.grid(m)[1][0] * G.grid(m)[1][1] * G.grid(m)[1][2] for m in MAPS.values()))
check("the game's fixed cameras for all four maps, each with where it looks",
      all(len(G.STATIC_CAMERAS.get(m, ())) >= 10 and all(len(c) == 7 and abs(math.hypot(*c[3:6]) - 1) < 0.01
                                                        for c in G.STATIC_CAMERAS[m]) for m in MAPS.values()),
      str({m: len(G.STATIC_CAMERAS.get(m, ())) for m in MAPS.values()}))

# quaternions the live test sent and the game read back as the right forward vector
for pos, tgt, want in (((187.7, -10.5, 33.0), (187.5, -11.5, 48.0), (0.033274249529521495, -0.006662530747527955, 0.00022181847203616117, 0.9994240270269926)),
                       ((187.7, -10.5, 46.0), (187.7, -12.0, 34.0), (0.0, 0.9980676020975903, -0.06213744155632879, 0.0)),
                       ((180.5, -10.0, 37.0), (192.0, -12.0, 38.0), (0.06314941041122665, 0.6733002242588981, -0.0578964578406705, 0.7343888344379532)),
                       ((178.4, -11.5, 38.0), (187.0, -11.5, 47.0), (0.0, 0.3721621345911496, 0.0, 0.9281677356903542))):
    for fn in (A.look_quat, D.look_quat):
        got = fn(pos, tgt)
        same = all(abs(a - b) < 1e-9 for a, b in zip(got, want)) or all(abs(a + b) < 1e-9 for a, b in zip(got, want))
        check(f"{fn.__module__}.look_quat {pos}->{tgt} is what the game read back as the right direction", same, str(got))
# any direction: the quaternion looks the way asked, is of length 1, and the camera is level and the right way up
random.seed(7)
worst = [0.0, 0.0, 0.0]
upside = 0
for _ in range(5000):
    f = D._unit((random.uniform(-1, 1), random.uniform(-1, 1), random.uniform(-1, 1)))
    if abs(f[1]) > 0.995:
        continue
    pos = (random.uniform(-50, 50), random.uniform(-10, 10), random.uniform(-50, 50))
    for fn in (A.look_quat, D.look_quat):
        quat = fn(pos, tuple(pos[i] + f[i] * 7 for i in range(3)))
        worst[0] = max(worst[0], angle(rotate(quat, (0.0, 0.0, 1.0)), f), angle(forward_of(dict(zip(("qx", "qy", "qz", "qw"), quat))), f))
        worst[1] = max(worst[1], abs(rotate(quat, (1.0, 0.0, 0.0))[1]))
        worst[2] = max(worst[2], abs(math.sqrt(sum(c * c for c in quat)) - 1))
        upside += rotate(quat, (0.0, 1.0, 0.0))[1] < 0
check(f"look_quat in 5000 random directions: looks the way asked ({worst[0]:.4f} deg off at most), level, the right way up",
      worst[0] < 0.01 and worst[1] < 1e-6 and worst[2] < 1e-6 and not upside, str((worst, upside)))
# straight up / down: the picture must not spin (left is kept), and the camera never looks that steeply anyway
for fn in (A.level_left, D.level_left):
    spin = []
    left = None
    for k in range(60):
        f = D._unit((0.02 * math.cos(k / 3), 1.0, 0.02 * math.sin(k / 3)))  # wobbling about straight up
        new = fn(f, left)
        if left is not None:
            spin.append(angle((new[0], 0.0, new[2]), (left[0], 0.0, left[2])))
        left = new
    check(f"{fn.__module__}.level_left: looking straight up, the camera's left hardly moves (largest change {max(spin):.2f} deg; "
          f"worked out anew each time it would swing round)", max(spin) < 1.0)
steep = [A.no_steeper(D._unit((random.uniform(-1, 1), random.choice((-1, 1)) * random.uniform(8, 50), random.uniform(-1, 1))))
         for _ in range(500)]  # (all of these are steeper than 80 degrees)
check(f"the camera never looks steeper than {A.CAMERA_MAX_PITCH:.0f} degrees up or down, and keeps its heading",
      all(abs(abs(math.degrees(math.asin(w[1]))) - A.CAMERA_MAX_PITCH) < 0.01 and abs(D._len(w) - 1) < 1e-9 for w in steep)
      and A.no_steeper((0.6, 0.0, 0.8)) == (0.6, 0.0, 0.8))


# ---- the trail: gaps, smoothing ----------------------------------------------------------------------------

trail = D.Trail()
for k in range(100):
    trail.add((k * 0.2, 0.0, 0.0), 1 / 30)             # 20 m straight
trail.add((19.8 + 3.0, 0.0, 4.0), 1 / 30)              # moved 5 m in one frame: a gap
for k in range(1, 60):
    trail.add((22.8 + k * 0.2, 0.0, 4.0), 1 / 30)      # and on
check("a move too far for flying is a gap in the trail: it adds no length",
      len(trail.gaps) == 1 and abs(trail.cum[-1] - (19.8 + D.GAP_LEN + 11.8)) < 1e-6, str((trail.gaps, trail.cum[-1])))
between = [trail.smooth(trail.gaps[0] - 2.0 + k * 0.05)[0] for k in range(81)]
check("no place on the trail lies between the two ends of a gap",
      all(p[0] <= 19.8 + 1e-6 and abs(p[2]) < 1e-6 or p[0] >= 22.8 - 1e-6 and abs(p[2] - 4.0) < 1e-6 for p in between),
      str([p for p in between if not (p[0] <= 19.8 + 1e-6 or p[0] >= 22.8 - 1e-6)][:3]))
far = D.Trail()
far.add((0.0, 0.0, 0.0))
far.add((0.5, 0.0, 0.0), 1 / 30)
gen = far.gen
far.add((30.0, 0.0, 0.0), 1 / 30)
check("a move of more than TRAIL_JUMP starts the trail again", far.gen == gen + 1 and len(far.pts) == 1)
lag = D.Trail()
for k in range(40):
    lag.add((0.0, 0.0, k * 0.2), 1 / 30, (0.0, 0.0, 6.0))
lag.add((0.0, 0.0, 7.8 + 3.5), 1 / 30, (0.0, 0.0, 0.0))  # jumps 3.5 m ahead along its flight; the game gives no velocity then
for k in range(1, 20):
    lag.add((0.0, 0.0, 11.3 + k * 0.2), 1 / 30, (0.0, 0.0, 6.0))
side = D.Trail()
for k in range(40):
    side.add((0.0, 0.0, k * 0.2), 1 / 30, (0.0, 0.0, 6.0))
side.add((3.5, 0.0, 7.8), 1 / 30, (0.0, 0.0, 6.0))       # put 3.5 m to the side
check("a jump ahead along the player's own flight (a game that cannot keep up) is path, a jump to the side is a gap",
      not lag.gaps and abs(lag.cum[-1] - (7.8 + 3.5 + 3.8)) < 1e-6 and len(side.gaps) == 1, str((lag.gaps, lag.cum[-1], side.gaps)))

# last_kill gives players by name, or as "playerid:N" (the low 16 bits are the player's playerid in /session)
ps = D.players_of({"teams": [{"players": [{"name": "Ann", "userid": 11, "playerid": 5, "head": {"position": [0, 0, 0]}}]},
                             {"players": [{"name": "Bob", "userid": 12, "playerid": 0, "head": {"position": [1, 0, 0]}}]}]})
check("last_kill's players are found by name and by 'playerid:N'",
      D.named(ps, "Ann").uid == "11" and D.named(ps, "playerid:65541").uid == "11" and D.named(ps, "playerid:262144").uid == "12"
      and D.named(ps, "playerid:65543") is None and D.named(ps, "") is None and D.named(ps, "Nobody") is None)
wob = D.Trail()
for k in range(300):  # a head that wobbles 8 cm about a straight flight
    wob.add((k * 0.1, 0.08 * math.sin(k * 0.9), 0.08 * math.cos(k * 1.3)), 1 / 30)
raw = max(abs(wob.at(10.0 + k * 0.05)[1]) for k in range(200))
smooth = max(abs(wob.smooth(10.0 + k * 0.05)[0][1]) for k in range(200))
check(f"the camera's place leaves out the head's small movements (a wobble of {100 * raw:.0f} cm in the trail is {100 * smooth:.1f} cm in it)",
      smooth < raw * 0.45, str((raw, smooth)))


# ---- the director on made-up frames ------------------------------------------------------------------------

def fly(director, seconds, blue_at, orange_at, t0=1000.0, deaths=None, kill=None, look=None):
    """Feed `seconds` of frames (30 a second): blue_at(t) and orange_at(t) give the positions of one player each
    plus a second pair that stands still out of the way. Returns the poses."""
    poses = []
    for k in range(int(seconds * 30)):
        t = k / 30
        b, o = blue_at(t), orange_at(t)
        d = deaths(t) if deaths else (0, 0)
        fr = frame_of([player("b1", 1, b, look=look(t) if look else D._unit(D._sub(o, b)), deaths=d[0]),
                       player("b2", 2, (40.0, 0.0, 40.0))],
                      [player("o1", 3, o, look=D._unit(D._sub(b, o)), deaths=d[1]), player("o2", 4, (-40.0, 0.0, 40.0))],
                      kill=kill(t) if kill else None)
        director.tick(fr, t0 + t)
        poses.append((t, director.pose, director.view, director.camId))
    return poses


# A player flying steadily away is followed steadily; one that stops is left standing in the picture.
d = D.Director()
poses = fly(d, 20.0, lambda t: (0.0, 0.0, min(t, 12.0) * 4.0), lambda t: (3.0, 0.0, min(t, 12.0) * 4.0 + 8.0))
views = {p[2] for p in poses if p[2]}
mine = [p for p in poses if p[1] is not None and p[2] is not None and p[2][0] == "trail"]
check("made-up flight: the director shows a trail view", len(mine) > 400, str((len(mine), views)))
if mine:
    uid = mine[-1][2][1]
    who = (lambda t: (0.0, 0.0, min(t, 12.0) * 4.0)) if uid == "1" else (lambda t: (3.0, 0.0, min(t, 12.0) * 4.0 + 8.0))
    gaps = [D._dist(p[1][0], who(p[0])) for p in mine if p[2][1] == uid and 5.0 < p[0] < 11.5]
    check(f"a player flying steadily at 4 m/s is followed at a steady distance ({min(gaps):.2f} .. {max(gaps):.2f} m)",
          gaps and max(gaps) - min(gaps) < 0.6 and max(gaps) <= D.LEASH[0] + 1.0, str((min(gaps), max(gaps))) if gaps else "no samples")
    speeds = [D._len(p[1][1]) for p in mine if p[2][1] == uid and p[0] > 15.0]
    check(f"once the player has stopped the camera stands still (it moves {max(speeds):.3f} m/s at most)",
          speeds and max(speeds) < 0.05, str(max(speeds)) if speeds else "no samples")
    steps = [D._dist(a[1][0], b[1][0]) for a, b in zip(mine, mine[1:]) if a[3] == b[3]]
    check(f"the camera's place never jumps within one camera (largest step {max(steps):.2f} m in a frame)", max(steps) < 0.8)

# A death that only the player's own count shows (last_kill does not name it) ends the view of it.
d = D.Director()
poses = fly(d, 12.0, lambda t: (0.0, 0.0, min(t, 5.0) * 3.0), lambda t: (2.0, 0.0, min(t, 5.0) * 3.0 + 30.0),
            deaths=lambda t: (1 if t > 7.0 else 0, 0))
before = [p[2] for p in poses if 6.0 < p[0] < 7.0]
after = [p[2] for p in poses if p[0] > 7.0 + D.DEATH_HOLD + 0.3]
check("a death shown only by the player's own count ends the view of that player after DEATH_HOLD",
      "1" in d.dead and before and all(v == ("trail", "1") for v in before) and all(v != ("trail", "1") for v in after),
      str((before[-1] if before else None, after[:1])))
held = [p[2] for p in poses if 7.1 < p[0] < 7.0 + D.DEATH_HOLD - 0.2]
check("... and until then the camera stays on the fallen player", held and all(v == ("trail", "1") for v in held), str(held[:2]))

# A player right next to the camera's place makes the camera back away, never sit inside it.
d = D.Director()
poses = fly(d, 16.0, lambda t: (0.0, 0.0, 12.0 - abs(12.0 - min(t, 6.0) * 4.0) if t < 6.0 else 0.0),  # out 12 m and back
            lambda t: (60.0, 0.0, 60.0))
near = [D._dist(p[1][0], (0.0, 0.0, 0.0)) for p in poses if p[1] is not None and p[2] == ("trail", "1") and p[0] > 9.0]
check(f"a player that comes back to where it started does not end up inside the camera (nearest {min(near) if near else 0:.2f} m)",
      near and min(near) >= D.LEASH_NEAR * 0.7, str(min(near)) if near else "no samples")


# ---- the celebration room: the shots stay on while the players fly about in it ---------------------------------

A.CAMERA = "room"
slot, t = FakeSlot(), T()
t.frames = 99999
board = (188.0, -11.5, 40.0)
now = 5000.0
for k in range(30 * 16):
    now += 1 / 30
    sec = k / 30
    # two players in front of the board; after 7 s one flies up out of the box the players stand in
    b = (186.0, -12.0 + (max(0.0, sec - 7.0) * 2.5 if sec < 12 else 12.5), 38.0)
    fr = frame_of([player("b1", 1, b)], [player("o1", 3, (190.0, -12.0, 38.0))])
    A.room_camera_tick(slot, t, json.dumps(fr).encode(), now)
    step(slot, now, "room")
shots = [p[1]["fovy"] for p in slot.posts if p[0] == "/camera_transform"]
modes = [p[1].get("mode") for p in slot.posts if p[0] == "/camera_mode"]
check("a player flying out of the box in the celebration room does not end the room shots (live match E7F3D560)",
      slot.roomSince is not None and "follow" not in modes and 0.55 in shots and shots == sorted(shots, reverse=True),
      str((modes, shots[:4], slot.roomSince)))
for k in range(30 * 4):  # everybody has left the match: the scoreboard is still there
    now += 1 / 30
    A.room_camera_tick(slot, t, json.dumps(frame_of([], [])).encode(), now)
    step(slot, now, "room")
check("... nor does everybody leaving the match from the room",
      slot.roomSince is not None and "follow" not in [p[1].get("mode") for p in slot.posts if p[0] == "/camera_mode"])
for k in range(30 * 4):  # the game goes on into another match: players in the map
    now += 1 / 30
    fr = frame_of([player("b1", 1, (0.0, 0.0, k * 0.1))], [player("o1", 3, (5.0, 0.0, 0.0))])
    A.room_camera_tick(slot, t, json.dumps(fr).encode(), now)
    step(slot, now, "play")
tail = [p[:2] for p in slot.posts if p[0] in ("/camera_mode", "/ui_visibility")]
check("... but players back in a map do: the overlay comes back and the game's follow view takes over",
      slot.roomSince is None and ("/ui_visibility", {"enabled": True}) in tail and any(p[1].get("mode") == "follow" for p in tail),
      str(tail))


# ---- the parts that can be switched off one by one (the window's check list) ----------------------------------

def run_frames(seconds, where, start=7000.0):
    """Feed made-up frames (two players each side, all at `where(k, side)`) through the camera tick; the requests."""
    slot, t = FakeSlot(), T()
    t.frames = 99999
    for k in range(int(seconds * 30)):
        now = start + k / 30
        fr = frame_of([player("b1", 1, where(k, 0)), player("b2", 2, where(k, 1))],
                      [player("o1", 3, where(k, 2)), player("o2", 4, where(k, 3))])
        A.room_camera_tick(slot, t, json.dumps(fr).encode(), now)
        step(slot, now)
    return slot


A.CAMERA, A.CAMERA_ROOM, A.CAMERA_FIXED, A.CAMERA_WAR_ROOMS = "director", False, True, True
slot = run_frames(8.0, lambda k, i: (186.0 + i, -12.0, 38.0))
check("celebration room shots switched off: none are shown, the camera is with the players there (the game's follow view)",
      not any(p[0] == "/camera_transform" for p in slot.posts) and not any(p[0] == "/ui_visibility" for p in slot.posts)
      and any(p[0] == "/camera_mode" and p[1].get("mode") == "follow" for p in slot.posts), str([p[:2] for p in slot.posts[:4]]))
A.CAMERA_ROOM = True
slot = run_frames(4.0, lambda k, i: (186.0 + i, -12.0, 38.0))
check("... switched on: they are shown", any(p[0] == "/camera_transform" and p[1]["px"] > 150 for p in slot.posts)
      and any(p[:2] == ("/ui_visibility", {"enabled": False}) for p in slot.posts))
A.CAMERA_WAR_ROOMS = False
slot = run_frames(6.0, lambda k, i: ((-151.0, -10.0, 200.0 + i) if i < 2 else (200.0, -10.0, -199.0 + i)))
check("war rooms switched off: the camera is not given to the follow view while everybody waits there",
      not slot.posts, str([p[:2] for p in slot.posts[:4]]))
A.CAMERA_WAR_ROOMS = True
slot = run_frames(6.0, lambda k, i: ((-151.0, -10.0, 200.0 + i) if i < 2 else (200.0, -10.0, -199.0 + i)))
check("... switched on: it is", any(p[0] == "/camera_mode" and p[1].get("mode") == "follow" for p in slot.posts))


# ---- the camera setting is read again while recording: the camera can be taken from the director in mid-match ----

import tempfile  # noqa: E402

folder = tempfile.mkdtemp(prefix="camera_test_")
keep_file, A.SETTINGS_FILE = A.SETTINGS_FILE, os.path.join(folder, "settings.json")
A.CAMERA = "director"
A._cameraSetting[:] = [0.0, None]
with open(A.SETTINGS_FILE, "w", encoding="utf-8") as fh:
    json.dump({"camera": "game"}, fh)
A.camera_setting(9000.0)
became = A.CAMERA
slot, t = FakeSlot(), T()
t.frames = 99999
slot.camTaken = True
slot.cam = A.CameraLink(slot)
slot.cam.mode = "api"
slot.cam.show(((0.0, 0.0, 0.0), (0.0, 0.0, 0.0), (0.0, 0.0, 5.0), (0.0, 0.0, 0.0), 0.9, 1, 9000.0))
for k in range(10):
    fr = frame_of([player("b1", 1, (0.0, 0.0, k * 0.1))], [player("o1", 3, (5.0, 0.0, 0.0))])
    A.room_camera_tick(slot, t, json.dumps(fr).encode(), 9000.0 + k / 30)
    step(slot, 9000.0 + k / 30, "play")
check('"camera": "game" written into the settings file in mid-match takes a game whose camera is ours to the follow view',
      became == "game" and slot.cam.pose is None and any(p[0] == "/camera_mode" and p[1].get("mode") == "follow" for p in slot.posts)
      and not any(p[0] == "/camera_transform" for p in slot.posts), str((became, [p[:2] for p in slot.posts])))
with open(A.SETTINGS_FILE, "w", encoding="utf-8") as fh:
    json.dump({"camera": "director"}, fh)
os.utime(A.SETTINGS_FILE, (9100.0, 9100.0))
A.camera_setting(9010.0)
check("... and changed back it gives the camera to the director again", A.CAMERA == "director")
A.SETTINGS_FILE = keep_file
try:
    os.remove(os.path.join(folder, "settings.json"))
    os.rmdir(folder)
except OSError:
    pass


# ---- the sender ---------------------------------------------------------------------------------------------

def sender_run(fps, seconds=6.0, speed=(3.0, 0.0, 0.0), late=0):
    """A game drawing `fps` frames a second, a capture giving a new pose about 30 times a second (unevenly, as
    live: 30-65 ms apart) and the sender asking twice a frame, well inside it. Returns, for every frame of the
    game, the camera it was given (x) - `late`: the game answers that many frames after it has taken the request.
    (When the sender asks is its thread's business, CameraLink.pump: live_test.py checks that against a stand-in
    for the game.)"""
    random.seed(11)
    F = 1.0 / fps
    slot = FakeSlot()
    link = A.CameraLink(slot)
    link.mode = "api"
    link.frame = F
    t0 = 100.0
    link.answerAt = t0
    pending = []      # (the frame boundary at which the game takes it, payload)
    out = []
    pose_at = t0
    link.show(((0.0, 0.0, 0.0), speed, (0.0, 0.0, 50.0), speed, 0.9, 1, t0))
    k = 0
    t = t0
    cam = None
    while t < t0 + seconds:
        t = t0 + (k / 2 + A.CAMERA_SEND_AT) * F + random.uniform(0.0, 0.004)  # the sender: twice a frame, not exactly
        k += 1
        if t >= pose_at:                                      # the capture: a new pose, worked out from a frame
            age = random.uniform(0.0, 0.03)                   # that is a little old already
            at = tuple(speed[i] * (pose_at - t0) for i in range(3))
            link.show((at, speed, (at[0], 0.0, 50.0), speed, 0.9, 1, pose_at))
            pose_at += random.choice((0.031, 0.033, 0.035, 0.063, 0.033)) + age * 0
        boundary = t0 + math.ceil((t - t0) / F) * F          # the game takes it at its next frame
        while pending and pending[0][0] <= t:
            b, payload = pending.pop(0)
            cam = payload
            link.answered(("/camera_transform", payload), True, b + late * F)
            out.append((b, payload["px"]))
        what = link.next(t)
        if what is not None:
            pending.append((boundary, what[1]))
    frames = {}
    for b, x in out:
        frames[round((b - t0) / F)] = x                       # the last request taken in a frame is the one used
    return [frames[i] for i in sorted(frames)], F


for fps in (32, 60, 90):
    xs, F = sender_run(fps)
    steps = [b - a for a, b in zip(xs, xs[1:])][int(fps):]    # (after the first second)
    want = 3.0 * F
    check(f"a game at {fps} frames/s: every frame gets a new camera and a steady 3 m/s is the same step in each "
          f"({1000 * min(steps):.1f} .. {1000 * max(steps):.1f} mm, {1000 * want:.1f} wanted; {len(xs)} frames)",
          len(xs) > 5.5 * fps and max(abs(s - want) for s in steps) < 0.012, str((min(steps), max(steps), len(xs))))
xs, F = sender_run(32, late=1)
steps = [b - a for a, b in zip(xs, xs[1:])][32:]
check(f"... also when the game answers a frame late ({1000 * min(steps):.1f} .. {1000 * max(steps):.1f} mm)",
      max(abs(s - 3.0 * F) for s in steps) < 0.012)

slot = FakeSlot()
link = A.CameraLink(slot)
link.mode = "api"
link.frame = 1 / 32
link.answerAt = 100.0
pose = ((0.0, 0.0, 0.0), (3.0, 0.0, 0.0), (0.0, 0.0, 5.0), (3.0, 0.0, 0.0), 0.9, 1, 100.0)
link.show(pose)
a = link.next(100.001)
b = link.next(100.012)
c = link.next(100.001 + 1 / 32)
check("two requests in the same frame of the game say the same (both are sent), the next frame's differs",
      a is not None and b is not None and b[1] == a[1] and c is not None and c[1] != a[1], str((a, b, c)))
check("the camera is worked out for the middle of the frame it will be used in (moving 3 m/s: 1.5 frames ahead of the pose)",
      abs(a[1]["px"] - 3.0 * 1.5 / 32) < 0.002, str(a[1]["px"]))
# a pose far from where the camera is: put there at once, not flown there through whatever lies between
link.show(((40.0, 0.0, 0.0), (0.0, 0.0, 0.0), (40.0, 0.0, 5.0), (0.0, 0.0, 0.0), 0.9, 1, 100.1))
link.answerAt = 100.1
moved = link.next(100.101)
check(f"a place more than CAMERA_SNAP from the camera is taken at once (the same camera id): x = {moved[1]['px']}",
      moved is not None and abs(moved[1]["px"] - 40.0) < 0.01, str(moved))
# turning: never faster than CAMERA_MAX_TURN, by the game's frames
link = A.CameraLink(FakeSlot())
link.mode = "api"
link.frame = 1 / 60
link.answerAt = 200.0
link.show(((0.0, 0.0, 0.0), (0.0, 0.0, 0.0), (0.0, 0.0, 5.0), (0.0, 0.0, 0.0), 0.9, 1, 200.0))
first = link.next(200.001)
rates = []
prev = forward_of(first[1])
for k in range(1, 240):
    link.answerAt = 200.0 + k / 60
    link.show(((0.0, 0.0, 0.0), (0.0, 0.0, 0.0), (5.0, 0.0, -5.0), (0.0, 0.0, 0.0), 0.9, 1, 200.0 + k / 60))  # now behind it
    got = link.next(200.001 + k / 60)
    if got is None:
        continue
    f = forward_of(got[1])
    rates.append(angle(f, prev) * 60)
    prev = f
check(f"a camera asked to look behind itself turns there at {max(rates):.0f} deg/s at most, and gets there",
      max(rates) <= A.CAMERA_MAX_TURN * 1.05 and angle(prev, D._unit((5.0, 0.0, -5.0))) < 2.0, str((max(rates), prev)))
# a camera that failed CAMERA_MAX_FAILS times is left alone
slot = FakeSlot()
link = A.CameraLink(slot)
link.show(pose)
for k in range(A.CAMERA_MAX_FAILS):
    what = link.next(200.0 + 40 * k)
    link.answered(what, False, 200.0 + 40 * k, "test")
check("after CAMERA_MAX_FAILS failures in a row the log says so and nothing more is counted",
      link.fails == A.CAMERA_MAX_FAILS and len(slot.logs) == 2, str(slot.logs))


# ---- whole replays -----------------------------------------------------------------------------------------

def replay_of(folder, fullest=False):
    """the newest replay of that map with a celebration room in it (fullest: the biggest of the newest six - a match
    with many players in it, where the newest may be one against one)"""
    lines, path = [], None
    newest = sorted(glob.glob(os.path.join(A.replay_root(), folder, "*.echoreplay")), key=os.path.getmtime, reverse=True)[:6]
    for path in sorted(newest, key=os.path.getsize, reverse=True) if fullest else newest:
        with zipfile.ZipFile(path) as z:
            lines = z.read([n for n in z.namelist() if n.endswith(".echoreplay")][0]).split(b"\n")
        if len(lines) > 6000:
            break
    return path, lines


def feed(slot, t, lines, shift=0.0, limit=None, seen=None):
    """Feed a replay's frames through the camera tick, as capture() does. The game is taken to show the camera
    where the sender last put it (the replay has the camera of the day it was recorded). `seen`: filled with
    where players' heads have been - and the straight line between two frames where a player flew on during a
    hiccup of the capture (not where its position was put right: that is a gap, see Trail.add)."""
    n = 0
    first_room = last = lastT = None
    places = {}
    was = {}  # userid -> (head position, velocity)
    for ln in lines[:limit]:
        if b"\t" not in ln:
            continue
        ts, body = ln.split(b"\t", 1)
        t.frames += 1
        n += 1
        now = datetime.strptime(ts.decode()[:26], "%Y-%m-%d %H:%M:%S.%f").timestamp() + shift
        last = now
        frame = json.loads(body)
        place = A.players_place(frame, slot.roomSince is not None)[0]
        places[place] = places.get(place, 0) + 1
        if first_room is None and place == "room":
            first_room = now
        if seen is not None:
            dt = now - lastT if lastT is not None else 1 / 30
            for team in frame["teams"][:2]:
                for p in team.get("players") or []:
                    h, v = p["head"]["position"], p.get("velocity") or [0.0, 0.0, 0.0]
                    points = [h]
                    old = was.get(p.get("userid"))
                    if old is not None:
                        d = math.dist(h, old[0])
                        fly = v if math.hypot(*v) > 1.5 else old[1]
                        speed = math.hypot(*fly)
                        along = speed > 1.5 and d < speed * D.LAG_MOST and D._cos(fly, D._sub(h, old[0])) > 0.6
                        if 0.5 < d <= D.TRAIL_JUMP and (d <= max(D.TRAIL_GAP, D.TRAIL_SPEED * dt) or along):
                            steps = int(d / 0.5) + 1
                            points += [[old[0][i] + (h[i] - old[0][i]) * k / steps for i in range(3)] for k in range(1, steps)]
                    was[p.get("userid")] = (h, v)
                    for q in points:
                        seen.setdefault((int(q[0] // 1.5), int(q[1] // 1.5), int(q[2] // 1.5)), []).append(q)
        lastT = now
        link = slot.cam
        if link is not None and link.mode == "api" and link.pose is not None and link.at is not None:
            frame.setdefault("player", {})["vr_position"] = list(link.at)
        shim.frame = frame
        A.room_camera_tick(slot, t, body, now)
        step(slot, now, place)
    return n, first_room, last, places


def been(seen, x, y, z, within=1.2):
    """a player's head has been within `within` metres of that place"""
    cx, cy, cz = int(x // 1.5), int(y // 1.5), int(z // 1.5)
    w2 = within * within
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                for h in seen.get((cx + dx, cy + dy, cz + dz), ()):
                    if (h[0] - x) ** 2 + (h[1] - y) ** 2 + (h[2] - z) ** 2 <= w2:
                        return True
    return False


def whole_replays():
    lines = []
    if not any(glob.glob(os.path.join(A.replay_root(), folder, "*.echoreplay")) for folder in MAPS):
        print(f"SKIP whole replays: none in {A.replay_root()} (<map>/*.echoreplay)")
        return
    for mode in ("room", "director"):
        A.CAMERA = mode
        for folder, mapname in MAPS.items():
            path, lines = replay_of(folder)
            if not lines:
                print(f"SKIP [{mode}] {folder}: no replay of this map")
                continue
            slot, t = FakeSlot(), T()
            t.frames = 0
            errors.clear()
            seen = {}
            n, first_room, last, places = feed(slot, t, lines, seen=seen)
            posts = slot.posts
            tag = f"[{mode}] {folder} {os.path.basename(path)[1:20]} ({n} frames, {places})"
            room_at = next((i for i, p in enumerate(posts) if p[:2] == ("/ui_visibility", {"enabled": False})), None)
            if first_room is None or room_at is None:
                check(tag + ": has a celebration room to check", False, "no room in this replay")
                continue
            before, after = posts[:room_at], posts[room_at:]
            if mode == "room":
                check(tag + ": camera untouched until the room", not before, str([p[:2] for p in before[:3]]))
            else:
                moves = [p for p in before if p[0] == "/camera_transform"]
                modes = [p for p in before if p[0] == "/camera_mode"]
                check(tag + f": director ran the match ({len(moves)} camera updates, no errors)",
                      len(moves) > 1000 and slot.director not in (None, False) and not errors, str(errors[:1]))
                # where the camera stood: only where a player's head had been, or on one of the game's own fixed cameras
                fixed = [c[:3] for c in G.STATIC_CAMERAS[mapname]]
                bad = [p for p in moves if not (any(math.dist((p[1]["px"], p[1]["py"], p[1]["pz"]), c) < 0.3 for c in fixed)
                                                or been(seen, p[1]["px"], p[1]["py"], p[1]["pz"]))]
                check(tag + f": the camera only ever stood within 1.2 m of where a player had been, or on one of the game's "
                      f"fixed cameras ({len(moves) - len(bad)} of {len(moves)})", len(bad) <= len(moves) * 0.0005,
                      str([(round(p[1]['px'], 1), round(p[1]['py'], 1), round(p[1]['pz'], 1)) for p in bad[:3]]))
                onfixed = sum(1 for p in moves if any(math.dist((p[1]["px"], p[1]["py"], p[1]["pz"]), c) < 0.3 for c in fixed))
                check(tag + f": every camera update carries a field of view ({100 * onfixed / max(1, len(moves)):.0f}% of them from a fixed camera)",
                      all(0.4 <= p[1]["fovy"] <= 1.15 for p in moves))
                # turning and moving within one camera, by the clock of the game's frames the sender works to
                turn = glide = 0.0
                still = pairs = 0
                for a, b in zip(moves, moves[1:]):
                    dt = b[5] - a[5]
                    if a[4] != b[4] or not 0.005 < dt <= 0.11:
                        continue
                    pairs += 1
                    moved = math.dist((a[1]["px"], a[1]["py"], a[1]["pz"]), (b[1]["px"], b[1]["py"], b[1]["pz"]))
                    if moved > A.CAMERA_SNAP:
                        continue  # (put there at once: not a move)
                    turn = max(turn, angle(forward_of(a[1]), forward_of(b[1])) / dt)
                    glide = max(glide, moved / dt)
                    still += moved < 0.004
                check(tag + f": the camera never turns faster than {A.CAMERA_MAX_TURN:.0f} deg/s within one camera (fastest {turn:.0f})",
                      turn <= A.CAMERA_MAX_TURN * 1.1)
                check(tag + f": ... nor flies faster than {D.CATCH_UP + 8:.0f} m/s (fastest {glide:.1f}); it stands still in "
                      f"{100 * still / max(1, pairs):.0f}% of its updates", glide <= D.CATCH_UP + 8.0)
                check(tag + ": only the camera modes 'api' and 'follow' are used", all(p[1].get("mode") in ("api", "follow") for p in modes))
                # everybody in the war rooms -> the game's follow view, and no camera of ours left in the empty map
                waits = [p for p in before if p[3] == "wait"]
                if places.get("wait", 0) > 60:
                    spells, lastAt = [], None
                    for p in waits:
                        if lastAt is None or p[2] - lastAt > 1.0:
                            spells.append([p[2], 0, False])
                        lastAt = p[2]
                        if p[0] == "/camera_transform" and p[2] - spells[-1][0] > A.WAIT_AFTER + 0.5:
                            spells[-1][1] += 1
                    check(tag + f": while everybody is in the war rooms the camera is with them (the game's follow view asked "
                          f"{sum(1 for p in waits if p[1].get('mode') == 'follow')} times; {sum(s[1] for s in spells)} camera "
                          f"updates of ours later than {A.WAIT_AFTER + 0.5:.1f} s into a wait)",
                          any(p[1].get("mode") == "follow" for p in waits) and not sum(s[1] for s in spells))
                # in play the follow view only after FOLLOW_AFTER without anything to show (no flicking to and fro)
                flick = 0
                for i, p in enumerate(posts[:room_at]):
                    if p[0] == "/camera_mode" and p[1].get("mode") == "follow" and p[3] == "play":
                        back = next((q for q in posts[i + 1:room_at] if q[0] == "/camera_mode"), None)
                        flick += back is not None and back[1].get("mode") == "api" and back[2] - p[2] < 0.5
                check(tag + f": the picture never flicks to the game's follow view and back within half a second ({flick} times)", flick == 0)
                c = slot.director.counts
                print(f"     {c['subjects']} trail views ({c['turned']} had by turning), {c['static']} fixed-camera views "
                      f"({c['crowd']} for a crowd), {c['cameras']} cuts, {c['nearer']} times nearer for a wall; "
                      f"cuts within a view: { {k[5:]: v for k, v in c.items() if k.startswith('cut: ') and v} }")
            shots = [p[1]["fovy"] for p in after if p[0] == "/camera_transform" and p[1]["px"] > 150]
            check(tag + f": room: overlay off, players shot then scores ({shots.count(0.8)} + {shots.count(0.55)} sends)",
                  shots and shots[0] == 0.8 and (0.55 in shots or last - first_room < 6.5) and shots == sorted(shots, reverse=True), str(shots[:6]))
            tail = [p for p in after if p[0] in ("/camera_mode", "/ui_visibility")][1:]
            played_on = any(p[0] == "/camera_transform" and p[1]["px"] < 150 for p in after) or any(p[1].get("mode") == "follow" for p in tail)
            check(tag + ": after the room the overlay comes back if the game goes on, and nothing else is switched",
                  all(p[1].get("mode") in ("follow", "api") or p[:2] == ("/ui_visibility", {"enabled": True}) for p in tail)
                  and (not played_on or any(p[:2] == ("/ui_visibility", {"enabled": True}) for p in tail)), str([p[:2] for p in tail[:4]]))
            if mode == "room":
                # the same game goes on into a match in play: the game's follow view, moved on every FOLLOW_SWITCH seconds
                slot.posts.clear()
                t2 = T()
                t2.frames = 0
                feed(slot, t2, lines, shift=10_000, limit=30 * 60 * 3)
                nums = [p[1].get("num") for p in slot.posts if p[0] == "/camera_mode" and p[1].get("mode") == "follow"]
                put = {(p[1]["px"], p[1]["py"], p[1]["pz"]) for p in slot.posts if p[0] == "/camera_transform"}
                check(tag + f": a game kept after the room gets the follow view, moved on in turn ({len(nums)} times), and "
                      f"our camera is not put anywhere new ({len(put)} place(s): the room shot it still had)",
                      len(nums) >= 3 and len(set(nums)) >= 2 and len(put) <= 2, str((nums[:12], sorted(put)[:4])))
    # fixed cameras switched off: trail views only (a full Dyson match has fixed-camera views when they are on)
    path, dyson = replay_of("dyson", fullest=True)
    if dyson:
        A.CAMERA, A.CAMERA_FIXED = "director", False
        slot, t = FakeSlot(), T()
        t.frames = 0
        errors.clear()
        feed(slot, t, dyson, limit=7000)
        c = slot.director.counts if slot.director else {}
        check(f"fixed cameras switched off: the director shows trail views only ({c.get('subjects')} of them, "
              f"{c.get('static')} fixed-camera views)", slot.director and c["subjects"] > 5 and c["static"] == 0 and not errors, str(errors[:1]))
        A.CAMERA_FIXED = True
    # a director that fails must not cost the recording: it is switched off and the follow view takes over
    if lines:
        A.CAMERA = "director"

        class Boom:
            pose = None
            follow = False

            def tick(self, frame, now):
                raise RuntimeError("test failure")

            def lost(self):
                pass

        slot, t = FakeSlot(), T()
        t.frames = 0
        slot.director = Boom()
        slot.camTaken = True
        errors.clear()
        feed(slot, t, lines, limit=30 * 60 * 2)
        check("a failing director is switched off, logged once, and the follow view takes over",
              slot.director is False and len(errors) == 1 and any(p[0] == "/camera_mode" and p[1].get("mode") == "follow" for p in slot.posts), str(errors))


if "--quick" not in sys.argv:
    whole_replays()
A.CAMERA = "game"
print("\nALL PASS" if ok else f"\nFAILURES: {len(failed)}\n  " + "\n  ".join(failed))
sys.exit(0 if ok else 1)
