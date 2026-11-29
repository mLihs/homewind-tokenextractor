"""Homewind Token Extractor – minimal desktop app.

Sign in to Xiaomi Home (email/password or QR), see the fans Homewind supports as tiles,
copy a fan token or add the fan to a Homewind on the home network.
"""

from __future__ import annotations

import sys
import threading
from typing import List, Optional

import requests

from PySide6.QtCore import QByteArray, QMimeData, QObject, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontDatabase, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

try:
    from . import __version__
    from .fans import ASSETS_DIR, NO_CONNECTION, PLACEHOLDER_IMAGE, SESSION_ENDED, Fan, collect_fans, load_catalog
    from .homewind_client import (
        ADDED,
        FAN_TYPE_DYSON,
        FAN_TYPE_NONE,
        FAN_TYPE_XIAOMI,
        SET_TO_DYSON,
        UNREACHABLE,
        Cancelled,
        HomewindDevice,
        HomewindError,
        add_xiaomi,
        discover,
        probe,
        quiet_http_logs,
        wait_for_fan_type,
        xiaomi_allowed,
    )
    from .xiaomi_cloud import InteractionCallbacks, PasswordXiaomiCloudConnector, QrCodeXiaomiCloudConnector
except ImportError:  # PyInstaller runs this file as a script
    from homewind_tokenextractor import __version__
    from homewind_tokenextractor.fans import (
        ASSETS_DIR,
        NO_CONNECTION,
        PLACEHOLDER_IMAGE,
        SESSION_ENDED,
        Fan,
        collect_fans,
        load_catalog,
    )
    from homewind_tokenextractor.homewind_client import (
        ADDED,
        FAN_TYPE_DYSON,
        FAN_TYPE_NONE,
        FAN_TYPE_XIAOMI,
        SET_TO_DYSON,
        UNREACHABLE,
        Cancelled,
        HomewindDevice,
        HomewindError,
        add_xiaomi,
        discover,
        probe,
        quiet_http_logs,
        wait_for_fan_type,
        xiaomi_allowed,
    )
    from homewind_tokenextractor.xiaomi_cloud import (
        InteractionCallbacks,
        PasswordXiaomiCloudConnector,
        QrCodeXiaomiCloudConnector,
    )

ISSUES_URL = "https://github.com/mLihs/Homewind/issues"

# Colors from the Homewind web UI (webui_src/app.css); type, spacing and radii on a 4 px grid.
INK = "#132237"        # primary text, primary button
INK_HOVER = "#22344D"
SECONDARY = "#516682"  # secondary text
MUTED = "#66768D"      # meta text, about 4.6:1 on the card
PINK = "#F00F66"       # brand accent: sign-in and add to Homewind
OFFLINE = "#8D9EB9"

STYLE = f"""
QWidget {{ font-family: Inter; font-size: 14px; color: {INK}; }}
QMainWindow, QWidget#page {{ background: #EEF2FA; }}
QLabel#title {{ font-family: Outfit; font-size: 28px; font-weight: 900; }}
QLabel#busyTitle {{ font-family: Outfit; font-size: 22px; font-weight: 900; }}
QLabel#subtitle {{ color: {SECONDARY}; font-size: 14px; }}
QLabel#muted {{ color: {MUTED}; font-size: 13px; }}
QLabel#error {{ color: #D70054; font-size: 13px; }}
QLabel#fanName {{ font-size: 15px; font-weight: 500; }}
QFrame#card {{ background: #FCFCFE; border: 1px solid rgba(19, 34, 55, 0.08); border-radius: 20px; }}
QLabel#imagePanel {{ background: #FFFFFF; border: 1px solid rgba(19, 34, 55, 0.06); border-radius: 8px; }}
QLineEdit {{ background: #FFFFFF; border: 1px solid #D1DAEB; border-radius: 8px; padding: 0 12px; min-height: 38px; }}
QLineEdit:focus {{ border-color: {SECONDARY}; }}
QPushButton {{ border-radius: 8px; padding: 0 16px; min-height: 38px; font-weight: 500;
              background: transparent; border: 1px solid #D1DAEB; color: {INK}; }}
QPushButton:hover {{ background: #F3F6FB; }}
QPushButton:focus {{ border-color: {SECONDARY}; }}
QPushButton:disabled {{ color: {OFFLINE}; border-color: #E4E9F3; background: transparent; }}
QPushButton#primary {{ background: {INK}; border-color: {INK}; color: #FFFFFF; }}
QPushButton#primary:hover {{ background: {INK_HOVER}; border-color: {INK_HOVER}; }}
QPushButton#primary:focus {{ border-color: #8D9EB9; }}
QPushButton#cta {{ background: {PINK}; border-color: {PINK}; color: #FFFFFF; }}
QPushButton#cta:hover {{ background: #D70054; border-color: #D70054; }}
QPushButton#cta:focus {{ border-color: {INK}; }}
QPushButton#cta:disabled {{ background: #F7A3C2; border-color: #F7A3C2; color: #FFFFFF; }}
QPushButton#link {{ border: none; background: transparent; color: {SECONDARY}; padding: 0 8px; min-height: 32px; }}
QPushButton#link:hover {{ color: {INK}; }}
QPushButton#iconBtn {{ padding: 0; min-width: 38px; max-width: 38px; min-height: 38px; max-height: 38px; }}
QPushButton#iconBtn:hover {{ background: #F3F6FB; }}
QPushButton#homewindChip {{ background: #FCFCFE; border-radius: 10px; padding: 0 12px;
                            min-height: 36px; max-height: 36px; font-size: 13px; font-weight: 500; }}
QPushButton#homewindChip:checked {{ border: 2px solid {PINK}; background: #FFF5F9; }}
QPushButton#findBtn {{ padding: 0 12px; min-height: 36px; max-height: 36px; font-size: 13px; }}
QFrame#segmentBar {{ background: #DDE4F0; border-radius: 10px; }}
QPushButton#segment {{ border: none; background: transparent; color: {SECONDARY}; border-radius: 6px; min-height: 32px; }}
QPushButton#segment:checked {{ background: #FCFCFE; color: {INK}; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
QToolTip {{ background: {INK}; color: #FFFFFF; border: none; padding: 4px 8px; }}
QFrame#brandTile {{ background: #FCFCFE; border: 1px solid rgba(19, 34, 55, 0.08); border-radius: 20px; }}
QLabel#brandName {{ font-family: Outfit; font-size: 22px; font-weight: 900; }}
QLabel#homewindLine {{ font-size: 13px; color: {INK}; }}
QLabel#homewindLineOff {{ font-size: 13px; color: {MUTED}; }}
"""

DYSON_ENABLED = False  # Phase B: Dyson sign-in, behind this switch until a Homewind release has Dyson
NETWORK_NOTE = (
    "The app looks for Homewind on your home network. Your computer may ask once "
    "whether it may access the local network."
)

