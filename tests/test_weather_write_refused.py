"""01-server 34b: when Windows refuses the WRITABLE handle to the server but a
read-only one works, the memory pages keep reading instead of all going dark."""

from tests.test_weather import FakeServer
from wolfrat import weather as w
from wolfrat.runtime import DesktopRuntime
from wolfrat.weather_tab import WeatherTab

REFUSED = "Windows would not let WolfRAT open the server process."


class FakeHandle:
    pid = 4242

    def close(self):
        pass


class Ticker:
    """A page on the same handle that wants to write (like Live patches)."""

    def __init__(self):
        self.ticks = []
        self.gone = []

    def wants_write(self):
        return True

    def server_tick(self, memory, writable):
        self.ticks.append(writable)

    def no_server(self, text):
        self.gone.append(text)


def make(qtbot, tmp_path, server, state):
    attaches = []

    def attach(writable=True):
        attaches.append(writable)
        if writable and state["refuse"]:
            raise w.WeatherError(REFUSED)
        controller = w.WeatherController(server)
        controller.verify()
        return controller, FakeHandle()

    tab = WeatherTab(DesktopRuntime.isolated(tmp_path), send_chat=lambda *_: None, attach=attach)
    qtbot.addWidget(tab)
    tab._timer.stop()
    ticker = Ticker()
    tab.add_server_ticker(ticker)
    return tab, ticker, attaches


def test_refused_write_keeps_reading_read_only(qtbot, tmp_path):
    server = FakeServer()
    state = {"refuse": True}
    tab, ticker, attaches = make(qtbot, tmp_path, server, state)
    tab._poll()
    assert attaches == [True, False]                 # asked to write, fell back to reading
    assert ticker.ticks == [False] and ticker.gone == []
    assert "rain 0%" in tab.sky_lbl.text()           # the Weather page still reads
    assert "reading only" in tab.status_lbl.text() and REFUSED in tab.status_lbl.text()
    assert tab.writable_memory() is None

    tab._poll()                                      # within 30 s: no new open, still reading
    assert attaches == [True, False] and ticker.ticks == [False, False]

    tab._start_preset("storm")                       # an owner's button asks again at once
    assert attaches == [True, False, True, False]
    assert server.writes == []                       # nothing written through a read-only handle

    state["refuse"] = False
    tab._write_retry_at = 0.0                        # 30 s later
    tab._poll()
    assert attaches[-1] is True and ticker.ticks[-1] is True
    assert "reading only" not in tab.status_lbl.text()
    assert tab.writable_memory() is not None


def test_no_server_at_all_still_goes_dark(qtbot, tmp_path):
    def attach(writable=True):
        raise w.ServerNotRunning("No jointops.exe is running on this PC.")

    tab = WeatherTab(DesktopRuntime.isolated(tmp_path), send_chat=lambda *_: None, attach=attach)
    qtbot.addWidget(tab)
    tab._timer.stop()
    ticker = Ticker()
    tab.add_server_ticker(ticker)
    tab._poll()
    assert ticker.ticks == [] and ticker.gone
    assert "No jointops.exe" in tab.status_lbl.text()
