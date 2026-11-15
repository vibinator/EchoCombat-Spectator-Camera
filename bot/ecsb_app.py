"""The window: what the camera engine is doing, the camera's options, and the things this PC needs for it.
When the program is not installed yet (it was just downloaded) the window is the installer: one button.

The window only shows and sets things. The camera runs in the engine (ecsb_engine.py), a process of its own that
this window starts when none is running - so the camera goes on when the window is closed, if "Start with Windows"
is on, and a fault in the window cannot disturb it.

How it is laid out: the title, what the bot is doing, the two ways into a match (the fullest public one, or one
named by its ID), and below that three tabs - Camera, Setup, Log. Dark by default; "theme" in the settings file
("dark" / "light") and the button in the top corner change it.
"""
import ctypes
import json
import os
import queue
import re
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
MODES = {"echo_combat": "Echo Combat", "echo_arena": "Echo Arena", "social": "a social lobby"}
MATCH_ID = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")
DOT = {"directing": "#2fb457", "no_game": "#d99a00", "no_match": "#d99a00", "starting": "#d99a00",
       "not_combat": "#6f8fb3", "playing": "#6f8fb3", "off": "#6f8fb3", "fault": "#e5484d", "stopped": "#8a8a8a"}
THEMES = {
    "dark": dict(bg="#14171c", card="#1e232b", field="#11141a", fg="#e8ebf0", muted="#8d96a5", border="#2c333e",
                 accent="#2f81f7", accent_hover="#4c95f9", accent_fg="#ffffff", button="#2b323d",
                 button_hover="#37404d", off="#59616d", bad="#ff7b72"),
    "light": dict(bg="#f1f3f6", card="#ffffff", field="#ffffff", fg="#1b1f24", muted="#5d6672", border="#d3d8df",
                  accent="#1a6fe0", accent_hover="#3482ea", accent_fg="#ffffff", button="#e6e9ee",
                  button_hover="#d9dee5", off="#a3aab4", bad="#c62828"),
}
CAMERA_BOXES = (   # (settings key, label, indent, the keys that must be on for it to matter)
    ("camera_behind", "Stay behind the player it follows", 1, ()),
    ("camera_fixed", "Use the game's fixed cameras when a group is fighting in one place", 1, ()),
    ("camera_war_rooms", "Go to the war rooms before a match and between rounds", 1, ()),
    ("camera_war_own", "A steady camera of its own there (off: the game's follow view)", 2, ("camera_war_rooms",)),
)
JOIN_HINT = "Paste a match ID (66BD0F45-BAB2-49E0-9FAF-9F4263E0F492), a Spark link, or any line with the ID in it."
NO_WINDOW = 0x08000000


def resource(name):
    return os.path.join(getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__)), name)


def match_id(text):
    """The match ID in a piece of text - the ID itself, a Spark link, a line of a log - in capitals, or None."""
    found = MATCH_ID.search(text or "")
    return found.group(0).upper() if found else None


def list_matches():
    """The matches that are on, as the community service lists them: {match ID: its entry}. Raises OSError /
    ValueError when the list cannot be had."""
    request = urllib.request.Request(MATCHES_URL, headers={"User-Agent": f"{C.APP_ID}/{C.VERSION}"})
    with urllib.request.urlopen(request, timeout=10) as reply:
        listed = json.load(reply)
    found = {}
    for label in (listed.get("labels") or []) if isinstance(listed, dict) else []:
        sid = match_id((label.get("id") or "").split(".")[0])   # "<uuid>.<node>"
        if sid:
            found[sid] = label
    return found


def find_match():
    """The public Echo Combat match with the most players that is on right now: (match ID, its entry), or None
    when there is none. Raises OSError / ValueError when the list cannot be had."""
    best = None
    for sid, label in list_matches().items():
        if label.get("lobby_type") != "public" or label.get("mode") != "echo_combat":
            continue
        if label.get("game_status") == "post_match" or not label.get("player_count"):
            continue
        if best is None or label["player_count"] > best[1]["player_count"]:
            best = (sid, label)
    return best


def describe(label):
    """"Fission, 8 players" of a match's entry in the list."""
    parts = [MAPS.get(label.get("level") or "", "")]
    if label.get("player_count"):
        parts.append(f"{int(label['player_count'])} player{'s' if int(label['player_count']) != 1 else ''}")
    return ", ".join(p for p in parts if p)


