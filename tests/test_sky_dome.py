"""The sky dome colours (TAC #121, 2026-12-20): six more colours - the open sky,
the glow round the sun, the clouds - that only exist in the TAC DLL with #121.

What must hold:
* without #121 the server.wac block is EXACTLY the 2.10.49 block (an action
  name the game does not know can stop the whole script compiling);
* with #121 the block gains the six, and loses them again if #121 goes;
* every built-in scene has the six, plus the new Epstein scene;
* the Sky page and the phone say plainly when the six cannot show.
"""

import json
import struct
from pathlib import Path

import pytest

from wolfrat import sky
from wolfrat.sky_page import (DOME_MISSING, DOME_NOT_INSTALLED, DOME_PHONE_MISSING,
                              DOME_PHONE_NOT_INSTALLED, DOME_UNKNOWN, SkyPage)
from tests.test_sky import (DOME_ACTIONS, FakeSkyServer, dome_recipe, make_page,  # noqa: F401
                            run, settle)

# The 2.10.49 block as it went out (CRLF; read back as CRLF whatever git's
# line-ending setting did to the file on checkout).
BLOCK_2_10_49 = (Path(__file__).parent / "data" / "sky_block_2_10_49.txt").read_bytes() \
    .replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")


# ---- the elements and the scenes ------------------------------------------------

def test_six_full_scale_held_elements_with_their_own_slots():
    by_key = {e.key: e for e in sky.ELEMENTS}
    assert sky.DOME_KEYS == DOME_ACTIONS
    for key, label in (("skybase", "Sky (away from sun)"), ("skybright", "Sky (sun side)"),
                       ("skyhighlight", "Glow round the sun"), ("cloudbase", "Clouds"),
                       ("cloudhighlight", "Clouds near the sun"), ("cloudedge", "Cloud edges")):
        element = by_key[key]
        assert element.label == label and element.action == key and element.dome
        assert not element.half_scale and element.help
        assert key in sky.HELD_KEYS                             # 999 = the map's own
    assert {sky.LOOK_SLOTS[k] for k in sky.DOME_KEYS} == {196, 199, 202, 205, 208, 211}
    assert sky.sent_value("skybright", (174, 0, 0)) == (174, 0, 0)        # full scale
    assert sky.sent_value("cloudedge", None) == (999, 999, 999)


def test_every_builtin_scene_has_the_six_and_epstein_is_the_maps_own_sunset():
    for scene in sky.BUILTIN_SCENES:
        for key in sky.DOME_KEYS:
            rgb = scene.look.colours.get(key)
            assert rgb is not None and all(0 <= c <= 255 for c in rgb), (scene.key, key)
    keys = [s.key for s in sky.BUILTIN_SCENES]
    assert keys[:2] == ["zombie", "bloodmoon"] and keys[-1] == "epstein" and len(keys) == 28
    epstein = sky.BUILTIN_SCENES[-1]
    assert epstein.label == "Epstein" and sky.parse_chat(["epstein"], sky.BUILTIN_SCENES).scene is epstein
    # full_00 06:00 dome / sky / ground / floor / lightning + DM-EPSTEIN.WAC's own
    # fogcolor/skyfogcolor 90,30,10 (drawn 180,60,20), sun 20,10,15, ceiling 20,5,5
    assert epstein.look.colours == {
        "fog": (180, 60, 20), "horizon": (180, 60, 20), "sun": (20, 10, 15),
        "sky": (65, 75, 107), "ground": (37, 35, 33), "ceiling": (20, 5, 5),
        "floor": (25, 25, 25), "lightning": (85, 85, 90), "skybase": (8, 11, 27),
        "skybright": (174, 0, 0), "skyhighlight": (205, 110, 0), "cloudbase": (43, 29, 30),
        "cloudhighlight": (6, 7, 3), "cloudedge": (151, 174, 83)}
    # spot checks against tmp/sky-dome/scenes.md
    by_key = {s.key: s.look.colours for s in sky.BUILTIN_SCENES}
    assert by_key["mars"]["skyhighlight"] == (160, 190, 230)              # blue round the sun
    assert by_key["synthwave"]["cloudedge"] == (60, 220, 255)
    assert by_key["ghosttown"]["cloudbase"] == (150, 150, 135)
    # the scenes kept everything they had before
    assert by_key["zombie"]["sky"] == (40, 220, 60) and by_key["zombie"]["ceiling"] == (100, 30, 130)
    assert "ceiling" not in by_key["arctic"]


