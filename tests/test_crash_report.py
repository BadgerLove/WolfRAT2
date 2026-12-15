"""The crash hook (review 2026-12-15, 17-core faults 9, 16, 17, 27): crash_report.py."""

import sys
import threading
import time

import pytest

from wolfrat import crash_report


def _reporter(tmp_path):
    return crash_report.CrashReporter(tmp_path / crash_report.LOG_NAME, "2.10.44")


def _raise(error):
    try:
        raise error
    except Exception as caught:
        return type(caught), caught, caught.__traceback__


def test_every_error_is_appended_in_utf8_with_date_version_and_where(tmp_path):
    reporter = _reporter(tmp_path)
    reporter.write(*_raise(ValueError("Paweł Żółw Дмитрий")), where="window")
    reporter.write(*_raise(KeyError("second")), where="background task 'map-weapons'")
    text = (tmp_path / crash_report.LOG_NAME).read_text(encoding="utf-8")
    assert "Paweł Żółw Дмитрий" in text                    # not an empty file any more
    assert "second" in text                                 # the first one is kept
    assert text.count("WolfRAT 2.10.44") == 2
    assert time.strftime("%Y-%m-%d") in text
    assert "(background task 'map-weapons')" in text
    assert reporter.errors == 2


def test_the_log_is_capped_keeping_the_newest(tmp_path, monkeypatch):
    monkeypatch.setattr(crash_report, "MAX_LOG_BYTES", 4000)
    monkeypatch.setattr(crash_report, "KEEP_LOG_BYTES", 2000)
    reporter = _reporter(tmp_path)
    for number in range(60):
        reporter.write(*_raise(RuntimeError(f"error number {number}")))
    path = tmp_path / crash_report.LOG_NAME
    text = path.read_text(encoding="utf-8")
    assert path.stat().st_size < 4000 + 2000
    assert "error number 59" in text and "error number 0\n" not in text
    assert "older entries removed" in text


def test_a_background_thread_error_is_logged(tmp_path, monkeypatch):
    reporter = _reporter(tmp_path)
    monkeypatch.setattr(threading, "excepthook", reporter.thread_hook)

    def work():
        raise RuntimeError("keeper died")

    worker = threading.Thread(target=work, name="map-weapons")
    worker.start()
    worker.join(2)
    text = (tmp_path / crash_report.LOG_NAME).read_text(encoding="utf-8")
    assert "keeper died" in text and "background task 'map-weapons'" in text


def test_before_the_window_is_up_the_owner_still_gets_a_box(tmp_path, monkeypatch, qapp):
    from PyQt6.QtWidgets import QMessageBox
    shown = []
    monkeypatch.setattr(QMessageBox, "critical", staticmethod(lambda *a, **k: shown.append(a)))
    reporter = _reporter(tmp_path)
    reporter.hook(*_raise(RuntimeError("could not start")))
    assert len(shown) == 1 and "wolfrat_crash.log" in shown[0][2]


@pytest.mark.qt_no_exception_capture
def test_repeating_errors_never_stall_wolfrat_and_show_one_notice(tmp_path, monkeypatch, qapp, qtbot):
    """The reviewer's stall: an error on every delivery while another timer runs.
    With the old modal box the other timer stopped at 1.5 s for 8 s; now it keeps
    ticking and one non-modal notice counts the rest."""
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QMessageBox
    reporter = _reporter(tmp_path)
    reporter.attach_qt()
    reporter.window_up = True
    monkeypatch.setattr(sys, "excepthook", reporter.hook)
    monkeypatch.setattr(QMessageBox, "critical",
                        staticmethod(lambda *a, **k: pytest.fail("modal box opened")))
    ticks, errors = [], []
    good = QTimer()
    good.timeout.connect(lambda: ticks.append(time.monotonic()))
    bad = QTimer()

    def failing():
        errors.append(1)
        raise TypeError("an error every 100 ms")

    bad.timeout.connect(failing)
    good.start(50)
    bad.start(100)
    try:
        qtbot.wait(1500)
    finally:
        good.stop()
        bad.stop()
    assert len(errors) >= 8
    assert len(ticks) >= 20                         # the rest of WolfRAT kept running
    notice = reporter._notice
    assert notice is not None and notice.isVisible() and not notice.isModal()
    assert reporter._notice_extra == len(errors) - 1
    assert f"{len(errors) - 1} more errors since this one" in notice.informativeText()
    assert crash_report.LOG_NAME in notice.text()
    notice.close()


def test_a_thread_error_reaches_the_notice_on_the_window_thread(tmp_path, qapp, qtbot):
    reporter = _reporter(tmp_path)
    reporter.attach_qt()
    reporter.window_up = True

    def work():
        try:
            raise RuntimeError("hub link died")
        except RuntimeError:
            args = threading.ExceptHookArgs(sys.exc_info() + (threading.current_thread(),))
            reporter.thread_hook(args)

    worker = threading.Thread(target=work, name="global-stats")
    worker.start()
    worker.join(2)
    qtbot.waitUntil(lambda: reporter._notice is not None, timeout=2000)
    assert "global-stats" in reporter._notice.text()
    reporter._notice.close()
