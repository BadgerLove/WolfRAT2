"""Login help (Dale 2026-12-17): plain words for a failed admin login, and the
check of the server's admin.cfg / game.cfg.  Every server rule here has its
source in wolfrat/login_help.py's docstring (kong.c, the live exe, OpenNova)."""
import os
import socket
import struct
import threading
import time

import pytest

from wolfrat import login_help as lh
from wolfrat.admin_session import (BadCredentialError, IpRestrictedError,
                                   LoginRejectedError, RetailAdminSession)


# ---------------------------------------------------------------- the server's reading
def test_words_split_like_the_server():
    assert lh.tokenize("admin secret 7F") == ["admin", "secret", "7F"]
    assert lh.tokenize("   \tadmin,secret\t7F") == ["admin", "secret", "7F"]
    assert lh.tokenize('admin "pa ss;w//d" 7F') == ["admin", "pa ss;w//d", "7F"]
    assert lh.tokenize("admin pass;word 7F") == ["admin", "pass"]
    assert lh.tokenize("admin pass//word 7F") == ["admin", "pass"]
    assert lh.tokenize("admin pass/word 7F") == ["admin", "pass/word", "7F"]
    assert lh.tokenize("ip_restrict = 192.168.*") == ["ip_restrict", "=", "192.168.*"]
    assert lh.tokenize("") == []
    assert lh.tokenize("// a note") == []


def test_hex_rights_read_like_strtoul():
    assert lh.strtoul16("7F") == 0x7F
    assert lh.strtoul16("0x7f") == 0x7F
    assert lh.strtoul16("255") == 0x255            # not 255: rights are hex
    assert lh.strtoul16("admins") == 0xAD          # stops at the 'm'
    assert lh.strtoul16("zz") == 0
    assert lh.strtoul16("") == 0
    assert lh.strtoul16("-1") == 0xFFFFFFFF
    assert lh.strtoul16("FFFFFFFFF") == 0xFFFFFFFF  # saturates


def test_atol():
    assert lh.atol("4010") == 4010
    assert lh.atol("4010abc") == 4010
    assert lh.atol("") == 0
    assert lh.atol("=") == 0
    assert lh.atol("-5") == -5


def test_ip_restrict_matching():
    assert not lh.ip_allowed("192.168.*", "127.0.0.1")
    assert lh.ip_allowed("192.168.*", "192.168.4.9")
    assert lh.ip_allowed("192.168", "192.168.200.1")      # running out of words accepts
    assert lh.ip_allowed("127.0.0.1", "127.0.0.1")
    assert not lh.ip_allowed("127.0.0.2", "127.0.0.1")
    assert lh.ip_allowed("", "8.8.8.8")                    # an empty pattern lets all in
    assert lh.ip_allowed("*", "8.8.8.8")


# ---------------------------------------------------------------- admin.cfg
def texts(findings, problem=None):
    return [f.text for f in findings if problem is None or f.problem is problem]


def test_stock_admin_cfg_has_no_users_and_blocks_this_pc():
    stock = "// admin.cfg\r\nip_restrict = 192.168.*\r\n"
    cfg = lh.check_admin_cfg(stock, our_ip="127.0.0.1")
    found = " ".join(texts(cfg.findings))
    assert "no admin users" in found
    assert "WolfRAT connects from 127.0.0.1" in found
    assert "ip_restrict = 127.0.0.1" in found


def test_a_glued_ip_restrict_is_a_user():
    cfg = lh.check_admin_cfg("ip_restrict=192.168.*\nadmin pw 7F\n")
    assert any("not read as an address rule" in t for t in texts(cfg.findings))
    assert cfg.patterns == []


def test_ip_restrict_without_the_equals_lets_everyone_in():
    cfg = lh.check_admin_cfg("ip_restrict 127.0.0.1\nadmin pw 7F\n", our_ip="127.0.0.1")
    assert any("lets EVERY address in" in t for t in texts(cfg.findings))


def test_a_long_pattern_is_flagged():
    cfg = lh.check_admin_cfg("ip_restrict = 192.168.100.200*\nadmin pw 7F\n")
    assert any("16 characters" in t for t in texts(cfg.findings))


def test_hash_is_not_a_note():
    cfg = lh.check_admin_cfg("# my admins\nadmin pw 7F\n")
    assert any("'#' does not start a note" in t for t in texts(cfg.findings))


