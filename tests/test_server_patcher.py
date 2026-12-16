"""The Patcher (2026-09-27) against a fake stock exe carrying the bytes the
jo-server-patches scripts assert.  Real exes cannot go in the repo; on the FMJ
box the engine was checked byte for byte against the published scripts: the
live server exe rebuilt exactly (68de3776 + Kill List + spectator + long chat
colour = 273bc0ea), a stock+LAA exe with everything on matched the scripts'
chain, and the 1 GB DLL matched the one built by hand (64dfdb18)."""

import os
import struct

import pytest

from wolfrat import server_patcher as P
from wolfrat import server_patches as sp

BASE = 0x400000
SECTIONS = (                       # name, va, virtual size, raw size
    (b".text", 0x1000, 0x394000, 0x394000),
    (b"_text", 0x395000, 0x2AA10, 0x2B000),        # stock: the zero tail is unmapped
    (b".rdata", 0x3C0000, 0x40000, 0x40000),
)
RAW0 = 0x400
TICK = struct.pack("<I", 0x7C0208).hex()          # GetTickCount

STOCK = {
    0x4056E6: "03c003c0",
    0x4C4B12: "b802000000",                       # mov eax, 2 (the speed)
    0x626954: "8b8fb807000083c1",
    0x4A7CE3: "0000000c",
    0x52B85E: "33c0390544075502" "8935081f4e02" "0f95c0",
    0x52B89F: "c1e008", 0x52B8CA: "c1e208",
    0x52B75C: "ff15" + TICK, 0x52B798: "ff15" + TICK, 0x52B8B8: "ff15" + TICK,
    0x52BA7E: "ff15" + TICK, 0x52BA95: "8b1d" + TICK,
    0x52B8B0: "6a01ff15d4007c00", 0x52B8DF: "72c7",
    0x516BBA: "c781240100006c020000", 0x517937: "c780240100006c020000",
    0x517952: "c781240100006c020000", 0x517960: "c782240100006c020000",
    0x519FE7: "c780240100006c020000", 0x51A882: "c780240100006c020000",
    0x54D13B: "893544085502",
    0x726015: "cc" * 17, 0x7472C9: "cc" * 42,
    0x7D477C: b"enable_keyboardtips\0".hex(),
    0x7D3B90: b"enable_keyboardtips  = %i\n\0".hex(),
    0x504C2B: "80e201",
    0x5137C7: "80bed788010000740d833d28194c02000f8488090000",
    0x5047A0: "8b44240855", 0x42B910: "0fb6442404", 0x51416D: "5f33cce806692500",
    0x49A93B: "e820e6ffff", 0x49A971: "e87adaffff", 0x49A9DC: "8d4c240451",
    0x546E8B: "3b15d07d4e02", 0x546EAE: "3b05c07d4e02",      # claymore / AT mine tests
    0x51E94D: "a1040a5502",                                  # 22: rules word load
    0x4B7D43: "f7462400000004",                              # fall damage: Indestructible test
}


def fake_exe(sites=STOCK, laa=False) -> bytes:
    pe = 0x80
    head = bytearray(RAW0)
    head[0:2] = b"MZ"
    struct.pack_into("<I", head, 0x3C, pe)
    head[pe:pe + 4] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", head, pe + 4, 0x14C, len(SECTIONS), 0, 0, 0, 0xE0,
                     0x0102 | (0x20 if laa else 0))
    struct.pack_into("<I", head, pe + 24 + 28, BASE)
    raw = RAW0
    body = bytearray()
    layout = []
    for i, (name, va, vs, rs) in enumerate(SECTIONS):
        o = pe + 24 + 0xE0 + i * 40
        head[o:o + 8] = name.ljust(8, b"\0")
        struct.pack_into("<IIII", head, o + 8, vs, va, rs, raw)
        struct.pack_into("<I", head, o + 36, 0xE0000020)
        layout.append((BASE + va, rs, len(body)))
        body += bytes(rs)
        raw += rs
    for va, hx in sites.items():
        data = bytes.fromhex(hx)
        for start, rs, at in layout:
            if start <= va < start + rs:
                body[at + va - start:at + va - start + len(data)] = data
    return bytes(head) + bytes(body)


def server(tmp_path, data=None, cfg="lock_framerate = 1\n", dll=None):
    exe = tmp_path / "jointops.exe"
    exe.write_bytes(data or fake_exe())
    if cfg:
        (tmp_path / "game.cfg").write_text(cfg)
    if dll is not None:
        (tmp_path / "binkw32.dll").write_bytes(dll)
    return str(exe)


def hook_dll(arena=0x20000000) -> bytes:
    size = struct.pack("<I", arena)
    body = bytes.fromhex("c785d8feffff") + size + bytes.fromhex("c7442410") + size
    head = bytearray(0x200)
    head[0:2] = b"MZ"
    struct.pack_into("<I", head, 0x3C, 0x80)
    head[0x80:0x84] = b"PE\0\0"
    return bytes(head) + body + bytes(64)


def everything(**kw) -> P.Choice:
    choice = P.Choice(speed=64, memory=1024, laa=True, fps_lock=True, spawn=True,
                      kill_list=True, spectator=True, long_chat=True, chat_colour=True,
                      keep_claymores=True, keep_at_mines=True, revive_fall=True,
                      first_person=True)
    for key, value in kw.items():
        setattr(choice, key, value)
    return choice


def test_stock_state(tmp_path):
    state = P.read_state(server(tmp_path))
    assert state.known and state.admin_fix is False and state.speed == 64 and state.memory == 192
    assert state.spawn == "stock" and state.long_chat == "off" and state.spectator is False
    assert not state.memory_in_dll and not state.laa and state.fps_lock is False


def test_everything_on_a_stock_exe_and_the_patches_page_agrees(tmp_path):
    path = server(tmp_path)
    before = open(path, "rb").read()
    result = P.build(path, everything())
    assert open(path, "rb").read() == before                      # the original is never touched
    assert result.exe_path == str(tmp_path / P.OUT_EXE) and result.dll_path == ""
    assert result.changed[0] == "Admin-port crash fix"
    by = {f.key: f for f in result.report.findings}
    assert by["admin_crash"].level == sp.GOOD and by["kill_list"].level == sp.GOOD
    assert by["memory"].detail == "1 GB." and by["laa"].level == sp.GOOD
    assert by["fps"].detail.endswith("~125 FPS.")                  # checked with the planned cfg line
    assert by["spawn"].detail.startswith("Set in game.cfg")         # the time is the admin's, in game.cfg
    assert by["spectator"].level == sp.GOOD and "with colours" in by["long_chat"].detail
    assert result.report.headline.startswith("64 Hz · 1 GB · ~125 FPS")
    assert P.FP_STEP in result.steps                                # first person: the admin picks 0 or 1
    cfg = [step for step in result.steps if "game.cfg in the server folder" in step and step != P.FP_STEP]
    assert cfg == ["With the server still stopped (game.cfg cannot be changed while it runs), "
                   "open game.cfg in the server folder (next to jointops.exe) and set:  "
                   "lock_framerate = 7  (7 = ~125 FPS; without it one CPU core runs at 100%). "
                   "Add a line if it is not there."]
    assert not any("e_spawn_protection" in step for step in result.steps)
    assert result.steps[0] == "Stop the game server." and result.steps[-1].startswith("Start the server")
    assert f"Rename {P.OUT_EXE} to jointops.exe." in result.steps


