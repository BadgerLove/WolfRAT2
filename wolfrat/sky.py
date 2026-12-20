"""Sky colours: fog, horizon, sunlight, sky light, ground light, lightning
colour and the light inside buildings (ceiling + floor) for a running match
(Dale, 2026-10-09; proven in game 2026-10-05; indoors proven 2026-10-15).

How it gets to the players
--------------------------
Joint Ops already has mission-script actions for every colour (``fogcolor``,
``skyfogcolor``, ``sun``, ``sky``, ``ground``, ``lightning``, ``ceiling``,
``floor``), but on a stock
server they never reach the players and the day/night tables overwrite them
62 times a second.  Two things fix that, and WolfRAT needs both:

* a **sky-colour server exe** (and the same patch on the players' clients)
  that broadcasts those actions and holds a colour against day/night; and
* the **sky block** in the server's ``server.wac`` - a few lines that run the
  colour actions when WolfRAT asks.  WolfRAT asks the same way it asks for
  lightning: script variables are plain memory, so it writes the colours into
  G214-G237 (LOOK_SLOTS), the fade into G243 and a command number into G248.  The script
  runs once a second, does the command and puts G248 back to 0.
* The **sky dome** (the open sky, the glow round the sun, the clouds: TAC
  #121, 2026-12-20) has six more actions (``skybase`` ... ``cloudedge``,
  full scale) in G196-G213.  They exist only in the TAC DLL with #121, so the
  block only gets those lines on a server whose DLL has it
  (server_has_sky_dome), and loses them again if it goes; elsewhere the six
  show as not available.

So everything here is one command per second at most.  A whole scene is ONE
command (110), which is why a scene fades in all at once.

Things that are true of the game and shaped this file
-----------------------------------------------------
* Fog and horizon are **half scale**: the engine doubles them when it draws.
  Everything WolfRAT shows is the colour players see; fog and horizon are
  halved on the way out.  Sun, sky and ground are full scale.
* Any value over 255 on fog, horizon, sun, sky or ground = back to the map's
  own colour (999 by convention).  That snaps; it does not fade.
* Lightning, ceiling and floor have NO "back to the map": the game stores
  whatever it is given until the map changes (day/night never touches them).
  WolfRAT writes the map's own colour back for "off": lightning as read
  before WolfRAT first changed it, ceiling and floor from the copy of the
  map's .env values the game never changes.  Ceiling and floor light the inside of buildings
  (Dale saw purple rooms on 2026-10-15); stock maps have dim greys there.
* A map change puts every colour back to the map's own on its own.
* Players who join later miss a colour that was sent before they came, so
  WolfRAT sends the current look again when the player count goes up, and
  every RESEND_SECONDS while one is showing (no fade: nothing moves for the
  players who already have it).
* After a map load the script sits still until a player is connected, so a
  command can wait in G248 a long time.  Never write a new one over it.
"""

from __future__ import annotations

import os
import re
import struct
import time
from dataclasses import dataclass, field, replace
from typing import Callable, Iterable, Optional

# --------------------------------------------------------------------------
# Memory map (same exe build as weather.FINGERPRINT)
# --------------------------------------------------------------------------

G_BASE = 0x00C6BA40                 # WAC global G<n> lives at G_BASE + 4n


def g_address(n: int) -> int:
    return G_BASE + 4 * n


COMMAND_SLOT = 248                  # G248: what WolfRAT wants; the script resets it to 0
FADE_SLOT = 243                     # G243: fade seconds for the command
LOOK_FIRST_SLOT = 220               # G220..G237: the first 6 colours x R, G, B
SINGLE_SLOTS = (240, 241, 242)      # G240..G242: one colour (commands 101-109)

CMD_LOOK = 110                      # the whole look from G220-G237
CMD_ALL_OFF = 99                    # fog, horizon, sun, sky, ground back to the map
# Our own ping (96 -> 95).  The 2026-10-05 TEST block answered 98 -> 97 but
# knows nothing of 110, so its answer must not count as ours.
CMD_PING, CMD_PONG = 96, 95
CMD_FREE = (0, CMD_PONG, 97)        # G248 values that mean "nothing waiting"
PING_TIMEOUT = 5.0                  # seconds, with a player on the server

OFF = 999                           # "the map's own colour" for the held blocks

LIGHTNING_COLOUR = 0x026C646C       # packed 0xRRGGBB, written by the `lightning` action
CEILING_COLOUR = 0x026C6470         # indoor light from above, packed 0xRRGGBB (`ceiling`)
FLOOR_COLOUR = 0x026C64D8           # indoor light from below, packed 0xRRGGBB (`floor`)
# The map's own ceiling/floor as its .env set them.  The `ceiling`/`floor`
# actions never write these (they set +0x2C and fade the block), so they stay
# true all map long - even when WolfRAT is restarted with coloured rooms showing.
CEILING_MAP_OWN = 0x026C6498        # g_EnvCeilingColorTarget
FLOOR_MAP_OWN = 0x026C6500          # g_EnvFloorColorTarget
ACTION_TABLE = 0x0082D290           # WAC action table, 44-byte entries, kind byte first
ACTION_SIZE = 44
BROADCAST_KIND = 0x0C               # kind byte of an action the server sends to players
# A sky-colour server exe broadcasts these (stock = 0x04, server only).
SKY_ACTIONS = (("fogcolor", 136), ("skyfogcolor", 138), ("sun", 130), ("sky", 131),
               ("ground", 132), ("lightning", 122))

RESEND_SECONDS = 30
DEFAULT_FADE = 3
MAX_MINUTES = 240
DEMO_STEP_SECONDS = 8
DEMO_FADE = 3


@dataclass(frozen=True)
class Element:
    key: str
    label: str
    help: str
    half_scale: bool
    action: str
    dome: bool = False              # the sky dome itself: needs TAC #121 (see DOME_KEYS)


ELEMENTS = (
    Element("fog", "Fog", "The fog itself - the colour things fade into in the distance.",
            True, "fogcolor"),
    Element("horizon", "Horizon", "The band of sky along the horizon.", True, "skyfogcolor"),
    Element("sun", "Sunlight", "Sunlight on the ground, buildings and players.", False, "sun"),
    Element("sky", "Sky light", "Light from above - strongest in shadows and on shaded sides.",
            False, "sky"),
    Element("ground", "Ground light", "Light bouncing up from the ground: a glow on walls "
            "and undersides.", False, "ground"),
    Element("ceiling", "Indoors: ceiling", "Light from above inside buildings and under "
            "roofs.", False, "ceiling"),
    Element("floor", "Indoors: floor", "Light from below inside buildings: floors and the "
            "bottom of walls.", False, "floor"),
    Element("lightning", "Lightning", "The colour of a lightning flash. Shows best when the "
            "scene is dark.", False, "lightning"),
    # The sky dome itself (TAC #121, 2026-12-20): the open sky, the glow round
    # the sun and the clouds.  Full scale, 999 = back to the map's own.  Only
    # on a server (and players' PCs) with the TAC DLL that has #121.
    Element("skybase", "Sky (away from sun)", "The open sky overhead and on the side away "
            "from the sun.", False, "skybase", True),
    Element("skybright", "Sky (sun side)", "The sky on the sun's side - the big glow at "
            "sunset.", False, "skybright", True),
    Element("skyhighlight", "Glow round the sun", "The bright patch of sky right round the "
            "sun.", False, "skyhighlight", True),
    Element("cloudbase", "Clouds", "The clouds themselves.", False, "cloudbase", True),
    Element("cloudhighlight", "Clouds near the sun", "Light on the clouds close to the sun. "
            "Maps keep it dark; a little goes a long way.", False, "cloudhighlight", True),
    Element("cloudedge", "Cloud edges", "The thin rims of the clouds further from the sun.",
            False, "cloudedge", True),
)
ELEMENT_KEYS = tuple(e.key for e in ELEMENTS)
DOME_KEYS = tuple(e.key for e in ELEMENTS if e.dome)
# The six only reach the players with the TAC DLL that has #121, on the server
# AND on their PCs.  Said in these words wherever they cannot be used.
DOME_NEEDS = "needs the TAC DLL with sky colours (#121) on the server and players' PCs"
BASE_HELD_KEYS = ("fog", "horizon", "sun", "sky", "ground")
HELD_KEYS = BASE_HELD_KEYS + DOME_KEYS      # a value over 255 = back to the map
# No "back to the map" for these: WolfRAT reads the map's own and sends it back.
# Lightning has no untouched copy (the action writes the map's value itself),
# so it is read before WolfRAT first changes it; ceiling/floor have one.
HOME_ADDRESS = {"lightning": LIGHTNING_COLOUR, "ceiling": CEILING_MAP_OWN, "floor": FLOOR_MAP_OWN}
PLAIN_KEYS = tuple(HOME_ADDRESS)