def test_missing_password_and_rights():
    found = texts(lh.check_admin_cfg("lonely\n").findings)
    assert any("no password and no rights" in t for t in found)
    found = texts(lh.check_admin_cfg("admin pw\n").findings)
    assert any("no rights after the password" in t for t in found)


def test_rights_without_chat():
    found = " ".join(texts(lh.check_admin_cfg("admin pw 3F\n").findings))
    assert "CHAT" in found and "7F" in found
    assert "PLAYER" not in found


def test_decimal_rights_are_explained():
    found = " ".join(texts(lh.check_admin_cfg("admin pw 127\n").findings))
    assert "read as a hex number" in found and "0x127" in found


def test_full_rights_pass():
    cfg = lh.check_admin_cfg("ip_restrict = 127.0.0.1\nadmin pw 7F\n", our_ip="127.0.0.1")
    assert texts(cfg.findings, problem=True) == []
    cfg = lh.check_admin_cfg("admin pw FFFF\n")
    assert texts(cfg.findings, problem=True) == []


def test_an_earlier_shorter_name_hides_a_later_one():
    found = texts(lh.check_admin_cfg("adm a 7F\nadmin b 7F\n").findings)
    assert any("'admin' can never log in" in t and "line 1" in t for t in found)


def test_fields_over_31_characters():
    found = " ".join(texts(lh.check_admin_cfg("admin " + "p" * 32 + " 7F\n").findings))
    assert "longer than 31" in found


def test_comment_markers_and_commas_in_a_password():
    found = texts(lh.check_admin_cfg("admin pass;word 7F\n").findings)
    assert any("';' or '//'" in t for t in found)
    found = texts(lh.check_admin_cfg("admin pass,word 7F\n").findings)
    assert any("comma" in t for t in found)


def test_the_login_is_checked_without_showing_the_password():
    cfg_text = "ip_restrict = 127.0.0.1\nAdmin S3cretPw 7F\nother x 7F\n"
    wrong = lh.check_admin_cfg(cfg_text, username="admin", password="nope")
    assert any("does not match" in t for t in texts(wrong.findings))
    case = lh.check_admin_cfg(cfg_text, username="ADMIN", password="s3cretpw")
    assert any("only in capital letters" in t for t in texts(case.findings))
    good = lh.check_admin_cfg(cfg_text, username="admin", password="S3cretPw")
    assert any("match 'Admin' on this line" in t for t in texts(good.findings))
    assert texts(good.findings, problem=True) == []
    nobody = lh.check_admin_cfg(cfg_text, username="boss", password="x")
    assert any("no admin user in this file matches the name 'boss'" in t
               for t in texts(nobody.findings))
    for result in (wrong, case, good, nobody):
        for f in result.findings:
            assert "S3cretPw" not in f.render() and "s3cretpw" not in f.render().lower()


def test_prefix_names_are_explained():
    cfg = lh.check_admin_cfg("admin pw 7F\n", username="administrator", password="pw")
    assert any("matched to 'admin'" in t for t in texts(cfg.findings))


# ---------------------------------------------------------------- game.cfg
def test_game_cfg_port():
    assert lh.check_game_cfg("remote_admin_port       = 4010\n", 4010) == (4010, [])
    value, found = lh.check_game_cfg("player_name = x\n", 4010)
    assert value is None and "no remote_admin_port line" in found[0].text
    value, found = lh.check_game_cfg("remote_admin_port = 0\n", 4010)
    assert value == 0 and "OFF" in found[0].text
    value, found = lh.check_game_cfg("REMOTE_ADMIN_PORT 4010\n", 4010)
    assert value == 0 and "needs an '='" in found[0].text
    value, found = lh.check_game_cfg("remote_admin_port=4010\n", 4010)
    assert value is None and any("spaces around" in f.text for f in found)
    value, found = lh.check_game_cfg("remote_admin_port = 4000\n", 4010)
    assert value == 4000 and "Set Port to 4000" in found[0].text
    # the last line wins, like the server's walk
    assert lh.check_game_cfg("remote_admin_port = 1\nremote_admin_port = 4010\n", 4010)[0] == 4010