class App:
    def __init__(self, root, install_page=False):
        self.root = root
        self.tasks = queue.Queue()
        self.settings = C.load_settings()
        self.port = self.settings["port"]
        self.installPage = install_page
        self.engineWanted = True       # this window keeps an engine running (until "Stop the camera")
        self.engineStartedAt = 0.0
        self.busy = False              # an install / uninstall of ours is under way: its "close" signal is not for us
        self.noGameSince = None
        self.logShown = None
        self.gen = 0                   # which drawing of the window this is (a change of theme draws it again)
        self.tab = 0
        self.quit = C.kernel32.CreateEventW(None, True, False, I.APP_QUIT_EVENT)
        if self.quit:
            C.kernel32.ResetEvent(self.quit)
        root.title(C.APP_NAME)
        try:
            root.iconbitmap(default=resource("icon.ico"))
        except tk.TclError:
            pass
        self.frame = None
        self.draw()
        if os.environ.get("ECSB_WINDOW_HIDDEN") == "1":   # the tests: drawn as usual, but see-through (not on a stream)
            root.attributes("-alpha", 0.0)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.pump)

    # ---- how it looks ----------------------------------------------------------------------------------------------

    def draw(self):
        """Draw the whole window (again, after a change of theme)."""
        self.gen += 1
        if self.frame is not None:
            self.frame.destroy()
        self.look()
        self.frame = ttk.Frame(self.root, padding=(18, 14, 18, 14))
        self.frame.pack(fill="both", expand=True)
        if self.installPage:
            self.build_install()
        else:
            self.build_main()

    def look(self):
        """Fonts, colours and widget styles of the theme in the settings."""
        from tkinter import font
        t = self.t = THEMES[self.settings.get("theme") if self.settings.get("theme") in THEMES else "dark"]
        base = font.nametofont("TkDefaultFont")
        family, size = "Segoe UI", base.actual("size")
        base.configure(family=family, size=size)
        self.fTitle = font.Font(family="Segoe UI Semibold", size=size + 7)
        self.fState = font.Font(family="Segoe UI Semibold", size=size + 3)
        self.fHead = font.Font(family="Segoe UI Semibold", size=size + 1)
        self.fSmall = font.Font(family=family, size=max(7, size - 1))
        self.root.configure(background=t["bg"])
        s = ttk.Style()
        s.theme_use("clam")
        s.configure(".", background=t["bg"], foreground=t["fg"], fieldbackground=t["field"], bordercolor=t["border"],
                    lightcolor=t["border"], darkcolor=t["border"], troughcolor=t["field"], focuscolor=t["accent"],
                    insertcolor=t["fg"], selectbackground=t["accent"], selectforeground=t["accent_fg"], font=base)
        s.configure("TFrame", background=t["bg"])
        s.configure("Plain.TFrame", background=t["card"])          # (a plain piece of a panel)
        s.configure("Card.TFrame", background=t["card"])           # (a panel: round corners, see shapes())
        s.configure("TLabel", background=t["bg"], foreground=t["fg"])
        s.configure("Hint.TLabel", background=t["bg"], foreground=t["muted"], font=self.fSmall)
        for name, colour, fnt in (("Card.TLabel", t["fg"], base), ("CardHint.TLabel", t["muted"], self.fSmall),
                                  ("CardHead.TLabel", t["fg"], self.fHead), ("CardBad.TLabel", t["bad"], self.fSmall)):
            s.configure(name, background=t["card"], foreground=colour, font=fnt)
        s.configure("TButton", background=t["card"], foreground=t["fg"], borderwidth=0, focusthickness=0,
                    padding=(16, 8), relief="flat")
        s.map("TButton", foreground=[("disabled", t["off"])])
        s.configure("Small.TButton", padding=(12, 5))
        s.configure("Accent.TButton", foreground=t["accent_fg"], font=self.fHead, padding=(22, 11))
        s.map("Accent.TButton", foreground=[("disabled", t["off"])])
        s.configure("Quiet.TButton", background=t["bg"], foreground=t["muted"], padding=(12, 5), font=self.fSmall)
        s.map("Quiet.TButton", foreground=[("active", t["fg"])])
        s.configure("Tab.TButton", background=t["bg"], foreground=t["muted"], padding=(20, 8), font=self.fHead)
        s.map("Tab.TButton", foreground=[("active", t["fg"])])
        s.configure("TabOn.TButton", background=t["bg"], foreground=t["fg"], padding=(20, 8), font=self.fHead)
        self.shapes(s, t)
        for kind in ("TCheckbutton", "TRadiobutton"):
            s.configure(kind, background=t["card"], foreground=t["fg"], indicatorbackground=t["field"],
                        indicatorforeground=t["accent_fg"], upperbordercolor=t["off"], lowerbordercolor=t["off"],
                        padding=(2, 3), focuscolor=t["card"])
            s.map(kind, background=[("active", t["card"])], foreground=[("disabled", t["off"])],
                  indicatorbackground=[("disabled", t["card"]), ("selected", t["accent"])],
                  indicatorforeground=[("disabled", t["off"])])
        self.indicators(s, t)
        s.configure("TEntry", fieldbackground=t["field"], foreground=t["fg"], padding=(10, 7), borderwidth=0)
        s.configure("Vertical.TScrollbar", background=t["button"], troughcolor=t["field"], bordercolor=t["field"],
                    arrowcolor=t["muted"], borderwidth=0)
        s.map("Vertical.TScrollbar", background=[("active", t["button_hover"])])
        self.root.update_idletasks()
        try:   # the title bar in the same shade (Windows 10 20H1 and later; quietly not, before that)
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            for attribute in (20, 19):
                value = ctypes.c_int(1 if self.t is THEMES["dark"] else 0)
                if ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), attribute, ctypes.byref(value), 4) == 0:
                    break
        except (AttributeError, OSError):
            pass

    _made = set()    # the themes whose tick boxes and round buttons have been drawn (a style element is made once)
    _icons = []      # ... and their pictures, kept (Tk forgets a picture nothing holds)
    _shaped = set()  # the themes whose panels, buttons and boxes with round corners have been made

    def scale(self):
        """How many pixels a pixel at 100 % is on this display."""
        try:
            return max(1.0, float(self.root.tk.call("tk", "scaling")) / (96 / 72))
        except (tk.TclError, ValueError):
            return 1.0

    def rounded(self, fill, back, radius, edge=None, body=48):
        """A picture of a panel with round corners in the colour `fill` on `back` (with a line in `edge` round it),
        to be laid out to any size with its corners kept: (picture, how much of each side is corner).
        `body`: pixels of plain middle - ttk fills a panel by laying that middle side by side, so a middle of one
        pixel means a hundred thousand little draws for a big panel (the window took seconds to appear)."""
        r = int(round(radius * self.scale()))
        n = 2 * r + 4 + body
        c = n / 2
        line = 1.2 * self.scale()

        def rgb(colour):
            return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))

        def dist(x, y):
            qx, qy = abs(x - c) - (c - r), abs(y - c) - (c - r)
            return (max(qx, 0.0) ** 2 + max(qy, 0.0) ** 2) ** 0.5 + min(max(qx, qy), 0.0) - r
        cf, cb, ce = rgb(fill), rgb(back), rgb(edge) if edge else None
        plain = {id(cf): "#%02x%02x%02x" % cf, id(cb): "#%02x%02x%02x" % cb}
        rows = []
        for py in range(n):
            row = []
            for px in range(n):
                d = dist(px + 0.5, py + 0.5)
                if d < -line - 1.0:      # well inside: no need to look closer
                    row.append(plain[id(cf)])
                    continue
                if d > 1.0:
                    row.append(plain[id(cb)])
                    continue
                acc = [0, 0, 0]
                for sy in range(4):
                    for sx in range(4):
                        d = dist(px + (sx + 0.5) / 4, py + (sy + 0.5) / 4)
                        col = cb if d > 0 else ce if ce and d > -line else cf
                        acc = [acc[i] + col[i] for i in range(3)]
                row.append("#%02x%02x%02x" % tuple(v // 16 for v in acc))
            rows.append("{" + " ".join(row) + "}")
        image = tk.PhotoImage(width=n, height=n)
        image.put(" ".join(rows))
        App._icons.append(image)
        return image, r + 2

    def shapes(self, s, t):
        """Panels, buttons and the text box with round corners: ttk draws them from stretched pictures."""
        key = "dark" if t is THEMES["dark"] else "light"
        if key not in App._shaped:
            def element(name, radius, normal, *states):
                image, border = normal
                s.element_create(f"Ecsb{key}.{name}", "image", image, *[(*state, img[0]) for state, img in states],
                                 border=border, padding=0, sticky="nswe", width=2 * border, height=2 * border)
                # (width and height: the least it may be - without them nothing is smaller than its picture)
            R, r = 10, 7
            card, bg = t["card"], t["bg"]
            element("card", R, self.rounded(card, bg, R, body=160))
            hover, dim = self.rounded(t["button_hover"], card, r), self.rounded(card, card, r, edge=t["border"])
            element("button", r, self.rounded(t["button"], card, r), (("disabled",), dim), (("pressed",), hover), (("active",), hover))
            ahover = self.rounded(t["accent_hover"], card, r)
            element("accent", r, self.rounded(t["accent"], card, r), (("disabled",), self.rounded(t["button"], card, r)),
                    (("pressed",), ahover), (("active",), ahover))
            element("quiet", r, self.rounded(bg, bg, r, edge=t["border"]), (("active",), self.rounded(t["button"], bg, r)))
            element("tab", R, self.rounded(bg, bg, R), (("active",), self.rounded(t["button"], bg, R)))
            element("tabon", R, self.rounded(card, bg, R))
            element("entry", r, self.rounded(t["field"], card, r, edge=t["border"]),
                    (("focus",), self.rounded(t["field"], card, r, edge=t["accent"])))
            element("well", r, self.rounded(t["field"], card, r, body=160))
            App._shaped.add(key)
        s.layout("Card.TFrame", [(f"Ecsb{key}.card", {"sticky": "nswe"})])
        s.layout("Well.TFrame", [(f"Ecsb{key}.well", {"sticky": "nswe"})])
        for style, name in (("TButton", "button"), ("Small.TButton", "button"), ("Accent.TButton", "accent"),
                            ("Quiet.TButton", "quiet"), ("Tab.TButton", "tab"), ("TabOn.TButton", "tabon")):
            s.layout(style, [(f"Ecsb{key}.{name}", {"sticky": "nswe", "children": [
                ("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]})]})])
        s.layout("TEntry", [(f"Ecsb{key}.entry", {"sticky": "nswe", "children": [
            ("Entry.padding", {"sticky": "nswe", "children": [("Entry.textarea", {"sticky": "nswe"})]})]})])

    def indicators(self, s, t):
        """Tick boxes with a tick and round buttons with a dot, in the theme's colours (the ones ttk draws here
        mark a ticked box with a cross). Drawn by code, to the display's scaling."""
        key = "dark" if t is THEMES["dark"] else "light"
        if key not in App._made:
            try:
                scale = max(1.0, float(self.root.tk.call("tk", "scaling")) / (96 / 72))
            except (tk.TclError, ValueError):
                scale = 1.0
            n, gap = int(round(17 * scale)), int(round(7 * scale))

            def rgb(colour):
                return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))

            def seg(x, y, a, b):
                """how far the point is from the line a - b"""
                dx, dy = b[0] - a[0], b[1] - a[1]
                k = max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / (dx * dx + dy * dy)))
                return ((x - a[0] - dx * k) ** 2 + (y - a[1] - dy * k) ** 2) ** 0.5

            def colour_at(x, y, round_, on, fill, edge, mark):
                """the colour of the point (0..1 each way) of one indicator, or None outside it"""
                if round_:
                    d = ((x - 0.5) ** 2 + (y - 0.5) ** 2) ** 0.5
                    if d > 0.46:
                        return None
                    if on and d < 0.19:
                        return mark
                    return edge if d > 0.46 - 0.09 and not on else fill
                qx, qy = max(0.0, abs(x - 0.5) - 0.26), max(0.0, abs(y - 0.5) - 0.26)   # a square with round corners
                d = (qx * qx + qy * qy) ** 0.5
                if d > 0.19:
                    return None
                if on and min(seg(x, y, (0.27, 0.53), (0.43, 0.69)), seg(x, y, (0.43, 0.69), (0.74, 0.33))) < 0.065:
                    return mark
                return edge if d > 0.19 - 0.09 and not on else fill

            def picture(round_, on, fill, edge, mark):
                back, rows = rgb(t["card"]), []
                for py in range(n):
                    row = []
                    for px in range(n + gap):
                        acc = [0, 0, 0]
                        for sy in range(4):
                            for sx in range(4):
                                c = colour_at((px + (sx + 0.5) / 4) / n, (py + (sy + 0.5) / 4) / n, round_, on, fill, edge, mark) \
                                    if px < n else None
                                c = rgb(c) if c else back
                                acc = [acc[i] + c[i] for i in range(3)]
                        row.append("#%02x%02x%02x" % tuple(v // 16 for v in acc))
                    rows.append("{" + " ".join(row) + "}")
                image = tk.PhotoImage(width=n + gap, height=n)
                image.put(" ".join(rows))
                App._icons.append(image)
                return image

            for kind, round_ in (("check", False), ("radio", True)):
                off = picture(round_, False, t["field"], t["off"], None)
                on = picture(round_, True, t["accent"], t["accent"], t["accent_fg"])
                off_dim = picture(round_, False, t["card"], t["border"], None)
                on_dim = picture(round_, True, t["off"], t["off"], t["card"])
                s.element_create(f"Ecsb{key}.{kind}", "image", off, ("disabled", "selected", on_dim), ("disabled", off_dim),
                                 ("selected", on), sticky="w")
            App._made.add(key)
        for style, kind, element in (("TCheckbutton", "check", "Checkbutton"), ("TRadiobutton", "radio", "Radiobutton")):
            s.layout(style, [(f"{element}.padding", {"sticky": "nswe", "children": [
                (f"Ecsb{key}.{kind}", {"side": "left", "sticky": ""}),
                (f"{element}.label", {"side": "left", "sticky": "nswe"})]})])

    def card(self, parent, title=None, **pack):
        """A panel on the window's background; returns the frame to put things in."""
        outer = ttk.Frame(parent, style="Card.TFrame", padding=(16, 12, 16, 14))
        outer.pack(**({"fill": "x", "pady": (10, 0)} | pack))
        if title:
            ttk.Label(outer, text=title, style="CardHead.TLabel").pack(anchor="w", pady=(0, 6))
        return outer

    def text_box(self, parent, height, scroll=False):
        """A box of text to read, with round corners, in a panel; returns the Text (its frame is packed here)."""
        t = self.t
        well = ttk.Frame(parent, style="Well.TFrame", padding=(8, 8))
        well.pack(fill="both", expand=True)
        text = tk.Text(well, height=height, wrap="none", state="disabled", relief="flat", borderwidth=0,
                       background=t["field"], foreground=t["fg"], insertbackground=t["fg"], padx=6, pady=2,
                       selectbackground=t["accent"], selectforeground=t["accent_fg"], highlightthickness=0,
                       font=("Consolas", max(8, self.fSmall.actual("size"))))
        if scroll:
            bar = ttk.Scrollbar(well, orient="vertical", command=text.yview)
            text.configure(yscrollcommand=bar.set)
            bar.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)
        return text

    def switch_theme(self):
        self.settings["theme"] = "light" if self.settings.get("theme") != "light" else "dark"
        try:
            C.save_settings({"theme": self.settings["theme"]})
        except OSError:
            pass
        self.logShown = None
        self.draw()

    # ---- plumbing ------------------------------------------------------------------------------------------------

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
        gen = self.gen

        def run():
            try:
                result = (work(), None)
            except Exception as e:  # noqa: BLE001 (whatever it was goes to the window, not into the void)
                result = (None, e)
            self.later(lambda: done(*result) if gen == self.gen else None)   # (not into a window drawn anew since)
        threading.Thread(target=run, daemon=True).start()

    def close(self):
        if not self.busy:
            status = C.read_status(self.port)
            ours = status and status.get("alive") and status.get("owner") == "app"
            if ours and not I.autostart_enabled():
                C.stop_engine(self.port, wait=4.0)   # (with "Start with Windows" on, the camera goes on without us)
        self.root.destroy()

    def header(self):
        head = ttk.Frame(self.frame)
        head.pack(fill="x")
        ttk.Label(head, text=C.APP_NAME, font=self.fTitle).pack(side="left")
        ttk.Label(head, text=f"v{C.VERSION}", style="Hint.TLabel").pack(side="left", padx=10, pady=(9, 0))
        ttk.Button(head, text="Light mode" if self.t is THEMES["dark"] else "Dark mode", style="Quiet.TButton",
                   command=self.switch_theme).pack(side="right", pady=(4, 0))

    # ---- the installer page ----------------------------------------------------------------------------------------

    def build_install(self):
        f = self.frame
        self.root.geometry("680x700")
        self.root.minsize(620, 660)
        self.header()
        ttk.Label(f, wraplength=610, justify="left", text=(
            "Directs the camera of an Echo VR spectator game in Echo Combat matches: it follows the action from "
            "behind the players, goes to the war rooms between rounds and shows the scoreboard at the end. "
            "It only takes the camera when Echo VR is a spectator in an Echo Combat match.")).pack(anchor="w", pady=(10, 0))

        found = self.card(f, "On this PC")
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
            ttk.Label(found, text=line, wraplength=570, justify="left", style="Card.TLabel").pack(anchor="w")

        todo = self.card(f, "Installing")
        version = I.installed_version()
        for line in (f"The program goes to {C.install_dir()} (this Windows user only, no administrator rights).",
                     "A Start menu shortcut and an entry in Windows' list of installed apps (with its uninstaller).",
                     "API access is switched on in the game's settings - the bot sets the camera through it."):
            ttk.Label(todo, text="•  " + line, wraplength=560, justify="left", style="Card.TLabel").pack(anchor="w")
        self.vDesktop = tk.BooleanVar(value=True)
        self.vAutostart = tk.BooleanVar(value=True)
        self.vNevr = tk.BooleanVar(value=True)
        ttk.Checkbutton(todo, text="Desktop shortcut", variable=self.vDesktop).pack(anchor="w", pady=(8, 0))
        ttk.Checkbutton(todo, text="Start with Windows - the camera then works by itself whenever you spectate",
                        variable=self.vAutostart).pack(anchor="w")
        if nevr and I.bundled_plugin():
            ttk.Checkbutton(todo, text="Install the nEVR mod too (the camera starts and stops with the game)",
                            variable=self.vNevr).pack(anchor="w")

        go = self.card(f, fill="both", expand=True)
        row = ttk.Frame(go, style="Plain.TFrame")
        row.pack(fill="x", pady=(2, 10))
        self.bInstall = ttk.Button(row, text="Update" if version else "Install", style="Accent.TButton", command=self.do_install)
        self.bInstall.pack(side="left")
        ttk.Button(row, text="Cancel", command=self.root.destroy).pack(side="left", padx=10)
        if version:
            ttk.Label(row, text=f"Version {version} is installed.", style="CardHint.TLabel").pack(side="left")
        if not C.FROZEN:
            self.bInstall.state(["disabled"])
            ttk.Label(row, text="Running from source: build the program first (build.py).", style="CardHint.TLabel").pack(side="left")
        self.tInstall = self.text_box(go, 5)
        self.tInstall.configure(wrap="word")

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
        if self.gen == 1:
            self.root.geometry("700x840")
            if os.environ.get("ECSB_TAB", "").isdigit():   # (the tests: which tab to show)
                self.tab = int(os.environ["ECSB_TAB"])
        self.root.minsize(640, 760)
        self.header()

        # what the bot is doing
        now = self.card(f, pady=(12, 0))
        line = ttk.Frame(now, style="Plain.TFrame")
        line.pack(fill="x")
        self.dot = tk.Canvas(line, width=20, height=20, highlightthickness=0, background=self.t["card"])
        self.dot.pack(side="left", padx=(0, 10))
        self.dotItem = self.dot.create_oval(3, 3, 17, 17, fill=DOT["stopped"], outline="")
        self.lState = ttk.Label(line, text="", font=self.fState, wraplength=590, justify="left", style="Card.TLabel")
        self.lState.pack(side="left", fill="x")
        self.lDetail = ttk.Label(now, text="", wraplength=620, justify="left", style="CardHint.TLabel")
        self.lDetail.pack(anchor="w", pady=(4, 0))

        # into a match
        watch = self.card(f, "Watch a match")
        row = ttk.Frame(watch, style="Plain.TFrame")
        row.pack(fill="x")
        self.bGame = ttk.Button(row, text="Watch the fullest match", style="Accent.TButton", command=self.start_game)
        self.bGame.pack(side="left")
        self.bEngine = ttk.Button(row, text="Stop the camera", command=self.toggle_engine)
        self.bEngine.pack(side="right")
        ttk.Label(watch, text="Starts Echo VR as a spectator of the public Echo Combat match with the most players.",
                  style="CardHint.TLabel").pack(anchor="w", pady=(6, 10))
        ttk.Label(watch, text="Or join a match by its ID", style="Card.TLabel").pack(anchor="w")
        row = ttk.Frame(watch, style="Plain.TFrame")
        row.pack(fill="x", pady=(4, 0))
        self.vJoin = tk.StringVar()
        self.bJoin = ttk.Button(row, text="Join", command=self.join_match)
        self.bJoin.pack(side="right", padx=(8, 0))
        self.eJoin = ttk.Entry(row, textvariable=self.vJoin, font=("Consolas", self.fSmall.actual("size") + 1))
        self.eJoin.pack(side="left", fill="x", expand=True)
        self.eJoin.bind("<Return>", self.join_match)
        self.lJoin = ttk.Label(watch, style="CardHint.TLabel", wraplength=620, justify="left", text=JOIN_HINT)
        self.lJoin.pack(anchor="w", pady=(4, 0))

        # three pages, one shown at a time
        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(14, 0))
        holder = ttk.Frame(f, style="Card.TFrame", padding=(18, 14))
        holder.pack(fill="both", expand=True, pady=(6, 0))
        self.pages, self.tabButtons = [], []
        for i, (name, build) in enumerate((("Camera", self.tab_camera), ("Setup", self.tab_setup), ("Log", self.tab_log))):
            button = ttk.Button(bar, text=name, style="Tab.TButton", command=lambda i=i: self.show_tab(i))
            button.pack(side="left", padx=(0, 4))
            page = ttk.Frame(holder, style="Plain.TFrame")
            build(page)
            self.tabButtons.append(button)
            self.pages.append(page)
        self.show_tab(self.tab if 0 <= self.tab < len(self.pages) else 0)

        self.camera_boxes_state()
        self.refresh_pc()
        self.refresh(self.gen)
        self.refresh_log(self.gen)

    def show_tab(self, index):
        self.tab = index
        for i, (button, page) in enumerate(zip(self.tabButtons, self.pages)):
            button.configure(style="TabOn.TButton" if i == index else "Tab.TButton")
            if i == index:
                page.pack(fill="both", expand=True)
            else:
                page.pack_forget()

    def tab_camera(self, cam):
        self.vMode = tk.StringVar(value=self.settings["camera"])
        self.vars, self.boxes = {}, {}
        ttk.Radiobutton(cam, text="The bot directs the whole match", value="director", variable=self.vMode,
                        command=self.camera_changed).pack(anchor="w")
        for key, label, indent, _needs in CAMERA_BOXES:
            self.vars[key] = tk.BooleanVar(value=self.settings[key])
            self.boxes[key] = ttk.Checkbutton(cam, text=label, variable=self.vars[key], command=self.camera_changed)
            self.boxes[key].pack(anchor="w", padx=(24 * indent, 0))
        ttk.Radiobutton(cam, text="Only the end of the match (the game's own camera until then)", value="room",
                        variable=self.vMode, command=self.camera_changed).pack(anchor="w", pady=(8, 0))
        ttk.Radiobutton(cam, text="Off: the game's own camera, the bot never takes it", value="game",
                        variable=self.vMode, command=self.camera_changed).pack(anchor="w")
        self.vars["camera_room"] = tk.BooleanVar(value=self.settings["camera_room"])
        self.boxes["camera_room"] = ttk.Checkbutton(cam, text="When the match is over: the celebration room, then the scoreboard close up",
                                                    variable=self.vars["camera_room"], command=self.camera_changed)
        self.boxes["camera_room"].pack(anchor="w", pady=(12, 0))
        ttk.Label(cam, text="Changes apply within 5 seconds, also in the middle of a match.",
                  style="CardHint.TLabel").pack(anchor="w", pady=(10, 0))

    def tab_setup(self, pc):
        pc.columnconfigure(1, weight=1)

        def name(text, row, pady=6):
            ttk.Label(pc, text=text, style="CardHint.TLabel").grid(row=row, column=0, sticky="nw", padx=(0, 14), pady=(pady, 0))

        def value(row, pady=6):
            label = ttk.Label(pc, text="", wraplength=400, justify="left", style="Card.TLabel")
            label.grid(row=row, column=1, sticky="w", pady=(pady, 0))
            return label

        name("Echo VR", 0, 0)
        self.lGame = value(0, 0)
        ttk.Button(pc, text="Change...", style="Small.TButton", command=self.change_game).grid(row=0, column=2, sticky="ne")
        name("API access", 1)
        self.lApi = value(1)
        self.bApi = ttk.Button(pc, text="Switch on", style="Small.TButton", command=self.fix_api)
        self.bApi.grid(row=1, column=2, sticky="ne", pady=(6, 0))
        name("nEVR", 2)
        self.lNevr = value(2)
        self.bNevr = ttk.Button(pc, text="Install the mod", style="Small.TButton", command=self.toggle_nevr)
        self.bNevr.grid(row=2, column=2, sticky="ne", pady=(6, 0))
        name("Start options", 3, 12)
        self.vArgs = tk.StringVar(value=self.settings.get("launch_args") or C.DEFAULTS["launch_args"])
        entry = ttk.Entry(pc, textvariable=self.vArgs)
        entry.grid(row=3, column=1, columnspan=2, sticky="ew", pady=(10, 0))
        entry.bind("<FocusOut>", self.args_changed)
        entry.bind("<Return>", self.args_changed)
        ttk.Label(pc, text="What the game is started with. If it stops with \"Failed to initialize the Oculus VR "
                           "session\" (no Meta app on this PC), add  -windowed  (needs nEVR or the community patch).",
                  style="CardHint.TLabel", wraplength=500, justify="left").grid(row=4, column=1, columnspan=2, sticky="w", pady=(4, 0))
        self.vAutostart = tk.BooleanVar(value=I.autostart_enabled())
        self.cAutostart = ttk.Checkbutton(pc, text="Start with Windows (the camera then works without this window)",
                                          variable=self.vAutostart, command=self.autostart_changed)
        self.cAutostart.grid(row=5, column=0, columnspan=3, sticky="w", pady=(10, 0))
        if not I.running_installed():
            self.cAutostart.state(["disabled"])
        foot = ttk.Frame(pc, style="Plain.TFrame")
        foot.grid(row=6, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        self.bUninstall = ttk.Button(foot, text="Uninstall...", style="Small.TButton", command=self.uninstall)
        self.bUninstall.pack(side="right")
        if not I.is_installed():
            self.bUninstall.state(["disabled"])
        ttk.Label(foot, text=f"Settings and logs: {C.data_dir()}", style="CardHint.TLabel", wraplength=440,
                  justify="left").pack(side="left")

    def tab_log(self, logs):
        row = ttk.Frame(logs, style="Plain.TFrame")
        row.pack(fill="x", pady=(0, 8))
        ttk.Label(row, text="What the camera engine did, newest at the bottom.", style="CardHint.TLabel").pack(side="left")
        ttk.Button(row, text="Open the log folder", style="Small.TButton", command=self.open_logs).pack(side="right")
        self.tLog = self.text_box(logs, 10, scroll=True)

    def open_logs(self):
        folder = os.path.join(C.data_dir(), "logs")
        if os.path.isdir(folder):
            os.startfile(folder)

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

    def refresh(self, gen):
        if gen != self.gen:
            return   # (the window has been drawn again since: that drawing has its own)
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
            detail.append(f"Match {status['session'].upper()}" + (f" on {where}" if where else ""))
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
        self.root.after(1000, lambda: self.refresh(gen))

    def refresh_log(self, gen):
        if gen != self.gen:
            return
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
        self.root.after(2000, lambda: self.refresh_log(gen))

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

    def join_say(self, text, bad=False):
        self.lJoin.configure(text=text, style="CardBad.TLabel" if bad else "CardHint.TLabel")

    def start_game(self):
        """The button: Echo VR as a spectator of the fullest public Echo Combat match."""
        self.spectate(None)

    def join_match(self, _event=None, text=None):
        """The match named in the box (or in `text`): Echo VR as a spectator of that one."""
        if text is not None:
            self.vJoin.set(text)
        sid = match_id(self.vJoin.get())
        if not sid:
            self.join_say("That is not a match ID. It looks like 66BD0F45-BAB2-49E0-9FAF-9F4263E0F492 "
                          "(8, 4, 4, 4 and 12 letters and digits).", bad=True)
            self.eJoin.focus_set()
            return
        self.vJoin.set(sid)
        self.spectate(sid)

    def spectate(self, wanted):
        """Start Echo VR as a spectator: of the match `wanted` (its ID), or with None of the fullest public Echo
        Combat match. The list of matches is looked at first, on a thread of its own."""
        root = I.game_root(self.settings.get("game_dir"))
        if not root:
            messagebox.showwarning(C.APP_NAME, "Echo VR was not found. Pick its folder under Setup first.", parent=self.root)
            return
        status = C.read_status(self.port)
        if status and status.get("alive") and status.get("state") not in ("no_game", "starting", "stopped"):
            messagebox.showinfo(C.APP_NAME, "Echo VR is already running and the bot is with it.\n\nClose the game "
                                "first to watch another match.", parent=self.root)
            return
        if I.api_access() is False:
            I.set_api_access()
            self.refresh_pc()
        for button in (self.bGame, self.bJoin):
            button.state(["disabled"])
        self.join_say("Looking at the list of matches...")

        def work():
            if wanted is None:
                return find_match()
            label = list_matches().get(wanted)
            return (wanted, label) if label is not None else None

        def done(match, error):
            for button in (self.bGame, self.bJoin):
                button.state(["!disabled"])
            ask = None
            if error is not None:
                ask = (f"The list of matches could not be read ({error}).\n\n"
                       + ("Join that match anyway?" if wanted else "Start Echo VR as a spectator anyway?"))
            elif match is None:
                ask = ("That match is not in the list of matches that are on: it may be over, or private.\n\nTry to "
                       "join it anyway?" if wanted else
                       "No public Echo Combat match is on right now.\n\nStart Echo VR as a spectator anyway?")
            elif match[1].get("mode") != "echo_combat":
                ask = (f"That match is {MODES.get(match[1].get('mode'), 'not Echo Combat')}, not Echo Combat: the bot "
                       "leaves the camera to the game there.\n\nJoin it anyway?")
            if ask and not messagebox.askyesno(C.APP_NAME, ask, parent=self.root):
                self.join_say("Nothing was started.")
                return
            lobby = wanted or (match[0] if match else None)
            if self.launch(root, lobby):
                about = describe(match[1]) if match else ""
                self.join_say("Echo VR is starting" + (f" for match {lobby}" if lobby else "")
                              + (f" ({about})" if about else "") + ". It takes about a minute to be in the match.")

        self.in_thread(work, done)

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
            return False
        return True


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
    if not install_page:
        # for a shortcut that goes straight into a match: --spectate (the fullest one), --join <match ID>
        if "--join" in argv and argv.index("--join") + 1 < len(argv):
            wanted = argv[argv.index("--join") + 1]
            root.after(1500, lambda: app.join_match(text=wanted))
        elif "--spectate" in argv:
            root.after(1500, app.start_game)
    root.mainloop()
    return 0
