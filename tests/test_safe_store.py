"""safe_store: the one safe load / save for WolfRAT's settings files (review 2026-12-15, 17-core pattern 1)."""

import json
import os

import pytest

from wolfrat import safe_store as store


@pytest.fixture(autouse=True)
def fresh():
    store.reset()
    lines = []
    store.set_logger(lines.append)
    yield lines
    store.reset()


def damaged_copies(folder, name):
    return sorted(p for p in os.listdir(folder) if p.startswith(name + ".damaged-"))


def test_missing_file_gives_defaults_silently(tmp_path, fresh):
    got = store.load(tmp_path / "a.json", label="A", default={"x": 1})
    assert got.status == store.MISSING and got.data == {"x": 1}
    assert store.problems() == [] and fresh == []


def test_default_is_a_fresh_copy_each_time(tmp_path):
    default = {"list": []}
    a = store.load_data(tmp_path / "a.json", label="A", default=default)
    a["list"].append(1)
    assert default == {"list": []}


@pytest.mark.parametrize("raw", [
    b'\xef\xbb\xbf{"x": 2}',                                   # Notepad "UTF-8 with BOM"
    '{"x": 2}'.encode("utf-16"),                                # Notepad "Unicode"
    b'{"x": 2}',
])
def test_bom_and_utf16_files_read(tmp_path, raw):
    path = tmp_path / "a.json"
    path.write_bytes(raw)
    got = store.load(path, label="A")
    assert got.status == store.OK and got.data == {"x": 2}
    assert store.problems() == []


def test_ansi_file_with_accent_reads(tmp_path):
    path = tmp_path / "a.json"
    path.write_bytes('{"name": "Zének"}'.encode("cp1252"))
    assert store.load_data(path, label="A") == {"name": "Zének"}


@pytest.mark.parametrize("raw", [b"", b"   ", b'{"entries": [{"a": 1}, {"b"', b"\x00\x00\x00", b"null", b"[]", b'"text"', b"5"])
def test_damaged_or_wrong_kind_is_kept_aside_and_reported(tmp_path, raw):
    path = tmp_path / "wolfrat_bans.json"
    path.write_bytes(raw)
    got = store.load(path, label="Your ban list", default=lambda: {"entries": []})
    assert got.status == store.DAMAGED
    assert got.data == {"entries": []}
    assert not path.exists()
    kept = damaged_copies(tmp_path, "wolfrat_bans.json")
    assert len(kept) == 1 and (tmp_path / kept[0]).read_bytes() == raw
    assert "Your ban list could not be read" in got.message
    assert kept[0] in got.message and "nothing was saved over it" in got.message
    [problem] = store.problems()
    assert problem.kind == "damaged" and problem.kept_as.endswith(kept[0])


def test_older_damaged_copy_never_overwritten(tmp_path):
    path = tmp_path / "a.json"
    for raw in (b"{bad one", b"{bad two"):
        path.write_bytes(raw)
        store.load(path, label="A")
    kept = damaged_copies(tmp_path, "a.json")
    assert len(kept) == 2
    assert {(tmp_path / k).read_bytes() for k in kept} == {b"{bad one", b"{bad two"}


def test_save_waits_until_the_owner_has_seen_the_message(tmp_path):
    path = tmp_path / "a.json"
    path.write_bytes(b"{half")
    store.load(path, label="A")
    assert store.save(path, {"x": 1}, label="A") is True       # accepted, held
    assert not path.exists()                                    # nothing written yet
    store.mark_shown()
    assert json.loads(path.read_text()) == {"x": 1}


def test_check_failure_counts_as_damaged(tmp_path):
    path = tmp_path / "a.json"
    path.write_text('{"entries": 5}')

    def check(data):
        if not isinstance(data["entries"], list):
            raise ValueError("entries is not a list")
    got = store.load(path, label="A", check=check)
    assert got.status == store.DAMAGED and got.data == {}


def test_save_is_atomic_keeps_bak_and_skips_unchanged(tmp_path):
    path = tmp_path / "a.json"
    assert store.save(path, {"v": 1}, label="A")
    assert not (tmp_path / "a.json.bak").exists()
    assert store.save(path, {"v": 2}, label="A")
    assert json.loads((tmp_path / "a.json.bak").read_text()) == {"v": 1}
    assert json.loads(path.read_text()) == {"v": 2}
    stamp = os.stat(path).st_mtime_ns
    assert store.save(path, {"v": 2}, label="A")
    assert os.stat(path).st_mtime_ns == stamp                    # unchanged: not written again
    assert not (tmp_path / "a.json.tmp").exists()


def test_damaged_file_falls_back_to_the_bak(tmp_path):
    path = tmp_path / "a.json"
    store.save(path, {"bans": [1]}, label="A")
    store.save(path, {"bans": [1, 2]}, label="A")
    path.write_text('{"bans": [1, 2, ')                         # a hand edit gone wrong
    store.reset()
    got = store.load(path, label="Your ban list")
    assert got.status == store.DAMAGED and got.data == {"bans": [1]}
    assert ".bak" in got.message


