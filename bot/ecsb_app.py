"""The window: what the camera engine is doing, the camera's options, and the things this PC needs for it.
When the program is not installed yet (it was just downloaded) the window is the installer: one button.

The window only shows and sets things. The camera runs in the engine (ecsb_engine.py), a process of its own that
this window starts when none is running - so the camera goes on when the window is closed, if "Start with Windows"
is on, and a fault in the window cannot disturb it.
"""
import ctypes
import json
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.request
from tkinter import filedialog, messagebox, ttk

import ecsb_common as C
import ecsb_install as I

MATCHES_URL = "https://g.echovrce.com/status/matches"   # the community service's public list of matches
MAPS = {"mpl_combat_combustion": "Combustion", "mpl_combat_dyson": "Dyson", "mpl_combat_fission": "Fission",
        "mpl_combat_gauss": "Surge"}
DOT = {"directing": "#1f9d45", "no_game": "#c28a00", "no_match": "#c28a00", "starting": "#c28a00",
       "not_combat": "#5b7a99", "playing": "#5b7a99", "off": "#5b7a99", "fault": "#c62828", "stopped": "#8a8a8a"}
CAMERA_BOXES = (   # (settings key, label, indent, the keys that must be on for it to matter)
    ("camera_behind", "Stay behind the player it follows", 1, ()),
    ("camera_fixed", "Use the game's fixed cameras when a group is fighting in one place", 1, ()),
    ("camera_war_rooms", "Go to the war rooms before a match and between rounds", 1, ()),
    ("camera_war_own", "A steady camera of its own there (off: the game's follow view)", 2, ("camera_war_rooms",)),
)
NO_WINDOW = 0x08000000


def resource(name):
    return os.path.join(getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__)), name)


def find_match():
    """The public Echo Combat match with the most players that is on right now: (lobby id, players, level), or
    None when there is none. Raises OSError / ValueError when the list cannot be had."""
    request = urllib.request.Request(MATCHES_URL, headers={"User-Agent": f"{C.APP_ID}/{C.VERSION}"})
    with urllib.request.urlopen(request, timeout=10) as reply:
        listed = json.load(reply)
    best = None
    for label in (listed.get("labels") or []) if isinstance(listed, dict) else []:
        if label.get("lobby_type") != "public" or label.get("mode") != "echo_combat":
            continue
        if label.get("game_status") == "post_match" or not label.get("player_count"):
            continue
        sid = (label.get("id") or "").split(".")[0].upper()   # "<uuid>.<node>"
        if len(sid) == 36 and (best is None or label["player_count"] > best[1]):
            best = (sid, int(label["player_count"]), label.get("level") or "")
    return best