# ---- the map's OWN colours (2026-12-20, DM-EPSTEIN white-out) -------------
# A map's own script can set colours (DM-EPSTEIN.WAC: fogcolor/skyfogcolor
# 90,30,10, sun 20,10,15, ceiling 20,5,5, cloud 100,0,100).  999 means "time of
# day again" (the .env), NOT "the map": WolfRAT's "back to normal" wiped those
# script colours and Epstein went near-white with a 4x sun.  So WolfRAT notes
# the map's own colours on the server while nothing of its own is showing and
# sends THOSE back instead of 999 / the .env copy.
# Each colour block is 13 dwords: +0x28 parsed (the .env value), +0x2C fade
# target, both packed 0x00RRGGBB.
# * The WAC handlers write ONLY the fade target: WacCmd_Sun 0x4EDCD0 ->
#   0x26C65A0, WacCmd_Sky 0x4EDD00 -> 0x26C6608, WacCmd_Ground 0x4EDD60 ->
#   0x26C663C, WacCmd_Ceiling 0x4EDDC0 -> 0x26C649C, WacCmd_Floor 0x4EDDF0 ->
#   0x26C6504, WacCmd_FogColor 0x4EDE40 -> 0x26C6538, WacCmd_SkyFogColor
#   0x4EDE70 -> 0x26C656C (kong.c 231374-231475; value = r<<16 | g<<8 | b).
# * Environment_ComputeTimeOfDayColors 0x57DE40 writes current, fade target
#   AND parsed with the same value for fog, horizon, sun, sky, ground and the
#   six dome blocks every tick (kong.c 350473-350533); the TAC DLL's hold skips
#   that for a block a script set (fog-color.md).  So for a held block,
#   target != parsed = a script set it and it is being held.
# * Environment_SnapStateToTargets 0x57D1E0 (map load) sets every target =
#   parsed (kong.c 349635-349652): a fresh map has nothing recorded.
# * Ceiling / floor are not rewritten per tick: target = the script's colour
#   if it set one, else the .env's (parsed).
# Fog and horizon targets are the HALF-scale values the script gave
# (fogcolor(90,30,10) draws 180,60,20), the same units sent_value() sends, so
# they go back exactly as read.  The six dome blocks: spec page
# 'Sky Dome Colours (TAC 121)' (skybase 0x26C66B0 ... cloudedge 0x26C67B4).
# Lightning keeps its own way (read before WolfRAT first changes it).
MAP_OWN_BLOCKS = {
    "ceiling": 0x026C6470, "floor": 0x026C64D8, "fog": 0x026C650C, "horizon": 0x026C6540,
    "sun": 0x026C6574, "sky": 0x026C65DC, "ground": 0x026C6610,
    "skybase": 0x026C66B0, "skybright": 0x026C66E4, "skyhighlight": 0x026C6718,
    "cloudbase": 0x026C674C, "cloudhighlight": 0x026C6780, "cloudedge": 0x026C67B4,
}
BLOCK_PARSED = 0x28
BLOCK_TARGET = 0x2C
MAP_OWN_FIRST = min(MAP_OWN_BLOCKS.values())                  # one read covers all 13
MAP_OWN_SIZE = max(MAP_OWN_BLOCKS.values()) + 0x34 - MAP_OWN_FIRST
# after our own look is taken off, wait this long before reading again (the
# script answers once a second; the next time-of-day tick rewrites the block)
RECORD_SETTLE = 2.0


def read_map_own(memory) -> dict:
    """The colours the map's own script has set, read only: {key: (r, g, b)}
    in the units the script uses (fog/horizon half scale).  A held block whose
    fade target equals its parsed value is the time of day's (not listed);
    ceiling/floor are listed only when they differ from the .env's.  Raises on
    a read error."""
    data = bytes(memory.read(MAP_OWN_FIRST, MAP_OWN_SIZE))
    if len(data) != MAP_OWN_SIZE:
        raise ValueError("short read")
    found = {}
    for key, block in MAP_OWN_BLOCKS.items():
        at = block - MAP_OWN_FIRST
        parsed, target = struct.unpack_from("<II", data, at + BLOCK_PARSED)
        if (target & 0xFFFFFF) != (parsed & 0xFFFFFF):
            found[key] = unpack_rgb(target)
    return found
# First G of each colour in a whole look (command 110).  The first six keep the
# 2026-10-09 slots; ceiling and floor came later and sit just below them.
LOOK_SLOTS = {"fog": 220, "horizon": 223, "sun": 226, "sky": 229, "ground": 232,
              "lightning": 235, "ceiling": 214, "floor": 217,
              # the sky dome (#121): G196-G213, free in every map WAC and in the
              # live server.wac (checked 2026-12-20)
              "skybase": 196, "skybright": 199, "skyhighlight": 202, "cloudbase": 205,
              "cloudhighlight": 208, "cloudedge": 211}

RGB = tuple  # (r, g, b), 0..255 each, as players see it


# --------------------------------------------------------------------------
# Looks (scenes)
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Look:
    """What each element should be.  A missing element = the map's own colour."""

    colours: dict = field(default_factory=dict)      # element key -> (r, g, b) as seen
    fade: int = DEFAULT_FADE

    def is_empty(self) -> bool:
        return not any(self.colours.get(k) is not None for k in ELEMENT_KEYS)

    def to_json(self) -> dict:
        return {"colours": {k: to_hex(v) for k, v in self.colours.items() if v is not None},
                "fade": int(self.fade)}

    @classmethod
    def from_json(cls, data) -> "Look":
        if not isinstance(data, dict):
            return cls()
        colours = {}
        for key, value in (data.get("colours") or {}).items():
            rgb = parse_colour(value) if isinstance(value, str) else None
            if key in ELEMENT_KEYS and rgb is not None:
                colours[key] = rgb
        return cls(colours, clamp(int(data.get("fade", DEFAULT_FADE) or 0), 0, 60))


@dataclass(frozen=True)
class Scene:
    key: str            # what a mod types: "!sky bloodmoon"
    label: str          # what the page and the chat show: "Blood Moon"
    look: Look
    builtin: bool = True


def _scene(key, label, fade=DEFAULT_FADE, **colours) -> Scene:
    return Scene(key, label, Look({k: tuple(v) for k, v in colours.items()}, fade))


