"""Lag compensation for the game server WolfRAT runs next to (Dale, 2026-10-18).

The game decides every hit on the server, against where people are on the
server right now.  A player with a high ping sees everyone a little in the
past, so they have to aim ahead of anyone moving.  Lag compensation checks
each of their bullets against where people were on THEIR screen instead.

This works on any Joint Operations server, retail or TAC: no onHook, no
change to the exe on disk, and players need nothing.  WolfRAT loads a small
helper (``wolfrat_lagcomp.dll``, bundled) into the running server.  Loading
it changes nothing.  Switching on points three calls in the game at the
helper (with the server paused for the moment it takes); switching off puts
them back.  The helper keeps its settings and the stats in one block that
WolfRAT reads and writes.  It stays loaded until the server closes.

Rules, as for the live patches:
- read the game's own bytes first; anything else at those calls (another
  tool, onHook's own lag compensation) = leave it alone and say so;
- the server is paused while the three calls change;
- a server restart or crash takes it away (WolfRAT can put it back).

Addresses and how each was found: WolfRAT vault, Systems/Memory Map.md.
No PyQt here, so the logic is unit-testable.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import struct
import sys
from dataclasses import dataclass, field
from typing import Callable, Optional

from wolfrat import single_instance

DLL_NAME = "wolfrat_lagcomp.dll"
LOADED_PREFIX = "wolfrat_lagcomp_"
EXPORT_NAME = b"WolfRatLagComp"
MAGIC = 0x31434C57
VERSION = 10             # 10 = diagnostic controls and pose history (v11)
                         # 9 = the shot log (helper v10, a diagnostic build; appended)
                         # 8 = server send budget, corpse pass-through, closest-hit order,
                         # live-bone align, and 50-250p tournament scaling
                         # (7 = the knife, and a shooter's own crew mates left where they are
                         # (6 = auto-tune per player: each player's own Extra, tested
                         # at +-40 by the helper, decided by WolfRAT (player_tune.py);
                         # 5 = claymore shrapnel never rewound, counted apart;
                         # 4 = bots, dead bodies apart, what-if table, owner; 3 = auto-tune)

SLOTS = 250
LEGACY_SLOTS = 64
BINS = 128
BIN_MS = 8
BIN_MIN = -400
BANDS = 3
BAND_LABELS = ("under 80", "80-149", "150+")   # target ping, ms (as in the helper)
TUNE_LOG = 64
TUNE_OFF = 0
TUNE_WATCH = 1
TUNE_APPLY = 2
TUNE_MODE_NAMES = {TUNE_OFF: "off", TUNE_WATCH: "watch", TUNE_APPLY: "apply"}   # the old
                         # server-wide auto-tune's words, as its decision log has them
PT_MODE_NAMES = {TUNE_OFF: "off", TUNE_WATCH: "watch", TUNE_APPLY: "on"}         # per player
BOTS_LABEL = "Bots (AI)"
WHATIF_BANDS = 6         # SHOOTER ping bands: under 50, 50-79, 80-99, 100-149, 150-199, 200+
WHATIF_COLS = 8          # column 0 = plain JO; 1..7 = a rewind of ping + offset
WHATIF_PLAIN = 0x7FFFFFFF                      # the offset that means "plain JO"
WHATIF_OFFSETS = (WHATIF_PLAIN, -80, -40, 0, 40, 80, 120, 160)   # as the helper writes them
WHATIF_BAND_MIN_PING = (0, 50, 80, 100, 150, 200)
WHATIF_MIN_BULLETS = 300                       # fewer than this: "not enough yet"

# Auto-tune per player (helper version 6; tmp/autotune2/SPEC.md, 2026-11-23).
# One Extra for the whole server scored flat (+2% at best, in hindsight), but
# players differ, so each player gets their own Extra, learned from their own
# bullets.  The helper tests each shooter's own Extra (the centre) and 40 ms
# either side; WolfRAT decides (player_tune.py) and writes the value back.
# The helper uses the same names and values.
PT_SPREAD_MS = 40        # the helper tests centre - 40, centre and centre + 40
PT_UP_LIMIT_MS = 40      # a player's Extra is at most the server Extra + 40
PT_UP_TOTAL_MS = 250     # above the server Extra, ping + Extra never goes past 250 ms
PT_ADOPT_WAIT_S = 120    # On: a new value is taken on at death, or after 120 s alive

# The knife (helper version 7; tmp/lagcomp-v7/SPEC.md, 2026-12-01).  A stab is
# judged by the game where people are on the server; the helper can move a stab
# that reached nobody there onto the one person it reached on the stabber's own
# screen.  A stab plain JO gives is never taken away.
KNIFE_OFF = 0            # no knife pass at all: plain JO
KNIFE_WATCH = 1          # count what it would do, move nothing
KNIFE_ON = 2             # move the stab
KNIFE_MODE_NAMES = {KNIFE_OFF: "off", KNIFE_WATCH: "watch", KNIFE_ON: "on"}

# Server entity send budget (helper version 8, 2026-12-05).  Stock JO caps
# g_EntitySendBudget at 600 B per update (~13 players while firing) and resets
# it on every map load.  1,150 B doubles player + gunfire capacity while staying
# inside a single <1,300 B UDP packet on retail and TAC clients alike.
SEND_BUDGET_OFF = 0      # leave the server's g_EntitySendBudget alone (stock 600 B)
SEND_BUDGET_STOCK = 600
SEND_BUDGET_HIGH = 1150
SEND_BUDGET_MAX = 1600
HIT_FIX_OFF = 0
HIT_FIX_ON = 1

# The shot log (helper version 10 = block version 9, 2026-12-17; a DIAGNOSTIC test
# build: the helper only ADDS a log, every decision is version 9's). The helper
# writes one record per bullet step on four events: LOST (plain JO hit a live
# person, lag comp did not), GAINED (the reverse), ALLMISS (someone alive was
# sent to the bone test and every answer missed; rate limited) and a 1-in-16
# sample of HIT. WolfRAT drains the ring on each poll into
# wolfrat_lag_comp_shots.jsonl in its data folder. Layout and sources:
# wolfrat-vault/Development/Lag Comp v10 - Shot Log Report.md.
SHOT_LOG_OFF = 0
SHOT_LOG_ON = 1
SHOT_KINDS = {1: "LOST", 2: "GAINED", 3: "ALLMISS", 4: "HIT"}
SHOT_FIX_NAMES = ((1 << 0, "corpse"), (1 << 1, "order"), (1 << 2, "bone_aligned"),
                  (1 << 3, "warp"), (1 << 4, "target_aligned"), (1 << 5, "crew"),
                  (1 << 6, "crew_near"), (1 << 7, "hitfix"), (1 << 8, "watch"),
                  (1 << 9, "no_rewind_test"))
SHOT_SHIFT_STATES = {0: "not moved", 1: "moved", 2: "warp", 3: "crew"}
SHOT_ANS_WHATIF_RAN = 0x100
SHOT_ANS_PLAIN = 0x200
SHOT_ANS_DECIDED = 0x400
SHOT_ANS_NOREWIND = 0x800
SHOT_ANS_TUNE_RAN = 0x1000
SHOT_ANS_TUNE0 = 13
SHOT_VIC_DEAD = 0x100
SHOT_VIC_AI = 0x200
SHOT_VIC_SOMEONE = 0x400
# MoveOrder (entity+0x12C) stance bits: kong.c L129721-129724 (move speed halved on
# 0x200, quartered on 0x100), L187469-187472 (the HUD's stance: 0x200 first, then
# 0x100); OpenNova interface/hud-re.md L493: 0x200 crouch, 0x100 prone.
MOVE_ORDER_PRONE = 0x100
MOVE_ORDER_CROUCH = 0x200
SHOT_LOG_FILE = "wolfrat_lag_comp_shots.jsonl"
SHOT_LOG_MAX_BYTES = 64 * 1024 * 1024     # then it becomes .jsonl.1 (one old copy kept)
SHOT_LOG_MAX_DRAIN = 4096                  # records taken in one poll at most

# Retail 1.7.5.7 / TAC / FMJ call sites, so WolfRAT can spot onHook's own
# lag compensation before loading its helper DLL.
_RETAIL_SITES = (
    (0x4E4C59, 0x4E4670),
    (0x4EA5BF, 0x4E4A30),
    (0x4C223A, 0x4EC020),
)
_LEG_TAIL = (0x4EA5C4, b"\x83\xc4\x08\x85\xc0\x75\x2d")

DEFAULT_EXTRA_MS = 70
DEFAULT_MAX_MS = 450
DEFAULT_MIN_PING_MS = 0          # everyone is compensated
DEFAULT_TUNE_MODE = TUNE_WATCH
DEFAULT_KNIFE_MODE = KNIFE_ON
DEFAULT_SEND_BUDGET = SEND_BUDGET_HIGH

# Recommended settings, by level.  When the recommended values change, add a
# step here: (level, {setting: (value before, value now)}).  An install whose
# saved level is lower gets every later step once, in order, on its next start,
# and a step only moves a setting that is still on the value it replaces:
# anything the admin chose stays.  The level is saved per install, so an admin
# who skips releases still lands on the current values, and nothing is moved twice.
SETTINGS_STEPS = (
    # 2026-11-21 (2.10.24): a night with everyone compensated - shooters under 50
    # ping +8% hits, 100+ ping +21..28%, and Extra scored the same from +0 to +80,
    # so auto-tune only watches.
    (1, {"tune_mode": (TUNE_APPLY, TUNE_WATCH),
         "max_ms": (400, 300),
         "min_ping_ms": (80, 0)}),
    # 2026-11-23 (auto-tune per player): "Auto-tune" now means the per-player
    # tuner (player_tune.py), not the retired server-wide one.  An install that
    # had the old one On would switch the new one straight on, changing hits
    # from evidence nobody has looked at yet: it starts by watching, once.
    # Off stays off and Watch stays Watch (an admin's choice either way).
    (2, {"tune_mode": (TUNE_APPLY, TUNE_WATCH)}),
    # 2026-12-05 (v8): players at 340-380 ms (Nova / xresonance) need ~410-450 ms
    # of rewind (ping + 70); 300 ms cut 110+ ms off every shot.
    (3, {"max_ms": (300, 450)}),
)
SETTINGS_LEVEL = SETTINGS_STEPS[-1][0]
_TUNE_TEXT = {TUNE_OFF: "Off", TUNE_WATCH: "Watch", TUNE_APPLY: "On"}


def _setting_text(key: str, value: int) -> str:
    if key == "tune_mode":
        return _TUNE_TEXT.get(value, str(value))
    if key == "min_ping_ms" and value <= 0:
        return "0 (everyone)"
    return f"{value} ms"


_SETTING_NAMES = {"tune_mode": "Auto-tune per player", "max_ms": "Maximum rewind",
                  "min_ping_ms": "Minimum ping"}


def apply_settings_steps(saved: dict) -> tuple:
    """(the saved settings with every step above their level applied, [what moved]).

    A setting that is not in the file was on the default of its day, so it takes
    the new value too, but only a setting that was written down counts as moved."""
    out = dict(saved)
    try:
        level = int(out.get("defaults_level", 0))
    except (TypeError, ValueError):
        level = 0
    moved = []
    for step, changes in SETTINGS_STEPS:
        if step <= level:
            continue
        for key, (before, now) in changes.items():
            try:
                current = int(out[key]) if key in out else before
            except (TypeError, ValueError):
                current = before
            if current == before:
                out[key] = now
                if key in saved:
                    moved.append(f"{_SETTING_NAMES.get(key, key)} {_setting_text(key, before)}"
                                 f" -> {_setting_text(key, now)}")
        level = step
    out["defaults_level"] = level
    return out, moved

STOCK = "stock"        # the game's own calls: lag compensation off
ON = "on"              # our helper's calls
OLD = "old"            # an older copy of the helper (another WolfRAT build)
FOREIGN = "foreign"    # someone else's code: left alone
UNKNOWN = "unknown"    # helper not loaded / not readable
PARTIAL = "partial"    # some calls a helper's, the rest the game's: a switch that did
                       # not finish (turn_on completes it, turn_off undoes it)


class LagCompError(Exception):
    pass


# ----------------------------------------------------------------- the block
class _Player(ctypes.LittleEndianStructure):
    _pack_ = 4
    _fields_ = [("entity", ctypes.c_uint32), ("ping", ctypes.c_int32),
                ("rewind_ms", ctypes.c_int32), ("tests", ctypes.c_uint32),
                ("hits", ctypes.c_uint32), ("plain_hits", ctypes.c_uint32),
                ("gained", ctypes.c_uint32), ("lost", ctypes.c_uint32),
                ("name", ctypes.c_char * 32)]


class _Target(ctypes.LittleEndianStructure):
    """The same slot as a target.  A close shot = a bullet that passed within 1 m
    of them or hit them; hit % = hits / close shots."""
    _pack_ = 4
    _fields_ = [("close_low", ctypes.c_uint32), ("hits_low", ctypes.c_uint32),
                ("close_lag", ctypes.c_uint32), ("hits_lag", ctypes.c_uint32),
                ("close_lag_plain", ctypes.c_uint32), ("plain_lag", ctypes.c_uint32),
                ("gained", ctypes.c_uint32), ("lost", ctypes.c_uint32)]


class _WhatIf(ctypes.LittleEndianStructure):
    """One shooter ping band of the what-if table (version 4): the same bullet
    steps judged at each rewind.  hits = on a live person; hits_human = on a
    live human player."""
    _pack_ = 4
    _fields_ = [("steps", ctypes.c_uint32),
                ("hits", ctypes.c_uint32 * WHATIF_COLS),
                ("hits_human", ctypes.c_uint32 * WHATIF_COLS)]


class _PlayerTune(ctypes.LittleEndianStructure):
    """One slot's own Extra (version 6), the same slot as ``players``: what
    WolfRAT wants for the player (want_*), what the helper has taken on (use_*),
    and the helper's three tune tests of this shooter's close bullet steps: at
    their Extra (the centre), centre - 40 and centre + 40.  "Hit" = on a live
    person.  88 bytes (SPEC.md)."""
    _pack_ = 4
    _fields_ = [("want_hash", ctypes.c_uint32),     # WolfRAT: name_hash(name); 0 = no own value
                ("want_extra_ms", ctypes.c_int32),  # WolfRAT: the player's own Extra, ms
                ("want_seq", ctypes.c_uint32),      # WolfRAT: bumped (never 0) on every change
                ("use_extra_ms", ctypes.c_int32),   # helper: the own value in effect (adopted)
                ("use_seq", ctypes.c_uint32),       # helper: the want_seq it adopted; 0 = none yet
                ("use_on", ctypes.c_uint32),        # helper: 1 = the player's rewind uses it now
                ("use_entity", ctypes.c_uint32),    # helper: the entity use_on was set for
                ("center_ms", ctypes.c_int32),      # helper: the Extra the three tests are centred on
                ("steps", ctypes.c_uint32),         # helper: close steps tested
                ("center_hits", ctypes.c_uint32),   # of those, the centre hit
                ("down_wins", ctypes.c_uint32),     # centre - 40 hit, the centre did not
                ("down_losses", ctypes.c_uint32),   # the centre hit, centre - 40 did not
                ("up_wins", ctypes.c_uint32),       # centre + 40 hit, the centre did not
                ("up_losses", ctypes.c_uint32),     # the centre hit, centre + 40 did not
                ("what_if_hits", ctypes.c_uint32 * WHATIF_COLS)]   # the what-if columns, this shooter


class _Shared(ctypes.LittleEndianStructure):
    _pack_ = 4
    _fields_ = [("magic", ctypes.c_uint32), ("version", ctypes.c_uint32),
                ("size", ctypes.c_uint32), ("status", ctypes.c_int32),
                ("error", ctypes.c_char * 64),
                ("leg_call", ctypes.c_uint32), ("bone_call", ctypes.c_uint32),
                ("tick_call", ctypes.c_uint32),
                ("leg_func", ctypes.c_uint32), ("bone_func", ctypes.c_uint32),
                ("tick_func", ctypes.c_uint32),
                ("leg_wrap", ctypes.c_uint32), ("bone_wrap", ctypes.c_uint32),
                ("tick_wrap", ctypes.c_uint32),
                ("enabled", ctypes.c_int32), ("observe", ctypes.c_int32),
                ("extra_ms", ctypes.c_int32), ("max_ms", ctypes.c_int32),
                ("min_ping_ms", ctypes.c_int32),
                ("reset_seq", ctypes.c_uint32), ("seen_reset_seq", ctypes.c_uint32),
                ("tick_us", ctypes.c_int32), ("ticks", ctypes.c_uint32),
                ("heartbeat", ctypes.c_uint32), ("history_live", ctypes.c_uint32),
                ("stats_since", ctypes.c_uint32),
                ("tests", ctypes.c_uint32), ("hits", ctypes.c_uint32),
                ("plain_hits", ctypes.c_uint32), ("gained", ctypes.c_uint32),
                ("lost", ctypes.c_uint32),
                ("cal_total", ctypes.c_uint32), ("cal", ctypes.c_uint32 * BINS),
                ("players", _Player * SLOTS),
                # version 2, appended:
                ("targets", _Target * SLOTS),
                ("band_cal_total", ctypes.c_uint32 * BANDS),
                ("band_cal", (ctypes.c_uint32 * BINS) * BANDS),
                ("band_totals", _Target * BANDS),   # by the target's ping at each shot
                # version 3, appended (auto-tune of Extra + decision log):
                ("tune_mode", ctypes.c_int32),
                ("tune_value_ms", ctypes.c_int32),
                ("tune_median_ms", ctypes.c_int32),
                ("tune_have_median", ctypes.c_int32),
                ("tune_samples", ctypes.c_uint32),
                ("tune_window_mins", ctypes.c_uint32),
                ("tune_decisions", ctypes.c_uint32),
                ("tune_log", (ctypes.c_uint32 * 8) * TUNE_LOG),
                # version 4, appended (SPEC.md, 2026-11-20):
                ("bot_totals", _Target),            # AI targets, same columns as band_totals
                ("dead_hits", ctypes.c_uint32),     # decided answer hit a dead body (not in hits)
                ("dead_plain_hits", ctypes.c_uint32),
                ("near_steps", ctypes.c_uint32),    # bullet steps with a live person near
                ("tracked_persons", ctypes.c_uint32),
                ("tracked_bots", ctypes.c_uint32),
                ("low_tests", ctypes.c_uint32),     # steps from shooters under the minimum ping
                ("owner_pid", ctypes.c_uint32),     # WolfRAT writes these two: who runs it,
                ("owner_heartbeat", ctypes.c_uint32),   # and GetTickCount() each poll
                ("what_if_offset_ms", ctypes.c_int32 * WHATIF_COLS),
                ("what_if_band_min_ping", ctypes.c_int32 * WHATIF_BANDS),
                ("what_if", _WhatIf * WHATIF_BANDS),
                # version 5, appended (tmp/lagcomp-v5/SPEC.md, 2026-11-22): claymore
                # shrapnel.  A claymore fires by itself, nobody aimed it: plain JO
                # decides, it is never rewound and it is counted here, apart.
                ("device_steps", ctypes.c_uint32),  # its bullet steps (not in tests)
                ("device_hits", ctypes.c_uint32),   # of those, the game's answer hit a live person
                ("device_rule", ctypes.c_uint32),   # 1 = this exe's ray layout recognised, rule on;
                                                    # 0 = not: claymores are rewound as before
                ("reserved5", ctypes.c_uint32),
                # version 6, appended (tmp/autotune2/SPEC.md, 2026-11-23): auto-tune
                # per player.  WolfRAT writes each player's own Extra; the helper
                # takes it on (at death, or after 120 s) and tests it.  A WolfRAT
                # that never writes here (wantHash 0 everywhere) = version 5.
                ("pt_apply", ctypes.c_int32),       # WolfRAT: 1 = On, a player's own Extra is used;
                                                    # 0 = Off / Watch: the server Extra is
                ("pt_spread_ms", ctypes.c_int32),   # helper: 40 (the test spread)
                ("reserved6", ctypes.c_uint32 * 2),
                ("player_tune", _PlayerTune * SLOTS),
                # version 7, appended (tmp/lagcomp-v7/SPEC.md, 2026-12-01): the knife,
                # and people riding with the shooter are never rewound for his
                # bullets.  A WolfRAT that never writes knife_mode (0) = version 6
                # for the knife.  The crew rule has no switch.
                ("knife_mode", ctypes.c_int32),     # WolfRAT: 0 off, 1 watch, 2 on
                ("knife_ready", ctypes.c_uint32),   # helper: 1 = it found what the knife pass
                                                    # needs in this exe; 0 = it does nothing
                ("knife_stabs", ctypes.c_uint32),   # helper: stabs of rewound players seen
                ("knife_plain", ctypes.c_uint32),   # of those: plain JO has someone in reach
                ("knife_rewound", ctypes.c_uint32),  # of those: nobody in plain JO, someone
                                                    # where the stabber's rewind puts them
                ("knife_moved", ctypes.c_uint32),   # of knife_rewound: the stab was moved (mode 2)
                ("knife_held", ctypes.c_uint32),    # of knife_rewound: not moved, it would have
                                                    # put someone uninvolved in reach
                ("knife_what_if", ctypes.c_uint32 * WHATIF_COLS),   # stabs with someone in
                                                    # reach at each what-if column's rewind
                ("crew_ready", ctypes.c_uint32),    # helper: 1 = it can tell who rides with the
                                                    # shooter in this exe; 0 = rule off (version 6)
                ("crew_steps", ctypes.c_uint32),    # close bullet steps where a crew mate was
                                                    # left where they are
                ("crew_saved", ctypes.c_uint32),    # of those: the old rule would have put a
                                                    # hit on the crew mate, the new one does not
                ("reserved7", ctypes.c_uint32 * 8),
                # version 8, appended (2026-12-05): server send budget + hit fixes.
                ("send_budget_bytes", ctypes.c_int32),
                ("send_budget_ready", ctypes.c_uint32),
                ("send_budget_live", ctypes.c_int32),
                ("hit_fix_mode", ctypes.c_int32),
                ("corpse_passed", ctypes.c_uint32),
                ("order_saved", ctypes.c_uint32),
                ("live_bone_aligned", ctypes.c_uint32),
                ("send_budget_addr", ctypes.c_uint32),
                ("reserved8", ctypes.c_uint32 * 4),
                # version 9, appended (helper v10, 2026-12-17): the shot log's header.
                # The ring of records follows it in the helper's block (at
                # shot_log_offset) but is NOT part of this structure: it is read
                # apart, only the records that are new (drain_shot_log).
                ("shot_log_mode", ctypes.c_int32),        # WolfRAT: 1 = record
                ("shot_log_cap", ctypes.c_uint32),        # records in the ring (1,024)
                ("shot_log_rec_size", ctypes.c_uint32),   # bytes a record (184)
                ("shot_log_offset", ctypes.c_uint32),     # where the ring starts in the block
                ("shot_log_head", ctypes.c_uint32),       # records written (the helper)
                ("shot_log_read", ctypes.c_uint32),       # records taken (WolfRAT)
                ("shot_log_dropped", ctypes.c_uint32),    # ring full: not written
                ("shot_log_skipped", ctypes.c_uint32),    # ALLMISS over its rate limits
                ("shot_log_sampled_out", ctypes.c_uint32),  # HIT steps not in the 1-in-16
                ("shot_log_seen", ctypes.c_uint32 * 5),   # by kind 1..4, written or not
                ("reserved9", ctypes.c_uint32 * 3)]


class _TuneStep(ctypes.LittleEndianStructure):
    _pack_ = 4
    _fields_ = [("minute", ctypes.c_uint32), ("tick_count", ctypes.c_uint32),
                ("before_ms", ctypes.c_int32), ("after_ms", ctypes.c_int32),
                ("median_ms", ctypes.c_int32), ("have_median", ctypes.c_int32),
                ("samples", ctypes.c_uint32), ("window_mins", ctypes.c_uint32)]


SHARED_SIZE = ctypes.sizeof(_Shared)
_OFF = {name: getattr(_Shared, name).offset for name, _ in _Shared._fields_}
_MIN_SHARED_SIZE = _OFF["players"] + LEGACY_SLOTS * ctypes.sizeof(_Player)
_V2_SIZE = _OFF["tune_mode"]               # 26,344: a block this big has the target rows
_V3_SIZE = _OFF["bot_totals"]              # 28,420: a block this big has the auto-tuner
# Pinned to where the version 4 part ends, NOT SHARED_SIZE: a version 4 helper's
# block is this big for good, however far later versions grow.  Left on
# SHARED_SIZE it would call every version 4 helper "older than 4" - no bots
# row, no what-if table, and no owner stamp, so two WolfRATs would fight over
# the calls again.
_V4_SIZE = _OFF["device_steps"]            # 28,948: bots, what-if table, owner
# Pinned the same way: a version 5 helper's block is 28,964 bytes for good.
_V5_SIZE = _OFF["pt_apply"]                # 28,964: claymore shrapnel counted apart
# And a version 6 helper's block is 50,980 bytes for good.
_V6_SIZE = _OFF["knife_mode"]              # 50,980: auto-tune per player
_V7_SIZE = _OFF["send_budget_bytes"]       # 51,084: the knife, crew mates left alone
# Pinned too: a version 8 helper's block is 51,132 bytes for good.
_V8_SIZE = _OFF["shot_log_mode"]           # 51,132: send budget + hit fixes
_V9_SIZE = SHARED_SIZE                     # 51,200: the shot log's header (the ring follows)
_TUNE_ROW = ctypes.sizeof(_PlayerTune)
# The helper checks the same numbers when it is built (SPEC.md).
assert ctypes.sizeof(_WhatIf) == 68
assert _V3_SIZE == 28420, "the version 3 part of the block must not move"
assert _V4_SIZE == 28948, "the version 4 part of the block must not move"
assert _V5_SIZE == 28964, "the version 5 part of the block must not move"
assert _TUNE_ROW == 88
assert _OFF["player_tune"] == 28980
assert _V6_SIZE == 50980, "the version 6 part of the block must not move"
assert _V7_SIZE == 51084, "the version 7 part of the block must not move"
assert _V8_SIZE == 51132, "the version 8 part of the block must not move"
assert _V9_SIZE == ctypes.sizeof(_Shared) == 51200, "the version 9 header ends at 51,200 bytes"
assert _OFF["shot_log_head"] == 51148 and _OFF["shot_log_read"] == 51152
assert _OFF["shot_log_seen"] == 51168 and _OFF["reserved9"] == 51188
assert _OFF["owner_heartbeat"] == _OFF["owner_pid"] + 4


def _clamp_budget(value: int) -> int:
    v = int(value)
    if v <= 0:
        return SEND_BUDGET_OFF
    return max(SEND_BUDGET_STOCK, min(SEND_BUDGET_MAX, v))


@dataclass
class Settings:
    observe: bool = False
    extra_ms: int = DEFAULT_EXTRA_MS
    max_ms: int = DEFAULT_MAX_MS
    min_ping_ms: int = DEFAULT_MIN_PING_MS
    tune_mode: int = TUNE_OFF
    knife_mode: int = DEFAULT_KNIFE_MODE
    send_budget: int = DEFAULT_SEND_BUDGET

    def clamp(self) -> "Settings":
        return Settings(bool(self.observe), max(-200, min(300, int(self.extra_ms))),
                        max(50, min(900, int(self.max_ms))),
                        max(0, min(500, int(self.min_ping_ms))),
                        max(TUNE_OFF, min(TUNE_APPLY, int(self.tune_mode))),
                        max(KNIFE_OFF, min(KNIFE_ON, int(self.knife_mode))),
                        _clamp_budget(self.send_budget))

    def same_core(self, other: Optional["Settings"]) -> bool:
        """True when only tune_mode or knife_mode changed (so counters do not
        need to restart: neither changes how a bullet is judged for everyone)."""
        if other is None:
            return False
        return (self.observe, self.extra_ms, self.max_ms, self.min_ping_ms) == (
            other.observe, other.extra_ms, other.max_ms, other.min_ping_ms)


@dataclass
class PlayerStats:
    slot: int
    name: str
    ping: int
    rewind_ms: int
    tests: int
    hits: int
    plain_hits: int
    gained: int
    lost: int


@dataclass
class TargetStats:
    slot: int
    name: str
    ping: int
    close_low: int          # shots from players under the minimum ping (plain JO)
    hits_low: int
    close_lag: int          # shots from rewound players, rewound answer
    hits_lag: int
    close_lag_plain: int    # the same shots, plain JO's answer
    plain_lag: int
    gained: int
    lost: int


@dataclass
class BandStats:
    """Everyone whose ping is in one band, as targets."""
    label: str
    players: int = 0
    close_low: int = 0
    hits_low: int = 0
    close_lag: int = 0
    hits_lag: int = 0
    close_lag_plain: int = 0
    plain_lag: int = 0
    gained: int = 0
    lost: int = 0
    cal_total: int = 0
    cal_median: Optional[int] = None

    @staticmethod
    def percent(hits: int, close: int) -> Optional[float]:
        return hits * 100.0 / close if close else None

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in (
            "label", "players", "close_low", "hits_low", "close_lag", "hits_lag",
            "close_lag_plain", "plain_lag", "gained", "lost", "cal_total", "cal_median")}


def band_of(ping: int) -> int:
    return 0 if ping < 80 else 1 if ping < 150 else 2


@dataclass
class WhatIfRow:
    """One SHOOTER ping band of the what-if table: how many of the same bullet
    steps would have hit at each rewind (see Stats.what_if_offsets)."""
    label: str              # "under 50", "50-79", ... "200+"
    min_ping: int           # the band's lowest ping
    steps: int              # bullet steps judged (a live person was near)
    hits: list              # per column: hit a live person (player or bot)
    hits_human: list        # per column: hit a live human player

    def as_dict(self) -> dict:
        return {"band": self.label, "min_ping": self.min_ping, "steps": self.steps,
                "hits": list(self.hits), "human": list(self.hits_human)}


def what_if_band_labels(min_pings) -> list:
    """Band names from their lowest pings: (0, 50, 80) -> under 50, 50-79, 80+."""
    lows = [int(p) for p in min_pings]
    if any(b <= a for a, b in zip(lows, lows[1:])):
        lows = list(WHATIF_BAND_MIN_PING[:len(lows)])    # not filled in: the helper's own
    out = []
    for i, low in enumerate(lows):
        if i + 1 == len(lows):
            out.append(f"{low}+")
        elif i == 0 and low <= 0:
            out.append(f"under {lows[1]}")
        else:
            out.append(f"{low}-{lows[i + 1] - 1}")
    return out


def what_if_column_label(offset_ms: int) -> str:
    return "Plain JO" if offset_ms == WHATIF_PLAIN else "ping %+d" % offset_ms


@dataclass
class PlayerTuneRow:
    """One slot of the version 6 per-player tune rows (see _PlayerTune).  name /
    ping / entity are the slot's player row (empty: no player now)."""
    slot: int
    name: str
    ping: int
    entity: int
    want_hash: int = 0
    want_extra_ms: int = 0
    want_seq: int = 0
    use_extra_ms: int = 0
    use_seq: int = 0
    use_on: int = 0
    use_entity: int = 0
    center_ms: int = 0
    steps: int = 0
    center_hits: int = 0
    down_wins: int = 0
    down_losses: int = 0
    up_wins: int = 0
    up_losses: int = 0
    what_if_hits: list = field(default_factory=list)

    @property
    def present(self) -> bool:
        return bool(self.entity)

    def counters(self) -> tuple:
        """(steps, centre hits, down wins, down losses, up wins, up losses)."""
        return (self.steps, self.center_hits, self.down_wins, self.down_losses,
                self.up_wins, self.up_losses)

    @property
    def adopted(self) -> bool:
        """The helper has taken on the value WolfRAT wrote last."""
        return bool(self.want_seq) and self.use_seq == self.want_seq


