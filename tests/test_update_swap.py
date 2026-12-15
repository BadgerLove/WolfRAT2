"""The Update button (review 2026-12-15, 17-core faults 7, 8, 18, 19, 26, 28):
update_swap.py, DownloadWorker and the version check. Everything runs on a
local test server and scratch folders: never the real site or a real exe."""

import hashlib
import http.server
import os
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time

import pytest

from wolfrat import update_swap as us

EXE = b"MZ" + bytes(range(256)) * 24_000          # a 6 MB "exe"
SHA = hashlib.sha256(EXE).hexdigest()
HTML = b"<!DOCTYPE html><html><body>hotel Wi-Fi sign-in</body></html>"


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def _send(self, body, length=None):
        self.send_response(200)
        if length is not False:
            self.send_header("Content-Length", str(len(body) if length is None else length))
        self.end_headers()
        try:
            self.wfile.write(body)
            self.wfile.flush()
        except OSError:
            pass

    def do_GET(self):
        path = self.path
        if path.startswith("/good"):
            self._send(EXE)
        elif path.startswith("/html"):
            self._send(HTML)
        elif path.startswith("/short"):
            self._send(EXE[:1_000_000], length=len(EXE))
            self.close_connection = True
            self.connection.shutdown(socket.SHUT_WR)
        elif path.startswith("/nolength"):
            self._send(EXE[:1_000_000], length=False)
            self.close_connection = True
        elif path.startswith("/slow"):
            self.send_response(200)
            self.send_header("Content-Length", str(len(EXE)))
            self.end_headers()
            try:
                for start in range(0, len(EXE), 65536):
                    self.wfile.write(EXE[start:start + 65536])
                    self.wfile.flush()
                    time.sleep(0.05)
            except OSError:
                pass
        elif path.startswith("/version-slow"):
            time.sleep(2)
            self._send(b'{"wolfrat": {"version": "2.10.44"}}')
        else:
            self.send_response(404)
            self.end_headers()


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


