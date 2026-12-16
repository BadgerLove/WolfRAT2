"""Review 2026-12-15, report 15-web-admin: the faults fixed on the Web Admin side.

Servers here listen on 127.0.0.1 on a free port only; nothing reaches a game server."""
from __future__ import annotations

import json
import os
import socket
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from aiohttp import WSMsgType  # noqa: E402

import wolfrat.web_server as ws_mod  # noqa: E402
from tests.test_web_admin_tab import make_tab, saved  # noqa: E402
from tests.test_web_devices import bearer, rig, sign_in  # noqa: E402,F401
from tests.test_web_http_integration import FakeServerManager  # noqa: E402
from tests.web_ws import ws_open  # noqa: E402
from wolfrat.web_server import WolfWebServer  # noqa: E402


# ------------------------------------------------- verify round 2, new fault 1
async def test_keyless_sockets_cannot_keep_phones_out(rig, monkeypatch):  # noqa: F811
    """A stranger holding 'waiting for the key' sockets open: the oldest of his go,
    never the phone's; each socket with no key counts toward the lock-out."""
    import asyncio
    monkeypatch.setattr(ws_mod, "WS_AUTH_SECONDS", 0.3)
    service, client = rig
    key = (await sign_in(client))["key"]
    silent = [await client.ws_connect("/ws") for _ in range(ws_mod.MAX_WS_WAITING + 4)]
    assert len(service._ws_pending) <= ws_mod.MAX_WS_WAITING_PER_ADDRESS
    phone = await ws_open(client, "/ws", key)               # gets in at once
    assert (await phone.receive_json())["type"] == "state"
    await asyncio.sleep(0.6)                                  # the rest time out keyless
    assert service._lockout_remaining("127.0.0.1") > 0      # 5+ keyless sockets: locked
    again = await ws_open(client, "/ws", key)                # the right key still gets in
    assert (await again.receive_json())["type"] == "state"
    for ws in silent + [phone, again]:
        await ws.close()


# ------------------------------------------------------------------ fault 2
def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_stop_with_a_half_sent_request_neither_raises_nor_hangs():
    """A stranger holds a request half-sent: stop() used to wait 3 s, then raise
    'WolfWeb worker did not stop' (a crash box under the Enable tick)."""
    service = WolfWebServer(FakeServerManager(), host="127.0.0.1", port=_free_port())
    assert service.start().result(timeout=5).ok
    hold = socket.create_connection(("127.0.0.1", service.port))
    hold.sendall(b"POST /api/auth HTTP/1.1\r\nHost: x\r\nContent-Length: 500\r\n\r\n{\"user")
    time.sleep(0.2)
    began = time.monotonic()
    try:
        stopped = service.stop()                      # no exception
    finally:
        hold.close()
    assert time.monotonic() - began < 4.0
    deadline = time.monotonic() + 5
    while service.stopping and time.monotonic() < deadline:
        time.sleep(0.05)
    assert stopped is True or not service.stopping   # gone within the short shutdown time
    assert not service.is_running
    again = service.start().result(timeout=5)           # and it starts again at once
    assert again.ok
    service.stop()


def test_untick_while_stopping_shows_stopping_not_a_crash(qtbot, tmp_path, monkeypatch):
    tab, server = make_tab(qtbot, tmp_path, {"web_token": "t", "web_enabled": True})
    monkeypatch.setattr(server, "stop", lambda: False)        # an old worker still finishing
    tab.enable_cb.setChecked(False)                            # used to raise
    assert tab.status_label.text().startswith("Stopping")
    assert saved(tmp_path)["web_enabled"] is False             # saved first


# ------------------------------------------------------------------ fault 3
async def test_a_wrong_code_uses_the_shown_code_up(rig):  # noqa: F811
    service, client = rig
    code, _ = service.start_pairing()
    wrong = "AAAAAA" if code != "AAAAAA" else "BBBBBB"
    assert (await client.post("/api/pair", json={"code": wrong})).status == 401
    assert (await client.post("/api/pair", json={"code": code})).status == 401
    assert service.pair_code_spent() is True


def test_the_pairing_window_shows_a_new_code_after_a_wrong_try(qtbot, tmp_path, monkeypatch):
    import wolfrat.app as app_module
    monkeypatch.setattr(app_module, "_lan_ips", lambda: ["192.168.1.20", "10.0.0.5"])
    tab, server = make_tab(qtbot, tmp_path, {"web_token": "t"})
    tab.pair_btn.click()
    dialog = tab._pair_dialog
    first = dialog.code
    assert server._take_pair_code("ZZZZZZ" if first != "ZZZZZZ" else "YYYYYY", spend_on_miss=True) is False
    dialog._tick()
    assert dialog.code != first and server.pairing_code()[0] == dialog.code
    assert "used up" in dialog.status_label.text()
    # 15-web-admin 21: two network cards: the owner picks the QR's address
    assert dialog.lan_combo.count() == 2
    dialog.lan_combo.setCurrentIndex(1)
    assert "10.0.0.5" in dialog.url_label.text()
    dialog.close()


