"""Dyson cloud stand-in for login tests. Paths and checks follow fan_setup_host/fake_cloud.py."""

from __future__ import annotations

import base64
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

from Crypto.Cipher import AES

USER_AGENT = "okhttp/4.12.0"
EMAIL = "martin+test@example.org"
CODE = "123456"
PASSWORD = 'pä"ss\\wörd €1'
CHALLENGE = "3b1f0a52-0000-4000-8000-1234567890ab"
TOKEN = "DYSON-BEARER-" + "t" * 40


def encrypt(serial: str, credential: str, tail: bytes = b"", pad_byte: int | None = None) -> str:
    plain = json.dumps({"serial": serial, "apPasswordHash": credential}, separators=(",", ":")).encode() + tail
    pad = 16 - (len(plain) % 16)
    plain += bytes([pad if pad_byte is None else pad_byte]) * pad
    enc = AES.new(bytes(range(1, 33)), AES.MODE_CBC, bytes(16)).encrypt(plain)
    return base64.b64encode(enc).decode()


CRED_A = base64.b64encode(hashlib.sha512(b"tp09").digest()).decode()
CRED_B = base64.b64encode(hashlib.sha512(b"hp07").digest()).decode()
CRED_C = base64.b64encode(hashlib.sha512(b"vac").digest()).decode()

MANIFEST = [
    {
        "category": "ec",
        "model": "TP09",
        "name": 'Schlafzimmer "Lüfter"',
        "serialNumber": "Y5D-EU-RFA0001A",
        "type": "438",
        "variant": "K",
        "connectedConfiguration": {
            "firmware": {"version": "438MPF.00.01.007.0002"},
            "mqtt": {
                "localBrokerCredentials": encrypt("Y5D-EU-RFA0001A", CRED_A),
                "mqttRootTopicLevel": "438E",
            },
        },
    },
    {
        "category": "ec",
        "model": "HP07",
        "name": None,
        "serialNumber": "A1B-EU-HP00002B",
        "type": "527",
        "variant": "K",
        "connectedConfiguration": {
            "firmware": {"version": "527.1"},
            "mqtt": {
                "localBrokerCredentials": encrypt("A1B-EU-HP00002B", CRED_B, pad_byte=8),
                "mqttRootTopicLevel": "527K",
            },
        },
    },
    {
        "category": "robot",
        "model": "RB03",
        "name": "Sauger",
        "serialNumber": "R2D-EU-VAC0003C",
        "type": "277",
        "variant": None,
        "connectedConfiguration": {
            "firmware": {"version": "y"},
            "mqtt": {
                "localBrokerCredentials": encrypt("R2D-EU-VAC0003C", CRED_C, tail=b'{"more":[1,2]}'),
                "mqttRootTopicLevel": "277",
            },
        },
    },
    {
        "category": "flrc",
        "model": "V15",
        "name": "Akkusauger",
        "serialNumber": "V15-EU-LEC0004D",
        "type": "X",
        "variant": None,
        "connectedConfiguration": None,
    },
    {
        "category": "ec",
        "model": "BP02",
        "name": "Kaputt",
        "serialNumber": "B1G-EU-BAD0005E",
        "type": "664",
        "variant": None,
        "connectedConfiguration": {
            "firmware": {"version": "z"},
            "mqtt": {"localBrokerCredentials": "QUJDREVGR0hJSktMTU5PUA==", "mqttRootTopicLevel": "664"},
        },
    },
]


class State:
    def __init__(self) -> None:
        self.problems: list[str] = []
        self.account_status = "ACTIVE"
        self.provisioned = False
        self.calls: list[str] = []


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        return None

    def do_GET(self) -> None:
        self._route("GET")

    def do_POST(self) -> None:
        self._route("POST")

    def _reply(self, status: int, body: bytes | str = b"") -> None:
        if isinstance(body, str):
            body = body.encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _route(self, method: str) -> None:
        state: State = self.server.state  # type: ignore[attr-defined]
        url = urlsplit(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        state.calls.append(f"{method} {url.path}")
        if self.headers.get("Accept-Encoding") != "identity":
            state.problems.append(f"{url.path}: Accept-Encoding")
        if self.headers.get("User-Agent") != USER_AGENT:
            self._reply(429, "error code: 1015")
            return
        if "iot-credentials" in url.path:
            state.problems.append("iot-credentials was called")
            self._reply(500)
            return
        query = dict(parse_qsl(url.query))
        if url.path == "/v1/provisioningservice/application/Android/version" and method == "GET":
            state.provisioned = True
            self._reply(200, '"5.0.21061"')
            return
        if not state.provisioned:
            state.problems.append(f"{url.path} before provisioning")
            self._reply(401)
            return
        if self.headers.get("Authorization") and url.path != "/v3/manifest":
            state.problems.append(f"Authorization on {url.path}")
        if url.path.startswith("/v3/userregistration/email/") and method == "POST":
            if self.headers.get("Content-Type") != "application/json":
                state.problems.append(f"{url.path}: content type")
            try:
                payload = json.loads(raw.decode("utf-8"))
            except ValueError:
                state.problems.append(f"{url.path}: body is not JSON")
                self._reply(400)
                return
            step = url.path.rsplit("/", 1)[1]
            if step == "userstatus":
                if query != {"country": "DE"} or payload != {"email": EMAIL}:
                    state.problems.append(f"userstatus {query} {payload}")
                self._reply(200, json.dumps({"accountStatus": state.account_status, "authenticationMethod": "EMAIL_PWD_2FA"}))
                return
            if step == "auth":
                if query != {"country": "DE", "culture": "de-DE"} or payload != {"email": EMAIL}:
                    state.problems.append(f"auth {query} {payload}")
                self._reply(200, json.dumps({"challengeId": CHALLENGE}))
                return
            if step == "verify":
                if query != {"country": "DE", "culture": "de-DE"}:
                    state.problems.append(f"verify query {query}")
                if payload.get("challengeId") != CHALLENGE or payload.get("email") != EMAIL:
                    state.problems.append("verify challenge or email")
                if payload.get("otpCode") != CODE or payload.get("password") != PASSWORD:
                    self._reply(401, '{"Message":"Unable to authenticate user."}')
                    return
                self._reply(200, json.dumps({"token": TOKEN, "tokenType": "Bearer"}))
                return
        if url.path == "/v3/manifest" and method == "GET":
            if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                self._reply(401)
                return
            self._reply(200, json.dumps(MANIFEST))
            return
        state.problems.append(f"unexpected {method} {url.path}")
        self._reply(404)


class Cloud(ThreadingHTTPServer):
    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.state = State()
        self.daemon_threads = True


def start() -> Cloud:
    server = Cloud()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
