"""Camera director: decides what a spectator game shows while a match is being played.

The game's own spectator camera cut every ~7 s (median shot 2.6-4.5 s), had no player in view 12-22 % of the time and
missed 10-12 kills a match completely (measured on two replays, 2026-11-12). It cannot be tuned, and once the camera
has been set through the API the game never takes it back, so the recorder decides every view itself.

What can be shown:
  * the trail view of a player - a camera on the path that player has just flown, looking at the player and, as far
    as the player stays well inside the picture, at what the player is looking at or shooting at. Where a player's
    head has just been is the one place that is certainly open space and inside the map.
    The camera behaves like an operator on a leash, not like something bolted to the player: it starts at the place
    2.5-6 m back from which it looks most the way the player looks (not one the player's path bends away from: it
    went round something there), then STAYS where it is and only turns while the player is within LEASH metres
    with a clear line. It follows along the path when the player gets further away (keeping that distance, so a
    player flying steadily is followed steadily), comes nearer when the map model shows a wall on the line, and
    backs away the way the player came when the player comes too near. Where it cannot fly along the path (too
    far round, through its own player, across a gap) it stays while it still shows the player and cuts to a new
    place only when it does not. The path is averaged over about a metre, so the small movements of a head are
    not in the camera's movement.
  * the view from one of the game's own fixed cameras (map_geometry.STATIC_CAMERAS: where the level's makers put
    them and which way they look, found in 80 old replays per map) - only when the camera looks that way by design
    and has a clear line to at least STATIC_SEEN players of both teams. It stands still, aimed at the middle of the
    players it sees. Used most when many players are fighting in one place (CROWD).

Which one: every living player gets a score for what it is doing - enemies in a clear line and near (more when it
is aiming at one), damage dealt in the last seconds, a kill just made, being on the objective (the payload's live
position on Fission / Surge, the capture point on Dyson / Combustion). A view holds as much action as the scores of
the players that would be in its picture, nearer ones counting more. The view on screen is kept MIN_HOLD..MAX_HOLD
seconds; it is left earlier only when its player dies or leaves, or when another view holds much more. After a kill
the killer is kept, and a player that has just been killed stays on screen for DEATH_HOLD seconds. When the next
player can be seen well from where the camera already is, the camera turns to it instead of cutting.

Who is dead: a kill in last_kill (which gives the two players by name or as "playerid:N", see named()), or the
player's own death count (stats.deaths) going up, which comes about 0.8 s later. By name alone last_kill gives only
55 % of the players who then leave the map (192 of 351, 8 replays); the count finds 75 %, the rest are round
ends. A dead player's body stays where it fell for 6.7 s and its head and hands go on moving (they are the
player's, who is still wearing the headset), so nothing else in the frame tells a body from a player.

Why the camera is not simply placed where the map models say there is room (the first version, live in match
E7F3D560 on 2026-11-12): 3 of 12 screenshots were black and more were blocked. The models (the 3D replay viewer's)
have no ceilings and their objects are hollow, so "open" by them was above the roof, outside the map, or inside a
pillar. They are still used to guess whether a wall is between two players, or between a camera and a player.

Why not the game's "follow" view (camera_mode follow + a player number), which the game moves itself: checked on two
replays recorded while it was on (6E4D2F2E 02:50-02:56, 5F2D7FCB 02:59-03:01, 2026-11-12) - it does not stay on the
player it was given, and the number is neither the player's place in /session nor the playerid. It is only what the
recorder falls back on when there is nobody to aim at (follow is True), where any player will do.

Measured for this (12 replays): "velocity" is the head's velocity in m/s (1 deg, ratio 1.00); in the second before
a kill the killer's head points within 15 deg of the victim 66 % of the time, the gun 56 % once the gun hand's
forward is corrected by GUN (the hand's forward itself is 23 deg off), either 77 %, against 16 % for the other
enemies. Between two recorded frames (median 32 ms apart, a tenth of them 63 ms or more) a living player moves
0.07 m (median; 0.56 m at most in 99 % of them); 0.12 % of the moves are too far for flying (1.5-8 m in one frame:
the game correcting a player's position) - a trail has no length there and no camera is put between the two places.

Nothing here talks to the game: tick() is given a /session frame and leaves the wanted camera in `pose`.
"""
import bisect
import math

try:
    import map_geometry
except ImportError:  # the recorder still runs (no wall guesses, no fixed cameras, objective from the frame only)
    map_geometry = None

MAP_RADIUS = 150.0        # players further from the map's origin are not in it: the two war rooms where teams wait and
                          # the dead are kept are ~250 and ~280 m away, the celebration room 193 m (Dyson reaches 135 m)
ASPECT = 16 / 9           # the picture's width over its height
MIN_HOLD = 8.0            # a view is kept at least this long ...
HOT_HOLD = 4.0            # ... unless another holds much more, then at least this long
MAX_HOLD = 25.0           # ... and at most this long while nothing happens around its player
FIGHT_HOLD = 40.0         # ... or this long while that player keeps fighting
KILL_HOLD = 3.0           # the killer is kept this long after a kill
DEATH_HOLD = 1.2          # a player that has just been killed stays on screen this long
SIGHT_RANGE = 40.0        # enemies further away than this don't count as a fight
VIEW_RANGE = 35.0         # players further from a camera than this don't count as in its picture
SCORE_EVERY = 3           # ticks between looks at who is doing what and what could be shown (the wall checks are
                          # the costly part); the camera itself moves every tick
TRAIL_CANDIDATES = 4      # the trail views of this many of the busiest players are weighed against each other
DEAD_FOR = 9.0            # a killed player counts as dead this long if it is never seen leaving the map
RESPAWN_GRACE = 4.0       # a death counted this soon after a player came into the map is the one before it came
GUN = (0.94, -0.32, 0.12)  # where the gun points, in the gun hand's forward / up / left (see above)
AIM_FULL = math.cos(math.radians(8))    # aiming this close to an enemy counts fully ...
AIM_NONE = math.cos(math.radians(28))   # ... and from here on not at all

# The trail view
SEATS = (5.0, 4.5, 5.5, 4.0, 6.0, 3.5, 3.0, 2.5)  # metres from its player a new camera may be put: the one from
SEATS_NEAR = min(SEATS)                           # which it looks most the way the player looks, near SEAT_BEST
SEAT_BEST = 5.0           # the distance liked best (the player ~30 % of the picture's height) ...
SEAT_COST = 0.15          # ... and what a metre off it costs against looking the way the player looks (cosine)
SEAT_BEND = 1.2           # a place is not used when the player's path from it strays this far (metres) from the
                          # straight line to the player: it went round something that may be in the way
LEASH = (6.0, 5.0, 4.0, 3.2, 2.5)  # metres the player may get from the camera before the camera follows: the
                          # first of these whose place has a clear, straight line to the player
LEASH_SLACK = 0.4         # a camera standing still starts to follow when the player is this much further than that
LEASH_NEAR = 2.0          # nearer than this the camera backs away along the trail, to LEASH_NEAR + LEASH_BACK
LEASH_BACK = 1.2
NEAR_FOR = 1.5            # seconds its player may be right at the camera (flying past) before the camera is put
                          # somewhere else
NEARER_FOR = 2.0          # seconds the leash stays short once a wall has made it short (no to and fro)
STAY_FAR = 9.0            # a camera that is not on its player's trail stays where it is while the player is nearer
                          # than this with a clear line; when it has to move it cuts to a place on the trail
