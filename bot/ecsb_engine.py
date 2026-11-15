"""The engine: watches one Echo VR game's API and directs its camera whenever that game is a spectator in an Echo
Combat match. No window; the app (or the nEVR mod) starts it and reads what it says.

    EchoCombatSpectatorBot.exe --engine [--port 6721] [--game-pid N] [--settings FILE] [--owner app|autostart|nevr]

The camera itself is spectator_camera.py / camera_director.py in the folder camera (generated from the ECRanked
recorder's camera, not changed here). This file is the program around it, for people who run nothing else:

  * it waits - for a game to answer on the port, then for that game to be in a match - without sending anything;
  * it only takes the camera in an Echo Combat match that this game is spectating. In any other match, or when
    the person at this PC is playing in the match, it sends nothing;
  * it says what it is doing in <data>\\status-<port>.json (once a second) and <data>\\logs\\engine-<port>.log;
  * it stops when asked (the app sets a named event), when the game it was started for has gone (--game-pid), or
    on Ctrl+C, and hands the camera back to the game's own follow view first;
  * one engine a port: a second one for the same port leaves at once (exit code 3).
"""
import http.client
import json
import os
import re
import sys
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if not getattr(sys, "frozen", False):
    CAMERA = os.path.join(os.path.dirname(HERE), "camera")   # spectator_camera.py and the map data
    for folder in (HERE, CAMERA):
        if folder not in sys.path:
            sys.path.insert(0, folder)

import ecsb_common as C  # noqa: E402

SESSION_ID = re.compile(rb'"sessionid"\s*:\s*"([^"]*)"')
LOG_MAX = 1_000_000          # bytes of log kept (the file before that is kept once as .1)
JUDGE_EVERY = 5.0            # seconds between looks at what kind of match this is
IDLE_NO_GAME = 3.0           # seconds between tries while nothing answers on the port
IDLE_NO_MATCH = 1.0          # ... while the game is not in a match


def judge(frame):
    """(may the camera be taken, state when not, map name) for a /session frame.
    Only an Echo Combat match that this game is watching: never a match the person at this PC is playing in."""
    mapname = frame.get("map_name") or ""
    if not isinstance(mapname, str) or not mapname.startswith("mpl_combat"):
        return False, "not_combat", mapname
    client = frame.get("client_name")
    if client:
        for team in (frame.get("teams") or [])[:2]:
            for p in team.get("players") or []:
                if p.get("name") == client:
                    return False, "playing", mapname
    return True, None, mapname


