"""Rescan maps (Dale, 2026-12-06): WolfRAT's side of the helper, against a fake
server that behaves as the helper does.  The helper's own logic is tested in C
(Jointops_64Hz/maprescan/payload/test_core.c) and on the rig."""

import ctypes
import struct

import pytest

from wolfrat import map_rescan as mr

BASE, SHARED, HOOK, PATH_BASE = 0x6A000000, 0x6A004000, 0x6A001230, 0x10000000


class FakeServer:
    """One object stands for the process handle and the code-writing handle."""

    def __init__(self, ready=1, answer=mr.OK, added=("NEW-One.bms",), removed=(), site_target=mr.ADMIN_PUMP,
                 loaded=False, takes=True, finishes=True):
        self.block = mr._Shared(mr.MAGIC, mr.VERSION, mr.SHARED_SIZE, ready, HOOK)
        self.block.failed_guard = 0 if ready else 3
        self.answer, self.added, self.removed = answer, added, removed
        self.site = mr.call_bytes(mr.SITE, site_target)
        self.mods = {"jointops.exe": 0x400000, "kernel32.dll": 0x76000000}
        if loaded:
            self.mods[self.name()] = BASE
        self.takes, self.finishes = takes, finishes
        self.loads, self.site_writes, self.closed = [], [], 0

    @staticmethod
    def name():
        return mr.materialize_dll.__globals__["LOADED_PREFIX"] + "test.dll"

    # ---- lag_comp.ServerProcess
    def modules(self):
        return dict(self.mods)

    def load_library(self, path):
        self.loads.append(path)
        return BASE

    def _remote_export(self, base, name):
        assert name == mr.EXPORT_NAME
        return SHARED if base == BASE else None

    def read(self, address, size):
        if address == mr.SITE:
            return self.site[:size]
        raw = bytes(self.block)
        assert SHARED <= address and address + size <= SHARED + len(raw), hex(address)
        return raw[address - SHARED:address - SHARED + size]

    def write(self, address, data):
        assert address == SHARED + mr.REQUEST_OFFSET and len(data) == 4
        value = struct.unpack("<I", data)[0]
        self.block.request = value
        hooked = mr.call_target(self.site, mr.SITE) == HOOK
        if value == 1 and hooked and self.takes:
            # the game's next frame
            self.block.request = 2
            if self.finishes:
                self.block.result = self.answer
                self.block.old_count, self.block.new_count = 270, 270 + len(self.added) - len(self.removed)
                self.block.added, self.block.removed = len(self.added), len(self.removed)
                for i, n in enumerate(self.added[:mr.NAMES]):
                    self.block.added_names[i].value = n.encode()
                for i, n in enumerate(self.removed[:mr.NAMES]):
                    self.block.removed_names[i].value = n.encode()
                self.block.scan_micros = 77400
                self.block.request = 3

    def close(self):
        self.closed += 1

    # ---- weather.ProcessMemory
    def write_code(self, writes, restore=None):
        for address, data in writes:
            assert address == mr.SITE and len(data) == 5
            self.site = bytes(data)
            self.site_writes.append(mr.call_target(data, mr.SITE))


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.setattr(mr, "_bundled_bytes", b"not a real dll")
    folder = tmp_path / "server"
    folder.mkdir()

    def go(server, files=("AS-Old.bms",), known=("AS-Old.bms",), **kw):
        for n in files:
            (folder / n).write_bytes(b"x")
        monkeypatch.setattr(FakeServer, "name", staticmethod(lambda: mr.materialize_dll(str(tmp_path))[1]))
        if server.mods.get(mr.LOADED_PREFIX + "test.dll"):
            server.mods = {**{k: v for k, v in server.mods.items() if not k.startswith(mr.LOADED_PREFIX)},
                           server.name(): BASE}
        clock = Clock()
        return mr.rescan(4242, str(tmp_path), known, open_process=lambda pid: server,
                         open_memory=lambda pid: server, folder_of=lambda pid: str(folder),
                         clock=clock, sleep=clock.sleep, **kw)
    return go


def test_a_new_map_is_found_and_the_servers_call_is_put_back(run):
    server = FakeServer(added=("NEW-One.bms", "NEW-Two.npj"))
    result = run(server, files=("AS-Old.bms", "NEW-One.bms", "NEW-Two.npj"))
    assert (result.added, result.added_total, result.new_count) == (["NEW-One.bms", "NEW-Two.npj"], 2, 272)
    assert result.scan_ms == pytest.approx(77.4)
    assert server.site_writes == [HOOK, mr.ADMIN_PUMP]              # pointed at the helper, then stock again
    assert mr.call_target(server.site, mr.SITE) == mr.ADMIN_PUMP
    assert len(server.loads) == 1 and server.closed >= 1
    assert "2 new: NEW-One.bms, NEW-Two.npj" in result.line()


