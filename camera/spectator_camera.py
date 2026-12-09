"""Spectator camera for Echo Combat: directs the camera of an Echo VR spectator game through the game's own API.

    python spectator_camera.py                   the game on this PC, API on port 6721 (the game's default)
    python spectator_camera.py --port 6722       the game was started with -httpport 6722
    python spectator_camera.py --replay FILE     no game: runs over a saved .echoreplay and lists what it would show

The game must be a spectator (echovr.exe -spectatorstream) with API access switched on ("EnableAPIAccess": true in
settings_mp_v2.json, or the in-game setting). Python 3.9 or newer; nothing else to install, and no other files: it
needs only camera_director.py, map_geometry.py and map_free.py beside it (the map data is inside those). No game at
hand: python camera_test.py checks the camera code, python live_test.py runs this program against a stand-in for a
game (that one plays a saved replay as the game).

What it does, in an Echo Combat match:
  * during play it follows the action: a camera behind the player worth watching, in space players have been in
    (map_free.py), with as much of the fighting around that player in the picture as it can get - or on the path
    the player has just flown where no such place is known - standing still while the player is near, following
    when it gets away; or one of the game's own fixed cameras when many players are fighting in one place
    (camera_director.py)
  * before a match and between rounds, when everybody is in the war rooms, a steady camera of its own there,
    holding one room's players, then the other's
  * when the match is over it shows the players in the celebration room and then the scoreboard, close enough to
    read

Each part can be switched off (see --help), also while it runs: put {"camera": "game"} into
spectator_camera.settings.json next to this file and it lets go within 5 seconds.

GENERATED FILE. This is the camera code of the ECRanked recorder (APICapture.py) with a small program around it;
it is written by export_camera_project.py there. Change the camera in the recorder, not here.
"""
import argparse
import ctypes
import http.client
import json
import math
import os
import re
import select
import sys
import threading
import time
import traceback
import zipfile
from datetime import datetime

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
FRAMERATE = 30   # /session frames read a second
SETTINGS_FILE = os.path.join(SCRIPT_DIR, "spectator_camera.settings.json")  # optional, see camera_setting()
stopEvent = threading.Event()


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def log_error(context):
    """Call inside an except block: says where it happened and prints the traceback."""
    log(f"ERROR in {context}:\n{traceback.format_exc().rstrip()}")


def save_settings(**changes):
    """Put `changes` into the settings file, keeping what else is in it (the recorder has the same for its own
    settings file; the camera code calls it from set_spectator_bot, the one on/off switch)."""
    settings = {}
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            settings = json.load(f)
    except (OSError, ValueError):
        pass
    if not isinstance(settings, dict):
        settings = {}
    settings.update(changes)
    try:
        tmp = SETTINGS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2)
        os.replace(tmp, SETTINGS_FILE)
    except OSError as e:
        log(f"Could not save settings to {SETTINGS_FILE}: {e}")


try:
    import camera_director  # what to show during play; imports map_geometry (walls, the game's fixed cameras) and
    #                         map_free (where players have been: places for the camera, the war rooms)
except Exception:  # without it the celebration room shots and the war rooms still work
    log_error("loading camera_director.py - following the action is off")
    camera_director = None


def replay_root():
    """Where saved replays are looked for by camera_test.py and camera_sim.py: <data>/Replays/<map>/*.echoreplay,
    <data> being the ECRANKED_DIR environment variable or the folder "data" next to this file."""
    import ecranked_paths
    return ecranked_paths.subdir("Replays")


# --- Camera -----------------------------------------------------------------------------------------
# Who decides what a spectator game shows (settings file key "camera"):
#   "director" - the recorder: with the players in their war rooms before a match and between rounds, all through
#                play (camera_director.py: trails the player worth watching) and in the celebration room
#   "room"     - the game's own camera during the match, the recorder only in the celebration room
#   "game"     - the game's own camera always (what it was before 2026-11-12)
# How: the game's own API on each game's -httpport. POST /camera_mode {"mode": "api"} hands the camera over and POST
# /camera_transform {px py pz qx qy qz qw fovy} places it (keys read from the exe's strings next to the routes at
# 0x16e3f6c; fovy = vertical field of view in radians - smaller zooms in, and left out the picture is an extreme zoom;
# axes x left, y up, z forward, checked by reading the camera back from /session). {"mode": "follow", "num": n} is the
# game's own third-person view of a player. Once set, the game never takes the camera back by itself.
CAMERA = "director"
# Parts of that which can be switched off one by one (the "Spectator camera" check list in the window; settings file
# keys "camera_room", "camera_fixed", "camera_war_rooms", "camera_war_own", "camera_behind"). All of it is read again
# every few seconds while recording.
CAMERA_ROOM = True        # the celebration room shots (off: with "director" the game's follow view there)
CAMERA_FIXED = True       # the director may use the game's own fixed cameras (a crowd fighting in one place)
CAMERA_WAR_ROOMS = True   # with "director": the camera goes to the players in the war rooms (off: it stays in the map)
CAMERA_WAR_OWN = True     # ... and there it is the recorder's own, standing still and holding the room's players (off:
                          # the game's follow view of one player, as it was until 2026-11-13 - "it randomly went to
                          # the side")
CAMERA_BEHIND = True      # with "director": the camera stands behind its player where players have been (off: only on
                          # the player's own path, as it was until 2026-11-13)
CAMERA_PARTS = (("camera_room", "CAMERA_ROOM"), ("camera_fixed", "CAMERA_FIXED"), ("camera_war_rooms", "CAMERA_WAR_ROOMS"),
                ("camera_war_own", "CAMERA_WAR_OWN"), ("camera_behind", "CAMERA_BEHIND"))

# Celebration room. When a match ends the players are moved there (the same place on all four maps, ~190 m from the
# map) for ~25 s. The game's own camera only goes along when it happened to be following a player (5 of 8 matches
# checked 2026-11-12; otherwise it stayed on an empty view of the map). These shots are shown instead, each from its
# start time (seconds after the players arrive) until the next: (start, camera position, point looked at, fovy).
# The scoreboard is about 3.75 m wide, centred near (188.0, -11.3, 44.6) (measured from two camera distances, live
# matches DA30EC39 / 31267DE8).
ROOM_BOX = ((176.0, 198.0), (-19.0, -5.0), (12.0, 50.0))  # x, y, z range the players stand in (8 replays, 4 maps)
# Once the shots are on, players anywhere within ROOM_NEAR of the room's middle still count as in it: they fly about
# (live match E7F3D560, two players: one left the box above after 8 s and the scores shot was given up for the game's
# follow view of a wall). The war rooms are 230 m and 380 m from here, the maps 190 m.
ROOM_CENTRE = (187.0, -12.0, 31.0)
ROOM_NEAR = 45.0
ROOM_SHOTS = [
    (0.0, (187.7, -10.5, 33.0), (188.0, -11.5, 44.6), 0.8),   # the players in front of the scoreboard
    # The scores, close enough to read. From above the players' heads (they stand at y -14.5 .. -10.8 and a camera
    # at their height had a player's back filling the picture, live match E1103AC0), and aimed above the board's
    # centre so the board sits below the game's own "... TEAM WINNER" banner in the upper middle of the screen.
    # (Seen live, match 9F0780D5: board fully readable, nothing in front of it. On payload maps the banner stays
    # up for the whole time in the room - match 05B26B01 - so the board must stay below it; aimed a little to the
    # board's right so the board is clear of the minimap in the lower right corner.)
    (6.0, (188.0, -8.3, 36.5), (187.4, -10.6, 44.6), 0.55),
]
ROOM_HIDE_UI = True                  # switch the game's overlay (the winner banner, team lists, minimap) off in the
                                     # room and on again after it: the scoreboard is part of the room, not the overlay
ROOM_CHECK_EVERY = FRAMERATE // 2    # frames between looks for the celebration room by ROOM_CLOSE_AFTER
ROOM_MIN_PLAY = 30                   # seconds of this match recorded before the room is looked for
ROOM_REPOST = 2.0                    # a camera that stands still is sent again this often
ROOM_LEFT_AFTER = 2.0                # seconds without the players in the room before the room shots are given up
ROOM_AGAIN_AFTER = 90.0              # ... and they are not started again sooner than this after that