@dataclass
class TuneStep:
    minute: int
    tick_count: int
    before_ms: int
    after_ms: int
    median_ms: Optional[int]
    samples: int
    window_mins: int

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in (
            "minute", "tick_count", "before_ms", "after_ms",
            "median_ms", "samples", "window_mins")}


@dataclass
class Stats:
    tests: int = 0
    hits: int = 0
    plain_hits: int = 0
    gained: int = 0
    lost: int = 0
    seconds: int = 0
    tick_us: int = 16000
    cal_total: int = 0
    cal_median: Optional[int] = None       # the old calibration (best rewind - ping, ms):
                                           # still read, no longer shown (2026-12-01)
    cal_low: Optional[int] = None          # quartiles
    cal_high: Optional[int] = None
    players: list = field(default_factory=list)
    since: int = 0                         # the server's tick count when counting began
    has_targets: bool = False              # helper version 2 or later
    targets: list = field(default_factory=list)
    bands: list = field(default_factory=list)
    has_tuner: bool = False                # helper version 3 or later
    tune_mode: int = TUNE_OFF
    tune_value_ms: int = DEFAULT_EXTRA_MS
    tune_median_ms: Optional[int] = None
    tune_samples: int = 0
    tune_window_mins: int = 0
    tune_decisions: int = 0
    tune_log: list = field(default_factory=list)
    has_v4: bool = False                   # helper version 4 or later
    bot_totals: Optional[BandStats] = None     # AI soldiers as targets (label "Bots (AI)")
    dead_hits: int = 0                     # hits on dead bodies: counted apart, not in hits
    dead_plain_hits: int = 0
    near_steps: int = 0
    low_tests: int = 0
    tracked_persons: int = 0               # people the helper follows now (players + bots)
    tracked_bots: int = 0
    what_if: list = field(default_factory=list)            # WhatIfRow, one per shooter band
    what_if_offsets: list = field(default_factory=list)    # ms per column; WHATIF_PLAIN = plain JO
    has_v5: bool = False                   # helper version 5 or later
    device_steps: int = 0                  # claymore shrapnel bullet steps: plain JO, never
    device_hits: int = 0                   #   rewound, counted apart (not in tests / hits)
    device_rule: int = 0                   # 1 = the helper can tell a claymore's rounds apart on
                                           # this exe; 0 = it cannot, they are rewound as before
    has_v6: bool = False                   # helper version 6 or later: auto-tune per player
    pt_apply: int = 0                      # 1 = the players' own Extras are used (On)
    pt_spread_ms: int = 0                  # the helper's test spread (40)
    player_tune: list = field(default_factory=list)   # PlayerTuneRow: every slot with a
                                           # player, and any empty slot WolfRAT still holds a value in
    has_v7: bool = False                   # helper version 7 or later: the knife, crew mates
    knife_mode: int = KNIFE_OFF            # what the helper holds: 0 off, 1 watch, 2 on
    knife_ready: int = 0                   # 1 = the helper can do the knife on this exe
    knife_stabs: int = 0                   # stabs of rewound players seen
    knife_plain: int = 0                   # of those: plain JO already had someone in reach
    knife_rewound: int = 0                 # of those: only the stabber's rewind had someone
    knife_moved: int = 0                   # of knife_rewound: the stab was moved (On)
    knife_held: int = 0                    # of knife_rewound: held back (someone uninvolved near)
    knife_what_if: list = field(default_factory=list)   # per what-if column: stabs in reach
    crew_ready: int = 0                    # 1 = the helper can tell who rides with the shooter
    crew_steps: int = 0                    # close bullet steps with a crew mate left alone
    crew_saved: int = 0                    # of those: hits the old rule put on the crew mate
    has_v8: bool = False                   # helper version 8 or later: send budget + hit fixes
    send_budget_bytes: int = 0             # what WolfRAT asked for (0 = stock 600)
    send_budget_ready: int = 0             # 1 = g_EntitySendBudget found in this exe
    send_budget_live: int = 0              # current value in the server
    hit_fix_mode: int = 0                  # 1 = corpse/order/live-bone fixes active
    corpse_passed: int = 0                 # dead-body bone checks skipped
    order_saved: int = 0                   # closer live person beat an earlier array slot
    live_bone_aligned: int = 0             # bone checks aligned to live entity->Position
    send_budget_addr: int = 0              # address of g_EntitySendBudget in the server
    has_v9: bool = False                   # helper version 10 (block 9): the shot log
    shot_log_mode: int = 0                 # what the helper holds: 1 = recording
    shot_log_cap: int = 0                  # records in its ring
    shot_log_rec_size: int = 0             # bytes a record
    shot_log_offset: int = 0               # where the ring starts in the block
    shot_log_head: int = 0                 # records written since the helper was loaded
    shot_log_read: int = 0                 # records taken by WolfRAT
    shot_log_dropped: int = 0              # the ring was full
    shot_log_skipped: int = 0              # ALLMISS over the helper's rate limits
    shot_log_sampled_out: int = 0          # HIT steps the 1-in-16 sample left out
    shot_log_seen: list = field(default_factory=list)   # by kind: [0, LOST, GAINED, ALLMISS, HIT]
    block_size: int = 0                    # the size the helper's block says it is

    @property
    def gain_percent(self) -> Optional[float]:
        if not self.plain_hits:
            return None
        return (self.hits - self.plain_hits) * 100.0 / self.plain_hits

    def what_if_best(self, min_ping_ms: int = 0) -> tuple:
        """(bullets, best columns) over the shooter bands at or above the
        minimum ping: the rewinds that would have scored the most hits.  Under
        WHATIF_MIN_BULLETS bullets the columns are empty (not enough yet)."""
        rows = [r for r in self.what_if if r.min_ping >= min_ping_ms] or self.what_if[-1:]
        bullets = sum(r.steps for r in rows)
        totals = [sum(r.hits[c] for r in rows) for c in range(len(self.what_if_offsets))]
        if bullets < WHATIF_MIN_BULLETS or not totals or not max(totals):
            return bullets, []
        return bullets, [c for c, n in enumerate(totals) if n == max(totals)]

    def what_if_compact(self) -> dict:
        """The what-if table for the history and the event log: bands with
        bullets only; offset None = plain JO."""
        return {"offsets": [None if o == WHATIF_PLAIN else o for o in self.what_if_offsets],
                "rows": [r.as_dict() for r in self.what_if if r.steps]}


