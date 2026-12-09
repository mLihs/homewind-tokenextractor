"""Local stand-in for a Dyson fan broker, including a Hot+Cool status with hmod/hsta.

Same ideas as Homewind's dyson_fake_broker: clean session required, PUBACK even
when the topic is wrong, and the fan only changes state for the real topic.
This copy lives here so the Dyson Check tests do not import the firmware tree.
"""

from __future__ import annotations

import json
import socket
import struct
import threading
from dataclasses import dataclass, field

from homewind_dysoncheck.mqtt import (
    build_puback,
    build_publish_qos0,
    packet_body,
    pop_packet,
    read_str,
)


@dataclass
class BrokerConfig:
    host: str = "127.0.0.1"
    port: int = 0
    serial: str = "Y5D-EU-RFA0001A"
    product: str = "438E"
    password: str = "x" * 88
    heating: bool = False
    ignore_commands: bool = False
    ignore_hmod_off: bool = False
    clear_heat_on_speed: bool = False
    echo_serial: bool = False
    auth_fail: bool = False
    start_stage: int = 0
    silent_when_unchanged: bool = False


def initial_state(heating: bool) -> dict:
    state = {"fpwr": "OFF", "fnsp": "0001", "auto": "OFF", "oson": "OFF", "nmod": "OFF"}
    if heating:
        state["hmod"] = "OFF"
        state["hsta"] = "OFF"
    return state


class FakeDysonBroker:
    def __init__(self, cfg: BrokerConfig | None = None) -> None:
        self.cfg = cfg or BrokerConfig()
        self.state = initial_state(self.cfg.heating)
        if self.cfg.start_stage:
            self.state.update(fpwr="ON", fnsp=f"{self.cfg.start_stage:04d}")
        self.commands: list[dict] = []
        self.lock = threading.Lock()
        self.command_topic = f"{self.cfg.product}/{self.cfg.serial}/command"
        self.status_topic = f"{self.cfg.product}/{self.cfg.serial}/status/current"
        self._stop = threading.Event()
        self.ready = threading.Event()
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind((self.cfg.host, self.cfg.port))
        self.port = self._srv.getsockname()[1]
        self._srv.listen(8)
        self._srv.settimeout(0.2)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        if not self.ready.wait(2):
            raise RuntimeError("fake broker did not start")

    def stop(self) -> None:
        self._stop.set()
        try:
            self._srv.close()
        except OSError:
            pass

    def _serve(self) -> None:
        self.ready.set()
        while not self._stop.is_set():
            try:
                sock, _addr = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._client, args=(sock,), daemon=True).start()

    def _client(self, sock: socket.socket) -> None:
        buf = bytearray()
        topics: list[str] = []
        connected = False
        sock.settimeout(0.5)
        try:
            while not self._stop.is_set():
                try:
                    chunk = sock.recv(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                buf.extend(chunk)
                while True:
                    try:
                        packet = pop_packet(buf)
                    except Exception:
                        return
                    if packet is None:
                        break
                    if not self._dispatch(sock, packet, topics, connected):
                        if not connected:
                            return
                    else:
                        connected = True
        finally:
            try:
                sock.close()
            except OSError:
                pass

    def _dispatch(self, sock: socket.socket, packet: bytes, topics: list[str], connected: bool) -> bool:
        header, body = packet_body(packet)
        kind = header >> 4
        if kind == 1:
            return self._on_connect(sock, body)
        if not connected:
            return False
        if kind == 8:
            self._on_subscribe(sock, body, topics)
        elif kind == 3:
            self._on_publish(sock, header, body, topics)
        elif kind == 12:
            sock.sendall(bytes([0xD0, 0x00]))
        elif kind == 14:
            return False
        return True

    def _on_connect(self, sock: socket.socket, body: bytes) -> bool:
        _proto, at = read_str(body, 0)
        if at + 4 > len(body):
            return False
        flags = body[at + 1]
        at += 4
        _client_id, at = read_str(body, at)
        username = password = ""
        if flags & 0x80:
            username, at = read_str(body, at)
        if flags & 0x40:
            password, at = read_str(body, at)
        if not flags & 0x02:
            sock.sendall(bytes([0x20, 0x02, 0x00, 0x03]))
            return False
        code = 0
        if self.cfg.auth_fail or username != self.cfg.serial:
            code = 4
        elif password != self.cfg.password:
            code = 5
        sock.sendall(bytes([0x20, 0x02, 0x00, code]))
        return code == 0

    def _on_subscribe(self, sock: socket.socket, body: bytes, topics: list[str]) -> None:
        if len(body) < 3:
            return
        packet_id = struct.unpack("!H", body[:2])[0]
        topic, _at = read_str(body, 2)
        topics.append(topic)
        sock.sendall(bytes([0x90, 0x03]) + struct.pack("!H", packet_id) + bytes([0x00]))

    def _on_publish(self, sock: socket.socket, header: int, body: bytes, topics: list[str]) -> None:
        qos = (header >> 1) & 0x03
        topic, at = read_str(body, 0)
        packet_id = None
        if qos:
            if at + 2 > len(body):
                return
            packet_id = struct.unpack("!H", body[at : at + 2])[0]
            at += 2
        text = body[at:].decode("utf-8", "replace")
        if qos == 1 and packet_id is not None:
            sock.sendall(build_puback(packet_id))
        applied = topic == self.command_topic
        with self.lock:
            self.commands.append({"topic": topic, "body": text, "applied": applied})
        if not applied:
            return
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return
        msg = data.get("msg") if isinstance(data, dict) else None
        if msg == "REQUEST-CURRENT-STATE":
            self._send_status(sock, topics, "CURRENT-STATE")
            return
        if msg != "STATE-SET" or self.cfg.ignore_commands:
            return
        fields = data.get("data") if isinstance(data, dict) else None
        if not isinstance(fields, dict):
            return
        with self.lock:
            before = dict(self.state)
            speed = "hmod" not in fields and ("fnsp" in fields or "fpwr" in fields)
            if self.cfg.clear_heat_on_speed and speed and "hmod" in self.state:
                self.state["hmod"] = "OFF"
                self.state["hsta"] = "OFF"
            for key, value in fields.items():
                if key == "hmod" and value == "OFF" and self.cfg.ignore_hmod_off:
                    continue
                self.state[key] = value
                if key == "hmod" and "hsta" in self.state:
                    if value == "HEAT":
                        self.state["hsta"] = "HEAT"
                    elif value == "OFF":
                        self.state["hsta"] = "OFF"
            unchanged = self.state == before
        if unchanged and self.cfg.silent_when_unchanged:
            return
        self._send_status(sock, topics, "STATE-CHANGE", before)

    def _send_status(self, sock: socket.socket, topics: list[str], msg: str, before: dict | None = None) -> None:
        if self.status_topic not in topics:
            return
        with self.lock:
            body = {
                "msg": msg,
                "time": "2026-01-01T00:00:00.000Z",
                # Like a real TP09: STATE-CHANGE sends [old, new] per field.
                "product-state": dict(self.state)
                if before is None
                else {key: [before.get(key, value), value] for key, value in self.state.items()},
            }
            if self.cfg.echo_serial:
                body["serialNumber"] = self.cfg.serial
            payload = json.dumps(body, separators=(",", ":"))
        try:
            sock.sendall(build_publish_qos0(self.status_topic, payload))
        except OSError:
            pass