PARK_FAR = 16.0           # ... and with no such place it gives the view up when the player is further than this
BLOCKED_FOR = 0.4         # seconds a wall must have been on the camera's line before the camera moves for it
HOP = 1.5                 # the trail passing this near the camera again: the camera is on that newer part of it -
HOP_FADE = 1.2            # without moving: it stands that much beside the trail, less with every metre it then flies
TURN_TO = math.cos(math.radians(50))  # another player this near the way the camera looks is shown by turning to it
GLIDE = 1.5               # a new place this near the camera that looks much the same way (GLIDE_TURN): the
GLIDE_TURN = math.cos(math.radians(40))  # camera moves there instead of cutting (a cut would look like a fault)
TRAIL_STEP = 0.15         # a point of the trail every so many metres
TRAIL_KEEP = 45.0         # metres of path remembered per player
TRAIL_JUMP = 8.0          # a move this far between two ticks: the player is somewhere else, the trail starts again
TRAIL_GAP = 1.2           # a move this far that is too fast for flying (TRAIL_SPEED): a gap - the trail goes on
TRAIL_SPEED = 18.0        # but has no length there (players fly 11 m/s at most in 99 % of frames) - unless it is
LAG_MOST = 1.0            # along the player's flight and no further than the player flies in this many seconds
GAP_LEN = 0.001           # (the path length a gap is given, so that every point has its own)
SMOOTH = 0.3              # the camera's place is the average of the trail this far and twice this far each way
SPRING = 5.0              # how stiffly the camera goes to its place on the trail (1/s)
SPRING_REACH = 1.5        # ... pulled as if that place were never further off than this (metres): no jolt
CATCH_UP = 20.0           # metres a second the camera may fly along the trail to keep up with a player darting off
CUT_GAP = 12.0            # the camera's place on the trail this far from where it should be: cut there instead
PASS_NEAR = 1.2           # ... as when flying there would take it this near its own player (through it)
TRAIL_FOVY = 1.15         # vertical field of view of the trail view, radians (98 degrees across)
ZOOM_HEIGHT = 0.22        # ... narrower when the player is far, so that it stays this share of the picture's height
ZOOM_MOST = 0.5           # ... but not narrower than this
AIM_OFF = 0.45            # the camera aims at what its player looks at, but at most this angle (radians) off the
AIM_OFF_UP = 0.25         # player itself (less up and down), so that the player stays well inside the picture
AIM_TAU = 0.5             # seconds a change of that aim takes (a new enemy must not jerk the picture)
LOOK_AHEAD = 6.0          # with no enemy aimed at: the point this far along the player's line of sight

# The game's fixed cameras
STATIC_SEEN = 3           # players (of both teams) a fixed camera must have a clear line to
STATIC_RANGE = (5.0, 32.0)  # ... each this far from it
STATIC_COS = math.cos(math.radians(50))  # ... and within this of where its makers pointed it (unless it turns anyway)
STATIC_GAIN = 0.8         # a fixed camera is used when it holds this many times the action of the best trail view
CROWD = 4                 # ... or when it shows the crowd: this many players or more, of both teams, within
CROWD_RADIUS = 12.0       # CROWD_RADIUS of one of them, CROWD_FIGHTING of them fighting. Many people in one place
CROWD_FIGHTING = 2        # shooting or dying is what a fixed camera is for.
STATIC_EVERY = 5.0        # ... at most this often (seconds from the end of one to the next)
STATIC_HOLD = 8.0         # ... for this long,
STATIC_CROWD_HOLD = 20.0  # ... or this long while it shows the crowd
STATIC_FORGIVE = 3.0      # seconds it is kept with fewer players than it needs, while it has somebody in the picture
STATIC_FOVY = (0.45, 1.1)  # the narrowest and widest it zooms to hold the players it sees
STATIC_TAU = 1.0          # seconds its aim and zoom take to follow them
CAPTURE_HEIGHT = {"mpl_combat_dyson": -1.4, "mpl_combat_combustion": 2.9}  # y of the capture point (players while
                                                                          # their objective time rises: 803 / 980 samples)
PAYLOAD_RADIUS = 5.0


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _len(a):
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def _dist(a, b):
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def _cos(a, b):
    la, lb = _len(a), _len(b)
    if la < 1e-6 or lb < 1e-6:
        return 0.0
    return (a[0] * b[0] + a[1] * b[1] + a[2] * b[2]) / (la * lb)


def _unit(a):
    n = _len(a)
    return (a[0] / n, a[1] / n, a[2] / n) if n > 1e-9 else (0.0, 0.0, 1.0)


def level_left(forward, was=None):
    """The left of a camera that looks along the unit vector `forward` and has no roll: level, at right angles to it.
    `was`: its left before - kept when the camera looks nearly straight up or down, where left is undefined and
    working it out anew every time would spin the picture."""
    flat = math.hypot(forward[0], forward[2])
    if flat > 0.2 or was is None:
        if flat < 1e-6:
            return (1.0, 0.0, 0.0)
        return (forward[2] / flat, 0.0, -forward[0] / flat)  # up x forward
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


def look_quat(pos, target, left=None):
    """(qx, qy, qz, qw) for /camera_transform: a level camera at `pos` looking at `target` (x left, y up, z forward)."""
    f = _sub(target, pos)
    n = _len(f)
    if n < 1e-6:
        return 0.0, 0.0, 0.0, 1.0
    f = (f[0] / n, f[1] / n, f[2] / n)
    l = level_left(f, left)
    u = (f[1] * l[2] - f[2] * l[1], f[2] * l[0] - f[0] * l[2], f[0] * l[1] - f[1] * l[0])
    m = ((l[0], u[0], f[0]), (l[1], u[1], f[1]), (l[2], u[2], f[2]))
    tr = m[0][0] + m[1][1] + m[2][2]
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        return (m[2][1] - m[1][2]) / s, (m[0][2] - m[2][0]) / s, (m[1][0] - m[0][1]) / s, s / 4
    if m[0][0] > m[1][1] and m[0][0] > m[2][2]:
        s = math.sqrt(1.0 + m[0][0] - m[1][1] - m[2][2]) * 2
        return s / 4, (m[0][1] + m[1][0]) / s, (m[0][2] + m[2][0]) / s, (m[2][1] - m[1][2]) / s
    if m[1][1] > m[2][2]:
        s = math.sqrt(1.0 + m[1][1] - m[0][0] - m[2][2]) * 2
        return (m[0][1] + m[1][0]) / s, s / 4, (m[1][2] + m[2][1]) / s, (m[0][2] - m[2][0]) / s
    s = math.sqrt(1.0 + m[2][2] - m[0][0] - m[1][1]) * 2
    return (m[0][2] + m[2][0]) / s, (m[1][2] + m[2][1]) / s, s / 4, (m[1][0] - m[0][1]) / s


