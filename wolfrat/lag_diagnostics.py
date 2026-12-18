"""Offline diagnostics for lag helper v11, block 10. WlcShot in payload-v11/payload.c.
This module only interprets a copy of a record; it has no game or file access.
"""

import ctypes as ct

U, I = ct.c_uint32, ct.c_int32
KINDS = {1: "LOST", 2: "GAINED", 3: "ALLMISS", 4: "HIT", 5: "ALTONLY", 6: "SWITCH"}
CONTROLS = {
    0: "not requested",
    1: "measured",
    2: "reused zero-rewind",
    3: "identical to stock",
    4: "budget exhausted",
}
ANSWERS = (
    "stock",
    "-80",
    "-40",
    "+0",
    "+40",
    "+80",
    "+120",
    "+160",
    "zero",
    "centre",
    "down",
    "up",
    "control",
)


class Extension(ct.LittleEndianStructure):
    _pack_ = 4
    _fields_ = [
        ("ext", U),
        ("step_in_tick", U),
        ("plain_entity", U),
        ("decided_entity", U),
        ("alt_entity", U),
        ("alt_answer", I),
        ("alt_victims", I),
        ("all_miss_state", I),
        ("ran", U),
        ("own", U),
        ("live", U),
        ("victims", I * 13),
        ("control", I),
        ("control_entity", U),
        ("pose", U),
        ("pose_tick", U),
        ("pose_back", I),
        ("span", I),
        ("yaw_now", U),
        ("pitch_now", U),
        ("yaw_tick", U),
        ("order_tick", U),
        ("yaw_rew", U),
        ("pitch_rew", U),
        ("order_rew", U),
        ("sweep", U),
        ("samples", I),
        ("hist_ticks", I),
        ("path_mm", I),
        ("net_mm", I),
        ("max_step_mm", I),
        ("still_steps", I),
        ("last_move_ago", I),
        ("shooter_yaw", U),
        ("shooter_pitch", U),
        ("shooter_hash", U),
        ("target_hash", U),
        ("identity", U),
        ("start", I * 3),
        ("direction", I * 3),
        ("length", I),
        ("end", I * 3),
        ("proj_link", I),
        ("reserved", U),
    ]


assert ct.sizeof(Extension) == 248
assert (
    Extension.victims.offset,
    Extension.pose.offset,
    Extension.yaw_rew.offset,
    Extension.path_mm.offset,
    Extension.start.offset,
    Extension.proj_link.offset,
) == (44, 104, 136, 160, 200, 240)


def _angle(now, old):
    return round((((now - old + 2**31) % 2**32) - 2**31) * 360 / 2**32, 3)


def enrich(out, r, names, entities, name_hash, stance):
    """Upgrade the v10 JSON projection. Do not export process addresses or identity hashes.

    The 13 answer slots are ordered as ANSWERS. -1 means untested; 0 means no victim.
    'zero' is the legacy answer (sometimes just stock); only control_valid allows attribution.
    """
    e = r.v11
    if e.ext != 1 or r.kind not in KINDS:
        raise ValueError("unknown diagnostic record")
    out.update(v=2, kind=KINDS[r.kind], time_ms=int(r.time_ms))
    verified = {}
    for role, slot, ent, h, bit in (
        ("shooter", r.shooter_slot, r.shooter_entity, e.shooter_hash, 1),
        ("target", r.target_slot, r.target_entity, e.target_hash, 2),
    ):
        n = names.get(slot)
        ok = bool(e.identity & bit and ent and n and entities.get(slot) == ent and h and name_hash(n) == h)
        out[role] = n if ok else None
        out[role + "_verified"] = ok
        if ok:
            verified[(slot, ent)] = n
    out["names_sure"] = out["shooter_verified"] and (out["target_verified"] or out["target_ai"])
    for role, ent in (("plain_victim", e.plain_entity), ("decided_victim", e.decided_entity)):
        victim = out[role]
        if victim:
            # SWITCH: no hash is available for the second person. Retain its slot, not an unsafe name.
            victim["name"] = verified.get((victim["slot"], ent))
    valid = bool(e.pose & 0x10 and e.hist_ticks >= e.span > 0)
    pose = bool(valid and (e.pose & 0x204) == 0x204 and not e.pose & 8)
    ctrl = e.control in (1, 2, 3) and bool(e.ran & 4096)
    if not r.fixes & 0x200 and r.fixes & 0x80:
        out["answers"]["no_rewind"] = None  # no dedicated legacy answer, not the control
    d = dict(
        step_in_tick=e.step_in_tick,
        projectile_id=None,
        control_valid=ctrl,
        control=CONTROLS.get(e.control, "unknown"),
        control_live=bool(e.live & 4096) if ctrl else None,
        control_matches_plain=(e.control_entity == e.plain_entity) if ctrl else None,
        control_matches_decided=(e.control_entity == e.decided_entity) if ctrl else None,
        alt_answer=ANSWERS[e.alt_answer] if r.kind == 5 and 1 <= e.alt_answer <= 11 else None,
        alt_distinct_victims=e.alt_victims,
        all_miss_state=e.all_miss_state,
        whatif_complete=(e.ran & 255) == 255 and bool(e.own & 0xFE),
        answers_ran=e.ran,
        scratch_answers=e.own,
        live_answers=e.live,
        victim_codes=[e.victims[i] if e.ran & (1 << i) else -1 for i in range(13)],
        pose_flags=e.pose,
        position_valid=valid,
        pose_valid=pose,
        pose_samples=e.samples,
        pose_tick=e.pose_tick if pose else None,
        pose_back=e.pose_back,
        stance_then=stance(e.order_rew) if pose else None,
        yaw_delta_deg=_angle(e.yaw_now, e.yaw_rew) if pose else None,
        pitch_delta_deg=_angle(e.pitch_now, e.pitch_rew) if pose else None,
        yaw_sweep_deg=round(e.sweep * 360 / 2**32, 3) if pose and e.pose & 32 else None,
        look_now=[e.yaw_now, e.pitch_now],
        shooter_look_now=[e.shooter_yaw, e.shooter_pitch],
        order_then=e.order_rew if pose else None,
        order_tick=e.order_tick if e.pose & 2 else None,
        history_ticks=e.hist_ticks,
        span_ticks=e.span,
        path_mm=e.path_mm if valid else None,
        net_mm=e.net_mm if valid else None,
        max_step_mm=e.max_step_mm if valid else None,
        still_steps=e.still_steps if valid else None,
        last_move_ago=e.last_move_ago if valid else None,
        start_q16=list(e.start),
        end_q16=list(e.end),
        direction_q16=list(e.direction),
        length_q16=e.length,
    )
    out["diagnostic"] = d