# The first six are the 2026-10-05 scenes exactly as Dale saw them (fog and
# horizon doubled back to what is drawn; sun/sky/ground were sent at the
# values below).  Zombie is his green sky light + black fog from the showcase,
# with the green sun/ground and purple rooms he picked live on 2026-10-15.
# The rest are new on 2026-10-09 and unseen in game - tune them on the page.
# Indoor colours (ceiling/floor) on the other scenes are new on 2026-10-15 and
# unseen in game; the natural-looking scenes keep the map's own rooms.
BUILTIN_SCENES = (
    _scene("zombie", "Zombie", fog=(0, 0, 0), horizon=(0, 0, 0), sun=(50, 110, 50),
           sky=(40, 220, 60), ground=(10, 40, 10), ceiling=(100, 30, 130), floor=(40, 10, 55),
           lightning=(120, 255, 80)),
    _scene("bloodmoon", "Blood Moon", fog=(180, 20, 20), horizon=(220, 30, 30), sun=(100, 30, 30),
           sky=(60, 10, 10), ground=(40, 5, 5), ceiling=(110, 15, 15), floor=(45, 5, 5),
           lightning=(255, 0, 0)),
    _scene("toxic", "Toxic", fog=(60, 180, 40), horizon=(80, 220, 60), sun=(70, 110, 40),
           sky=(20, 60, 15), ground=(15, 40, 10), ceiling=(60, 120, 30), floor=(20, 50, 10),
           lightning=(60, 255, 40)),
    _scene("arctic", "Arctic", fog=(200, 230, 254), horizon=(220, 240, 254), sun=(90, 105, 127),
           sky=(70, 85, 110), ground=(60, 70, 90)),
    _scene("sandstorm", "Sandstorm", fog=(240, 170, 80), horizon=(250, 190, 100),
           sun=(120, 95, 60), sky=(80, 60, 30), ground=(60, 45, 20)),
    _scene("night", "Night", fog=(10, 16, 50), horizon=(16, 24, 70), sun=(15, 20, 45),
           sky=(8, 10, 30), ground=(4, 5, 15), ceiling=(15, 20, 45), floor=(5, 8, 20)),
    _scene("inferno", "Inferno", fog=(240, 100, 10), horizon=(254, 140, 20), sun=(127, 70, 20),
           sky=(90, 30, 5), ground=(100, 30, 0), ceiling=(130, 60, 15), floor=(70, 20, 0),
           lightning=(255, 120, 0)),
    _scene("golden", "Golden Hour", fog=(230, 160, 90), horizon=(255, 170, 80),
           sun=(255, 180, 110), sky=(120, 90, 70), ground=(90, 60, 40)),
    _scene("dawn", "Dawn", fog=(200, 150, 170), horizon=(255, 180, 150), sun=(255, 200, 170),
           sky=(110, 100, 140), ground=(70, 60, 80)),
    _scene("dusk", "Dusk", fog=(70, 50, 110), horizon=(140, 70, 120), sun=(150, 90, 120),
           sky=(50, 40, 90), ground=(30, 25, 50)),
    _scene("eclipse", "Eclipse", fog=(20, 15, 20), horizon=(255, 140, 40), sun=(40, 30, 30),
           sky=(20, 20, 30), ground=(10, 8, 10), ceiling=(30, 20, 20), floor=(15, 10, 10),
           lightning=(255, 200, 120)),
    _scene("mars", "Mars", fog=(190, 90, 50), horizon=(220, 120, 70), sun=(230, 140, 100),
           sky=(110, 50, 30), ground=(90, 40, 20)),
    _scene("alien", "Alien", fog=(110, 30, 150), horizon=(160, 60, 220), sun=(150, 90, 220),
           sky=(60, 200, 180), ground=(80, 20, 100), ceiling=(40, 140, 130), floor=(60, 15, 90),
           lightning=(180, 60, 255)),
    _scene("underwater", "Underwater", fog=(10, 70, 90), horizon=(20, 110, 130),
           sun=(60, 150, 170), sky=(20, 80, 110), ground=(10, 50, 60), ceiling=(30, 100, 120),
           floor=(10, 40, 50)),
    _scene("haunted", "Haunted", fog=(90, 70, 120), horizon=(60, 50, 90), sun=(90, 90, 120),
           sky=(60, 40, 90), ground=(40, 120, 60), ceiling=(50, 120, 70), floor=(40, 20, 60),
           lightning=(180, 120, 255)),
    _scene("aurora", "Aurora", fog=(10, 40, 50), horizon=(40, 200, 150), sun=(60, 90, 140),
           sky=(30, 160, 120), ground=(20, 40, 60), ceiling=(30, 110, 90), floor=(15, 30, 50),
           lightning=(80, 255, 200)),
    _scene("storm", "Storm Front", fog=(70, 80, 95), horizon=(90, 100, 115), sun=(110, 115, 130),
           sky=(60, 70, 85), ground=(40, 45, 55), lightning=(200, 220, 255)),
    _scene("winter", "Nuclear Winter", fog=(150, 150, 140), horizon=(170, 165, 150),
           sun=(140, 140, 130), sky=(90, 90, 90), ground=(60, 60, 55)),
    _scene("smog", "Smog", fog=(130, 110, 70), horizon=(150, 130, 90), sun=(170, 150, 110),
           sky=(90, 80, 60), ground=(60, 50, 35)),
    _scene("jungle", "Jungle Mist", fog=(110, 140, 100), horizon=(140, 170, 130),
           sun=(190, 210, 160), sky=(80, 110, 70), ground=(50, 70, 40)),
    _scene("ghost", "Ghost", fog=(230, 230, 240), horizon=(240, 240, 250), sun=(220, 220, 235),
           sky=(180, 180, 200), ground=(150, 150, 170), ceiling=(120, 120, 140),
           floor=(70, 70, 90)),
    _scene("matrix", "Matrix", fog=(0, 60, 10), horizon=(0, 120, 30), sun=(60, 200, 80),
           sky=(0, 120, 30), ground=(0, 60, 10), ceiling=(0, 120, 30), floor=(0, 50, 10),
           lightning=(0, 255, 60)),
    _scene("synthwave", "Synthwave", fog=(120, 20, 120), horizon=(255, 60, 180), sun=(255, 80, 200),
           sky=(40, 200, 255), ground=(120, 0, 160), ceiling=(150, 30, 130), floor=(20, 60, 120),
           lightning=(255, 40, 200)),
    # Wild west, for Silver Creek (2026-10-15).  Sundown Showdown was seen live by
    # Dale; the other three are unseen.
    _scene("sundownshowdown", "Sundown Showdown", fog=(200, 100, 60), horizon=(255, 140, 60),
           sun=(255, 150, 80), sky=(80, 50, 90), ground=(100, 45, 30), ceiling=(180, 120, 60),
           floor=(80, 40, 30), lightning=(255, 220, 180)),
    _scene("sepiatintype", "Sepia Tintype", fog=(160, 128, 96), horizon=(200, 164, 120),
           sun=(210, 180, 140), sky=(110, 90, 65), ground=(90, 70, 48), ceiling=(140, 110, 70),
           floor=(60, 45, 30)),
    _scene("highnoon", "High Noon", fog=(230, 210, 170), horizon=(255, 240, 200),
           sun=(255, 240, 210), sky=(160, 140, 110), ground=(140, 110, 70), ceiling=(110, 90, 60),
           floor=(70, 50, 32)),
    _scene("ghosttown", "Ghost Town", fog=(140, 140, 120), horizon=(170, 160, 140),
           sun=(160, 160, 140), sky=(80, 90, 80), ground=(60, 60, 50), ceiling=(90, 100, 80),
           floor=(40, 40, 32)),
)

# The sky dome for every scene (TAC #121, 2026-12-20, tmp/sky-dome/scenes.md):
# skybase, skybright, skyhighlight, cloudbase, cloudhighlight, cloudedge,
# full scale.  Unseen in game: tune them on the page once Dale has looked.
_DOME_COLOURS = {
    "zombie": ((5, 15, 5), (30, 110, 30), (120, 255, 80), (15, 35, 15), (20, 60, 20),
               (90, 200, 70)),
    "bloodmoon": ((25, 0, 0), (150, 10, 10), (255, 60, 30), (50, 8, 8), (40, 5, 5),
                  (200, 40, 30)),
    "toxic": ((20, 50, 10), (90, 190, 40), (200, 255, 80), (60, 110, 30), (30, 60, 10),
              (150, 230, 70)),
    "arctic": ((120, 160, 210), (200, 225, 250), (255, 255, 255), (210, 225, 240), (40, 45, 55),
               (240, 248, 255)),
    "sandstorm": ((150, 100, 50), (230, 170, 90), (255, 220, 150), (190, 140, 80), (60, 40, 15),
                  (240, 190, 110)),
    "night": ((2, 4, 14), (20, 30, 70), (60, 70, 110), (12, 14, 28), (30, 34, 50), (50, 60, 90)),
    "inferno": ((60, 10, 0), (230, 80, 0), (255, 200, 40), (80, 25, 5), (90, 30, 0),
                (255, 120, 20)),
    "golden": ((60, 90, 150), (240, 150, 60), (255, 210, 120), (200, 150, 110), (80, 50, 20),
               (255, 190, 110)),
    "dawn": ((60, 60, 120), (240, 150, 150), (255, 210, 170), (170, 130, 160), (70, 40, 40),
             (255, 190, 170)),
    "dusk": ((25, 20, 60), (170, 70, 110), (240, 130, 90), (70, 50, 90), (60, 30, 40),
             (200, 110, 130)),
    "eclipse": ((5, 4, 8), (40, 20, 15), (255, 150, 50), (15, 12, 15), (60, 30, 10),
                (220, 120, 40)),
    "mars": ((120, 70, 45), (210, 140, 100), (160, 190, 230), (170, 110, 80), (40, 30, 40),
             (200, 170, 170)),
    "alien": ((30, 10, 60), (60, 220, 190), (220, 120, 255), (90, 30, 120), (40, 120, 110),
              (170, 80, 240)),
    "underwater": ((5, 40, 60), (40, 150, 170), (150, 230, 240), (20, 80, 100), (20, 60, 70),
                   (90, 190, 210)),
    "haunted": ((20, 10, 35), (80, 60, 120), (180, 220, 190), (45, 35, 60), (30, 60, 40),
                (120, 170, 130)),
    "aurora": ((2, 8, 20), (30, 200, 140), (140, 255, 210), (10, 30, 40), (40, 120, 140),
               (120, 80, 220)),
    "storm": ((45, 50, 60), (85, 90, 105), (150, 155, 170), (55, 60, 70), (20, 22, 28),
              (110, 115, 130)),
    "winter": ((110, 110, 105), (160, 155, 140), (210, 200, 170), (130, 128, 120), (30, 30, 28),
               (170, 165, 150)),
    "smog": ((110, 95, 60), (180, 150, 90), (240, 200, 120), (130, 115, 80), (50, 40, 20),
             (190, 165, 110)),
    "jungle": ((90, 130, 110), (170, 200, 150), (240, 250, 200), (150, 175, 150), (40, 50, 30),
               (210, 230, 190)),
    "ghost": ((190, 190, 205), (230, 230, 245), (255, 255, 255), (220, 220, 235), (30, 30, 40),
              (250, 250, 255)),
    "matrix": ((0, 10, 0), (0, 120, 30), (120, 255, 140), (0, 40, 8), (0, 80, 20), (40, 220, 80)),
    "synthwave": ((20, 5, 60), (255, 50, 170), (255, 200, 60), (90, 20, 120), (80, 20, 100),
                  (60, 220, 255)),
    "sundownshowdown": ((40, 40, 90), (230, 90, 40), (255, 190, 80), (110, 60, 60), (80, 40, 20),
                        (255, 150, 80)),
    "sepiatintype": ((120, 100, 75), (180, 150, 110), (230, 205, 160), (165, 140, 105),
                     (40, 32, 22), (210, 185, 145)),
    "highnoon": ((70, 120, 200), (150, 190, 235), (255, 250, 230), (240, 235, 225), (30, 30, 25),
                 (255, 250, 240)),
    "ghosttown": ((110, 115, 105), (170, 165, 145), (220, 210, 180), (150, 150, 135),
                  (35, 35, 30), (190, 185, 165)),
}


