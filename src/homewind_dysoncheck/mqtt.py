"""Minimal MQTT 3.1.1 client for a Dyson fan's local broker (TCP 1883, no TLS).

Homewind only needs CONNECT with a clean session (the TP09 answers CONNACK 3
without it), SUBSCRIBE, PUBLISH QoS 1, PUBACK, PINGREQ and DISCONNECT. A small
codec keeps the STATE-SET payload byte for byte identical to `buildStateSet`
and adds no dependency to the packaged app. paho-mqtt would hide those bytes
and enlarge the build.
"""

from __future__ import annotations

import socket
import struct
import time

CONNACK_TEXT = {
    0: "ok",
    1: "Protokoll abgelehnt",
    2: "Client-ID abgelehnt",
    3: "Broker lehnt die Sitzung ab (ohne Clean Session, oder zu viele Verbindungen)",
    4: "Benutzername abgelehnt (nicht die Seriennummer?)",
    5: "Passwort abgelehnt",
}


class MqttError(Exception):
    pass


def encode_remaining_length(n: int) -> bytes:
    out = bytearray()
    while True:
        digit = n % 128
        n //= 128
        if n:
            digit |= 0x80
        out.append(digit)
        if n == 0:
            break
    return bytes(out)


def mqtt_str(text: str) -> bytes:
    raw = text.encode("utf-8")
    return struct.pack("!H", len(raw)) + raw


def build_connect(client_id: str, username: str, password: str, keepalive: int = 30) -> bytes:
    """CONNECT with username, password and clean session (flags 0xC2), protocol level 4."""
    body = mqtt_str("MQTT") + bytes([4, 0xC2]) + struct.pack("!H", keepalive)
    body += mqtt_str(client_id) + mqtt_str(username) + mqtt_str(password)
    return bytes([0x10]) + encode_remaining_length(len(body)) + body


def build_subscribe(packet_id: int, topic: str, qos: int = 0) -> bytes:
    body = struct.pack("!H", packet_id) + mqtt_str(topic) + bytes([qos])
    return bytes([0x82]) + encode_remaining_length(len(body)) + body


def build_publish(packet_id: int, topic: str, payload: str) -> bytes:
    """QoS 1 PUBLISH. `payload` is appended raw, not as an MQTT string."""
    raw = payload.encode("utf-8")
    body = mqtt_str(topic) + struct.pack("!H", packet_id) + raw
    return bytes([0x32]) + encode_remaining_length(len(body)) + body


def build_publish_qos0(topic: str, payload: str) -> bytes:
    raw = payload.encode("utf-8")
    body = mqtt_str(topic) + raw
    return bytes([0x30]) + encode_remaining_length(len(body)) + body


def build_puback(packet_id: int) -> bytes:
    return struct.pack("!BBH", 0x40, 0x02, packet_id)


def build_pingreq() -> bytes:
    return bytes([0xC0, 0x00])


def build_disconnect() -> bytes:
    return bytes([0xE0, 0x00])


MAX_PACKET = 256 * 1024
# Bounds one poll() so a peer that never stops sending cannot stall the test.
_MAX_READ_PER_POLL = 2 * MAX_PACKET


def pop_packet(buf: bytearray) -> bytes | None:
    """Remove one full MQTT packet from `buf`, or return None if it is incomplete."""
    if len(buf) < 2:
        return None
    multiplier = 1
    value = 0
    pos = 1
    while True:
        if pos >= len(buf):
            return None
        if pos > 4:
            raise MqttError("MQTT-Paket ungültig")
        encoded = buf[pos]
        pos += 1
        value += (encoded & 127) * multiplier
        if value > MAX_PACKET:
            raise MqttError("MQTT-Paket zu lang")
        if (encoded & 128) == 0:
            break
        multiplier *= 128
    total = pos + value
    if len(buf) < total:
        return None
    packet = bytes(buf[:total])
    del buf[:total]
    return packet


def packet_body(packet: bytes) -> tuple[int, bytes]:
    """Return (fixed header byte, remaining payload)."""
    pos = 1
    while pos < len(packet) and packet[pos] & 0x80:
        pos += 1
        if pos > 4:
            raise MqttError("MQTT-Paket ungültig")
    return packet[0], packet[pos + 1 :]


def read_str(buf: bytes, at: int) -> tuple[str, int]:
    if at + 2 > len(buf):
        raise MqttError("MQTT-Paket zu kurz")
    n = struct.unpack("!H", buf[at : at + 2])[0]
    at += 2
    if at + n > len(buf):
        raise MqttError("MQTT-Paket zu kurz")
    return buf[at : at + n].decode("utf-8", "replace"), at + n