class Engine:
    def __init__(self, port=C.DEFAULT_PORT, settings_file=None, game_pid=None, owner="app"):
        self.port = int(port)
        self.settingsFile = settings_file or C.settings_path()
        self.gamePid = int(game_pid) if game_pid else None
        self.owner = owner
        self.state, self.detail, self.session, self.mapname = "starting", "", "", ""
        self.started = time.time()
        self.statusAt = 0.0
        self.logFile = None
        self.logLock = threading.Lock()
        self.stop = None        # the named event the app sets
        self.sc = None          # the camera program (spectator_camera), loaded in run()

    # ---- what it says ----------------------------------------------------------------------------------------

    def log(self, msg):
        line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
        with self.logLock:
            if self.logFile is not None:
                try:
                    self.logFile.write(line + "\n")
                    self.logFile.flush()
                    if self.logFile.tell() > LOG_MAX:   # an engine that runs for weeks: the log starts afresh
                        self.logFile.close()
                        self.logFile = None
                        self.open_log()
                except OSError:
                    pass
        if sys.stdout is not None:   # (a windowed exe has none)
            try:
                print(line, flush=True)
            except (OSError, ValueError):
                pass

    def open_log(self):
        path = C.log_path(self.port)
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if os.path.exists(path) and os.path.getsize(path) > LOG_MAX:
                os.replace(path, path + ".1")
            self.logFile = open(path, "a", encoding="utf-8")
        except OSError:
            self.logFile = None

    def set_state(self, state, detail=""):
        if state != self.state:
            self.log(C.STATES.get(state, state) + (f" ({detail})" if detail else ""))
        changed = (state, detail) != (self.state, self.detail)
        self.state, self.detail = state, detail
        if changed:
            self.write_status(force=True)

    def write_status(self, force=False):
        now = time.time()
        if not force and now - self.statusAt < 1.0:
            return
        self.statusAt = now
        try:
            C.write_atomic(C.status_path(self.port), json.dumps({
                "pid": os.getpid(), "port": self.port, "state": self.state, "detail": self.detail,
                "session": self.session, "map": self.mapname, "owner": self.owner, "game_pid": self.gamePid,
                "version": C.VERSION, "started": self.started, "updated": now}))
        except OSError:
            pass   # (a status that cannot be written must not stop the camera)

    def view(self, game):
        """In a few words, what the camera is on."""
        if game.roomSince is not None:
            return "celebration room and scoreboard"
        link = game.cam
        director = game.director
        if game.waitSince is not None:
            return "war rooms" + ("" if link is None or link.mode == "api" else " (the game's follow view)")
        shown = getattr(director, "view", None) if director else None
        if shown and (link is None or link.pose is not None):
            return "a player" if shown[0] == "trail" else "a fixed camera on a group fight"
        if link is not None and link.mode == "follow":
            return "the game's follow view"
        return ""

    # ---- the loop --------------------------------------------------------------------------------------------

    def should_stop(self):
        if self.sc.stopEvent.is_set() or (self.stop is not None and self.stop.is_set()):
            return True
        if self.gamePid and not C.pid_alive(self.gamePid):
            self.log("The game this engine was started for has closed")
            return True
        return False

    def pick_settings(self):
        """Which settings file counts. For the app: its own. For the nEVR mod: the mod's file in the plugins folder
        the game loaded it from - or, when the Echo VR launcher manages the mods, the launcher's copy of that
        file if it is newer: its settings sheet writes there, and only copies it over before the next start."""
        best = self.settingsFile
        if self.owner == "nevr":
            try:
                import glob
                import ecsb_install
                name = os.path.basename(self.settingsFile)
                newest = os.path.getmtime(best) if os.path.exists(best) else 0.0
                for path in glob.glob(os.path.join(ecsb_install.launcher_dir(), "nevr", "*", "plugins", name)):
                    if os.path.getmtime(path) > newest:
                        best, newest = path, os.path.getmtime(path)
            except OSError:
                pass
        if best != self.sc.SETTINGS_FILE:
            self.sc.SETTINGS_FILE = best
            self.sc._cameraSetting[0], self.sc._cameraSetting[1] = 0.0, None
            self.log(f"Settings: {best}")

    def let_go(self, game):
        """The camera is not ours in this match (any more): stop sending, and if the game had taken a camera from
        us give it its own follow view back - it never takes its camera back by itself."""
        link = game.cam
        if link is None:
            return
        link.release()
        if game.camTaken and link.mode != "follow" and not link.asking("/camera_mode"):
            link.ask("/camera_mode", {"mode": "follow", "num": 0})
        if game.uiHidden and not link.asking("/ui_visibility"):
            link.ask("/ui_visibility", {"enabled": True})
            game.uiHidden = False

    def run(self):
        mutex = C.Mutex(C.engine_mutex_name(self.port))
        if not mutex.first:
            if sys.stderr is not None:
                print(f"Another engine is already watching port {self.port}", file=sys.stderr)
            return 3
        self.open_log()
        self.stop = C.StopEvent(self.port)
        self.log(f"{C.APP_NAME} {C.VERSION} - engine for the game on port {self.port}"
                 + (f", game process {self.gamePid}" if self.gamePid else "") + f" (started by: {self.owner})")
        try:
            import spectator_camera as sc
        except Exception:
            self.log("ERROR: the camera code could not be loaded:\n" + traceback.format_exc().rstrip())
            self.set_state("stopped", "the camera code could not be loaded")
            return 2
        self.sc = sc
        sc.log = self.log                       # everything the camera code says goes to our log
        sc.SETTINGS_FILE = None                 # ... and its settings are ours (read again every 5 s)
        self.pick_settings()
        sc.camera_setting(time.time())
        if sc.camera_director is None:
            self.log("WARNING: camera_director could not be loaded - only the celebration room and war rooms work")
        self.log(f"Camera: {sc.CAMERA}")

        game, track = sc.Game(self.port), sc.Track()
        conn = None
        session = None
        allowed, judgedAt, pickedAt = False, 0.0, time.time()
        nextFrame = time.time()
        self.set_state("no_game", f"nothing answers on port {self.port}")
        try:
            while not self.should_stop():
                now = time.time()
                body, answered = None, False
                try:
                    if conn is None:
                        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
                    conn.request("GET", "/session")
                    reply = conn.getresponse()
                    data = reply.read()
                    answered = True
                    if reply.status == 200:
                        body = data
                except (OSError, http.client.HTTPException):
                    if conn is not None:
                        conn.close()
                    conn = None
                found = SESSION_ID.search(body) if body else None
                if found is None:
                    # no game, or the game is not in a match (the lobby answers /session with an error)
                    if session is not None:
                        self.log("The match is over (the game is no longer in it)")
                    session = None
                    self.session = self.mapname = ""
                    if game.cam is not None:
                        game.cam.release()
                    if answered:
                        self.set_state("no_match")
                    else:
                        self.set_state("no_game", f"nothing answers on port {self.port}")
                    self.write_status()
                    self.sleep(IDLE_NO_MATCH if answered else IDLE_NO_GAME)
                    nextFrame = time.time()
                    continue
                if found.group(1) != session:
                    session = found.group(1)
                    self.session = session.decode(errors="replace")
                    track.frames = 0
                    game.new_match()
                    judgedAt = 0.0
                    self.log(f"In match {self.session[:8]}")
                track.frames += 1
                if now - judgedAt >= JUDGE_EVERY:
                    judgedAt = now
                    try:
                        allowed, why, self.mapname = judge(json.loads(body))
                    except ValueError:
                        allowed, why = False, "no_match"
                    if not allowed:
                        self.let_go(game)
                        self.set_state(why)
                if allowed:
                    if now - pickedAt >= 5.0:
                        pickedAt = now
                        self.pick_settings()
                    sc.camera_setting(now)
                    if game.camOff:
                        self.set_state("fault")
                    elif sc.CAMERA != "game" or game.camTaken:
                        try:
                            sc.room_camera_tick(game, track, body, now)
                        except Exception:  # (as the recorder does: a camera fault must never take the program down)
                            game.camOff = True
                            self.log("ERROR in the camera - left to the game for the rest of this match:\n"
                                     + traceback.format_exc().rstrip())
                            if game.cam is not None and game.camTaken:
                                game.cam.release()
                                game.cam.ask("/camera_mode", {"mode": "follow", "num": 0})
                        if sc.CAMERA == "game":
                            self.set_state("off")
                        elif not game.camOff:
                            self.set_state("directing", self.view(game))
                    else:
                        self.set_state("off")
                    if track.frames % (sc.FRAMERATE * 60) == 0 and game.director:
                        c = game.director.counts
                        self.log(f"so far: {c['subjects']} views of a player, {c['static']} fixed-camera views, "
                                 f"{c['cameras']} cuts")
                self.write_status()
                nextFrame += 1 / sc.FRAMERATE
                delay = nextFrame - time.time()
                if delay > 0:
                    time.sleep(delay)
                elif delay < -1:
                    nextFrame = time.time()  # fell far behind (the game stalled): no burst to catch up
        except KeyboardInterrupt:
            pass
        finally:
            # The game never takes its camera back by itself: leave it in its own follow view, not standing still.
            link = game.cam
            if link is not None and game.camTaken:
                self.log("Stopping - leaving the game in its own follow view")
                link.release()
                link.ask("/camera_mode", {"mode": "follow", "num": 0})
                if game.uiHidden:
                    link.ask("/ui_visibility", {"enabled": True})
                deadline = time.time() + 2.0
                while (link.requests or link.asked is not None) and time.time() < deadline:
                    time.sleep(0.05)
            else:
                self.log("Stopping")
            sc.stopEvent.set()
            if link is not None and link.thread is not None:
                link.thread.join(1.0)
            if conn is not None:
                conn.close()
            self.state, self.detail = "stopped", ""
            self.write_status(force=True)
            mutex.close()
        return 0

    def sleep(self, seconds):
        """Sleep, but notice a request to stop within a fifth of a second."""
        end = time.time() + seconds
        while time.time() < end:
            if self.stop is not None and self.stop.is_set():
                return
            time.sleep(min(0.2, max(0.0, end - time.time())))


def main(argv):
    import argparse
    parser = argparse.ArgumentParser(prog=C.EXE_NAME + " --engine", description="Directs the camera of an Echo VR "
                                     "spectator game in Echo Combat matches. No window.")
    parser.add_argument("--port", type=int, default=None, help="the game's API port (-httpport; default: the "
                        "settings file's, 6721)")
    parser.add_argument("--game-pid", type=int, default=None, help="stop when this process has gone")
    parser.add_argument("--settings", default=None, help="the settings file to read (default: the app's)")
    parser.add_argument("--owner", default="app", help="who started it (shown in the status)")
    args = parser.parse_args(argv)
    settingsFile = args.settings or C.settings_path()
    port = args.port or C.load_settings(settingsFile)["port"]
    return Engine(port, settingsFile, args.game_pid, args.owner).run()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
