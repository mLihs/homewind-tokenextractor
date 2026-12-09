"""Homewind Dyson Check — sign in, pick a fan, see if it accepts Homewind's commands."""

from __future__ import annotations

import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QFontDatabase, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

try:
    from . import __version__
    from .cloud import DysonClient, DysonCloudError, DysonDevice
    from .discover import find_fans, is_lan_ipv4
    from .runner import Report, run_check
except ImportError:  # PyInstaller runs this file as a script
    from homewind_dysoncheck import __version__
    from homewind_dysoncheck.cloud import DysonClient, DysonCloudError, DysonDevice
    from homewind_dysoncheck.discover import find_fans, is_lan_ipv4
    from homewind_dysoncheck.runner import Report, run_check

INK = "#132237"
INK_HOVER = "#22344D"
SECONDARY = "#516682"
MUTED = "#66768D"
PINK = "#F00F66"
OFFLINE = "#8D9EB9"

STYLE = f"""
QWidget {{ font-family: Inter; font-size: 14px; color: {INK}; }}
QMainWindow, QWidget#page {{ background: #EEF2FA; }}
QLabel#title {{ font-family: Outfit; font-size: 28px; font-weight: 900; }}
QLabel#subtitle {{ color: {SECONDARY}; font-size: 14px; }}
QLabel#muted {{ color: {MUTED}; font-size: 13px; }}
QLabel#error {{ color: #D70054; font-size: 13px; }}
QLabel#heat {{ background: #FFF5F9; color: #D70054; border: 1px solid #F7A3C2; border-radius: 8px; padding: 8px 12px; }}
QLabel#safe {{ background: #E8F8EF; color: #0B5D33; border: 1px solid #9ED9B8; border-radius: 8px;
               padding: 10px 14px; font-size: 18px; font-weight: 700; }}
QFrame#card {{ background: #FCFCFE; border: 1px solid rgba(19, 34, 55, 0.08); border-radius: 20px; }}
QLineEdit, QPlainTextEdit, QListWidget {{
    background: #FCFCFE; border: 1px solid #D1DAEB; border-radius: 8px; padding: 8px 12px; }}
QLineEdit {{ padding: 0 12px; min-height: 38px; }}
QLineEdit:focus, QPlainTextEdit:focus {{ border-color: {SECONDARY}; }}
QListWidget::item {{ padding: 8px 4px; border-radius: 6px; }}
QListWidget::item:selected {{ background: #FFF5F9; color: {INK}; }}
QPlainTextEdit {{ font-family: Menlo, Consolas, monospace; font-size: 12px; }}
QPushButton {{ border-radius: 8px; padding: 0 16px; min-height: 38px; font-weight: 500;
              background: transparent; border: 1px solid #D1DAEB; color: {INK}; }}
QPushButton:hover {{ background: #F3F6FB; }}
QPushButton:disabled {{ color: {OFFLINE}; border-color: #E4E9F3; }}
QPushButton#primary {{ background: {INK}; border-color: {INK}; color: #FFFFFF; }}
QPushButton#primary:hover {{ background: {INK_HOVER}; border-color: {INK_HOVER}; }}
QPushButton#primary:disabled {{ background: #8D9EB9; border-color: #8D9EB9; color: #FFFFFF; }}
QPushButton#cta {{ background: {PINK}; border-color: {PINK}; color: #FFFFFF; }}
QPushButton#cta:hover {{ background: #D70054; border-color: #D70054; }}
QPushButton#cta:disabled {{ background: #F7A3C2; border-color: #F7A3C2; color: #FFFFFF; }}
QPushButton#link {{ border: none; background: transparent; color: {SECONDARY}; padding: 0 8px; min-height: 32px; }}
QPushButton#link:hover {{ color: {INK}; }}
"""

LOG_NOTICE = (
    "Im Log stehen keine Passwörter und keine Zugangsdaten. "
    "Von der Seriennummer nur die letzten 4 Zeichen."
)

# Fixed card width: a wrapped QLabel's minimum height is computed too small, so
# login texts get their height pinned for this width (see _pin_height).
LOGIN_CARD_WIDTH = 460
_LOGIN_TEXT_WIDTH = LOGIN_CARD_WIDTH - 48


def _pin_height(label: QLabel) -> None:
    label.ensurePolished()  # the style sheet sets font size and padding
    label.setMinimumHeight(label.heightForWidth(_LOGIN_TEXT_WIDTH) if label.text() else 0)