def test_an_address_too_long_for_a_qr_code_is_shown_as_text(qtbot, tmp_path):
    tab, server = make_tab(qtbot, tmp_path, {"web_token": "t"})
    long = "https://" + "a" * 200 + ".example.com"
    server.phone_address = long
    tab.pair_btn.click()                                  # used to raise ValueError
    dialog = tab._pair_dialog
    assert "too long for a QR code" in dialog.url_label.text()
    dialog.close()


# ------------------------------------------------------------------ fault 4
def test_failed_tries_are_counted_not_logged_one_by_one(monkeypatch):
    lines = []
    monkeypatch.setattr(ws_mod, "wire_log", lines.append)
    service = WolfWebServer(FakeServerManager(), host="127.0.0.1", port=0)
    lines.clear()                                    # the constructor's template-path line
    for i in range(200):
        service._log_failure("203.0.113.9", "WEB AUTH FAILED: 'x%d' from 203.0.113.9" % i, now=1000.0)
    assert len(lines) == ws_mod.FAILED_LOG_PER_MINUTE
    service._log_failure("203.0.113.9", "WEB AUTH FAILED: later", now=1061.0)
    assert any("195 more failed tries" in line for line in lines)


# ------------------------------------------------------------------ fault 6
def test_a_saved_plain_address_is_not_offered_any_more(qtbot, tmp_path):
    tab, server = make_tab(qtbot, tmp_path, {"web_token": "t", "web_allow_internet": True,
                                             "web_internet_address": "evil.example:8070"})
    assert server.internet_address is None
    tab.pair_btn.click()
    assert tab._pair_dialog.internet_url() is None
    tab._pair_dialog.close()


def test_the_learned_address_is_shown_and_can_be_cleared(qtbot, tmp_path):
    tab, server = make_tab(qtbot, tmp_path, {"web_token": "t", "web_allow_internet": True,
                                             "web_internet_address": "https://wolfrat.example.com"})
    tab._update_internet_hint()
    assert "https://wolfrat.example.com" in tab.learned_label.text()
    tab.learned_clear_btn.click()
    assert server.internet_address is None
    assert "web_internet_address" not in saved(tmp_path)


# ------------------------------------------------------------------ fault 7
def test_behind_a_proxy_a_bare_connection_from_this_pc_is_not_local(qtbot, tmp_path):
    import types
    from multidict import CIMultiDict
    tab, server = make_tab(qtbot, tmp_path, {"web_token": "t"})
    bare = types.SimpleNamespace(remote="127.0.0.1", headers=CIMultiDict({}))
    assert server._client_address(bare) == "127.0.0.1"
    tab.proxy_cb.setChecked(True)
    assert saved(tmp_path)["web_behind_proxy"] is True
    assert server._client_address(bare) == "unknown"            # not 'this network'
    vouched = types.SimpleNamespace(remote="127.0.0.1",
                                    headers=CIMultiDict({"X-Forwarded-For": "192.168.1.30"}))
    assert server._client_address(vouched) == "192.168.1.30"


# ------------------------------------------------------------------ faults 11, 12, 14
async def test_chat_refusals_name_the_limit_hit(rig):  # noqa: F811
    service, client = rig
    with pytest.raises(ValueError, match="Too many words for one chat line"):
        await service._phone_message(" ".join(["a"] * 23))
    # fault 14: since core-chat (wire_text) accents go as typed, nothing is refused for
    # them; the plain sentence stays as the fallback for any line the splitter refuses
    from wolfrat.protocol import split_chat
    assert split_chat(ws_mod.PHONE_PREFIX + "dobry wieczór")
    state = service._build_state()
    assert state["private_max"] == 110 and state["chat_words_max"] == 22


# ------------------------------------------------------------------ fault 18, 19, 21, 5
def test_tab_words_port_box_and_owner_note(qtbot, tmp_path):
    from PyQt6.QtWidgets import QLabel
    tab, server = make_tab(qtbot, tmp_path, {"web_token": "t"})
    assert "internet" not in tab.warning_label.text()
    tab.internet_cb.setChecked(True)
    assert "phones on the internet" in tab.warning_label.text()
    assert "anyone on the same Wi-Fi" in tab.internet_hint.text()
    assert tab.port_spin.keyboardTracking() is False
    texts = " ".join(label.text() for label in tab.findChildren(QLabel))
    assert "A paired phone can do everything you can" in texts
    assert "Generate" not in tab.token_display.placeholderText()
    assert "already used by another program" in tab._web_error_words(
        "Could not listen on 127.0.0.1:8070: [Errno 10048] only one usage of each socket address")
