"""A stand-in for an Echo VR game's API, for the bot's tests: no game, no saved matches needed.

    GET  /session            the frame of the moment (a made-up Echo Combat match, or frames of a saved replay)
    POST /camera_mode, /camera_transform, /ui_visibility      noted and answered 200

It answers at once (the timing of a real game's frames is what the recorder's live_test.py is about, which
tools/update_camera.py runs). Once it has been given a camera it reports that camera in player.vr_position, as the game does.

The made-up match: three players a team. "wait": everybody 250 m outside the map (the war rooms). "play": they fly
circles in the middle of the map, the teams facing each other. "room": everybody in the celebration room.
"""
import http.server
import json
import math
import threading
import time
import zipfile
from datetime import datetime

SESSION = "0F0F0F0F-1111-2222-3333-444455556666"
CLIENT = "TheSpectator"


def _player(team, i, pos, vel, face):
    left = (face[2], 0.0, -face[0])
    part = {"position": list(pos), "forward": list(face), "left": list(left), "up": [0.0, 1.0, 0.0]}
    hand = {"pos": [pos[0] + 0.3, pos[1] - 0.3, pos[2]], "forward": list(face), "left": list(left), "up": [0.0, 1.0, 0.0]}
    return {"name": f"{'Blue' if team == 0 else 'Orange'}{i}", "playerid": team * 5 + i, "userid": 1000 + team * 100 + i,
            "number": i, "level": 1, "ping": 30, "packetlossratio": 0.0, "Arm": "Right", "Weapon": "assault",
            "Ordnance": "det", "TacMod": "heal", "is_emote_playing": False,
            "head": part, "body": part, "lhand": hand, "rhand": hand, "velocity": list(vel),
            "stats": {"damage": 0.0, "deaths": 0, "kills": 0}}


def made_up_frame(t, phase="play", mapname="mpl_combat_combustion", client=CLIENT, client_plays=False):
    """One /session frame of the made-up match, `t` seconds into it."""
    teams = []
    for team in (0, 1):
        side = -1.0 if team == 0 else 1.0
        players = []
        for i in range(3):
            if phase == "wait":      # the war rooms: far outside the map, standing about
                pos = (side * 250.0 + i * 1.5, 2.0, 10.0 + 0.2 * math.sin(t + i))
                vel = (0.0, 0.0, 0.0)
                face = (-side, 0.0, 0.0)
            elif phase == "room":    # the celebration room (the same place on every map)
                pos = (182.0 + team * 6 + i * 1.2, -12.0, 30.0 + i)
                vel = (0.0, 0.0, 0.0)
                face = (0.0, 0.0, 1.0)
            else:                    # play: circles of 6 m, 4 m/s, the two teams 16 m apart
                w = 4.0 / 6.0
                a = w * t + i * 2.1
                cx, cz = side * 8.0, (i - 1) * 7.0
                pos = (cx + 6.0 * math.cos(a), 1.0 + 0.5 * math.sin(a * 0.7), cz + 6.0 * math.sin(a))
                vel = (-4.0 * math.sin(a), 0.0, 4.0 * math.cos(a))
                face = (-side, 0.0, 0.0)
            players.append(_player(team, i, pos, vel, face))
        teams.append({"team": "BLUE TEAM" if team == 0 else "ORANGE TEAM", "players": players, "stats": {}})
    spectators = []
    if client_plays:
        teams[0]["players"][0]["name"] = client
    else:
        spectators.append({"name": client, "playerid": 30, "userid": 9999})
    teams.append({"team": "SPECTATORS", "players": spectators, "stats": {}})
    return {"sessionid": SESSION, "sessionip": "127.0.0.1", "match_type": "Echo_Combat" if "combat" in mapname else "Echo_Arena",
            "map_name": mapname, "client_name": client, "private_match": False, "tournament_match": False,
            "game_status": "playing", "blue_round_score": 0, "orange_round_score": 0, "total_round_count": 0,
            "contested": False, "err_code": 0, "teams": teams,
            "player": {"vr_position": [0.0, 0.0, 0.0], "vr_forward": [0.0, 0.0, 1.0], "vr_left": [1.0, 0.0, 0.0],
                       "vr_up": [0.0, 1.0, 0.0]},
            "payload": None, "last_kill": None}