def test_a_helper_already_in_the_server_is_not_loaded_twice(run):
    server = FakeServer(loaded=True)
    run(server)
    assert server.loads == []


def test_nothing_new_says_so(run):
    assert "no new maps found" in run(FakeServer(added=())).line()


def test_a_new_file_with_a_name_over_31_characters_stops_it_before_anything_is_touched(run):
    server = FakeServer()
    long_name = "AS-SurgaMountainOverwatchTAC.npj"
    assert len(long_name) == 32
    with pytest.raises(mr.MapRescanError, match="over 31 characters"):
        run(server, files=("AS-Old.bms", long_name))
    assert server.loads == [] and server.site_writes == []


def test_a_long_name_the_server_already_lists_does_not_block_but_is_warned_about(run):
    long_name = "AS-SurgaMountainOverwatchTAC.npj"
    result = run(FakeServer(), files=("AS-Old.bms", long_name), known=("AS-Old.bms", long_name.upper()))
    assert result.too_long == [long_name] and "DO NOT ADD " + long_name in result.line()


def test_31_characters_is_fine():
    assert mr.too_long(["A" * 27 + ".bms", "B" * 28 + ".bms"]) == ["B" * 28 + ".bms"]


def test_an_exe_the_helper_does_not_know_changes_nothing(run):
    server = FakeServer(ready=0)
    with pytest.raises(mr.MapRescanError, match="not one WolfRAT can rescan"):
        run(server)
    assert server.site_writes == []


def test_a_call_site_changed_by_something_else_is_left_alone(run):
    server = FakeServer(site_target=0x12345678)
    with pytest.raises(mr.MapRescanError, match="Another tool"):
        run(server)
    assert server.site_writes == []


def test_a_server_that_never_takes_it_gets_its_call_back_and_the_request_withdrawn(run):
    server = FakeServer(takes=False)
    with pytest.raises(mr.MapRescanError, match="did not take the rescan"):
        run(server, timeout=1.0)
    assert server.site_writes == [HOOK, mr.ADMIN_PUMP] and server.block.request == 0


def test_a_rescan_that_starts_and_never_finishes_still_puts_the_call_back(run):
    server = FakeServer(finishes=False)
    with pytest.raises(mr.MapRescanError, match="did not finish"):
        run(server, timeout=1.0)
    assert server.site_writes == [HOOK, mr.ADMIN_PUMP]


@pytest.mark.parametrize("code,words", [(mr.PLAYING_GONE, "map being played"), (mr.SCAN_FAILED, "found nothing"),
                                         (mr.BAD_ROTATION, "rotation"), (mr.NO_CATALOGUE, "no map list")])
def test_the_helpers_refusals_are_told_in_words(run, code, words):
    with pytest.raises(mr.MapRescanError, match=words):
        run(FakeServer(answer=code))


def test_removed_files_and_rotation_entries_are_reported(run):
    server = FakeServer(added=(), removed=("TD-Gone.bms",))
    result = run(server)
    assert result.removed == ["TD-Gone.bms"] and "1 no longer there: TD-Gone.bms" in result.line()


def test_the_block_layout_is_the_helpers():
    assert (mr.SHARED_SIZE, mr.REQUEST_OFFSET, mr._Shared.added_names.offset) == (2128, 20, 80)


def test_the_bundled_helper_is_a_32_bit_dll_that_exports_the_block():
    path = mr.bundled_dll_path()
    assert path, "wolfrat_maprescan.dll is not beside the module"
    from wolfrat import lag_comp
    image = open(path, "rb").read()
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    assert struct.unpack_from("<H", image, pe + 4)[0] == 0x14C
    assert lag_comp.export_rva(image, mr.EXPORT_NAME)


def test_a_refused_helper_copy_says_so_in_plain_words(tmp_path, monkeypatch):
    """Review 2026-12-15, Server 1: an antivirus that blocks the helper file
    gave a raw PermissionError."""
    monkeypatch.setattr(mr, "_bundled_bytes", b"not a real dll")

    def refuse(src, dst):
        raise PermissionError(13, "Access is denied", dst)
    monkeypatch.setattr(mr.os, "replace", refuse)
    with pytest.raises(mr.MapRescanError, match="antivirus") as caught:
        mr.materialize_dll(str(tmp_path))
    assert "Access is denied" in str(caught.value)
    assert str(caught.value).startswith("Not rescanned:")