def test_building_again_on_the_copy_changes_nothing(tmp_path):
    result = P.build(server(tmp_path), everything())
    data = open(result.exe_path, "rb").read()
    state = P.state_of("x", sp.Exe(data), {"lock_framerate": "7", "e_spawn_protection": "5"}, None)
    again, changed = P.plan_exe(data, state, everything())
    assert again == data and changed == []


def test_the_admin_fix_goes_in_even_with_nothing_ticked(tmp_path):
    none = P.Choice(speed=32, memory=192, laa=False, fps_lock=False, spawn=False,
                    kill_list=False, spectator=False, long_chat=False)
    result = P.build(server(tmp_path, cfg=""), none)
    assert result.changed == ["Admin-port crash fix", "Server speed 32 Hz"]
    assert {f.key: f for f in result.report.findings}["admin_crash"].level == sp.GOOD


def test_nothing_to_do_is_said_not_built(tmp_path):
    first = P.build(server(tmp_path), everything())
    folder = tmp_path / "done"
    folder.mkdir()
    path = server(folder, open(first.exe_path, "rb").read(),
                  cfg="lock_framerate = 7\ne_spawn_protection = 5\n")
    with pytest.raises(P.PatchError, match="nothing to build"):
        P.build(path, everything())
    assert not (folder / P.OUT_EXE).exists()


def hole(data: bytes) -> tuple:
    exe = sp.Exe(data)
    return sp.hole_skip(exe), sp.hole_skip_version(exe)


def test_hole_skip_comes_with_64_and_125_hz(tmp_path):
    """Dale 2026-09-27: 64 Hz does not work without it, 125 Hz needs the
    tuned version.  (On the FMJ box: 32 Hz v2 -> 64 Hz = the shipped 64 Hz v2
    exe, 32 Hz v2 -> 125 Hz + frame lock = the shipped 125 Hz v2 exe.)"""
    for hz, settings in ((64, (8, 64)), (125, (6, 32))):
        folder = tmp_path / str(hz)
        folder.mkdir()
        result = P.build(server(folder), everything(speed=hz))
        assert f"Hole-skip ({hz} Hz version)" in result.changed
        assert hole(open(result.exe_path, "rb").read()) == (True, settings)
        assert {f.key: f for f in result.report.findings}["hole_skip"].level == sp.GOOD
    folder = tmp_path / "32"
    folder.mkdir()
    result = P.build(server(folder), everything(speed=32))
    assert not any("Hole-skip" in c for c in result.changed)
    assert hole(open(result.exe_path, "rb").read()) == (False, None)


def test_changing_speed_switches_the_hole_skip_version(tmp_path):
    first = P.build(server(tmp_path), everything(speed=64))
    folder = tmp_path / "srv"
    folder.mkdir()
    path = server(folder, open(first.exe_path, "rb").read())
    result = P.build(path, everything(speed=125))
    assert "Hole-skip switched to the 125 Hz version" in result.changed
    assert hole(open(result.exe_path, "rb").read()) == (True, (6, 32))
    state = P.read_state(path)
    assert P.hole_plan(state, 32) == "" and P.hole_plan(state, 64) == ""


def test_custom_hole_skip_settings_are_left_alone(tmp_path):
    first = P.build(server(tmp_path), everything(speed=125))
    data = bytearray(open(first.exe_path, "rb").read())
    img = P.Image(bytes(data))
    data[img.offset(sp.HOLE_LAG_VA)] = 0x10                         # an admin's own tuning
    folder = tmp_path / "srv"
    folder.mkdir()
    state = P.read_state(server(folder, bytes(data)))
    assert state.hole_settings == (6, 16) and P.hole_plan(state, 64) == ""


def test_the_32_hz_joexefix_leftover_byte_still_leaves_room(tmp_path):
    img = P.Image(fake_exe())
    img.data[img.offset(0x794E40)] = 0xFF                            # the stray byte the 32 Hz exes carry
    assert P.hole_room(img)
    img.data[img.offset(0x794E00)] = 0x12                            # anything else: no room
    img.data[img.offset(0x4C4B13)] = 0x04                            # a 32 Hz exe
    state = P.read_state(server(tmp_path, bytes(img.data)))
    assert not state.hole_room and not P.speed_allowed(state, 64)[0]   # raising it needs hole-skip
    assert P.speed_allowed(state, 32)[0]
    with pytest.raises(P.PatchError, match="hole-skip"):
        P.build(state.exe_path, everything(speed=64))


def test_staying_at_the_exes_own_speed_is_always_allowed(tmp_path):
    """review 2026-12-15 (01-server 35): a 64 / 125 Hz exe with something else at
    the hole-skip spot could get no patch at all unless it dropped to 32 Hz."""
    for hz, byte in ((64, "b802000000"), (125, "b801000000")):
        folder = tmp_path / str(hz)
        folder.mkdir()
        sites = {**STOCK, 0x4C4B12: byte, 0x626954: "e9aabbccdd909090"}   # a foreign jump there
        state = P.read_state(server(folder, fake_exe(sites)))
        assert state.hole_skip is None and not state.hole_room
        assert P.speed_allowed(state, hz)[0]
        result = P.build(state.exe_path, P.Choice(speed=hz, memory=192, kill_list=True))
        assert "Kill List crash fix" in result.changed
        assert not any("Hole-skip" in c for c in result.changed)
        assert sp.Exe(open(result.exe_path, "rb").read()).read(0x626954, 8) == bytes.fromhex("e9aabbccdd909090")
    assert P.speed_allowed(state, 64)[0]                            # 125 -> 64: going down stays allowed


def test_a_speed_setting_without_a_name_can_still_be_patched(tmp_path):
    """Dale 2026-09-27: the game's own speed is not one of 32/64/125.  Whatever
    the number, the admin just picks 32, 64 or 125."""
    path = server(tmp_path, fake_exe({**STOCK, 0x4C4B12: "b80a000000"}))
    state = P.read_state(path)
    assert state.known and state.speed is None
    assert {f.key: f for f in sp.check(path).findings}["speed"].detail == "Unknown."
    result = P.build(path, everything(speed=125))
    assert "Server speed 125 Hz" in result.changed and result.report.headline.startswith("125 Hz")
    odd = server(tmp_path, fake_exe({**STOCK, 0x4C4B12: "b9020000"}))  # not the instruction
    assert not P.read_state(odd).known