# ---------------------------------------------------------------- kinds and words
def test_classify():
    assert lh.classify(IpRestrictedError("x")) == lh.IP_BLOCKED
    assert lh.classify(LoginRejectedError("x")) == lh.WRONG_LOGIN
    assert lh.classify(BadCredentialError("x")) == lh.BAD_CREDENTIAL
    assert lh.classify(ConnectionRefusedError(10061, "refused")) == lh.NO_LISTENER
    assert lh.classify(TimeoutError("t")) == lh.NO_ANSWER
    assert lh.classify(socket.gaierror(11001, "x")) == lh.NOT_FOUND
    assert lh.classify(RuntimeError("x")) == lh.OTHER
    assert lh.STOP_KINDS == {lh.IP_BLOCKED, lh.WRONG_LOGIN, lh.BAD_CREDENTIAL}


def test_rights_from_the_usage_list():
    full = "USAGE - [QUIT | GET | SET | MISSION | PLAYER | WEAPON | CMD | GOTO]"
    assert lh.rights_from_usage(full) == 0x7F
    assert lh.rights_warning(0x7F, "admin") is None
    no_chat = "USAGE - [QUIT | GET | SET | MISSION | PLAYER | WEAPON | CMD]"
    assert lh.rights_from_usage(no_chat) == 0x3F
    assert "CHAT" in lh.rights_warning(0x3F, "admin")
    # bit 0x80 is printed 'CHAT' by retail, but it is not the chat right
    assert lh.rights_from_usage("USAGE - [QUIT | GET | CHAT]") == 0x01
    assert lh.rights_from_usage("OK") is None
    assert lh.rights_from_usage("USAGE -  GET [GAMESTATE] [GAMESETTINGS]") is None


# ---------------------------------------------------------------- diagnose (no real PC lookups)
def make_server(tmp_path, admin=None, game="remote_admin_port = 4010\n"):
    folder = tmp_path / "server"
    folder.mkdir()
    (folder / "game.cfg").write_text(game)
    if admin is not None:
        (folder / "admin.cfg").write_text(admin)
    return str(folder)


def test_diagnose_port_mismatch(tmp_path):
    folder = make_server(tmp_path, admin="admin pw 7F\n", game="remote_admin_port = 4000\n")
    d = lh.diagnose(lh.NO_LISTENER, "127.0.0.1", 4010, "admin", "pw",
                    finder=lambda port, wolfrat_folder=None: [(folder, 1234, [4000])])
    text = d.text()
    assert d.status == "Nothing answers on port 4010"
    assert "takes admin connections on port 4000, not 4010" in text
    assert "Set Port to 4000" in text


def test_diagnose_server_not_running(tmp_path):
    folder = make_server(tmp_path, admin="admin pw 7F\n", game="remote_admin_port = 0\n")
    d = lh.diagnose(lh.NO_LISTENER, "127.0.0.1", 4010, "admin", "pw",
                    finder=lambda port, wolfrat_folder=None: [(folder, None, [])])
    text = d.text()
    assert "no game server (Jointops.exe) is running" in text
    assert "remote admin is OFF" in text


def test_diagnose_wrong_login_reads_admin_cfg(tmp_path):
    folder = make_server(tmp_path, admin="ip_restrict = 127.0.0.1\nadmin Right 7F\n")
    d = lh.diagnose(lh.WRONG_LOGIN, "127.0.0.1", 4010, "admin", "Wrong",
                    finder=lambda port, wolfrat_folder=None: [(folder, None, [4010])])
    assert d.status == "Wrong user name or password"
    assert "does not match the one you typed" in d.text()
    assert "Right" not in d.text()              # the password is never shown


def test_diagnose_wrong_login_after_an_edit(tmp_path):
    folder = make_server(tmp_path, admin="ip_restrict = 127.0.0.1\nadmin pw 7F\n")
    d = lh.diagnose(lh.WRONG_LOGIN, "127.0.0.1", 4010, "admin", "pw",
                    finder=lambda port, wolfrat_folder=None: [(folder, 99, [4010])],
                    started_at=lambda pid: time.time() - 3600)
    assert "changed after the game server started" in d.text()