def test_missing_file_with_bak_reads_the_bak(tmp_path):
    path = tmp_path / "a.json"
    (tmp_path / "a.json.bak").write_text('{"v": 7}')
    got = store.load(path, label="A")
    assert got.data == {"v": 7}
    assert store.problems()[0].kind == "restored"


def test_locked_file_is_never_saved_over(tmp_path, monkeypatch):
    path = tmp_path / "a.json"
    path.write_text('{"keep": true}')
    real_open = open

    def busy(p, *a, **k):
        if str(p) == str(path):
            raise PermissionError(13, "busy")
        return real_open(p, *a, **k)
    monkeypatch.setattr("builtins.open", busy)
    monkeypatch.setattr(store.time, "sleep", lambda s: None)
    got = store.load(path, label="Your ban list")
    monkeypatch.undo()
    assert got.status == store.UNREADABLE and got.data == {}
    assert store.save(path, {}, label="Your ban list") is False
    store.mark_shown()
    assert store.save(path, {}, label="Your ban list") is False
    assert json.loads(path.read_text()) == {"keep": True}
    assert store.problems()[0].kind == "unreadable"
    # once it can be read again, a fresh load lets saving resume
    assert store.load_data(path, label="Your ban list") == {"keep": True}
    assert store.save(path, {"keep": False}, label="Your ban list")


def test_save_never_raises(tmp_path, fresh):
    folder = tmp_path / "f"
    folder.write_text("not a folder")
    assert store.save(folder / "a.json", {"v": 1}, label="A") is False
    assert store.save(folder / "a.json", {"v": 1}, label="A") is False
    assert len([l for l in fresh if "could not be saved" in l]) == 1     # logged once
    assert store.save(tmp_path / "b.json", {"v": object()}, label="B") is False


def test_other_copy_without_merge_is_kept_aside(tmp_path):
    path = tmp_path / "a.json"
    store.save(path, {"v": 1}, label="A")
    path.write_text('{"v": "the other copy"}')
    os.utime(path, ns=(1, 1))
    assert store.save(path, {"v": 2}, label="A")
    others = [p for p in os.listdir(tmp_path) if ".other-" in p]
    assert len(others) == 1
    assert json.loads((tmp_path / others[0]).read_text()) == {"v": "the other copy"}
    assert json.loads(path.read_text()) == {"v": 2}
    assert store.problems()[-1].kind == "other-copy"


def test_other_copy_merged_and_adopted(tmp_path):
    path = tmp_path / "a.json"
    store.save(path, {"lists": {"a": [1]}, "x": 1}, label="A")
    path.write_text(json.dumps({"lists": {"a": [1], "b": [2]}, "x": 1}))      # the other copy added b
    os.utime(path, ns=(1, 1))
    adopted = []
    assert store.save(path, {"lists": {"a": [1], "c": [3]}, "x": 1}, label="A",
                      merge=store.merge3, adopt=adopted.append)
    assert json.loads(path.read_text())["lists"] == {"a": [1], "c": [3], "b": [2]}
    assert adopted and adopted[0]["lists"]["b"] == [2]


def test_merge3_lists_by_key():
    base = [{"id": 1}, {"id": 2}]
    disk = [{"id": 1}, {"id": 2}, {"id": 9}]      # other added 9
    ours = [{"id": 2}, {"id": 3}]                 # we removed 1, added 3
    out = store.merge3(base, disk, ours, list_key=lambda e: e["id"])
    assert [e["id"] for e in out] == [2, 3, 9]


def test_merge3_dict_keys():
    base = {"a": 1, "b": 1, "c": 1}
    disk = {"a": 2, "b": 1}                       # other changed a, removed c
    ours = {"a": 1, "b": 5, "c": 1, "d": 1}       # we changed b, added d
    assert store.merge3(base, disk, ours) == {"a": 2, "b": 5, "d": 1}


@pytest.mark.parametrize("data,key,default,kind,expected", [
    ({"on": "no"}, "on", True, None, True),
    ({"on": False}, "on", True, None, False),
    ({"n": "2"}, "n", 3, None, 3),
    ({"n": True}, "n", 3, None, 3),
    ({"n": 2.0}, "n", 3, None, 2),
    ({"n": 99}, "n", 3, None, 10),               # clamped by hi
    ({"f": 2}, "f", 1.5, None, 2.0),
    ({"s": None}, "s", "hi", None, "hi"),
    ({"l": "x"}, "l", [], None, []),
    ({}, "n", 3, None, 3),
    (None, "n", 3, None, 3),
    ({"mode": "odd"}, "mode", "off", None, "off"),
])
def test_pick(data, key, default, kind, expected):
    got = store.pick(data, key, default, kind, hi=10 if key == "n" else None,
                     choices=("off", "on") if key == "mode" else None, label="T")
    assert got == expected and type(got) is type(expected)