# lucide icons (ISC license), stroke 1.5
_ICON_COPY = (
    '<rect x="8" y="8" width="14" height="14" rx="2"/>'
    '<path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>'
)
COPY_LABEL = "\u2002Copy token"  # en space = 8 px gap after the icon
_ICON_CHECK = '<path d="M20 6 9 17l-5-5"/>'
_ICON_RELOAD = (
    '<path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/>'
    '<path d="M3 3v5h5"/>'
    '<path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"/>'
    '<path d="M16 16h5v5"/>'
)
_ICON_SIGN_OUT = (
    '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/>'
    '<path d="m16 17 5-5-5-5"/>'
    '<path d="M21 12H9"/>'
)
_ICON_SEARCH = '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>'
FIND_LABEL = "\u2002Search for Homewind"


def icon(paths: str, color: str, size: int = 16) -> QIcon:
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
        f'stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">{paths}</svg>'
    ).encode()
    renderer = QSvgRenderer(QByteArray(svg))
    pix = QPixmap(size * 3, size * 3)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    renderer.render(painter)
    painter.end()
    pix.setDevicePixelRatio(3)
    return QIcon(pix)



# ----------------------------------------------------------------------------
# Background work
# ----------------------------------------------------------------------------
class _Future:
    def __init__(self) -> None:
        self._event = threading.Event()
        self._value: Optional[str] = None

    def set(self, value: Optional[str]) -> None:
        self._value = value
        self._event.set()

    def wait(self) -> Optional[str]:
        self._event.wait()
        return self._value


class Worker(QObject):
    """Runs login + fan lookup on a daemon thread so closing the window never hangs on QR polling."""

    status = Signal(str)
    qr = Signal(bytes)
    captcha = Signal(bytes, object)
    twofactor = Signal(str, object)
    done = Signal(list)
    failed = Signal(str)

    def __init__(self, mode: str, email: str = "", password: str = "") -> None:
        super().__init__()
        self._mode, self._email, self._password = mode, email, password
        self.cancelled = False
        self.connector = None

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def _ask(self, signal, *args) -> Optional[str]:
        future = _Future()
        signal.emit(*args, future)
        return future.wait()

    def _run(self) -> None:
        callbacks = InteractionCallbacks(
            log=lambda _m: None,
            request_captcha=lambda img, _url: self._ask(self.captcha, img),
            request_twofactor=lambda prompt: self._ask(self.twofactor, prompt),
            display_qr=lambda img, _login, _url: None if self.cancelled else self.qr.emit(img),
        )
        try:
            if self._mode == "qr":
                connector = QrCodeXiaomiCloudConnector(callbacks)
            else:
                connector = PasswordXiaomiCloudConnector(callbacks, self._email, self._password)
            if not connector.login():
                raise PermissionError(
                    "QR code expired or not confirmed. Try again."
                    if self._mode == "qr"
                    else "Sign-in failed. Check email and password."
                )
            if self.cancelled:
                return
            self.connector = connector
            self.status.emit("Looking for your fans …")
            fans = collect_fans(
                connector,
                load_catalog(),
                log=lambda message: None if self.cancelled else self.status.emit(message),
            )
            if not self.cancelled:
                self.done.emit(fans)
        except PermissionError as exc:
            if not self.cancelled:
                self.failed.emit(str(exc))
        except ConnectionError:
            if not self.cancelled:
                self.failed.emit(NO_CONNECTION)
        except requests.exceptions.Timeout:
            if not self.cancelled:
                self.failed.emit("Xiaomi did not answer. Try again.")
        except requests.exceptions.RequestException:
            # requests.ConnectionError is not the builtin one. Its text holds the URL,
            # and Xiaomi login URLs carry the password hash and session values.
            if not self.cancelled:
                self.failed.emit(NO_CONNECTION)
        except Exception as exc:  # noqa: BLE001
            if not self.cancelled:
                self.failed.emit(f"Something went wrong ({type(exc).__name__}). Try again.")