# War rooms: where each team waits before the match and between rounds (and its dead until they are back) - two
# fixed places far from every map, orange near (-151, -10, 200), blue near (200, -10, -199) (12 replays, 22,800
# samples). While everybody is there the map is empty, and the game's own camera was with the players only about
# half of that time (53 % of 6,265 samples). The camera is given to the game's follow view then: it is with a
# player, in the room, and is moved on to the next player every FOLLOW_SWITCH seconds.
MAP_RADIUS = 150.0                   # players nearer the map's origin than this are in the map (Dyson reaches 135 m;
                                     # the war rooms are ~250 and ~280 m away, the celebration room 193 m)
WAIT_AFTER = 0.4                     # seconds everybody must have been out of the map before the camera goes to them
FOLLOW_SWITCH = 12.0
FOLLOW_AFTER = 1.0                   # seconds the director must have had nothing to show in play before the game's
                                     # follow view takes over (the camera stands still meanwhile; a round begins with
                                     # the follow view anyway: it comes from the war rooms)
FOLLOW_MIN = 2.5                     # ... and seconds that view then stays at least: no flicking there and back
FOLLOW_ASTRAY = 15.0                 # metres from every player there is at which the follow view is with nobody (it was
FOLLOW_SETTLE = 0.5                  # given a player that is not there) - after this many seconds it is given the next
                                     # (the game's camera is with the player asked for within 0.4 s; 1.0 until
                                     # 2026-11-13, when the owner marked that second "This appears to be out of bounds")

# Sending the camera (CameraLink). The game answers a request one to two of its frames after it arrives, so one
# request at a time reached it on every second frame only: live, a game drawing 32 frames a second took a new camera
# 16 times a second and the picture juddered (E7F3D560, 2026-11-12). So requests go out on several connections, two
# for every frame of the game, each worked out for the frame it will be used in.
CAMERA_TICK_EVERY = 1                # frames between camera ticks (each parses the frame: ~0.5 ms)
CAMERA_CONNECTIONS = 6               # connections the camera is sent on in turn
CAMERA_EASE = 0.15                   # seconds over which a correction to where the camera should be is taken up
CAMERA_TURN = 0.4                    # seconds the camera takes to turn towards what it should look at (smooth turns)
CAMERA_MAX_TURN = 80.0               # ... and the most it turns, degrees a second (the game's own camera: p99 154-188)
CAMERA_DEAD = 8.0                    # degrees off the middle of the picture within which it does not turn at all: no
                                     # quick side to side ("for the camera operator, prevent quick side to side motions")
CAMERA_MAX_PITCH = 75.0              # degrees up or down the camera looks at most: straight up or down a level camera
                                     # has no left and the picture would spin (what it looks at is then 15 degrees off
                                     # the middle of a picture 60 degrees high)
CAMERA_SNAP = 3.0                    # metres between where the camera is and where it should be from which it is put
                                     # there at once instead of moved there (through whatever lies between)
CAMERA_RUN_ON = 0.12                 # seconds the camera goes on as it was moving after the last frame it was worked
                                     # out from (a frame is ~33 ms old when it is used; in a stall the camera stops)
CAMERA_ZOOM_TAU = 1.0                # the same for zooming
CAMERA_TURN_ACCEL = 300.0            # degrees a second, each second, by which its turning speeds up, slows or changes
                                     # direction at most (0 = no limit). Without it a new thing to look at set it
                                     # turning at up to CAMERA_MAX_TURN from one frame of the game to the next - a jolt
                                     # (simulated at 60 frames a second over saved matches of 2026-11-15: seldom, one
                                     # every 2-5 minutes, but of up to 4,700 degrees a second per second). Slowing into
                                     # what it looks at needs 200 at most (CAMERA_MAX_TURN / CAMERA_TURN), so it does
                                     # not swing past it.
CAMERA_BACK_HOLD = 0.8               # seconds after it has turned one way in which it turns back the other way only
CAMERA_DEAD_BACK = 16.0              # ... for something this many degrees off the middle of its picture (CAMERA_DEAD
                                     # otherwise; 0 seconds = off). A player a few metres from the camera that darts
                                     # to one side and back took it left and right within half a second.
CAMERA_TIMEOUT = 2.0                 # a camera request that has no answer after this long has failed
CAMERA_BLOCK = 0.3                   # the longest the camera thread itself waits on a socket (connecting, reading an
                                     # answer that has begun to come): with CAMERA_TIMEOUT there, one slow connection
                                     # held every other request - the camera stood still for two seconds
CAMERA_RETRY = 0.5                   # after a failed request nothing is sent for this long, twice as long after each
                                     # further failure in a row (30 s at most)
CAMERA_MAX_FAILS = 10                # failed camera requests in a row (a second apart or more) before it is left
                                     # alone for this game (about two minutes of them)
CAMERA_OFF_FOR = 0.7                 # seconds the game's camera must have been somewhere else than it was put before
                                     # it is handed over again (was 2.0), ...
CAMERA_OFF_AGAIN = 3.0               # ... and how soon after that it may be handed over once more (was 10.0)
WAR_KEEP = 8.0                       # seconds the recorder's own war-room camera stays as it is when there is no
                                     # place for a new one, before the game's follow view is fallen back on (0 = at once)


# =============================================================================
# Camera
# =============================================================================

def level_left(forward, was=None):
    """The left of a camera that looks along the unit vector `forward` and has no roll: level, at right angles to it.
    `was`: its left before - kept when the camera looks nearly straight up or down, where left is undefined and
    working it out anew every time would spin the picture."""
    flat = math.hypot(forward[0], forward[2])
    if flat > 0.2 or was is None:
        if flat < 1e-6:
            return (1.0, 0.0, 0.0)
        return (forward[2] / flat, 0.0, -forward[0] / flat)  # up x forward, with up = (0, 1, 0)
    n = math.hypot(was[0], was[2])
    if n < 1e-6:
        return (1.0, 0.0, 0.0)
    l = (was[0] / n, 0.0, was[2] / n)
    if flat > 1e-6:  # towards the exact one as the camera comes off the vertical, hardly at all right at it
        exact = (forward[2] / flat, 0.0, -forward[0] / flat)
        if exact[0] * l[0] + exact[2] * l[2] < 0:
            return l
        k = (flat / 0.2) ** 2
        l = (l[0] + (exact[0] - l[0]) * k, 0.0, l[2] + (exact[2] - l[2]) * k)
        n = math.hypot(l[0], l[2]) or 1.0
        l = (l[0] / n, 0.0, l[2] / n)
    return l


_PITCH_SIN, _PITCH_COS = math.sin(math.radians(CAMERA_MAX_PITCH)), math.cos(math.radians(CAMERA_MAX_PITCH))


def no_steeper(way):
    """The unit vector `way`, tilted no further up or down than CAMERA_MAX_PITCH."""
    if abs(way[1]) <= _PITCH_SIN:
        return way
    flat = math.hypot(way[0], way[2])
    if flat < 1e-6:
        return (0.0, math.copysign(_PITCH_SIN, way[1]), _PITCH_COS)
    k = _PITCH_COS / flat
    return (way[0] * k, math.copysign(_PITCH_SIN, way[1]), way[2] * k)


def turned(way, want, share, most, spin=None, dt=0.0, accel=0.0):
    """The unit vector `way` turned towards `want` by `share` of the way there, by `most` radians at most - as a
    camera on a tripod turns: round (pan) and up or down (tilt) each for itself, never steeper than
    CAMERA_MAX_PITCH. (Turned the shortest way, a camera looking steeply up would go over the top and its picture
    would spin; held back from that it would not get round at all.)
    With `spin` - how fast it was turning, (pan, tilt) in radians a second - the turn of these `dt` seconds differs
    from that by `accel` radians a second per second at most, and (the new way, the new spin) is returned."""
    if spin is not None:
        return _turned_gently(way, want, share, most, spin, dt, accel)
    limit = math.radians(CAMERA_MAX_PITCH)
    pan, tilt = math.atan2(way[0], way[2]), math.asin(max(-1.0, min(1.0, way[1])))
    dpan = (math.atan2(want[0], want[2]) - pan + math.pi) % (2.0 * math.pi) - math.pi
    dtilt = max(-limit, min(limit, math.asin(max(-1.0, min(1.0, want[1]))))) - tilt
    if math.hypot(want[0], want[2]) < 1e-6:
        dpan = 0.0  # (straight up or down: any heading will do - the one it has)
    step = math.hypot(dpan, dtilt) * share
    if step > most > 0.0:
        share *= most / step
    pan, tilt = pan + dpan * share, max(-limit, min(limit, tilt + dtilt * share))
    return (math.sin(pan) * math.cos(tilt), math.sin(tilt), math.cos(pan) * math.cos(tilt))