def test_a_saved_scene_from_before_keeps_loading_and_leaves_the_dome_to_the_map():
    old = {"label": "Swamp Gas", "colours": {"fog": "#00ff00", "lightning": "#ff00ff"}, "fade": 4}
    look = sky.Look.from_json(old)
    assert look.colours == {"fog": (0, 255, 0), "lightning": (255, 0, 255)} and look.fade == 4
    writes = dict(sky.look_command(look).writes)
    for key in sky.DOME_KEYS:
        first = sky.LOOK_SLOTS[key]
        assert [writes[n] for n in range(first, first + 3)] == [999, 999, 999]
    # and a new one round-trips the six
    new = sky.Look.from_json({"colours": {"skybright": "#ae0000", "cloudedge": "#97ae53"}})
    assert new.colours == {"skybright": (174, 0, 0), "cloudedge": (151, 174, 83)}
    assert sky.Look.from_json(new.to_json()) == new


def test_a_look_writes_the_dome_at_full_scale():
    epstein = sky.BUILTIN_SCENES[-1].look
    writes = dict(sky.look_command(epstein).writes)
    assert [writes[n] for n in (199, 200, 201)] == [174, 0, 0]
    assert [writes[n] for n in (202, 203, 204)] == [205, 110, 0]
    assert [writes[n] for n in (220, 221, 222)] == [90, 30, 10]           # fog: half scale
    assert [writes[n] for n in (223, 224, 225)] == [90, 30, 10]           # horizon too
    assert [writes[n] for n in (226, 227, 228)] == [20, 10, 15]           # sun: full scale


# ---- server.wac ------------------------------------------------------------------

def test_without_121_the_block_is_exactly_the_2_10_49_block():
    assert sky.block_text().encode("ascii") == BLOCK_2_10_49
    assert sky.block_text(dome=False).encode("ascii") == BLOCK_2_10_49
    for action in DOME_ACTIONS:
        assert action + "(" not in sky.block_text()


def test_with_121_the_block_runs_the_six_in_the_look_and_in_all_off():
    text = sky.block_text(dome=True)
    raw = text.encode("ascii")
    assert raw.count(b"\n") == raw.count(b"\r\n")
    from tests.test_sky import parse_block
    program = parse_block(sky.block_lines(dome=True))
    look = [name for name, _ in program[sky.CMD_LOOK]]
    assert look[-7:-1] == list(DOME_ACTIONS) and look[-1] == "set"
    assert ("skybright", ["G199", "G200", "G201"]) in program[sky.CMD_LOOK]
    off = [name for name, _ in program[sky.CMD_ALL_OFF]]
    assert all(action in off for action in DOME_ACTIONS)
    assert ("cloudedge", ["999", "999", "999"]) in program[sky.CMD_ALL_OFF]
    # one colour (101-109) and the ping are the same as without #121
    base = parse_block(sky.block_lines())
    for code in (101, 104, 107, 109, sky.CMD_PING):
        assert program[code] == base[code]
    # neither block is inside the other: block_current tells them apart
    assert sky.block_text() not in text and text not in sky.block_text()