@dataclass
class State:
    kind: str
    base: int = 0                     # helper module base in the server
    shared: int = 0                   # address of its block
    ready: bool = False
    error: str = ""
    observe: bool = False
    settings: Optional[Settings] = None
    stats: Optional[Stats] = None
    alive: bool = False               # the server ticked in the last 3 s
    has_v4: bool = False              # this helper's block is version 4 or later
    owner_pid: int = 0                # the WolfRAT that says it runs it (v4; 0 = nobody yet)
    owner_age_ms: Optional[int] = None    # how long ago it last said so (None = never)
    helper_dir: str = ""              # OLD only: the folder that helper was loaded from

    @property
    def on(self) -> bool:
        return self.kind == ON


def histogram_quantiles(cal) -> tuple[Optional[int], Optional[int], Optional[int]]:
    """(lower quartile, median, upper quartile) of best rewind - ping, ms."""
    total = sum(cal)
    if not total:
        return None, None, None
    out = []
    for q in (0.25, 0.5, 0.75):
        target, run = q * total, 0
        for i, n in enumerate(cal):
            run += n
            if run >= target:
                out.append(BIN_MIN + i * BIN_MS + BIN_MS // 2)
                break
    return out[0], out[1], out[2]


def parse_stats(raw: bytes, now_ticks: Optional[int] = None) -> tuple[_Shared, Stats]:
    if len(raw) < _MIN_SHARED_SIZE:
        raise LagCompError("short read of the lag compensation block")
    ver, sz = struct.unpack_from("<II", raw, 4)
    has_targets = len(raw) >= _V2_SIZE and ver >= 2 and sz >= _V2_SIZE
    has_tuner = len(raw) >= _V3_SIZE and ver >= 3 and sz >= _V3_SIZE
    has_v4 = len(raw) >= _V4_SIZE and ver >= 4 and sz >= _V4_SIZE
    has_v5 = len(raw) >= _V5_SIZE and ver >= 5 and sz >= _V5_SIZE
    has_v6 = len(raw) >= _V6_SIZE and ver >= 6 and sz >= _V6_SIZE
    has_v7 = len(raw) >= _V7_SIZE and ver >= 7 and sz >= _V7_SIZE
    has_v8 = len(raw) >= _V8_SIZE and ver >= 8 and sz >= _V8_SIZE
    has_v9 = len(raw) >= _V9_SIZE and ver >= 9 and sz >= _V9_SIZE
    if len(raw) < SHARED_SIZE:
        raw = raw + b"\0" * (SHARED_SIZE - len(raw))
    shared = _Shared.from_buffer_copy(raw[:SHARED_SIZE])
    if now_ticks is None:
        now_ticks = _tick_count()
    if shared.reset_seq != shared.seen_reset_seq:
        # Cleared, but the server applies it on its next tick (an empty server
        # does not tick): show it cleared now.
        shared.tests = shared.hits = shared.plain_hits = shared.gained = shared.lost = 0
        shared.cal_total = 0
        for i in range(BINS):
            shared.cal[i] = 0
        for p in shared.players:
            p.tests = p.hits = p.plain_hits = p.gained = p.lost = 0
        saved_mode = shared.tune_mode
        ctypes.memset(ctypes.addressof(shared) + _OFF["targets"], 0,
                      _V3_SIZE - _OFF["targets"])
        shared.tune_mode = saved_mode
        shared.tune_value_ms = shared.extra_ms
        shared.stats_since = now_ticks
        # Version 4: the counters go; the owner, the column offsets, the band
        # pings and who is tracked now stay (as the helper's own reset does).
        ctypes.memset(ctypes.addressof(shared) + _OFF["bot_totals"], 0, ctypes.sizeof(_Target))
        shared.dead_hits = shared.dead_plain_hits = shared.near_steps = shared.low_tests = 0
        ctypes.memset(ctypes.addressof(shared) + _OFF["what_if"], 0,
                      ctypes.sizeof(_WhatIf) * WHATIF_BANDS)
        # Version 5: the two claymore counters go; device_rule is what the
        # helper found in this exe, not a count, and stays.
        shared.device_steps = shared.device_hits = 0
        # Version 6: each slot's tune counters go (steps .. whatIfHits); the want
        # and use fields, the centre and the entity stay (SPEC.md, rule 6).
        if has_v6:
            for t in shared.player_tune:
                t.steps = t.center_hits = 0
                t.down_wins = t.down_losses = t.up_wins = t.up_losses = 0
                for c in range(WHATIF_COLS):
                    t.what_if_hits[c] = 0
        # Version 7: the knife and crew counters go; the knife mode (WolfRAT's)
        # and the two "ready" flags (what the helper found in this exe) stay.
        if has_v7:
            shared.knife_stabs = shared.knife_plain = shared.knife_rewound = 0
            shared.knife_moved = shared.knife_held = 0
            for c in range(WHATIF_COLS):
                shared.knife_what_if[c] = 0
            shared.crew_steps = shared.crew_saved = 0
        if has_v8:
            shared.corpse_passed = shared.order_saved = shared.live_bone_aligned = 0
    cal = list(shared.cal)
    low, mid, high = histogram_quantiles(cal)
    stats = Stats(shared.tests, shared.hits, shared.plain_hits, shared.gained,
                  shared.lost, max(0, ((now_ticks - shared.stats_since) & 0xFFFFFFFF) // 1000),
                  shared.tick_us or 16000, shared.cal_total, mid, low, high,
                  since=shared.stats_since)
    for i, p in enumerate(shared.players):
        if not p.entity:
            continue
        name = p.name.split(b"\0")[0].decode("latin-1", "replace")
        stats.players.append(PlayerStats(i, name, p.ping, p.rewind_ms, p.tests, p.hits,
                                         p.plain_hits, p.gained, p.lost))
    stats.has_targets = has_targets
    if has_targets:
        bands = [BandStats(label) for label in BAND_LABELS]
        for p in stats.players:
            t = shared.targets[p.slot]
            stats.targets.append(TargetStats(p.slot, p.name, p.ping, t.close_low, t.hits_low,
                                             t.close_lag, t.hits_lag, t.close_lag_plain,
                                             t.plain_lag, t.gained, t.lost))
            bands[band_of(p.ping)].players += 1        # on now
        for i, b in enumerate(bands):
            # The helper's own totals: kept when a player leaves.
            t = shared.band_totals[i]
            for k, _ in _Target._fields_:
                setattr(b, k, getattr(t, k))
            b.cal_total = shared.band_cal_total[i]
            b.cal_median = histogram_quantiles(list(shared.band_cal[i]))[1]
        stats.bands = bands
    stats.has_tuner = has_tuner
    if has_tuner:
        stats.tune_mode = int(shared.tune_mode)
        stats.tune_value_ms = int(shared.tune_value_ms)
        stats.tune_median_ms = int(shared.tune_median_ms) if shared.tune_have_median else None
        stats.tune_samples = int(shared.tune_samples)
        stats.tune_window_mins = int(shared.tune_window_mins)
        stats.tune_decisions = int(shared.tune_decisions)
        steps = []
        raw_log = bytes(shared.tune_log)
        step_sz = ctypes.sizeof(_TuneStep)
        for i in range(TUNE_LOG):
            st = _TuneStep.from_buffer_copy(raw_log[i * step_sz:(i + 1) * step_sz])
            if st.minute > 0:
                steps.append(TuneStep(
                    int(st.minute), int(st.tick_count), int(st.before_ms), int(st.after_ms),
                    int(st.median_ms) if st.have_median else None,
                    int(st.samples), int(st.window_mins)))
        steps.sort(key=lambda x: x.minute)
        stats.tune_log = steps
    stats.has_v4 = has_v4
    if has_v4:
        bots = BandStats(BOTS_LABEL, players=int(shared.tracked_bots))
        for k, _ in _Target._fields_:
            setattr(bots, k, getattr(shared.bot_totals, k))
        stats.bot_totals = bots
        stats.dead_hits = int(shared.dead_hits)
        stats.dead_plain_hits = int(shared.dead_plain_hits)
        stats.near_steps = int(shared.near_steps)
        stats.low_tests = int(shared.low_tests)
        stats.tracked_persons = int(shared.tracked_persons)
        stats.tracked_bots = int(shared.tracked_bots)
        stats.what_if_offsets = [int(o) for o in shared.what_if_offset_ms]
        if len(set(stats.what_if_offsets)) < WHATIF_COLS:
            stats.what_if_offsets = list(WHATIF_OFFSETS)      # not filled in: the helper's own
        lows = [int(p) for p in shared.what_if_band_min_ping]
        if any(b <= a for a, b in zip(lows, lows[1:])):
            lows = list(WHATIF_BAND_MIN_PING)
        for label, low, w in zip(what_if_band_labels(lows), lows, shared.what_if):
            stats.what_if.append(WhatIfRow(label, low, int(w.steps), [int(n) for n in w.hits],
                                           [int(n) for n in w.hits_human]))
    # Only a block that says 5 AND is that big: past the end of a version 4
    # helper's block there is other memory of that helper, not these counters.
    stats.has_v5 = has_v5
    if has_v5:
        stats.device_steps = int(shared.device_steps)
        stats.device_hits = int(shared.device_hits)
        stats.device_rule = int(shared.device_rule)
    # The same for version 6: past the end of a version 5 block is that helper's
    # other memory, never want / use fields or counters.
    stats.has_v6 = has_v6
    if has_v6:
        stats.pt_apply = int(shared.pt_apply)
        stats.pt_spread_ms = int(shared.pt_spread_ms)
        stats.player_tune = player_tune_rows(shared)
    # And for version 7: past the end of a version 6 block there is no knife
    # mode and no counter.  An older helper never does the knife.
    stats.has_v7 = has_v7
    if has_v7:
        # As the helper reads it: anything but watch and on is off.
        mode = int(shared.knife_mode)
        stats.knife_mode = mode if mode in (KNIFE_WATCH, KNIFE_ON) else KNIFE_OFF
        stats.knife_ready = int(shared.knife_ready)
        stats.knife_stabs = int(shared.knife_stabs)
        stats.knife_plain = int(shared.knife_plain)
        stats.knife_rewound = int(shared.knife_rewound)
        stats.knife_moved = int(shared.knife_moved)
        stats.knife_held = int(shared.knife_held)
        stats.knife_what_if = [int(n) for n in shared.knife_what_if]
        stats.crew_ready = int(shared.crew_ready)
        stats.crew_steps = int(shared.crew_steps)
        stats.crew_saved = int(shared.crew_saved)
    stats.has_v8 = has_v8
    if has_v8:
        stats.send_budget_bytes = _clamp_budget(shared.send_budget_bytes)
        stats.send_budget_ready = int(shared.send_budget_ready)
        stats.send_budget_live = int(shared.send_budget_live)
        stats.hit_fix_mode = int(shared.hit_fix_mode)
        stats.corpse_passed = int(shared.corpse_passed)
        stats.order_saved = int(shared.order_saved)
        stats.live_bone_aligned = int(shared.live_bone_aligned)
        stats.send_budget_addr = int(shared.send_budget_addr)
    # Version 9 (helper v10): the shot log's header. A pending reset does not clear it
    # (neither does the helper's own reset: it is a log, not a count of this session).
    stats.block_size = int(sz)
    stats.has_v9 = has_v9
    if has_v9:
        stats.shot_log_mode = int(shared.shot_log_mode)
        stats.shot_log_cap = int(shared.shot_log_cap)
        stats.shot_log_rec_size = int(shared.shot_log_rec_size)
        stats.shot_log_offset = int(shared.shot_log_offset)
        stats.shot_log_head = int(shared.shot_log_head)
        stats.shot_log_read = int(shared.shot_log_read)
        stats.shot_log_dropped = int(shared.shot_log_dropped)
        stats.shot_log_skipped = int(shared.shot_log_skipped)
        stats.shot_log_sampled_out = int(shared.shot_log_sampled_out)
        stats.shot_log_seen = [int(n) for n in shared.shot_log_seen]
        if ver == 10:
            stats.shot_log_seen.extend(shared.reserved9[:2])  # ALTONLY, SWITCH
    return shared, stats


def player_tune_rows(shared: _Shared) -> list:
    """The version 6 tune rows worth looking at: every slot with a player, and
    every empty slot that still holds a value from WolfRAT (to be cleared)."""
    rows = []
    for i in range(SLOTS):
        p = shared.players[i]
        t = shared.player_tune[i]
        if not p.entity and not t.want_hash and not t.want_seq:
            continue
        name = p.name.split(b"\0")[0].decode("latin-1", "replace") if p.entity else ""
        rows.append(PlayerTuneRow(
            i, name, int(p.ping) if p.entity else 0, int(p.entity),
            int(t.want_hash), int(t.want_extra_ms), int(t.want_seq),
            int(t.use_extra_ms), int(t.use_seq), int(t.use_on), int(t.use_entity),
            int(t.center_ms), int(t.steps), int(t.center_hits),
            int(t.down_wins), int(t.down_losses), int(t.up_wins), int(t.up_losses),
            [int(n) for n in t.what_if_hits]))
    return rows


# ------------------------------------------------- auto-tune per player (v6)
def name_hash(name) -> int:
    """FNV-1a 32 of a player's name as the helper holds it in ``players[].name``:
    the bytes up to the first NUL, at most 31; a hash of 0 becomes 1 (0 means
    "no own value").  A str is the latin-1 text parse_stats made of those bytes."""
    data = name if isinstance(name, (bytes, bytearray)) else str(name).encode("latin-1", "replace")
    return fnv1a32(bytes(data).split(b"\0", 1)[0][:31]) or 1


def fnv1a32(data: bytes) -> int:
    h = 0x811C9DC5
    for b in data:
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return h


def personal_extra(value_ms: int, server_extra_ms: int, ping_ms: int) -> int:
    """The helper's PersonalExtra (SPEC.md, rule 1): a player's own Extra as the
    helper uses it.  Above the server Extra at most +40 and at most 250 ms of
    ping + Extra (if ping + server Extra is past that already, no increase);
    down to no rewind at all (Extra = -ping).  The maximum rewind still applies
    afterwards, as for everyone."""
    g, value, rtt = int(server_extra_ms), int(value_ms), int(ping_ms)
    if value > g:
        value = min(value, g + PT_UP_LIMIT_MS, max(g, PT_UP_TOTAL_MS - rtt))
    if value < -rtt:
        value = -rtt
    return value


def server_extra(state: Optional["State"]) -> int:
    """The helper's EffectiveExtraMs: the Extra of everyone without an own
    value.  The block's Extra - unless the server-wide auto-tune of an older
    WolfRAT is still applying a value of its own there."""
    stats = state.stats if state is not None else None
    if stats is not None and stats.has_tuner and stats.tune_mode == TUNE_APPLY:
        return int(stats.tune_value_ms)
    if state is not None and state.settings is not None:
        return int(state.settings.extra_ms)
    return DEFAULT_EXTRA_MS


def write_pt_apply(memory, shared: int, apply: bool) -> None:
    """ptApply: 1 = On (the players' own Extras are used), 0 = Off / Watch."""
    memory.write(shared + _OFF["pt_apply"], struct.pack("<i", 1 if apply else 0))


def write_want(memory, shared: int, slot: int, want_hash: int, want_extra_ms: int,
               want_seq: int) -> None:
    """One slot's want fields, in the order the helper relies on: the value
    first, then whose it is, then the number that says it is new.  The hash
    before the value could let the helper take the slot's previous player's
    value on for the new one (a new player's first value is taken at once)."""
    if not 0 <= slot < SLOTS:
        raise ValueError("slot out of range")
    row = shared + _OFF["player_tune"] + slot * _TUNE_ROW
    memory.write(row + _PlayerTune.want_extra_ms.offset, struct.pack("<i", int(want_extra_ms)))
    memory.write(row + _PlayerTune.want_hash.offset, struct.pack("<I", int(want_hash) & 0xFFFFFFFF))
    memory.write(row + _PlayerTune.want_seq.offset, struct.pack("<I", int(want_seq) & 0xFFFFFFFF))


def next_seq(seq: int) -> int:
    """The next wantSeq: one more, never 0."""
    return ((int(seq) + 1) & 0xFFFFFFFF) or 1


def tune_changes(stats: Optional[Stats], wants: dict, apply: bool) -> tuple:
    """What it takes to bring a version 6 block to what WolfRAT wants:
    (ptApply differs, [(slot, hash, Extra ms, next wantSeq), ...]).

    ``wants`` = {slot: (hash, Extra ms)} for the players who get an own value
    now; every other slot is cleared (hash 0 = the server Extra).  A slot is
    written only when it differs from the block, with the next wantSeq taken
    from the block itself (a restarted WolfRAT carries on the numbering)."""
    if stats is None or not stats.has_v6:
        return False, []
    rows = {r.slot: r for r in stats.player_tune}
    out = []
    for slot in sorted(set(rows) | set(wants)):
        want_hash, want_extra = wants.get(slot, (0, 0))
        r = rows.get(slot)
        have_hash = r.want_hash if r else 0
        have_extra = r.want_extra_ms if r else 0
        if not want_hash:
            if not have_hash:
                continue                      # no own value, and none held
            want_extra = have_extra           # cleared: only the hash says so
        elif have_hash == want_hash and have_extra == want_extra:
            continue
        out.append((slot, want_hash, want_extra, next_seq(r.want_seq if r else 0)))
    return bool(stats.pt_apply) != bool(apply), out


def sync_player_tune(memory, state: Optional["State"], wants: dict, apply: bool) -> list:
    """Write what tune_changes found into this WolfRAT's own running helper
    (ptApply first, then each slot).  Returns the slots written.  Nothing for an
    older block, or a helper this WolfRAT does not run."""
    if state is None or not state.on or not state.shared or not state.stats:
        return []
    s = state.stats
    apply_differs, changes = tune_changes(s, wants, apply)
    if apply_differs:
        write_pt_apply(memory, state.shared, apply)
        s.pt_apply = 1 if apply else 0
    rows = {r.slot: r for r in s.player_tune}
    for slot, want_hash, want_extra, seq in changes:
        write_want(memory, state.shared, slot, want_hash, want_extra, seq)
        r = rows.get(slot)
        if r is not None:
            r.want_hash, r.want_extra_ms, r.want_seq = want_hash, want_extra, seq
    return [slot for slot, *_ in changes]


# ------------------------------------------------------------ the knife (v7)
def knife_mode_for(settings: "Settings") -> int:
    """The knife mode that goes into the helper for these settings.  With
    "Watch only" ticked no hit may change, so On is written as Watch."""
    mode = max(KNIFE_OFF, min(KNIFE_ON, int(settings.knife_mode)))
    return min(mode, KNIFE_WATCH) if settings.observe else mode


def write_knife_mode(memory, shared: int, mode: int) -> None:
    """knifeMode: 0 = off, 1 = watch (count, never move), 2 = on.  Only for a
    version 7 block: an older one has no room for it."""
    mode = max(KNIFE_OFF, min(KNIFE_ON, int(mode)))
    memory.write(shared + _OFF["knife_mode"], struct.pack("<i", mode))


def _tick_count() -> int:
    if sys.platform == "win32":
        return ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF
    return 0


# ------------------------------------------------------------ the helper DLL
def bundled_dll_path() -> Optional[str]:
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", None)
        if base:
            p = os.path.join(base, "wolfrat", DLL_NAME)
            if os.path.exists(p):
                return p
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), DLL_NAME)
    return p if os.path.exists(p) else None