def _turned_gently(way, want, share, most, spin, dt, accel):
    """turned() with its turning speed limited in how fast it changes (see there)."""
    if dt <= 0.0:
        return way, spin
    limit = math.radians(CAMERA_MAX_PITCH)
    pan, tilt = math.atan2(way[0], way[2]), math.asin(max(-1.0, min(1.0, way[1])))
    dpan = (math.atan2(want[0], want[2]) - pan + math.pi) % (2.0 * math.pi) - math.pi
    dtilt = max(-limit, min(limit, math.asin(max(-1.0, min(1.0, want[1]))))) - tilt
    if math.hypot(want[0], want[2]) < 1e-6:
        dpan = 0.0
    step = math.hypot(dpan, dtilt) * share
    if step > most > 0.0:
        share *= most / step
    wp, wt = dpan * share / dt, dtilt * share / dt  # how fast it would turn without the limit
    dp, dq = wp - spin[0], wt - spin[1]
    change, most_change = math.hypot(dp, dq), accel * dt
    if change > most_change > 0.0:
        wp, wt = spin[0] + dp * most_change / change, spin[1] + dq * most_change / change
    new_tilt = max(-limit, min(limit, tilt + wt * dt))
    wt = (new_tilt - tilt) / dt  # (held at the steepest it may look: it is not turning there)
    pan, tilt = pan + wp * dt, new_tilt
    return (math.sin(pan) * math.cos(tilt), math.sin(tilt), math.cos(pan) * math.cos(tilt)), (wp, wt)


def look_quat(pos, target, left=None):
    """(qx, qy, qz, qw) for /camera_transform: a level camera at `pos` looking at `target`. The game's axes are
    x = left, y = up, z = forward (identity looks along +z; checked live by reading vr_forward back from /session).
    `left`: see level_left."""
    f = [target[i] - pos[i] for i in range(3)]
    n = (f[0] ** 2 + f[1] ** 2 + f[2] ** 2) ** 0.5
    if n < 1e-6:
        return 0.0, 0.0, 0.0, 1.0
    f = [v / n for v in f]
    l = level_left(f, left)
    u = [f[1] * l[2] - f[2] * l[1], f[2] * l[0] - f[0] * l[2], f[0] * l[1] - f[1] * l[0]]  # forward x left
    m = ((l[0], u[0], f[0]), (l[1], u[1], f[1]), (l[2], u[2], f[2]))  # columns: where x, y, z end up
    tr = m[0][0] + m[1][1] + m[2][2]
    if tr > 0:
        s = (tr + 1.0) ** 0.5 * 2
        return (m[2][1] - m[1][2]) / s, (m[0][2] - m[2][0]) / s, (m[1][0] - m[0][1]) / s, s / 4
    if m[0][0] > m[1][1] and m[0][0] > m[2][2]:
        s = (1.0 + m[0][0] - m[1][1] - m[2][2]) ** 0.5 * 2
        return s / 4, (m[0][1] + m[1][0]) / s, (m[0][2] + m[2][0]) / s, (m[2][1] - m[1][2]) / s
    if m[1][1] > m[2][2]:
        s = (1.0 + m[1][1] - m[0][0] - m[2][2]) ** 0.5 * 2
        return (m[0][1] + m[1][0]) / s, s / 4, (m[1][2] + m[2][1]) / s, (m[0][2] - m[2][0]) / s
    s = (1.0 + m[2][2] - m[0][0] - m[1][1]) ** 0.5 * 2
    return (m[0][2] + m[2][0]) / s, (m[1][2] + m[2][1]) / s, s / 4, (m[1][0] - m[0][1]) / s


def way_towards(a, b):
    """The unit vector from a towards b, or None when they are the same point."""
    d = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    n = (d[0] ** 2 + d[1] ** 2 + d[2] ** 2) ** 0.5
    return (d[0] / n, d[1] / n, d[2] / n) if n > 1e-6 else None


def players_place(frame, shots=False):
    """Where a /session frame's players (blue and orange) are: "room" (most of them in the celebration room), "play"
    (at least one player in the map - one alone counts: a 0v1 match), "wait" (nobody in the map: everybody is in the war
    rooms - before the match, between rounds) or None (nobody there). Returns (place, number of players).
    `shots`: the celebration room shots are on. Then players anywhere in that room count (they do not stay in front
    of the scoreboard), and so does a room everybody has left the match from: the scoreboard is still there."""
    heads, listed = heads_there(frame)
    if not heads:
        return ("room" if shots else None), listed
    inRoom = sum(all(lo <= pos[i] <= hi for i, (lo, hi) in enumerate(ROOM_BOX)) for pos in heads)
    if inRoom >= max(1, len(heads) * 0.6):
        return "room", listed
    if shots:
        near = sum(sum((pos[i] - ROOM_CENTRE[i]) ** 2 for i in range(3)) ** 0.5 < ROOM_NEAR for pos in heads)
        if near >= max(1, len(heads) * 0.5):
            return "room", listed
    inMap = sum((pos[0] ** 2 + pos[1] ** 2 + pos[2] ** 2) ** 0.5 < MAP_RADIUS for pos in heads)
    if inMap == 0:
        return "wait", listed
    # One player alone in the map is play too (2026-11-22, the owner: "when its a 0v1 match, just follow the player,
    # rather than staring at a blank screen" - it took two players, so with one the camera was sent nothing and stayed
    # in the war room that player had left: 542C74E9, 267 of 271 s more than 45 m from the only player).
    return "play", listed


def not_loaded(p):
    """A player the game lists before it has loaded in: its head at exactly 0, 0, 0 (the same test as
    camera_director.not_loaded - that module may be missing). The hands are there too, until the last frame or two
    before it appears in its war room: then they are already where its arms hold them, round a head still at 0, 0, 0
    (99E02AD5, 2026-11-12: two such frames)."""
    v = (p.get("head") or {}).get("position")
    return isinstance(v, list) and len(v) == 3 and not any(v)


def heads_there(frame):
    """(where the heads of a /session frame's players are, how many players it lists). A player that has not loaded
    in yet is listed, at exactly 0, 0, 0 - the middle of the map, where it is not: it has no place. (A2A5A526,
    2026-11-12: one such player for 24 s before the match, the other in its war room. Taken for a player in the map,
    it kept the camera out of the war room, and the game's follow view of it is inside the map's geometry: black.)"""
    heads, listed = [], 0
    for team in (frame.get("teams") or [])[:2]:
        for p in team.get("players") or []:
            pos = (p.get("head") or {}).get("position")
            if isinstance(pos, list) and len(pos) == 3:
                listed += 1
                if not not_loaded(p):
                    heads.append(pos)
    return heads, listed