def test_install_both_ways_and_block_current_follows_the_dll(tmp_path):
    wac = tmp_path / "server.wac"
    wac.write_bytes(b"// mine\r\nif eq(G250, 1) then\r\nflash\r\nendif\r\n")
    assert sky.install_block(tmp_path) == "installed"
    base_bytes = wac.read_bytes()
    assert sky.block_current(tmp_path) and not sky.block_current(tmp_path, dome=True)
    assert not sky.block_has_dome(tmp_path)
    assert not sky.dome_lines_unsafe(tmp_path, dome=False)

    # the DLL gets #121 later: Update adds the six
    assert sky.install_block(tmp_path, dome=True) == "updated"
    assert sky.block_has_dome(tmp_path)
    assert sky.block_current(tmp_path, dome=True) and not sky.block_current(tmp_path)
    assert sky.dome_lines_unsafe(tmp_path, dome=False) and not sky.dome_lines_unsafe(tmp_path, True)
    assert sky.install_block(tmp_path, dome=True) == "already"
    data = wac.read_bytes()
    assert data.startswith(b"// mine\r\nif eq(G250, 1) then\r\nflash\r\nendif\r\n")
    assert data.count(sky.BEGIN.encode()) == 1 and data.count(b"\n") == data.count(b"\r\n")

    # #121 goes again: back to the block without them, byte for byte
    assert sky.install_block(tmp_path, dome=False) == "updated"
    assert wac.read_bytes() == base_bytes and not sky.block_has_dome(tmp_path)
    # remove takes either one out
    sky.install_block(tmp_path, dome=True)
    assert sky.install_block(tmp_path, remove=True) == "removed"
    assert wac.read_bytes() == b"// mine\r\nif eq(G250, 1) then\r\nflash\r\nendif\r\n"


def test_the_2_10_49_block_on_disk_is_current_for_a_server_without_121(tmp_path):
    (tmp_path / "server.wac").write_bytes(b"// mine\r\n\r\n" + BLOCK_2_10_49)
    assert sky.block_current(tmp_path) and not sky.block_has_dome(tmp_path)
    assert sky.install_block(tmp_path) == "already"


# ---- telling #121 from server memory ------------------------------------------------

class ByteMemory:
    """Byte-addressed sparse server memory; a read of any byte not set fails
    the way ReadProcessMemory does."""

    def __init__(self):
        self.bytes = {}
        self.reads = 0
        self.writes = 0

    def put(self, address, data):
        for i, b in enumerate(data):
            self.bytes[address + i] = b

    def put_u32(self, address, value):
        self.put(address, struct.pack("<I", value))

    def read(self, address, size):
        self.reads += 1
        try:
            return bytes(self.bytes[address + i] for i in range(size))
        except KeyError:
            raise OSError("unmapped") from None

    def write(self, address, data):         # the recipe must never call this
        self.writes += 1
        raise AssertionError("detection wrote to server memory")


STOCK_TABLE = 0x0082D290
STOCK_COUNT = 0x0082EEEC
COPY_TABLE = 0x7F310000                     # where #121 keeps its copy (any address)
NAMES = ("skybase", "skybright", "skyhighlight", "cloudbase", "cloudhighlight", "cloudedge")


def stock_server():
    """b9971c82 as it runs without #121 (stock, or an older TAC DLL)."""
    m = ByteMemory()
    m.put_u32(0x004F525D, STOCK_TABLE + 1)
    m.put_u32(0x004F5256, STOCK_COUNT)
    m.put_u32(STOCK_COUNT, 165)
    m.put(STOCK_TABLE + 1 + 44 * 164, b"crash\0")
    return m


def server_121(count_at=0x7F320000):
    """The same exe with #121: copied table (165 + the six), count 171."""
    m = stock_server()                       # the original table is left as it was
    m.put_u32(0x004F525D, COPY_TABLE + 1)
    m.put_u32(0x004F5256, count_at)
    m.put_u32(count_at, 171)
    for i, name in enumerate(NAMES):
        m.put(COPY_TABLE + 1 + 44 * (165 + i), name.encode() + b"\0" + b"\xCC" * 8)
    return m


