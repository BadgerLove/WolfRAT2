"""01-server 55, 56: the Server connection page says where chat is read from
(the server's memory, or the 5 s admin poll and why), from MemoryFeed.status."""

from tests.test_core_link_review import FlowServer, make_tab


def test_chat_source_line(qtbot, tmp_path):
    tab = make_tab(qtbot, tmp_path, FlowServer([]))
    assert tab.chat_source_label.text() == "-"

    tab.set_chat_source("Not started.")
    assert tab.chat_source_label.text() == "-"

    tab.set_chat_source("Reading chat, joins/leaves and map changes from the server's "
                        "memory (process 77).")
    assert tab.chat_source_label.text() == "The server's memory (instant)."
    assert "process 77" in tab.chat_source_label.toolTip()

    tab.set_chat_source("No server process on this PC.")
    assert tab.chat_source_label.text().startswith("The admin link every 5 s.")
    assert "No server process on this PC." in tab.chat_source_label.text()

    tab.set_chat_source(None)
    assert tab.chat_source_label.text() == "-"