@pytest.fixture(scope="module")
def site():
    server = _Server(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


# ---- checks on what arrived ------------------------------------------------

def test_version_json_fields_are_read_only_when_well_formed():
    assert us.expected_from({"exe_size": 69535102, "exe_sha256": SHA.upper()}) == (69535102, SHA)
    assert us.expected_from({"exe_size": "69535102"}) == (69535102, None)
    assert us.expected_from({"exe_size": "big", "exe_sha256": "abc"}) == (None, None)
    assert us.expected_from({}) == (None, None)
    assert us.expected_from(None) == (None, None)


@pytest.mark.parametrize("kwargs,words", [
    (dict(head=b"MZ", got=1_000_000, content_length=3_000_000), "stopped early"),
    (dict(head=b"<!", got=len(HTML)), "not a program"),
    (dict(head=b"MZ", got=len(EXE), expected_size=len(EXE) + 1), "wrong size"),
    (dict(head=b"MZ", got=1_000_000), "far too small"),
    (dict(head=b"MZ", got=len(EXE), expected_sha256=SHA, sha256_hex="0" * 64), "does not match"),
])
def test_a_bad_download_is_refused_in_plain_words(kwargs, words):
    with pytest.raises(us.BadDownload, match=words) as caught:
        us.check_download(**kwargs)
    assert "Nothing was changed" in str(caught.value)


def test_a_whole_exe_passes():
    us.check_download(head=b"MZ", got=len(EXE), content_length=len(EXE),
                      expected_size=len(EXE), expected_sha256=SHA, sha256_hex=SHA)


# ---- DownloadWorker --------------------------------------------------------

def _download(qtbot, url, tmp_path, **expected):
    from wolfrat.app import DownloadWorker
    dest = str(tmp_path / us.UPDATE_FILE)
    worker = DownloadWorker(url, dest, expected.get("size"), expected.get("sha"))
    got = {}
    worker.finished.connect(lambda path: got.setdefault("finished", path))
    worker.error.connect(lambda text: got.setdefault("error", text))
    worker.progress.connect(lambda value: got.setdefault("progress", []).append(value))
    worker.start()
    qtbot.waitUntil(lambda: worker.isFinished(), timeout=20_000)
    qtbot.wait(50)
    return got, dest, worker


def test_a_good_download_checked_against_version_json(qtbot, site, tmp_path):
    got, dest, _ = _download(qtbot, site + "/good", tmp_path, size=len(EXE), sha=SHA)
    assert got.get("finished") == dest and "error" not in got
    assert open(dest, "rb").read() == EXE
    assert not os.path.exists(dest + ".part")


@pytest.mark.parametrize("path,words", [
    ("/short", "stopped early"),          # 1 MB of an announced 6 MB (proven 'finished' before)
    ("/html", "not a program"),           # a web page served as 200 (proven 'finished' before)
    ("/nolength", "far too small"),       # no length, cut short
])
def test_a_bad_download_is_never_handed_to_the_swap(qtbot, site, tmp_path, path, words):
    got, dest, _ = _download(qtbot, site + path, tmp_path)
    assert "finished" not in got and words in got["error"]
    assert not os.path.exists(dest) and not os.path.exists(dest + ".part")


def test_the_published_fingerprint_must_match(qtbot, site, tmp_path):
    got, dest, _ = _download(qtbot, site + "/good", tmp_path, sha="1" * 64)
    assert "does not match" in got["error"] and not os.path.exists(dest)


def test_no_length_shows_a_moving_bar(qtbot, site, tmp_path):
    got, _dest, _ = _download(qtbot, site + "/nolength", tmp_path)
    assert got["progress"] == [-1]


def test_cancel_stops_the_read_loop_and_leaves_nothing(qtbot, site, tmp_path):
    from wolfrat.app import DownloadWorker
    dest = str(tmp_path / us.UPDATE_FILE)
    worker = DownloadWorker(site + "/slow", dest)
    got = {}
    worker.finished.connect(lambda path: got.setdefault("finished", path))
    worker.error.connect(lambda text: got.setdefault("error", text))
    worker.start()
    qtbot.wait(300)
    worker.cancel()
    assert worker.wait(3000)                    # no QThread.terminate()
    qtbot.wait(50)
    assert got == {}
    assert not os.path.exists(dest) and not os.path.exists(dest + ".part")


def test_an_unwritable_folder_is_a_plain_message(qtbot, site, tmp_path):
    got, _dest, _ = _download(qtbot, site + "/good", tmp_path / "no such folder")
    assert "Nothing was changed" in got["error"]


# ---- the swap batch on scratch folders -------------------------------------

def _swap(tmp_path, folder, *, running=0, tries=None, new=b"NEW"):
    base = tmp_path / folder
    base.mkdir(parents=True)
    exe = base / "WolfRAT2.exe"
    holder = None
    if running:
        shutil.copyfile(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                                     "System32", "PING.EXE"), exe)
        holder = subprocess.Popen([str(exe), "-n", str(running + 1), "127.0.0.1"],
                                  stdout=subprocess.DEVNULL,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
        time.sleep(0.3)
    else:
        exe.write_bytes(b"OLD")
    old_bytes = exe.read_bytes()
    update = base / us.UPDATE_FILE
    if new is not None:
        update.write_bytes(new)
    bat = base / us.BATCH_NAME
    # Nothing is launched in a test: the start line becomes a log line.
    bat.write_text(us.build_update_batch(tries or us.SWAP_TRIES)
                   .replace('start "" "%WR_EXE%"', 'echo WOULD-START>> "%WR_LOG%"'),
                   encoding="ascii", newline="")
    env = us.update_env(os.environ, new_path=update, exe_path=exe, batch_path=bat)
    subprocess.run(us.batch_command(), env=env, creationflags=subprocess.CREATE_NO_WINDOW,
                   capture_output=True, timeout=120)
    if holder is not None:
        holder.wait(15)
    log = (base / us.LOG_NAME).read_text(encoding="ascii", errors="replace")
    old = base / "WolfRAT2.exe.old"
    return {
        "exe": exe.read_bytes(),
        "old": old.read_bytes() if old.exists() else None,
        "was": old_bytes,
        "log": log,
        "failed": us.take_failed_marker(str(base)),
        "bat_gone": not bat.exists(),
    }


windows_only = pytest.mark.skipif(os.name != "nt", reason="the swap is a Windows batch")


@windows_only
@pytest.mark.parametrize("folder", [
    "plain",
    "J\u00fcrgen",                       # u-umlaut: proven to stop the old swap
    "\u0141ukasz & Co",                  # l-stroke and an ampersand
    "Server 100% x%PATH%",               # %: proven to hang the old swap 150 s
])
def test_the_swap_works_in_any_folder_and_keeps_the_old_exe(tmp_path, folder):
    result = _swap(tmp_path, folder)
    assert result["exe"] == b"NEW"
    assert result["old"] == b"OLD"
    assert "Update complete" in result["log"] and "WOULD-START" in result["log"]
    assert result["failed"] is None and result["bat_gone"]


@windows_only
def test_the_swap_waits_for_the_old_wolfrat_to_close(tmp_path):
    result = _swap(tmp_path, "running", running=3)        # a real running exe
    assert result["exe"] == b"NEW" and result["old"] == result["was"]


@windows_only
def test_a_swap_that_gives_up_says_so_and_tells_the_next_start(tmp_path):
    result = _swap(tmp_path, "giveup", running=8, tries=2)
    assert result["exe"] == result["was"]
    assert "update NOT applied" in result["log"] and "Update complete" not in result["log"]
    assert "WOULD-START" not in result["log"]                 # the old one is still running
    assert result["failed"] == "the old version was still running and could not be replaced"


@windows_only
def test_a_failed_second_move_puts_the_old_exe_back(tmp_path):
    result = _swap(tmp_path, "putback", new=None)
    assert result["exe"] == b"OLD" and "update NOT applied" in result["log"]
    assert result["failed"] == "the new version could not be put in place"


def test_the_batch_has_no_paths_and_is_ascii():
    text = us.build_update_batch()
    text.encode("ascii")
    assert ":\\" not in text and "WolfRAT2.exe" not in text


def test_leftovers_are_cleared(tmp_path):
    (tmp_path / us.UPDATE_FILE).write_bytes(b"x")
    (tmp_path / (us.UPDATE_FILE + ".part")).write_bytes(b"x")
    us.remove_leftover(str(tmp_path))
    assert list(tmp_path.iterdir()) == []
    assert us.take_failed_marker(str(tmp_path)) is None


# ---- the version check never runs on the window's thread ---------------------

def test_check_for_updates_returns_at_once_and_answers_later(qapp, qtbot, tmp_path, site, monkeypatch):
    from PyQt6.QtWidgets import QMessageBox
    from wolfrat.app import MainWindow
    from wolfrat.runtime import DesktopRuntime
    window = MainWindow(DesktopRuntime.isolated(tmp_path))
    try:
        told = []
        monkeypatch.setattr(QMessageBox, "information",
                            staticmethod(lambda *a, **k: told.append(a[2])))
        monkeypatch.setattr(MainWindow, "_VERSION_URL", site + "/version-slow")
        started = time.monotonic()
        window._check_for_updates()
        assert time.monotonic() - started < 0.5             # the site answers after 2 s
        assert window.update_btn.text() == "Checking..." and not window.update_btn.isEnabled()
        qtbot.waitUntil(lambda: bool(told), timeout=10_000)
        assert "latest version" in told[0]
        assert window.update_btn.isEnabled()
    finally:
        window.shutdown()
        window.deleteLater()