def test_the_recipe_is_in():
    assert sky.PENDING_RECIPE is False and sky.SKY_DOME_RECIPE is sky.sky_dome_recipe
    assert sky.DOME_TABLE_NAME_IMM == 0x004F525D and sky.DOME_TABLE_NAME_STOCK == 0x0082D291
    assert sky.DOME_COUNT_PTR_IMM == 0x004F5256 and sky.DOME_ACTION_COUNT == 171


def test_stock_server_is_no_and_121_is_yes():
    stock = stock_server()
    assert sky.server_has_sky_dome(stock) is False
    assert stock.writes == 0
    with_121 = server_121()
    assert sky.server_has_sky_dome(with_121) is True
    assert with_121.writes == 0


def test_121_with_the_count_left_in_place_is_yes():
    """The recipe follows the pointer: the count may stay at 0x82EEEC."""
    m = server_121(count_at=STOCK_COUNT)
    assert sky.server_has_sky_dome(m) is True


def test_table_still_stock_is_no_even_with_everything_else():
    m = server_121()
    m.put_u32(0x004F525D, 0x0082D291)
    for i, name in enumerate(NAMES):           # even if the stock table had the names
        m.put(0x0082D291 + 44 * (165 + i), name.encode() + b"\0")
    assert sky.server_has_sky_dome(m) is False


@pytest.mark.parametrize("count", [165, 170, 172, 0, 0xFFFFFFFF])
def test_count_not_171_is_no(count):
    m = server_121()
    m.put_u32(0x7F320000, count)
    assert sky.server_has_sky_dome(m) is False


@pytest.mark.parametrize("index, wrong", [
    (165, b"skybasf\0"), (165, b"skybase2"), (165, b"\0\0\0\0\0\0\0\0"), (165, b"Skybase\0"),
    (170, b"cloudedgf\0"), (170, b"cloudedges"), (170, b"skybase\0\0\0"),
])
def test_wrong_name_at_165_or_170_is_no(index, wrong):
    m = server_121()
    m.put(COPY_TABLE + 1 + 44 * index, wrong)
    assert sky.server_has_sky_dome(m) is False


def test_names_in_the_wrong_slots_is_no():
    m = server_121()
    m.put(COPY_TABLE + 1 + 44 * 165, b"cloudedge\0")
    m.put(COPY_TABLE + 1 + 44 * 170, b"skybase\0\0\0")
    assert sky.server_has_sky_dome(m) is False


@pytest.mark.parametrize("gone", [
    (0x004F525D, 4),                         # the table operand
    (0x004F5256, 4),                         # the count operand
    (0x7F320000, 4),                         # the count itself
    (COPY_TABLE + 1 + 44 * 165, 8),          # the skybase name
    (COPY_TABLE + 1 + 44 * 170, 10),         # the cloudedge name
])
def test_any_read_error_is_no(gone):
    m = server_121()
    address, size = gone
    del m.bytes[address + size - 1]          # one byte unmapped is enough
    assert sky.server_has_sky_dome(m) is False


def test_a_reader_that_raises_anything_or_returns_short_is_no():
    class Raises:
        def read(self, address, size):
            raise RuntimeError("closed")

    class Short(ByteMemory):
        def read(self, address, size):
            return super().read(address, size)[:-1]

    assert sky.server_has_sky_dome(Raises()) is False
    short = Short()
    short.bytes = server_121().bytes
    assert sky.server_has_sky_dome(short) is False
    assert sky.server_has_sky_dome(None) is False


def test_fake_server_without_the_recipe_fixture_is_no():
    """The real recipe on the sky fake (nothing at the code addresses): no."""
    assert sky.server_has_sky_dome(FakeSkyServer(dome=True)) is False


def test_detection_uses_the_recipe_and_a_read_error_is_no(monkeypatch):
    monkeypatch.setattr(sky, "SKY_DOME_RECIPE", lambda memory: memory.read(0x1234, 1) == b"\x01")
    server = FakeSkyServer()
    assert sky.server_has_sky_dome(server) is False                     # unmapped: no
    server.cells[0x1234] = b"\x01"
    assert sky.server_has_sky_dome(server) is True
    server.cells[0x1234] = b"\x00"
    assert sky.server_has_sky_dome(server) is False