_bundled_bytes: Optional[bytes] = None   # read once: the temp folder can vanish later


def _helper_bytes() -> bytes:
    """The bundled helper, read on first use and kept.  A long-running WolfRAT
    cannot count on its own temp folder: a temp clean-up deleted the helper from
    a live one (2026-10-23) and the next server restart could not load it."""
    global _bundled_bytes
    if _bundled_bytes is None:
        src = bundled_dll_path()
        if not src:
            raise LagCompError("WolfRAT's lag compensation helper is missing from this build.")
        try:
            with open(src, "rb") as fh:
                _bundled_bytes = fh.read()
        except OSError as exc:
            raise LagCompError("WolfRAT's lag compensation helper is not available: WolfRAT "
                               f"could not read its own copy ({exc.strerror or exc}).") from exc
    return _bundled_bytes


HELPER_NOT_AVAILABLE = "WolfRAT's lag compensation helper is not available"


def materialize_dll(data_dir: str) -> tuple[str, str, bytes]:
    """Copy the bundled helper to data_dir/wolfrat_lagcomp_<sha8>.dll (a copy the
    server still holds is never in the way).  Returns (path, file name, bytes).

    Raises LagCompError, also when Windows refuses the copy (an antivirus that
    blocks or removes the file, a folder WolfRAT may not write to): that used
    to escape as PermissionError and stop WolfRAT opening (review 2026-12-15,
    Server 1)."""
    data = _helper_bytes()
    sha = hashlib.sha256(data).hexdigest()[:8]
    name = LOADED_PREFIX + sha + ".dll"
    dest = os.path.join(data_dir, name)
    try:
        if not os.path.exists(dest):
            os.makedirs(data_dir, exist_ok=True)
            tmp = dest + ".tmp"
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, dest)
    except OSError as exc:
        raise LagCompError(
            f"{HELPER_NOT_AVAILABLE}: Windows would not let WolfRAT write {name} into "
            f"its folder ({exc.strerror or exc}). An antivirus may have blocked it; "
            "allow that file, or the WolfRAT folder, and WolfRAT tries again.") from exc
    return dest, name, data


def export_rva(image: bytes, name: bytes, mapped: bool = False) -> Optional[int]:
    """RVA of an export in a PE (file bytes, or a mapped image when mapped=True)."""
    try:
        pe = struct.unpack_from("<I", image, 0x3C)[0]
        if image[pe:pe + 4] != b"PE\0\0":
            return None
        opt = pe + 24
        magic = struct.unpack_from("<H", image, opt)[0]
        dd = opt + (96 if magic == 0x10B else 112)
        exp_rva, exp_size = struct.unpack_from("<II", image, dd)
        if not exp_rva:
            return None
        sections = []
        nsec = struct.unpack_from("<H", image, pe + 6)[0]
        sec = opt + struct.unpack_from("<H", image, pe + 20)[0]
        for i in range(nsec):
            vsize, va, raw_size, raw_ptr = struct.unpack_from("<IIII", image, sec + i * 40 + 8)
            sections.append((va, max(vsize, raw_size), raw_ptr))

        def off(rva: int) -> int:
            if mapped:
                return rva
            for va, size, raw in sections:
                if va <= rva < va + size:
                    return rva - va + raw
            raise ValueError("rva outside sections")

        e = off(exp_rva)
        n_names, f_rva, n_rva, o_rva = struct.unpack_from("<I", image, e + 24)[0], *struct.unpack_from("<III", image, e + 28)
        for i in range(n_names):
            name_rva = struct.unpack_from("<I", image, off(n_rva) + 4 * i)[0]
            n0 = off(name_rva)
            end = image.index(b"\0", n0)
            if image[n0:end] == name:
                ordinal = struct.unpack_from("<H", image, off(o_rva) + 2 * i)[0]
                return struct.unpack_from("<I", image, off(f_rva) + 4 * ordinal)[0]
    except Exception:
        return None
    return None


# ------------------------------------------------------- the server process
_PROCESS_CREATE_THREAD = 0x0002
_PROCESS_VM_OPERATION = 0x0008
_PROCESS_VM_READ = 0x0010
_PROCESS_VM_WRITE = 0x0020
_PROCESS_QUERY_INFORMATION = 0x0400
_LIST_MODULES_32BIT = 0x01
_WAIT_OBJECT_0 = 0
# How long the window waits for the server to load the helper.  This runs on
# WolfRAT's window thread: 15 s froze the whole window against a hung server,
# again every retry (review 2026-12-15, Server 27).  A healthy server loads it
# in milliseconds; a slow one goes on loading, and the next try (5 s later)
# picks that same load up instead of starting another (_pending_loads).
LOAD_WAIT_MS = 1500
# (pid, helper path) -> (load thread handle, path buffer in the server) of a
# load the server had not finished when the wait ran out.
_pending_loads: dict = {}


