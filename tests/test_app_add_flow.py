"""The add flow in the window, against the fake Homewind, with an offscreen Qt.

Skipped when Qt cannot start offscreen on this machine (e.g. missing system libraries).
"""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError as exc:  # e.g. libEGL missing on a bare CI runner
    pytest.skip(f"PySide6 cannot load here: {exc}", allow_module_level=True)
_probe = subprocess.run(
    [sys.executable, "-c", "from PySide6.QtWidgets import QApplication; QApplication([])"],
    env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
    capture_output=True,
    timeout=60,
)
if _probe.returncode != 0:
    pytest.skip("Qt cannot start offscreen here", allow_module_level=True)

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import homewind_tokenextractor.app as app_module  # noqa: E402
from homewind_tokenextractor import homewind_client as hc  # noqa: E402
from homewind_tokenextractor.fans import Fan  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
from test_homewind_client import TOKEN, _info, _Server  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch):
    """The window searches at start; keep that off the real network in tests."""
    monkeypatch.setattr(app_module, "discover", lambda *a, **k: [])


@pytest.fixture(autouse=True)
def fast_polls(monkeypatch):
    monkeypatch.setattr(hc, "FAN_TYPE_POLL", 0.05)
    # The defaults of wait_for_fan_type were bound at import; make the waits short.
    original = hc.wait_for_fan_type

    def quick(target, **kw):
        kw.setdefault("poll", 0.05)
        kw.setdefault("timeout", 3.0)
        return original(target, **kw)

    monkeypatch.setattr(hc, "wait_for_fan_type", quick)
    monkeypatch.setattr(app_module, "wait_for_fan_type", quick)


_windows = []


@pytest.fixture(autouse=True)
def close_windows(qapp):
    yield
    # Let background threads report back, then close the windows before Qt shuts down.
    _wait(qapp, lambda: False, seconds=0.3)
    while _windows:
        window = _windows.pop()
        window.close()
        window.deleteLater()
    qapp.processEvents()


def _window(qapp, monkeypatch, answer=QMessageBox.Yes):
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: answer))
    monkeypatch.setattr(app_module, "save_homewind", lambda device: None)  # keep the real settings untouched
    monkeypatch.setattr(app_module, "load_saved_homewind", lambda: None)
    window = app_module.MainWindow()
    fan = Fan("1", "Fan", "dmaker.fan.p33", "Smart Standing Fan 2 Pro", TOKEN, "", True, "de", Path("x"))
    card = app_module.FanCard(fan)
    window._cards = [card]
    window._add_card = card
    _windows.append(window)
    return window, card


def _wait(qapp, until, seconds=10.0):
    end = time.time() + seconds
    while time.time() < end and not until():
        qapp.processEvents()
        time.sleep(0.02)


def _start(window, server):
    window._send(hc.HomewindDevice(host=server.host, address="", hostname="", version=""))


@pytest.mark.parametrize("fan_type", [None, "xiaomi"])
def test_adds_on_legacy_and_xiaomi_homewind(qapp, monkeypatch, fan_type):
    server = _Server(_info(fan_type))
    try:
        window, card = _window(qapp, monkeypatch)
        _start(window, server)
        _wait(qapp, lambda: window._add_card is None)
        assert card.add_btn.text() == hc.ADDED
        assert server.last["path"].endswith("/fan/add")
        assert server.type_posts == []
    finally:
        server.close()


def test_dyson_homewind_gets_no_token(qapp, monkeypatch):
    server = _Server(_info("dyson"))
    try:
        window, card = _window(qapp, monkeypatch)
        _start(window, server)
        _wait(qapp, lambda: window._add_card is None)
        assert card.add_error.text() == hc.SET_TO_DYSON
        assert server.last == {}
    finally:
        server.close()