# ---- on the fake server ---------------------------------------------------------------

def test_the_dome_lines_on_a_dll_without_121_stop_the_whole_script():
    """What the fake models (and why the block waits for #121): nothing runs."""
    server = FakeSkyServer(block=sky.block_lines(dome=True), dome=False)
    sender, keeper = sky.Sender(), sky.SkyKeeper(clock=lambda: 0.0)
    sender.push(sky.Command(sky.CMD_PING), replace_looks=False)
    run(server, sender, keeper)
    assert server.g(sky.COMMAND_SLOT) == sky.CMD_PING                   # never answered


def test_a_scene_paints_the_dome_on_a_121_server_and_off_gives_it_back():
    server = FakeSkyServer(block=sky.block_lines(dome=True), dome=True)
    sender, keeper = sky.Sender(), sky.SkyKeeper(clock=lambda: 0.0)
    keeper.tick(map_name="DM-EPSTEIN", players=1, settled=True, map_scene=None)
    epstein = sky.BUILTIN_SCENES[-1]
    sender.push(keeper.show(epstein, "page").command)
    run(server, sender, keeper)
    assert server.held["skybright"] == (174, 0, 0) and server.held["cloudedge"] == (151, 174, 83)
    assert server.held["sun"] == (20, 10, 15)
    sender.push(keeper.off().command)
    run(server, sender, keeper)
    assert all(server.held[a] is None for a in DOME_ACTIONS)


def test_a_scene_on_a_server_without_121_still_does_the_rest():
    server = FakeSkyServer()                                            # 2.10.49 block
    sender, keeper = sky.Sender(), sky.SkyKeeper(clock=lambda: 0.0)
    keeper.tick(map_name="M", players=1, settled=True, map_scene=None)
    sender.push(keeper.show(sky.BUILTIN_SCENES[-1], "page").command)
    run(server, sender, keeper)
    assert server.held["sun"] == (20, 10, 15) and "skybright" not in server.held


# ---- the Sky page -------------------------------------------------------------------

def dome_rows_enabled(page):
    return {key: (page._use[key].isEnabled(), page._swatch[key].isEnabled(),
                  page._hex[key].isEnabled()) for key in sky.DOME_KEYS}


def test_page_without_121_greys_the_six_out_and_says_why(qtbot, tmp_path):
    page, server, _, _, now = make_page(qtbot, tmp_path)
    settle(page, server, now)
    assert page._script == "yes" and "ready" in page.server_lbl.text()
    assert all(v == (False, False, False) for v in dome_rows_enabled(page).values())
    assert DOME_MISSING in page.dome_lbl.text()
    assert "needs the TAC DLL with sky colours (#121) on the server and players' PCs" in DOME_MISSING
    assert page._use["skybright"].toolTip() == DOME_MISSING
    assert page._use["sun"].isEnabled()                                 # the rest as before
    assert page.phone_state()["dome_problem"] == DOME_PHONE_MISSING
    assert page.install_btn.isHidden()                                  # 2.10.49 block = current
    # a scene still goes out (the rest of it)
    page._scene_clicked("epstein")
    settle(page, server, now)
    assert server.held["sun"] == (20, 10, 15)


def test_page_with_no_server_keeps_the_six_editable(qtbot, tmp_path):
    page = SkyPage(tmp_path / "wolfrat_sky.json")
    qtbot.addWidget(page)
    page._timer.stop()
    assert page.dome_lbl.text() == DOME_UNKNOWN
    assert all(v == (True, True, True) for v in dome_rows_enabled(page).values())
    assert page.dome_problem() is None


