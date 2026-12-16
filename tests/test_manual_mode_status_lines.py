"""06-settings M5 / M7: status lines that say 'on' add '(held: Manual mode)'
while quiet; 'localhost' and '127.0.0.1' are one server for the answers."""

import json

from tests.test_auto_balance import Rig as BalanceRig
from tests.test_bans_tab import Rig as BansRig
from tests.test_bugfix_inventory_2026_09_21 import FakeServer, FakeStats
from wolfrat import auto_balance as ab
from wolfrat import manual_mode
from wolfrat.app import MessagesTab
from wolfrat.manual_mode import FULL, MANUAL, ManualMode
from wolfrat.runtime import DesktopRuntime

import pytest


@pytest.fixture(autouse=True)
def clean_state():
    manual_mode.state.reset()
    yield
    manual_mode.state.reset()


def go_manual():
    manual_mode.state.begin_connect("77.68.4.198", 4000)
    manual_mode.state.resolve(False)
    manual_mode.state.choose(MANUAL)


def test_auto_balance_line_says_held(tmp_path):
    rig = BalanceRig(tmp_path)
    rig.choose(ab.MODE_WOLFRAT)
    assert rig.panel.status_text().startswith("Watching")
    go_manual()
    assert rig.panel.status_text().startswith("Held: Manual mode")
    manual_mode.state.choose(FULL)
    assert rig.panel.status_text().startswith("Watching")


def test_idle_kick_line_says_held(tmp_path):
    rig = BansRig(tmp_path)
    rig.tab.idle_cb.setChecked(True)
    assert rig.tab.idle_status.text().startswith("On - warning")
    assert "Manual mode" not in rig.tab.idle_status.text()
    go_manual()
    rig.tab.refresh_idle_status()
    assert "(held: Manual mode" in rig.tab.idle_status.text()
    rig.tab.idle_cb.setChecked(False)
    assert rig.tab.idle_status.text().startswith("Off.")


def test_timed_messages_line_says_held(qtbot, tmp_path):
    tab = MessagesTab(FakeServer(), FakeStats(0), DesktopRuntime.isolated(tmp_path))
    qtbot.addWidget(tab)
    tab.refresh_recur_status()                      # stopped: left alone
    assert tab.recur_status.text() == "Stopped"
    tab._recurring_timer.start(600000)
    tab.refresh_recur_status()
    assert tab.recur_status.text().startswith("Active - every") and "Manual" not in tab.recur_status.text()
    go_manual()
    tab.refresh_recur_status()
    assert "(held: Manual mode" in tab.recur_status.text()
    tab._recurring_timer.stop()


def test_localhost_and_127_are_one_server(tmp_path):
    path = tmp_path / "wolfrat_manual_mode.json"
    path.write_text(json.dumps({"servers": {"LocalHost:4010": "manual"}}), encoding="utf-8")
    state = ManualMode()
    state.configure(path)
    state.begin_connect("127.0.0.1", 4010)
    assert state.mode == MANUAL                     # the old 'localhost' answer still counts
    assert manual_mode.server_key("::1", 4010) == manual_mode.server_key("localhost", 4010) \
        == "127.0.0.1:4010"
    assert manual_mode.server_key("Example.COM", 1) == "example.com:1"