def load_replay(path):
    """(seconds from the first frame, frame bodies) of a saved .echoreplay"""
    with zipfile.ZipFile(path) as z:
        lines = z.read([n for n in z.namelist() if n.endswith(".echoreplay")][0]).split(b"\n")
    times, bodies = [], []
    for line in lines:
        if b"\t" not in line:
            continue
        stamp, body = line.split(b"\t")[:2]  # (newer replays have a third field after the frame)
        try:
            at = datetime.strptime(stamp.decode()[:26], "%Y-%m-%d %H:%M:%S.%f").timestamp()
        except ValueError:
            continue
        times.append(at)
        bodies.append(body)
    return [t - times[0] for t in times], bodies


class FakeGame:
    def __init__(self, port):
        self.port = port
        self.lock = threading.Lock()
        self.mode = "lobby"             # "lobby": /session answers with an error; "match": frames
        self.phase = "play"
        self.mapname = "mpl_combat_combustion"
        self.client_plays = False
        self.replay = None              # (times, bodies) to play instead of the made-up match
        self.replay_from = 0.0
        self.t0 = time.time()
        self.posts = []                 # (time, path, payload)
        self.gets = 0
        self.camera = None              # the last /camera_transform position
        self.server = None

    # ---- what a test sets ----
    def set(self, **kw):
        with self.lock:
            for key, value in kw.items():
                setattr(self, key, value)
            if "mode" in kw or "phase" in kw or "replay_from" in kw:
                self.t0 = time.time()

    def since(self, t):
        with self.lock:
            return [p for p in self.posts if p[0] >= t]

    # ---- the API ----
    def session(self):
        with self.lock:
            self.gets += 1
            if self.mode != "match":
                return 404, json.dumps({"err_code": -6, "err_description": "Endpoint is restricted in this match type"}).encode()
            t = time.time() - self.t0
            if self.replay is not None:
                times, bodies = self.replay
                want = self.replay_from + t
                lo, hi = 0, len(times) - 1
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    if times[mid] <= want:
                        lo = mid
                    else:
                        hi = mid - 1
                frame = json.loads(bodies[lo])
            else:
                frame = made_up_frame(t, self.phase, self.mapname, CLIENT, self.client_plays)
            if self.camera is not None:
                frame.setdefault("player", {})["vr_position"] = list(self.camera)
            return 200, json.dumps(frame).encode()

    def post(self, path, payload):
        with self.lock:
            self.posts.append((time.time(), path, payload))
            if path == "/camera_transform" and all(k in payload for k in ("px", "py", "pz")):
                self.camera = (payload["px"], payload["py"], payload["pz"])
        return 200, b'{"err_code": 0, "err_description": ""}'

    def start(self):
        game = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def answer(self, status, body):
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/session":
                    self.answer(*game.session())
                else:
                    self.answer(501, b"{}")

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                try:
                    payload = json.loads(raw) if raw else {}
                except ValueError:
                    payload = {"_raw": raw.decode(errors="replace")}
                self.answer(*game.post(self.path, payload))

        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, client_address):
                pass   # (a client that went away in the middle of a request)

        self.server = Server(("127.0.0.1", self.port), Handler)
        threading.Thread(target=self.server.serve_forever, name="fake-game", daemon=True).start()
        return self

    def stop(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


if __name__ == "__main__":   # run it by hand:  python fake_game.py [port] [replay]   then point the bot at it
    import sys
    g = FakeGame(int(sys.argv[1]) if len(sys.argv) > 1 else 6795).start()
    if len(sys.argv) > 2:
        g.replay = load_replay(sys.argv[2])
    g.set(mode="match", phase="play")
    print(f"stand-in game on port {g.port}: in a made-up Echo Combat match. Ctrl+C to stop.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        g.stop()