class App:
    def __init__(self, root, install_page=False):
        self.root = root
        self.tasks = queue.Queue()
        self.settings = C.load_settings()
        self.port = self.settings["port"]
        self.engineWanted = True       # this window keeps an engine running (until "Stop the camera")
        self.engineStartedAt = 0.0
        self.busy = False              # an install / uninstall of ours is under way: its "close" signal is not for us
        self.noGameSince = None
        self.logShown = None
        self.quit = C.kernel32.CreateEventW(None, True, False, I.APP_QUIT_EVENT)
        if self.quit:
            C.kernel32.ResetEvent(self.quit)
        root.title(C.APP_NAME)
        try:
            root.iconbitmap(default=resource("icon.ico"))
        except tk.TclError:
            pass
        self.fonts()
        self.frame = ttk.Frame(root, padding=14)
        self.frame.pack(fill="both", expand=True)
        if install_page:
            self.build_install()
        else:
            self.build_main()
        if os.environ.get("ECSB_WINDOW_HIDDEN") == "1":   # the tests: drawn as usual, but see-through (not on a stream)
            root.attributes("-alpha", 0.0)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.pump)

    # ---- plumbing ------------------------------------------------------------------------------------------------

    def fonts(self):
        from tkinter import font
        base = font.nametofont("TkDefaultFont")
        size = base.actual("size")
        self.fTitle = font.Font(family=base.actual("family"), size=size + 6, weight="bold")
        self.fState = font.Font(family=base.actual("family"), size=size + 2, weight="bold")
        self.fSmall = font.Font(family=base.actual("family"), size=max(7, size - 1))
        style = ttk.Style()
        style.configure("Big.TButton", font=self.fState, padding=(18, 8))
        style.configure("Hint.TLabel", foreground="#666666", font=self.fSmall)
        style.configure("Head.TLabelframe.Label", font=font.Font(family=base.actual("family"), size=size, weight="bold"))

    def later(self, fn):
        """Have `fn` run on the window's own thread (from any thread)."""
        self.tasks.put(fn)

    def pump(self):
        try:
            while True:
                self.tasks.get_nowait()()
        except queue.Empty:
            pass
        if self.quit and not self.busy and C.kernel32.WaitForSingleObject(self.quit, 0) == C.WAIT_OBJECT_0:
            self.root.destroy()   # an installer or uninstaller asked every window of the program to close
            return
        self.root.after(100, self.pump)

    def in_thread(self, work, done):
        def run():
            try:
                result = (work(), None)
            except Exception as e:  # noqa: BLE001 (whatever it was goes to the window, not into the void)
                result = (None, e)
            self.later(lambda: done(*result))
        threading.Thread(target=run, daemon=True).start()

    def close(self):
        if not self.busy:
            status = C.read_status(self.port)
            ours = status and status.get("alive") and status.get("owner") == "app"
            if ours and not I.autostart_enabled():
                C.stop_engine(self.port, wait=4.0)   # (with "Start with Windows" on, the camera goes on without us)
        self.root.destroy()

    # ---- the installer page ----------------------------------------------------------------------------------------

    def build_install(self):
        f = self.frame
        self.root.geometry("640x620")
        self.root.minsize(560, 560)
        ttk.Label(f, text=C.APP_NAME, font=self.fTitle).pack(anchor="w")
        ttk.Label(f, text=f"Version {C.VERSION}", style="Hint.TLabel").pack(anchor="w")
        ttk.Label(f, wraplength=590, justify="left", text=(
            "Directs the camera of an Echo VR spectator game in Echo Combat matches: it follows the action from "
            "behind the players, goes to the war rooms between rounds and shows the scoreboard at the end. "
            "It only takes the camera when Echo VR is a spectator in an Echo Combat match.")).pack(anchor="w", pady=(8, 10))

        found = ttk.LabelFrame(f, text="On this PC", style="Head.TLabelframe", padding=10)
        found.pack(fill="x")
        games = I.find_games()
        nevr = I.nevr_info()
        api = I.api_access()
        lines = [("Echo VR: " + games[0]["dir"] + f"  (found through {games[0]['found']})") if games
                 else "Echo VR: not found (the bot still works once a game is running)"]
        lines.append("API access in the game's settings: " + {True: "on", False: "off - installing switches it on",
                                                            None: "no settings file yet (start Echo VR once after installing)"}[api])
        if nevr:
            lines.append(f"nEVR runtime {nevr.get('release') or ''}".rstrip()
                         + (" (managed by the Echo VR launcher)" if nevr.get("owner") == "launcher" else ""))
        for line in lines:
            ttk.Label(found, text=line, wraplength=570, justify="left").pack(anchor="w")

        todo = ttk.LabelFrame(f, text="Installing", style="Head.TLabelframe", padding=10)
        todo.pack(fill="x", pady=(10, 0))
        version = I.installed_version()
        for line in (f"The program goes to {C.install_dir()} (this Windows user only, no administrator rights).",
                     "A Start menu shortcut and an entry in Windows' list of installed apps (with its uninstaller).",
                     "API access is switched on in the game's settings - the bot sets the camera through it."):
            ttk.Label(todo, text="•  " + line, wraplength=560, justify="left").pack(anchor="w")
        self.vDesktop = tk.BooleanVar(value=True)
        self.vAutostart = tk.BooleanVar(value=True)
        self.vNevr = tk.BooleanVar(value=True)
        ttk.Checkbutton(todo, text="Desktop shortcut", variable=self.vDesktop).pack(anchor="w", pady=(6, 0))
        ttk.Checkbutton(todo, text="Start with Windows - the camera then works by itself whenever you spectate",
                        variable=self.vAutostart).pack(anchor="w")
        if nevr and I.bundled_plugin():
            ttk.Checkbutton(todo, text="Install the nEVR mod too (the camera starts and stops with the game)",
                            variable=self.vNevr).pack(anchor="w")

        row = ttk.Frame(f)
        row.pack(fill="x", pady=12)
        self.bInstall = ttk.Button(row, text="Update" if version else "Install", style="Big.TButton", command=self.do_install)
        self.bInstall.pack(side="left")
        ttk.Button(row, text="Cancel", command=self.root.destroy).pack(side="left", padx=10)
        if version:
            ttk.Label(row, text=f"Version {version} is installed.", style="Hint.TLabel").pack(side="left")
        if not C.FROZEN:
            self.bInstall.state(["disabled"])
            ttk.Label(row, text="Running from source: build the program first (build.py).", style="Hint.TLabel").pack(side="left")
        self.tInstall = tk.Text(f, height=8, wrap="word", state="disabled", relief="flat", background="#f4f4f4")
        self.tInstall.pack(fill="both", expand=True)

    def install_say(self, text):
        def show():
            self.tInstall.configure(state="normal")
            self.tInstall.insert("end", text + "\n")
            self.tInstall.see("end")
            self.tInstall.configure(state="disabled")
        self.later(show)

    def do_install(self):
        self.bInstall.state(["disabled"])
        self.busy = True
        desktop, autostart, nevr = self.vDesktop.get(), self.vAutostart.get(), self.vNevr.get()

        def done(result, error):
            if self.quit:
                C.kernel32.ResetEvent(self.quit)
            self.busy = False
            if error is not None:
                self.install_say(f"Install failed: {error}")
                self.bInstall.state(["!disabled"])
                return
            self.bInstall.configure(text="Open", command=self.open_installed)
            self.bInstall.state(["!disabled"])
            self.root.after(900, self.open_installed)

        self.in_thread(lambda: I.install(desktop=desktop, autostart=autostart, nevr_mod=nevr, say=self.install_say), done)

    def open_installed(self):
        try:
            subprocess.Popen([I.installed_exe()], close_fds=True)
        except OSError as e:
            messagebox.showerror(C.APP_NAME, f"Installed, but the program could not be started:\n{e}", parent=self.root)
            return
        self.root.destroy()

    # ---- the main page ----------------------------------------------------------------------------------------------

    def build_main(self):
        f = self.frame
        self.root.geometry("680x820")
        self.root.minsize(600, 680)
        head = ttk.Frame(f)
        head.pack(fill="x")
        ttk.Label(head, text=C.APP_NAME, font=self.fTitle).pack(side="left")
        ttk.Label(head, text=f"v{C.VERSION}", style="Hint.TLabel").pack(side="left", padx=8, pady=(8, 0))

        box = ttk.Frame(f, padding=(0, 10, 0, 4))
        box.pack(fill="x")
        self.dot = tk.Canvas(box, width=18, height=18, highlightthickness=0)
        self.dot.pack(side="left", padx=(0, 8))
        self.dotItem = self.dot.create_oval(2, 2, 16, 16, fill=DOT["stopped"], outline="")
        self.lState = ttk.Label(box, text="", font=self.fState, wraplength=600, justify="left")
        self.lState.pack(side="left", fill="x")
        self.lDetail = ttk.Label(f, text="", wraplength=640, justify="left", style="Hint.TLabel")
        self.lDetail.pack(anchor="w")

        row = ttk.Frame(f, padding=(0, 10, 0, 6))
        row.pack(fill="x")
        self.bGame = ttk.Button(row, text="Start Echo VR as a spectator", command=self.start_game)
        self.bGame.pack(side="left")
        self.bEngine = ttk.Button(row, text="Stop the camera", command=self.toggle_engine)
        self.bEngine.pack(side="left", padx=8)
        ttk.Button(row, text="Open the log folder", command=lambda: os.startfile(os.path.join(C.data_dir(), "logs"))
                   if os.path.isdir(os.path.join(C.data_dir(), "logs")) else None).pack(side="left")

        cam = ttk.LabelFrame(f, text="Camera", style="Head.TLabelframe", padding=10)
        cam.pack(fill="x", pady=(4, 0))
        self.vMode = tk.StringVar(value=self.settings["camera"])
        self.vars, self.boxes = {}, {}
        ttk.Radiobutton(cam, text="The bot directs the whole match", value="director", variable=self.vMode,
                        command=self.camera_changed).pack(anchor="w")
        for key, label, indent, _needs in CAMERA_BOXES:
            self.vars[key] = tk.BooleanVar(value=self.settings[key])
            self.boxes[key] = ttk.Checkbutton(cam, text=label, variable=self.vars[key], command=self.camera_changed)
            self.boxes[key].pack(anchor="w", padx=(22 * indent, 0))
        ttk.Radiobutton(cam, text="Only the end of the match (the game's own camera until then)", value="room",
                        variable=self.vMode, command=self.camera_changed).pack(anchor="w", pady=(4, 0))
        ttk.Radiobutton(cam, text="Off: the game's own camera, the bot never takes it", value="game",
                        variable=self.vMode, command=self.camera_changed).pack(anchor="w")
        self.vars["camera_room"] = tk.BooleanVar(value=self.settings["camera_room"])
        self.boxes["camera_room"] = ttk.Checkbutton(cam, text="When the match is over: the celebration room, then the scoreboard close up",
                                                    variable=self.vars["camera_room"], command=self.camera_changed)
        self.boxes["camera_room"].pack(anchor="w", pady=(6, 0))
        ttk.Label(cam, text="Changes apply within 5 seconds, also in the middle of a match.", style="Hint.TLabel").pack(anchor="w")

        pc = ttk.LabelFrame(f, text="This PC", style="Head.TLabelframe", padding=10)
        pc.pack(fill="x", pady=(10, 0))
        pc.columnconfigure(1, weight=1)
        ttk.Label(pc, text="Echo VR").grid(row=0, column=0, sticky="nw", padx=(0, 10))
        self.lGame = ttk.Label(pc, text="", wraplength=430, justify="left")
        self.lGame.grid(row=0, column=1, sticky="w")
        ttk.Button(pc, text="Change...", command=self.change_game).grid(row=0, column=2, sticky="e")
        ttk.Label(pc, text="API access").grid(row=1, column=0, sticky="nw", padx=(0, 10), pady=(4, 0))
        self.lApi = ttk.Label(pc, text="", wraplength=430, justify="left")
        self.lApi.grid(row=1, column=1, sticky="w", pady=(4, 0))
        self.bApi = ttk.Button(pc, text="Switch on", command=self.fix_api)
        self.bApi.grid(row=1, column=2, sticky="e", pady=(4, 0))
        ttk.Label(pc, text="nEVR").grid(row=2, column=0, sticky="nw", padx=(0, 10), pady=(4, 0))
        self.lNevr = ttk.Label(pc, text="", wraplength=430, justify="left")
        self.lNevr.grid(row=2, column=1, sticky="w", pady=(4, 0))
        self.bNevr = ttk.Button(pc, text="Install the mod", command=self.toggle_nevr)
        self.bNevr.grid(row=2, column=2, sticky="e", pady=(4, 0))
        ttk.Label(pc, text="Start options").grid(row=3, column=0, sticky="nw", padx=(0, 10), pady=(6, 0))
        self.vArgs = tk.StringVar(value=self.settings.get("launch_args") or C.DEFAULTS["launch_args"])
        entry = ttk.Entry(pc, textvariable=self.vArgs)
        entry.grid(row=3, column=1, columnspan=2, sticky="ew", pady=(6, 0))
        entry.bind("<FocusOut>", self.args_changed)
        entry.bind("<Return>", self.args_changed)
        ttk.Label(pc, text="What \"Start Echo VR as a spectator\" starts the game with. If the game then stops with "
                           "\"Failed to initialize the Oculus VR session\" (no Meta app on this PC), add  -windowed  "
                           "(an option of nEVR and of the community patch, not of the game itself)",
                  style="Hint.TLabel", wraplength=520, justify="left").grid(row=4, column=1, columnspan=2, sticky="w")
        self.vAutostart = tk.BooleanVar(value=I.autostart_enabled())
        self.cAutostart = ttk.Checkbutton(pc, text="Start with Windows (the camera then works without this window)",
                                          variable=self.vAutostart, command=self.autostart_changed)
        self.cAutostart.grid(row=5, column=0, columnspan=3, sticky="w", pady=(8, 0))
        if not I.running_installed():
            self.cAutostart.state(["disabled"])

        logs = ttk.LabelFrame(f, text="Log", style="Head.TLabelframe", padding=6)
        logs.pack(fill="both", expand=True, pady=(10, 0))
        self.tLog = tk.Text(logs, height=8, wrap="none", state="disabled", relief="flat", background="#f4f4f4",
                            font=("Consolas", max(8, self.fSmall.actual("size"))))
        scroll = ttk.Scrollbar(logs, orient="vertical", command=self.tLog.yview)
        self.tLog.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tLog.pack(side="left", fill="both", expand=True)

        foot = ttk.Frame(f, padding=(0, 8, 0, 0))
        foot.pack(fill="x")
        self.bUninstall = ttk.Button(foot, text="Uninstall...", command=self.uninstall)
        self.bUninstall.pack(side="right")
        if not I.is_installed():
            self.bUninstall.state(["disabled"])
        ttk.Label(foot, text=f"Settings and logs: {C.data_dir()}", style="Hint.TLabel").pack(side="left")

        self.camera_boxes_state()
        self.refresh_pc()
        self.refresh()
        self.refresh_log()

    # ---- the engine ---------------------------------------------------------------------------------------------------

    def start_engine(self):
        self.engineStartedAt = time.time()
        try:
            subprocess.Popen(C.own_command("--engine", "--owner", "app"), creationflags=NO_WINDOW, close_fds=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            self.lDetail.configure(text=f"The camera engine could not be started: {e}")

    def toggle_engine(self):
        status = C.read_status(self.port)
        if status and status.get("alive"):
            self.engineWanted = False
            self.bEngine.state(["disabled"])
            self.in_thread(lambda: C.stop_engine(self.port), lambda *_: self.bEngine.state(["!disabled"]))
        else:
            self.engineWanted = True
            self.start_engine()

    def refresh(self):
        status = C.read_status(self.port)
        alive = bool(status and status.get("alive"))
        if not alive and self.engineWanted and time.time() - self.engineStartedAt > 10:
            self.start_engine()
        state = status.get("state", "stopped") if alive else ("starting" if self.engineWanted else "stopped")
        text = C.STATES.get(state, state)
        detail = []
        if alive and state == "directing" and status.get("detail"):
            text += ": " + status["detail"]
        if alive and status.get("session") and state not in ("no_game", "no_match"):
            where = MAPS.get(status.get("map") or "", status.get("map") or "")
            detail.append(f"Match {status['session'][:8]}" + (f" on {where}" if where else ""))
        if alive and status.get("owner") == "nevr":
            detail.append("started by the nEVR mod for this game")
        if state == "no_game":
            self.noGameSince = self.noGameSince or time.time()
            games = C.game_processes()
            if games and time.time() - self.noGameSince > 20:
                detail.append(f"Echo VR is running, but its API does not answer on port {self.port}: API access may "
                              "have been off when it started (close and start it again), or it was started with "
                              "another -httpport.")
            else:
                detail.append("Start Echo VR as a spectator: the bot takes the camera when it is in an Echo Combat match.")
        else:
            self.noGameSince = None
        if state == "stopped":
            detail.append("The camera engine is not running.")
        self.dot.itemconfigure(self.dotItem, fill=DOT.get(state, "#8a8a8a"))
        self.lState.configure(text=text)
        self.lDetail.configure(text="  ".join(detail))
        self.bEngine.configure(text="Stop the camera" if alive else "Start the camera")
        self.root.after(1000, self.refresh)

    def refresh_log(self):
        path = C.log_path(self.port)
        try:
            size = os.path.getsize(path)
            if (size, path) != self.logShown:
                self.logShown = (size, path)
                with open(path, "rb") as f:
                    f.seek(max(0, size - 20000))
                    tail = f.read().decode("utf-8", errors="replace")
                lines = tail.splitlines()[(1 if size > 20000 else 0):][-200:]
                self.tLog.configure(state="normal")
                self.tLog.delete("1.0", "end")
                self.tLog.insert("end", "\n".join(lines))
                self.tLog.see("end")
                self.tLog.xview_moveto(0.0)   # (the newest line, from its beginning)
                self.tLog.configure(state="disabled")
        except OSError:
            pass
        self.root.after(2000, self.refresh_log)

    # ---- the camera's options ------------------------------------------------------------------------------------------

    def camera_boxes_state(self):
        mode = self.vMode.get()
        for key, _label, _indent, needs in CAMERA_BOXES:
            usable = mode == "director" and all(self.vars[n].get() for n in needs)
            self.boxes[key].state(["!disabled"] if usable else ["disabled"])
        self.boxes["camera_room"].state(["!disabled"] if mode != "game" else ["disabled"])

    def camera_changed(self):
        self.settings["camera"] = self.vMode.get() if self.vMode.get() in ("director", "room", "game") else "director"
        for key, var in self.vars.items():
            self.settings[key] = bool(var.get())
        self.camera_boxes_state()
        try:
            C.save_settings({k: self.settings[k] for k in ("camera",) + C.CAMERA_KEYS})
        except OSError as e:
            messagebox.showerror(C.APP_NAME, f"The settings could not be saved:\n{e}", parent=self.root)

    # ---- this PC -------------------------------------------------------------------------------------------------------

    def refresh_pc(self):
        root = I.game_root(self.settings.get("game_dir"))
        if not root:
            games = I.find_games()
            if games:
                root = games[0]["dir"]
                self.settings["game_dir"] = root
                C.save_settings({"game_dir": root})
        self.lGame.configure(text=root or "not found - pick the folder that holds bin\\win10\\echovr.exe")
        api = I.api_access()
        self.lApi.configure(text={True: "on", False: "off - the bot cannot reach the game",
                                  None: "the game has no settings file yet: start Echo VR once, then switch it on here"}[api])
        self.bApi.state(["!disabled"] if api is False else ["disabled"])
        nevr = I.nevr_info()
        if not nevr:
            self.lNevr.configure(text="not installed (not needed: the bot works through the game's own API)")
            self.bNevr.state(["disabled"])
            return
        text = f"runtime {nevr.get('release') or ''}".rstrip() + (", managed by the Echo VR launcher" if nevr.get("owner") == "launcher" else "")
        there = I.nevr_plugin_installed()
        if there:
            text += " - the bot's mod is installed"
            self.bNevr.configure(text="Remove the mod")
            self.bNevr.state(["!disabled"])
        elif I.bundled_plugin() and I.is_installed():
            text += " - the bot's mod is not installed (the camera works without it)"
            self.bNevr.configure(text="Install the mod")
            self.bNevr.state(["!disabled"])
        else:
            text += " - works with the bot as it is" + ("" if I.bundled_plugin() else " (this build does not carry the nEVR mod)")
            self.bNevr.state(["disabled"])
        self.lNevr.configure(text=text)

    def change_game(self):
        picked = filedialog.askdirectory(parent=self.root, title="The Echo VR folder (ready-at-dawn-echo-arena)",
                                         initialdir=self.settings.get("game_dir") or None)
        if not picked:
            return
        root = I.game_root(picked)
        if not root:
            messagebox.showwarning(C.APP_NAME, "There is no bin\\win10\\echovr.exe in or under that folder.", parent=self.root)
            return
        self.settings["game_dir"] = root
        C.save_settings({"game_dir": root})
        self.refresh_pc()

    def fix_api(self):
        state, note = I.set_api_access()
        if state == "failed" or state == "missing":
            messagebox.showwarning(C.APP_NAME, note, parent=self.root)
        elif note:
            messagebox.showinfo(C.APP_NAME, note, parent=self.root)
        self.refresh_pc()

    def toggle_nevr(self):
        try:
            if I.nevr_plugin_installed():
                I.uninstall_nevr_plugin()
            else:
                I.install_nevr_plugin()
        except OSError as e:
            messagebox.showwarning(C.APP_NAME, f"That did not work ({e}).\nClose Echo VR and try again.", parent=self.root)
        self.refresh_pc()

    def args_changed(self, _event=None):
        text = " ".join(self.vArgs.get().split()) or C.DEFAULTS["launch_args"]
        self.vArgs.set(text)
        if text != self.settings.get("launch_args"):
            self.settings["launch_args"] = text
            C.save_settings({"launch_args": text})

    def autostart_changed(self):
        try:
            I.set_autostart(self.vAutostart.get())
        except OSError as e:
            messagebox.showerror(C.APP_NAME, f"That could not be set:\n{e}", parent=self.root)
        self.vAutostart.set(I.autostart_enabled())

    def uninstall(self):
        if not messagebox.askyesno(C.APP_NAME, f"Remove {C.APP_NAME} from this PC?\n\nIts settings and logs go too. "
                                   "API access in the game's settings stays on.", parent=self.root):
            return
        self.busy = True
        self.engineWanted = False
        try:
            I.uninstall()
        except OSError as e:
            messagebox.showerror(C.APP_NAME, f"Not everything could be removed:\n{e}", parent=self.root)
        else:
            messagebox.showinfo(C.APP_NAME, f"{C.APP_NAME} has been removed.", parent=self.root)
        self.root.destroy()

    # ---- starting the game -----------------------------------------------------------------------------------------------

    def start_game(self):
        root = I.game_root(self.settings.get("game_dir"))
        if not root:
            messagebox.showwarning(C.APP_NAME, "Echo VR was not found. Pick its folder under \"This PC\" first.", parent=self.root)
            return
        status = C.read_status(self.port)
        if status and status.get("alive") and status.get("state") not in ("no_game", "starting", "stopped"):
            messagebox.showinfo(C.APP_NAME, "Echo VR is already running and the bot is with it.", parent=self.root)
            return
        if I.api_access() is False:
            I.set_api_access()
            self.refresh_pc()
        self.bGame.state(["disabled"])
        self.bGame.configure(text="Looking for a match...")

        def done(match, error):
            self.bGame.configure(text="Start Echo VR as a spectator")
            self.bGame.state(["!disabled"])
            if error is not None:
                if not messagebox.askyesno(C.APP_NAME, f"The list of matches could not be read ({error}).\n\n"
                                           "Start Echo VR as a spectator anyway?", parent=self.root):
                    return
            elif match is None:
                if not messagebox.askyesno(C.APP_NAME, "No public Echo Combat match is on right now.\n\n"
                                           "Start Echo VR as a spectator anyway?", parent=self.root):
                    return
            self.launch(root, match[0] if match else None)

        self.in_thread(find_match, done)

    def launch(self, root, lobby):
        exe = I.game_exe(root)
        command = [exe, *self.settings.get("launch_args", C.DEFAULTS["launch_args"]).split()]
        if lobby:
            command += ["-lobbyid", lobby]
        if self.port != C.DEFAULT_PORT:
            command += ["-httpport", str(self.port)]
        try:
            subprocess.Popen(command, cwd=os.path.dirname(exe), close_fds=True)
        except OSError as e:
            messagebox.showerror(C.APP_NAME, f"Echo VR could not be started:\n{e}", parent=self.root)


def main(argv):
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)   # sharp text on a scaled display
    except (AttributeError, OSError):
        pass
    # A built program that is not the installed copy has just been downloaded: it is the installer
    # (--portable: use it where it is, without installing).
    install_page = "--install-page" in argv or (C.FROZEN and not I.running_installed() and "--portable" not in argv)
    if not install_page:   # one window: a second start brings the first to the front
        mutex = C.Mutex(f"Local\\{C.APP_ID}-window")
        if not mutex.first:
            user32 = ctypes.windll.user32
            user32.FindWindowW.restype = ctypes.c_void_p
            window = user32.FindWindowW(None, C.APP_NAME)
            if window:
                user32.ShowWindow(ctypes.c_void_p(window), 9)   # SW_RESTORE
                user32.SetForegroundWindow(ctypes.c_void_p(window))
            return 0
    root = tk.Tk()
    app = App(root, install_page)
    if "--spectate" in argv and not install_page:
        # as if "Start Echo VR as a spectator" had been clicked (for a shortcut that goes straight to a match)
        root.after(1500, app.start_game)
    root.mainloop()
    return 0