def test_125_hz_always_gets_the_frame_rate_lock(tmp_path):
    """Dale 2026-09-27: 125 Hz without the lock runs the wrong frame rate."""
    result = P.build(server(tmp_path), everything(speed=125, fps_lock=False))
    assert "Frame rate lock" in result.changed
    cfg_steps = [step for step in result.steps if "lock_framerate = 7" in step]
    assert len(cfg_steps) == 1
    order = [result.steps.index(cfg_steps[0]), len(result.steps) - 1]
    assert result.steps[0] == "Stop the game server." and order[0] < order[1]   # set before the start
    folder = tmp_path / "64"
    folder.mkdir()
    result = P.build(server(folder), everything(speed=64, fps_lock=False))
    assert "Frame rate lock" not in result.changed
    assert not any("lock_framerate" in step for step in result.steps)


def test_1gb_brings_large_address_aware(tmp_path):
    result = P.build(server(tmp_path), everything(laa=False, memory=1024))
    assert "Large Address Aware" in result.changed
    result = P.build(server(tmp_path), everything(laa=False, memory=512))
    assert "Large Address Aware" not in result.changed


def test_memory_in_the_hook_dll_is_changed_there_and_the_exe_keeps_its_192(tmp_path):
    path = server(tmp_path, dll=hook_dll(0x20000000))
    state = P.read_state(path)
    assert state.memory_in_dll and state.memory == 512
    result = P.build(path, everything(memory=1024))
    assert result.dll_path == str(tmp_path / P.OUT_DLL)
    new_dll = open(result.dll_path, "rb").read()
    assert P.dll_memory(new_dll) == 0x40000000
    assert open(tmp_path / "binkw32.dll", "rb").read() == hook_dll(0x20000000)
    exe = sp.Exe(open(result.exe_path, "rb").read())
    assert exe.read(sp.ARENA_VA, 4) == bytes.fromhex("0000000c")   # a patched exe stops the DLL loading
    assert f"Rename {P.OUT_DLL} to binkw32.dll." in result.steps
    assert {f.key: f for f in result.report.findings}["memory"].detail == "1 GB."


def test_only_the_dll_changes_when_the_exe_already_has_everything(tmp_path):
    first = P.build(server(tmp_path), everything(memory=192))
    folder = tmp_path / "srv"
    folder.mkdir()
    path = server(folder, open(first.exe_path, "rb").read(),
                  cfg="lock_framerate = 7\ne_spawn_protection = 5\n", dll=hook_dll(0x20000000))
    result = P.build(path, everything(memory=1024))
    assert result.exe_path == "" and result.dll_path and result.changed == ["Mission memory 1 GB"]
    assert not any("jointops" in step for step in result.steps)


def test_a_dll_without_the_memory_setting_is_refused():
    with pytest.raises(P.PatchError):
        P.patch_dll_memory(hook_dll() + hook_dll()[0x200:], 1024)   # two matches: not ours
    with pytest.raises(P.PatchError):
        P.patch_dll_memory(b"MZ" + bytes(0x200), 1024)


def test_long_chat_colours_switch_without_rebuilding_it(tmp_path):
    plain = P.build(server(tmp_path), everything(chat_colour=False))
    folder = tmp_path / "srv"
    folder.mkdir()
    path = server(folder, open(plain.exe_path, "rb").read())
    assert P.read_state(path).long_chat == "plain"
    result = P.build(path, everything(chat_colour=True))
    assert "Long chat colours on" in result.changed
    assert P.read_state(result.exe_path).long_chat == "colour"


def test_a_fixed_spawn_time_cannot_become_the_cfg_one(tmp_path):
    fixed = {**STOCK, 0x516BBA: "c78124010000" + struct.pack("<i", 312).hex()}
    state = P.read_state(server(tmp_path, fake_exe(fixed)))
    assert state.spawn == "fixed" and P.default_choice(state).spawn is False
    result = P.build(state.exe_path, everything(spawn=True))        # ticked anyway: left alone
    assert "Spawn protection from game.cfg" not in result.changed
    assert not any("e_spawn_protection" in step for step in result.steps)


def test_an_exe_it_does_not_know_is_refused_untouched(tmp_path):
    odd = {**STOCK, 0x52B89F: "c1e009"}                            # one site differs
    path = server(tmp_path, fake_exe(odd))
    with pytest.raises(P.PatchError, match="Frame rate lock"):
        P.build(path, everything())
    assert not (tmp_path / P.OUT_EXE).exists()
    with pytest.raises(P.PatchError, match="does not recognise"):
        P.build(server(tmp_path, fake_exe({})), everything())
    (tmp_path / "junk.exe").write_bytes(b"not an exe at all" * 10)
    with pytest.raises(P.PatchError):
        P.read_state(str(tmp_path / "junk.exe"))


START_UP = {0x4056E6: bytes.fromhex("c1e00690"),                 # what onHook 0.6.0 does in memory
            0x516BBA: bytes.fromhex("c78124010000") + struct.pack("<i", 313)}


def running(address, size):
    return START_UP.get(address)


def test_fixes_added_at_start_up_are_seen_and_nothing_clashes(tmp_path):
    """The exe still gets the crash fix (it is there whatever starts the
    server; onHook accepts an exe that has it), but spawn protection already
    set at start-up is not taken over unless the admin ticks it."""
    path = server(tmp_path)
    state = P.read_state(path, running)
    assert state.admin_fix is False and state.admin_fix_live and state.spawn_live_ticks == 313
    choice = P.default_choice(state)
    assert choice.spawn is False
    result = P.build(path, choice, running)
    assert result.changed[0] == "Admin-port crash fix"
    assert "Spawn protection from game.cfg" not in result.changed
    assert not any("e_spawn_protection" in step for step in result.steps)


def test_old_unlimited_fps_hack_is_undone_by_the_lock(tmp_path):
    hacked = {**STOCK, 0x52B8B0: "90" * 8, 0x52B8DF: "9090"}
    result = P.build(server(tmp_path, fake_exe(hacked)), everything())
    exe = sp.Exe(open(result.exe_path, "rb").read())
    assert exe.is_(0x52B8B0, "6a01ff15d4007c00") and exe.is_(0x52B8DF, "72c7")