def test_pick_logs_once(fresh):
    for _ in range(3):
        store.pick({"on": "no"}, "on", True, label="Sprees")
    assert len([l for l in fresh if "'on'" in l]) == 1


def test_listener_hears_new_problems(tmp_path):
    heard = []
    store.add_listener(heard.append)
    (tmp_path / "a.json").write_text("{")
    store.load(tmp_path / "a.json", label="A")
    assert heard and heard[0].kind == "damaged"


def test_missing_file_with_two_allowed_kinds_gives_an_empty_group(tmp_path):
    """A fresh install: no wolfrat_servers.json (expect dict or the old list) -> {} not None."""
    assert store.load_data(tmp_path / "a.json", label="A", expect=(dict, list)) == {}
    assert store.load_data(tmp_path / "b.json", label="B", expect=list) == []


def test_read_again_after_being_set_aside_still_waits_for_the_message(tmp_path):
    path = tmp_path / "a.json"
    path.write_bytes(b"{half")
    store.load(path, label="A")
    store.load(path, label="A")                  # a second page reads the same file
    assert store.save(path, {"x": 1}, label="A") and not path.exists()
    store.mark_shown()
    assert json.loads(path.read_text()) == {"x": 1}


# ---- review-1215 verify (second review) ------------------------------------------------

def test_a_failed_swap_leaves_the_bak_a_file_of_its_own(tmp_path, monkeypatch):
    """N-S10: the .bak stayed a hard link of the live file; an in-place cut then
    cut both, and the next load had nothing good to fall back on."""
    path = str(tmp_path / "f.json")
    assert store.save(path, {"a": 1}, label="t") and store.save(path, {"a": 2}, label="t")
    monkeypatch.setattr(store, "SAVE_RETRIES", 2)
    handle = open(path, "rb")             # no FILE_SHARE_DELETE: os.replace onto it fails
    try:
        assert store.save(path, {"a": 3}, label="t") is False
    finally:
        handle.close()
    assert os.stat(path).st_ino != os.stat(path + ".bak").st_ino
    with open(path, "r+b") as cut:        # an in-place writer cuts the live file short
        cut.truncate(5)
    store.reset()
    assert store.load(path, label="t").data == {"a": 2}


def test_a_same_size_change_in_the_same_tick_is_seen(tmp_path):
    """N-S12: another copy's change of the same size and time stamp."""
    path = tmp_path / "f.json"
    assert store.save(path, {"v": "aaaa", "mine": 1}, label="t")
    st = os.stat(path)
    path.write_bytes(json.dumps({"v": "bbbb", "mine": 1}, indent=2).encode("utf-8"))
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert os.stat(path).st_size == st.st_size
    assert store.changed_on_disk(path)
    assert store.save(path, {"v": "aaaa", "mine": 2}, label="t")
    kept = [p for p in os.listdir(tmp_path) if p.startswith("f.json.other-")]
    assert kept and "bbbb" in (tmp_path / kept[0]).read_text(encoding="utf-8")


def test_reading_a_set_aside_file_again_keeps_the_hold(tmp_path):
    """C11: the second read found the file missing and the .bak there, dropped
    the hold and said 'was missing'."""
    path = tmp_path / "servers.json"
    (tmp_path / "servers.json.bak").write_text(json.dumps({"servers": ["a"]}), encoding="utf-8")
    path.write_bytes(b'{"servers": [')
    first = store.load(path, label="servers")
    assert first.status == store.DAMAGED and first.data == {"servers": ["a"]}
    assert store.is_held(path)
    again = store.load(path, label="servers")
    assert again.data == {"servers": ["a"]}
    assert store.is_held(path)
    assert [p.kind for p in store.problems()] == ["damaged"]
    assert store.save(path, {"servers": ["b"]}, label="servers") and not path.exists()
    store.mark_shown()
    assert json.loads(path.read_text(encoding="utf-8")) == {"servers": ["b"]}


def test_two_threads_saving_one_file_never_trip_over_each_other(tmp_path):
    """C12: one shared .tmp, state outside the lock."""
    import threading
    path = tmp_path / "f.json"
    assert store.save(path, {"n": 0}, label="t")
    failed = []

    def worker(tag):
        for i in range(150):
            if not store.save(path, {"who": tag, "i": i, "pad": tag * (i % 50)}, label="t"):
                failed.append((tag, i))

    threads = [threading.Thread(target=worker, args=(c,)) for c in "AB"]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert failed == []
    assert json.loads(path.read_text(encoding="utf-8"))["i"] == 149
    assert not [p for p in os.listdir(tmp_path) if p.startswith("f.json.other-")]