class ServerProcess:
    """Module list, reads and helper loading in a 32-bit server process."""

    def __init__(self, pid: int, read_only: bool = False):
        self.pid = pid
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = ctypes.c_void_p
        k.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
        k.ReadProcessMemory.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t))
        k.WriteProcessMemory.argtypes = k.ReadProcessMemory.argtypes
        k.VirtualAllocEx.restype = ctypes.c_void_p
        k.VirtualAllocEx.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                     ctypes.c_uint32, ctypes.c_uint32)
        k.VirtualFreeEx.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                    ctypes.c_uint32)
        k.CreateRemoteThread.restype = ctypes.c_void_p
        k.CreateRemoteThread.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                         ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                                         ctypes.c_void_p)
        k.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        k.GetExitCodeThread.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32))
        k.CloseHandle.argtypes = (ctypes.c_void_p,)
        k.K32EnumProcessModulesEx.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                                              ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32)
        k.K32GetModuleBaseNameW.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p,
                                            ctypes.c_uint32)
        k.K32GetModuleFileNameExW.argtypes = k.K32GetModuleBaseNameW.argtypes
        self._k = k
        access = _PROCESS_VM_READ | _PROCESS_QUERY_INFORMATION
        if not read_only:
            access |= _PROCESS_CREATE_THREAD | _PROCESS_VM_OPERATION | _PROCESS_VM_WRITE
        self._h = k.OpenProcess(access, False, pid)
        if not self._h:
            raise LagCompError("Windows would not let WolfRAT open the server process "
                               "(run WolfRAT as administrator?).")

    def close(self) -> None:
        if self._h:
            self._k.CloseHandle(self._h)
            self._h = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def read(self, address: int, size: int) -> bytes:
        buf = ctypes.create_string_buffer(size)
        done = ctypes.c_size_t()
        if not self._k.ReadProcessMemory(self._h, ctypes.c_void_p(address), buf, size,
                                         ctypes.byref(done)) or done.value != size:
            raise LagCompError("Could not read the server's memory (has it closed?).")
        return buf.raw

    def write(self, address: int, data: bytes) -> None:
        done = ctypes.c_size_t()
        if not self._k.WriteProcessMemory(self._h, ctypes.c_void_p(address), data, len(data),
                                          ctypes.byref(done)) or done.value != len(data):
            raise LagCompError("Could not write to the server's memory (has it closed?).")

    def modules(self) -> dict:
        """32-bit modules: lower-case name -> base."""
        arr = (ctypes.c_uint64 * 1024)()
        needed = ctypes.c_uint32()
        if not self._k.K32EnumProcessModulesEx(self._h, arr, ctypes.sizeof(arr),
                                               ctypes.byref(needed), _LIST_MODULES_32BIT):
            raise LagCompError("Could not list the server's modules.")
        out = {}
        name = ctypes.create_unicode_buffer(260)
        for i in range(min(needed.value // 8, 1024)):
            base = arr[i]
            if not base:
                continue
            if self._k.K32GetModuleBaseNameW(self._h, ctypes.c_void_p(base), name, 260):
                out[name.value.lower()] = int(base)
        return out

    def module_dir(self, base: int) -> str:
        """The folder a loaded module's file is in ('' when Windows will not say).
        A helper sits in the data folder of the WolfRAT that loaded it."""
        name = ctypes.create_unicode_buffer(1024)
        if not self._k.K32GetModuleFileNameExW(self._h, ctypes.c_void_p(base), name, 1024):
            return ""
        return os.path.dirname(name.value)

    def _remote_export(self, base: int, name: bytes) -> Optional[int]:
        """Address of an export of a module loaded in the server.  Reads only
        the export tables (a whole image has gaps that cannot be read)."""
        head = self.read(base, 0x400)
        pe = struct.unpack_from("<I", head, 0x3C)[0]
        if head[pe:pe + 4] != b"PE\0\0":
            return None
        exp_rva, exp_size = struct.unpack_from("<II", head, pe + 24 + 96)
        if not exp_rva:
            return None
        exp = self.read(base + exp_rva, 40)
        n_names, f_rva, n_rva, o_rva = struct.unpack_from("<IIII", exp, 24)
        names = struct.unpack("<%dI" % n_names, self.read(base + n_rva, 4 * n_names))
        want = name + b"\0"
        for i, name_rva in enumerate(names):
            if self.read(base + name_rva, len(want)) != want:
                continue
            ordinal = struct.unpack("<H", self.read(base + o_rva + 2 * i, 2))[0]
            rva = struct.unpack("<I", self.read(base + f_rva + 4 * ordinal, 4))[0]
            return base + rva
        return None

    def load_library(self, path: str) -> int:
        """LoadLibraryW(path) inside the server.  Returns the module base.

        The path goes over as UTF-16, so any folder name works.  It went as
        ANSI text to LoadLibraryA, and a folder with a letter the PC's code
        page lacks (a Polish, Cyrillic or Chinese user name on a Western
        Windows) raised UnicodeEncodeError on every try (review 2026-12-15,
        Server 9).

        Waits LOAD_WAIT_MS at most.  A load the server has not finished by
        then is remembered, and the next call for the same server and file
        waits for THAT load instead of starting another thread in the server."""
        key = self._load_key(path)
        pending = _pending_loads.pop(key, None)
        if pending is not None:
            return self._finish_load(key, *pending)
        mods = self.modules()
        kernel = mods.get("kernel32.dll")
        if not kernel:
            raise LagCompError("Could not find kernel32 in the server.")
        load = self._remote_export(kernel, b"LoadLibraryW")
        if not load:
            raise LagCompError("Could not find LoadLibraryW in the server.")
        data = os.path.abspath(path).encode("utf-16-le") + b"\0\0"
        mem = self._k.VirtualAllocEx(self._h, None, len(data), 0x3000, 0x04)
        if not mem:
            raise LagCompError("Could not make room in the server (run WolfRAT as administrator?).")
        started = False
        try:
            self.write(int(mem), data)
            thread = self._k.CreateRemoteThread(self._h, None, 0, ctypes.c_void_p(load),
                                                ctypes.c_void_p(mem), 0, None)
            if not thread:
                raise LagCompError("Could not start the helper in the server "
                                   "(error %d; run WolfRAT as administrator?)." % ctypes.get_last_error())
            started = True
        finally:
            if not started:
                self._k.VirtualFreeEx(self._h, ctypes.c_void_p(mem), 0, 0x8000)
        return self._finish_load(key, thread, mem)

    def _load_key(self, path: str) -> tuple:
        return (self.pid, os.path.normcase(os.path.abspath(path)))

    def _finish_load(self, key: tuple, thread, mem, wait_ms: Optional[int] = None) -> int:
        """Wait for a load thread in the server; its result, or LagCompError."""
        wait = LOAD_WAIT_MS if wait_ms is None else wait_ms
        if self._k.WaitForSingleObject(thread, wait) != _WAIT_OBJECT_0:
            # Not finished (a frozen or very busy server; review P3).  The exit
            # code would read 259 = "still running", which looked like a loaded
            # helper.  The path must stay where it is (the server may not have
            # read it yet), and so does our handle on the thread: the next try
            # waits for this same load (review 2026-12-15, Server 27).
            _pending_loads[key] = (thread, mem)
            raise LagCompError("The server is slow to load WolfRAT's lag compensation helper "
                               "(is it frozen or very busy?); WolfRAT waits for it on the next try.")
        code = ctypes.c_uint32()
        try:
            self._k.GetExitCodeThread(thread, ctypes.byref(code))
        finally:
            self._k.CloseHandle(thread)
            self._k.VirtualFreeEx(self._h, ctypes.c_void_p(mem), 0, 0x8000)
        if not code.value:
            raise LagCompError("The server would not load WolfRAT's lag compensation helper.")
        return int(code.value)

    def reap_load(self, path: str) -> None:
        """A load that was still running last time and has finished since (the
        helper is in the module list now): let go of its thread handle and its
        path buffer.  Never waits."""
        key = self._load_key(path)
        pending = _pending_loads.pop(key, None)
        if pending is None:
            return
        try:
            self._finish_load(key, *pending, wait_ms=0)
        except LagCompError:
            pass


# --------------------------------------------------------------- reading
@dataclass
class _Helper:
    name: str
    base: int
    shared: int
    block: _Shared


_block_at: dict = {}     # (pid, name, base) -> address of the helper's block
_fast_mine: dict = {}    # (pid, name) -> (base, shared) so 1 s refreshes skip 120-DLL walks


def _read_block(proc: ServerProcess, address: int) -> bytes:
    """The helper's block, as big as it says it is (an older helper's block is
    smaller, and reading past it can fail), padded to SHARED_SIZE."""
    try:
        return proc.read(address, SHARED_SIZE)
    except LagCompError:
        pass
    size = struct.unpack("<I", proc.read(address + 8, 4))[0]
    size = max(_MIN_SHARED_SIZE, min(size, SHARED_SIZE))
    try:
        raw = proc.read(address, size)
    except LagCompError:
        raw = proc.read(address, _MIN_SHARED_SIZE)
    return raw + b"\0" * (SHARED_SIZE - len(raw))


def _helpers(proc: ServerProcess) -> list:
    """Every copy of the helper loaded in the server; the caller picks by name."""
    out = []
    for name, base in proc.modules().items():
        if not name.startswith(LOADED_PREFIX):
            continue
        try:
            key = (proc.pid, name, base)
            address = _block_at.get(key)
            if address is None:
                address = proc._remote_export(base, EXPORT_NAME)
                if not address:
                    continue
                _block_at[key] = address
            block = _Shared.from_buffer_copy(_read_block(proc, address))
            if block.magic == MAGIC:
                out.append(_Helper(name, base, address, block))
        except LagCompError:
            continue
    return out


def _call_target(proc: ServerProcess, site: int) -> Optional[int]:
    b = proc.read(site, 5)
    if b[0] != 0xE8:
        return None
    return (site + 5 + struct.unpack("<i", b[1:])[0]) & 0xFFFFFFFF


def _sites(block: _Shared) -> list:
    return [(block.bone_call, block.bone_func, block.bone_wrap),
            (block.leg_call, block.leg_func, block.leg_wrap),
            (block.tick_call, block.tick_func, block.tick_wrap)]


def _calls(proc: ServerProcess, mine: Optional[_Helper], helpers: list) -> tuple:
    """(kind, owner): what the three calls point at now, and the loaded helper
    whose wrappers they are (None for the game's own calls or someone else's).

    Any helper that fits this exe knows where the calls are, so this works when
    this build's own helper is not loaded (2026-11-19 review, B3)."""
    usable = [h for h in helpers if h.block.status == 1]
    ref = mine if (mine is not None and mine.block.status == 1) else (usable[0] if usable else None)
    if ref is None:
        try:
            if proc.read(_LEG_TAIL[0], len(_LEG_TAIL[1])) == _LEG_TAIL[1]:
                targets = [_call_target(proc, site) for site, _ in _RETAIL_SITES]
                if None not in targets and targets != [func for _, func in _RETAIL_SITES]:
                    return FOREIGN, None
        except LagCompError:
            pass
        return UNKNOWN, None
    targets = [_call_target(proc, site) for site, _, _ in _sites(ref.block)]
    if targets == [f for _, f, _ in _sites(ref.block)]:
        return STOCK, None
    # This build's helper first, then the others.
    ordered = sorted(usable, key=lambda h: h is not mine)
    for h in ordered:
        if targets == [w for _, _, w in _sites(h.block)]:
            return (ON if h is mine else OLD), h
    # Half switched (review P2): every call is either the game's own or ONE
    # helper's wrapper.  A person test wrapped without the bone test loses
    # hits, so this must be repairable, not refused as someone else's code.
    for h in ordered:
        if all(t in (f, w) for t, (_, f, w) in zip(targets, _sites(h.block))):
            return PARTIAL, h
    return FOREIGN, None


def _classify(proc: ServerProcess, mine: Optional[_Helper], helpers: list) -> str:
    """What the three calls point at now."""
    return _calls(proc, mine, helpers)[0]


def _call_bytes(site: int, target: int) -> bytes:
    return b"\xe8" + struct.pack("<i", target - (site + 5))


def _switch_calls(proc: ServerProcess, memory, changes: list) -> None:
    """Point call sites at new targets (``[(site, target), ...]``): all of them
    or none (review P2).

    The bytes there now are read first.  ``memory.write_code`` pauses the
    server for all the writes together and, given those bytes, puts back the
    sites it had already changed if a later one fails - before the server runs
    again.  Raises LagCompError saying which of the two it ended as."""
    before = [(site, proc.read(site, 5)) for site, _ in changes]
    wanted = [(site, _call_bytes(site, target)) for site, target in changes]
    todo = [(new, old) for new, old in zip(wanted, before) if new[1] != old[1]]
    if not todo:
        return
    try:
        memory.write_code([new for new, _ in todo], restore=[old for _, old in todo])
    except LagCompError:
        raise
    except Exception as exc:
        try:
            as_it_was = all(proc.read(site, 5) == old for site, old in before)
        except LagCompError:
            as_it_was = False
        raise LagCompError(
            "%s %s" % (str(exc) or "Could not change the game's hit code.",
                       "The game's hit code is as it was." if as_it_was else
                       "The change is half done; WolfRAT finishes it on the next try.")) from exc


def _fast_state(proc: ServerProcess, wanted_name: str) -> Optional[State]:
    """Fast path for 1 s UI refreshes on a real ServerProcess: read the cached
    shared block and the 3 call sites directly (4 ReadProcessMemory calls
    instead of K32EnumProcessModulesEx + ~120 K32GetModuleBaseNameW calls).
    Falls back to None whenever anything changed."""
    cached = _fast_mine.get((proc.pid, wanted_name))
    if cached is None:
        return None
    base, shared = cached
    try:
        raw = _read_block(proc, shared)
        block = _Shared.from_buffer_copy(raw[:SHARED_SIZE])
        if block.magic != MAGIC or block.status != 1:
            return None
        targets = [_call_target(proc, site) for site, _, _ in _sites(block)]
        if targets == [w for _, _, w in _sites(block)]:
            kind = ON
        elif targets == [f for _, f, _ in _sites(block)]:
            kind = STOCK
        else:
            return None
        _, stats = parse_stats(raw)
        if stats.has_v8 and stats.send_budget_ready and stats.send_budget_addr and not stats.send_budget_live:
            try:
                stats.send_budget_live = struct.unpack("<i", proc.read(stats.send_budget_addr, 4))[0]
            except LagCompError:
                pass
        alive = ((_tick_count() - block.heartbeat) & 0xFFFFFFFF) < 3000 if block.heartbeat else False
        settings = Settings(bool(block.observe), block.extra_ms, block.max_ms, block.min_ping_ms,
                            block.tune_mode if stats.has_tuner else TUNE_OFF,
                            stats.knife_mode if stats.has_v7 else KNIFE_OFF,
                            stats.send_budget_bytes if stats.has_v8 else DEFAULT_SEND_BUDGET)
        owner_pid = int(block.owner_pid) if stats.has_v4 else 0
        owner_age = (((_tick_count() - block.owner_heartbeat) & 0xFFFFFFFF)
                     if stats.has_v4 and block.owner_heartbeat else None)
        return State(kind, base, shared, True,
                     block.error.split(b"\0")[0].decode("latin-1"), bool(block.observe),
                     settings, stats, alive, stats.has_v4, owner_pid, owner_age, "")
    except LagCompError:
        _fast_mine.pop((proc.pid, wanted_name), None)
        return None


def read_state(proc: ServerProcess, wanted_name: Optional[str] = None) -> State:
    if wanted_name and type(proc) is ServerProcess:
        fast = _fast_state(proc, wanted_name)
        if fast is not None:
            return fast
    helpers = _helpers(proc)
    mine = next((h for h in helpers if h.name == wanted_name), None) if wanted_name else None
    if mine is None and helpers and wanted_name is None:
        mine = next((h for h in helpers if _classify(proc, h, helpers) == ON), helpers[-1])
    kind, owner = _calls(proc, mine, helpers)
    # Another build's helper has the calls: lag compensation is ON, from that
    # helper.  Show its block (its settings and numbers are the live ones), so
    # the page says so and unticking the box can switch it off.  Before, with
    # this build's helper not loaded, this read as "off" (review B3).
    if kind in (OLD, PARTIAL) and owner is not None:
        mine = owner
    if mine is None:
        return State(kind if kind in (FOREIGN, STOCK) else UNKNOWN)
    if wanted_name and mine.name == wanted_name and type(proc) is ServerProcess:
        _fast_mine[(proc.pid, wanted_name)] = (mine.base, mine.shared)
    block, stats = parse_stats(_read_block(proc, mine.shared))
    if stats.has_v8 and stats.send_budget_ready and stats.send_budget_addr and not stats.send_budget_live:
        try:
            stats.send_budget_live = struct.unpack("<i", proc.read(stats.send_budget_addr, 4))[0]
        except LagCompError:
            pass
    alive = ((_tick_count() - block.heartbeat) & 0xFFFFFFFF) < 3000 if block.heartbeat else False
    # An older helper (version 6 and below) never does the knife: off.
    settings = Settings(bool(block.observe), block.extra_ms, block.max_ms, block.min_ping_ms,
                        block.tune_mode if stats.has_tuner else TUNE_OFF,
                        stats.knife_mode if stats.has_v7 else KNIFE_OFF,
                        stats.send_budget_bytes if stats.has_v8 else DEFAULT_SEND_BUDGET)
    owner_pid, owner_age = 0, None
    if stats.has_v4:
        owner_pid = int(block.owner_pid)
        if block.owner_heartbeat:
            owner_age = (_tick_count() - block.owner_heartbeat) & 0xFFFFFFFF
    helper_dir = ""
    if kind == OLD:
        try:
            helper_dir = proc.module_dir(mine.base)
        except Exception:
            helper_dir = ""
    return State(kind, mine.base, mine.shared, block.status == 1,
                 block.error.split(b"\0")[0].decode("latin-1"), bool(block.observe),
                 settings, stats, alive, stats.has_v4, owner_pid, owner_age, helper_dir)


# ------------------------------------------------- one WolfRAT runs it (P1)
# Two WolfRATs with different helper builds on one server each saw the other's
# helper as "another version" and took the calls back, restarting the counters
# every time.  From version 4 the WolfRAT that runs a helper writes its process
# id and the time into the block on every poll; another WolfRAT never takes
# over BY ITSELF from one that said so in the last 30 s and is still running.
OWNER_FRESH_MS = 30000


def stamp_owner(memory, state: Optional[State], pid: Optional[int] = None,
                now_ticks: Optional[int] = None) -> bool:
    """Say in the helper's block that this WolfRAT runs it (process id + tick
    count, one 8-byte write).  Only this build's helper while it is on, and only
    a version 4 block: an older block has no room for it."""
    if state is None or not state.on or not state.shared or not state.has_v4:
        return False
    ticks = _tick_count() if now_ticks is None else now_ticks
    try:
        memory.write(state.shared + _OFF["owner_pid"],
                     struct.pack("<II", os.getpid() if pid is None else pid,
                                 ticks & 0xFFFFFFFF))
    except Exception:
        return False
    return True


def managed_elsewhere(state: Optional[State], own_pid: Optional[int] = None,
                      pid_running: Optional[Callable[[int], bool]] = None,
                      other_wolfrat: Optional[Callable[[], bool]] = None,
                      own_dir: Optional[str] = None) -> bool:
    """True when another WolfRAT that is running right now looks after the
    helper that has the calls (``state.kind`` OLD).

    Version 4 block: its WolfRAT's process id is not ours, it said so less than
    30 s ago, and that process is still running.

    Older block (no owner in it): any other WolfRAT running on this PC counts -
    unless that helper was loaded from this WolfRAT's own data folder
    (``own_dir``).  Then this WolfRAT put it there before it was updated, and
    another WolfRAT open on the PC (for another server) has nothing to do with
    it: the normal case after an update on a PC that runs two servers.

    ``state.kind`` ON (this build's own helper) counts too, from its owner
    stamp: two WolfRATs of the SAME version on one server both read ON, both
    wrote every player's own Extra, and the values flipped between them
    about every two minutes (review 2026-12-15, Server 10)."""
    if state is None or state.kind not in (OLD, ON):
        return False
    if state.kind == ON and not state.has_v4:
        return False                  # no owner stamp to go by
    if not state.has_v4:
        if own_dir and state.helper_dir and (
                single_instance.folder_key(state.helper_dir)
                == single_instance.folder_key(own_dir)):
            return False
        return bool((other_wolfrat or single_instance.other_instance_running)())
    me = os.getpid() if own_pid is None else own_pid
    if not state.owner_pid or state.owner_pid == me:
        return False
    if state.owner_age_ms is None or state.owner_age_ms >= OWNER_FRESH_MS:
        return False
    return bool((pid_running or single_instance.pid_running)(state.owner_pid))


# ------------------------------------------------------------- on and off
def _held_budgets(proc: ServerProcess) -> set:
    """The send budgets WolfRAT's helpers in this server are holding the game
    at right now (version 8 blocks that are enabled, not Watch, and hold a
    value).  Read BEFORE new settings go in."""
    held = set()
    try:
        helpers = _helpers(proc)
    except Exception:
        return held
    for h in helpers:
        b = h.block
        if (b.version >= 8 and b.size >= _V8_SIZE and b.enabled and not b.observe
                and SEND_BUDGET_STOCK <= b.send_budget_bytes <= SEND_BUDGET_MAX):
            held.add(int(b.send_budget_bytes))
    return held


def _apply_send_budget_now(proc: ServerProcess, shared: int, s: Settings, enabled: bool,
                           held: Optional[set] = None) -> None:
    """The chosen send budget straight into the game (where the helper's block
    says it is), and into the block's "live" figure.  Only for a version 8
    block: the caller checks that (an older one ends before these fields).
    ``s`` = the settings, clamped.  A block that cannot be read raises
    LagCompError; a write that fails is left for the helper's own tick.

    "Normal JO", Watch only and Off write the game's own 600 back only over a
    value one of WolfRAT's helpers was holding (``held``, from _held_budgets).
    Any other value is the owner's own BANDWIDTH command and is left alone
    (review 2026-12-15, Server 29; the game itself puts 600 back at every
    round start, Server_InitNewRoundState @0x51C8E0, payload.c L1406-1408)."""
    budget = s.send_budget if enabled else SEND_BUDGET_OFF
    ready, _, _, _, _, _, addr = struct.unpack(
        "<IiIIII I".replace(" ", ""),
        proc.read(shared + _OFF["send_budget_ready"], 28))
    if ready and addr >= 0x400000:
        # Apply or restore immediately too, so even an empty server
        # (not ticking yet) reflects the chosen budget right away.
        if enabled and not s.observe and budget >= SEND_BUDGET_STOCK:
            want_live = budget
        else:
            try:
                now = struct.unpack("<i", proc.read(addr, 4))[0]
            except LagCompError:
                return
            if now == SEND_BUDGET_STOCK or now not in (held or ()):
                return                    # the game's own, or the owner's BANDWIDTH
            want_live = SEND_BUDGET_STOCK
        try:
            proc.write(addr, struct.pack("<i", want_live))
            proc.write(shared + _OFF["send_budget_live"], struct.pack("<i", want_live))
        except LagCompError:
            pass


def _write_settings(proc: ServerProcess, shared: int, settings: Settings, enabled: bool,
                    held: Optional[set] = None) -> None:
    """``held``: the send budgets the helpers held before this change (None =
    read them now, before anything is written)."""
    s = settings.clamp()
    if held is None:
        held = _held_budgets(proc)
    proc.write(shared + _OFF["observe"], struct.pack("<iiii", int(s.observe), s.extra_ms,
                                                     s.max_ms, s.min_ping_ms))
    try:
        ver, sz = struct.unpack("<II", proc.read(shared + 4, 8))
        if ver >= 3 and sz >= _V3_SIZE:
            # The helper's own server-wide auto-tune is retired (2026-11-23): one
            # Extra for everyone scored flat from +40 to +80, so it could only
            # wander.  Always Off.  Settings.tune_mode is now WolfRAT's tuner per
            # player (player_tune.py), which writes the version 6 fields.
            proc.write(shared + _OFF["tune_mode"], struct.pack("<i", TUNE_OFF))
        if ver >= 7 and sz >= _V7_SIZE:
            # The knife (version 7), before the helper is enabled.  An older
            # block has no such field: past its end is other memory.
            write_knife_mode(proc, shared, knife_mode_for(s))
        if ver >= 9 and sz >= _V9_SIZE:
            # The shot log (helper v10, a diagnostic build): recording while the
            # helper is on (On and Watch); off with it. Before the send budget, so a
            # read that fails there cannot skip it. An older block has no such field:
            # past its end is other memory, never written.
            proc.write(shared + _OFF["shot_log_mode"],
                       struct.pack("<i", SHOT_LOG_ON if enabled else SHOT_LOG_OFF))
        if ver >= 8 and sz >= _V8_SIZE:
            budget = s.send_budget if enabled else SEND_BUDGET_OFF
            hit_fix = HIT_FIX_ON if (enabled and not s.observe) else HIT_FIX_OFF
            proc.write(shared + _OFF["send_budget_bytes"], struct.pack("<i", budget))
            proc.write(shared + _OFF["hit_fix_mode"], struct.pack("<i", hit_fix))
            _apply_send_budget_now(proc, shared, s, enabled, held)
    except LagCompError:
        pass
    proc.write(shared + _OFF["enabled"], struct.pack("<i", 1 if enabled else 0))


def apply_settings(pid: int, settings: Settings, wanted_name: Optional[str] = None) -> State:
    """New settings for a helper that is already on.  Takes effect at once."""
    with ServerProcess(pid) as proc:
        state = read_state(proc, wanted_name)
        if not state.shared:
            raise LagCompError("Lag compensation is not loaded in this server.")
        # OLD = another build's helper has the calls and state.shared is ITS
        # block: it is running, so it must stay enabled.
        _write_settings(proc, state.shared, settings, state.on or state.kind == OLD)
        return read_state(proc, wanted_name)


def reset_stats(pid: int, wanted_name: Optional[str] = None) -> bool:
    """Clear the numbers.  False when the helper is not in this server."""
    with ServerProcess(pid) as proc:
        state = read_state(proc, wanted_name)
        if not state.shared:
            return False
        seq = struct.unpack("<I", proc.read(state.shared + _OFF["reset_seq"], 4))[0]
        proc.write(state.shared + _OFF["reset_seq"], struct.pack("<I", (seq + 1) & 0xFFFFFFFF))
        return True


def turn_on(pid: int, memory, data_dir: str, settings: Settings) -> State:
    """Load the helper if needed and point the three calls at it.

    ``memory`` is WolfRAT's ProcessMemory for the server (its ``write_code``
    pauses the server while the calls change).  Raises LagCompError."""
    path, name, _ = materialize_dll(data_dir)
    with ServerProcess(pid) as proc:
        helpers = _helpers(proc)
        mine = next((h for h in helpers if h.name == name), None)
        kind = _classify(proc, mine, helpers)
        if kind == FOREIGN:
            raise LagCompError("Something else has changed the game's hit code in this server "
                               "(onHook's own lag compensation?) - WolfRAT left it alone.")
        if mine is None:
            proc.load_library(path)
            helpers = _helpers(proc)
            mine = next((h for h in helpers if h.name == name), None)
            if mine is None:
                raise LagCompError("The helper loaded but WolfRAT cannot find its settings block.")
        else:
            # A slow load from an earlier try that has finished since.
            reap = getattr(proc, "reap_load", None)
            if reap is not None:
                reap(path)
        if mine.block.status != 1:
            why = mine.block.error.split(b"\0")[0].decode("latin-1") or "unknown reason"
            raise LagCompError("Lag compensation does not fit this server exe (%s)." % why)
        kind = _classify(proc, mine, helpers)
        if kind == FOREIGN:
            raise LagCompError("Something else has changed the game's hit code in this server "
                               "- WolfRAT left it alone.")
        held = _held_budgets(proc)            # before anything changes (Server 29)
        _write_settings(proc, mine.shared, settings, True, held)
        if kind != ON:
            # Another helper's calls go straight over to this one, and a half
            # done switch is completed: all three calls or none.
            _switch_calls(proc, memory, [(site, wrap) for site, _, wrap in _sites(mine.block)])
            # The send budget once more, now that the calls are this helper's.
            # The settings went in before the switch; an older build's helper
            # that still had the calls then can have put ITS budget back in the
            # game in those few milliseconds, and this helper only restores
            # what it applied itself, so it would leave that value there.
            if mine.block.version >= 8 and mine.block.size >= _V8_SIZE:
                try:
                    _apply_send_budget_now(proc, mine.shared, settings.clamp(), True, held)
                except LagCompError:
                    pass
        after = read_state(proc, name)
        if not after.on:
            raise LagCompError("Lag compensation did not stick in the server.")
        return after


def turn_off(pid: int, memory) -> State:
    """The game's own three calls back.  Raises LagCompError."""
    with ServerProcess(pid) as proc:
        helpers = _helpers(proc)
        if not helpers:
            return State(STOCK)
        # The helper whose wrappers are in the calls says where the game's own
        # functions are - whichever WolfRAT build loaded it.
        kind, owner = _calls(proc, None, helpers)
        if kind == FOREIGN:
            raise LagCompError("Something else has changed the game's hit code in this server "
                               "- WolfRAT left it alone.")
        held = _held_budgets(proc)            # before anything changes (Server 29)
        if owner is None:
            # The game's own calls already (or no helper that fits this exe).
            for h in helpers:
                _write_settings(proc, h.shared, Settings(), False, held)
            return read_state(proc)
        # On, or half switched: the game's own three calls back, all or none.
        _switch_calls(proc, memory, [(site, func) for site, func, _ in _sites(owner.block)])
        for h in helpers:
            _write_settings(proc, h.shared, Settings(), False, held)
        after = read_state(proc)
        if after.kind != STOCK:
            raise LagCompError("The game's own hit code did not go back in.")
        return after


def server_state(pid: int, wanted_name: Optional[str] = None) -> State:
    """Read-only look at the server (needs no write access)."""
    with ServerProcess(pid, read_only=True) as proc:
        return read_state(proc, wanted_name)


TUNE_MODE_WORDS = {TUNE_WATCH: "auto-tune per player: watch",
                   TUNE_APPLY: "auto-tune per player: on"}


def describe_setting(s: Settings, live_extra_ms: Optional[int] = None) -> str:
    """One line for a setting.  ``s.tune_mode`` is the auto-tune per player
    (WolfRAT's).  ``live_extra_ms`` is the Extra the helper really uses for
    everyone without an own value: it differs from ``s.extra_ms`` only while the
    retired server-wide auto-tune of an older WolfRAT still holds a value."""
    sign = "+" if s.extra_ms >= 0 else ""
    if live_extra_ms is not None and live_extra_ms != s.extra_ms:
        lsign = "+" if live_extra_ms >= 0 else ""
        extra_part = f"ping {lsign}{live_extra_ms} ms (server-wide auto from {sign}{s.extra_ms})"
    else:
        extra_part = f"ping {sign}{s.extra_ms} ms"
    if s.tune_mode in TUNE_MODE_WORDS:
        extra_part += f" ({TUNE_MODE_WORDS[s.tune_mode]})"
    text = f"{extra_part}, none under {s.min_ping_ms}, max {s.max_ms}"
    return ("watch only, " + text) if s.observe else text


# ------------------------------------------------------------- !mycomp
MYCOMP_OFF = "Lag comp is off on this server"
# A plus or minus of a few hits is luck, not lag compensation.  A player gets
# the number only when it means something (Dale, 2026-11-22: players were
# reading minus numbers that were only luck).  The page keeps the raw numbers.
MYCOMP_MIN_HITS = 50         # fewer hits than this (with it or plain): "too few shots yet"
MYCOMP_EVEN_PERCENT = 10     # within this % of the plain JO hits: "about even"


def _same_player_name(name: str) -> str:
    """A name as one player, whatever colour tags or case it carries
    (player_tune.player_key, lower case)."""
    from wolfrat import player_tune          # player_tune imports this module
    return player_tune.player_key(name).lower()


def find_player_stats(stats: Optional[Stats], name: str) -> Optional[PlayerStats]:
    """The helper's row for this player: the same name, any case, colour tags
    left out on both sides.  Nobody else's row: a part-name match gave a player
    who had just joined (no row yet) someone else's numbers (review
    2026-12-15, Server 50)."""
    if not stats or not name or not name.strip():
        return None
    want = _same_player_name(name)
    for p in stats.players:
        if _same_player_name(p.name) == want:
            return p
    return None


def _fit_name(name: str, rest: str, limit: int) -> Optional[str]:
    """name + rest within limit, cutting the name if it must (never below 6)."""
    room = limit - len(rest)
    if room >= len(name):
        return name + rest
    if room >= 6:
        return name[:room] + rest
    return None


def mycomp_line(state: Optional[State], name: str, limit: int = 118) -> str:
    """One chat line for !mycomp: what lag compensation is doing for this player.

    Counts are the helper's own row for them: since they joined (a row starts
    afresh when they leave or change name), or since the counters last started
    again (switched on, settings changed, the tab's Reset).  A map change does
    not clear it (2026-10-31..11-10 snapshots: 3 drops in 51,285 carried pairs).

        BadgerLove P142 R212 Hits 148 +28 comp (+23%)
        BadgerLove P142 R212 Hits 48: too few shots yet
        BadgerLove P142 R212 Hits 105: about even with plain JO
        BadgerLove P45 No comp needed (under 80)

    The plus or minus is said only when it means something:
    - under MYCOMP_MIN_HITS hits (with it or plain JO, whichever is more):
      "too few shots yet", no number;
    - a difference no bigger than MYCOMP_EVEN_PERCENT % of the plain JO hits,
      or than 2 x sqrt(saved + cost), whichever is larger: "about even with
      plain JO", no number.  The difference is saved - cost, and by luck alone
      it moves about sqrt(saved + cost) either way, so inside twice that it
      says nothing about lag compensation;
    - otherwise the number, plus or minus, as before.

    "No comp needed" only for a player with no rewound bullets this session, a
    rewind of 0 now and a minimum ping above 0.  A player near the minimum ping
    who was rewound for most of the session gets their numbers, even in a
    second when their ping is under it (review N5).

    Every case has a long and a short form; the name is cut before the words
    are, so a stock server (59 characters) still gets a whole line.
    """
    # ON, or on from another WolfRAT version's helper (its numbers are the live ones).
    if state is None or state.kind not in (ON, OLD) or not state.stats or not state.settings:
        return MYCOMP_OFF
    row = find_player_stats(state.stats, name)
    # The name without colour tags: cut to fit, a tag could be cut in half
    # (review 2026-12-15, Server 50).
    from wolfrat import player_tune          # player_tune imports this module
    shown = player_tune.player_key((row.name if row else name).strip()) or name
    if row is None:
        return _fit_name(shown, ": no lag comp numbers yet", limit) or MYCOMP_OFF
    if state.observe or state.settings.observe:
        return _fit_name(shown, f" P{row.ping} Lag comp is watch-only (no hits changed)",
                         limit) or _fit_name(shown, f" P{row.ping} watch-only", limit) or MYCOMP_OFF
    minimum = state.settings.min_ping_ms
    if row.tests <= 0 and row.rewind_ms <= 0 and minimum > 0:
        return (_fit_name(shown, f" P{row.ping} No comp needed (under {minimum})", limit)
                or _fit_name(shown, f" P{row.ping} no comp", limit) or MYCOMP_OFF)
    net = row.hits - row.plain_hits
    head = f" P{row.ping} R{row.rewind_ms}"
    if max(row.hits, row.plain_hits) < MYCOMP_MIN_HITS:
        long = f"{head} Hits {row.hits}: too few shots yet"
        short = f"{head} {row.hits}h too few yet"
    elif (abs(net) * 100 <= MYCOMP_EVEN_PERCENT * row.plain_hits
          or net * net <= 4 * (row.gained + row.lost)):
        # |net| <= the larger of 10% of the plain hits and 2 * sqrt(saved + cost),
        # in whole numbers so the edges are exact.
        long = f"{head} Hits {row.hits}: about even with plain JO"
        short = f"{head} {row.hits}h about even"
    else:
        pct = f" ({net * 100.0 / row.plain_hits:+.0f}%)" if row.plain_hits else ""
        long = f"{head} Hits {row.hits} {net:+d} comp{pct}"
        short = f"{head} {row.hits}h {net:+d}{pct}"
    return _fit_name(shown, long, limit) or _fit_name(shown, short, limit) or MYCOMP_OFF


def v4_record(stats: Stats) -> dict:
    """What a version 4 helper adds, for a history row or a snapshot line: the
    bots row, dead bodies, near steps and the what-if table.  Older rows and
    lines simply do not have these keys."""
    return {"bots": stats.bot_totals.as_dict() if stats.bot_totals else None,
            "dead_hits": stats.dead_hits, "dead_plain_hits": stats.dead_plain_hits,
            "near_steps": stats.near_steps, "low_tests": stats.low_tests,
            "tracked_persons": stats.tracked_persons, "tracked_bots": stats.tracked_bots,
            "what_if": stats.what_if_compact()}


def v5_record(stats: Stats) -> dict:
    """What a version 5 helper adds, for a history row or a snapshot line:
    claymore shrapnel, which is plain JO and counted apart, and whether the
    helper can tell it apart on this exe.  Older rows and lines simply do not
    have these keys."""
    return {"device_steps": stats.device_steps, "device_hits": stats.device_hits,
            "device_rule": stats.device_rule}


def v6_record(stats: Stats) -> dict:
    """What a version 6 helper adds, for a history row or a snapshot line: each
    player's own Extra as the helper holds it and their tune counters (so a rule
    can be replayed on them later).  Players on now only.  Older rows and lines
    simply do not have these keys."""
    rows = []
    for r in stats.player_tune:
        if not r.present:
            continue
        rows.append({"slot": r.slot, "name": r.name, "ping": r.ping,
                     "want": r.want_extra_ms if r.want_hash else None,
                     "use": r.use_extra_ms if r.use_on else None,
                     "center": r.center_ms, "steps": r.steps, "center_hits": r.center_hits,
                     "down": [r.down_wins, r.down_losses], "up": [r.up_wins, r.up_losses],
                     "what_if": list(r.what_if_hits)})
    return {"pt_apply": stats.pt_apply, "player_tune": rows}


def v7_record(stats: Stats) -> dict:
    """What a version 7 helper adds, for a history row or a snapshot line: the
    knife (its mode in the helper, whether the helper can do it on this exe, and
    its counters) and the crew rule (people riding with the shooter are left
    where they are).  Older rows and lines simply do not have these keys."""
    return {"knife": {"mode": KNIFE_MODE_NAMES.get(stats.knife_mode, "off"),
                      "ready": stats.knife_ready, "stabs": stats.knife_stabs,
                      "plain": stats.knife_plain, "rewound": stats.knife_rewound,
                      "moved": stats.knife_moved, "held": stats.knife_held,
                      "what_if": list(stats.knife_what_if)},
            "crew": {"ready": stats.crew_ready, "steps": stats.crew_steps,
                     "saved": stats.crew_saved}}


def v8_record(stats: Stats) -> dict:
    """What a version 8 helper adds: server send budget and hit-fix counters."""
    return {"send_budget": {"bytes": stats.send_budget_bytes, "ready": stats.send_budget_ready,
                            "live": stats.send_budget_live},
            "hit_fix": {"mode": stats.hit_fix_mode, "corpse_passed": stats.corpse_passed,
                        "order_saved": stats.order_saved,
                        "live_bone_aligned": stats.live_bone_aligned}}


def snapshot_mark(pid: int, stats: Stats) -> tuple:
    """What says "something was counted" between two 30 s snapshots: the
    session, the bullet checks, the close steps, the knife stabs and who is on.
    Two snapshots with the same mark hold the same numbers."""
    return (pid, stats.since, stats.tests, stats.near_steps, stats.knife_stabs,
            tuple(sorted(p.name for p in stats.players)))


class HistoryBook:
    """One row per counting session (a server run, or since the last restart
    of the counters), kept in a small JSON file.  A row is updated in place
    while it runs, so a crash loses nothing."""

    KEEP = 60
    LABEL = "Lag compensation history (wolfrat_lag_comp_history.json)"

    def __init__(self, path):
        import json
        self._json = json
        self.path = path
        # safe_store (review-1215 17-core pattern 1): a damaged file is kept
        # aside and the owner told; a row that is not a record is left out.
        from wolfrat import safe_store
        self._store = safe_store
        rows = safe_store.load_data(path, label=self.LABEL, expect=list, default=list)
        self.rows = [row for row in rows if isinstance(row, dict)]

    def record(self, pid: int, stats: Stats, settings: Settings, now: Optional[float] = None,
               player_tune: Optional[dict] = None) -> bool:
        """Note the session's latest numbers.  False when there is nothing yet.
        ``player_tune`` = the auto-tune per player's state (PlayerTuner.summary)."""
        import time
        if not stats.tests:
            return False
        now = time.time() if now is None else now
        key = f"{pid}-{stats.since:08x}"
        live_extra = stats.tune_value_ms if (stats.has_tuner
                                             and stats.tune_mode == TUNE_APPLY) else None
        row = {"key": key,
               "started": time.strftime("%Y-%m-%d %H:%M", time.localtime(now - stats.seconds)),
               "minutes": round(stats.seconds / 60.0),
               "setting": describe_setting(settings, live_extra),
               "hits": stats.hits, "plain_hits": stats.plain_hits,
               "gained": stats.gained, "lost": stats.lost}
        # The old calibration and the retired server-wide auto-tune (off since
        # 2026-11-23, not shown since 1 Dec) are no longer written into a row
        # (review 2026-12-15, Server 55).  Older rows keep theirs.
        if stats.has_v4:
            row.update(v4_record(stats))
        if stats.has_v5:
            row.update(v5_record(stats))
        if stats.has_v6:
            row.update(v6_record(stats))
        if stats.has_v7:
            row.update(v7_record(stats))
        if stats.has_v8:
            row.update(v8_record(stats))
        if player_tune is not None:
            row["auto_tune"] = player_tune
        if stats.has_targets:
            row["bands"] = [b.as_dict() for b in stats.bands]
            # Players who left keep their last numbers (the helper drops their row).
            targets = {t.name: t.__dict__.copy() for t in stats.targets}
            for old in self.rows:
                if old.get("key") == key:
                    for t in old.get("targets", []):
                        name = t.get("name")
                        if name in targets:
                            self._carry(targets[name], t)
                        else:
                            targets[name] = dict(t, away=True)
            row["targets"] = sorted(targets.values(),
                                    key=lambda t: -(t["close_low"] + t["close_lag"]))[:64]
        for i, old in enumerate(self.rows):
            if old.get("key") == key:
                self.rows[i] = row
                break
        else:
            self.rows.append(row)
            self.rows = self.rows[-self.KEEP:]
        return True

    _COUNTERS = tuple(name for name, _ in _Target._fields_)

    @classmethod
    def _carry(cls, new: dict, old: dict) -> None:
        """A player who left and came back within one session keeps the SUM of
        their numbers (review N5): the helper starts their row from zero, and
        the newest, smaller numbers used to replace the old ones.

        ``new`` is the helper's row now, ``old`` what the session row holds.
        ``earlier`` in a stored row = the part from their earlier visits.
        They came back if they were away at the last look, or a number went
        down."""
        earlier = old.get("earlier") or {}
        visit = {k: old.get(k, 0) - earlier.get(k, 0) for k in cls._COUNTERS}
        if old.get("away") or any(new.get(k, 0) < visit[k] for k in cls._COUNTERS):
            earlier = {k: old.get(k, 0) for k in cls._COUNTERS}
        if any(earlier.values()):
            for k in cls._COUNTERS:
                new[k] = new.get(k, 0) + earlier.get(k, 0)
            new["earlier"] = earlier

    def save(self) -> bool:
        return self._store.save(self.path, self.rows, label=self.LABEL, indent=1)


class EventLogger:
    """Timestamped event and auto-tune log for WolfRAT2 (human .log + structured .jsonl).

    Both files are capped (review 2026-12-15, Server 14: 210 MB + 17 MB on our
    server in 24 days, about 9 MB a day, never cut).  A file that reaches its
    size is renamed to ``<name>.1`` (the older ones move up to ``.2`` ...) and a
    new one is started; the oldest beyond KEEP_OLD is deleted.  At start only
    the end of the ``.log`` is read."""

    MAX_LINES = 200
    TAIL_BYTES = 8 * 1024 * 1024     # how much of the .jsonl is read back for _logged_steps
    LOG_TAIL_BYTES = 256 * 1024      # how much of the .log is read at start (200 lines)
    JSONL_MAX_BYTES = 32 * 1024 * 1024   # about 3-4 days of a busy server
    LOG_MAX_BYTES = 4 * 1024 * 1024
    KEEP_OLD = 4                     # older files kept beside each (.1 newest .. .4 oldest)

    def __init__(self, base_dir: str, log: Optional[Callable[[str], None]] = None):
        import json
        self._json = json
        self.log_path = os.path.join(base_dir, "wolfrat_lag_comp_events.log")
        self.jsonl_path = os.path.join(base_dir, "wolfrat_lag_comp_events.jsonl")
        self.lines: list[str] = []
        self._last_session_key: Optional[str] = None
        self._last_tune_minute: int = 0
        self._logged: set = set()        # (minute, tick_count) already in the .jsonl
        self._snap_mark: Optional[tuple] = None   # snapshot_mark of the last snapshot written
        self._snap_quiet = False         # that one already said "nothing new"
        self._log = log                  # the Server tab's log: a failed write, said once
        self.problem = ""                # why the last write failed ('' = it worked)
        self.lines = self._tail_lines(self.log_path)

    @classmethod
    def _tail_lines(cls, path: str) -> list:
        """The last MAX_LINES lines of a text file, reading only its end."""
        try:
            with open(path, "rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                fh.seek(max(0, size - cls.LOG_TAIL_BYTES))
                data = fh.read()
        except OSError:
            return []
        text = data.decode("utf-8", errors="replace")
        rows = text.splitlines()
        if size > cls.LOG_TAIL_BYTES and rows:
            rows = rows[1:]              # the first one is cut in half by the seek
        return [ln for ln in rows if ln.strip()][-cls.MAX_LINES:]

    @classmethod
    def _rotate(cls, path: str, limit: int) -> None:
        """Start a new file once ``path`` has reached ``limit`` bytes."""
        try:
            if os.path.getsize(path) < limit:
                return
        except OSError:
            return                       # no file yet
        oldest = f"{path}.{cls.KEEP_OLD}"
        if os.path.exists(oldest):
            os.remove(oldest)
        for n in range(cls.KEEP_OLD - 1, 0, -1):
            older = f"{path}.{n}"
            if os.path.exists(older):
                os.replace(older, f"{path}.{n + 1}")
        os.replace(path, path + ".1")

    @staticmethod
    def _stamp(now: Optional[float] = None) -> str:
        import time
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() if now is None else now))

    def _append(self, line: str, payload: dict) -> None:
        self.lines.append(line)
        if len(self.lines) > self.MAX_LINES:
            self.lines = self.lines[-self.MAX_LINES:]
        try:
            os.makedirs(os.path.dirname(self.log_path) or ".", exist_ok=True)
            self._rotate(self.log_path, self.LOG_MAX_BYTES)
            self._rotate(self.jsonl_path, self.JSONL_MAX_BYTES)
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
            with open(self.jsonl_path, "a", encoding="utf-8") as fh:
                fh.write(self._json.dumps(payload) + "\n")
        except Exception as exc:
            # Never stops lag compensation, but is said once (a full disk used
            # to stop the log without a word; review 2026-12-15, Server 56).
            why = f"{exc.__class__.__name__}: {exc}"
            if why != self.problem and self._log is not None:
                self._log("Lag compensation: could not write the events log "
                          f"(wolfrat_lag_comp_events.log / .jsonl) - {why}. The page "
                          "keeps working; the log file misses lines until this clears.")
            self.problem = why
            return
        if self.problem and self._log is not None:
            self._log("Lag compensation: the events log is being written again.")
        self.problem = ""

    def note(self, message: str, kind: str = "event", now: Optional[float] = None, **extra) -> str:
        ts = self._stamp(now)
        line = f"[{ts}] {message}"
        payload = {"time": ts, "kind": kind, "message": message}
        payload.update(extra)
        self._append(line, payload)
        return line

    def _logged_steps(self, pid: int) -> set:
        """(minute, tick_count) of the auto-tune steps already written to the
        .jsonl for this server process, read from the end of the file.

        The helper keeps its last 64 decisions.  A WolfRAT that has just started
        knows nothing of what the one before it logged, and wrote all of them
        again as new lines stamped "now" (review B4).  The tick count is the
        server's own clock at the decision, so the same decision is recognised
        and a later session's minute 1 is not."""
        seen: set = set()
        data = b""
        # The newest file, and the one before it when the newest is short (it
        # may just have been started: Server 14).
        for path in (self.jsonl_path, self.jsonl_path + ".1"):
            want = self.TAIL_BYTES - len(data)
            if want <= 0:
                break
            try:
                with open(path, "rb") as fh:
                    fh.seek(0, os.SEEK_END)
                    fh.seek(max(0, fh.tell() - want))
                    data = fh.read() + b"\n" + data
            except OSError:
                continue
        if not data:
            return seen
        for raw in data.split(b"\n"):
            if b'"tune_step"' not in raw:
                continue
            try:
                row = self._json.loads(raw.decode("utf-8"))
                if row.get("kind") == "tune_step" and row.get("pid") == pid:
                    seen.add((int(row["step"]["minute"]), int(row["step"]["tick_count"])))
            except Exception:
                continue                 # a line cut in half by the seek, or not ours
        return seen

    def snapshot_wanted(self, pid: int, stats: Stats) -> bool:
        """False when a snapshot now would only repeat the last two written.

        An empty server wrote the same snapshot every 30 s for hours (the log
        reached 166 MB).  When nothing was counted since the last one written
        (snapshot_mark), one more is written, so the log shows the server went
        quiet, and then none until something is counted or someone joins or
        leaves.  A WolfRAT that has just started writes its first one anyway."""
        if not stats.tests:
            return False
        return snapshot_mark(pid, stats) != self._snap_mark or not self._snap_quiet

    def record_poll(self, pid: int, stats: Stats, settings: Settings,
                    include_snapshot: bool = False, now: Optional[float] = None) -> list[str]:
        """Log any new per-minute auto-tune decisions, plus an optional periodic
        snapshot (left out while nothing is being counted: snapshot_wanted)."""
        added: list[str] = []
        session_key = f"{pid}-{stats.since:08x}"
        if session_key != self._last_session_key:
            self._last_session_key = session_key
            self._last_tune_minute = 0
            self._logged = self._logged_steps(pid)
        mode_name = TUNE_MODE_NAMES.get(stats.tune_mode if stats.has_tuner else settings.tune_mode, "off")
        if stats.has_tuner and stats.tune_log and stats.tune_mode == TUNE_OFF:
            # The helper notes a minute even with its server-wide auto-tune off,
            # and WolfRAT keeps that off for good now (the tuner is per player):
            # those minutes decide nothing and are not logged.
            self._last_tune_minute = max([self._last_tune_minute]
                                         + [st.minute for st in stats.tune_log])
        elif stats.has_tuner and stats.tune_log:
            for st in stats.tune_log:
                if st.minute <= self._last_tune_minute:
                    continue
                self._last_tune_minute = st.minute
                if (st.minute, st.tick_count) in self._logged:
                    continue             # logged before WolfRAT restarted
                if st.median_ms is None:
                    msg = (f"Auto-tune min #{st.minute} [{mode_name}]: holding Extra {st.after_ms:+d} ms "
                           f"(waiting for 450 close shots in 30 min: {st.samples} in {st.window_mins} min)")
                elif st.after_ms != st.before_ms:
                    msg = (f"Auto-tune min #{st.minute} [{mode_name}]: Extra {st.before_ms:+d} -> {st.after_ms:+d} ms "
                           f"(rolling best {st.median_ms:+d} ms from {st.samples} shots / {st.window_mins} min)")
                else:
                    msg = (f"Auto-tune min #{st.minute} [{mode_name}]: kept Extra {st.after_ms:+d} ms "
                           f"(rolling best {st.median_ms:+d} ms from {st.samples} shots / {st.window_mins} min)")
                added.append(self.note(msg, kind="tune_step", now=now, pid=pid,
                                       tune_mode=mode_name, step=st.as_dict()))
        if include_snapshot and self.snapshot_wanted(pid, stats):
            mark = snapshot_mark(pid, stats)
            self._snap_quiet = mark == self._snap_mark
            self._snap_mark = mark
            gain = stats.gain_percent
            gain_str = "-" if gain is None else f"{gain:+.0f}%"
            # The Extra of everyone without an own value: the setting, unless an
            # older helper's server-wide auto-tune still applies its own.
            live_extra = (stats.tune_value_ms if (stats.has_tuner and stats.tune_mode == TUNE_APPLY)
                          else settings.extra_ms)
            pt_mode = PT_MODE_NAMES.get(settings.tune_mode, "off")
            band_parts = []
            for b in stats.bands:
                lag_pct = b.percent(b.hits_lag, b.close_lag)
                plain_pct = b.percent(b.plain_lag, b.close_lag_plain)
                if lag_pct is not None or b.close_low:
                    l_str = "-" if lag_pct is None else f"{lag_pct:.0f}%"
                    p_str = "-" if plain_pct is None else f"{plain_pct:.0f}%"
                    band_parts.append(f"{b.label}: lag {l_str}/plain {p_str}")
            bands_summary = (" | Bands " + ", ".join(band_parts)) if band_parts else ""
            bots = stats.bot_totals if stats.has_v4 else None
            if bots and (bots.close_lag or bots.close_low):
                lag_pct = bots.percent(bots.hits_lag, bots.close_lag)
                plain_pct = bots.percent(bots.plain_lag, bots.close_lag_plain)
                bands_summary += (" | bots: lag " + ("-" if lag_pct is None else f"{lag_pct:.0f}%")
                                  + "/plain " + ("-" if plain_pct is None else f"{plain_pct:.0f}%"))
            msg = (f"Snapshot ({stats.seconds // 60}m): {stats.hits} hits vs {stats.plain_hits} plain ({gain_str}), "
                   f"saved {stats.gained} / cost {stats.lost}, "
                   f"active Extra {live_extra:+d} ms [per player: {pt_mode}]{bands_summary}")
            added.append(self.note(
                msg, kind="snapshot", now=now, pid=pid,
                setting=describe_setting(settings, live_extra),
                tick_ms=round(stats.tick_us / 1000.0, 2),
                seconds=stats.seconds, tests=stats.tests,
                hits=stats.hits, plain_hits=stats.plain_hits,
                gained=stats.gained, lost=stats.lost,
                tune_mode=mode_name,
                player_tune_mode=pt_mode,
                bands=[b.as_dict() for b in stats.bands] if stats.has_targets else [],
                players=[p.__dict__ for p in stats.players],
                targets=[t.__dict__ for t in stats.targets] if stats.has_targets else [],
                **(v4_record(stats) if stats.has_v4 else {}),
                **(v5_record(stats) if stats.has_v5 else {}),
                **(v6_record(stats) if stats.has_v6 else {}),
                **(v7_record(stats) if stats.has_v7 else {}),
                **(v8_record(stats) if stats.has_v8 else {}),
            ))
        return added


# ------------------------------------------------ the shot log (helper version 10)
class ShotRecord(ctypes.LittleEndianStructure):
    """One record of the helper's shot log ring (block version 9). The same layout
    as WlcShot in the helper's payload.c (184 bytes; checked below)."""
    _pack_ = 4
    _fields_ = [("seq", ctypes.c_uint32), ("tick", ctypes.c_uint32), ("time_ms", ctypes.c_uint32),
                ("kind", ctypes.c_int32), ("shooter_slot", ctypes.c_int32),
                ("target_slot", ctypes.c_int32), ("shooter_entity", ctypes.c_uint32),
                ("target_entity", ctypes.c_uint32), ("shooter_ping", ctypes.c_int32),
                ("target_ping", ctypes.c_int32), ("rewind_q8", ctypes.c_uint32),
                ("rewind_ms", ctypes.c_int32), ("extra_ms", ctypes.c_int32),
                ("tick_us", ctypes.c_int32), ("dist_mm", ctypes.c_int32),
                ("shift_mm", ctypes.c_int32 * 3), ("shift_state", ctypes.c_int32),
                ("tgt_move_mm", ctypes.c_int32 * 3), ("tgt_dz8_mm", ctypes.c_int32),
                ("tgt_live_minus_table_mm", ctypes.c_int32 * 3),
                ("sht_move_mm", ctypes.c_int32 * 3), ("miss_live_mm", ctypes.c_int32),
                ("miss_rew_mm", ctypes.c_int32), ("ammo_flags", ctypes.c_uint32),
                ("step_mm", ctypes.c_int32), ("bullet_radius_mm", ctypes.c_int32),
                ("wall_mm", ctypes.c_int32), ("tgt_flags", ctypes.c_uint32),
                ("sht_flags", ctypes.c_uint32), ("tgt_move_order", ctypes.c_uint32),
                ("sht_move_order", ctypes.c_uint32), ("fixes", ctypes.c_uint32),
                ("answers", ctypes.c_uint32), ("plain_victim", ctypes.c_int32),
                ("decided_victim", ctypes.c_int32), ("candidates", ctypes.c_int32),
                ("near_count", ctypes.c_int32), ("reserved", ctypes.c_uint32)]

    @classmethod
    def example_for_tests(cls) -> "ShotRecord":
        """A LOST record as the helper writes one (for tests and the report tool's)."""
        r = cls()
        r.seq, r.tick, r.time_ms, r.kind = 1, 5000, 1000000, 1
        r.shooter_slot, r.target_slot = 3, 5
        r.shooter_entity, r.target_entity = 0x0D550000, 0x0D560000
        r.shooter_ping, r.target_ping, r.rewind_q8, r.rewind_ms = 141, 40, 3376, 211
        r.extra_ms, r.tick_us, r.dist_mm = 70, 16000, 6000
        r.shift_mm[:] = [-120, 40, 0]
        r.shift_state = 1
        r.tgt_move_mm[:] = [8, 30, 120]
        r.sht_move_mm[:] = [0, 0, -1]
        r.miss_live_mm, r.miss_rew_mm = 0, 125
        r.step_mm, r.bullet_radius_mm, r.wall_mm = 15000, 99, -1
        r.tgt_flags = r.sht_flags = 0x100
        r.tgt_move_order = MOVE_ORDER_CROUCH
        r.fixes = 0x80
        r.answers = SHOT_ANS_WHATIF_RAN | SHOT_ANS_PLAIN | SHOT_ANS_NOREWIND | 1
        r.plain_victim = SHOT_VIC_SOMEONE | 6
        r.candidates = r.near_count = 1
        return r


assert ctypes.sizeof(ShotRecord) == 184, "a shot log record is 184 bytes"
assert ShotRecord.shift_mm.offset == 60 and ShotRecord.tgt_move_mm.offset == 76
assert ShotRecord.sht_move_mm.offset == 104 and ShotRecord.ammo_flags.offset == 124
assert ShotRecord.tgt_flags.offset == 140 and ShotRecord.fixes.offset == 156
assert ShotRecord.near_count.offset == 176


from wolfrat import lag_diagnostics as _diag


class ShotRecord11(ShotRecord):
    _pack_ = 4
    _fields_ = [("v11", _diag.Extension)]


assert ctypes.sizeof(ShotRecord11) == 432 and ShotRecord11.v11.offset == 184


@dataclass
class ShotDrain:
    """What one drain of the ring took: the records, who was in each slot (name and
    entity, read in the same go), and the helper's counters."""
    records: list = field(default_factory=list)
    names: dict = field(default_factory=dict)      # slot -> name
    entities: dict = field(default_factory=dict)   # slot -> entity
    now_ticks: int = 0                             # this PC's tick count at the drain
    head: int = 0
    ack_pending: bool = False  # v11 only; acknowledge after the file closes
    read_before: int = 0
    read_after: int = 0
    dropped: int = 0
    skipped: int = 0
    sampled_out: int = 0
    seen: list = field(default_factory=list)
    mode: int = 0
    cap: int = 0
    problem: str = ""                              # why nothing could be taken ('' = fine)


def drain_shot_log(pid: int, state: Optional["State"], memory,
                   limit: int = SHOT_LOG_MAX_DRAIN) -> ShotDrain:
    """Take the records the helper wrote since the last drain, and move its read
    index past them on v10. On v11 only propose read_after; the caller acknowledges
    the batch once the log write succeeds. A retry can duplicate a line, not erase it.

    Only this build's own helper while it is on and only a block version 9 or
    later (an older helper has no ring: nothing is read or written). The
    helper never writes over a record WolfRAT has not taken (a full ring drops
    the new one and counts it), so a record is whole once ``head`` is past it;
    each record's own number is checked as well and a drain stops at the first
    that does not fit. Raises LagCompError when the server cannot be read."""
    out = ShotDrain()
    if (state is None or not state.on or not state.shared or state.stats is None
            or not state.stats.has_v9):
        return out
    shared = state.shared
    with ServerProcess(pid, read_only=True) as proc:
        version = struct.unpack("<I", proc.read(shared + 4, 4))[0]
        record_type = ShotRecord11 if version == 10 else ShotRecord
        rec_size = ctypes.sizeof(record_type)
        size = struct.unpack("<I", proc.read(shared + 8, 4))[0]
        head_raw = proc.read(shared + _OFF["shot_log_mode"], _V9_SIZE - _V8_SIZE)
        (mode, cap, rsize, offset, head, read, dropped, skipped, sampled,
         s0, s1, s2, s3, s4) = struct.unpack_from("<i13I", head_raw)
        out.now_ticks = _tick_count()
        out.mode, out.cap, out.head, out.read_before = mode, cap, head, read
        out.read_after = read
        out.dropped, out.skipped, out.sampled_out = dropped, skipped, sampled
        out.seen = [s0, s1, s2, s3, s4]
        if version == 10:
            out.seen.extend(struct.unpack_from("<2I", head_raw, 56))
        if not (version in (9, 10) and 1 <= cap <= 1024 and rec_size == rsize and offset == _V9_SIZE
                and offset + cap * rsize <= size):
            out.problem = ("the helper's shot log does not look right (ring of %d x %d bytes "
                           "at %d in a block of %d)" % (cap, rsize, offset, size))
            return out
        waiting = (head - read) & 0xFFFFFFFF
        if waiting > cap:
            # Cannot happen with this helper (it never writes past an unread record).
            # Start again at its head rather than read records that are not whole.
            memory.write(shared + _OFF["shot_log_read"], struct.pack("<I", head))
            out.read_after = head
            out.problem = "the shot log's read index was %d records behind; it starts again" % waiting
            return out
        n = min(waiting, max(0, int(limit)))
        if not n:
            return out
        first = read % cap
        part = min(n, cap - first)
        data = proc.read(shared + offset + first * rsize, part * rsize)
        if n > part:
            data += proc.read(shared + offset, (n - part) * rsize)
        players_raw = proc.read(shared + _OFF["players"], SLOTS * ctypes.sizeof(_Player))
    for i in range(n):
        rec = record_type.from_buffer_copy(data, i * rsize)
        if version == 10 and (rec.v11.ext != 1 or rec.kind not in _diag.KINDS):
            out.problem = "invalid diagnostic extension in record %d" % (read + i)
            break
        if rec.seq != (read + i + 1) & 0xFFFFFFFF:
            out.problem = "record %d of the shot log was not whole yet" % (read + i)
            break
        out.records.append(rec)
    player_size = ctypes.sizeof(_Player)
    for slot in {r.shooter_slot for r in out.records} | {r.target_slot for r in out.records} | {
            (r.plain_victim & 0xFF) - 1 for r in out.records if r.plain_victim & 0xFF} | {
            (r.decided_victim & 0xFF) - 1 for r in out.records if r.decided_victim & 0xFF}:
        if 0 <= slot < SLOTS:
            p = _Player.from_buffer_copy(players_raw[slot * player_size:(slot + 1) * player_size])
            out.names[slot] = p.name.split(b"\0")[0].decode("latin-1", "replace")
            out.entities[slot] = int(p.entity)
    if out.records:
        out.read_after = (read + len(out.records)) & 0xFFFFFFFF
        if version == 9:  # legacy test helper acknowledges directly
            memory.write(shared + _OFF["shot_log_read"], struct.pack("<I", out.read_after))
        else:
            out.ack_pending = True
    return out


def _stance(word: int) -> str:
    """MoveOrder's stance as the game's HUD reads it: crouch first, then prone."""
    return "crouch" if word & MOVE_ORDER_CROUCH else "prone" if word & MOVE_ORDER_PRONE else "stand"


def _shot_victim(code: int, names: dict) -> Optional[dict]:
    if not code:
        return None
    slot = (code & 0xFF) - 1
    return {"slot": slot if slot >= 0 else None,
            "name": names.get(slot) if slot >= 0 else None,
            "dead": bool(code & SHOT_VIC_DEAD), "ai": bool(code & SHOT_VIC_AI)}


def _mm_or_none(values) -> list:
    return [None if v == -1 else int(v) for v in values]


def shot_record_json(rec: ShotRecord, names: dict, pid: int, epoch: float,
                     offsets: Optional[list] = None, entities: Optional[dict] = None) -> str:
    """One record as a line of wolfrat_lag_comp_shots.jsonl. ``names`` / ``entities``:
    slot -> name / entity from the same drain; a name is marked unsure when the slot
    held another entity by then (the player left and someone else came in)."""
    import json
    import time
    entities = entities or {}

    def name(slot: int, entity: int):
        if slot < 0:
            return None, True
        sure = entities.get(slot, entity) == entity
        return names.get(slot), sure

    shooter, shooter_sure = name(rec.shooter_slot, rec.shooter_entity)
    target, target_sure = name(rec.target_slot, rec.target_entity)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(epoch)) + ".%03d" % (
        int(epoch * 1000) % 1000)
    answers = int(rec.answers)
    what_if = ([bool(answers & (1 << c)) for c in range(WHATIF_COLS)]
               if answers & SHOT_ANS_WHATIF_RAN else None)
    tune = ([bool(answers & (1 << (SHOT_ANS_TUNE0 + k))) for k in range(3)]
            if answers & SHOT_ANS_TUNE_RAN else None)
    payload = {
        "v": 1, "kind": SHOT_KINDS.get(int(rec.kind), str(int(rec.kind))),
        "time": stamp, "epoch": round(epoch, 3), "pid": pid, "seq": int(rec.seq),
        "tick": int(rec.tick),
        "shooter": shooter, "shooter_slot": int(rec.shooter_slot),
        "target": target, "target_slot": int(rec.target_slot) if rec.target_slot >= 0 else None,
        "target_ai": not (rec.tgt_flags & 0x100),
        "names_sure": bool(shooter_sure and target_sure),
        "shooter_ping": int(rec.shooter_ping),
        "target_ping": int(rec.target_ping) if rec.target_ping >= 0 else None,
        "rewind_ms": int(rec.rewind_ms), "rewind_q8": int(rec.rewind_q8),
        "extra_ms": int(rec.extra_ms), "tick_us": int(rec.tick_us), "dist_mm": int(rec.dist_mm),
        "shift_mm": [int(v) for v in rec.shift_mm],
        "shift_state": SHOT_SHIFT_STATES.get(int(rec.shift_state), str(int(rec.shift_state))),
        "target_move_mm": _mm_or_none(rec.tgt_move_mm),
        "target_dz8_mm": int(rec.tgt_dz8_mm) if rec.tgt_move_mm[1] != -1 else None,
        "target_live_minus_table_mm": [int(v) for v in rec.tgt_live_minus_table_mm],
        "shooter_move_mm": _mm_or_none(rec.sht_move_mm),
        "miss_live_mm": int(rec.miss_live_mm), "miss_rewound_mm": int(rec.miss_rew_mm),
        "ammo_flags": int(rec.ammo_flags), "step_mm": int(rec.step_mm),
        "bullet_radius_mm": int(rec.bullet_radius_mm),
        "wall_mm": int(rec.wall_mm) if rec.wall_mm >= 0 else None,
        "target_flags": int(rec.tgt_flags), "shooter_flags": int(rec.sht_flags),
        "target_move_order": int(rec.tgt_move_order),
        "shooter_move_order": int(rec.sht_move_order),
        "target_stance": _stance(int(rec.tgt_move_order)),
        "shooter_stance": _stance(int(rec.sht_move_order)),
        "fixes": [n for bit, n in SHOT_FIX_NAMES if rec.fixes & bit], "fixes_raw": int(rec.fixes),
        "answers": {"plain": bool(answers & SHOT_ANS_PLAIN),
                    "decided": bool(answers & SHOT_ANS_DECIDED),
                    "no_rewind": bool(answers & SHOT_ANS_NOREWIND),
                    "what_if": what_if, "tune": tune},
        "answers_raw": answers,
        "plain_victim": _shot_victim(int(rec.plain_victim), names),
        "decided_victim": _shot_victim(int(rec.decided_victim), names),
        "candidates": int(rec.candidates), "near": int(rec.near_count),
    }
    if isinstance(rec, ShotRecord11):
        _diag.enrich(payload, rec, names, entities, name_hash, _stance)
    if offsets is not None and what_if is not None:
        payload["what_if_offsets"] = [None if o == WHATIF_PLAIN else int(o) for o in offsets]
    return json.dumps(payload, separators=(",", ":"))