HEAT_HINT = (
    "Der Lüfter heizt gleich kurz. Danach stellt der Test den vorherigen Zustand wieder her."
)


def assets_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "homewind_dysoncheck" / "assets"
        if bundled.is_dir():
            return bundled
    here = Path(__file__).resolve().parent / "assets"
    if (here / "fonts").is_dir():
        return here
    return Path(__file__).resolve().parents[1] / "homewind_tokenextractor" / "assets"


class _Login(QObject):
    failed = Signal(str)
    code_sent = Signal()
    done = Signal(list)

    def __init__(self, client: DysonClient, mode: str, email: str, code: str = "", password: str = "") -> None:
        super().__init__()
        self.client = client
        self.mode = mode
        self.email = email
        self.code = code
        self.password = password
        self.token_for_mask = ""

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        try:
            if self.mode == "code":
                self.client.request_code(self.email)
                self.code_sent.emit()
            else:
                self.client.verify(self.email, self.code, self.password)
                token = self.client._token
                devices = self.client.devices()
                self.token_for_mask = token
                self.client.close()
                self.done.emit(devices)
        except DysonCloudError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"Etwas ist schiefgelaufen: {exc}")
        finally:
            self.password = ""
            self.code = ""


class _Search(QObject):
    done = Signal(object)
    failed = Signal(str)

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        try:
            self.done.emit(find_fans())
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class _Test(QObject):
    line = Signal(str)
    heat = Signal()
    done = Signal(object)

    def __init__(self, device: DysonDevice, host: str, secrets: list[str], mdns_prefix: str, cancel: threading.Event) -> None:
        super().__init__()
        self._device = device
        self._host = host
        self._secrets = secrets
        self._prefix = mdns_prefix
        self._cancel = cancel

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=False).start()

    def _run(self) -> None:
        try:
            report = run_check(
                host=self._host,
                port=1883,
                device=self._device,
                secrets=self._secrets,
                mdns_prefix=self._prefix,
                on_line=self.line.emit,
                before_heat=self.heat.emit,
                heat_pause_s=2.0,
                cancel=self._cancel,
            )
        except Exception as exc:  # noqa: BLE001
            report = Report()
            report.lines.append(f"Unerwarteter Fehler: {exc}")
        self._secrets = []
        self.done.emit(report)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Homewind Dyson Check")
        self.resize(860, 780)
        self.setMinimumWidth(640)  # the height follows the page content
        self._client: DysonClient | None = None
        self._login: _Login | None = None
        self._search: _Search | None = None
        self._test: _Test | None = None
        self._devices: list[DysonDevice] = []
        self._found: dict[str, tuple[str, str]] = {}
        self._secrets: list[str] = []
        self._report: Report | None = None
        self._cancel = threading.Event()
        self._test_running = False
        self._close_when_done = False

        self.login_page = self._build_login()
        self.fan_page = self._build_fans()
        for page in (self.login_page, self.fan_page):
            page.setObjectName("page")
        self.stack_host = QWidget()
        layout = QVBoxLayout(self.stack_host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.login_page)
        layout.addWidget(self.fan_page)
        self.fan_page.hide()
        self.setCentralWidget(self.stack_host)

    def _build_login(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(24, 24, 24, 24)
        outer.addStretch(1)
        card = QFrame()
        card.setObjectName("card")
        card.setFixedWidth(LOGIN_CARD_WIDTH)
        form = QVBoxLayout(card)
        form.setContentsMargins(24, 24, 24, 24)
        form.setSpacing(12)
        title = QLabel("Homewind Dyson Check")
        title.setObjectName("title")
        subtitle = QLabel(
            "Melde dich mit deinem Dyson-Konto an. Der Test prüft, ob dein Lüfter die Befehle von Homewind annimmt."
        )
        subtitle.setObjectName("subtitle")
        subtitle.setWordWrap(True)
        form.addWidget(title)
        form.addWidget(subtitle)
        self.email = QLineEdit()
        self.email.setPlaceholderText("E-Mail")
        self.email.returnPressed.connect(self._request_code)
        self.country = QLineEdit("DE")
        self.country.setPlaceholderText("Land, z. B. DE")
        self.country.setFixedWidth(80)
        account_row = QHBoxLayout()
        account_row.addWidget(self.email, 1)
        account_row.addWidget(self.country)
        form.addLayout(account_row)
        self.code_btn = QPushButton("Code senden")
        self.code_btn.setObjectName("primary")
        self.code_btn.clicked.connect(self._request_code)
        form.addWidget(self.code_btn)
        self.code_hint = QLabel("Dyson hat dir einen Code an diese E-Mail geschickt.")
        self.code_hint.setObjectName("muted")
        self.code_hint.setWordWrap(True)
        self.code_hint.hide()
        form.addWidget(self.code_hint)
        self.code = QLineEdit()
        self.code.setPlaceholderText("Code aus der E-Mail")
        self.password = QLineEdit()
        self.password.setPlaceholderText("Dyson-Passwort")
        self.password.setEchoMode(QLineEdit.Password)
        self.password.returnPressed.connect(self._verify)
        self.login_btn = QPushButton("Anmelden")
        self.login_btn.setObjectName("cta")
        self.login_btn.clicked.connect(self._verify)
        for widget in (self.code, self.password, self.login_btn):
            widget.hide()
            form.addWidget(widget)
        self.login_error = QLabel("")
        self.login_error.setObjectName("error")
        self.login_error.setWordWrap(True)
        self.login_error.hide()
        form.addWidget(self.login_error)
        login_safe = QLabel(LOG_NOTICE)
        login_safe.setObjectName("safe")
        login_safe.setWordWrap(True)
        form.addWidget(login_safe)
        privacy = QLabel(
            "Nichts wird gespeichert. Die App spricht nur mit Dyson und, beim Test, mit dem Lüfter."
        )
        privacy.setObjectName("muted")
        privacy.setWordWrap(True)
        form.addWidget(privacy)
        disclaimer = QLabel(
            "Ein unabhängiges Werkzeug, nicht von Dyson. Es meldet sich wie die MyDyson-App bei "
            "deinem Konto an und spricht dann direkt im Heimnetz mit deinem Lüfter. Dysons "
            "Nutzungsbedingungen sehen das nicht vor. "
            "Der Test schaltet den Lüfter und bei Heizlüftern kurz die Heizung. "
            "Nutzung auf eigene Gefahr, ohne Gewähr."
        )
        disclaimer.setObjectName("muted")
        disclaimer.setWordWrap(True)
        form.addWidget(disclaimer)
        version = QLabel(f"Version {__version__}")
        version.setObjectName("muted")
        form.addWidget(version)
        for label in card.findChildren(QLabel):
            if label.wordWrap():
                _pin_height(label)
        outer.addWidget(card, alignment=Qt.AlignHCenter)
        outer.addStretch(2)
        return page

    def _build_fans(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(12)
        header = QHBoxLayout()
        title = QLabel("Dein Lüfter")
        title.setObjectName("title")
        self.sign_out_btn = QPushButton("Abmelden")
        self.sign_out_btn.setObjectName("link")
        self.sign_out_btn.clicked.connect(self._sign_out)
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self.sign_out_btn)
        layout.addLayout(header)
        hint = QLabel("Wähle den Lüfter und starte den Test. Die IP wird im Netzwerk gesucht, du kannst sie auch eintragen.")
        hint.setObjectName("subtitle")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.fans = QListWidget()
        self.fans.setMinimumHeight(140)
        self.fans.setMaximumHeight(200)
        self.fans.currentRowChanged.connect(lambda _row: self._fill_ip())
        self.fans.itemDoubleClicked.connect(lambda _item: self._start_test())
        layout.addWidget(self.fans)
        ip_row = QHBoxLayout()
        self.ip = QLineEdit()
        self.ip.setPlaceholderText("IP-Adresse, z. B. 192.168.1.20")
        self.search_btn = QPushButton("Im Netzwerk suchen")
        self.search_btn.clicked.connect(self._search_fans)
        ip_row.addWidget(self.ip, 1)
        ip_row.addWidget(self.search_btn)
        layout.addLayout(ip_row)
        self.search_status = QLabel("")
        self.search_status.setObjectName("muted")
        self.search_status.setWordWrap(True)
        layout.addWidget(self.search_status)
        self.heat = QLabel(HEAT_HINT)
        self.heat.setObjectName("heat")
        self.heat.setWordWrap(True)
        self.heat.hide()
        layout.addWidget(self.heat)
        buttons = QHBoxLayout()
        self.test_btn = QPushButton("Test starten")
        self.test_btn.setObjectName("cta")
        self.test_btn.clicked.connect(self._start_test)
        self.save_btn = QPushButton("Log speichern")
        self.save_btn.setObjectName("primary")
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(self._save_log)
        buttons.addWidget(self.test_btn)
        buttons.addWidget(self.save_btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.status = QLabel("")
        self.status.setObjectName("subtitle")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        safe = QLabel(LOG_NOTICE)
        safe.setObjectName("safe")
        safe.setWordWrap(True)
        layout.addWidget(safe)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setPlaceholderText("Das Log erscheint hier.")
        layout.addWidget(self.log_view, 1)
        return page

    def _request_code(self) -> None:
        email = self.email.text().strip()
        if not email or "@" not in email:
            self._show_login_error("Bitte die E-Mail-Adresse eintragen.")
            return
        self._show_login_error("")
        self._set_login_busy(True)
        self._client = DysonClient(self.country.text())
        self._login = _Login(self._client, "code", email)
        self._login.failed.connect(self._on_login_failed)
        self._login.code_sent.connect(self._on_code_sent)
        self._login.start()

    def _verify(self) -> None:
        if self._client is None or self._login is None:
            self._show_login_error("Bitte zuerst den Code anfordern.")
            return
        email = self.email.text().strip()
        code = self.code.text().strip()
        password = self.password.text()
        if not code or not password:
            self._show_login_error("Bitte Code und Passwort eintragen.")
            return
        self._show_login_error("")
        self._set_login_busy(True)
        self._login = _Login(self._client, "verify", email, code, password)
        self._login.failed.connect(self._on_login_failed)
        self._login.done.connect(self._on_devices)
        self._login.start()

    def _on_code_sent(self) -> None:
        self._set_login_busy(False)
        self.code_hint.show()
        self.code.show()
        self.password.show()
        self.login_btn.show()
        self.code.setFocus()

    def _on_login_failed(self, message: str) -> None:
        self._set_login_busy(False)
        self._show_login_error(message)

    def _on_devices(self, devices: list) -> None:
        self._set_login_busy(False)
        token = self._login.token_for_mask if self._login else ""
        self._secrets = [self.email.text().strip(), self.password.text(), token]
        self.password.clear()
        self.code.clear()
        self._devices = devices
        self.fans.clear()
        for index, device in enumerate(devices):
            item = QListWidgetItem(device.label())
            item.setData(Qt.UserRole, index)
            item.setToolTip(f"Serie {device.serial}\nFirmware {device.firmware or '—'}\n{device.support}")
            if not device.selectable:
                item.setFlags(Qt.ItemIsEnabled)
            self.fans.addItem(item)
        self.login_page.hide()
        self.fan_page.show()
        for row in range(self.fans.count()):
            item = self.fans.item(row)
            index = item.data(Qt.UserRole)
            if self._devices[index].selectable:
                self.fans.setCurrentRow(row)
                break
        if not any(device.selectable for device in devices):
            self.status.setText("In diesem Konto ist kein Lüfter mit lokalen Zugangsdaten.")
        self._search_fans()

    def _selected(self) -> DysonDevice | None:
        item = self.fans.currentItem()
        if item is None or not (item.flags() & Qt.ItemIsSelectable):
            return None
        index = item.data(Qt.UserRole)
        if index is None or not (0 <= index < len(self._devices)):
            return None
        device = self._devices[index]
        return device if device.selectable else None

    def _search_fans(self) -> None:
        if self._test_running:
            return
        self.search_btn.setEnabled(False)
        self.search_status.setText("Suche im Netzwerk …")
        self._search = _Search()
        self._search.done.connect(self._on_found)
        self._search.failed.connect(self._on_search_failed)
        self._search.start()

    def _on_found(self, found: object) -> None:
        self.search_btn.setEnabled(True)
        self._found = found if isinstance(found, dict) else {}
        if not self._found:
            self.search_status.setText("Kein Lüfter im Netzwerk gefunden. Bitte die IP eintragen.")
        else:
            self.search_status.setText(f"{len(self._found)} Lüfter im Netzwerk gefunden.")
        self._fill_ip()

    def _on_search_failed(self, message: str) -> None:
        self.search_btn.setEnabled(True)
        self.search_status.setText(f"Suche fehlgeschlagen. Bitte die IP eintragen. ({message})")

    def _fill_ip(self) -> None:
        device = self._selected()
        if device is None:
            return
        found = self._found.get(device.serial.upper())
        if found and not found[0]:
            self.ip.clear()
            self.search_status.setText(
                "Für diesen Lüfter haben mehrere Adressen geantwortet. Bitte die IP aus dem Router eintragen."
            )
        elif found:
            self.ip.setText(found[0])
            self.search_status.setText(f"Im Netzwerk gefunden. mDNS-Präfix {found[1]} (nicht das Topic).")

    def _start_test(self) -> None:
        if self._test_running:
            return
        device = self._selected()
        if device is None:
            self.status.setText("Bitte einen Lüfter wählen.")
            return
        host = self.ip.text().strip()
        if not host:
            self.status.setText("Bitte die IP-Adresse eintragen oder im Netzwerk suchen.")
            return
        if not is_lan_ipv4(host):
            self.status.setText("Bitte eine IP-Adresse aus dem Heimnetz eintragen, z. B. 192.168.1.20.")
            return
        self._report = None
        self._cancel = threading.Event()
        self._test_running = True
        self._close_when_done = False
        self.heat.hide()
        self.log_view.clear()
        self.save_btn.setEnabled(False)
        self.test_btn.setEnabled(False)
        self.sign_out_btn.setEnabled(False)
        self.search_btn.setEnabled(False)
        self.status.setText("Test läuft …")
        found = self._found.get(device.serial.upper())
        prefix = found[1] if found else ""
        self._test = _Test(device, host, list(self._secrets), prefix, self._cancel)
        self._test.line.connect(self._on_line)
        self._test.heat.connect(self.heat.show)
        self._test.done.connect(self._on_test_done)
        self._test.start()

    def _on_line(self, line: str) -> None:
        self.log_view.appendPlainText(line)

    def _on_test_done(self, report: object) -> None:
        self._test_running = False
        self.test_btn.setEnabled(True)
        self.sign_out_btn.setEnabled(True)
        self.search_btn.setEnabled(True)
        if isinstance(report, Report):
            self._report = report
            self.log_view.setPlainText(report.text)
            self.save_btn.setEnabled(True)
            if report.failed:
                self.status.setText(
                    f"Fertig. {report.failed} Schritt(e) fehlgeschlagen. Bitte das Log speichern und schicken."
                )
            else:
                self.status.setText("Fertig. Bitte das Log speichern und schicken.")
        if self._close_when_done:
            self.close()

    def _save_log(self) -> None:
        if self._report is None:
            return
        path, _selected = QFileDialog.getSaveFileName(
            self, "Log speichern", "HomewindDysonCheck-log.txt", "Text (*.txt)"
        )
        if not path:
            return
        Path(path).write_text(self._report.text, encoding="utf-8")
        self.status.setText("Log gespeichert. Bitte die Datei schicken.")

    def _sign_out(self) -> None:
        if self._test_running:
            return
        self._wipe()
        self.fan_page.hide()
        self.login_page.show()
        self.password.clear()
        self.code.clear()

    def _wipe(self) -> None:
        self._secrets = []
        for device in self._devices:
            device.credential = ""
        self._devices = []
        self._report = None
        if self._login is not None:
            self._login.token_for_mask = ""
        if self._client is not None:
            self._client.close()
            self._client = None

    def _show_login_error(self, message: str) -> None:
        self.login_error.setText(message)
        _pin_height(self.login_error)
        self.login_error.setVisible(bool(message))

    def _set_login_busy(self, busy: bool) -> None:
        self.code_btn.setEnabled(not busy)
        self.login_btn.setEnabled(not busy)
        if busy:
            self._show_login_error("")

    def closeEvent(self, event) -> None:  # type: ignore[override]
        if self._test_running:
            self._cancel.set()
            self._close_when_done = True
            self.status.setText("Test wird beendet und der Lüfter zurückgesetzt …")
            event.ignore()
            return
        self._wipe()
        event.accept()


def load_fonts() -> None:
    fonts = assets_dir() / "fonts"
    if fonts.is_dir():
        for path in sorted(fonts.glob("*.ttf")):
            QFontDatabase.addApplicationFont(str(path))


def run() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("Homewind Dyson Check")
    app.setApplicationVersion(__version__)
    icon = assets_dir() / ("icon.png" if sys.platform == "darwin" else "icon.ico")
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))
    load_fonts()
    app.setStyleSheet(STYLE)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    run()