class CameraLink:
    """Sends a slot's game the camera it should show, on its own thread so that a camera request never holds up a
    frame of the recording.

    The capture thread says what is wanted: show() a pose - where the camera is and how it moves, what it looks at
    and how that moves - or ask() a single request (a camera mode, the overlay). The thread turns poses into
    /camera_transform requests on CAMERA_CONNECTIONS connections in turn, about two for every frame of the game
    (it takes one to two of its frames to answer a request, so one connection alone reaches every second frame
    only). The moments the game's answers come are the moments its frames begin; each request is worked out for
    the middle of the frame it will be used in, so the camera moves evenly from frame to frame whatever the timing
    of the requests. A correction between two poses is taken up over CAMERA_EASE seconds instead of at once."""

    def __init__(self, slot):
        self.slot = slot
        self.pose = None        # wanted: (position, its velocity, point looked at, its velocity, fovy, camera id, time)
        self.requests = []      # single requests (path, payload) to send first, in order, one at a time
        self.asked = None       # the single request that is on its way
        self.thread = None
        self.stopped = False
        self.mode = None        # the camera mode the game last accepted
        self.fails = 0          # failed requests in a row, counted at most once a second
        self.failAt = 0.0
        self.retryAt = 0.0      # nothing is sent before this time (after a failure)
        self.frame = 1.0 / 60   # the game's frame time, from the gaps between its answers
        self.gaps = []
        self.answerAt = None    # when the game last answered = when one of its frames began
        self.sendAt = 0.0       # when the next request is due
        self.sends = 0
        # the camera as last worked out
        self.cut = None         # camera id of the pose it shows: a new id is a cut, not a move
        self.at = None          # position
        self.way = None         # the way it looks (unit vector)
        self.spin = (0.0, 0.0)  # how fast it is turning: round and up, radians a second (see CAMERA_TURN_ACCEL)
        self.turnWay = 0.0      # which way round it last turned at some speed (+1 / -1), and for which frame of the
        self.turnAt = 0.0       # game that was (see CAMERA_BACK_HOLD)
        self.okAt = 0.0         # when the game last answered a request
        self.lost = 0           # requests without an answer while the game answered others (no reason to wait)
        self.failed = 0         # times the game did not answer at all (each followed by a wait)
        self.handed = 0         # times the camera was handed over again because the game had it somewhere else
        self.held = False       # the operator has this game's camera (CAMERA_KEY): nothing is sent
        self.followSecs = 0.0   # seconds the game's follow view was on in place of a camera of ours (follow_view)
        self.followTick = 0.0
        self.left = None        # its left, kept so the picture does not spin when it looks straight up or down
        self.fovy = None
        self.forFrame = 0.0     # the time of the game's frame it was worked out for
        self.sent = None        # the last /camera_transform, and when
        self.sentAt = 0.0

    # ---- what the capture thread says ----------------------------------------------------------------

    def show(self, pose):
        self.pose = pose
        self.start()

    def release(self):
        """Stop sending poses (the camera stays as it is, or is given to one of the game's own modes with ask())."""
        self.pose = None

    def ask(self, path, payload):
        self.requests.append((path, payload))
        self.start()

    def asking(self, path):
        """Such a request is waiting or on its way."""
        on = self.asked
        return (on is not None and on[0] == path) or any(r[0] == path for r in list(self.requests))

    def start(self):
        if self.thread is None and not self.stopped:
            self.thread = threading.Thread(target=self.run, name=f"camera-{self.slot.index + 1}", daemon=True)
            self.thread.start()

    def stop(self):
        self.stopped = True

    # ---- what is sent ----------------------------------------------------------------------------------

    def next(self, now):
        """The request to send now, or None: a single request first (one at a time, so they stay in order), then -
        once the game has the camera in "api" mode - the camera for the frame this request will reach."""
        if self.asked is not None:
            return None
        if self.requests:
            self.asked = self.requests.pop(0)
            return self.asked
        pose = self.pose
        if pose is None:
            return None
        if self.mode != "api":
            self.asked = ("/camera_mode", {"mode": "api"})
            return self.asked
        payload = self.work_out(pose, now)
        if payload == self.sent and now - self.sentAt < ROOM_REPOST:
            return None  # unchanged (the same frame of the game, or a camera that stands still): not sent again yet
        self.sent, self.sentAt = payload, now
        return ("/camera_transform", payload)

    def work_out(self, pose, now):
        """The /camera_transform for the frame of the game that a request sent now will be used in."""
        pos, vel, focus, fvel, fovy, cut, stamp = pose
        begins = now
        if self.answerAt is not None and now - self.answerAt < 1.0:
            begins = self.answerAt + math.ceil((now - self.answerAt) / self.frame) * self.frame
        when = begins + self.frame / 2
        # (a pose older than CAMERA_RUN_ON: the capture has stalled - the camera does not fly on blind)
        ahead = min(CAMERA_RUN_ON, max(0.0, when - stamp))
        wantAt = (pos[0] + vel[0] * ahead, pos[1] + vel[1] * ahead, pos[2] + vel[2] * ahead)
        wantLook = (focus[0] + fvel[0] * ahead, focus[1] + fvel[1] * ahead, focus[2] + fvel[2] * ahead)
        if (cut != self.cut or self.at is None or self.way is None
                or sum((wantAt[i] - self.at[i]) ** 2 for i in range(3)) > CAMERA_SNAP ** 2):
            self.cut, self.at, self.fovy, self.left = cut, wantAt, fovy, None
            self.way = no_steeper(way_towards(wantAt, wantLook) or (0.0, 0.0, 1.0))
            self.spin, self.turnWay = (0.0, 0.0), 0.0
        else:
            # Where it is: move as the pose says it moves, and take up the rest of the way to where the pose says
            # it is bit by bit - steady motion is followed without lag, a correction never shows as a jump.
            # Where it looks: turned towards what it should look at over CAMERA_TURN seconds, so a player darting
            # across the picture is caught up with, not snapped to. The clock is the game's frames, not ours: two
            # requests for the same frame are the same.
            dt = min(0.1, max(0.0, when - self.forFrame))
            a = 1.0 - math.exp(-dt / CAMERA_EASE)
            self.at = tuple(self.at[i] + vel[i] * dt + (wantAt[i] - self.at[i] - vel[i] * dt) * a for i in range(3))
            want = way_towards(self.at, wantLook)
            if want is not None:
                share = 1.0 - math.exp(-dt / CAMERA_TURN)
                if CAMERA_DEAD > 0.0:
                    # A calm operator: while what it looks at stays within CAMERA_DEAD of the middle of its picture
                    # it does not turn at all (a player stepping from side to side is not followed), and beyond
                    # that only as far as brings it back to that edge. Having just turned one way, it leaves more
                    # be on the other side (CAMERA_DEAD_BACK) before it turns back.
                    dead = CAMERA_DEAD
                    if self.turnWay and CAMERA_BACK_HOLD > 0.0 and 0.0 <= when - self.turnAt < CAMERA_BACK_HOLD:
                        round_to = (math.atan2(want[0], want[2]) - math.atan2(self.way[0], self.way[2])
                                    + math.pi) % (2.0 * math.pi) - math.pi
                        if round_to * self.turnWay < 0.0:
                            dead = max(dead, CAMERA_DEAD_BACK)
                    c = max(-1.0, min(1.0, sum(self.way[i] * want[i] for i in range(3))))
                    off = math.degrees(math.acos(c))
                    share = share * max(0.0, off - dead) / off if off > 1e-6 else 0.0
                if CAMERA_TURN_ACCEL > 0.0:
                    self.way, self.spin = turned(self.way, want, share, math.radians(CAMERA_MAX_TURN) * dt,
                                                 self.spin, dt, math.radians(CAMERA_TURN_ACCEL))
                    if abs(self.spin[0]) > math.radians(8.0):
                        self.turnWay, self.turnAt = (1.0 if self.spin[0] > 0.0 else -1.0), when
                else:
                    self.way = turned(self.way, want, share, math.radians(CAMERA_MAX_TURN) * dt)
            self.fovy += (fovy - self.fovy) * (1.0 - math.exp(-dt / CAMERA_ZOOM_TAU))
        # The clock of the game's frames is an estimate, and sets itself again when the game's frame rate changes:
        # a request may then be for a moment before the last one's. The camera does not go back for it - the time
        # between would be counted twice (seen in two replays of 2026-11-12 recorded partly at 10 frames a second:
        # one update each that turned at 96 and 126 degrees a second by this clock).
        if when > self.forFrame or when < self.forFrame - 1.0:
            self.forFrame = when
        self.left = level_left(self.way, self.left)
        point = (self.at[0] + self.way[0], self.at[1] + self.way[1], self.at[2] + self.way[2])
        qx, qy, qz, qw = look_quat(self.at, point, self.left)
        return {"px": round(self.at[0], 3), "py": round(self.at[1], 3), "pz": round(self.at[2], 3),
                "qx": round(qx, 5), "qy": round(qy, 5), "qz": round(qz, 5), "qw": round(qw, 5),
                "fovy": round(self.fovy, 3)}

    def answered(self, what, ok, at, why="", sentAt=None):
        """The game's answer to a request has come (or has not: ok False). `sentAt`: when the request was sent."""
        path, payload = what
        if what is self.asked:
            self.asked = None
        if ok:
            self.fails = 0
            self.okAt = at
            self.slot.camTaken = True
            if path == "/camera_mode":
                self.mode = payload.get("mode")
                self.at = None  # whatever the camera did meanwhile: the next pose starts where it says
            elif path == "/ui_visibility":
                self.slot.uiHidden = not payload.get("enabled")
            if self.answerAt is None or at - self.answerAt > 0.004:  # (answers of one frame come together)
                if self.answerAt is not None and at - self.answerAt < 0.5:
                    self.gaps.append(at - self.answerAt)
                    del self.gaps[:-31]
                    self.frame = min(0.1, max(1.0 / 240, sorted(self.gaps)[len(self.gaps) // 2]))
                self.answerAt = at
            return
        if path == "/camera_transform":
            self.sent = None
        if path == "/ui_visibility":
            return  # asked again by the caller: no reason to give the camera up
        if sentAt is not None and self.okAt > sentAt:
            # The game has answered other requests since this one was sent: it is there, one request went astray.
            # No wait (until 2026-11-15 nothing was sent for two seconds after any failure: the camera stood still).
            self.lost += 1
            if self.lost == 1:
                self.slot.log(f"Camera request {path} got no answer ({why}) while the game answered others - carrying on")
            return
        if at - self.failAt >= 1.0:
            # The API drops for a few seconds at level changes and between matches: wait longer after each failure
            # in a row (0.5, 1, 2 ... 30 s) and only give the camera up for this game after CAMERA_MAX_FAILS of them.
            self.fails += 1
            self.failed += 1
            self.failAt = at
            self.retryAt = at + min(30.0, CAMERA_RETRY * 2 ** (self.fails - 1))
            if self.fails in (1, CAMERA_MAX_FAILS):
                self.slot.log(f"Camera request {path} failed ({why})"
                              + (f" - {CAMERA_MAX_FAILS} in a row: leaving this game's camera alone from now on"
                                 if self.fails >= CAMERA_MAX_FAILS else " - trying again shortly"))

    # ---- the thread ------------------------------------------------------------------------------------

    def run(self):
        # connection, the request it is waiting for an answer to, when that was sent
        conns = [[None, None, 0.0] for _ in range(CAMERA_CONNECTIONS)]
        errors = 0
        try:
            while not self.stopped and not stopEvent.is_set():
                try:
                    self.pump(conns)
                except Exception:
                    errors += 1
                    if errors == 1:
                        log_error(f"{self.slot.tag} camera sender")
                    if errors >= 20:
                        self.slot.log("Camera sender stopped for this game after 20 errors")
                        self.stopped = True
                    time.sleep(0.2)
        finally:
            for c in conns:
                if c[0] is not None:
                    c[0].close()

    def pump(self, conns):
        """Take in the answers that have come, then send the next request when it is due."""
        now = time.time()
        waiting = [c for c in conns if c[1] is not None]
        idle = self.pose is None and not self.requests
        pause = 0.05 if idle else max(0.0, min(0.05, self.sendAt - now))
        if waiting:
            socks = [c[0].sock for c in waiting if c[0].sock is not None]
            try:
                ready = select.select(socks, [], [], pause)[0] if socks else []
            except (OSError, ValueError):
                ready = socks  # one of them was closed: reading says which
            at = time.time()
            for c in waiting:
                if c[0].sock is None or c[0].sock in ready:
                    what, c[1] = c[1], None
                    try:
                        reply = c[0].getresponse()
                        reply.read()
                        self.answered(what, reply.status == 200, at, f"HTTP {reply.status}", c[2])
                    except (OSError, http.client.HTTPException) as e:
                        c[0].close()
                        self.answered(what, False, at, repr(e), c[2])
                elif at - c[2] > CAMERA_TIMEOUT:
                    what, c[1] = c[1], None
                    c[0].close()
                    self.answered(what, False, at, "no answer", c[2])
        elif pause > 0:
            time.sleep(pause)
        now = time.time()
        if now < self.sendAt:
            return
        if now < self.retryAt or self.fails >= CAMERA_MAX_FAILS:
            self.sendAt = now + 0.05  # nothing may be sent for now: look again shortly
            return
        free = next((c for c in conns if c[1] is None), None)
        if free is None:
            self.sendAt = now + 0.002  # every connection is waiting for its answer
            return
        gap = max(0.008, self.frame / 2)
        self.sendAt = self.sendAt + gap if now - self.sendAt < gap else now + gap
        what = self.next(now)
        if what is None:
            return
        try:
            if free[0] is None or free[0].port != self.slot.port or now - free[2] > 1.0:
                # (also one that has stood idle: the game may have closed it meanwhile)
                if free[0] is not None:
                    free[0].close()
                free[0] = http.client.HTTPConnection("127.0.0.1", self.slot.port, timeout=CAMERA_BLOCK)
            free[0].request("POST", what[0], body=json.dumps(what[1]), headers={"Content-Type": "application/json"})
            free[1], free[2] = what, now
            self.sends += 1
        except (OSError, http.client.HTTPException) as e:
            free[0].close()
            self.answered(what, False, now, repr(e))


_cameraSetting = [0.0, None]  # when the settings file was last looked at for "camera", and its modification time then


def camera_setting(now):
    """Looks at the settings file's camera keys again every few seconds, so that the camera can be taken from the
    director (or given to it) without a restart and in the middle of a match: set "camera" to "room" or "game" in
    APICapture.settings.json - or clear the box in the window - and a game whose camera is ours goes to the game's
    own follow view within seconds (the game never takes its camera back by itself)."""
    global CAMERA
    if now - _cameraSetting[0] < 5.0:
        return
    _cameraSetting[0] = now
    try:
        mtime = os.path.getmtime(SETTINGS_FILE)
        if mtime == _cameraSetting[1]:
            return
        _cameraSetting[1] = mtime
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            settings = json.load(f)
        value = settings.get("camera")
    except (OSError, ValueError, AttributeError):
        return
    if value in ("director", "room", "game") and value != CAMERA:
        log(f'Camera setting changed in the settings file: "{CAMERA}" -> "{value}"')
        CAMERA = value
    if isinstance(settings.get("spectator_bot"), bool) and settings["spectator_bot"] == cameraHeld[0]:
        cameraHeld[0] = not settings["spectator_bot"]
        log(f'Spectator bot switched {"on" if settings["spectator_bot"] else "off"} in the settings file')
    for key, name in CAMERA_PARTS:
        if isinstance(settings.get(key), bool) and settings[key] != globals()[name]:
            log(f'Camera setting changed in the settings file: "{key}" is now {"on" if settings[key] else "off"}')
            globals()[name] = settings[key]


_cameraChecking = [False]  # a look at the settings file is under way on its own thread (camera_setting_soon)


def camera_setting_soon(now):
    """camera_setting() for the capture loop: on a thread of its own. The settings file is beside the recorder, on
    a network share, and asking the share about a file takes seconds at times (see log()): the look every 5 s froze
    the recording, and with it the camera, about three times a minute in the busy matches of 2026-11-13."""
    if now - _cameraSetting[0] < 5.0 or _cameraChecking[0]:
        return
    _cameraChecking[0] = True

    def look():
        try:
            camera_setting(now)
        finally:
            _cameraChecking[0] = False
    threading.Thread(target=look, name="camera-setting", daemon=True).start()


# The operator's key. A person at this PC can take the camera of the games for themselves: one press of CAMERA_KEY
# and the recorder sends those games no camera at all (no director, no war-room or celebration-room shots, no follow
# view, and a camera the person has moved is not "handed over again"); another press and the recorder's camera is
# back. It is the spectator bot's one switch (set_spectator_bot): it stays as it is set, also over a restart. (2026-11-15, the owner: "you should allow the human camera operator to control the
# spectator cam without it being over-rided, maybe map this spectator bot to a specific key?") The key is watched,
# not taken: it still reaches whatever window has the keyboard.
CAMERA_KEY = "F12"                   # settings file key "camera_key": F1..F24, a letter or digit, PAUSE, SCROLL,
                                     # INSERT, HOME, END; "" = no key (F9 for its first hour; the owner: "link it
                                     # to F12")
CAMERA_KEY_MODE = "free"             # settings file key "camera_key_mode": the camera mode the game is given as the
                                     # operator takes over (its own free camera); "" = left as it is
cameraHeld = [False]                 # the operator has the camera
_keyThread = [None]
_KEY_CODES = {"PAUSE": 0x13, "SCROLL": 0x91, "INSERT": 0x2D, "HOME": 0x24, "END": 0x23}


def key_code(name):
    """The Windows virtual-key code of a key named as in CAMERA_KEY, or None."""
    name = str(name or "").strip().upper()
    if name in _KEY_CODES:
        return _KEY_CODES[name]
    if re.fullmatch(r"F([1-9]|1[0-9]|2[0-4])", name):
        return 0x70 + int(name[1:]) - 1
    if len(name) == 1 and (name.isdigit() or "A" <= name <= "Z"):
        return ord(name)
    return None


def set_spectator_bot(on, how=""):
    """The spectator bot - the recorder's camera, all of it - on or off: one switch (2026-11-15, the owner: "there
    doesn't need to be multiple checkboxes for the new spectator bot, it should be on, or off"). Off: the games are
    sent no camera at all and a person at this PC has it (see cameraHeld). It stays as it is set - also over a
    restart (settings file key "spectator_bot") - until it is switched again: the key, the sign in the window, the
    window's menu. `how`: what switched it, for the log."""
    global CAMERA, CAMERA_ROOM, CAMERA_FIXED, CAMERA_WAR_ROOMS, CAMERA_WAR_OWN, CAMERA_BEHIND
    on = bool(on)
    cameraHeld[0] = not on
    if on:
        # (on is all of it: the parts can still be switched off one by one in the settings file, until the next "on")
        CAMERA = "director" if camera_director is not None else "room"
        CAMERA_ROOM = CAMERA_FIXED = CAMERA_WAR_ROOMS = CAMERA_WAR_OWN = CAMERA_BEHIND = True
    save_settings(spectator_bot=on, camera=CAMERA, camera_room=CAMERA_ROOM, camera_fixed=CAMERA_FIXED,
                  camera_war_rooms=CAMERA_WAR_ROOMS, camera_war_own=CAMERA_WAR_OWN, camera_behind=CAMERA_BEHIND)
    key = CAMERA_KEY if key_code(CAMERA_KEY) is not None else ""
    again = f" ({key} switches it on again)" if key else ""
    log(f"Spectator bot {'ON' if on else 'OFF'}" + (f" ({how})" if how else "")
        + (": the recorder's camera follows the action" if on
           else f": the camera is yours - the recorder sends the games no camera{again}"))


def camera_key_pressed():
    """The operator's key (or a click on the window's sign): the spectator bot off if it is on, on if it is off."""
    set_spectator_bot(cameraHeld[0], CAMERA_KEY if key_code(CAMERA_KEY) is not None else "")
    try:
        import winsound
        winsound.Beep(880 if cameraHeld[0] else 440, 120)  # (high: the camera is yours; low: the bot has it)
    except Exception:
        pass


def start_camera_key():
    """Watch CAMERA_KEY on a thread of its own until the recorder stops."""
    code = key_code(CAMERA_KEY)
    if os.name != "nt" or code is None or (_keyThread[0] is not None and _keyThread[0].is_alive()):
        return

    def watch():
        state = ctypes.windll.user32.GetAsyncKeyState
        was = True  # (a key held down as the watch begins is not a press)
        while not stopEvent.is_set():
            down = bool(state(code) & 0x8000)
            if down and not was:
                try:
                    camera_key_pressed()
                except Exception:
                    log_error("camera key")
            was = down
            time.sleep(0.02)
    _keyThread[0] = threading.Thread(target=watch, name="camera-key", daemon=True)
    _keyThread[0].start()
    log(f"Spectator bot is {'OFF' if cameraHeld[0] else 'ON'}; {CAMERA_KEY} switches it off (the camera is then yours) "
        f"and on again")


def follow_view(slot, link, count, now, frame=None):
    """Give the camera to the game's own follow view (a third-person view of a player that the game moves itself),
    and move it on to the next player every FOLLOW_SWITCH seconds. Which player a number is cannot be chosen (it
    is neither the place in /session nor the playerid), so this is only for when any player will do.
    A number may be a player that is not there (see heads_there): when the game's camera (`frame`: where /session
    says it is) is FOLLOW_ASTRAY from every player there is, the view is with nobody and goes on to the next number
    after FOLLOW_SETTLE seconds - at most once round all the numbers, then it waits for FOLLOW_SWITCH again."""
    link.release()
    if 0.0 < now - link.followTick < 0.5:
        link.followSecs += now - link.followTick  # (for the health file: how long the follow view was on)
    link.followTick = now
    astray = False
    if frame is not None and link.mode == "follow" and not link.asking("/camera_mode"):
        cam = (frame.get("player") or {}).get("vr_position")
        heads = heads_there(frame)[0]
        if isinstance(cam, list) and len(cam) == 3 and heads:
            if min(sum((cam[i] - h[i]) ** 2 for i in range(3)) for h in heads) <= FOLLOW_ASTRAY ** 2:
                slot.followAstray = 0
            else:
                astray = now - slot.followAt >= FOLLOW_SETTLE and slot.followAstray < max(1, count)
    if (link.mode != "follow" and not link.asking("/camera_mode")) or now - slot.followAt >= FOLLOW_SWITCH or astray:
        if link.mode != "follow":
            slot.followSince = now
        slot.followAstray = slot.followAstray + 1 if astray else 0
        slot.followNum, slot.followAt = (slot.followNum + 1) % max(1, count), now
        link.ask("/camera_mode", {"mode": "follow", "num": slot.followNum})


def room_camera_tick(slot, t, body, now):
    """Called from capture() every CAMERA_TICK_EVERY frames with the frame just recorded: decides what this game
    shows. Players in the celebration room -> ROOM_SHOTS. With CAMERA "director": everybody in the war rooms -> the
    game's follow view (it is with a player, wherever that player is); in play -> the camera director. A game whose
    camera is ours but has no director (CAMERA "room", or the director failed) gets the follow view in play."""
    try:
        frame = json.loads(body)
    except ValueError:
        return
    place, count = players_place(frame, slot.roomSince is not None)
    if count or slot.roomSince is None:
        slot.matchPlayers = count  # (in the room it stays what it was when the players leave: OBS keeps the scores on)
    if not CAMERA_ROOM:
        # The celebration room shots are switched off: none are begun, and any that are on end now. The players
        # there are then like players in a war room: the director's camera goes with them (the game's follow view).
        if slot.roomSince is not None:
            slot.roomSince = slot.roomGone = None
            slot.roomLeftAt = now
        if place == "room":
            place = "wait"
    if slot.cam is None:
        slot.cam = CameraLink(slot)
    link = slot.cam
    if cameraHeld[0]:
        # The operator has the camera (CAMERA_KEY): nothing is sent to this game - once, the overlay back if it was
        # switched off and the game's own free camera, then hands off.
        if not link.held:
            link.held = True
            link.release()
            if slot.uiHidden and not link.asking("/ui_visibility"):
                link.ask("/ui_visibility", {"enabled": True})
            if CAMERA_KEY_MODE and slot.camTaken:
                link.ask("/camera_mode", {"mode": CAMERA_KEY_MODE})
        return
    if link.held:
        link.held = False
        link.mode = None  # whatever the operator left the game's camera in: ours is asked for again
        slot.camOffSince = None
        if slot.director:
            slot.director.lost()  # its shot is gone: a new one
    if CAMERA == "game":
        # (only reached when the setting was changed while this game's camera was ours: the game's follow view)
        if slot.director:
            slot.director = None
        if slot.uiHidden and now - slot.uiAskAt >= 2.0 and not link.asking("/ui_visibility"):
            slot.uiAskAt = now
            link.ask("/ui_visibility", {"enabled": True})
        slot.roomSince = slot.roomGone = None
        follow_view(slot, link, count, now, frame)
        return

    # Is the game's camera where it was put? (/session carries where it is.) Says so once in the log, and hands
    # the camera over again if the game has taken it somewhere else. The frame is a little older than the camera
    # last sent, so a camera that is flying may be further off than one that stands.
    cam = (frame.get("player") or {}).get("vr_position")
    pose = link.pose
    if link.mode == "api" and pose is not None and link.at is not None and isinstance(cam, list) and len(cam) == 3:
        off = ((cam[0] - link.at[0]) ** 2 + (cam[1] - link.at[1]) ** 2 + (cam[2] - link.at[2]) ** 2) ** 0.5
        if off <= 4.0 + 0.5 * (pose[1][0] ** 2 + pose[1][1] ** 2 + pose[1][2] ** 2) ** 0.5:
            slot.camOffSince = None
            if off < 1.5 and not slot.camSeen:
                slot.camSeen = True
                slot.log(f"Camera confirmed: the game shows it where it was put ({off:.2f} m off; the game draws a "
                         f"frame every {1000 * link.frame:.0f} ms)")
        else:
            slot.camOffSince = slot.camOffSince or now
            if now - slot.camOffSince > CAMERA_OFF_FOR and now - slot.camAskAt > CAMERA_OFF_AGAIN:
                slot.camAskAt = now
                link.handed += 1
                link.mode = None  # the mode is sent again before the next pose
                slot.log(f"The game's camera is {off:.0f} m from where it was put - handing it over again")
    else:
        slot.camOffSince = None

    if (slot.uiHidden and place != "room" and slot.roomSince is None and now - slot.uiAskAt >= 2.0
            and not link.asking("/ui_visibility")):
        slot.uiAskAt = now  # out of the room: the overlay comes back (asked again until the game has done it)
        link.ask("/ui_visibility", {"enabled": True})
    if place == "room":
        slot.roomGone = None
    elif slot.roomSince is not None:
        # Not in the room in this frame. A frame or two like that happen while players leave the match, so it only
        # counts after ROOM_LEFT_AFTER seconds; until then the room shot stays as it is.
        slot.roomGone = slot.roomGone or now
        if now - slot.roomGone < ROOM_LEFT_AFTER:
            return
        # The game went on after the room (players put back in the map, or into another match). The room camera
        # would show an empty room: the game's follow view until the director (if there is one) has something.
        slot.roomSince = slot.roomGone = None
        slot.roomLeftAt = now
        slot.followAt = 0.0
        follow_view(slot, link, count, now, frame)

    if place == "room":
        if slot.roomSince is None:
            if t.frames < ROOM_MIN_PLAY * FRAMERATE:
                return  # joined at the very end, or not this match's end: leave the camera as it is
            if now - slot.roomLeftAt < ROOM_AGAIN_AFTER:
                return  # the room shots just ended: a straggler still in the room doesn't start them again
            slot.roomSince = now
            slot.log("Celebration room - camera on the players and the scoreboard")
            if ROOM_HIDE_UI:
                link.ask("/ui_visibility", {"enabled": False})
            if slot.director:
                slot.director.lost()  # its shot is gone: it starts a new one if play goes on
        shot = max(i for i, s in enumerate(ROOM_SHOTS) if now - slot.roomSince >= s[0])
        _, pos, target, fovy = ROOM_SHOTS[shot]
        still = (0.0, 0.0, 0.0)
        link.show((pos, still, target, still, fovy, ("room", shot), now))
        return

    directing = CAMERA == "director" and camera_director is not None and slot.director is not False
    if not directing and slot.director:
        slot.director = None  # (the setting was changed: a new one if it is changed back)
    if place == "wait" and directing and CAMERA_WAR_ROOMS:
        # Everybody is in the war rooms (before the match, between rounds): the map is empty - be with the players.
        slot.waitSince = slot.waitSince or now
        if now - slot.waitSince >= WAIT_AFTER:
            if slot.director:
                slot.director.lost()
            # A camera of the recorder's own in the war room, standing still and holding its players - where the
            # director knows the room and a place in it; else the game's follow view of one player.
            pose = None
            if CAMERA_WAR_OWN:
                if slot.director is None:
                    slot.director = camera_director.Director(slot.log)
                    slot.log("Camera director on: trailing the player worth watching")
                try:
                    pose = slot.director.war_room(frame, now)
                except Exception:
                    slot.director = False  # (the follow view from here on, in the war rooms and in play)
                    log_error(f"{slot.tag} camera director in the war rooms - switched off for this game")
            if now - slot.warLogAt > 60:
                slot.warLogAt = now
                slot.log("Everybody is in the war rooms - camera with the players there (" +
                         ("the recorder's own, standing still)" if pose is not None else "the game's follow view)"))
            if pose is not None:
                link.show(pose)
            elif (WAR_KEEP > 0 and link.mode == "api" and link.pose is not None and isinstance(link.pose[5], tuple)
                  and link.pose[5][:1] == ("war",) and now - link.pose[6] < WAR_KEEP):
                pass  # no place for a moment: its own camera stays as it is, not the follow view and back
            else:
                follow_view(slot, link, count, now, frame)
        return
    if slot.waitSince is not None:
        # Out of the war rooms: the follow view stays on its player while the round begins. (7C2E5788, 2026-11-12:
        # it was moved on to the next player a second into the round, and 0.3 s later the director had its first
        # view - two cuts in a third of a second.)
        slot.followAt = now
    slot.waitSince = None
    if place != "play":
        return
    if directing:
        if slot.director is None:
            slot.director = camera_director.Director(slot.log)
            slot.log("Camera director on: trailing the player worth watching")
        try:
            slot.director.fixed = CAMERA_FIXED
            slot.director.behind = CAMERA_BEHIND
            slot.director.tick(frame, now)
        except Exception:
            slot.director = False  # from here on the follow view below keeps the picture moving
            slot.followAt = 0.0
            log_error(f"{slot.tag} camera director - switched off for this game")
            return
        if slot.director.pose is not None:
            slot.noPoseSince = None
            if slot.followPlay and now - slot.followSince < FOLLOW_MIN:
                follow_view(slot, link, count, now, frame)  # the follow view it fell back on has only just come on
            else:
                slot.followPlay = False
                link.show(slot.director.pose)
        elif slot.director.follow:
            # Nobody to aim at (a round has just begun, nobody has flown far enough yet): the game's follow view -
            # at once when the camera is in it already or has no place, else only after FOLLOW_AFTER seconds, so
            # that a moment without a view does not flick the picture to another camera and back.
            slot.noPoseSince = slot.noPoseSince or now
            if not slot.camTaken and link.mode is None and not link.asking("/camera_mode"):
                pass  # joined in the middle of play: the game's own camera stays on until there is something to show
            elif link.mode != "api" or link.pose is None or now - slot.noPoseSince >= FOLLOW_AFTER:
                if link.mode == "api" and link.pose is not None:
                    slot.followPlay = True  # fallen back on in the middle of play (not come from the war rooms)
                follow_view(slot, link, count, now, frame)
    elif slot.camTaken:
        follow_view(slot, link, count, now, frame)


# =============================================================================
# The program around it: one spectator game, nothing recorded
# =============================================================================

class Game:
    """One spectator game whose camera is directed: what the camera code keeps about it (in the recorder these are
    fields of a recording slot)."""
    index = 0

    def __init__(self, port):
        self.port = port
        self.tag = f"[game:{port}]"
        self.cam = None               # CameraLink: the thread that sends this game its camera
        self.camTaken = False         # the game has taken a camera request: its camera is ours from then on
        self.uiHidden = False         # the game's overlay is switched off (celebration room)
        self.new_match()

    def new_match(self):
        """Start afresh for another match. The sender and what it knows of the game's camera are kept: the game is
        the same."""
        self.camOff = self.camSeen = False
        self.camOffSince = None
        self.camAskAt = 0.0
        self.director = None
        self.roomSince = self.roomGone = self.waitSince = self.noPoseSince = None
        self.roomLeftAt = self.warLogAt = self.followAt = self.uiAskAt = self.followSince = 0.0
        self.followNum, self.followAstray = -1, 0
        self.followPlay = False
        self.matchPlayers = 0

    def log(self, msg):
        log(f"{self.tag} {msg}")


class Track:
    """The match being watched: how many frames of it have been read (the celebration room is only looked for
    after ROOM_MIN_PLAY seconds of them: a match's waiting area must not be taken for it)."""
    frames = 0


SESSION_ID = re.compile(rb'"sessionid"\s*:\s*"([^"]*)"')


def run_live(port):
    """Read the game's /session 30 times a second and direct its camera until Ctrl+C."""
    game, track = Game(port), Track()
    conn = None
    session = None
    waiting = None
    nextFrame = time.time()
    said = 0.0
    log(f"Spectator camera for the game on port {port} - Ctrl+C to stop. Camera: {CAMERA}"
        + ("" if CAMERA == "game" else f" (celebration room {'on' if CAMERA_ROOM else 'off'}"
           + (f", behind the player {'on' if CAMERA_BEHIND else 'off'}, fixed cameras {'on' if CAMERA_FIXED else 'off'}, "
              f"war rooms {'off' if not CAMERA_WAR_ROOMS else 'its own camera' if CAMERA_WAR_OWN else 'the follow view'})"
              if CAMERA == "director" else ")")))
    try:
        while not stopEvent.is_set():
            now = time.time()
            body = None
            try:
                if conn is None:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                conn.request("GET", "/session")
                reply = conn.getresponse()
                data = reply.read()
                if reply.status == 200:
                    body = data
            except (OSError, http.client.HTTPException):
                if conn is not None:
                    conn.close()
                conn = None
            found = SESSION_ID.search(body) if body else None
            if found is None:
                # no game, or the game is not in a match (the lobby answers /session with an error)
                if waiting is None or now - said > 60:
                    said = now
                    log("Waiting for the game to be in a match" if waiting is None else "... still waiting for a match")
                waiting = waiting or now
                if game.cam is not None:
                    game.cam.release()
                time.sleep(1.0)
                nextFrame = time.time()
                continue
            if waiting is not None or found.group(1) != session:
                waiting, session = None, found.group(1)
                track.frames = 0
                game.new_match()
                log(f"In match {session.decode(errors='replace')[:8]}")
            track.frames += 1
            camera_setting(now)
            if (CAMERA != "game" or game.camTaken) and not game.camOff:
                try:
                    room_camera_tick(game, track, body, now)
                except Exception:  # (the recorder does the same: a camera fault must never cost it a recording)
                    game.camOff = True
                    log_error("the camera - left alone for the rest of this match")
                    if game.cam is not None and game.camTaken:
                        game.cam.release()
                        game.cam.ask("/camera_mode", {"mode": "follow", "num": 0})
            if track.frames % (FRAMERATE * 60) == 0 and game.director:
                c = game.director.counts
                game.log(f"so far: {c['subjects']} trail views, {c['static']} fixed-camera views, {c['cameras']} cuts")
            nextFrame += 1 / FRAMERATE
            delay = nextFrame - time.time()
            if delay > 0:
                time.sleep(delay)
            elif delay < -1:
                nextFrame = time.time()  # fell far behind (the game stalled): no burst to catch up
    except KeyboardInterrupt:
        pass
    finally:
        # The game never takes its camera back by itself: leave it in the game's own follow view, not standing still.
        link = game.cam
        if link is not None and game.camTaken:
            log("Stopping - leaving the game in its own follow view")
            link.release()
            link.ask("/camera_mode", {"mode": "follow", "num": 0})
            if game.uiHidden:
                link.ask("/ui_visibility", {"enabled": True})
            deadline = time.time() + 2.0
            while (link.requests or link.asked is not None) and time.time() < deadline:
                time.sleep(0.05)
        stopEvent.set()
        if link is not None and link.thread is not None:
            link.thread.join(1.0)  # (it closes its connections to the game; left to the end of the program they are dropped)
        if conn is not None:
            conn.close()


def run_replay(path):
    """No game: run the director over a saved replay and list what it would show."""
    if camera_director is None:
        log("camera_director.py could not be loaded")
        return
    with zipfile.ZipFile(path) as z:
        lines = z.read([n for n in z.namelist() if n.endswith(".echoreplay")][0]).split(b"\n")
    director = camera_director.Director()
    director.fixed, director.behind = CAMERA_FIXED, CAMERA_BEHIND
    names, t0, shown, since, playing = {}, None, None, None, False
    for line in lines:
        if b"\t" not in line:
            continue
        stamp, body = line.split(b"\t")[:2]
        try:
            frame = json.loads(body)
            now = datetime.strptime(stamp.decode()[:26], "%Y-%m-%d %H:%M:%S.%f").timestamp()
        except ValueError:
            continue
        t0 = t0 or now
        place, _ = players_place(frame)
        for p in camera_director.players_of(frame):
            names[p.uid] = p.name
        if place != "play":
            if playing:
                director.lost()
                print(f"  {now - t0:7.1f}s  players {'in the celebration room' if place == 'room' else 'in the war rooms'}")
            playing, shown = False, None
            continue
        playing = True
        director.tick(frame, now)
        view = director.view
        if view != shown:
            shown, since = view, now
            if view is None:
                what = "nothing to show yet (the game's follow view)"
            elif view[0] == "trail":
                what = f"trail view of {names.get(view[1], view[1])}"
            else:
                what = f"fixed camera {view[1]} at {tuple(round(x, 1) for x in director.statics[view[1]][:3])}"
            print(f"  {now - t0:7.1f}s  {what}")
    c = director.counts
    print(f"{c['subjects']} views of a player ({c['turned']} had by turning, without a cut), {c['static']} fixed-camera views "
          f"({c['crowd']} for a crowd), {c['cameras']} cuts" + (f"; behind its player {100 * c['behind'] / c['on a player']:.0f}% of "
                                                                  f"the time on a player" if c.get("on a player") else ""))


def main():
    global CAMERA, CAMERA_ROOM, CAMERA_FIXED, CAMERA_WAR_ROOMS, CAMERA_WAR_OWN, CAMERA_BEHIND
    parser = argparse.ArgumentParser(description="Directs the camera of an Echo VR spectator game in Echo Combat matches.")
    parser.add_argument("--port", type=int, default=6721, help="the game's API port (-httpport; default 6721)")
    parser.add_argument("--camera", choices=("director", "room", "game"), default=None,
                        help="director: all of it (default). room: only the celebration room shots. game: nothing")
    parser.add_argument("--no-room", action="store_true", help="no celebration room shots")
    parser.add_argument("--no-behind", action="store_true",
                        help="keep the camera on the player's own path instead of behind the player")
    parser.add_argument("--no-fixed", action="store_true", help="never use the game's fixed cameras")
    parser.add_argument("--no-war-rooms", action="store_true", help="stay in the map while everybody is in the war rooms")
    parser.add_argument("--no-war-own", action="store_true",
                        help="in the war rooms the game's follow view of one player, not a steady camera of its own")
    parser.add_argument("--replay", metavar="FILE", help="no game: run over a saved .echoreplay and list the views")
    args = parser.parse_args()
    try:  # the settings file, if there is one (the same keys as the recorder's)
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            settings = json.load(f)
        if settings.get("camera") in ("director", "room", "game"):
            CAMERA = settings["camera"]
        for key, name in CAMERA_PARTS:
            if isinstance(settings.get(key), bool):
                globals()[name] = settings[key]
        # (what the command line says below stands until that file is changed: it is read again every 5 s)
        _cameraSetting[1] = os.path.getmtime(SETTINGS_FILE)
    except (OSError, ValueError, AttributeError):
        pass
    if args.camera:
        CAMERA = args.camera
    CAMERA_ROOM, CAMERA_FIXED = CAMERA_ROOM and not args.no_room, CAMERA_FIXED and not args.no_fixed
    CAMERA_WAR_ROOMS = CAMERA_WAR_ROOMS and not args.no_war_rooms
    CAMERA_WAR_OWN, CAMERA_BEHIND = CAMERA_WAR_OWN and not args.no_war_own, CAMERA_BEHIND and not args.no_behind
    if args.replay:
        run_replay(args.replay)
    else:
        run_live(args.port)


if __name__ == "__main__":
    main()