def test_page_on_a_121_server_offers_update_then_the_dome_goes_out(qtbot, tmp_path, dome_recipe):
    server = FakeSkyServer(dome=True)
    page, server, said, logged, now = make_page(qtbot, tmp_path, server=server)
    folder = tmp_path / "server"
    assert not page.install_btn.isHidden() and page.install_btn.text().startswith("Update")
    assert "#121" in page.server_lbl.text() and "Press Update" in page.server_lbl.text()
    assert DOME_NOT_INSTALLED in page.dome_lbl.text()
    assert page.phone_state()["dome_problem"] == DOME_PHONE_NOT_INSTALLED
    assert all(v == (False, False, False) for v in dome_rows_enabled(page).values())

    page._install()
    assert sky.block_has_dome(folder) and sky.block_current(folder, dome=True)
    assert any("with the sky dome lines (#121)" in line for line in logged)
    server.load_wac(folder)                                             # the next map load
    page.server_tick(server, True, "DM-EPSTEIN", 1, True)
    assert page.install_btn.isHidden() and page.dome_ready()
    assert page.phone_state()["dome_problem"] is None
    assert all(v == (True, True, True) for v in dome_rows_enabled(page).values())
    settle(page, server, now)
    page._scene_clicked("epstein")
    settle(page, server, now)
    assert server.held["skybright"] == (174, 0, 0) and server.held["cloudbase"] == (43, 29, 30)


def test_page_takes_the_dome_lines_out_when_the_server_loses_121(qtbot, tmp_path, dome_recipe):
    server = FakeSkyServer(dome=True)
    page, server, _said, logged, now = make_page(qtbot, tmp_path, server=server)
    folder = tmp_path / "server"
    page._install()
    assert sky.block_has_dome(folder)
    server.dome = False                                 # a TAC update without #121
    page.server_tick(server, True, "Map One", 1, True)
    assert sky.block_has_dome(folder)                   # one poll is not enough
    assert "may not load" in page.server_lbl.text()
    page.server_tick(server, True, "Map One", 1, True)
    assert not sky.block_has_dome(folder) and sky.block_current(folder)
    assert (folder / "server.wac").read_bytes().endswith(BLOCK_2_10_49)
    assert any("took the sky dome lines out of server.wac" in line for line in logged)
    assert list(folder.glob("server.wac.bak-wolfrat-sky-*")), "a copy was kept first"
    assert page.install_btn.isHidden() and DOME_MISSING in page.dome_lbl.text()


def test_one_bad_read_does_not_take_the_lines_out(qtbot, tmp_path, dome_recipe):
    server = FakeSkyServer(dome=True)
    page, server, _said, _logged, _now = make_page(qtbot, tmp_path, server=server)
    folder = tmp_path / "server"
    page._install()
    server.dome = False
    page.server_tick(server, True, "Map One", 1, True)
    server.dome = True
    page.server_tick(server, True, "Map One", 1, True)
    server.dome = False
    page.server_tick(server, True, "Map One", 1, True)
    assert sky.block_has_dome(folder)                   # never two in a row


def test_a_scene_saved_with_the_six_survives_a_restart(qtbot, tmp_path):
    page, *_ = make_page(qtbot, tmp_path)
    for key in sky.ELEMENT_KEYS:
        page._use[key].setChecked(False)
    page.set_colour("skybright", (174, 0, 0))
    page.set_colour("fog", (255, 198, 138))
    page.name_edit.setText("Red Dawn")
    page._save_scene()
    saved = json.loads((tmp_path / "wolfrat_sky.json").read_text(encoding="utf-8"))
    assert saved["own"]["reddawn"]["colours"]["skybright"] == "#ae0000"
    again = SkyPage(tmp_path / "wolfrat_sky.json")
    qtbot.addWidget(again)
    again._timer.stop()
    assert again.scene("reddawn").look.colours == {"skybright": (174, 0, 0),
                                                   "fog": (255, 198, 138)}


def test_dome_wording_is_plain_and_phone_lines_are_short():
    for text in (DOME_PHONE_MISSING, DOME_PHONE_NOT_INSTALLED):
        assert len(text) <= 120 and "#121" in text
    assert "players' PCs" in DOME_MISSING