def test_unset_homewind_asks_then_sets_xiaomi_and_adds(qapp, monkeypatch):
    server = _Server(_info("none"))
    server.after_type = _info("xiaomi")
    try:
        window, card = _window(qapp, monkeypatch)
        _start(window, server)
        _wait(qapp, lambda: window._add_card is None)
        assert server.type_posts == ["xiaomi"]
        assert server.last["path"].endswith("/fan/add")
        assert card.add_btn.text() == hc.ADDED
    finally:
        server.close()


def test_unset_homewind_cancel_changes_nothing(qapp, monkeypatch):
    server = _Server(_info("none"))
    try:
        window, card = _window(qapp, monkeypatch, answer=QMessageBox.Cancel)
        _start(window, server)
        _wait(qapp, lambda: window._add_card is None)
        assert server.type_posts == []
        assert server.last == {}
    finally:
        server.close()


def test_sign_out_during_the_type_change_sends_no_token(qapp, monkeypatch):
    monkeypatch.setattr(hc, "FAN_TYPE_POLL", 1.0)  # long head start: sign out lands inside it, also under load
    server = _Server(_info("none"))
    server.after_type = _info("xiaomi")
    try:
        window, card = _window(qapp, monkeypatch)
        _start(window, server)
        _wait(qapp, lambda: window._add_phase == "add")
        window._sign_out()
        _wait(qapp, lambda: False, seconds=1.5)  # let the background thread finish
        assert server.type_posts == ["xiaomi"]
        assert not server.last.get("path", "").endswith("/fan/add")
    finally:
        server.close()


def test_ui_message_never_shows_an_exception_url():
    import requests

    leaky = requests.exceptions.ConnectionError("Max retries exceeded with url: /pass/x?hash=SECRETHASH&user=me")
    assert "SECRETHASH" not in app_module._safe_message(leaky)
    assert "SECRETHASH" not in app_module._safe_message(RuntimeError("http://x/?ssecurity=SECRET"))
    assert app_module._safe_message(hc.HomewindError(hc.FULL)) == hc.FULL



def _device(fan_type, n=1):
    return hc.HomewindDevice(
        host=f"192.168.1.{n}", address=f"192.168.1.{n}", hostname=f"homewind-0000000{n}.local", version="2.6.0",
        fan_type=fan_type,
    )


def _lines(window, brand):
    layout = window.brand_lists[brand]
    return [layout.itemAt(i).widget().text() for i in range(layout.count())]


def test_start_page_assigns_homewinds_to_brands(qapp, monkeypatch):
    window, _card = _window(qapp, monkeypatch)
    assert window.stack.currentWidget() is window.start_page
    window._show_homewinds([_device("", 1), _device("dyson", 2), _device("none", 3), _device("unknown", 4)])
    xiaomi, dyson = _lines(window, "xiaomi"), _lines(window, "dyson")
    assert any("00000001" in line for line in xiaomi)
    assert not any("00000001" in line for line in dyson)
    assert any("00000002" in line for line in dyson)
    assert any("00000003" in line and "no brand" in line for line in xiaomi)
    assert any("00000003" in line and "no brand" in line for line in dyson)
    assert any("00000004" in line and "starting" in line for line in xiaomi)
    assert not window._xiaomi_blocked


def test_only_dyson_homewinds_block_adding_but_not_copying(qapp, monkeypatch):
    window, card = _window(qapp, monkeypatch)
    window._add_card = None
    window._show_homewinds([_device("dyson", 2)])
    assert window._xiaomi_blocked
    assert not card.add_btn.isEnabled()
    assert card.copy_btn.isEnabled()
    assert window.brand_notes["xiaomi"].isVisibleTo(window.start_page)
    assert window._chip_group.buttons() == []


def test_dyson_homewinds_get_no_chip_on_the_fans_page(qapp, monkeypatch):
    window, _card = _window(qapp, monkeypatch)
    window._show_homewinds([_device("xiaomi", 1), _device("dyson", 2)])
    labels = [b.text() for b in window._chip_group.buttons()]
    assert len(labels) == 1 and "00000001" in labels[0]


