"""Server connection leftovers from the 2026-12-15 review (report 01-server)."""

import json
import os
import sys

import pytest

keep = []


@pytest.fixture
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv[:1])
    keep.append(app)
    return app


class FakeServer:
    is_connected = False
    login_rejected = False

    def _log(self, _message):
        pass

    def set_callbacks(self, **_kwargs):
        pass


def test_delete_selected_leaves_no_copy_of_the_password(qapp, tmp_path):
    from wolfrat import safe_store
    from wolfrat.app import LogSignals, ServerTab
    from wolfrat.runtime import DesktopRuntime
    (tmp_path / "wolfrat_servers.json").write_text(json.dumps({
        "servers": ["10.0.0.5:4010 (admin)"],
        "creds": [{"host": "10.0.0.5", "port": 4010, "user": "admin", "password": "hunter2"}],
        "last_server": {"host": "10.0.0.5", "port": 4010, "user": "admin", "password": "hunter2"},
    }), encoding="utf-8")
    tab = ServerTab(FakeServer(), LogSignals(), DesktopRuntime.isolated(str(tmp_path)))
    keep.append(tab)
    safe_store.mark_shown()
    tab.server_list.clear()
    tab.server_list.addItem("10.0.0.5:4010 (admin)")
    tab._server_creds[("10.0.0.5", 4010, "admin")] = "hunter2"
    tab.server_list.setCurrentRow(0)
    tab._delete_server()
    text = (tmp_path / "wolfrat_servers.json").read_text(encoding="utf-8")
    assert "hunter2" not in text


def test_a_client_patcher_file_with_a_wrong_kind_exe_opens(qapp, tmp_path):
    """01-server 3 (client part): {"exe": 7} raised TypeError and stopped
    WolfRAT opening; core-files' safe_store.pick now gives the default."""
    from wolfrat.client_patcher_panel import ClientPatcherPanel
    path = tmp_path / "wolfrat_client_patcher.json"
    path.write_text('{"exe": 7}', encoding="utf-8")
    panel = ClientPatcherPanel(str(path))
    keep.append(panel)