class MqttClient:
    """One TCP session. Used from the test thread only, never from the UI thread."""

    def __init__(self, host: str, port: int, client_id: str, username: str, password: str) -> None:
        self.host = host
        self.port = port
        self.client_id = client_id
        self.username = username
        self.password = password
        self._sock: socket.socket | None = None
        self._buf = bytearray()
        self._next_id = 1
        self.inbox: list[tuple[str, str]] = []
        self.pubacks: set[int] = set()
        self.suback = False
        self._last_tx = time.monotonic()
        self._connack: int | None = None

    def connect(self, timeout: float = 8.0) -> int:
        self._sock = socket.create_connection((self.host, self.port), timeout=timeout)
        self._sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._send(build_connect(self.client_id, self.username, self.password))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.poll(0.3)
            if self._connack is not None:
                return self._connack
        raise MqttError("Keine Antwort auf MQTT-CONNECT")

    def subscribe(self, topic: str, timeout: float = 5.0) -> None:
        packet_id = self._alloc_id()
        self.suback = False
        self._send(build_subscribe(packet_id, topic))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.poll(0.3)
            if self.suback:
                return
        raise MqttError("Keine Antwort auf MQTT-SUBSCRIBE")

    def publish(self, topic: str, payload: str) -> int:
        packet_id = self._alloc_id()
        self._send(build_publish(packet_id, topic, payload))
        return packet_id

    def poll(self, timeout: float) -> None:
        """Read what the broker has sent. Publishes land in `inbox`, PUBACKs in `pubacks`."""
        sock = self._sock
        if sock is None:
            raise MqttError("Nicht verbunden")
        self._maybe_ping()
        sock.settimeout(max(0.05, timeout))
        try:
            chunk = sock.recv(16384)
        except socket.timeout:
            chunk = None
        except OSError as exc:
            raise MqttError("Verbindung zum Lüfter verloren") from exc
        if chunk is None:
            self._drain()
            return
        if chunk == b"":
            raise MqttError("Lüfter hat die Verbindung geschlossen")
        self._buf.extend(chunk)
        read = len(chunk)
        sock.settimeout(0.05)
        while read < _MAX_READ_PER_POLL:
            try:
                more = sock.recv(16384)
            except socket.timeout:
                break
            except OSError as exc:
                raise MqttError("Verbindung zum Lüfter verloren") from exc
            if not more:
                break
            self._buf.extend(more)
            read += len(more)
        self._drain()
        if len(self._buf) > MAX_PACKET + 5:
            raise MqttError("MQTT-Daten zu lang")

    def disconnect(self) -> None:
        sock = self._sock
        self._sock = None
        if sock is None:
            return
        try:
            sock.sendall(build_disconnect())
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass

    def take_messages(self) -> list[tuple[str, str]]:
        found = self.inbox
        self.inbox = []
        return found

    def _alloc_id(self) -> int:
        packet_id = self._next_id
        self._next_id = packet_id + 1 if packet_id < 65535 else 1
        return packet_id

    def _send(self, packet: bytes) -> None:
        sock = self._sock
        if sock is None:
            raise MqttError("Nicht verbunden")
        try:
            sock.sendall(packet)
        except OSError as exc:
            raise MqttError("Senden an den Lüfter fehlgeschlagen") from exc
        self._last_tx = time.monotonic()

    def _maybe_ping(self) -> None:
        if time.monotonic() - self._last_tx < 20:
            return
        try:
            self._send(build_pingreq())
        except MqttError:
            pass

    def _drain(self) -> None:
        while True:
            packet = pop_packet(self._buf)
            if packet is None:
                return
            self._handle(packet)

    def _handle(self, packet: bytes) -> None:
        header, body = packet_body(packet)
        kind = header >> 4
        if kind == 2 and len(body) >= 2:  # CONNACK
            self._connack = body[1]
        elif kind == 4 and len(body) >= 2:  # PUBACK
            self.pubacks.add(struct.unpack("!H", body[:2])[0])
        elif kind == 9:  # SUBACK
            self.suback = True
        elif kind == 3:  # PUBLISH
            qos = (header >> 1) & 0x03
            topic, at = read_str(body, 0)
            packet_id = None
            if qos:
                if at + 2 > len(body):
                    return
                packet_id = struct.unpack("!H", body[at : at + 2])[0]
                at += 2
            payload = body[at:].decode("utf-8", "replace")
            self.inbox.append((topic, payload))
            if qos == 1 and packet_id is not None and self._sock is not None:
                try:
                    self._send(build_puback(packet_id))
                except MqttError:
                    pass
        # PINGRESP (13) and anything else: ignore