def _with_dome(scene: Scene) -> Scene:
    colours = dict(scene.look.colours)
    colours.update(zip(DOME_KEYS, _DOME_COLOURS.get(scene.key, ())))
    return replace(scene, look=replace(scene.look, colours=colours))


BUILTIN_SCENES = tuple(_with_dome(scene) for scene in BUILTIN_SCENES) + (
    # DM-EPSTEIN's sunset ("Epstein Island", 2026-12-20): the sky dome, sky,
    # ground, floor and lightning of the stock full_00 06:00 keyframe, with the
    # colours DM-EPSTEIN.WAC's own script sets on top (fogcolor + skyfogcolor
    # 90,30,10 = drawn 180,60,20; sun 20,10,15; ceiling 20,5,5; read from the
    # London server's memory 2026-12-20).  The first version used the raw .env
    # fog / sun / ceiling: a near-white haze and a sun 4x too bright.
    _scene("epstein", "Epstein", fog=(180, 60, 20), horizon=(180, 60, 20),
           sun=(20, 10, 15), sky=(65, 75, 107), ground=(37, 35, 33), ceiling=(20, 5, 5),
           floor=(25, 25, 25), lightning=(85, 85, 90), skybase=(8, 11, 27),
           skybright=(174, 0, 0), skyhighlight=(205, 110, 0), cloudbase=(43, 29, 30),
           cloudhighlight=(6, 7, 3), cloudedge=(151, 174, 83)),
)

# words a mod types that are not scene names
RESERVED_WORDS = ("off", "demo", "stop", "list", "help", "normal", "map", "clear")


def scene_key(name: str) -> str:
    """'Blood Moon' -> 'bloodmoon': what a mod types after !sky."""
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, int(value)))


def to_hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(clamp(c, 0, 255) for c in rgb)


def parse_colour(text: str) -> Optional[RGB]:
    text = (text or "").strip().lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", text):
        return None
    return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))


def unpack_rgb(packed: int) -> RGB:
    return ((packed >> 16) & 255, (packed >> 8) & 255, packed & 255)