def keep_bytes(data: bytes, device: str) -> tuple:
    site, _stock, cave, code = sp.KEEP[device][:4]
    exe = sp.Exe(data)
    return exe.read(site, 6), exe.read(cave, len(code) // 2)


def test_keep_claymores_and_at_mines_are_separate_patches(tmp_path):
    stock = fake_exe()
    for want in (("claymore",), ("at_mine",), ("claymore", "at_mine")):
        choice = P.Choice(speed=64, keep_claymores="claymore" in want, keep_at_mines="at_mine" in want)
        state = P.state_of("x", sp.Exe(stock), {}, None)
        data, changed = P.plan_exe(stock, state, choice)
        assert len(data) == len(stock)                            # the exe never grows
        for device in ("claymore", "at_mine"):
            site, cave = keep_bytes(data, device)
            if device in want:
                assert P.KEEP_WORDS[device] in changed
                assert cave == bytes.fromhex(sp.KEEP[device][3])
                assert site[0] == 0xE9 and site[5] == 0x90
            else:
                assert P.KEEP_WORDS[device] not in changed
                assert site == bytes.fromhex(sp.KEEP[device][1]) and cave == bytes(31)
        after = P.state_of("x", sp.Exe(data), {}, None)
        assert after.keep_claymores is ("claymore" in want) and after.keep_at_mines is ("at_mine" in want)


def test_keep_patches_default_off_and_the_page_reports_them(tmp_path):
    state = P.read_state(server(tmp_path))
    assert state.keep_claymores is False and state.keep_at_mines is False
    choice = P.default_choice(state)
    assert not choice.keep_claymores and not choice.keep_at_mines   # they change the game: ask first
    by = {f.key: f for f in sp.check(server(tmp_path)).findings}
    assert by["keep_claymore"].level == sp.INFO and by["keep_at_mine"].level == sp.INFO
    result = P.build(server(tmp_path), P.Choice(speed=64, keep_at_mines=True))
    by = {f.key: f for f in result.report.findings}
    assert by["keep_at_mine"].level == sp.GOOD and by["keep_claymore"].level == sp.INFO
    again = P.read_state(result.exe_path)
    assert P.default_choice(again).keep_at_mines and not P.default_choice(again).keep_claymores


def test_keep_patches_sit_with_spectator_and_long_chat(tmp_path):
    data = open(P.build(server(tmp_path), everything()).exe_path, "rb").read()
    exe = sp.Exe(data)
    assert sp.long_chat(exe) == "colour" and exe.read(0x5137C7, 1) == b"\xe9"
    assert sp.keep_device(exe, "claymore") and sp.keep_device(exe, "at_mine")


def test_keep_patch_leaves_a_changed_site_alone(tmp_path):
    sites = dict(STOCK)
    sites[0x546E8B] = "e9aabbccdd90"                               # someone else's jump
    path = server(tmp_path, fake_exe(sites))
    state = P.read_state(path)
    assert state.keep_claymores is None and state.keep_at_mines is False
    data, changed = P.plan_exe(open(path, "rb").read(), state,
                               P.Choice(speed=64, keep_claymores=True, keep_at_mines=True))
    assert changed[-1] == P.KEEP_WORDS["at_mine"] and P.KEEP_WORDS["claymore"] not in changed
    assert sp.Exe(data).read(0x546E8B, 6) == bytes.fromhex("e9aabbccdd90")
    assert {f.key: f for f in sp.check(path).findings}["keep_claymore"].level == sp.UNKNOWN


def test_keep_patch_needs_its_cave_free(tmp_path):
    sites = dict(STOCK)
    sites[0x7BFF00] = "aa"                                         # e.g. a client exe's spectator code
    path = server(tmp_path, fake_exe(sites))
    state = P.read_state(path)
    assert state.keep_claymores is None and state.keep_at_mines is False
    choice = P.default_choice(state)
    choice.keep_claymores = choice.keep_at_mines = True
    _data, changed = P.plan_exe(open(path, "rb").read(), state, choice)  # the rest still builds
    assert P.KEEP_WORDS["at_mine"] in changed and P.KEEP_WORDS["claymore"] not in changed
    assert "no room" in {f.key: f for f in sp.check(path).findings}["keep_claymore"].detail


def test_keep_page_sees_onhook_taking_over_the_redeploy(tmp_path):
    path = server(tmp_path)
    hooked = b"\xe8" + struct.pack("<i", 0x10000000 - (sp.KEEP_DEPLOY_CALL + 5))

    def live(address, size):
        return hooked[:size] if address == sp.KEEP_DEPLOY_CALL else None
    by = {f.key: f for f in sp.check(path, live).findings}
    assert "hook DLL" in by["keep_claymore"].detail and by["keep_claymore"].level == sp.INFO


def test_revive_after_fall_is_one_byte_and_off_by_default(tmp_path):
    path = server(tmp_path)
    state = P.read_state(path)
    assert state.revive_fall is False and not P.default_choice(state).revive_fall
    stock = open(path, "rb").read()
    without, _ = P.plan_exe(stock, state, P.Choice(speed=state.speed or 64))
    with_it, changed = P.plan_exe(stock, state, P.Choice(speed=state.speed or 64, revive_fall=True))
    assert changed[-1] == P.REVIVE_WORDS and len(with_it) == len(stock)
    diff = [i for i, (a, b) in enumerate(zip(without, with_it)) if a != b]
    assert len(diff) == 1 and without[diff[0]] == 0x00 and with_it[diff[0]] == 0x02
    result = P.build(path, P.Choice(speed=64, revive_fall=True))
    assert {f.key: f for f in result.report.findings}["revive_fall"].level == sp.GOOD
    again = P.read_state(result.exe_path)
    assert again.revive_fall is True and P.default_choice(again).revive_fall
    _data, changed = P.plan_exe(open(result.exe_path, "rb").read(), again, P.default_choice(again))
    assert P.REVIVE_WORDS not in changed                        # already in: left alone


def test_revive_patch_leaves_a_changed_site_alone(tmp_path):
    sites = dict(STOCK)
    sites[0x4B7D43] = "e9aabbccdd9090"
    path = server(tmp_path, fake_exe(sites))
    state = P.read_state(path)
    assert state.revive_fall is None
    data, changed = P.plan_exe(open(path, "rb").read(), state, P.Choice(speed=64, revive_fall=True))
    assert P.REVIVE_WORDS not in changed and sp.Exe(data).is_(0x4B7D43, "e9aabbccdd9090")


def test_first_person_patch_and_its_game_cfg_step(tmp_path):
    path = server(tmp_path, cfg="lock_framerate = 7\nmp_3rdperson_driver     = 1\n")
    state = P.read_state(path)
    assert state.first_person is False and not P.default_choice(state).first_person
    result = P.build(path, P.Choice(speed=64, first_person=True))
    data = open(result.exe_path, "rb").read()
    assert len(data) == len(open(path, "rb").read())                # the exe never grows
    exe = sp.Exe(data)
    assert exe.read(sp.FP_CAVE, 25) == bytes.fromhex(sp.FP_CODE)
    assert exe.read(sp.FP_SITE, 1) == b"\xe9" and sp.first_person_driver(exe)
    assert P.FP_WORDS in result.changed and P.FP_STEP in result.steps
    assert result.steps.index(P.FP_STEP) < len(result.steps) - 1     # before "Start the server"
    by = {f.key: f for f in result.report.findings}
    assert by["first_person"].level == sp.INFO and "third person allowed" in by["first_person"].detail


def test_first_person_page_reads_game_cfg(tmp_path):
    plain = server(tmp_path, cfg="mp_3rdperson_driver = 0\n")
    finding = {f.key: f for f in sp.check(plain).findings}["first_person"]
    assert finding.level == sp.WARN and "ignores it" in finding.detail      # set, but no patch
    folder = tmp_path / "patched"
    folder.mkdir()
    data = open(P.build(plain, P.Choice(speed=64, first_person=True)).exe_path, "rb").read()
    locked = server(folder, data, cfg="mp_3rdperson_driver = 0\n")
    finding = {f.key: f for f in sp.check(locked).findings}["first_person"]
    assert finding.level == sp.GOOD and "locked to first person" in finding.detail
    result = P.build(locked, P.Choice(speed=64, first_person=True, kill_list=True))
    assert P.FP_STEP not in result.steps                            # already 0: no step


def test_first_person_needs_its_cave_free_and_sees_onhook(tmp_path):
    sites = dict(STOCK)
    sites[0x7BFF50] = "aa"
    path = server(tmp_path, fake_exe(sites))
    assert P.read_state(path).first_person is None
    assert "no room" in {f.key: f for f in sp.check(path).findings}["first_person"].detail
    folder = tmp_path / "hooked"
    folder.mkdir()
    path = server(folder, fake_exe(), cfg="mp_3rdperson_driver = 0\n")
    hooked = b"\xe9" + struct.pack("<i", 0x10000000 - (sp.FP_SITE + 5))
    by = {f.key: f for f in sp.check(path, lambda a, n: hooked[:n] if a == sp.FP_SITE else None).findings}
    assert by["first_person"].level == sp.GOOD and "hook DLL" in by["first_person"].detail


def test_dll_checksum_matches_pefile_style():
    img = P.Image(hook_dll())
    img.fix_checksum()
    first = bytes(img.data)
    img.fix_checksum()                                             # the old checksum is not summed in
    assert bytes(img.data) == first


# ---- the Patcher page ---------------------------------------------------------

pytest.importorskip("PyQt6")


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_page_without_a_server(qapp):
    from wolfrat.server_patcher_panel import NO_SERVER, ServerPatcherPanel
    panel = ServerPatcherPanel(lambda: "")
    assert panel.status_lbl.text() == NO_SERVER and not panel.build_btn.isEnabled()
    assert panel.admin_box.isChecked() and not panel.admin_box.isEnabled()


def test_page_on_a_stock_exe(qapp, tmp_path):
    from wolfrat.server_patcher_panel import ADMIN_FIX_MISSING, ServerPatcherPanel
    panel = ServerPatcherPanel(lambda: server(tmp_path))
    assert panel.admin_box.isChecked() and not panel.admin_box.isEnabled()
    assert panel.admin_note.text() == ADMIN_FIX_MISSING
    assert all(b.isEnabled() for b in panel.speed_btns.values()) and panel.speed_btns[64].isChecked()
    assert panel.hole_box.isChecked() and not panel.hole_box.isEnabled()
    assert panel.hole_box.text() == "Hole-skip  (64 Hz version)"
    assert "without hole-skip" in panel.speed_note.text() and "Hole-skip (64 Hz version)" in panel.speed_note.text()
    panel.fps_box.setChecked(False)
    panel.speed_btns[125].setChecked(True)
    assert panel.hole_box.text() == "Hole-skip  (125 Hz version)"
    assert panel.fps_box.isChecked() and not panel.fps_box.isEnabled()
    assert panel.fps_box.text().endswith("(needed for 125 Hz)")
    panel.speed_btns[32].setChecked(True)
    assert not panel.hole_box.isChecked()
    assert panel.fps_box.isEnabled() and panel.fps_box.text() == "Frame rate lock (~125 FPS)"
    panel.speed_btns[64].setChecked(True)
    assert panel.memory_btns[512].isChecked()
    panel.memory_btns[1024].setChecked(True)
    assert panel.laa_box.isChecked() and not panel.laa_box.isEnabled()
    panel.memory_btns[512].setChecked(True)
    assert panel.laa_box.isEnabled()
    panel.build()
    assert panel.result is not None and (tmp_path / P.OUT_EXE).exists()
    text = panel.result_lbl.text()
    assert "Built jointops_wolfrat.exe" in text and "Stop the game server." in text


def test_page_marks_what_is_already_in(qapp, tmp_path):
    from wolfrat.server_patcher_panel import ADMIN_FIX_HAVE, ServerPatcherPanel
    first = P.build(server(tmp_path), everything(spectator=False))
    folder = tmp_path / "srv"
    folder.mkdir()
    path = server(folder, open(first.exe_path, "rb").read(),
                  cfg="lock_framerate = 7\ne_spawn_protection = 3\n")
    panel = ServerPatcherPanel(lambda: path)
    assert panel.admin_note.text() == ADMIN_FIX_HAVE
    for box in (panel.fps_box, panel.kill_box, panel.chat_box, panel.laa_box):
        assert box.isChecked() and not box.isEnabled() and box.text().endswith("(already in)")
    assert panel.spawn_box.isChecked() and not panel.spawn_box.isEnabled()
    assert panel.spectator_box.isEnabled() and not panel.spectator_box.isChecked()
    assert panel.spawn_box.text() == "Spawn protection set in game.cfg  (already in: game.cfg says 3 seconds)"
    assert panel.colour_box.isEnabled()


def test_page_on_a_server_that_adds_the_fixes_at_start_up(qapp, tmp_path):
    from wolfrat.server_patcher_panel import ADMIN_FIX_AT_START, ServerPatcherPanel
    path = server(tmp_path)
    panel = ServerPatcherPanel(lambda: path, running)
    assert panel.admin_note.text() == ADMIN_FIX_AT_START
    assert panel.spawn_box.isEnabled() and not panel.spawn_box.isChecked()
    assert "already set to about 5.0 s when the server starts" in panel.extras_note.text()
    assert "MISSING: Admin" not in panel.status_lbl.text()
    panel._chosen = path                                # chosen by hand: not treated as the running server
    panel.refresh(force=True)
    assert "MISSING: Admin" in panel.status_lbl.text()


def test_spawn_line_reads_game_cfg_as_it_is(qapp, tmp_path):
    """Dale 2026-09-27: no seconds box; show what game.cfg says (the patched
    server writes 0 there at first); say nothing extra when the patch is not in."""
    from wolfrat.server_patcher_panel import SPAWN_TEXT, ServerPatcherPanel
    first = P.build(server(tmp_path), everything())
    for cfg, words in (("e_spawn_protection = 0", "game.cfg says 0 seconds"),
                       ("lock_framerate = 7", "not in game.cfg yet")):
        folder = tmp_path / words.replace(" ", "_")
        folder.mkdir()
        path = server(folder, open(first.exe_path, "rb").read(), cfg=cfg)
        panel = ServerPatcherPanel(lambda: path)
        assert panel.spawn_box.text() == f"{SPAWN_TEXT}  (already in: {words})"
    panel = ServerPatcherPanel(lambda: server(tmp_path))            # patch not in
    assert panel.spawn_box.text() == SPAWN_TEXT and panel.spawn_box.isEnabled()
    assert not hasattr(panel, "spawn_secs")


def test_frame_rate_lock_note_warns_about_the_cpu(qapp, tmp_path):
    """Dale 2026-09-27: without lock_framerate = 7 one core runs at 100%."""
    from wolfrat.server_patcher_panel import FPS_NOTE, ServerPatcherPanel
    panel = ServerPatcherPanel(lambda: server(tmp_path))            # game.cfg says 1
    assert panel.fps_box.isChecked() and panel.fps_note.text() == FPS_NOTE
    panel.fps_box.setChecked(False)
    assert panel.fps_note.text() == ""
    folder = tmp_path / "seven"
    folder.mkdir()
    panel = ServerPatcherPanel(lambda: server(folder, cfg="lock_framerate = 7"))
    assert panel.fps_note.text() == "game.cfg has lock_framerate = 7 (~125 FPS)."


def test_page_says_no_to_an_unknown_exe(qapp, tmp_path):
    from wolfrat.server_patcher_panel import NOT_KNOWN, ServerPatcherPanel
    panel = ServerPatcherPanel(lambda: server(tmp_path, fake_exe({})))
    assert panel.status_lbl.text() == NOT_KNOWN and not panel.build_btn.isEnabled()


def test_page_fits_1024x768(qapp, tmp_path):
    """The Server tab leaves about 540 px for a sub-page at 1024x768; the
    page scrolls rather than squashing its boxes."""
    from PyQt6.QtWidgets import QGroupBox, QTabWidget
    from wolfrat.server_patcher_panel import ServerPatcherPanel
    tabs = QTabWidget()
    panel = ServerPatcherPanel(lambda: server(tmp_path))
    tabs.addTab(panel, "Patcher")
    tabs.resize(1004, 540)
    tabs.show()
    for _ in range(20):
        qapp.processEvents()
    for group in panel.findChildren(QGroupBox):
        assert group.height() >= group.minimumSizeHint().height()
    tabs.hide()


# ---- review 2026-12-15 (01-server): the fixes ----------------------------------

def onhook_dll_unknown() -> bytes:
    """A hook DLL whose memory instruction WolfRAT does not recognise (another
    compiler / a debug build) but which is onHook all the same."""
    head = bytearray(0x200)
    head[0:2] = b"MZ"
    struct.pack_into("<I", head, 0x3C, 0x80)
    head[0x80:0x84] = b"PE\0\0"
    return bytes(head) + b"FATAL: Could not find FastMem Arena via pattern scan!\n\0" + bytes(64)


def test_an_unrecognised_hook_dll_keeps_the_exe_memory_alone(tmp_path):
    """01-server 2: the default Build put 512 MB into the exe and onHook then
    refused to start the server (public note 04, 'onHook users')."""
    path = server(tmp_path, dll=onhook_dll_unknown())
    state = P.read_state(path)
    assert state.hook_dll and not state.memory_in_dll and state.memory_locked
    choice = P.default_choice(state)
    assert choice.memory is None
    result = P.build(path, choice)
    assert not any("Mission memory" in c for c in result.changed)
    assert sp.Exe(open(result.exe_path, "rb").read()).read(sp.ARENA_VA, 4) == bytes.fromhex("0000000c")
    with pytest.raises(P.PatchError, match="hook DLL"):
        P.build(path, everything(memory=512))                       # never, even if asked
    folder = tmp_path / "proxy"                                       # a renamed real Bink beside it
    folder.mkdir()
    (folder / "binkw32_.dll").write_bytes(b"MZ" + bytes(100))
    assert P.read_state(server(folder, dll=b"MZ" + bytes(500))).memory_locked
    plain = tmp_path / "plain"                                        # the real Bink DLL alone
    plain.mkdir()
    assert not P.read_state(server(plain, dll=b"MZ" + bytes(500))).hook_dll


def test_the_page_greys_memory_under_an_unreadable_hook_dll(qapp, tmp_path):
    from wolfrat.server_patcher_panel import MEMORY_LOCKED_NOTE, ServerPatcherPanel
    panel = ServerPatcherPanel(lambda: server(tmp_path, dll=onhook_dll_unknown()))
    assert not any(b.isEnabled() for b in panel.memory_btns.values())
    assert not any(b.isChecked() for b in panel.memory_btns.values())
    assert panel.memory_note.text() == MEMORY_LOCKED_NOTE and panel.choice().memory is None
    panel.build()
    assert panel.result is not None and "Mission memory" not in ", ".join(panel.result.changed)


def tac_dll(arena=0x20000000) -> bytes:
    """Three instruction pairs, one with a real size (the TAC DLLs, 01-server 20)."""
    def pair(slot, value):
        v = struct.pack("<I", value)
        return bytes.fromhex(slot) + v + bytes.fromhex("c7442410") + v + bytes(16)
    head = bytearray(0x200)
    head[0:2] = b"MZ"
    struct.pack_into("<I", head, 0x3C, 0x80)
    head[0x80:0x84] = b"PE\0\0"
    return (bytes(head) + pair("c785e4feffff", arena) + pair("c785d0feffff", 0x015B8000)
            + pair("c785ccfeffff", 0) + b"FastMem Arena" + bytes(32))


def test_a_tac_dll_memory_can_be_changed(tmp_path):
    """01-server 20: every real TAC DLL refused 192 MB and 1 GB though the
    Patches page read it as 512 MB."""
    path = server(tmp_path, dll=tac_dll())
    state = P.read_state(path)
    assert state.memory_in_dll and state.memory == 512 and not state.memory_locked
    assert P.dll_memory(tac_dll()) == 0x20000000
    result = P.build(path, everything(memory=1024))
    new = open(result.dll_path, "rb").read()
    assert P.dll_memory(new) == 0x40000000 and sp.arena_in_dll(new) == 0x40000000
    assert new.count(struct.pack("<I", 0x015B8000)) == 2                 # the other values untouched


def test_steps_stay_when_the_server_stops_and_are_saved_beside_the_copy(qapp, tmp_path):
    """01-server 4: stopping the server (step 1) emptied the page within 5 s."""
    from wolfrat.server_patcher_panel import ServerPatcherPanel
    path = server(tmp_path)
    running = {"exe": path}
    panel = ServerPatcherPanel(lambda: running["exe"])
    panel.build()
    text = panel.result_lbl.text()
    assert "lock_framerate = 7" in text and not panel.copy_btn.isHidden()
    steps_file = tmp_path / P.STEPS_TXT
    assert steps_file.exists() and "lock_framerate = 7" in steps_file.read_text(encoding="utf-8")
    assert P.STEPS_TXT in text
    running["exe"] = ""                                               # the owner stops the server
    panel.refresh()
    assert panel.result_lbl.text() == text and panel.result is not None
    assert "Carry on with the steps" in panel.status_lbl.text()
    running["exe"] = path                                             # and starts it again
    panel.refresh()
    assert panel.result_lbl.text() == text
    panel.copy_steps()
    from PyQt6.QtWidgets import QApplication
    assert "lock_framerate = 7" in QApplication.clipboard().text()
    other = tmp_path / "other"
    other.mkdir()
    running["exe"] = server(other)                                    # a different exe: cleared
    panel.refresh()
    assert panel.result is None and panel.result_lbl.text() == "" and panel.copy_btn.isHidden()


def test_a_second_round_never_renames_over_the_first_backup(tmp_path):
    """01-server 11: round two told the owner to rename over the true original."""
    path = server(tmp_path)
    (tmp_path / P.BACKUP_EXE).write_bytes(b"the true original")
    result = P.build(path, everything())
    step = [s for s in result.steps if s.startswith("Rename jointops.exe")][0]
    assert "jointops_before_wolfrat_2.exe" in step and f"Keep {P.BACKUP_EXE}" in step
    (tmp_path / "jointops_before_wolfrat_2.exe").write_bytes(b"round two")
    assert P.free_backup_name(str(tmp_path), P.BACKUP_EXE) == "jointops_before_wolfrat_3.exe"
    assert (tmp_path / P.BACKUP_EXE).read_bytes() == b"the true original"


def test_the_copy_itself_is_never_built_over(tmp_path):
    """01-server 11: picking jointops_wolfrat.exe replaced it in place."""
    copy = tmp_path / P.OUT_EXE
    copy.write_bytes(fake_exe())
    before = copy.read_bytes()
    with pytest.raises(P.PatchError, match="rename"):
        P.build(str(copy), everything())
    assert copy.read_bytes() == before


def test_cannot_tell_ticks_are_greyed_not_skipped(qapp, tmp_path):
    """01-server 21: ticked and clickable, then left out by Build without a word."""
    from wolfrat.server_patcher_panel import CANNOT_TELL_TIP, ServerPatcherPanel
    odd = {**STOCK, 0x504C2B: "80e2ff", 0x5137C7: "aabbcc", 0x49A93B: "e8aabbccdd"}
    panel = ServerPatcherPanel(lambda: server(tmp_path, fake_exe(odd)))
    for box in (panel.kill_box, panel.spectator_box, panel.chat_box):
        assert not box.isChecked() and not box.isEnabled() and box.toolTip() == CANNOT_TELL_TIP
    assert not panel.colour_box.isEnabled()


def test_smart_resend_server_gets_no_freeze_warning(qapp, tmp_path):
    """01-server 22: the patcher warned in orange while the Patches page said
    hole-skip is not needed."""
    from wolfrat.server_patcher_panel import RESEND_NOTE, ServerPatcherPanel, _WARN
    path = server(tmp_path, fake_exe({**STOCK, 0x4C4B12: "b801000000"}))
    (tmp_path / "onhook.log").write_text("NetResend: StaleHeadGuard 1, ResendDedup 1, NackPace 0\n")
    walk = b"\xe9" + struct.pack("<i", 0x034D0000 - (sp.RESEND_WALK_VA + 5)) + b"\x90\x90\x90"
    live = lambda a, n: walk[:n] if a == sp.RESEND_WALK_VA else None   # noqa: E731
    panel = ServerPatcherPanel(lambda: path, live)
    assert panel.state.smart_resend
    assert RESEND_NOTE in panel.speed_note.text() and "can freeze" not in panel.speed_note.text()
    assert panel.speed_note.styleSheet() != _WARN


@pytest.mark.parametrize("lock, line", [("16", False), ("8", False), ("7", False),
                                        ("1", True), ("0", True), ("", True), ("seven", True)])
def test_lock_framerate_line_follows_the_patches_page(tmp_path, lock, line):
    """01-server 24: 8 and 16 are real settings; only missing / 0 / 1 run flat out."""
    state = P.read_state(server(tmp_path, cfg=f"lock_framerate = {lock}\n" if lock else ""))
    assert bool(P.cfg_lines(state, everything())) is line


def test_lock_16_is_not_a_warning_and_nothing_built_says_so(qapp, tmp_path):
    from wolfrat.server_patcher_panel import ServerPatcherPanel, _NOTE
    first = P.build(server(tmp_path), everything())
    folder = tmp_path / "srv"
    folder.mkdir()
    path = server(folder, open(first.exe_path, "rb").read(), cfg="lock_framerate = 16\ne_spawn_protection = 5\n")
    panel = ServerPatcherPanel(lambda: path)
    assert panel.fps_note.text() == "game.cfg has lock_framerate = 16 (62.5 FPS)."
    assert panel.fps_note.styleSheet() == _NOTE
    with pytest.raises(P.PatchError, match="nothing to build"):
        P.build(path, everything())
    folder = tmp_path / "cfgonly"
    folder.mkdir()
    path = server(folder, open(first.exe_path, "rb").read(), cfg="lock_framerate = 1\ne_spawn_protection = 5\n")
    result = P.build(path, everything())
    assert not result.built and result.exe_path == "" and result.steps_file == ""
    panel = ServerPatcherPanel(lambda: path)
    panel.build()
    assert "Nothing to build. To finish:" in panel.result_lbl.text()
    assert "To swap it in" not in panel.result_lbl.text()


def test_the_patches_show_their_plain_names(qapp, tmp_path):
    """Dale 2026-12-16, 'take it out': no '(not yet proven in game)' label or
    hedging tooltip on any patch; the useful descriptions stay."""
    from wolfrat import server_patcher as P
    from wolfrat.server_patcher_panel import ServerPatcherPanel
    panel = ServerPatcherPanel(lambda: server(tmp_path))
    hedges = ("not yet proven", "not yet tested", "untested", "not proven", "experimental",
              "test server first")
    assert panel.claymore_box.text().startswith(P.KEEP_WORDS["claymore"])
    assert panel.revive_box.text().startswith(P.REVIVE_WORDS)
    assert panel.fp_box.text().startswith(P.FP_WORDS)
    assert "Players need nothing." in panel.fp_box.toolTip()
    for box in (panel.claymore_box, panel.mine_box, panel.revive_box, panel.fp_box,
                panel.kill_box, panel.laa_box, panel.fps_box):
        words = (box.text() + " " + box.toolTip()).lower()
        assert not any(h in words for h in hedges), box.text()


def test_old_2gb_values_can_be_put_back_on_request(qapp, tmp_path):
    """01-server 26: public note 04 / revert_memory_2gb.py; unticked by default."""
    from wolfrat.server_patcher_panel import ServerPatcherPanel
    old = {**STOCK, **{va: "00000080" for va in sp.OLD_2GB_SITES}}
    path = server(tmp_path, fake_exe(old))
    state = P.read_state(path)
    assert state.old_2gb and not P.default_choice(state).revert_2gb
    result = P.build(path, everything())
    assert P.OLD_2GB_WORDS not in result.changed                      # only when asked
    result = P.build(path, everything(revert_2gb=True))
    exe = sp.Exe(open(result.exe_path, "rb").read())
    assert P.OLD_2GB_WORDS in result.changed
    assert all(exe.read(va, 4) == sp.OLD_2GB_OFF for va in sp.OLD_2GB_SITES)
    panel = ServerPatcherPanel(lambda: path)
    assert not panel.old_2gb_box.isHidden() and not panel.old_2gb_box.isChecked()
    assert "withdrawn" in panel.extras_note.text()
    panel.old_2gb_box.setChecked(True)
    assert panel.choice().revert_2gb
    stock = tmp_path / "stock"
    stock.mkdir()
    assert ServerPatcherPanel(lambda: server(stock)).old_2gb_box.isHidden()


def test_an_unnamed_exe_memory_is_left_alone(qapp, tmp_path):
    """01-server 35: an exe at 256 MB could not be patched at all."""
    from wolfrat.server_patcher_panel import ServerPatcherPanel
    path = server(tmp_path, fake_exe({**STOCK, sp.ARENA_VA: "00000010"}))
    state = P.read_state(path)
    assert state.memory is None and P.default_choice(state).memory is None
    result = P.build(path, P.default_choice(state))
    assert "Admin-port crash fix" in result.changed
    assert sp.Exe(open(result.exe_path, "rb").read()).read(sp.ARENA_VA, 4) == bytes.fromhex("00000010")
    panel = ServerPatcherPanel(lambda: path)
    assert "256 MB" in panel.memory_note.text() and panel.choice().memory is None
    assert not any(b.isChecked() for b in panel.memory_btns.values())


def test_a_cut_short_exe_never_crashes_the_page(qapp, tmp_path):
    """01-server 36: IndexError / ValueError reached the crash box."""
    from wolfrat.server_patcher_panel import ServerPatcherPanel
    whole = fake_exe()
    good = server(tmp_path)
    chosen = {"exe": good}
    panel = ServerPatcherPanel(lambda: chosen["exe"])
    assert panel.state is not None
    for cut in (0x300, 0x1000, 0x100000, len(whole) // 2, len(whole) - 1):
        bad = tmp_path / f"cut{cut}.exe"
        bad.write_bytes(whole[:cut])
        chosen["exe"] = str(bad)
        panel.refresh()
        assert panel.state is None and not panel.build_btn.isEnabled()
        assert "cut short" in panel.status_lbl.text() or "not a Windows exe" in panel.status_lbl.text()
        with pytest.raises(P.PatchError):
            P.build(str(bad), everything())


def test_the_tac_launcher_beside_the_exe_is_named(qapp, tmp_path):
    """01-server 37 (suspected): whether the launcher puts its own exe back on
    Host is unsettled, so the page says how to check."""
    from wolfrat.server_patcher_panel import ServerPatcherPanel
    path = server(tmp_path)
    (tmp_path / "jotacstarter.exe").write_bytes(b"MZ")
    panel = ServerPatcherPanel(lambda: path)
    assert "jotacstarter.exe" in panel.status_lbl.text()
    assert P.LAUNCHER_STEP in P.build(path, everything()).steps


def test_a_swapped_file_is_read_again_without_choosing_it(qapp, tmp_path):
    """01-server 57: the page re-read only when the path changed."""
    from wolfrat.server_patcher_panel import ServerPatcherPanel
    path = server(tmp_path)
    panel = ServerPatcherPanel(lambda: path)
    assert panel.kill_box.isEnabled()
    panel.build()
    patched = open(panel.result.exe_path, "rb").read()
    open(path, "wb").write(patched)                                   # the owner swaps it in
    os.utime(path, (1, 1))                                            # a new date for sure
    panel.refresh()
    assert not panel.kill_box.isEnabled() and panel.kill_box.text().endswith("(already in)")
    assert panel.result is not None                                   # same exe: the steps stay


def test_no_exe_greys_every_tick_and_claims_nothing(qapp):
    """01-server 58."""
    from wolfrat.server_patcher_panel import NO_EXE_NOTE, ServerPatcherPanel
    panel = ServerPatcherPanel(lambda: "")
    for box in (panel.claymore_box, panel.mine_box, panel.revive_box, panel.fp_box):
        assert not box.isEnabled()
    assert panel.admin_note.text() == NO_EXE_NOTE


def test_a_failed_write_is_said_plainly_and_leaves_no_part_file(tmp_path):
    """01-server 59: doubled backslashes, 'run as administrator' for everything,
    a .part file left behind."""
    path = server(tmp_path)
    blocker = tmp_path / P.OUT_EXE
    blocker.mkdir()                                                   # os.replace onto a folder fails
    with pytest.raises(P.PatchError) as err:
        P.build(path, everything())
    assert "\\\\" not in str(err.value) and "Could not write jointops_wolfrat.exe" in str(err.value)
    assert not (tmp_path / (P.OUT_EXE + ".part")).exists()
    with pytest.raises(P.PatchError) as err:
        P.read_state(str(tmp_path / "gone.exe"))
    assert "not there" in str(err.value) and "\\\\" not in str(err.value)


def test_a_steam_copy_is_named_as_one(qapp, tmp_path):
    """01-server 60: the same build stamp, scrambled code."""
    from wolfrat.server_patcher_panel import STEAM_NOTE, ServerPatcherPanel
    data = bytearray(fake_exe({}))
    struct.pack_into("<I", data, 0x80 + 8, sp.BUILD_STAMP_1757)
    panel = ServerPatcherPanel(lambda: server(tmp_path, bytes(data)))
    assert panel.status_lbl.text() == STEAM_NOTE and not panel.build_btn.isEnabled()
