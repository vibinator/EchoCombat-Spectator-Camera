# How the camera decides what to show

This page is about the camera inside Echo Combat Spectator Bot: what it shows, how well it does, how it talks to
the game, and where its limits are. To install and use the bot, see the [README](../README.md).

The camera is the one the ECRanked recorder uses, which records and streams public Echo Combat matches. Its code
is written there and copied into the folder [`camera`](../camera) here, unchanged, so it is the same camera.

## What it shows

* **During play: the action.** Every living player gets a score for what it is doing (enemies in a clear line, aim,
  damage dealt, a kill just made, being on the payload or the capture point). Every view that could be shown is
  weighed by the scores of the players that would be in its picture, and the best is held 8-25 s (a killer 3 s longer,
  a player just killed 1.2 s). Three kinds of view:
  * the **view of a player, from behind it**: a camera 3-6 m behind the way the player faces, up to 60 degrees to
    either side, a little above, at a place players' heads have been in many saved matches (`map_free.py`: half-metre
    cubes visited in 20 of the 28,000 replays it was made from; a line of sight must pass through cubes visited in 8,
    and show no wall by the map models). Of those places it prefers the ones whose picture holds more of the other
    players who are fighting, and it aims part of the way from what its player aims at to the middle of that fight.
    It stays where it is while that is nearly as good as the best place (a head looking about does not swing it),
    flies to a better one in a straight line through such cubes - the line to its player swinging round no faster
    than 60 degrees a second, so its player stays in the picture - and cuts when there is no such line or the new
    place is more than 120 degrees round its player.
  * where no such place is known, the **trail view**: a camera on the path that player has just flown - where a
    player's head has just been is certainly open space inside the map. It behaves like an operator on a leash: it
    starts 2.5-6 m back, at the place from which it looks most the way the player looks, then stands still and only
    turns while the player is within 6 m with a clear line. It follows along the path when the player gets further
    away, comes nearer when a wall is on the line, and backs away the way the player came when the player comes too
    near. It aims at what the player is looking at or shooting at, as far as the player stays well inside the
    picture.
  * one of the **game's own fixed cameras** (the places the game's camera stood still in 80 old replays per map,
    with the direction their makers pointed them): when it has a clear line to three or more players of both teams
    and holds about as much of the action as the best trail view - or shows a crowd: four or more players of both
    teams close together, fighting. It stays up to 20 s on a crowd.
* **War rooms.** Before a match and between rounds everybody is in the two war rooms, 250 m outside the map. A camera
  of its own stands still there, 5-14 m from the middle of one room's players and a little above them, at a place
  players have been, turned and zoomed to hold them; it shows one room for 12 s, then the other, and moves within a
  room only when it no longer holds most of its players. Where it finds no such place it gives the camera to the
  game's follow view, which slides about behind one player.
* **Celebration room.** When the match is over: the players in front of the scoreboard for 6 s, then the scores close
  up, with the game's overlay switched off (on payload maps the "TEAM WINNER" banner would cover the board).

Each part can be switched off under **Camera** in the bot's window.

## How well it does

Measured in the recorder by running the camera over saved matches frame by frame and comparing what it would have
shown with what the game's own camera showed in the same match. On the two fullest matches of each map (8 matches,
9-10 players, 506 kills):

| | game's camera | this camera |
|---|---|---|
| kills with the killer or the victim in the picture | 74 % | 85 % |
| kills with both in the picture | 49 % | 64 % |
| a cut | every 11-17 s, a tenth of its shots under half a second | every 8 s, median shot 6-8 s |

The game's camera is judged more generously there (anybody within 50 degrees of the middle of its picture counts),
and whether a wall is in the way is a guess from the map models for both. That table is of the trail view alone
(2026-11-12). With the view from behind the player (2026-11-13), over 32 saved matches: the camera is behind its
player (within 60 degrees of the way it faces) 83 % of the time where the trail view was 57 %, in front of it 7 %
where it was 25 %; kills with the killer or the victim in the picture 90 %, both 72 %; of the players who are
fighting, 62 % are in the picture; a cut every 6.8 s; nobody in the picture for 0.4 s or more about once in ten
minutes. On the strips of pictures of its first live match the recorder's owner marked 35 of 39 as right. These are
numbers from saved matches, not a judgement of the picture: see "Limits".