def sent_value(element: str, rgb: Optional[RGB]) -> tuple:
    """What the script gets for one element: half scale for fog/horizon, 999 = map's own."""
    if rgb is None:
        return (OFF, OFF, OFF)
    half = element in ("fog", "horizon")
    return tuple(clamp((c + 1) // 2 if half else c, 0, 127 if half else 255) for c in rgb)


# --------------------------------------------------------------------------
# The server.wac block
# --------------------------------------------------------------------------

FILENAME = "server.wac"
BEGIN = "// >>> WolfRAT sky colours (written by WolfRAT - change it in WolfRAT, not here)"
END = "// <<< WolfRAT sky colours"
# Test blocks replaced by ours on install: the 2026-10-05 work and the
# hand-made indoor block of 2026-10-15.
OLD_BLOCKS = (
    ("// >>> Sky colour TEST", "// <<< Sky colour TEST"),
    ("// >>> Fog colour TEST", "// <<< Fog colour TEST"),
    ("// >>> FMJ indoor light TEST", "// <<< FMJ indoor light TEST"),
)
_SINGLE = ((101, ("fogcolor", "skyfogcolor")), (102, ("fogcolor",)), (103, ("skyfogcolor",)),
           (104, ("sun",)), (105, ("sky",)), (106, ("ground",)), (107, ("lightning",)),
           (108, ("ceiling",)), (109, ("floor",)))
# the order the whole look runs its actions in: the 2026-10-09 six, then indoors,
# then (only in the #121 block) the sky dome
_LOOK_ORDER = ("fog", "horizon", "sun", "sky", "ground", "lightning", "ceiling", "floor")


def block_lines(dome: bool = False) -> list:
    """Our server.wac block.  ``dome=False`` is the block exactly as before the
    sky dome (2.10.49).  ``dome=True`` adds the six sky dome actions to the
    whole look (110) and to "all back to the map" (99): ONLY for a server whose
    DLL has TAC #121, because an action name the game does not know can stop
    the whole script from compiling, the lines above it included."""
    by_key = {e.key: e for e in ELEMENTS}
    lines = [
        BEGIN,
        "// Sky colours for WolfRAT. Needs a sky-colour server exe AND patched clients.",
        "// Does nothing unless WolfRAT asks. G248 = what to do (back to 0 when done):",
        "//   110 whole look from G214-G237 (fog, horizon, sun, sky, ground, lightning,",
        "//   indoor ceiling + floor), 101-109 one colour from G240-G242,",
        "//   99 all back to the map, 96 ping -> 95",
        "//   G243 = fade seconds. 999 = the map's own colour.",
    ]
    if dome:
        lines += [
            "//   Sky dome (TAC DLL #121 only): sky, sun glow and clouds from G196-G213.",
            "//   WolfRAT takes these lines out again if the server's DLL loses #121.",
        ]
    lines += [
        f"if eq(G{COMMAND_SLOT}, {CMD_LOOK}) then",
        f"colorfade(G{FADE_SLOT})",
    ]
    for key in _LOOK_ORDER + (DOME_KEYS if dome else ()):
        first = LOOK_SLOTS[key]
        lines.append(f"{by_key[key].action}(G{first}, G{first + 1}, G{first + 2})")
    lines += [f"set(G{COMMAND_SLOT}, 0)", "endif"]
    single = ", ".join(f"G{n}" for n in SINGLE_SLOTS)
    for code, actions in _SINGLE:
        lines += [f"if eq(G{COMMAND_SLOT}, {code}) then", f"colorfade(G{FADE_SLOT})"]
        lines += [f"{action}({single})" for action in actions]
        lines += [f"set(G{COMMAND_SLOT}, 0)", "endif"]
    lines += [f"if eq(G{COMMAND_SLOT}, {CMD_ALL_OFF}) then"]
    lines += [f"{e.action}({OFF},{OFF},{OFF})" for e in ELEMENTS
              if e.key in BASE_HELD_KEYS or (dome and e.dome)]
    lines += [f"set(G{COMMAND_SLOT}, 0)", "endif",
              f"if eq(G{COMMAND_SLOT}, {CMD_PING}) then", f"set(G{COMMAND_SLOT}, {CMD_PONG})", "endif",
              END]
    return lines


def block_text(dome: bool = False) -> str:
    return "\r\n".join(block_lines(dome)) + "\r\n"


class SkyError(Exception):
    """Something to tell the admin in plain words."""


def _strip(text: str, begin: str, end: str) -> str:
    while begin in text:
        head, rest = text.split(begin, 1)
        tail = rest.split(end, 1)[1] if end in rest else ""
        tail = tail.split("\n", 1)[1] if "\n" in tail else ""      # rest of the end-marker line
        text = head.rstrip("\r\n") + ("\n\n" if head.strip() else "") + tail.lstrip("\r\n")
    return text


def unclosed_marker(text: str) -> Optional[str]:
    """A begin line of ours (or of an old TEST block) with no end line after
    it, in the owner's words; None when every block is whole.  Taking such a
    block out would delete everything to the end of the file - the owner's
    own script and WolfRAT's lightning and private-reply lines with it
    (review-1215 14-weather 3)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    for begin, end in ((BEGIN, END),) + OLD_BLOCKS:
        at = 0
        while True:
            start = text.find(begin, at)
            if start < 0:
                break
            stop = text.find(end, start + len(begin))
            following = text.find(begin, start + len(begin))
            if stop < 0 or (0 <= following < stop):
                line = text.count("\n", 0, start) + 1
                return (f"server.wac line {line} starts a block (\"{begin[3:].strip()}\") "
                        f"that has no end line (\"{end}\") after it. WolfRAT changed "
                        "nothing, so none of your own lines are lost. Put the end line "
                        "back, or take that block out by hand, then try again.")
            at = stop + len(end)
    return None


BACKUP_FIRST = ".bak-wolfrat-sky"          # the very first install's copy, kept for good
BACKUP_DATED = ".bak-wolfrat-sky-"         # + YYYYMMDD-HHMMSS: one before every change
BACKUPS_KEPT = 10                          # dated copies kept (the oldest go)


def _backup(path: str, original: bytes) -> None:
    """A fresh dated copy of server.wac before every change (the first-install
    copy is kept as well).  Raises SkyError when it cannot be written: no
    change without a copy to go back to."""
    first = path + BACKUP_FIRST
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dated = path + BACKUP_DATED + stamp
    n = 1
    while os.path.exists(dated):
        n += 1
        dated = f"{path}{BACKUP_DATED}{stamp}-{n}"
    try:
        if not os.path.exists(first):
            with open(first, "wb") as handle:
                handle.write(original)
        with open(dated, "wb") as handle:
            handle.write(original)
    except OSError as exc:
        raise SkyError(f"WolfRAT could not save a copy of server.wac first ({exc}), so it "
                       "changed nothing.") from exc
    folder, name = os.path.split(path)
    try:
        old = sorted(f for f in os.listdir(folder or ".")
                     if f.startswith(name + BACKUP_DATED))
        for stale in old[:-BACKUPS_KEPT]:
            os.remove(os.path.join(folder, stale))
    except OSError:
        pass


def block_installed(server_dir) -> bool:
    try:
        with open(os.path.join(str(server_dir), FILENAME), "rb") as handle:
            return BEGIN.encode("ascii") in handle.read()
    except OSError:
        return False


def _wac_text(server_dir) -> Optional[str]:
    try:
        with open(os.path.join(str(server_dir), FILENAME), "rb") as handle:
            return handle.read().decode("latin-1").replace("\r\n", "\n")
    except OSError:
        return None


def block_current(server_dir, dome: bool = False) -> bool:
    """True when server.wac holds THIS WolfRAT's block for this server, line for
    line: with the sky dome lines when the server's DLL has #121 (``dome``),
    without them when it has not.  An older WolfRAT's block still works for
    what it knew, so out of date is a warning (Update), not a stop - except
    dome lines on a server without #121 (see dome_lines_unsafe)."""
    data = _wac_text(server_dir)
    if data is None:
        return False
    return block_text(dome).replace("\r\n", "\n") in data


def block_has_dome(server_dir) -> bool:
    """True when our block in server.wac runs any sky dome action (#121 only)."""
    data = _wac_text(server_dir)
    if data is None or BEGIN not in data:
        return False
    inside = data.split(BEGIN, 1)[1].split(END, 1)[0]
    return any(re.search(rf"^\s*{re.escape(e.action)}\s*\(", inside, re.MULTILINE)
               for e in ELEMENTS if e.dome)


def dome_lines_unsafe(server_dir, dome: bool) -> bool:
    """True when server.wac has the sky dome lines but the server's DLL has no
    #121: the game may not compile the script at all (lightning, private
    replies and the rest of server.wac with it).  WolfRAT takes them out."""
    return not dome and block_has_dome(server_dir)


def old_test_block(server_dir) -> bool:
    try:
        with open(os.path.join(str(server_dir), FILENAME), "rb") as handle:
            data = handle.read()
        return any(begin.encode("ascii") in data for begin, _ in OLD_BLOCKS)
    except OSError:
        return False


def install_block(server_dir, remove: bool = False, dome: bool = False) -> str:
    """Write (or take out) our block in server.wac.  Everything else in the
    file is kept; the old fog/sky TEST blocks are replaced.  Windows line
    endings throughout - with bare LF the 2004 compiler reads the whole file as
    one comment.  ``dome`` = the server's DLL has TAC #121 (server_has_sky_dome):
    the block gets the six sky dome lines; without it they are left out (and
    taken out if they were in).  Returns "installed", "updated", "removed" or
    "already"."""
    path = os.path.join(str(server_dir), FILENAME)
    original = b""
    if os.path.exists(path):
        with open(path, "rb") as handle:
            original = handle.read()
    text = original.decode("latin-1").replace("\r\n", "\n").replace("\r", "\n")
    problem = unclosed_marker(text)
    if problem:
        raise SkyError(problem)
    had_ours = BEGIN in text
    base = _strip(text, BEGIN, END)
    for begin, end in OLD_BLOCKS:
        base = _strip(base, begin, end)
    base = base.rstrip("\n")
    if remove:
        new_text = base + ("\n" if base else "")
    else:
        new_text = (base + "\n\n" if base else "") + block_text(dome).replace("\r\n", "\n")
    raw = new_text.replace("\n", "\r\n").encode("latin-1")
    if raw == original:
        return "already" if not remove else "removed"
    from wolfrat import weather          # the shared server.wac writer (no Qt)
    if original:
        if os.path.exists(path) and not os.access(path, os.W_OK):
            # say so before any copy is made (14-weather 15)
            raise SkyError(weather.wac_write_problem(path, PermissionError("read-only")))
        _backup(path, original)
    try:
        weather.write_wac(path, raw)
    except OSError as exc:
        raise SkyError(weather.wac_write_problem(path, exc)) from exc
    if remove:
        return "removed"
    return "updated" if had_ours or raw != original and BEGIN not in original.decode("latin-1") \
        and any(b.encode() in original for b, _ in OLD_BLOCKS) else "installed"


# --------------------------------------------------------------------------
# Talking to the running server
# --------------------------------------------------------------------------

def _get(memory, address: int) -> int:
    return struct.unpack("<i", memory.read(address, 4))[0]


def _put(memory, address: int, value: int) -> None:
    memory.write(address, struct.pack("<i", int(value)))


def server_can_do_sky(memory) -> bool:
    """True when the running exe broadcasts every colour action (a sky-colour build)."""
    try:
        return all(memory.read(ACTION_TABLE + ACTION_SIZE * index, 1)[0] == BROADCAST_KIND
                   for _, index in SKY_ACTIONS)
    except Exception:
        return False


# ---- TAC #121 (sky dome colours) on the server -----------------------------
# The recipe is the DLL helper's (tac121-skydome), from 'Design notes' of
# Jointops_64Hz/vault/Systems/Sky Dome Colours (TAC 121).md, for server exe
# b9971c82.  #121 copies the 165-entry WAC action table into its own memory,
# appends the six as entries 165..170 and repoints the readers; the original
# table at 0x0082D290 is left as it was.  So, in SERVER memory:
#   1. t1 = u32 @ 0x004F525D (imm32 of 'mov ebx, table+1' at 0x4F525C in
#      Script_Compile's name walk).  Stock / any older DLL: 0x0082D291.
#   2. c = u32 @ 0x004F5256 (operand of 'cmp [count], edi' at 0x4F5254);
#      u32 @ c must be 171 (stock 165, c = 0x0082EEEC).
#   3. the name at t1 + 44*165 is 'skybase' and at t1 + 44*170 'cloudedge'.
# All three or no; any read error = no.  A wrong True would put action names
# the game does not know into server.wac and stop the whole script, so the
# answer only becomes yes on all three.
DOME_TABLE_NAME_IMM = 0x004F525D     # imm32 = action table + 1 (the name field)
DOME_TABLE_NAME_STOCK = 0x0082D291   # stock and every pre-#121 DLL
DOME_COUNT_PTR_IMM = 0x004F5256      # imm32 = address of the action count
DOME_ACTION_COUNT = 171              # 165 + the six
DOME_FIRST_NAME = (165, b"skybase\0")
DOME_LAST_NAME = (170, b"cloudedge\0")


def _u32(memory, address: int) -> int:
    data = bytes(memory.read(address, 4))
    if len(data) != 4:
        raise ValueError("short read")
    return struct.unpack("<I", data)[0]


def sky_dome_recipe(memory) -> bool:
    """The three checks above, read only.  Raises on a read error (the caller
    turns that into False)."""
    names = _u32(memory, DOME_TABLE_NAME_IMM)
    if names == DOME_TABLE_NAME_STOCK:
        return False
    if _u32(memory, _u32(memory, DOME_COUNT_PTR_IMM)) != DOME_ACTION_COUNT:
        return False
    for index, name in (DOME_FIRST_NAME, DOME_LAST_NAME):
        if bytes(memory.read(names + ACTION_SIZE * index, len(name))) != name:
            return False
    return True


PENDING_RECIPE = False
SKY_DOME_RECIPE = sky_dome_recipe


def server_has_sky_dome(memory) -> bool:
    """True when the running server's DLL has TAC #121 (the six sky dome
    actions compile and reach #121 players).  Any read error = False."""
    if SKY_DOME_RECIPE is None:
        return False
    try:
        return bool(SKY_DOME_RECIPE(memory))
    except Exception:
        return False


@dataclass(frozen=True)
class Command:
    code: int
    writes: tuple = ()              # ((G number, value), ...) written before the code
    label: str = ""
    # CMD_LOOK only: ((key, colour or None), ...) for lightning, ceiling and
    # floor.  None = the map's own, read from the server before WolfRAT first
    # changes it on this map.
    plain: tuple = ()
    # CMD_LOOK only: the held colours the look leaves to the map (999 in
    # ``writes``).  Sender.pump puts the map's OWN colour there instead when
    # the map's script set one (MAP_OWN_BLOCKS).
    own_keys: tuple = ()

    @property
    def lightning(self) -> Optional[RGB]:
        return dict(self.plain).get("lightning")

    @property
    def is_off(self) -> bool:
        """A look that is all the map's own ("back to normal")."""
        return (self.code == CMD_LOOK and set(self.own_keys) == set(HELD_KEYS)
                and all(rgb is None for _, rgb in self.plain))


def look_command(look: Look, fade: Optional[int] = None, label: str = "") -> Command:
    writes = []
    for key in HELD_KEYS:
        first = LOOK_SLOTS[key]
        writes += list(zip(range(first, first + 3), sent_value(key, look.colours.get(key))))
    writes.append((FADE_SLOT, clamp(look.fade if fade is None else fade, 0, 60)))
    plain = tuple((key, tuple(look.colours[key]) if look.colours.get(key) is not None else None)
                  for key in PLAIN_KEYS)
    own = tuple(key for key in HELD_KEYS if look.colours.get(key) is None)
    return Command(CMD_LOOK, tuple(writes), label, plain, own)


LIGHTNING_SLOTS = tuple(range(LOOK_SLOTS["lightning"], LOOK_SLOTS["lightning"] + 3))


class Sender:
    """One command at a time, only when the script has finished the last one."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._queue: list = []
        self.waiting_since: Optional[float] = None   # our command sits unread in G248
        self.last_sent: Optional[Command] = None

    def busy(self) -> bool:
        return bool(self._queue) or self.waiting_since is not None

    def clear(self) -> None:
        self._queue.clear()

    def drop_looks(self, memory=None) -> None:
        """A map load: nothing meant for the old map may reach the new one, whether
        it is still queued or written and not yet read by the script."""
        self._queue = [c for c in self._queue if c.code not in (CMD_LOOK, CMD_ALL_OFF)]
        if memory is not None:
            self.take_back(memory, CMD_LOOK)
            self.take_back(memory, CMD_ALL_OFF)

    def push(self, command: Command, replace_looks: bool = True) -> None:
        if replace_looks and command.code in (CMD_LOOK, CMD_ALL_OFF):
            # only the newest look matters
            self._queue = [c for c in self._queue if c.code not in (CMD_LOOK, CMD_ALL_OFF)]
        self._queue.append(command)

    def queued(self) -> list:
        return list(self._queue)

    def discard(self, command: Command) -> bool:
        """Take one queued command back out (never sent).  True when it was there."""
        for index, queued in enumerate(self._queue):
            if queued is command:
                del self._queue[index]
                return True
        return False

    def pump(self, memory, home: Callable[[str], RGB],
             only_ping: bool = False,
             map_own: Optional[Callable[[str], Optional[RGB]]] = None) -> Optional[Command]:
        """Send the next command if G248 is free.  Returns what was sent.
        ``home(key)`` = the map's own lightning / ceiling / floor colour (it may
        read the server, so it is only called when a look is actually going out).
        ``map_own(key)`` = the colour the map's own script set for a held
        colour (script units), or None: sent instead of 999 for every colour
        the look leaves to the map.  None at all = 999 (time of day)."""
        slot = g_address(COMMAND_SLOT)
        current = _get(memory, slot)
        if current not in CMD_FREE:
            if self.waiting_since is None:
                self.waiting_since = self._clock()
            return None
        self.waiting_since = None
        ready = [c for c in self._queue if c.code == CMD_PING] if only_ping else self._queue
        if not ready:
            return None
        command = ready[0]
        self._queue.remove(command)
        writes = list(command.writes)
        if command.code == CMD_LOOK:
            for key, wanted in command.plain:
                found = home(key)        # always: it must be read before we change it
                rgb = wanted if wanted is not None else found
                first = LOOK_SLOTS[key]
                writes += list(zip(range(first, first + 3), (clamp(c, 0, 255) for c in rgb)))
            for key in command.own_keys if map_own is not None else ():
                own = map_own(key)
                if own is not None:      # the map's script colour, as it gave it
                    first = LOOK_SLOTS[key]
                    writes += list(zip(range(first, first + 3),
                                       (clamp(c, 0, 255) for c in own)))
        for n, value in writes:
            _put(memory, g_address(n), value)
        _put(memory, slot, command.code)       # the command last: the script acts on it
        self.waiting_since = self._clock()
        self.last_sent = command
        return command

    def slot(self, memory) -> int:
        return _get(memory, g_address(COMMAND_SLOT))

    def take_back(self, memory, code: int) -> bool:
        """Our command was never read (no script to read it): clear the slot."""
        if self.slot(memory) == code:
            _put(memory, g_address(COMMAND_SLOT), 0)
            self.waiting_since = None
            return True
        return False

    def answered(self, memory) -> bool:
        """True once the script has taken the last command (G248 back to 0 / 97)."""
        try:
            return _get(memory, g_address(COMMAND_SLOT)) in CMD_FREE
        except Exception:
            return False


# --------------------------------------------------------------------------
# Coloured lightning: "!lightning red"
# --------------------------------------------------------------------------

# The ten colours of the 2026-10-07 coloured storm, seen in game by Dale.
LIGHTNING_WORDS = {
    "red": (255, 0, 0), "orange": (255, 110, 0), "yellow": (255, 230, 0),
    "green": (0, 255, 40), "cyan": (0, 230, 255), "blue": (30, 60, 255),
    "purple": (170, 0, 255), "pink": (255, 40, 190), "white": (255, 255, 255),
    "blood": (140, 0, 0),
}
CMD_LIGHTNING = 107                 # one colour from G240-G242 into `lightning`
STRIKE_HOLD = 2.5                   # seconds the colour stays before it goes back
LIGHTNING_USAGE = "!lightning [red|yellow|green|blue|#ff00ff] [far]"


@dataclass(frozen=True)
class LightningRequest:
    colour: Optional[RGB] = None    # None = the colour that is showing (a plain flash)
    far: bool = False
    message: str = ""               # set = a usage reply, nothing happens


def parse_lightning(args: list) -> LightningRequest:
    colour, far = None, False
    for word in (str(a).lower() for a in args if str(a).strip()):
        if word in ("far", "distant"):
            far = True
        elif word in LIGHTNING_WORDS and colour is None:
            colour = LIGHTNING_WORDS[word]
        elif parse_colour(word) is not None and colour is None:
            colour = parse_colour(word)
        else:
            return LightningRequest(message=LIGHTNING_USAGE)
    return LightningRequest(colour, far)


def lightning_command(rgb: RGB, label: str = "") -> Command:
    r, g, b = (clamp(c, 0, 255) for c in rgb)
    return Command(CMD_LIGHTNING, ((SINGLE_SLOTS[0], r), (SINGLE_SLOTS[1], g),
                                   (SINGLE_SLOTS[2], b), (FADE_SLOT, 0)), label)


# --------------------------------------------------------------------------
# Chat commands
# --------------------------------------------------------------------------

CHAT_USAGE = "!sky <scene> [minutes], !sky off, !sky demo, !sky list"


@dataclass(frozen=True)
class SkyRequest:
    kind: str                       # scene | off | demo | list | usage
    scene: Optional[Scene] = None
    minutes: Optional[int] = None   # None = until the map changes
    message: str = ""


def parse_chat(args: list, scenes: Iterable[Scene]) -> SkyRequest:
    words = [str(a) for a in args if str(a).strip()]
    if not words or words[0].lower() in ("help", "?"):
        return SkyRequest("usage", message=CHAT_USAGE)
    first = words[0].lower()
    if first in ("off", "normal", "map", "clear", "stop"):
        return SkyRequest("off")
    if first == "demo":
        return SkyRequest("demo")
    if first == "list":
        return SkyRequest("list")
    by_key = {s.key: s for s in scenes}
    # "!sky blood moon 10": glue the words back together until one matches
    minutes = None
    if len(words) > 1 and words[-1].isdigit():
        minutes = int(words[-1])
        words = words[:-1]
        if not 1 <= minutes <= MAX_MINUTES:
            return SkyRequest("usage", message=f"!sky <scene> [1-{MAX_MINUTES} minutes]")
    wanted = scene_key("".join(words))
    scene = by_key.get(wanted)
    if scene is None:
        starts = [s for s in by_key.values() if s.key.startswith(wanted)] if len(wanted) >= 3 else []
        if len(starts) == 1:
            scene = starts[0]
    if scene is None:
        return SkyRequest("usage", message=f"No sky called '{' '.join(words)[:20]}'. Try !sky list")
    return SkyRequest("scene", scene=scene, minutes=minutes)


def chat_lines(prefix: str, names: list, limit: int = 59) -> list:
    """Split a list of names into chat lines of at most `limit` characters,
    the comma that ends a full line included (one character kept spare for
    it: review-1215 14-weather 13 found a 60-character line).  The colour
    code is not counted: a stock server shows the plain words (59), a long
    chat server takes the code inside its 118 (chat_out.for_admin)."""
    lines, line = [], prefix
    for name in names:
        piece = (" " if line.endswith(":") else ", ") + name if line else name
        if line and len(line) + len(piece) > limit - 1:
            lines.append(line + ",")
            line = name
        else:
            line += piece
    if line:
        lines.append(line)
    return lines


# --------------------------------------------------------------------------
# What should be showing: manual > map rule > the map's own
# --------------------------------------------------------------------------

@dataclass
class Active:
    scene: Scene
    source: str                     # "page" | "mod" | "map" | "timed" | "demo"
    until: Optional[float] = None   # monotonic; None = until the map changes
    who: str = ""


@dataclass(frozen=True)
class Step:
    """What SkyKeeper.tick wants done."""
    command: Optional[Command] = None
    announce: str = ""
    log: str = ""
    flash: bool = False


class SkyKeeper:
    """Decides the look; the page sends it.  No Qt, no memory: testable."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self.active: Optional[Active] = None
        self.map_name: Optional[str] = None
        self.homes: dict = {}                         # map's own lightning/ceiling/floor, read first
        self.off_for_this_map = False                 # "off" / last minute: no map rule till next map
        self.timed_on = False                         # a timed step (map_timeline) has taken over this map
        self.timed_blocked = False                    # an "off" / the last minute: no more timed steps
        self._last_sent_at: Optional[float] = None
        self._last_players = 0
        self._showing = False                         # we have a look on the server
        self._demo: list = []
        self._demo_index = -1
        self._demo_next: Optional[float] = None
        self._demo_flash_at: Optional[float] = None
        self._demo_before: Optional[Active] = None
        self._pending: list = []
        # WolfRAT was restarted on this map with a sky of its own showing (or
        # it cannot tell): don't call it "the map's own" (14-weather 8)
        self.unknown = False
        # The colours this map's own script set (read_map_own), noted while
        # nothing of WolfRAT's is on the server; "back to normal" sends these.
        self.map_own: dict = {}
        self._ours_on_server = False                  # a look of ours (not an off) went out
        self._idle_since: Optional[float] = float("-inf")   # nothing of ours since (-inf: map load)
        self._map_own_failed = False                  # the read failed on this map (logged once)

    def _reset_map_own(self) -> None:
        """A map load put every colour back to the map's: nothing of ours, nothing noted."""
        self.map_own = {}
        self._ours_on_server = False
        self._idle_since = float("-inf")
        self._map_own_failed = False

    def note_sent(self, command: Optional[Command]) -> None:
        """Sender.pump sent ``command`` to the server.  A look of ours (or one
        colour) means the blocks now hold OUR colours: no reading until an off
        has gone out and settled."""
        if command is None:
            return
        if command.code == CMD_LOOK:
            self._ours_on_server = not command.is_off
        elif command.code == CMD_ALL_OFF:
            self._ours_on_server = False
        elif command.code in (101, 102, 103, 104, 105, 106, 108, 109):
            self._ours_on_server = True
        else:
            return                                    # ping / lightning: no held colour
        self._idle_since = None

    def record_map_own(self, memory, waiting: bool) -> str:
        """Note the map's own colours if nothing of WolfRAT's is on the server
        (``waiting`` = a command of ours still sits unread in G248).  Read
        only.  Returns a line for the log when what the map sets changes, or
        the first read on this map fails (then "off" stays 999 / the .env:
        today's behaviour)."""
        now = self._clock()
        if waiting or self._ours_on_server or self.unknown or self._demo:
            self._idle_since = None
            return ""
        if self._idle_since is None:
            self._idle_since = now
        if now - self._idle_since < RECORD_SETTLE:
            return ""
        try:
            found = read_map_own(memory)
        except Exception as exc:
            if self._map_own_failed:
                return ""
            self._map_own_failed = True
            return (f"Sky: could not read the map's own colours ({exc}); 'back to normal' "
                    "puts the time-of-day colours back on this map.")
        self._map_own_failed = False
        before, self.map_own = set(self.map_own), found
        if set(found) == before:
            return ""
        where = self.map_name or "this map"
        if not found:
            return f"Sky: {where}'s script sets no colours of its own now."
        names = ", ".join(sorted(found))
        return (f"Sky: {where}'s own script sets {names}; 'back to normal' puts those "
                "back, not the time-of-day colours.")

    def map_own_colour(self, key: str) -> Optional[RGB]:
        """The colour this map's script set for a held colour, or None."""
        return self.map_own.get(key)

    def resume(self, map_name: Optional[str], scene: Scene, source: str,
               seconds_left: Optional[float] = None, who: str = "") -> None:
        """Take up a sky WolfRAT put on before it was restarted, on this same
        map load.  Nothing is sent or announced now: the look is on the server
        already; the usual resend (RESEND_SECONDS) and the timer carry on."""
        self.map_name = map_name
        until = None if seconds_left is None else self._clock() + max(0.0, seconds_left)
        self.active = Active(scene, source, until, who)
        self._showing = True
        self._last_sent_at = self._clock()
        self.unknown = False
        self._ours_on_server = True                   # our look is on the server already
        self._idle_since = None

    # -- requests ----------------------------------------------------------
    def show(self, scene: Scene, source: str, minutes: Optional[int] = None, who: str = "") -> Step:
        self.stop_demo(quiet=True)
        self.unknown = False
        until = self._clock() + minutes * 60 if minutes else None
        self.active = Active(scene, source, until, who)
        self.off_for_this_map = False
        span = f" for {minutes} min" if minutes else " until the map changes"
        return self._send_active(announce=f"Sky: {scene.label}{span}.",
                                 log=f"{who or 'WolfRAT'} set the sky to {scene.label}{span}.")

    def off(self, who: str = "", quiet: bool = False) -> Step:
        self.stop_demo(quiet=True)
        self.unknown = False
        self.active = None
        self.off_for_this_map = True
        self.timed_blocked = True
        return self._send_off(announce="" if quiet else "Sky: back to normal.",
                              log=f"{who or 'WolfRAT'} put the map's own sky back.")

    def preview(self, look: Look, label: str = "custom sky") -> Step:
        """The page's "Try it" button: shown until the map changes."""
        return self.show(Scene("custom", label, look, builtin=False), "page")

    def start_demo(self, scenes: list, who: str = "") -> Step:
        if not scenes:
            return Step()
        self._demo_before = self.active if self.active and self.active.source != "demo" else None
        self._demo = list(scenes)
        self._demo_index = -1
        self._demo_next = self._clock()
        return Step(log=f"{who or 'WolfRAT'} started the sky demo ({len(scenes)} skies).",
                    announce=f"Sky demo: {len(scenes)} skies, "
                             f"{DEMO_STEP_SECONDS} s each.")

    def demo_running(self) -> bool:
        return bool(self._demo)

    def demo_progress(self) -> tuple:
        return (self._demo_index + 1, len(self._demo))

    def stop_demo(self, quiet: bool = False) -> Step:
        if not self._demo:
            return Step()
        self._demo = []
        self._demo_index = -1
        self._demo_next = self._demo_flash_at = None
        before, self._demo_before = self._demo_before, None
        if quiet:
            return Step()
        self.active = before
        if before is not None:
            return self._send_active(log="Sky demo finished.")
        self.active = None
        return self._send_off(announce="Sky demo over: back to normal.", log="Sky demo finished.")

    # -- the tick ------------------------------------------------------------
    def new_round(self) -> None:
        """The same map started again: its load put the map's own colours back,
        so the map rule and the timed steps start over.  A page or mod sky stays."""
        if self.active is not None and self.active.source in ("map", "timed"):
            self.active = None
            self._showing = False
            self._last_sent_at = None
        self._reset_map_own()
        self.off_for_this_map = False
        self.timed_on = False
        self.timed_blocked = False

    def tick(self, *, map_name: Optional[str], players: int, settled: bool,
             map_scene: Optional[Scene], minutes_left: Optional[int] = None,
             end_last_minute: bool = False, timed: Optional[tuple] = None) -> list:
        """Returns a list of Steps.  Call every second or so.

        ``timed``: (scene, minutes left) when a timed step of the map has just
        come due - scene None = the map's own sky.  It wins over whatever is
        showing, except after an "off" (the Off button, !sky off, or the last
        minute), which ends the timed steps for this map too."""
        now = self._clock()
        steps = []
        if map_name != self.map_name:
            # The load put every colour back by itself: nothing to undo.
            first = self.map_name is None
            self.map_name = map_name
            self.homes = {}
            self._reset_map_own()
            self.unknown = False                      # the load put the map's own back
            self.off_for_this_map = False
            self.timed_on = False
            self.timed_blocked = False
            self._showing = False
            self._last_sent_at = None
            if self._demo:
                self.stop_demo(quiet=True)
            if self.active is not None and not first:
                gone = self.active
                self.active = None
                steps.append(Step(log=f"Map changed: {gone.scene.label} sky ended."))
        if not settled:
            return steps

        if self._demo:
            steps += self._demo_tick(now)
            return steps

        if self.active and self.active.until is not None and now >= self.active.until:
            label = self.active.scene.label
            self.active = None
            steps.append(self._send_off(announce="Sky: back to normal.",
                                        log=f"Timed sky {label} finished."))
            self.off_for_this_map = True       # the mod's time is up; no map rule till next map

        # GameTime counts whole minutes: "0 left" is the last 59 seconds (Dale, 2026-10-31:
        # at "1" the sky went with nearly 2 minutes still to play).
        last_minute = end_last_minute and minutes_left is not None and minutes_left <= 0
        if last_minute and (self.active or self._showing) and not self.off_for_this_map:
            self.active = None
            # and stays off: before, the map rule put its sky straight back on
            self.off_for_this_map = self.timed_blocked = True
            steps.append(self._send_off(announce="Sky: back to normal for the last minute.",
                                        log="Last minute of the map: sky back to normal."))

        if timed is not None and not self.timed_blocked:
            scene, at = timed
            self.timed_on = True
            if scene is not None:
                self.active = Active(scene, "timed")
                steps.append(self._send_active(
                    announce=f"Sky: {scene.label}.",
                    log=f"Timed step ({at} min left): {scene.label} sky."))
            elif self.active is not None or self._showing:
                self.active = None
                steps.append(self._send_off(
                    announce="Sky: back to normal.",
                    log=f"Timed step ({at} min left): the map's own sky."))

        if self.active is None and map_scene is not None and not self.off_for_this_map \
                and not self.timed_on and not last_minute:
            self.active = Active(map_scene, "map")
            steps.append(self._send_active(announce=f"Sky: {map_scene.label}.",
                                           log=f"Map rule: {map_scene.label} sky on {map_name}."))

        if self.active is not None and self._showing:
            joined = players > self._last_players
            stale = self._last_sent_at is None or now - self._last_sent_at >= RESEND_SECONDS
            if joined or stale:
                # late joiners: same look again, no fade (nothing moves for the others)
                steps.append(Step(command=self._command_for(self.active.scene.look, fade=0,
                                                            label="again")))
                self._last_sent_at = now
        self._last_players = players
        return steps

    def _demo_tick(self, now: float) -> list:
        steps = []
        if self._demo_flash_at is not None and now >= self._demo_flash_at:
            self._demo_flash_at = None
            steps.append(Step(flash=True))
        if self._demo_next is None or now < self._demo_next:
            return steps
        self._demo_index += 1
        if self._demo_index >= len(self._demo):
            steps.append(self.stop_demo())
            return steps
        scene = self._demo[self._demo_index]
        self.active = Active(scene, "demo")
        self._demo_next = now + DEMO_STEP_SECONDS
        if scene.look.colours.get("lightning") is not None:
            self._demo_flash_at = now + DEMO_STEP_SECONDS / 2
        steps.append(self._send_active(
            fade=DEMO_FADE,
            announce=f"Sky demo {self._demo_index + 1}/{len(self._demo)}: {scene.label}",
            log=f"Sky demo: {scene.label}."))
        return steps

    # -- helpers -------------------------------------------------------------
    def _command_for(self, look: Look, fade: Optional[int] = None, label: str = "") -> Command:
        return look_command(look, fade=fade, label=label)

    @property
    def lightning_home(self) -> Optional[RGB]:
        return self.homes.get("lightning")

    def home_colour(self, memory, key: str) -> RGB:
        """The map's own lightning / ceiling / floor colour: read once per map,
        before WolfRAT's first look goes out (the game keeps whatever it is
        given).  Ceiling / floor: the colour the map's script set, if it set
        one (map_own), else the .env's."""
        if key in self.map_own and key in ("ceiling", "floor"):
            return self.map_own[key]
        if key not in self.homes:
            self.homes[key] = unpack_rgb(_get(memory, HOME_ADDRESS[key]))
        return self.homes[key]

    def home_lightning(self, memory) -> RGB:
        return self.home_colour(memory, "lightning")

    def _send_active(self, announce: str = "", log: str = "", fade: Optional[int] = None) -> Step:
        self._showing = True
        self._last_sent_at = self._clock()
        return Step(command=self._command_for(self.active.scene.look, fade=fade,
                                              label=self.active.scene.label),
                    announce=announce, log=log)

    def _send_off(self, announce: str = "", log: str = "") -> Step:
        self._showing = False
        self._last_sent_at = None
        # every held colour back to the map; lightning back to what it was
        return Step(command=self._command_for(Look({}), fade=0, label="off"),
                    announce=announce, log=log)

    def describe(self) -> str:
        if self._demo:
            done, total = self.demo_progress()
            name = self.active.scene.label if self.active else "..."
            return f"Demo {done}/{total}: {name}"
        if self.active is None and self.unknown:
            return ("Unknown after a restart: WolfRAT may have put a sky on this map before it "
                    "was restarted. Pick a scene or the map's own sky to be sure.")
        if self.active is None:
            return "The map's own sky."
        tail = ""
        if self.active.until is not None:
            left = max(0, int(self.active.until - self._clock()))
            tail = f" - {left // 60}:{left % 60:02d} left"
        elif self.active.source == "map":
            tail = " - this map's rule"
        elif self.active.source == "timed":
            tail = " - timed step, until the map changes"
        else:
            tail = " - until the map changes"
        return f"{self.active.scene.label}{tail}"


__all__ = [
    "BUILTIN_SCENES", "CHAT_USAGE", "Command", "ELEMENTS", "ELEMENT_KEYS", "Look", "Scene",
    "Sender", "SkyError", "SkyKeeper", "SkyRequest", "Step", "block_current", "block_installed",
    "block_text",
    "chat_lines", "install_block", "look_command", "old_test_block", "parse_chat",
    "parse_colour", "scene_key", "sent_value", "server_can_do_sky", "to_hex",
    "DOME_KEYS", "DOME_NEEDS", "block_has_dome", "dome_lines_unsafe", "server_has_sky_dome",
]