class ShotLogger:
    """wolfrat_lag_comp_shots.jsonl in WolfRAT's data folder: one line per record
    taken from the helper, and a COUNTS line with the helper's own counters
    (seen by kind, dropped, rate-limited, sampled out) when they moved, at most
    every 30 s. At SHOT_LOG_MAX_BYTES the file becomes ``.jsonl.1`` (the one old
    copy kept; an older .1 is deleted). A failed write is said once."""

    COUNTS_EVERY_S = 30.0

    def __init__(self, data_dir: str, log: Optional[Callable[[str], None]] = None,
                 max_bytes: int = SHOT_LOG_MAX_BYTES):
        self.path = os.path.join(data_dir, SHOT_LOG_FILE)
        self.max_bytes = max_bytes
        self._log = log
        self.problem = ""
        self._counts: dict = {}          # pid -> (last counters, when written)
        self.written = 0                 # record lines written by this WolfRAT

    def _rotate(self) -> None:
        try:
            if os.path.getsize(self.path) < self.max_bytes:
                return
        except OSError:
            return
        os.replace(self.path, self.path + ".1")

    def write(self, drain: ShotDrain, pid: int, now: Optional[float] = None,
              offsets: Optional[list] = None) -> int:
        """Append what one drain took. Returns the record lines written."""
        import json
        import time
        now = time.time() if now is None else now
        lines = []
        for rec in drain.records:
            age_ms = (drain.now_ticks - rec.time_ms) & 0xFFFFFFFF
            if age_ms > 0x7FFFFFFF:
                age_ms = 0
            lines.append(shot_record_json(rec, drain.names, pid, now - age_ms / 1000.0,
                                          offsets, drain.entities))
        counters = (drain.head, drain.dropped, drain.skipped, drain.sampled_out,
                    tuple(drain.seen))
        last = self._counts.get(pid)
        if drain.cap and (last is None or (last[0] != counters
                                           and now - last[1] >= self.COUNTS_EVERY_S)):
            kinds = _diag.KINDS if len(drain.seen) >= 7 else SHOT_KINDS
            seen = list(drain.seen) + [0] * len(kinds) + [0]
            lines.append(json.dumps({
                "v": 1, "kind": "COUNTS",
                "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
                "epoch": round(now, 3), "pid": pid, "mode": drain.mode, "cap": drain.cap,
                "head": drain.head, "read": drain.read_after, "dropped": drain.dropped,
                "skipped": drain.skipped, "sampled_out": drain.sampled_out,
                "seen": {kinds[k]: int(seen[k]) for k in kinds},
                "problem": drain.problem or None}, separators=(",", ":")))
        has_counts = len(lines) > len(drain.records)
        if not lines:
            return 0
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            self._rotate()
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
        except Exception as exc:
            why = f"{exc.__class__.__name__}: {exc}"
            if why != self.problem and self._log is not None:
                self._log("Lag compensation: could not write the shot log "
                          f"({SHOT_LOG_FILE}) - {why}. Lag compensation is not affected.")
            self.problem = why
            return 0
        if self.problem and self._log is not None:
            self._log("Lag compensation: the shot log is being written again.")
        self.problem = ""
        if has_counts:
            self._counts[pid] = (counters, now)
        n = len(drain.records)
        self.written += n
        return n


def prepare_helper(data_dir: str) -> tuple[Optional[str], str]:
    """(the file name this WolfRAT build loads, '') or (None, why not).

    Never raises: the Lag compensation page is built while WolfRAT's window
    is, and an error here stopped WolfRAT opening at all (review 2026-12-15,
    Server 1)."""
    try:
        _, name, _ = materialize_dll(data_dir)
        return name, ""
    except LagCompError as exc:
        return None, str(exc)
    except Exception as exc:          # OSError and anything else: never stops WolfRAT
        return None, f"{HELPER_NOT_AVAILABLE} ({exc.__class__.__name__}: {exc})."


def loaded_name(data_dir: str) -> Optional[str]:
    """The file name this WolfRAT build loads (for read_state); None when the
    helper is not available (prepare_helper says why)."""
    return prepare_helper(data_dir)[0]