def test_diagnose_ip_blocked(tmp_path):
    folder = make_server(tmp_path, admin="ip_restrict = 192.168.*\nadmin pw 7F\n")
    d = lh.diagnose(lh.IP_BLOCKED, "127.0.0.1", 4010, "admin", "pw",
                    finder=lambda port, wolfrat_folder=None: [(folder, 1, [4010])])
    assert d.status == "This PC is not allowed in admin.cfg"
    assert "ip_restrict = 127.0.0.1" in d.text()
    assert "WolfRAT connects from 127.0.0.1" in d.text()


def test_diagnose_another_pc_reads_no_files():
    called = []
    d = lh.diagnose(lh.WRONG_LOGIN, "203.0.113.9", 4010, "admin", "pw",
                    finder=lambda *a, **k: called.append(1) or [])
    assert called == [] and d.findings == []
    assert d.status == "Wrong user name or password"


def test_find_server_folders(tmp_path):
    live = tmp_path / "LIVESERVER"
    (live / "WolfRAT").mkdir(parents=True)
    (live / "game.cfg").write_text("remote_admin_port = 4010\n")
    exe = str(live / "Jointops.exe")
    other = tmp_path / "OTHER"
    other.mkdir()
    (other / "game.cfg").write_text("x")
    found = lh.find_server_folders(
        4010,
        listening=lambda: [("0.0.0.0", 4010, 50), ("0.0.0.0", 4011, 60)],
        processes=lambda: [(50, 1, "Jointops.exe"), (60, 1, "jotacserver.exe"),
                           (70, 1, "notepad.exe")],
        path_of=lambda pid: {50: exe, 60: str(other / "jotacserver.exe")}.get(pid),
        wolfrat_folder=str(live / "WolfRAT"))
    assert [(os.path.basename(f), pid, ports) for f, pid, ports in found] == [
        ("LIVESERVER", 50, [4010]), ("OTHER", 60, [4011])]
    # not running: the folder WolfRAT sits in still counts
    found = lh.find_server_folders(4010, listening=lambda: [], processes=lambda: [],
                                   path_of=lambda pid: None,
                                   wolfrat_folder=str(live / "WolfRAT"))
    assert [(os.path.basename(f), pid) for f, pid, _p in found] == [("LIVESERVER", None)]


# ---------------------------------------------------------------- a real socket: what the server does
MAGIC = b"\x00\x00\x0d\x0a"


def frame(payload):
    return MAGIC + struct.pack("<I", 8 + len(payload)) + payload


def fake_jo(behaviour):
    """A one-connection TCP server acting like JO's admin port."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)

    def run():
        peer, _ = server.accept()
        try:
            if behaviour == "ip_restrict":
                peer.close()                  # closesocket before the challenge
                return
            peer.sendall(frame(b"\x01" + b"A" * 31 + b"\x00"))
            peer.recv(1024)                   # the login
            if behaviour == "wrong":
                peer.close()                  # DisconnectClient
                return
            if behaviour == "silent":
                time.sleep(1.5)
                peer.close()
        finally:
            server.close()

    threading.Thread(target=run, daemon=True).start()
    return server.getsockname()[1]


@pytest.mark.parametrize("behaviour, error", [
    ("ip_restrict", IpRestrictedError),
    ("wrong", LoginRejectedError),
    ("silent", TimeoutError),
])
def test_the_session_tells_the_cases_apart(behaviour, error):
    port = fake_jo(behaviour)
    session = RetailAdminSession("127.0.0.1", port, "admin", "pw", timeout=0.5)
    try:
        with pytest.raises(error):
            session._ensure_authenticated()
    finally:
        session.close()


def test_nothing_listening_is_no_listener():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()                              # nothing listens there now
    # Windows takes ~2 s to say 'refused' on loopback (it retries the SYN);
    # the wire log shows the same 2 s.  WolfRAT itself waits 15 s.
    session = RetailAdminSession("127.0.0.1", port, "admin", "pw", timeout=8)
    try:
        with pytest.raises(OSError) as caught:
            session._ensure_authenticated()
        assert lh.classify(caught.value) == lh.NO_LISTENER
    finally:
        session.close()


def test_32_characters_can_never_work():
    with pytest.raises(BadCredentialError) as caught:
        RetailAdminSession("127.0.0.1", username="admin", password="x" * 32)
    assert "31" in str(caught.value)
    RetailAdminSession("127.0.0.1", username="admin", password="x" * 31).close()
