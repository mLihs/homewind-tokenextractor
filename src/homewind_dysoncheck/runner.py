"""Run the Homewind command sequence against one fan and collect a shareable log."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from . import __version__
from .cloud import DysonDevice
from .commands import REQUEST_CURRENT_STATE, build_fields, build_hmod, build_state_set
from .mask import mask_text
from .mqtt import CONNACK_TEXT, MqttClient, MqttError

_RESTORE_KEYS = ("fpwr", "fnsp", "auto", "oson", "hmod")
_STATE_MSGS = {"CURRENT-STATE", "STATE-CHANGE"}


@dataclass
class Step:
    name: str
    ok: bool | None
    detail: str


@dataclass
class Report:
    lines: list[str] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    heat_capable: bool | None = None
    hmod_off: str = "nicht geprüft"
    heat_during_speed: str = "nicht geprüft"

    @property
    def text(self) -> str:
        return "\n".join(self.lines) + "\n"

    @property
    def failed(self) -> int:
        return sum(1 for step in self.steps if step.ok is False)


def _product_state(payload: str) -> dict | None:
    try:
        msg = json.loads(payload)
    except json.JSONDecodeError:
        return None
    if not isinstance(msg, dict) or msg.get("msg") not in _STATE_MSGS:
        return None
    state = msg.get("product-state")
    if not isinstance(state, dict):
        return None
    # STATE-CHANGE reports each field as [old, new] (seen on a real TP09).
    return {key: value[-1] if isinstance(value, list) and value else value for key, value in state.items()}


def _norm_speed(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.isdigit():
        return f"{int(text):04d}"
    return text


def match_stage(state: dict, stage: int) -> bool:
    if stage == 0:
        return state.get("fpwr") == "OFF"
    return state.get("fpwr") == "ON" and _norm_speed(state.get("fnsp")) == f"{stage:04d}"


def describe_state(state: dict | None) -> str:
    if not state:
        return "kein Zustand"
    parts = []
    for key in ("fpwr", "fnsp", "auto", "oson", "hmod", "hsta"):
        if key in state:
            parts.append(f"{key}={state[key]}")
    return " ".join(parts) if parts else "ohne fpwr/fnsp"


def run_check(
    *,
    host: str,
    port: int,
    device: DysonDevice,
    secrets: list[str] | None = None,
    mdns_prefix: str = "",
    on_line: Callable[[str], None] | None = None,
    before_heat: Callable[[], None] | None = None,
    heat_pause_s: float = 0.0,
    step_timeout: float = 10.0,
    cancel: threading.Event | None = None,
) -> Report:
    """Connect, send the Homewind commands, restore the fan, and return the log.

    `secrets` (e-mail, password, token, local credential) are removed from every
    line. The serial keeps only its last four characters. Call off the UI thread.
    """
    report = Report()
    hidden = list(secrets or [])
    if device.credential and device.credential not in hidden:
        hidden.append(device.credential)

    def log(text: str) -> None:
        line = mask_text(text, serial=device.serial, secrets=hidden)
        report.lines.append(line)
        if on_line:
            on_line(line)

    def add(name: str, ok: bool | None, detail: str) -> None:
        step = Step(name, ok, detail)
        report.steps.append(step)
        if ok is True:
            mark = "PASS"
        elif ok is False:
            mark = "FAIL"
        else:
            mark = "INFO"
        log(f"{name}: {mark} — {detail}")

    client: MqttClient | None = None
    initial: dict | None = None
    latest: dict | None = None
    dead = False

    log(f"Homewind Dyson Check {__version__}")
    log(f"Name: {device.name or '—'}")
    log(f"Modell: {device.model or '—'}")
    variant = device.variant if device.variant and not (device.type or "").endswith(device.variant) else ""
    log(f"Cloud-Typ: {device.type or '—'}{(' ' + variant) if variant else ''}")
    log(f"Topic-Präfix: {device.mqtt_type or '—'}")
    log(f"Firmware: {device.firmware or '—'}")
    log(f"mDNS-Präfix: {mdns_prefix or 'nicht gefunden'}")
    log(f"IP: {host}")
    log("Seriennummer und Zugangsdaten stehen nicht in diesem Log.")

    def cancelled() -> bool:
        return bool(cancel and cancel.is_set())

    def pause(seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if cancelled():
                return
            time.sleep(min(0.1, end - time.monotonic()))

    def wait(predicate, timeout: float, packet_id: int | None, stop_if_cancelled: bool = True):
        assert client is not None
        deadline = time.monotonic() + timeout
        raw: list[str] = []
        puback = packet_id in client.pubacks if packet_id is not None else False
        last = None
        while time.monotonic() < deadline:
            if stop_if_cancelled and cancelled():
                break
            client.poll(min(0.3, max(0.05, deadline - time.monotonic())))
            if packet_id is not None and packet_id in client.pubacks:
                puback = True
            for _topic, payload in client.take_messages():
                raw.append(payload)
                state = _product_state(payload)
                if state is None:
                    continue
                last = state
                if predicate(state):
                    return state, puback, raw, last
        return None, puback, raw, last

    def note_raw(raw: list[str]) -> None:
        nonlocal latest
        for payload in raw:
            text = payload if len(payload) <= 20000 else payload[:20000] + " …(abgeschnitten)"
            log("Roh: " + text)
            state = _product_state(payload)
            if state is not None:
                latest = state

    def send_step(name: str, payload: str, predicate) -> dict | None:
        nonlocal dead
        if dead:
            return None
        if cancelled():
            add(name, False, "abgebrochen")
            return None
        log(f"Sende {name}: {payload}")
        assert client is not None
        try:
            packet_id = client.publish(command_topic, payload)
            state, puback, raw, last = wait(predicate, step_timeout, packet_id)
            asked = False
            if state is None and not cancelled():
                # A fan that already has the target state may send no STATE-CHANGE.
                asked = True
                state, _ack, more, newer = wait(
                    predicate, step_timeout, client.publish(command_topic, REQUEST_CURRENT_STATE)
                )
                raw += more
                last = newer or last
        except MqttError as exc:
            dead = True
            add(name, False, str(exc))
            return None
        note_raw(raw)
        if state is not None:
            add(name, True, describe_state(state) + (" (per Abfrage bestätigt)" if asked else ""))
            return state
        if puback:
            detail = "PUBACK, aber Zustand unverändert (Befehl ignoriert, oft falsches Topic-Präfix). " + describe_state(last)
        else:
            detail = "kein passender Status. " + describe_state(last)
        add(name, False, detail)
        return None

    def body() -> None:
        nonlocal client, initial, latest, dead
        if not device.mqtt_type or not device.serial or not device.credential:
            add("Verbinden", False, "Gerät ohne Topic-Präfix oder lokale Zugangsdaten")
            return
        client = MqttClient(host, port, "hw-dysoncheck", device.serial, device.credential)
        try:
            code = client.connect()
        except MqttError as exc:
            add("Verbinden", False, str(exc))
            dead = True
            return
        if code != 0:
            add("Verbinden", False, CONNACK_TEXT.get(code, f"CONNACK {code}"))
            dead = True
            return
        add("Verbinden", True, "CONNACK 0, Clean Session")
        try:
            client.subscribe(status_topic)
        except MqttError as exc:
            log(f"Abonnieren fehlgeschlagen: {exc}")
        log("Frage den aktuellen Zustand ab")
        try:
            packet_id = client.publish(command_topic, REQUEST_CURRENT_STATE)
            state, _puback, raw, _last = wait(lambda _s: True, step_timeout, packet_id)
        except MqttError as exc:
            dead = True
            add("Ausgangszustand", False, str(exc))
            return
        note_raw(raw)
        if state is None:
            add(
                "Ausgangszustand",
                False,
                "kein CURRENT-STATE/STATE-CHANGE. Oft ist das Topic-Präfix falsch "
                "(der mDNS-Name und der Produkttyp können abweichen).",
            )
            return
        initial = state
        latest = state
        report.heat_capable = "hmod" in state
        log("Ausgangszustand:")
        for key in sorted(state):
            log(f"  {key}={state[key]}")
        add("Ausgangszustand", True, describe_state(state))

        send_step("Stufe 5", build_state_set(5), lambda s: match_stage(s, 5))
        send_step("Stufe 2", build_state_set(2), lambda s: match_stage(s, 2))
        send_step("Aus", build_state_set(0), lambda s: match_stage(s, 0))
        if dead or cancelled():
            return
        if "hmod" not in (initial or {}):
            log("Heizfähig: nein (kein hmod im Status)")
            report.heat_capable = False
            return
        report.heat_capable = True
        log("Heizfähig: ja (hmod im Status)")
        log("Hinweis: Der Lüfter heizt gleich kurz. Danach stellt der Test den vorherigen Zustand wieder her.")
        if before_heat:
            before_heat()
        pause(heat_pause_s)
        if cancelled():
            return
        heated = send_step("Heizung ein (hmod HEAT)", build_hmod("HEAT"), lambda s: s.get("hmod") == "HEAT")
        if heated is None or dead or cancelled():
            report.hmod_off = "nicht geprüft"
            return
        observed = send_step("Stufe 5 bei Heizung", build_state_set(5), lambda s: match_stage(s, 5))
        if observed is not None:
            hmod = observed.get("hmod", "—")
            hsta = observed.get("hsta", "—")
            report.heat_during_speed = f"hmod={hmod} hsta={hsta}"
            log(f"Heizung nach Homewind-Stufe 5: {report.heat_during_speed}")
        else:
            report.heat_during_speed = "kein Status"
        if dead or cancelled():
            report.hmod_off = "nicht geprüft"
            return
        off_before = (latest or {}).get("hmod")
        off_state = send_step("Heizung aus (hmod OFF)", build_hmod("OFF"), lambda s: s.get("hmod") == "OFF")
        if off_state is None:
            report.hmod_off = "FAIL"
        elif off_before != "HEAT":
            report.hmod_off = "nicht belegt (war schon OFF)"
            report.steps[-1].ok = None
            report.steps[-1].detail = report.hmod_off
            report.lines[-1] = mask_text(
                f"Heizung aus (hmod OFF): INFO — {report.hmod_off}",
                serial=device.serial,
                secrets=hidden,
            )
        else:
            report.hmod_off = "PASS"

    def restore() -> None:
        nonlocal dead
        if client is None or initial is None or dead:
            if initial is not None and dead:
                add("Wiederherstellen", False, "keine Verbindung")
            return
        if cancelled() and client._sock is None:
            return
        fields = [(key, str(initial[key])) for key in _RESTORE_KEYS if key in initial and initial[key] is not None]
        if not fields:
            return
        payload = build_fields(fields)
        log(f"Sende Wiederherstellen: {payload}")
        try:
            packet_id = client.publish(command_topic, payload)
            state, _puback, raw, last = wait(
                lambda s: all(str(s.get(key)) == value for key, value in fields),
                step_timeout,
                packet_id,
                stop_if_cancelled=False,
            )
        except MqttError as exc:
            add("Wiederherstellen", False, str(exc))
            return
        note_raw(raw)
        if state is not None:
            add("Wiederherstellen", True, describe_state(state))
            return
        if last is not None and all(str(last.get(key)) == value for key, value in fields):
            add("Wiederherstellen", True, "Zustand war schon wiederhergestellt")
            return
        if latest is not None and all(str(latest.get(key)) == value for key, value in fields):
            add("Wiederherstellen", True, "Zustand war schon wiederhergestellt")
            return
        add("Wiederherstellen", False, "Ausgangszustand nicht bestätigt. " + describe_state(last))

    command_topic = f"{device.mqtt_type}/{device.serial}/command"
    status_topic = f"{device.mqtt_type}/{device.serial}/status/current"
    try:
        body()
    except Exception as exc:  # noqa: BLE001 — the log is the product; keep the fan recoverable
        log(f"Unerwarteter Fehler: {exc}")
        add("Ablauf", False, "abgebrochen")
    finally:
        try:
            restore()
        except Exception as exc:  # noqa: BLE001
            log(f"Wiederherstellen fehlgeschlagen: {exc}")
        if client is not None:
            client.disconnect()
            log("Verbindung getrennt")
        _summary(report, log)
    return report


def _summary(report: Report, log: Callable[[str], None]) -> None:
    log("===== Zusammenfassung =====")
    passed = sum(1 for step in report.steps if step.ok is True)
    failed = report.failed
    log(f"Schritte: {passed} bestanden, {failed} fehlgeschlagen")
    for step in report.steps:
        if step.ok is True:
            mark = "PASS"
        elif step.ok is False:
            mark = "FAIL"
        else:
            mark = "INFO"
        log(f"  {step.name}: {mark} — {step.detail}")
    if report.heat_capable is True:
        log("Heizfähig: ja")
    elif report.heat_capable is False:
        log("Heizfähig: nein")
    else:
        log("Heizfähig: unbekannt")
    log(f"hmod OFF: {report.hmod_off}")
    log(f"Heizung nach Homewind-Stufe 5: {report.heat_during_speed}")
    log("Bitte dieses Log schicken. Es enthält kein Passwort, keinen Token und keine Seriennummer.")