def test_xiaomi_tile_opens_sign_in_and_back_returns(qapp, monkeypatch):
    window, _card = _window(qapp, monkeypatch)
    window.xiaomi_btn.click()
    assert window.stack.currentWidget() is window.login_page
    window._back_to_start()
    assert window.stack.currentWidget() is window.start_page



def test_starting_homewind_does_not_block_adding(qapp, monkeypatch):
    window, card = _window(qapp, monkeypatch)
    window._add_card = None
    window._show_homewinds([_device("unknown", 4)])
    assert not window._xiaomi_blocked
    assert card.add_btn.isEnabled()
    assert window.homewind_status.text() != hc.SET_TO_DYSON


def test_failed_rescan_unblocks_add(qapp, monkeypatch):
    window, card = _window(qapp, monkeypatch)
    window._add_card = None
    window._show_homewinds([_device("dyson", 2)])
    assert not card.add_btn.isEnabled()
    window._scan = object()
    monkeypatch.setattr(window, "sender", lambda: window._scan)
    window._on_scan_failed("No Homewind found on this network.")
    assert card.add_btn.isEnabled()


def test_add_is_off_while_a_search_runs(qapp, monkeypatch):
    window, card = _window(qapp, monkeypatch)
    window._add_card = None
    window._show_homewinds([_device("xiaomi", 1)])
    assert card.add_btn.isEnabled()
    window._scan = object()
    window._set_add_enabled(True)
    assert not card.add_btn.isEnabled()
    window._scan = None


def test_discover_pick_keeps_dyson_homewinds_on_the_start_page(qapp, monkeypatch):
    window, card = _window(qapp, monkeypatch)
    found = [_device("xiaomi", 1), _device("dyson", 2), _device("xiaomi", 3)]
    monkeypatch.setattr(app_module.ChooseHomewindDialog, "exec", lambda self: app_module.QDialog.Accepted)
    monkeypatch.setattr(app_module.ChooseHomewindDialog, "chosen", lambda self: found[0])
    monkeypatch.setattr(window, "_send", lambda device: None)
    window._bg = object()
    monkeypatch.setattr(window, "sender", lambda: window._bg)
    window._add_phase = "discover"
    window._on_bg_done((found,))
    assert [d.host for d in window._homewinds] == [d.host for d in found]
    assert any("00000002" in line for line in _lines(window, "dyson"))


def test_saved_dyson_homewind_falls_back_to_search(qapp, monkeypatch):
    window, card = _window(qapp, monkeypatch)
    searched = []
    monkeypatch.setattr(window, "_discover", lambda: searched.append(True))
    window._bg = object()
    monkeypatch.setattr(window, "sender", lambda: window._bg)
    window._add_phase = "saved"
    window._on_bg_done((_device("dyson", 2),))
    assert searched == [True]


def test_session_ended_message_is_visible_on_the_start_page(qapp, monkeypatch):
    window, card = _window(qapp, monkeypatch)
    window._reload = object()
    monkeypatch.setattr(window, "sender", lambda: window._reload)
    window._on_reload_failed(app_module.SESSION_ENDED)
    assert window.stack.currentWidget() is window.start_page
    assert window.start_error.text() == app_module.SESSION_ENDED
    assert window.start_error.isVisibleTo(window.start_page)


def test_start_page_fits_the_minimum_window_width(qapp, monkeypatch):
    window, _card = _window(qapp, monkeypatch)
    scroll = window.start_page.findChild(app_module.QScrollArea)
    assert scroll.widget().minimumSizeHint().width() <= 560



def test_foreign_brand_is_not_shown_as_starting_and_not_usable(qapp, monkeypatch):
    window, _card = _window(qapp, monkeypatch)
    window._show_homewinds([_device("ikea", 7)])
    lines = _lines(window, "xiaomi")
    assert any("other brand" in line for line in lines)
    assert not any("starting" in line for line in lines)
    assert window._chip_group.buttons() == []