class Walls:
    """A guess at line of sight on one map, from the map models. Without a grid for the map every line is clear."""

    def __init__(self, map_name):
        g = map_geometry.grid(map_name) if map_geometry is not None else None
        self.ok = g is not None
        if self.ok:
            self.lo, self.shape, self.bits = g[0], g[1], g[2]
            self.cell = map_geometry.CELL

    def clear(self, a, b):
        """No wall on the straight line a -> b. The first and last 1.5 m are not looked at: players fight from the
        edge of cover, and the grid's cells are fatter than the walls (with 0.75 m only 76-90 % of real kills had a
        clear line killer -> victim; with 1.5 m 80-94 %, against 36-52 % for random enemy pairs)."""
        if not self.ok:
            return True
        d = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        n = int(_len(d) / (self.cell / 2))
        if n < 13:
            return True
        lo, cell, bits = self.lo, self.cell, self.bits
        sx, sy, sz = self.shape
        ax, ay, az = a[0] - lo[0], a[1] - lo[1], a[2] - lo[2]
        dx, dy, dz = d[0] / n, d[1] / n, d[2] / n
        for k in range(6, n - 5):
            ix, iy, iz = int((ax + dx * k) // cell), int((ay + dy * k) // cell), int((az + dz * k) // cell)
            if 0 <= ix < sx and 0 <= iy < sy and 0 <= iz < sz:
                i = (ix * sy + iy) * sz + iz
                if bits[i >> 3] & (0x80 >> (i & 7)):
                    return False
        return True


class Player:
    __slots__ = ("uid", "pid", "name", "team", "pos", "vel", "look", "gun", "damage", "deaths", "kills", "inmap",
                 "live", "score", "enemy", "aimed")

    def __init__(self, team, p):
        self.uid = str(p.get("userid"))
        self.pid = p.get("playerid")
        self.name = p.get("name") or ""
        self.team = team
        head = p.get("head") or {}
        self.pos = tuple(head.get("position") or (0.0, 0.0, 0.0))
        vel = p.get("velocity")
        self.vel = tuple(vel) if isinstance(vel, list) and len(vel) == 3 else (0.0, 0.0, 0.0)
        self.look = tuple(head.get("forward") or (0.0, 0.0, 1.0))
        lefty = str(p.get("Arm", "Right")).lower().startswith("l")
        hand = p.get("lhand" if lefty else "rhand") or {}
        f, u, l = hand.get("forward"), hand.get("up"), hand.get("left")
        if f and u and l and len(f) == 3 and len(u) == 3 and len(l) == 3:
            side = -GUN[2] if lefty else GUN[2]
            self.gun = tuple(GUN[0] * f[i] + GUN[1] * u[i] + side * l[i] for i in range(3))
        else:
            self.gun = self.look
        stats = p.get("stats") or {}
        self.damage = float(stats.get("damage") or 0.0)
        self.deaths = int(stats.get("deaths") or 0)
        self.kills = int(stats.get("kills") or 0)
        self.inmap = _len(self.pos) < MAP_RADIUS
        self.live = self.inmap
        self.score = 0.0
        self.enemy = None    # the enemy this player is most likely fighting
        self.aimed = False   # ... and whether it is aiming at it


def players_of(frame):
    out = []
    for ti, team in enumerate((frame.get("teams") or [])[:2]):
        for p in team.get("players") or []:
            pos = (p.get("head") or {}).get("position")
            if isinstance(pos, list) and len(pos) == 3:
                out.append(Player(ti, p))
    return out


def named(players, name):
    """The player that last_kill means by `name`, or None. It gives the player's name - or, when the stats plugin
    could not find the name (a third to two thirds of the kills of a match), "playerid:N": the low 16 bits of N are
    the player's playerid in /session, the rest counts how often that place has been given out (72 of 73 such kills
    in two matches were the player whose own count of deaths or kills went up just then)."""
    if not name:
        return None
    if name.startswith("playerid:"):
        try:
            pid = int(name[9:]) & 0xFFFF
        except ValueError:
            return None
        return next((p for p in players if p.pid == pid), None)
    return next((p for p in players if p.name == name), None)


class Trail:
    """The path one player has flown lately: points TRAIL_STEP apart with the length of path up to each. Where the
    player was moved further than it can fly in the time (a gap) the path has no length: the two points are two
    places with nothing known about what lies between them, and nothing is ever put between them."""
    __slots__ = ("pts", "cum", "gaps", "gen", "vel")

    def __init__(self):
        self.pts, self.cum, self.gaps, self.gen, self.vel = [], [], [], 0, (0.0, 0.0, 0.0)

    def clear(self):
        if self.pts:
            self.pts, self.cum, self.gaps = [], [], []
            self.gen += 1  # a camera that was on the old trail has nothing to stand on any more

    def add(self, pos, dt=0.0, vel=(0.0, 0.0, 0.0)):
        """The player is at `pos` now, flying at `vel`, `dt` seconds after the tick before."""
        flying = vel if _len(vel) > 1.5 else self.vel  # (in the frame of a jump the game gives no velocity)
        self.vel = vel
        if not self.pts:
            self.pts.append(pos)
            self.cum.append(0.0)
            return
        last = self.pts[-1]
        d = _dist(pos, last)
        if d > TRAIL_JUMP:
            self.clear()
            self.pts.append(pos)
            self.cum.append(0.0)
            return
        speed = _len(flying)
        if d > max(TRAIL_GAP, TRAIL_SPEED * dt) and not (
                speed > 1.5 and d < speed * LAG_MOST and _cos(flying, _sub(pos, last)) > 0.6):
            # Too far for the time and not along the way it is flying: its position was put right.
            # (Along its flight it is path like any other. A spectator game that cannot keep up shows every
            # player jumping ahead along its flight, by what it flies in 0.65 s, every 4.3 s - 111 such jumps in
            # the match recorded at 00:43 on 2026-11-12, when the recorder got 11 frames a second from the game.)
            self.pts.append(pos)
            self.cum.append(self.cum[-1] + GAP_LEN)
            self.gaps.append(self.cum[-1])
        elif d >= TRAIL_STEP:
            self.pts.append(pos)
            self.cum.append(self.cum[-1] + d)
        else:
            return
        if self.cum[-1] - self.cum[0] > TRAIL_KEEP + 10.0:
            # Forget the oldest part - but never the last place that is far enough away to put a camera: a
            # player who stays in one spot for minutes still moves a little, and all of its path would end up
            # within arm's reach of it.
            cut = bisect.bisect_left(self.cum, self.cum[-1] - TRAIL_KEEP)
            far = max(SEATS) + 0.5
            while cut > 0 and _dist(self.pts[cut], pos) < far:
                cut -= 1
            if len(self.pts) - cut > 4000:  # (minutes in one spot: the oldest of it goes all the same)
                cut = len(self.pts) - 3000
            del self.pts[:cut]
            del self.cum[:cut]
            while self.gaps and self.gaps[0] <= self.cum[0]:
                self.gaps.pop(0)

    def head(self, pos):
        """The path length at which the player, now at `pos`, is."""
        return self.cum[-1] + _dist(self.pts[-1], pos)

    def back(self, pos, d):
        """How far along the trail (path length) the first point back is that is `d` metres from `pos`, and that
        point - or (None, None) when the player has not come that far yet."""
        pts, cum = self.pts, self.cum
        near = _dist(pts[-1], pos) if pts else 0.0
        for i in range(len(pts) - 2, -1, -1):
            far = _dist(pts[i], pos)
            if far >= d:
                if cum[i + 1] - cum[i] < 0.01:  # a gap: one of its two ends, the near one if that is far enough
                    if near >= SEATS_NEAR:
                        return cum[i + 1], pts[i + 1]
                    return cum[i], pts[i]
                k = (far - d) / (far - near) if far - near > 1e-6 else 0.0  # between point i and i + 1
                k = min(1.0, max(0.0, k))
                a, b = pts[i], pts[i + 1]
                return (cum[i] + (cum[i + 1] - cum[i]) * k,
                        (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k))
            near = far
        return None, None

    def away(self, length, pos, d):
        """Going back along the trail from `length`: the path length of the first point that is `d` metres or
        more from `pos` - or None when the path does not lead that far away within 15 m of it."""
        cum, pts = self.cum, self.pts
        i = min(len(pts) - 1, bisect.bisect_right(cum, length) - 1)
        for k in range(i, -1, -1):
            if _dist(pts[k], pos) >= d:
                return cum[k]
            if length - cum[k] > 15.0:
                break
        return None

    def nearest(self, pos, lo, hi, within):
        """The path length of the newest point between the lengths lo and hi that is within `within` metres of
        `pos`, or None."""
        cum, pts = self.cum, self.pts
        w2 = within * within
        for i in range(min(len(pts) - 1, bisect.bisect_right(cum, hi) - 1), max(0, bisect.bisect_left(cum, lo)) - 1, -1):
            p = pts[i]
            if (p[0] - pos[0]) ** 2 + (p[1] - pos[1]) ** 2 + (p[2] - pos[2]) ** 2 <= w2:
                return cum[i]
        return None

    def passes(self, a, b, pos, within):
        """The trail between the path lengths a and b comes within `within` metres of `pos`."""
        if a > b:
            a, b = b, a
        return self.nearest(pos, a, b, within) is not None

    def gap(self, a, b):
        """The trail has a gap between the path lengths a and b."""
        if a > b:
            a, b = b, a
        i = bisect.bisect_right(self.gaps, a)
        return i < len(self.gaps) and self.gaps[i] <= b + GAP_LEN

    def bend(self, length, point, pos):
        """How far (metres) the path from `point` (at that path length) to the player at `pos` strays from the
        straight line between them."""
        pts = self.pts
        i = bisect.bisect_right(self.cum, length)
        line = _sub(pos, point)
        n = _len(line)
        if n < 1e-6 or i >= len(pts):
            return 0.0
        line = (line[0] / n, line[1] / n, line[2] / n)
        worst = 0.0
        step = max(1, (len(pts) - i) // 12)  # a dozen points of the stretch are enough
        for k in range(i, len(pts), step):
            v = _sub(pts[k], point)
            along = v[0] * line[0] + v[1] * line[1] + v[2] * line[2]
            off2 = v[0] * v[0] + v[1] * v[1] + v[2] * v[2] - along * along
            if off2 > worst:
                worst = off2
        return math.sqrt(max(0.0, worst))

    def at(self, length):
        """The point of the trail at that path length (inside a gap: the nearer of its two ends)."""
        pts, cum = self.pts, self.cum
        if len(pts) < 2:
            return pts[0] if pts else (0.0, 0.0, 0.0)
        i = min(len(pts) - 2, max(0, bisect.bisect_right(cum, length) - 1))
        a, b = pts[i], pts[i + 1]
        seg = cum[i + 1] - cum[i]
        if seg < 0.01:
            return b if length - cum[i] >= seg / 2 else a
        k = min(1.0, max(0.0, (length - cum[i]) / seg))
        return (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k)

    def smooth(self, length):
        """Where a camera at that path length stands - the trail there with the small movements of the player's
        head averaged out (over 4 x SMOOTH metres of path, never across a gap) - and the way the path runs."""
        lo, hi = self.cum[0], self.cum[-1]
        for g in self.gaps:  # (few)
            if g <= length + GAP_LEN / 2:
                lo = max(lo, g)
            else:
                hi = min(hi, g - GAP_LEN)
                break
        length = min(hi, max(lo, length))
        x = y = z = 0.0
        for k in (-2, -1, 0, 1, 2):
            p = self.at(min(hi, max(lo, length + k * SMOOTH)))
            x, y, z = x + p[0], y + p[1], z + p[2]
        a, b = self.at(max(lo, length - 2 * SMOOTH)), self.at(min(hi, length + 2 * SMOOTH))
        d = _sub(b, a)
        n = _len(d)
        return (x / 5, y / 5, z / 5), ((d[0] / n, d[1] / n, d[2] / n) if n > 1e-6 else (0.0, 0.0, 0.0))


def frame_of(way):
    """(left, up) of a level camera that looks along the unit vector `way`."""
    left = level_left(way)
    up = (way[1] * left[2] - way[2] * left[1], way[2] * left[0] - way[0] * left[2], way[0] * left[1] - way[1] * left[0])
    return left, up


def in_picture(to, way, left, up, tan_half):
    """A point `to` away from a camera (looking along `way`, with that left and up, tan of half its vertical field
    of view) is inside the picture, with a tenth of margin at the edges."""
    z = to[0] * way[0] + to[1] * way[1] + to[2] * way[2]
    if z <= 0.3:
        return False
    x = abs(to[0] * left[0] + to[1] * left[1] + to[2] * left[2]) / z
    y = abs(to[0] * up[0] + to[1] * up[1] + to[2] * up[2]) / z
    return y < tan_half * 0.9 and x < tan_half * ASPECT * 0.9


class Director:
    def __init__(self, log=None):
        self.log = log or (lambda msg: None)
        self.map = None
        self.walls = Walls(None)
        self.statics = []             # the game's own fixed cameras on this map: (x, y, z, lx, ly, lz, same way)
        self.fixed = True             # ... may be used (the caller's switch: trail views only when False)
        # The camera wanted right now, or None: (position, how fast it moves, point to look at, how fast that moves,
        # fovy, camera id - a new id means a cut -, time of the frame it was worked out from)
        self.pose = None
        self.follow = True            # nobody to aim at: the caller should show the game's follow view
        self.trails = {}              # uid -> Trail
        self.scores = {}              # uid -> (score, uid of the enemy it is fighting, aiming at it) from the last scoring
        self.dead = {}                # uid -> [killed at, seen out of the map since]
        self.tally = {}               # uid -> (deaths, kills) counted by the game, as last seen
        self.cameIn = {}              # uid -> when it was last seen coming into the map
        self.wasIn = {}               # uid -> it was in the map at the last tick
        self.view = None              # what is shown: ("trail", uid) or ("static", index in statics)
        self.viewSince = 0.0
        self.lockUntil = 0.0          # the view is kept at least until then (kill follow-through)
        self.subject = None           # uid of the player a trail view is about (None in a static view)
        # the camera of a trail view
        self.camPos = None            # where the camera is (None: nowhere yet - the next view starts with a cut)
        self.camWay = None            # ... and the way it looks
        self.camFrom = None           # what put it there: "trail" or "static"
        self.camTrail = None          # (uid, trail generation) of the trail it is on, or None: it stands off the trail
        self.camAt = 0.0              # its place on that trail (path length) ...
        self.camSpeed = 0.0           # ... and how fast it moves along it
        self.camOff = (0.0, 0.0, 0.0)  # ... and how far beside that place it stands (see HOP)
        self.wantWas = 0.0            # where on the trail it should have been at the last tick ...
        self.wantRate = 0.0           # ... and how fast that moves (eased)
        self.following = False        # the leash is taut: it is following its player along the trail
        self.blockedFor = 0.0         # seconds the map model has shown a wall between it and its player
        self.nearFor = 0.0            # seconds its player has been right at it (nearer than 0.7 x LEASH_NEAR)
        self.nearer = (0, 0.0)        # (which of LEASH at least, until when): after a wall made the leash short
        self.shortAt = 0.0            # when the leash was last made shorter
        self.camId = 0
        self.aim = None               # how far off its player the camera looks (towards what the player looks at), eased
        self.staticAim = None         # a static view's (point looked at, fovy), eased
        self.staticSeen = 0           # ... and how many players it had in the picture when last looked
        self.staticLost = None        # since when it has had too few
        self.staticWas = None         # the fixed camera that held most at the last look
        self.lastStatic = -1e9
        self.staticLooked = 0.0       # when the fixed cameras were last gone through
        self.lastShown = {}           # uid -> when a view of that player ended
        self.history = []             # (time, {uid: damage}) of the last seconds
        self.lastKill = None
        self.killAt = {}              # uid of a killer -> when
        self.live = []                # the living players of the last tick
        self.ticks = 0
        self.lastTick = None
        # how often what happened (for the log and the simulation): trail views, cuts, fixed-camera views, times
        # there was nothing to show, views had by turning, fixed-camera views for a crowd, times a wall made the
        # camera come nearer, and the cuts within one view by their reason
        self.counts = {"subjects": 0, "cameras": 0, "static": 0, "follow": 0, "turned": 0, "crowd": 0, "nearer": 0,
                       "cut: too far to fly": 0, "cut: through its player": 0, "cut: gap in the trail": 0,
                       "cut: off the trail": 0}

    def lost(self):
        """Somebody else moved the camera (the celebration room shots, the war rooms): start again at the next tick."""
        self.view, self.subject, self.pose, self.camTrail, self.follow = None, None, None, None, True
        self.camPos = self.camWay = self.camFrom = None
        for trail in self.trails.values():
            trail.clear()  # the players have been moved meanwhile

    # ---- who is doing something --------------------------------------------------------------------------

    def objective(self, frame):
        """((x, y, z), radius) of the payload / capture point, or (None, 0)."""
        payload = frame.get("payload")
        if isinstance(payload, dict) and isinstance(payload.get("pos"), list) and len(payload["pos"]) == 3:
            return tuple(payload["pos"]), PAYLOAD_RADIUS
        if map_geometry is not None:
            point = map_geometry.CAPTURE_POINTS.get(self.map)
            if point:
                return (point[0], CAPTURE_HEIGHT.get(self.map, 0.0), point[1]), point[2]
        return None, 0.0

    def score(self, players, live, objective, radius, frame, now):
        """How much each living player is doing: p.score, and whom it is fighting (p.enemy, p.aimed)."""
        self.history.append((now, {p.uid: p.damage for p in players}))
        while len(self.history) > 2 and now - self.history[0][0] > 2.5:
            self.history.pop(0)
        before = self.history[0][1]  # damage dealt up to 2.5 s ago
        sight = {}
        for p in live:
            fight, best = 0.0, 0.0
            p.enemy, p.aimed = None, False
            for e in live:
                if e.team == p.team:
                    continue
                to = _sub(e.pos, p.pos)
                d = _len(to)
                if d > SIGHT_RANGE:
                    continue
                key = (p.uid, e.uid) if p.uid < e.uid else (e.uid, p.uid)
                if key not in sight:
                    sight[key] = self.walls.clear(p.pos, e.pos)
                if not sight[key]:
                    continue
                aim = (max(_cos(p.look, to), _cos(p.gun, to)) - AIM_NONE) / (AIM_FULL - AIM_NONE)
                aim = min(1.0, max(0.0, aim))
                s = (1.0 - d / SIGHT_RANGE) * (0.4 + 1.6 * aim * aim)
                fight += s
                if s > best:
                    best, p.enemy, p.aimed = s, e, aim > 0.3
            s = best + 0.25 * min(2.0, fight - best)
            s += min(3.0, max(0.0, p.damage - before.get(p.uid, p.damage)) / 30.0)
            killed = self.killAt.get(p.uid)
            if killed is not None and now - killed < 3.5:
                s += 4.0 * (1.0 - (now - killed) / 3.5)
            if objective is not None and _dist(p.pos, objective) < radius + 1.0:
                s += 0.8 + (0.5 if frame.get("contested") else 0.0)
            p.score = s
        self.scores = {p.uid: (p.score, p.enemy.uid if p.enemy is not None else None, p.aimed) for p in live}

    # ---- the trail view of a player ----------------------------------------------------------------------

    def seat(self, p):
        """Where on player p's trail a new camera should be put: (path length, point) - the place 2.5-6 m back
        from which it looks most the way the player looks (so what the player looks at is in the picture), not too
        far from SEAT_BEST - or None when p has not flown far enough since it appeared to have a place behind it."""
        trail = self.trails.get(p.uid)
        if trail is None or len(trail.pts) < 2:
            return None
        best, bestScore, nearest = None, -1e9, None
        for d in SEATS:
            at, point = trail.back(p.pos, d)
            if at is None:
                continue
            if nearest is None or d < nearest[0]:
                nearest = (d, at, point)
            if not self.walls.clear(point, p.pos):
                continue  # (only lines longer than 3.25 m are looked at: shorter ones along the path are open)
            # Did the player fly straight from there to here? If its path bends away from the straight line, it
            # went round something, and that something may be in the line of sight: a nearer place is better.
            if trail.bend(at, point, p.pos) > SEAT_BEND:
                continue
            s = _cos(p.look, _sub(p.pos, point)) - SEAT_COST * abs(d - SEAT_BEST)
            if s > bestScore:
                best, bestScore = (at, point), s
        if best is None and nearest is not None:
            best = nearest[1:]  # every place is doubtful: the nearest one (the shortest line) it is
        return best

    def leash(self, p, trail, dist, now):
        """Where the camera goes when it follows player p: (which of LEASH, path length) - the place LEASH[0]
        behind the player; nearer once the map model has shown a wall on the camera's own line for BLOCKED_FOR
        seconds: the first shorter one, nearer than the camera is, whose place has a clear line (the shortest
        always has: lines under 3.25 m are not looked at). It then stays short for NEARER_FOR seconds. None when
        the player has not flown even the shortest of them."""
        last = len(LEASH) - 1
        i = self.nearer[0] if now < self.nearer[1] else 0
        if self.blockedFor > BLOCKED_FOR and now - self.shortAt > 1.0:
            k = i
            while k < last:
                if LEASH[k] <= dist - 0.3:  # (nearer than the camera is already)
                    at, point = trail.back(p.pos, LEASH[k])
                    if at is not None and self.walls.clear(point, p.pos):
                        break
                k += 1
            i, self.nearer, self.shortAt = k, (k, now + NEARER_FOR), now
            self.counts["nearer"] += 1
        elif now >= self.nearer[1]:
            self.nearer = (0, 0.0)
        while i <= last:
            at, _ = trail.back(p.pos, LEASH[i])
            if at is not None:
                return i, at
            i += 1
        return None

    def sees(self, pos, p, far):
        """A camera at `pos` shows player p well enough to stay there: not too near, not further than `far`, no
        wall on the line by the map model."""
        d = _dist(pos, p.pos)
        return LEASH_NEAR <= d <= far and self.walls.clear(pos, p.pos)

    def turns_to(self, p):
        """The camera can show player p from where it stands by turning a little (no cut): it is a trail camera,
        sees p well, and p is within TURN_TO of the way it looks."""
        return (self.camPos is not None and self.camFrom == "trail" and self.camWay is not None
                and self.sees(self.camPos, p, LEASH[0] + 1.0)
                and _cos(self.camWay, _sub(p.pos, self.camPos)) >= TURN_TO)

    def spot(self, p, current):
        """Where the camera would stand to show player p: where it is now when it is p's own or can turn to p,
        else the best place on p's trail. None: nowhere."""
        if (current and self.camPos is not None and self.camFrom == "trail") or self.turns_to(p):
            return self.camPos
        seat = self.seat(p)
        return seat[1] if seat is not None else None

    def crowd(self, live):
        """The players of the biggest fight in one place - CROWD or more, of both teams, within CROWD_RADIUS of one
        of them, CROWD_FIGHTING of them fighting - as a set of uids, or None."""
        best = None
        for p in live:
            near = [q for q in live if _dist(p.pos, q.pos) < CROWD_RADIUS]
            if (len(near) >= CROWD and (best is None or len(near) > len(best)) and len({q.team for q in near}) == 2
                    and sum(1 for q in near if q.aimed or q.score >= 1.0) >= CROWD_FIGHTING):
                best = near
        return {q.uid for q in best} if best else None

    def aim_off(self, pos, p):
        """Where a camera at `pos` should look when it shows player p, as an offset from p: at what p is looking at
        or shooting at - the enemy it aims at, else the point ahead along its line of sight - but no further off p
        itself than AIM_OFF (less up and down: the picture is wider than high), so that p stays well inside."""
        toP = _sub(p.pos, pos)
        reach = max(1.0, _len(toP))
        enemy = p.enemy
        if enemy is not None and enemy.live and p.aimed:
            target = enemy.pos
        else:
            target = (p.pos[0] + p.look[0] * LOOK_AHEAD, p.pos[1] + p.look[1] * LOOK_AHEAD,
                      p.pos[2] + p.look[2] * LOOK_AHEAD)
        a, b = _unit(toP), _unit(_sub(target, pos))
        b = _unit((b[0], a[1] + max(-AIM_OFF_UP, min(AIM_OFF_UP, b[1] - a[1])), b[2]))
        c = max(-1.0, min(1.0, a[0] * b[0] + a[1] * b[1] + a[2] * b[2]))
        angle = math.acos(c)
        if c < -0.5:
            way = a  # it looks back past the camera: nothing to turn towards
        elif angle > AIM_OFF:
            k = AIM_OFF / angle
            way = _unit((a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k))
        else:
            way = b
        return (pos[0] + way[0] * reach - p.pos[0], pos[1] + way[1] * reach - p.pos[1],
                pos[2] + way[2] * reach - p.pos[2])

    def trail_holds(self, p, pos, live, weight):
        """How much action the trail view of player p from a camera at `pos` would hold: p itself, and everybody
        else who would be in the picture with a clear line from the camera - nearer ones count more, the enemy p
        is aiming at most."""
        off = self.aim_off(pos, p)
        way = _unit((p.pos[0] + off[0] - pos[0], p.pos[1] + off[1] - pos[1], p.pos[2] + off[2] - pos[2]))
        left, up = frame_of(way)
        tan_half = math.tan(TRAIL_FOVY / 2)
        total = weight[p.uid] + 0.5
        for q in live:
            if q is p:
                continue
            to = _sub(q.pos, pos)
            d = _len(to)
            if d > VIEW_RANGE or not in_picture(to, way, left, up, tan_half) or not self.walls.clear(pos, q.pos):
                continue
            total += weight[q.uid] * min(1.0, max(0.25, 12.0 / d))
            if q is p.enemy and p.aimed:
                total += 1.0  # the shooter and the one shot at together: the kill happens in the picture
        shown = self.lastShown.get(p.uid)
        if shown is not None and self.view != ("trail", p.uid):
            total -= 0.3 * max(0.0, 1.0 - (self.lastTick - shown) / 30.0)  # somebody else for a change
        return total

    # ---- the view from one of the game's fixed cameras ---------------------------------------------------

    def static_holds(self, index, live, weight, crowd=None):
        """What the game's fixed camera `index` would show: (how much action, point to look at, fovy, players in
        the picture, it shows the crowd) - or None when it cannot see STATIC_SEEN players of both teams. A player
        counts when it is in range, the camera looks its way by design, and the line to it is clear by the map
        model. `crowd`: the players of the biggest fight (see crowd()) - a camera that sees STATIC_SEEN of them,
        of both teams, shows it."""
        cam = self.statics[index]
        pos = cam[:3]
        seen = []
        for p in live:
            to = _sub(p.pos, pos)
            d = _len(to)
            if not STATIC_RANGE[0] <= d <= STATIC_RANGE[1]:
                continue
            if cam[6] > 0.6 and _cos(cam[3:6], to) < STATIC_COS:
                continue  # it does not look that way (a camera that turns with the players anyway may)
            seen.append((p, d))
        if len(seen) < STATIC_SEEN or len({p.team for p, _ in seen}) < 2:
            return None
        seen = [(p, d) for p, d in seen if self.walls.clear(pos, p.pos)]
        if len(seen) < STATIC_SEEN or len({p.team for p, _ in seen}) < 2:
            return None
        total = sum(weight[p.uid] for p, _ in seen)
        aim = tuple(sum(weight[p.uid] * p.pos[i] for p, _ in seen) / total for i in range(3))
        way = _unit(_sub(aim, pos))
        left, up = frame_of(way)
        need = 0.0  # tan of half the vertical field of view that holds them all
        for p, _ in seen:
            to = _sub(p.pos, pos)
            z = to[0] * way[0] + to[1] * way[1] + to[2] * way[2]
            if z > 0.3:
                need = max(need, abs(to[0] * up[0] + to[1] * up[1] + to[2] * up[2]) / z,
                           abs(to[0] * left[0] + to[1] * left[1] + to[2] * left[2]) / z / ASPECT)
        fovy = max(STATIC_FOVY[0], min(STATIC_FOVY[1], 2.0 * math.atan(need * 1.35 + 0.08)))
        holds = sum(weight[p.uid] * min(1.0, max(0.25, 12.0 / d)) for p, d in seen)
        of = [p for p, _ in seen if crowd and p.uid in crowd]
        shows = len(of) >= STATIC_SEEN and len({p.team for p in of}) == 2
        if shows:
            holds *= 1.5  # many people in one place, fighting: what a fixed camera is for
        return holds, aim, fovy, len(seen), shows

    def static_sees(self, index, live):
        """The game's fixed camera `index` has somebody in range, the way it looks, with a clear line."""
        cam = self.statics[index]
        pos = cam[:3]
        for p in live:
            to = _sub(p.pos, pos)
            if (STATIC_RANGE[0] <= _len(to) <= STATIC_RANGE[1] and not (cam[6] > 0.6 and _cos(cam[3:6], to) < STATIC_COS)
                    and self.walls.clear(pos, p.pos)):
                return True
        return False

    def best_static(self, live, weight, crowd=None):
        """(how much action, index, point to look at, fovy, players seen, it shows the crowd) of the fixed camera
        that would hold the most action, or None."""
        best = None
        for index in range(len(self.statics)):
            got = self.static_holds(index, live, weight, crowd)
            if got is not None and (best is None or got[0] > best[0]):
                best = (got[0], index) + got[1:]
        return best

    # ---- choosing ----------------------------------------------------------------------------------------

    def show(self, view, now, lock=0.0):
        if self.view is not None and self.view[0] == "trail":
            self.lastShown[self.view[1]] = now
        self.view, self.viewSince, self.lockUntil = view, now, now + lock
        self.subject = view[1] if view is not None and view[0] == "trail" else None
        if view is not None:
            self.counts["subjects" if view[0] == "trail" else "static"] += 1

    def choose(self, live, byUid, now):
        """Look at what could be shown and change the view when something else holds clearly more action (or the
        view has been on long enough, or cannot go on)."""
        weight = {p.uid: 0.25 + min(2.5, max(0.0, p.score)) for p in live}
        ranked = sorted(live, key=lambda p: -p.score)
        current = byUid.get(self.subject) if self.view is not None and self.view[0] == "trail" else None
        trails = []  # (how much action, player) of the trail views that can be had: the busiest players' ...
        for p in ranked:
            if len(trails) >= TRAIL_CANDIDATES and p is not current:
                continue  # ... and always the one on screen
            pos = self.spot(p, p is current)
            if pos is not None:
                trails.append((self.trail_holds(p, pos, live, weight), p))
        trails.sort(key=lambda t: -t[0])
        age = now - self.viewSince
        crowd = self.crowd(live) if self.statics and self.fixed else None

        if self.view is not None and self.view[0] == "static":
            got = self.static_holds(self.view[1], live, weight, crowd) if self.fixed else None
            if not self.fixed:
                age = 1e9  # (switched off while one was on: it ends now)
            self.staticSeen = got[3] if got is not None else 0
            if got is not None:
                self.staticLost = None
            elif self.staticLost is None:
                self.staticLost = now
            hold = STATIC_CROWD_HOLD if got is not None and got[4] else STATIC_HOLD  # longer while it shows the crowd
            # It goes on (its aim follows in static_camera). Too few players for it is forgiven for a second - for
            # STATIC_FORGIVE seconds while somebody is still in its picture: a cut after two seconds is worse.
            if age < hold and (got is not None or now - self.staticLost < 1.0
                               or (now - self.staticLost < STATIC_FORGIVE and self.static_sees(self.view[1], live))):
                return
            if trails or got is None:
                self.lastStatic = now
                self.show(("trail", trails[0][1].uid) if trails else None, now)
            return

        held = next((t for t in trails if current is not None and t[1] is current), None)
        if held is None:
            # first view, or the player shown died / left / was moved: the trail view that holds most
            self.show(("trail", trails[0][1].uid) if trails else None, now)
            return
        if now < self.lockUntil:
            return
        mine = held[0] * 1.25 + 0.3  # the view on screen is worth a little more than a new one
        # One of the game's fixed cameras: when it would hold about as much of the action as the best trail view
        # or more, or sees a crowd fighting whatever any trail view holds.
        if (self.statics and self.fixed and age >= HOT_HOLD and now - self.lastStatic >= STATIC_EVERY
                and now - self.staticLooked >= 1.0):
            self.staticLooked = now
            good = lambda got: got is not None and (got[4] or got[0] >= STATIC_GAIN * trails[0][0])  # noqa: E731
            # The camera found at the last look, a second ago, if it is still good (no chance views, and no
            # waiting for ever while two cameras take turns at being the best) - else the best one, for next time.
            was = self.static_holds(self.staticWas, live, weight, crowd) if self.staticWas is not None else None
            if good(was):
                index, self.staticAim, self.staticSeen, self.staticLost, self.staticWas = self.staticWas, None, was[3], None, None
                if was[4]:
                    self.counts["crowd"] += 1
                self.show(("static", index), now)
                return
            best = self.best_static(live, weight, crowd)
            self.staticWas = best[1] if best is not None and good(best[:1] + best[2:]) else None
        other = next((t for t in trails if t[1] is not current), None)
        if other is None:
            return
        if ((age >= HOT_HOLD and other[0] >= 2.2 * mine + 1.5) or (age >= MIN_HOLD and other[0] >= 1.3 * mine + 0.5)
                or age >= (FIGHT_HOLD if current.score >= 2.0 else MAX_HOLD)):
            self.show(("trail", other[1].uid), now)

    # ---- one tick ----------------------------------------------------------------------------------------

    def tick(self, frame, now):
        mapName = frame.get("map_name")
        if mapName != self.map:
            self.map, self.walls = mapName, Walls(mapName)
            cams = getattr(map_geometry, "STATIC_CAMERAS", {}).get(mapName, ()) if map_geometry is not None else ()
            # (a camera that looks exactly along +z is not one of the level's: it is where the game's camera
            # stands before it has been given anything to show)
            self.statics = [tuple(c) for c in cams if len(c) >= 7 and not (abs(c[3]) < 0.01 and abs(c[4]) < 0.01)]
        players = players_of(frame)
        since = min(3.0, max(0.001, now - self.lastTick)) if self.lastTick is not None else 1.0 / 30
        dt = min(0.2, since)
        self.lastTick = now
        self.ticks += 1

        # Kills: the killer is worth watching, the killed is dead although its body stays where it fell for 6.7 s.
        # last_kill names only about half of them; the players' own counts of deaths and kills find the rest.
        kill = frame.get("last_kill")
        if isinstance(kill, dict):
            if self.lastKill is not None and kill != self.lastKill:
                killer, victim = named(players, kill.get("killer")), named(players, kill.get("killed"))
                if killer is not None:
                    self.killed(killer.uid, now)
                if victim is not None and victim.uid not in self.dead:
                    self.dead[victim.uid] = [now, False]
            self.lastKill = kill
        for p in players:
            if p.inmap and not self.wasIn.get(p.uid):
                self.cameIn[p.uid] = now
            self.wasIn[p.uid] = p.inmap
            was = self.tally.get(p.uid)
            if was is not None:
                if (p.deaths > was[0] and p.inmap and p.uid not in self.dead
                        and now - self.cameIn.get(p.uid, -1e9) > RESPAWN_GRACE):
                    self.dead[p.uid] = [now, False]
                if p.kills > was[1] and now - self.killAt.get(p.uid, -1e9) > 2.0:
                    self.killed(p.uid, now)
            self.tally[p.uid] = (p.deaths, p.kills)
            d = self.dead.get(p.uid)
            if d is not None:
                if not p.inmap:
                    d[1] = True  # moved out of the map: alive again when it is back
                elif d[1] or now - d[0] > DEAD_FOR:
                    del self.dead[p.uid]
                    d = None
            p.live = p.inmap and d is None
            trail = self.trails.get(p.uid)
            if trail is None:
                trail = self.trails[p.uid] = Trail()
            if p.live:
                trail.add(p.pos, since, p.vel)
            elif not p.inmap or now - d[0] > DEATH_HOLD:
                trail.clear()  # (a body just fallen keeps its trail: the camera may still be on it)
        if self.ticks % 900 == 0:  # players who left the match
            here = {p.uid for p in players}
            for known in (self.trails, self.tally, self.cameIn, self.wasIn, self.lastShown, self.killAt):
                for uid in [u for u in known if u not in here]:
                    del known[uid]

        live = [p for p in players if p.live]
        self.live = live  # (for the simulation: the players as the director sees them)
        if not live:
            self.no_view()
            return
        byUid = {p.uid: p for p in live}
        objective, radius = self.objective(frame)

        # The player on screen has just been killed: the view stays on it for a moment (nothing is chosen).
        fallen = None
        if self.view is not None and self.view[0] == "trail" and self.view[1] not in byUid:
            d = self.dead.get(self.view[1])
            if d is not None and now - d[0] <= DEATH_HOLD and self.camPos is not None:
                fallen = next((p for p in players if p.uid == self.view[1] and p.inmap), None)

        going = self.view is not None and (self.view[0] == "static" or self.view[1] in byUid)
        was = self.view
        if self.ticks % SCORE_EVERY == 1 or (not going and fallen is None):
            self.score(players, live, objective, radius, frame, now)
            if fallen is None:
                self.choose(live, byUid, now)
        else:
            for p in live:
                s = self.scores.get(p.uid)
                if s is not None:
                    p.score, p.enemy, p.aimed = s[0], byUid.get(s[1]), s[2]

        for again in (False, True):
            if self.view is None:
                break
            if self.view[0] == "static":
                self.static_camera(live, dt, now, self.view != was)
            else:
                subject = fallen if fallen is not None and fallen.uid == self.view[1] else byUid[self.view[1]]
                self.trail_camera(subject, dt, now, self.view != was)
            if self.view is not None or again:
                break
            # it could not be shown after all: something else, at once
            was = None
            self.choose(live, byUid, now)
        if self.view is None:
            # nobody has flown far enough to be trailed (a round has just begun): the game's follow view
            if not self.follow:
                self.counts["follow"] += 1
            self.no_view()
            return
        self.follow = False

    def killed(self, uid, now):
        """Player `uid` has just made a kill."""
        self.killAt[uid] = now
        if self.subject == uid:
            self.lockUntil = max(self.lockUntil, now + KILL_HOLD)  # stay on the killer

    def no_view(self):
        self.pose, self.follow = None, True
        self.view = self.subject = None
        self.camPos = self.camWay = self.camFrom = self.camTrail = None

    def cut(self):
        self.camId += 1
        self.counts["cameras"] += 1

    def place(self, trail, key, at, subject):
        """Put the camera on its player's trail at the path length `at`. A cut - unless that is right next to
        where the camera is and looks much the same way: then it simply moves there."""
        pos = trail.smooth(at)[0]
        old, way = self.camPos, self.camWay
        self.camTrail, self.camAt, self.camSpeed, self.camOff = key, at, 0.0, (0.0, 0.0, 0.0)
        self.wantWas, self.wantRate, self.following, self.blockedFor, self.nearFor = at, 0.0, False, 0.0, 0.0
        if (old is None or way is None or _dist(old, pos) > GLIDE
                or _cos(way, _sub(subject.pos, pos)) < GLIDE_TURN):
            self.aim = None
            self.cut()
        self.camPos, self.camFrom = pos, "trail"

    def trail_camera(self, subject, dt, now, changed):
        """The camera of a trail view: on its player's own path, standing still while the player is within the
        leash with a clear line, following, coming nearer or backing away along the path when not."""
        trail = self.trails[subject.uid]
        key = (subject.uid, trail.gen)
        P = subject.pos
        usable = len(trail.pts) >= 2
        if changed:
            # A new view. From where the camera is, if that shows the player well: it turns, no cut.
            if self.turns_to(subject):
                self.camTrail, self.camSpeed, self.following, self.blockedFor, self.nearFor = None, 0.0, False, 0.0, 0.0
                self.aim = None
                self.counts["turned"] += 1
            else:
                seat = self.seat(subject)
                if seat is None:
                    self.view = None
                    return
                self.place(trail, key, seat[0], subject)
            self.nearer = (0, 0.0)
        elif self.camPos is None:
            self.view = None
            return
        C = self.camPos
        dist = _dist(C, P)
        self.blockedFor = 0.0 if self.walls.clear(C, P) else self.blockedFor + dt
        self.nearFor = self.nearFor + dt if dist < LEASH_NEAR * 0.7 else 0.0
        on = self.camTrail == key and usable
        # The camera's place on the trail may be beside the trail (camOff): it is taken on to a part of the trail
        # that passes close by without being moved, and comes onto the trail itself as it next flies along it.
        if not on and usable:
            # not on this player's trail (it came here for another player, or the trail has started again): on it
            # as soon as it passes close by
            at = trail.nearest(C, trail.cum[0], trail.head(P) - LEASH_NEAR, HOP)
            if at is not None:
                self.camTrail, self.camAt, self.camSpeed, on = key, at, 0.0, True
                self.wantWas, self.wantRate, self.following = at, 0.0, False
                self.camOff = _sub(C, trail.smooth(at)[0])
        elif on and self.ticks % 5 == 0:
            # the player has come round again and its newer path passes close by: the camera is on that part
            at = trail.nearest(C, self.camAt + 2.5, trail.head(P) - LEASH_NEAR, HOP)
            if at is not None:
                self.camAt = self.wantWas = at
                self.camOff = _sub(C, trail.smooth(at)[0])

        vel = (0.0, 0.0, 0.0)
        if on:
            want = self.camAt
            leash = self.leash(subject, trail, dist, now)
            if dist < LEASH_NEAR:
                # too near: back the way the player came (a player coming back along its own path is led by the
                # camera) - when that leads nowhere it stays: the player flies past
                back = trail.away(self.camAt, P, LEASH_NEAR + LEASH_BACK)
                want = back if back is not None else self.camAt
                self.following = False
            elif leash is not None:
                reach, target = LEASH[leash[0]], max(leash[1], self.camAt)
                if self.following:
                    want = target
                    if dist <= reach and target - self.camAt < 0.1 and abs(self.camSpeed) < 0.15:
                        self.following = False  # it has come to rest within the leash: it stays until that is taut again
                elif dist > reach + LEASH_SLACK:
                    want, self.following = target, True
            far = abs(want - self.camAt) > CUT_GAP
            gap = not far and trail.gap(self.camAt, want)
            placed = False
            if (far or gap or (want - self.camAt > 2.0 and trail.passes(self.camAt, want, P, PASS_NEAR))
                    or self.nearFor >= NEAR_FOR):
                # It cannot fly there: too far along the path (the player has been about for a while and now
                # leaves), across a gap in the trail (a player whose position jumps: nothing is known about what
                # lies between), or the way there leads through its own player. While it still shows the player
                # well from where it stands, it stays and turns (a player flying right past it is in the picture
                # all the same); only when it does not, a cut to a new place.
                if self.nearFor < NEAR_FOR and dist <= STAY_FAR and self.blockedFor <= BLOCKED_FOR:
                    want, self.following = self.camAt, False
                else:
                    self.counts["cut: too far to fly" if far else "cut: gap in the trail" if gap
                                else "cut: through its player"] += 1
                    seat = self.seat(subject)
                    self.place(trail, key, seat[0] if seat is not None else want, subject)
                    C, placed = self.camPos, True
            if not placed:
                # Go where it should be and as fast as that moves: no lag behind a player flying steadily, no jerk.
                # (A step in where it should be - the leash made shorter, backing away - is not a speed, and the
                # pull towards a place far off is that of one SPRING_REACH away: it sets off gently.)
                step = want - self.wantWas
                if abs(step) <= 0.6:
                    rate = max(-CATCH_UP, min(CATCH_UP, step / dt))
                    self.wantRate += (rate - self.wantRate) * (1.0 - math.exp(-dt / 0.2))
                self.wantWas = want
                pull = max(-SPRING_REACH, min(SPRING_REACH, want - self.camAt))
                self.camSpeed += (SPRING * SPRING * pull + 2.0 * SPRING * (self.wantRate - self.camSpeed)) * dt
                self.camSpeed = max(-CATCH_UP, min(CATCH_UP, self.camSpeed))
                was = self.camAt
                self.camAt += self.camSpeed * dt
                if trail.gap(was, self.camAt):  # (it has run on past where it should be, into a gap: not across it)
                    self.camAt, self.camSpeed = was, 0.0
            head = trail.head(P)
            if self.camAt > head - LEASH_NEAR * 0.8:  # never closer along the path than this
                self.camAt, self.camSpeed = head - LEASH_NEAR * 0.8, min(self.camSpeed, _len(subject.vel))
            if self.camAt < trail.cum[0]:
                self.camAt, self.camSpeed = trail.cum[0], max(self.camSpeed, 0.0)
            pos, along = trail.smooth(self.camAt)
            if not placed:
                k = math.exp(-abs(self.camSpeed) * dt / HOP_FADE)
                self.camOff = (self.camOff[0] * k, self.camOff[1] * k, self.camOff[2] * k)
                pos = (pos[0] + self.camOff[0], pos[1] + self.camOff[1], pos[2] + self.camOff[2])
                if _dist(pos, C) > max(1.0, 2.0 * abs(self.camSpeed) * dt + 0.5):
                    self.aim = None
                    self.counts["cut: gap in the trail"] += 1
                    self.cut()  # (across a gap in the trail: there, not through whatever lies between)
            vel = (along[0] * self.camSpeed, along[1] * self.camSpeed, along[2] * self.camSpeed)
            C = pos
        elif dist > STAY_FAR or self.nearFor >= NEAR_FOR or self.blockedFor > BLOCKED_FOR:
            # It stands off the trail and has to move: to a place on the trail (a cut). With no such place yet (the
            # trail has only just begun) it stays while the player is in sight at all.
            seat = self.seat(subject) if usable else None
            if seat is not None:
                self.counts["cut: off the trail"] += 1
                self.place(trail, key, seat[0], subject)
                C = self.camPos
            elif dist > PARK_FAR or self.blockedFor > 2.0:
                self.view = None
                return
        self.camPos = C

        wanted = self.aim_off(C, subject)
        if self.aim is None:
            self.aim = wanted
        else:
            e = 1.0 - math.exp(-dt / AIM_TAU)
            self.aim = tuple(self.aim[i] + (wanted[i] - self.aim[i]) * e for i in range(3))
        focus = (P[0] + self.aim[0], P[1] + self.aim[1], P[2] + self.aim[2])
        self.camWay = _unit(_sub(focus, C))
        fovy = min(TRAIL_FOVY, max(ZOOM_MOST, 2.0 * math.atan(1.8 / (2.0 * ZOOM_HEIGHT * max(1.0, _dist(C, P))))))
        self.pose = (C, vel, focus, subject.vel, fovy, self.camId, now)

    def static_camera(self, live, dt, now, changed):
        """One of the game's fixed cameras: it stands still and looks at the middle of the players it sees, wide
        enough to hold them. Where it looks and how wide follow the players slowly."""
        index = self.view[1]
        if changed:
            self.staticAim = None
            self.cut()
        weight = {p.uid: 0.25 + min(2.5, max(0.0, p.score)) for p in live}
        got = self.static_holds(index, live, weight) if self.staticAim is None or self.ticks % SCORE_EVERY == 1 else None
        if got is not None:
            if self.staticAim is None:
                self.staticAim = (got[1], got[2])
            else:
                e = 1.0 - math.exp(-SCORE_EVERY * dt / STATIC_TAU)
                aim, fovy = self.staticAim
                self.staticAim = (tuple(aim[i] + (got[1][i] - aim[i]) * e for i in range(3)), fovy + (got[2] - fovy) * e)
        if self.staticAim is None:
            self.view = None  # (nobody there for it any more)
            return
        still = (0.0, 0.0, 0.0)
        pos = self.statics[index][:3]
        self.camPos, self.camFrom, self.camTrail = pos, "static", None
        self.camWay = _unit(_sub(self.staticAim[0], pos))
        self.pose = (pos, still, self.staticAim[0], still, self.staticAim[1], self.camId, now)