## How the camera is set

The game's API on its `-httpport` (6721 unless given):

* `POST /camera_mode {"mode": "api"}` hands the camera over; `POST /camera_transform {px, py, pz, qx, qy, qz, qw, fovy}`
  places it. `fovy` is the vertical field of view in radians and must be sent, or the picture is an extreme zoom.
  Axes: x left, y up, z forward. `GET` on these routes answers 501.
* `{"mode": "follow", "num": n}` is the game's own third-person view of a player. It cannot be directed: it does not
  stay on the player it is given, and `n` is neither the player's place in `/session` nor its `playerid`.
* `POST /ui_visibility {"enabled": false}` switches the game's overlay off.
* The game looks at its connections as each of its frames begins: it takes the requests that have come and answers
  each one to two frames after it arrived. So one request at a time reaches every second frame only (a game drawing
  32 frames a second then takes a new camera 16 times a second, and the picture judders), and a request that arrives
  just as a frame begins is used in that frame or the next, a toss-up. The sender (`CameraLink` in
  `spectator_camera.py`) therefore sends on six connections in turn, two requests for every frame of the game - 0.2
  and 0.7 of a frame after the game's answers came, both worked out for the middle of the frame that begins next.
  It turns like a camera on a tripod (round, and up or down), eased, never faster than 80 degrees a second and never
  steeper than 75 degrees.
* The game never takes its camera back by itself. When the bot lets go it puts the game into its own follow view.

`/session` in Echo Combat gives every player's head, hands and velocity 30 times a second, and where the game's
camera is (`player.vr_position`). Who has just been killed (`last_kill`) and the per-player `stats` come from the
[combat_api](https://github.com/Dualgame/combat_api) stats plugin; without it the camera still works but cannot tell
a player from the body it leaves behind for 6.7 s.

## The four files

| File in [`camera`](../camera) | What it is |
|---|---|
| `spectator_camera.py` | The sender (`CameraLink`), the celebration room and war room handling, and a loop that reads `/session`. |
| `camera_director.py` | Decides what to show during play. Talks to nothing: `Director.tick(frame, now)` is given a `/session` frame and leaves the wanted camera in `pose`. |
| `map_geometry.py` | Data: a wall grid per map (0.5 m cells), the game's fixed cameras, payload routes, capture points. |
| `map_free.py` | Data: per map, the half-metre cubes players' heads have been in (in the map, and in its two war rooms) - where the camera may stand and see through. |

The camera needs these four and nothing else: no saved matches and no other data. The tests of the camera code
and the scripts that make the two data files from saved matches are in the recorder, not here
(see [developing.md](developing.md), "Updating the camera").

## Limits

* **The map models are open shells.** They have no ceilings and their objects are hollow, so a camera is never
  placed where they show open space. They are only used to guess whether a wall is between two points known to be
  inside the map, and that guess is wrong for 6-20 % of real kill lines.
* **Where players have been is no wall model either.** Half-metre cubes cannot see a thin wall, and players fly
  through doors that are shut at other times; on 32 pictures labelled by hand it found none of the five that were
  blocked. It says only that a place is inside the map.
* **A game that cannot keep up** (several games on one PC, or a slow PC) shows every player jumping ahead along its
  flight every few seconds. That is in the game's own picture; no camera hides it.
* **Frame rates.** Against a stand-in for the game at 30, 32 and 60 frames a second no frame in which the camera
  was moving went without a new camera. A game drawing many more frames than 60 a second has not been tried.
* On Dyson the map model stops at x = +-66 m while players reach +-105 m: no wall guesses out there.
* `map_geometry.py` is derived from Echo VR's maps (Ready At Dawn / Meta) by way of the
  [3D replay viewer](https://github.com/vibinator/EchoCombat-Replay-Stats)'s models.