# ----------------------------------------------------------------------------
# Dialogs
# ----------------------------------------------------------------------------
class CodeDialog(QDialog):
    def __init__(self, title: str, text: str, placeholder: str, image: Optional[bytes], parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(360)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(12)
        label = QLabel(text)
        label.setWordWrap(True)
        layout.addWidget(label)
        if image:
            pix = QPixmap()
            pix.loadFromData(image)
            img = QLabel()
            img.setAlignment(Qt.AlignCenter)
            img.setPixmap(pix)
            layout.addWidget(img)
        self.input = QLineEdit()
        self.input.setPlaceholderText(placeholder)
        layout.addWidget(self.input)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


# ----------------------------------------------------------------------------
# Fan tile
# ----------------------------------------------------------------------------
ADDING = "Adding …"
CLIPBOARD_CLEAR_MS = 60_000
_copied: Optional[str] = None


def copy_secret(text: str) -> None:
    """Copy a token; clear the clipboard after a minute, and on quit, if it still holds it.

    The timer hangs on the application, not on a card: a card deleted by Sign out
    or a reload must not leave the token on the clipboard.
    """
    global _copied
    _copied = text
    data = QMimeData()
    data.setText(text)
    # Ask clipboard managers and history not to keep it (KDE Klipper; Windows Win+V and cloud sync).
    data.setData("x-kde-passwordManagerHint", QByteArray(b"secret"))
    if sys.platform == "win32":
        data.setData('application/x-qt-windows-mime;value="ExcludeClipboardContentFromMonitorProcessing"', QByteArray(b"\x00"))
        data.setData('application/x-qt-windows-mime;value="CanIncludeInClipboardHistory"', QByteArray(b"\x00\x00\x00\x00"))
        data.setData('application/x-qt-windows-mime;value="CanUploadToCloudClipboard"', QByteArray(b"\x00\x00\x00\x00"))
    QGuiApplication.clipboard().setMimeData(data)
    QTimer.singleShot(CLIPBOARD_CLEAR_MS, QGuiApplication.instance(), lambda: clear_copied_secret(text))


def clear_copied_secret(text: Optional[str] = None) -> None:
    """Clear the clipboard if it still holds the copied token (``text``, or the last one)."""
    global _copied
    value = text if text is not None else _copied
    if not value:
        return
    clipboard = QGuiApplication.clipboard()
    if clipboard.text() == value:
        clipboard.clear()
    if value == _copied:
        _copied = None


class FanCard(QFrame):
    WIDTH = 240
    COLUMNS = 3
    GAP = 16

    def __init__(self, fan: Fan, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.fan = fan
        self.setObjectName("card")
        self.setFixedWidth(self.WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(0)

        # Fan picture on its own panel: card radius 20 - padding 12 = 8
        image = QLabel()
        image.setObjectName("imagePanel")
        image.setFixedHeight(176)
        pix = QPixmap(str(fan.image))
        if fan.image == PLACEHOLDER_IMAGE:
            image.setAlignment(Qt.AlignCenter)
            side = 112
        else:
            # Product shots on white: fill the panel height so stands run into the bottom edge
            image.setAlignment(Qt.AlignHCenter | Qt.AlignBottom)
            side = 174
        if not pix.isNull():
            dpr = self.devicePixelRatioF() or 1.0
            scaled = pix.scaled(QSize(int(side * dpr), int(side * dpr)), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            scaled.setDevicePixelRatio(dpr)
            image.setPixmap(scaled)
        layout.addWidget(image)

        text = QVBoxLayout()
        text.setContentsMargins(8, 16, 8, 16)
        text.setSpacing(4)
        name = QLabel(fan.name)
        name.setObjectName("fanName")
        name.setWordWrap(True)
        model = QLabel(fan.model_name)
        model.setObjectName("muted")
        model.setWordWrap(True)
        text.addWidget(name)
        text.addWidget(model)

        layout.addLayout(text)
        layout.addStretch(1)

        buttons = QVBoxLayout()
        buttons.setSpacing(8)
        self.copy_btn = QPushButton(COPY_LABEL)
        self.copy_btn.setObjectName("primary")
        self.copy_btn.setIcon(icon(_ICON_COPY, "#FFFFFF"))
        self.copy_btn.setIconSize(QSize(16, 16))
        self.copy_btn.setCursor(Qt.PointingHandCursor)
        self.copy_btn.clicked.connect(self._copy)
        buttons.addWidget(self.copy_btn)

        self.add_btn = QPushButton("Add to Homewind")
        self.add_btn.setObjectName("cta")
        self.add_btn.setCursor(Qt.PointingHandCursor)
        buttons.addWidget(self.add_btn)
        self.add_error = QLabel("")
        self.add_error.setObjectName("error")
        self.add_error.setWordWrap(True)
        self.add_error.hide()
        buttons.addWidget(self.add_error)
        layout.addLayout(buttons)

    def _copy(self) -> None:
        copy_secret(self.fan.token)
        self.copy_btn.setText("\u2002Copied")
        self.copy_btn.setIcon(icon(_ICON_CHECK, "#FFFFFF"))
        # The card as context: the timer is dropped if Sign out or a reload deletes the card first.
        QTimer.singleShot(1500, self, self._reset_copy)

    def _reset_copy(self) -> None:
        self.copy_btn.setText(COPY_LABEL)
        self.copy_btn.setIcon(icon(_ICON_COPY, "#FFFFFF"))

    def show_adding(self, keep_error: bool = False) -> None:
        self.add_btn.setText(ADDING)
        self.add_btn.setEnabled(False)
        if not keep_error:
            self.add_error.hide()

    def show_add_status(self, text: str) -> None:
        """Progress text on the add button while it is busy (empty: back to "Adding …")."""
        self.add_btn.setText(text or ADDING)

    def show_added(self) -> None:
        self.add_btn.setText(ADDED)
        self.add_btn.setEnabled(True)
        self.add_error.hide()

    def show_add_error(self, text: str) -> None:
        self.add_btn.setText("Add to Homewind")
        self.add_btn.setEnabled(True)
        self.add_error.setText(text)
        self.add_error.show()

    def reset_add(self) -> None:
        self.add_btn.setText("Add to Homewind")
        self.add_btn.setEnabled(True)
        self.add_error.hide()


class FindHomewindDialog(QDialog):
    """Shown when no Homewind answered. Search again, or type an IP or hostname."""

    def __init__(self, detail: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Homewind not found")
        self.setMinimumWidth(420)
        self.action = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(12)
        text = QLabel(
            "No Homewind answered on this network. Set up Homewind's Wi-Fi first, "
            "then search again or enter its IP address or hostname."
        )
        text.setWordWrap(True)
        layout.addWidget(text)
        if detail:
            err = QLabel(detail)
            err.setObjectName("error")
            err.setWordWrap(True)
            layout.addWidget(err)
        self.input = QLineEdit()
        self.input.setPlaceholderText("IP address or hostname")
        self.input.returnPressed.connect(self._use)
        layout.addWidget(self.input)
        row = QHBoxLayout()
        search = QPushButton("Search for Homewind")
        search.clicked.connect(self._search)
        use = QPushButton("Use this address")
        use.setObjectName("primary")
        use.clicked.connect(self._use)
        cancel = QPushButton("Cancel")
        cancel.setObjectName("link")
        cancel.clicked.connect(self.reject)
        row.addWidget(search)
        row.addWidget(use)
        row.addWidget(cancel)
        layout.addLayout(row)

    def _search(self) -> None:
        self.action = "search"
        self.accept()

    def _use(self) -> None:
        if not self.input.text().strip():
            self.input.setFocus()
            return
        self.action = "use"
        self.accept()


class ChooseHomewindDialog(QDialog):
    def __init__(self, devices: List[HomewindDevice], parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Choose a Homewind")
        self.setMinimumWidth(420)
        self._devices = devices
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(12)
        text = QLabel("More than one Homewind is on this network.")
        text.setWordWrap(True)
        layout.addWidget(text)
        self.list = QListWidget()
        for device in devices:
            QListWidgetItem(device.label, self.list)
        self.list.setCurrentRow(0)
        self.list.itemDoubleClicked.connect(self.accept)
        layout.addWidget(self.list)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def chosen(self) -> Optional[HomewindDevice]:
        row = self.list.currentRow()
        if row < 0:
            return None
        return self._devices[row]


class _Bg(QObject):
    """Runs one blocking Homewind call off the UI thread."""

    done = Signal(object)
    failed = Signal(str)
    status = Signal(str)

    def __init__(self, work) -> None:
        super().__init__()
        self._work = work

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        try:
            # A tuple so a missed Homewind (None) still crosses the thread boundary.
            self.done.emit((self._work(),))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(_safe_message(exc))


def _safe_message(exc: BaseException) -> str:
    """Text for the UI. Only our own messages pass through; others could hold a URL."""
    if isinstance(exc, (HomewindError, PermissionError, Cancelled)):
        return str(exc)
    if str(exc) in (NO_CONNECTION, SESSION_ENDED):
        return str(exc)
    if isinstance(exc, (requests.exceptions.RequestException, ConnectionError, OSError)):
        return NO_CONNECTION
    return f"Something went wrong ({type(exc).__name__}). Try again."


def _current_fan_type(device: HomewindDevice) -> str:
    """``fan_type`` of the Homewind; waits while it still starts (``unknown`` or 503)."""
    # Not reachable at all: fail fast, the caller searches again.
    return wait_for_fan_type(device, retry_unreachable=False)


def _homewind_line(text: str, name: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(True)
    return label


def _usable_for_xiaomi(device: HomewindDevice) -> bool:
    # "unknown" = still starting; the brand check before adding waits for it.
    return device.brand in (FAN_TYPE_XIAOMI, FAN_TYPE_NONE, "unknown")


def _homewind_settings() -> QSettings:
    return QSettings("Homewind", "Token Extractor")


def load_saved_homewind() -> Optional[tuple]:
    settings = _homewind_settings()
    host = settings.value("homewind/host", "")
    if not isinstance(host, str) or not host:
        return None
    hostname = settings.value("homewind/hostname", "") or ""
    address = settings.value("homewind/address", "") or ""
    return host, str(hostname), str(address)


def save_homewind(device: HomewindDevice) -> None:
    settings = _homewind_settings()
    settings.setValue("homewind/host", device.host)
    settings.setValue("homewind/hostname", device.hostname)
    settings.setValue("homewind/address", device.address)


def forget_homewind() -> None:
    settings = _homewind_settings()
    settings.remove("homewind/host")
    settings.remove("homewind/hostname")
    settings.remove("homewind/address")


# ----------------------------------------------------------------------------
# Main window
# ----------------------------------------------------------------------------
class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Homewind Token Extractor")
        self.resize(860, 640)
        self.setMinimumSize(560, 560)
        self._worker: Optional[Worker] = None
        self._retired: List[Worker] = []  # cancelled workers stay referenced until their thread ends
        self._cards: List[FanCard] = []
        self._add_card: Optional[FanCard] = None
        self._bg: Optional[_Bg] = None
        self._add_phase = ""
        self._connector = None
        self._reload: Optional[_Bg] = None
        self._homewinds: List[HomewindDevice] = []
        self._scan: Optional[_Bg] = None
        self._held: List[QObject] = []  # cancelled background jobs stay referenced until their thread ends
        self._add_device: Optional[HomewindDevice] = None
        self._add_seq = 0
        self._xiaomi_blocked = False

        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)
        self.start_page = self._build_start()
        self.login_page = self._build_login()
        self.busy_page = self._build_busy()
        self.fans_page = self._build_fans()
        for page in (self.start_page, self.login_page, self.busy_page, self.fans_page):
            page.setObjectName("page")
            self.stack.addWidget(page)
        self.stack.setCurrentWidget(self.start_page)
        # Search right away; on macOS this is what triggers the local-network question.
        QTimer.singleShot(0, self._scan_homewinds)

    # -- start: Homewinds on the network and the two brands ------------------
    def _build_start(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        page_layout.addWidget(scroll)
        content = QWidget()
        scroll.setWidget(content)
        outer = QVBoxLayout(content)
        outer.setContentsMargins(24, 32, 24, 24)
        outer.setSpacing(16)
        title = QLabel("Homewind Token Extractor")
        title.setObjectName("title")
        title.setAlignment(Qt.AlignHCenter)
        outer.addWidget(title)
        sub = QLabel("Choose the brand of your fans. Each Homewind works with one brand.")
        sub.setObjectName("subtitle")
        sub.setAlignment(Qt.AlignHCenter)
        sub.setWordWrap(True)
        outer.addWidget(sub)

        band = QHBoxLayout()
        band.addStretch(1)
        self.start_status = QLabel("")
        self.start_status.setObjectName("muted")
        band.addWidget(self.start_status)
        self.start_find_btn = QPushButton(FIND_LABEL)
        self.start_find_btn.setObjectName("findBtn")
        self.start_find_btn.setIcon(icon(_ICON_SEARCH, INK))
        self.start_find_btn.setIconSize(QSize(16, 16))
        self.start_find_btn.setCursor(Qt.PointingHandCursor)
        self.start_find_btn.clicked.connect(self._scan_homewinds)
        band.addWidget(self.start_find_btn)
        band.addStretch(1)
        outer.addLayout(band)
        self.start_error = QLabel("")
        self.start_error.setObjectName("error")
        self.start_error.setAlignment(Qt.AlignHCenter)
        self.start_error.setWordWrap(True)
        self.start_error.hide()
        outer.addWidget(self.start_error)

        tiles = QHBoxLayout()
        tiles.setSpacing(16)
        tiles.addStretch(1)
        self.brand_lists = {}
        self.brand_notes = {}
        for brand, name, text, enabled, label in (
            (FAN_TYPE_XIAOMI, "Xiaomi", "Xiaomi and Smartmi fans from Xiaomi Home.", True, "Sign in with Xiaomi Home"),
            (FAN_TYPE_DYSON, "Dyson", "Dyson Purifier Cool, Hot+Cool and Humidify+Cool.", DYSON_ENABLED, "Coming soon"),
        ):
            tile = QFrame()
            tile.setObjectName("brandTile")
            tile.setMinimumWidth(220)
            tile.setMaximumWidth(300)
            box = QVBoxLayout(tile)
            box.setContentsMargins(20, 20, 20, 20)
            box.setSpacing(10)
            head = QLabel(name)
            head.setObjectName("brandName")
            box.addWidget(head)
            desc = QLabel(text)
            desc.setObjectName("subtitle")
            desc.setWordWrap(True)
            box.addWidget(desc)
            button = QPushButton(label)
            button.setObjectName("cta")
            button.setEnabled(enabled)
            button.setCursor(Qt.PointingHandCursor)
            if brand == FAN_TYPE_XIAOMI:
                button.clicked.connect(self._open_xiaomi)
                self.xiaomi_btn = button
            box.addWidget(button)
            caption = QLabel("Homewind on this network")
            caption.setObjectName("muted")
            box.addSpacing(4)
            box.addWidget(caption)
            lines = QVBoxLayout()
            lines.setSpacing(4)
            box.addLayout(lines)
            note = QLabel("")
            note.setObjectName("muted")
            note.setWordWrap(True)
            note.hide()
            box.addWidget(note)
            box.addStretch(1)
            self.brand_lists[brand] = lines
            self.brand_notes[brand] = note
            tiles.addWidget(tile)
        tiles.addStretch(1)
        outer.addLayout(tiles)

        note = QLabel(NETWORK_NOTE)
        note.setObjectName("muted")
        note.setAlignment(Qt.AlignHCenter)
        note.setWordWrap(True)
        outer.addWidget(note)
        outer.addStretch(1)
        return page

    def _open_xiaomi(self) -> None:
        self._set_error("")
        self.start_error.hide()
        self.stack.setCurrentWidget(self.login_page)

    def _back_to_start(self) -> None:
        self._set_error("")
        self.stack.setCurrentWidget(self.start_page)

    def _render_brand_homewinds(self) -> None:
        """Under each brand tile: the Homewinds set to that brand, and free ones."""
        for brand, lines in self.brand_lists.items():
            while lines.count():
                item = lines.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.setParent(None)
                    widget.deleteLater()
            matching = [d for d in self._homewinds if d.brand == brand]
            free = [d for d in self._homewinds if d.brand == FAN_TYPE_NONE]
            starting = [d for d in self._homewinds if d.brand == "unknown"]
            for device in matching:
                lines.addWidget(_homewind_line(device.label, "homewindLine"))
            for device in free:
                lines.addWidget(_homewind_line(f"{device.label} · no brand set yet", "homewindLine"))
            for device in starting:
                lines.addWidget(_homewind_line(f"{device.label} · starting", "homewindLineOff"))
            if brand == FAN_TYPE_XIAOMI:
                for device in [d for d in self._homewinds if d.brand == "other"]:
                    lines.addWidget(_homewind_line(f"{device.label} · other brand ({device.fan_type})", "homewindLineOff"))
            others = [d for d in self._homewinds if d.brand not in (brand, FAN_TYPE_NONE, "unknown")]
            note = self.brand_notes[brand]
            if not matching and not free and others and (brand == FAN_TYPE_XIAOMI or DYSON_ENABLED):
                note.setText(
                    "Your Homewind is set to another brand. You can still copy tokens; to add these "
                    "fans, run Fan Reset in Homewind (this removes its fans) and choose this brand."
                )
                note.show()
            else:
                note.hide()
            if not self._homewinds:
                lines.addWidget(_homewind_line("None found", "homewindLineOff"))

    # -- login ---------------------------------------------------------------
    def _build_login(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setAlignment(Qt.AlignCenter)
        box = QWidget()
        # Room for "Homewind Token Extractor" in Outfit Black 28 px (about 361 px) plus the layout margins.
        box.setFixedWidth(400)
        layout = QVBoxLayout(box)
        layout.setSpacing(12)

        title = QLabel("Homewind Token Extractor")
        title.setObjectName("title")
        layout.addWidget(title)
        sub = QLabel("Sign in with your Xiaomi Home account to read the tokens of your fans.")
        sub.setObjectName("subtitle")
        sub.setWordWrap(True)
        layout.addWidget(sub)
        layout.addSpacing(8)

        bar = QFrame()
        bar.setObjectName("segmentBar")
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(4, 4, 4, 4)
        self.seg_group = QButtonGroup(self)
        for index, text in enumerate(("Email", "QR code")):
            btn = QPushButton(text)
            btn.setObjectName("segment")
            btn.setCheckable(True)
            btn.setChecked(index == 0)
            self.seg_group.addButton(btn, index)
            bar_layout.addWidget(btn)
        layout.addWidget(bar)

        self.login_stack = QStackedWidget()
        # email
        email_page = QWidget()
        el = QVBoxLayout(email_page)
        el.setContentsMargins(0, 8, 0, 0)
        el.setSpacing(12)
        self.email = QLineEdit()
        self.email.setPlaceholderText("Email, phone or Xiaomi ID")
        self.password = QLineEdit()
        self.password.setPlaceholderText("Password")
        self.password.setEchoMode(QLineEdit.Password)
        self.email.returnPressed.connect(self.password.setFocus)
        self.password.returnPressed.connect(self._sign_in_password)
        self.sign_in_btn = QPushButton("Sign in")
        self.sign_in_btn.setObjectName("cta")
        self.sign_in_btn.clicked.connect(self._sign_in_password)
        el.addWidget(self.email)
        el.addWidget(self.password)
        el.addWidget(self.sign_in_btn)
        # qr
        qr_page = QWidget()
        ql = QVBoxLayout(qr_page)
        ql.setContentsMargins(0, 8, 0, 0)
        ql.setSpacing(12)
        qr_hint = QLabel("Open Xiaomi Home on your phone, tap the scan icon and scan the code.")
        qr_hint.setObjectName("muted")
        qr_hint.setWordWrap(True)
        self.qr_btn = QPushButton("Show QR code")
        self.qr_btn.setObjectName("cta")
        self.qr_btn.clicked.connect(self._sign_in_qr)
        ql.addWidget(qr_hint)
        ql.addWidget(self.qr_btn)
        self.login_stack.addWidget(email_page)
        self.login_stack.addWidget(qr_page)
        self.seg_group.idClicked.connect(self._on_segment)
        self.login_stack.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        layout.addWidget(self.login_stack)

        self.login_error = QLabel("")
        self.login_error.setObjectName("error")
        self.login_error.setWordWrap(True)
        self.login_error.hide()
        layout.addWidget(self.login_error)

        privacy = QLabel("Your sign-in goes straight to Xiaomi. The password is not stored.")
        privacy.setObjectName("muted")
        privacy.setWordWrap(True)
        layout.addWidget(privacy)
        back = QPushButton("Back")
        back.setObjectName("link")
        back.setCursor(Qt.PointingHandCursor)
        back.clicked.connect(self._back_to_start)
        layout.addWidget(back, alignment=Qt.AlignLeft)
        outer.addWidget(box)
        return page

    def _set_error(self, text: str) -> None:
        self.login_error.setText(text)
        self.login_error.setVisible(bool(text))

    def _on_segment(self, index: int) -> None:
        self.login_stack.setCurrentIndex(index)
        self._set_error("")

    # -- busy / qr -----------------------------------------------------------
    def _build_busy(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setAlignment(Qt.AlignCenter)
        layout.setSpacing(16)
        self.busy_label = QLabel("Signing in …")
        self.busy_label.setObjectName("busyTitle")
        self.busy_label.setAlignment(Qt.AlignCenter)
        self.qr_image = QLabel()
        self.qr_image.setAlignment(Qt.AlignCenter)
        self.busy_hint = QLabel("")
        self.busy_hint.setObjectName("muted")
        self.busy_hint.setAlignment(Qt.AlignCenter)
        cancel = QPushButton("Cancel")
        cancel.setObjectName("link")
        cancel.clicked.connect(self._cancel)
        layout.addWidget(self.busy_label)
        layout.addWidget(self.qr_image)
        layout.addWidget(self.busy_hint)
        layout.addWidget(cancel, alignment=Qt.AlignCenter)
        return page

    # -- fans ----------------------------------------------------------------
    def _build_fans(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 32, 32, 24)
        layout.setSpacing(16)
        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(4)
        title = QLabel("Your fans")
        title.setObjectName("title")
        title.setAlignment(Qt.AlignHCenter)
        self.fans_sub = QLabel("")
        self.fans_sub.setObjectName("subtitle")
        self.fans_sub.setAlignment(Qt.AlignHCenter)
        self.fans_sub.setWordWrap(True)
        titles.addWidget(title)
        titles.addWidget(self.fans_sub)
        self.fans_error = QLabel("")
        self.fans_error.setObjectName("error")
        self.fans_error.setAlignment(Qt.AlignHCenter)
        self.fans_error.setWordWrap(True)
        self.fans_error.hide()
        titles.addWidget(self.fans_error)
        self.reload_btn = QPushButton()
        self.reload_btn.setObjectName("iconBtn")
        self.reload_btn.setIcon(icon(_ICON_RELOAD, SECONDARY))
        self.reload_btn.setIconSize(QSize(18, 18))
        self.reload_btn.setCursor(Qt.PointingHandCursor)
        self.reload_btn.setToolTip("Reload fans")
        self.reload_btn.setAccessibleName("Reload fans")
        self.reload_btn.clicked.connect(self._reload_fans)
        sign_out = QPushButton()
        sign_out.setObjectName("iconBtn")
        sign_out.setIcon(icon(_ICON_SIGN_OUT, SECONDARY))
        sign_out.setIconSize(QSize(18, 18))
        sign_out.setCursor(Qt.PointingHandCursor)
        sign_out.setToolTip("Sign out")
        sign_out.setAccessibleName("Sign out")
        sign_out.clicked.connect(self._sign_out)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addWidget(self.reload_btn)
        actions.addWidget(sign_out)
        # Same width on the left keeps the headline centered in the window, not beside the buttons.
        balance = QWidget()
        balance.setFixedWidth(38 + 8 + 38)
        head.addWidget(balance)
        head.addLayout(titles, 1)
        head.addLayout(actions)
        layout.addLayout(head)

        band = QHBoxLayout()
        band.setSpacing(8)
        band.addStretch(1)
        self.homewind_status = QLabel("")
        self.homewind_status.setObjectName("muted")
        band.addWidget(self.homewind_status)
        self._chips = QHBoxLayout()
        self._chips.setSpacing(8)
        self._chip_group = QButtonGroup(self)
        self._chip_group.setExclusive(True)
        band.addLayout(self._chips)
        self.find_btn = QPushButton(FIND_LABEL)
        self.find_btn.setObjectName("findBtn")
        self.find_btn.setIcon(icon(_ICON_SEARCH, INK))
        self.find_btn.setIconSize(QSize(16, 16))
        self.find_btn.setCursor(Qt.PointingHandCursor)
        self.find_btn.setToolTip("Look on your home network for Homewind")
        self.find_btn.clicked.connect(self._scan_homewinds)
        band.addWidget(self.find_btn)
        band.addStretch(1)
        layout.addLayout(band)
        layout.addSpacing(8)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.grid_host = QWidget()
        self.grid_host.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        self.rows = QVBoxLayout(self.grid_host)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(FanCard.GAP)
        self.rows.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        self.scroll.setWidget(self.grid_host)
        self._layout_sig: Optional[tuple] = None
        layout.addWidget(self.scroll, 1)

        self.empty = QLabel(
            "No fan that Homewind supports was found in this account.<br>"
            f"Your fan is missing? <a href='{ISSUES_URL}'>Open an issue</a> with the model name."
        )
        self.empty.setObjectName("muted")
        self.empty.setOpenExternalLinks(True)
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.empty, 1)
        return page

    def show_fans(self, fans: List[Fan]) -> None:
        self._drop_cards()
        for fan in fans:
            card = FanCard(fan)
            card.add_btn.clicked.connect(lambda _checked=False, c=card: self._add_fan(c))
            self._cards.append(card)
        self.empty.setVisible(not fans)
        self.scroll.setVisible(bool(fans))
        if fans:
            n = len(fans)
            self.fans_sub.setText(
                f"{n} fan{'s' if n != 1 else ''} Homewind can control. "
                "Add a fan to a Homewind on your home network, or copy the token."
            )
        else:
            self.fans_sub.setText("")
        self._layout_cards()
        self.fans_error.hide()
        self.reload_btn.setEnabled(self._add_card is None)
        self._set_add_enabled(self._add_card is None)
        self.stack.setCurrentWidget(self.fans_page)

    def _scan_homewinds(self) -> None:
        if self._scan is not None or self._add_card is not None:
            return
        self.find_btn.setEnabled(False)
        self.find_btn.setText("\u2002Searching …")
        self.start_find_btn.setEnabled(False)
        self.start_find_btn.setText("\u2002Searching …")
        self.start_status.setText("Looking for Homewind …")
        if not self._homewinds:
            self.homewind_status.setText("Looking for Homewind …")
            self.homewind_status.show()
        bg = _Bg(discover)
        bg.done.connect(self._on_scan_done)
        bg.failed.connect(self._on_scan_failed)
        self._scan = bg
        self._set_add_enabled(True)  # off while the search runs; one search at a time
        bg.start()

    def _on_scan_done(self, payload: object) -> None:
        if self.sender() is not self._scan:
            return
        self._scan = None
        self._show_homewinds(list(payload[0] or []))

    def _on_scan_failed(self, message: str) -> None:
        if self.sender() is not self._scan:
            return
        self._scan = None
        self._clear_homewind_chips()
        self._homewinds = []
        self.homewind_status.setText(message or "No Homewind found on this network.")
        self.homewind_status.show()
        self._restore_find_btn()
        self._xiaomi_blocked = False
        self._render_brand_homewinds()
        self._set_add_enabled(self._add_card is None)

    def _show_homewinds(self, devices: List[HomewindDevice], select_host: str = "") -> None:
        previous = self._selected_homewind()
        self._clear_homewind_chips()
        self._homewinds = devices
        self._restore_find_btn()
        self._render_brand_homewinds()
        usable = [d for d in devices if _usable_for_xiaomi(d)]
        # Homewinds found, but all set to another brand: tokens can be copied, not added.
        self._xiaomi_blocked = bool(devices) and not usable
        self._set_add_enabled(self._add_card is None)
        if not devices:
            self.homewind_status.setText("No Homewind found on this network.")
            self.homewind_status.show()
            return
        if not usable:
            self.homewind_status.setText(SET_TO_DYSON)
            self.homewind_status.show()
            return
        self.homewind_status.hide()
        saved = load_saved_homewind()
        prefer = select_host or (previous.host if previous is not None else (saved[0] if saved else ""))
        chosen: Optional[QPushButton] = None
        only: Optional[QPushButton] = None
        for index, device in enumerate(devices):
            if not _usable_for_xiaomi(device):
                continue
            chip = QPushButton(device.label)
            chip.setObjectName("homewindChip")
            chip.setMaximumWidth(240)
            chip.setCheckable(True)
            chip.setCursor(Qt.PointingHandCursor)
            chip.setToolTip(f"{device.label}\nAdd fans to this Homewind")
            chip.setProperty("index", index)
            self._chip_group.addButton(chip)
            self._chips.addWidget(chip)
            if only is None:
                only = chip
            if device.host == prefer:
                chosen = chip
        if chosen is None and len(usable) == 1:
            chosen = only
        if chosen is not None:
            chosen.setChecked(True)

    def _clear_homewind_chips(self) -> None:
        for button in list(self._chip_group.buttons()):
            self._chip_group.removeButton(button)
            button.setParent(None)
            button.deleteLater()

    def _restore_find_btn(self) -> None:
        self.find_btn.setText(FIND_LABEL)
        self.find_btn.setEnabled(self._add_card is None)
        self.start_find_btn.setText(FIND_LABEL)
        self.start_find_btn.setEnabled(True)
        n = len(self._homewinds)
        self.start_status.setText(f"{n} Homewind found" if n == 1 else (f"{n} Homewinds found" if n else "No Homewind found"))

    def _selected_homewind(self) -> Optional[HomewindDevice]:
        button = self._chip_group.checkedButton()
        if button is None:
            return None
        try:
            index = int(button.property("index"))
        except (TypeError, ValueError):
            return None
        if 0 <= index < len(self._homewinds):
            return self._homewinds[index]
        return None

    def _drop_cards(self) -> None:
        for card in self._cards:
            card.setParent(None)
            card.deleteLater()
        self._cards = []
        # New cards can reuse the ids of freed ones, so the old signature must not match them.
        self._layout_sig = None

    def _column_count(self) -> int:
        available = self.scroll.viewport().width()
        if available <= 0:
            available = max(self.width() - 64, FanCard.WIDTH)
        cols = min(FanCard.COLUMNS, len(self._cards))
        while cols > 1 and cols * FanCard.WIDTH + (cols - 1) * FanCard.GAP > available:
            cols -= 1
        return max(1, cols)

    def _clear_fan_rows(self) -> None:
        for card in self._cards:
            card.setParent(self.grid_host)
        while self.rows.count():
            item = self.rows.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _layout_cards(self) -> None:
        if not self._cards:
            self._clear_fan_rows()
            self._layout_sig = None
            self.grid_host.setMinimumHeight(0)
            return
        cols = self._column_count()
        signature = (cols, tuple(id(card) for card in self._cards))
        if signature == self._layout_sig:
            return
        self._clear_fan_rows()
        for start in range(0, len(self._cards), cols):
            row = QWidget()
            boxes = QHBoxLayout(row)
            boxes.setContentsMargins(0, 0, 0, 0)
            boxes.setSpacing(FanCard.GAP)
            boxes.addStretch(1)
            for card in self._cards[start:start + cols]:
                boxes.addWidget(card, 0, Qt.AlignTop)
                # Reparenting hides a card; hidden cards count as 0 px in the height below.
                card.show()
            boxes.addStretch(1)
            self.rows.addWidget(row)
            row.show()
        self.rows.addStretch(1)
        self.rows.activate()
        self._layout_sig = signature
        self.grid_host.setMinimumHeight(self.rows.totalSizeHint().height())
        self.grid_host.updateGeometry()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._layout_cards()

    # -- add to homewind -----------------------------------------------------
    def _add_fan(self, card: FanCard) -> None:
        if self._add_card is not None:
            return
        self._add_card = card
        card.show_adding()
        self._set_add_enabled(False)
        chosen = self._selected_homewind()
        if chosen is not None:
            self._send(chosen)
            return
        usable = [d for d in self._homewinds if _usable_for_xiaomi(d)]
        if len(usable) > 1:
            dialog = ChooseHomewindDialog(usable, self)
            if dialog.exec() == QDialog.Accepted and dialog.chosen():
                self._send(dialog.chosen())
            else:
                self._stop_add()
            return
        if len(usable) == 1:
            self._send(usable[0])
            return
        saved = load_saved_homewind()
        if saved:
            host, hostname, address = saved
            self._run("saved", lambda: probe(host, hostname=hostname, address=address))
        else:
            self._discover()

    def _discover(self) -> None:
        self._run("discover", discover)

    def _run(self, phase: str, work, ref: Optional[list] = None) -> None:
        self._add_phase = phase
        bg = _Bg(work)
        if ref is not None:
            ref.append(bg)
        bg.done.connect(self._on_bg_done)
        bg.failed.connect(self._on_bg_failed)
        bg.status.connect(self._on_bg_status)
        self._bg = bg  # keep the QObject alive until the thread emits
        bg.start()

    def _on_bg_done(self, payload: object) -> None:
        # A search started earlier can finish after Sign out or a new click. Ignore it.
        if self.sender() is not self._bg or not self._card_alive():
            return
        result = payload[0]
        phase = self._add_phase
        if phase == "saved":
            if isinstance(result, HomewindDevice) and _usable_for_xiaomi(result):
                self._send(result)
            else:
                if isinstance(result, HomewindDevice):
                    forget_homewind()  # set to another brand by now; do not try it again
                self._discover()
        elif phase == "discover":
            found = list(result or [])
            self._show_homewinds(found)
            devices = [d for d in found if _usable_for_xiaomi(d)]
            if found and not devices:
                self._add_card.show_add_error(SET_TO_DYSON)
                self._add_card = None
                self._set_add_enabled(True)
            elif not devices:
                self._ask_for_homewind("")
            elif len(devices) == 1:
                self._send(devices[0])
            else:
                dialog = ChooseHomewindDialog(devices, self)
                chosen = dialog.chosen() if dialog.exec() == QDialog.Accepted else None
                if chosen is not None:
                    self._show_homewinds(found, select_host=chosen.host)
                    self._send(chosen)
                else:
                    self._stop_add()
        elif phase == "manual":
            if isinstance(result, HomewindDevice):
                known = [device for device in self._homewinds if device.host != result.host]
                self._show_homewinds(known + [result], select_host=result.host)
                self._send(result)
            else:
                self._ask_for_homewind(UNREACHABLE)
        elif phase == "check":
            self._on_fan_type(result)
        elif phase == "add":
            self._add_card.show_added()
            self._add_card = None
            self._set_add_enabled(True)

    def _on_bg_status(self, text: str) -> None:
        if self.sender() is not self._bg or not self._card_alive():
            return
        self._add_card.show_add_status(text)

    def _on_bg_failed(self, message: str) -> None:
        if self.sender() is not self._bg or not self._card_alive():
            return
        phase = self._add_phase
        if phase in ("check", "add") and message == UNREACHABLE:
            forget_homewind()
            self._add_card.show_add_error(message)
            self._add_card.show_adding(keep_error=True)
            self._discover()
            return
        if phase in ("discover", "saved"):
            self._ask_for_homewind(message if phase == "discover" else "")
            return
        if phase == "manual":
            self._ask_for_homewind(message or UNREACHABLE)
            return
        self._add_card.show_add_error(message)
        self._add_card = None
        self._set_add_enabled(True)

    def _send(self, device: HomewindDevice) -> None:
        self._add_device = device
        self._run("check", lambda: _current_fan_type(device))

    def _add_token(self, device: HomewindDevice, set_xiaomi: bool = False) -> None:
        token = self._add_card.fan.token
        seq = self._add_seq
        bg_ref: list = []

        def work() -> None:
            add_xiaomi(
                device,
                token,
                set_type=set_xiaomi,
                cancelled=lambda: seq != self._add_seq,
                status=lambda text: bg_ref[0].status.emit(text),
            )

        self._run("add", work, bg_ref)

    def _on_fan_type(self, kind: str) -> None:
        device = self._add_device
        if xiaomi_allowed(kind):
            save_homewind(device)  # only a Homewind that takes Xiaomi fans is remembered
            self._add_token(device)
            return
        if kind == FAN_TYPE_NONE:
            answer = QMessageBox.question(
                self,
                "Set Homewind to Xiaomi?",
                "This Homewind has no fan brand set yet.\n\n"
                "Set it to Xiaomi fans? Homewind restarts once; this can take up to a minute. "
                "To switch brands later, run Fan Reset in Homewind; that removes all fans.",
                QMessageBox.Yes | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )
            if answer != QMessageBox.Yes or not self._card_alive():
                self._stop_add()
                return
            save_homewind(device)
            self._add_token(device, set_xiaomi=True)
            return
        message = SET_TO_DYSON if kind == FAN_TYPE_DYSON else "Homewind reports an unknown fan brand"
        self._add_card.show_add_error(message)
        self._add_card = None
        self._set_add_enabled(True)

    def _ask_for_homewind(self, detail: str) -> None:
        if not self._card_alive():
            return
        dialog = FindHomewindDialog(detail, self)
        if dialog.exec() != QDialog.Accepted:
            self._stop_add()
            return
        if dialog.action == "search":
            self._add_card.show_adding()
            self._discover()
            return
        host = dialog.input.text().strip()
        self._add_card.show_adding()
        self._run("manual", lambda: probe(host))

    def _stop_add(self) -> None:
        if self._add_card is not None:
            self._add_card.reset_add()
        self._add_card = None
        self._add_device = None
        self._add_seq += 1
        self._set_add_enabled(True)

    def _card_alive(self) -> bool:
        return self._add_card is not None and self._add_card in self._cards

    def _set_add_enabled(self, enabled: bool) -> None:
        self.reload_btn.setEnabled(enabled and self._reload is None)
        self.find_btn.setEnabled(enabled and self._scan is None)
        for card in self._cards:
            if card is self._add_card and not enabled:
                continue
            card.add_btn.setEnabled(enabled and not self._xiaomi_blocked and self._scan is None)
            if self._xiaomi_blocked:
                card.add_btn.setToolTip(SET_TO_DYSON)
            elif self._scan is not None:
                card.add_btn.setToolTip("Searching for Homewind …")
            else:
                card.add_btn.setToolTip("")
        self.start_find_btn.setEnabled(enabled and self._scan is None)

    # -- flow ----------------------------------------------------------------
    def _sign_in_password(self) -> None:
        email, password = self.email.text().strip(), self.password.text()
        if not email or not password:
            self._set_error("Enter email and password")
            return
        self._start(Worker("password", email, password), "Signing in …", "")

    def _sign_in_qr(self) -> None:
        self._start(Worker("qr"), "Loading QR code …", "")

    def _start(self, worker: Worker, label: str, hint: str) -> None:
        self._set_error("")
        self.qr_image.clear()
        self.qr_image.hide()
        self.busy_label.setText(label)
        self.busy_hint.setText(hint)
        self.stack.setCurrentWidget(self.busy_page)
        worker.status.connect(self._on_status)
        worker.qr.connect(self._on_qr)
        worker.captcha.connect(self._on_captcha)
        worker.twofactor.connect(self._on_twofactor)
        worker.done.connect(self._on_fans_ready)
        worker.failed.connect(self._on_failed)
        self._worker = worker
        worker.start()

    def _current(self) -> bool:
        """True when the signal comes from the sign-in or reload that the window still waits for."""
        sender = self.sender()
        return sender is not None and sender in (self._worker, self._reload)

    def _on_status(self, text: str) -> None:
        if not self._current():
            return
        self.qr_image.hide()
        self.busy_label.setText(text)
        self.busy_hint.setText("")

    def _on_qr(self, image: bytes) -> None:
        if not self._current():
            return
        pix = QPixmap()
        pix.loadFromData(image)
        self.qr_image.setPixmap(pix.scaled(QSize(260, 260), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.qr_image.show()
        self.busy_label.setText("Scan with Xiaomi Home")
        self.busy_hint.setText("Then confirm the sign-in on your phone.")

    def _on_captcha(self, image: bytes, future: _Future) -> None:
        if not self._current():
            future.set(None)
            return
        dlg = CodeDialog("Security check", "Enter the characters shown (case-sensitive).", "Characters", image, self)
        future.set(dlg.input.text().strip() if dlg.exec() == QDialog.Accepted else None)

    def _on_twofactor(self, _prompt: str, future: _Future) -> None:
        if not self._current():
            future.set(None)
            return
        dlg = CodeDialog("Check your email", "Xiaomi sent a code to your email address.", "Code", None, self)
        future.set(dlg.input.text().strip() if dlg.exec() == QDialog.Accepted else None)

    def _on_fans_ready(self, fans: list) -> None:
        worker = self.sender()
        if worker is None or worker is not self._worker:
            return
        if worker.connector is not None:
            self._connector = worker.connector
        self.show_fans(fans)
        self._scan_homewinds()

    def _reload_fans(self) -> None:
        if self._connector is None or self._reload is not None or self._add_card is not None:
            return
        connector = self._connector
        self.reload_btn.setEnabled(False)
        self.qr_image.clear()
        self.qr_image.hide()
        self.busy_label.setText("Looking for your fans …")
        self.busy_hint.setText("")
        self.stack.setCurrentWidget(self.busy_page)
        bg = _Bg(lambda: collect_fans(connector, load_catalog(), log=bg.status.emit))
        bg.status.connect(self._on_status)
        bg.done.connect(self._on_reload_done)
        bg.failed.connect(self._on_reload_failed)
        self._reload = bg
        bg.start()

    def _on_reload_done(self, payload: object) -> None:
        if self.sender() is not self._reload:
            return
        self._reload = None
        self.show_fans(list(payload[0] or []))

    def _on_reload_failed(self, message: str) -> None:
        if self.sender() is not self._reload:
            return
        self._reload = None
        if message == SESSION_ENDED:
            self._sign_out()
            self.start_error.setText(message)
            self.start_error.show()
            return
        self.reload_btn.setEnabled(self._add_card is None)
        self.fans_error.setText(message)
        self.fans_error.show()
        self.stack.setCurrentWidget(self.fans_page)

    def _on_failed(self, message: str) -> None:
        if self.sender() is not self._worker:
            return
        self._set_error(message)
        self.stack.setCurrentWidget(self.login_page)

    def _cancel(self) -> None:
        if self._reload is not None:
            self._held.append(self._reload)
            self._reload = None
            self.reload_btn.setEnabled(True)
            self.stack.setCurrentWidget(self.fans_page)
            return
        self._retire_worker()
        self.stack.setCurrentWidget(self.login_page)

    def _retire_worker(self) -> None:
        if self._worker:
            self._worker.cancelled = True
            self._retired.append(self._worker)
            self._worker = None

    def closeEvent(self, event) -> None:  # noqa: N802
        self._add_seq += 1  # a running add stops before it sends the token
        super().closeEvent(event)

    def _sign_out(self) -> None:
        self._retire_worker()
        if self._reload is not None:
            self._held.append(self._reload)
            self._reload = None
        self._connector = None
        self._add_card = None
        self._add_device = None
        self._add_seq += 1  # a running add sees this and stops before sending the token
        if self._scan is not None:
            self._held.append(self._scan)
            self._scan = None
        self._clear_homewind_chips()
        self._homewinds = []
        self.homewind_status.setText("")
        self._restore_find_btn()
        self.password.clear()
        self._drop_cards()
        self._layout_cards()
        self.stack.setCurrentWidget(self.start_page)
        self._scan_homewinds()


def load_fonts() -> None:
    for path in sorted((ASSETS_DIR / "fonts").glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(path))


def run() -> None:
    quiet_http_logs()
    app = QApplication(sys.argv)
    app.setApplicationName("Homewind Token Extractor")
    app.setApplicationVersion(__version__)
    # The window icon is also the Dock icon on macOS, so it needs the padded, rounded Mac shape.
    icon = ASSETS_DIR / ("icon.png" if sys.platform == "darwin" else "icon.ico")
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))
    load_fonts()
    app.setStyleSheet(STYLE)
    app.aboutToQuit.connect(clear_copied_secret)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    run()
