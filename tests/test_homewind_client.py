"""E1 against a local fake Homewind: system/info and fan actions, including 403 without the header."""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from homewind_tokenextractor.homewind_client import (
    DISCOVER_TIMEOUT,
    FIRMWARE_TOO_OLD,
    FULL,
    HEADER,
    NOT_IN_HOMEWIND,
    PROBE_TIMEOUT,
    REFUSED,
    STARTING,
    TOKEN_NOT_ACCEPTED,
    UNREACHABLE,
    UPDATING,
    FAN_TYPE_NOT_SET,
    RESTART_TIMEOUT,
    SET_TO_DYSON,
    HomewindError,
    _error_message,
    _homewind_hostname,
    add,
    discover,
    fan_type,
    probe,
    quiet_http_logs,
    set_fan_type,
    update_token,
    wait_for_fan_type,
    xiaomi_allowed,
    Cancelled,
    add_xiaomi,
)

TOKEN = "0123456789abcdef0123456789abcdef"
OLD = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
NEW = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
FULL_TOKEN = "f" * 32
MAINT_TOKEN = "a" * 32
START_TOKEN = "5" * 32
FORBIDDEN_TOKEN = "0" * 32
MISSING_TOKEN = "c" * 32
REFUSED_TOKEN = "e" * 32
DYSON_TOKEN = "d" * 32

INFO_READY = b"name=Homewind\nversion=1.8.2\nready=1\n"
INFO_STARTING = b"name=Homewind\nversion=1.8.2\nready=0\n"
INFO_OTHER = b"name=Router\nready=1\n"


class _Server:
    def __init__(self, info: bytes) -> None:
        self.info = info
        self.last = {}
        self.type_posts = []
        self.type_answer = 202
        self.after_type = None  # info bytes served after a successful fan/type
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                if urlsplit(self.path).path == "/api/v1/system/info":
                    self._send(200, outer.info)
                else:
                    self._send(404, b"nope")

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length", "0") or 0)
                if length:
                    self.rfile.read(length)
                parsed = urlsplit(self.path)
                query = parse_qs(parsed.query)
                outer.last = {"path": parsed.path, "header": self.headers.get(HEADER), "query": query}
                if self.headers.get(HEADER) != "1":
                    self._send(403, b"Forbidden")
                    return
                token = (query.get("token") or [""])[0]
                if parsed.path.endswith("/fan/type"):
                    outer.type_posts.append((query.get("type") or [""])[0])
                    if outer.type_answer == 202:
                        if outer.after_type is not None:
                            outer.info = outer.after_type
                        self._send(202, b'{"ok":true,"job":"restart"}')
                    elif isinstance(outer.type_answer, tuple):
                        self._send(*outer.type_answer)
                    else:
                        self._send(409, b'{"ok":false,"error":"fan_type_already_set"}')
                    return
                if parsed.path.endswith("/fan/update"):
                    if "oldToken" not in query or "newToken" not in query:
                        self._send(400, b"Missing oldToken or token parameter")
                        return
                    if (query.get("oldToken") or [""])[0] == MISSING_TOKEN:
                        self._send(404, b"not found")
                        return
                    self._send(200, b"OK")
                    return
                self._send(*_add_response(token))

            def _send(self, status: int, body: bytes) -> None:
                self.send_response(status)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, fmt: str, *args) -> None:
                return None

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self._httpd.server_address[1]}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


def _add_response(token: str):
    if token == FULL_TOKEN:
        return 500, b"Failed to add fan"
    if token == MAINT_TOKEN:
        return 409, b"Maintenance active"
    if token == START_TOKEN:
        return 503, b"System not ready"
    if token == FORBIDDEN_TOKEN:
        return 403, b"Forbidden"
    if token == REFUSED_TOKEN:
        return 500, b"Internal error"
    if token == DYSON_TOKEN:
        return 400, b"Missing serial, ptype, cred or ip"
    if token != TOKEN:
        return 400, b"Invalid fan token"
    return 200, b"OK"


@pytest.fixture()
def homewind():
    server = _Server(INFO_READY)
    try:
        yield server
    finally:
        server.close()


def test_timeouts_match_the_concept():
    assert DISCOVER_TIMEOUT == 3.0
    assert PROBE_TIMEOUT == 2.0


def test_hostname_filter_keeps_only_homewind():
    assert _homewind_hostname("homewind-a1b2c3d4.local.") == "homewind-a1b2c3d4"
    assert _homewind_hostname("HOMEWIND-AABBCCDD.local") == "homewind-aabbccdd"
    assert _homewind_hostname("", "homewind-aabbccdd._http._tcp.local.") == "homewind-aabbccdd"
    assert _homewind_hostname("printer.local.", "Living Room._http._tcp.local.") == ""
    assert _homewind_hostname("homewind-.local") == ""


def test_probe_accepts_a_ready_homewind_and_builds_the_label(homewind):
    device = probe(homewind.host, hostname="homewind-a1b2c3d4.local", address="192.168.1.40")
    assert device is not None
    assert device.version == "1.8.2"
    assert device.label == "Homewind a1b2c3d4 · 192.168.1.40"


def test_probe_rejects_not_ready_or_other_device():
    starting = _Server(INFO_STARTING)
    other = _Server(INFO_OTHER)
    try:
        assert probe(starting.host) is None
        assert probe(other.host) is None
    finally:
        starting.close()
        other.close()


def test_discover_probes_candidates_and_skips_the_unreachable(homewind):
    devices = discover(0.01, browse=lambda _timeout: [homewind.host, "127.0.0.1:1", homewind.host])
    assert [d.host for d in devices] == [homewind.host]


def test_add_sends_the_header_and_token(homewind):
    add(homewind.host, TOKEN.upper())
    assert homewind.last["header"] == "1"
    assert homewind.last["path"].endswith("/fan/add")
    assert homewind.last["query"]["token"] == [TOKEN]


def test_add_error_messages(homewind):
    cases = [
        ("xyz", TOKEN_NOT_ACCEPTED, None),
        (FULL_TOKEN, FULL, 500),
        (MAINT_TOKEN, UPDATING, 409),
        (START_TOKEN, STARTING, 503),
        (FORBIDDEN_TOKEN, FIRMWARE_TOO_OLD, 403),
        (REFUSED_TOKEN, REFUSED, 500),
    ]
    for token, message, status in cases:
        with pytest.raises(HomewindError) as caught:
            add(homewind.host, token)
        assert str(caught.value) == message
        assert caught.value.status == status


def test_post_without_header_is_forbidden(homewind):
    response = requests.post(
        f"http://{homewind.host}/api/v1/action/fan/add",
        params={"token": TOKEN},
        timeout=2,
    )
    assert response.status_code == 403


def test_update_token_uses_the_firmware_parameter_names(homewind):
    update_token(homewind.host, OLD, NEW)
    assert homewind.last["header"] == "1"
    assert homewind.last["query"]["oldToken"] == [OLD]
    assert homewind.last["query"]["newToken"] == [NEW]


def test_update_reports_a_missing_fan(homewind):
    with pytest.raises(HomewindError) as caught:
        update_token(homewind.host, MISSING_TOKEN, NEW)
    assert str(caught.value) == NOT_IN_HOMEWIND
    assert caught.value.status == 404


def test_unreachable_homewind():
    with pytest.raises(HomewindError) as caught:
        add("127.0.0.1:1", TOKEN, timeout=0.5)
    assert str(caught.value) == UNREACHABLE
    assert caught.value.status is None


# -- fan type (Homewind with Dyson support) ----------------------------------------

def _info(fan: str = None, ready: str = "1") -> bytes:
    lines = ["name=Homewind", "version=2.6.0", f"ready={ready}"]
    if fan is not None:
        lines.append(f"fan_type={fan}")
    return ("\n".join(lines) + "\n").encode()


class _Clock:
    """Fake time so the reboot waits run instantly."""

    def __init__(self) -> None:
        self.now = 0.0

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def __call__(self) -> float:
        return self.now


def test_fan_type_line_missing_means_legacy_firmware(homewind):
    assert fan_type(homewind.host) == ""
    assert xiaomi_allowed("")


def test_fan_type_values():
    for value, allowed in (("xiaomi", True), ("dyson", False), ("none", False), ("unknown", False)):
        server = _Server(_info(value))
        try:
            assert fan_type(server.host) == value
            assert xiaomi_allowed(value) is allowed
        finally:
            server.close()


def test_fan_type_unreachable():
    with pytest.raises(HomewindError) as caught:
        fan_type("127.0.0.1:1", timeout=0.5)
    assert str(caught.value) == UNREACHABLE


def test_wait_for_fan_type_gives_up_while_unknown():
    server = _Server(_info("unknown"))
    clock = _Clock()
    try:
        with pytest.raises(HomewindError) as caught:
            wait_for_fan_type(server.host, timeout=10, poll=2.5, sleep=clock.sleep, clock=clock)
        assert str(caught.value) == STARTING
    finally:
        server.close()


def test_wait_for_fan_type_times_out_when_unreachable():
    clock = _Clock()
    with pytest.raises(HomewindError) as caught:
        wait_for_fan_type("127.0.0.1:1", timeout=5, poll=2.5, sleep=clock.sleep, clock=clock)
    assert str(caught.value) == UNREACHABLE
    with pytest.raises(HomewindError) as caught:
        wait_for_fan_type("127.0.0.1:1", timeout=5, poll=2.5, sleep=clock.sleep, clock=clock, want="xiaomi")
    assert str(caught.value) == RESTART_TIMEOUT


def test_wait_for_fan_type_fails_fast_when_unreachable_is_not_retried():
    clock = _Clock()
    with pytest.raises(HomewindError) as caught:
        wait_for_fan_type("127.0.0.1:1", timeout=30, sleep=clock.sleep, clock=clock, retry_unreachable=False)
    assert str(caught.value) == UNREACHABLE
    assert clock.now == 0.0


def test_set_fan_type_posts_with_header_and_waits_for_the_new_type():
    server = _Server(_info("none"))
    server.after_type = _info("xiaomi")
    clock = _Clock()
    try:
        assert set_fan_type(server.host, "xiaomi", sleep=clock.sleep, clock=clock) == "xiaomi"
        assert server.type_posts == ["xiaomi"]
        assert server.last["header"] == "1"
    finally:
        server.close()


def test_set_fan_type_keeps_waiting_while_homewind_still_says_none():
    server = _Server(_info("none"))  # never switches
    clock = _Clock()
    try:
        with pytest.raises(HomewindError) as caught:
            set_fan_type(server.host, "xiaomi", wait=10, sleep=clock.sleep, clock=clock)
        assert str(caught.value) == RESTART_TIMEOUT
    finally:
        server.close()


def test_set_fan_type_409_returns_the_current_type():
    server = _Server(_info("dyson"))
    server.type_answer = 409
    clock = _Clock()
    try:
        assert set_fan_type(server.host, "xiaomi", sleep=clock.sleep, clock=clock) == "dyson"
    finally:
        server.close()


def test_set_fan_type_rejects_other_values():
    with pytest.raises(ValueError):
        set_fan_type("127.0.0.1:1", "none")


@pytest.mark.parametrize(
    "status, body, message",
    [
        (400, "Invalid fan token", TOKEN_NOT_ACCEPTED),
        (400, "Missing required parameter", TOKEN_NOT_ACCEPTED),
        (400, "Missing serial, ptype, cred or ip", SET_TO_DYSON),
        (409, "fan_type_not_set", FAN_TYPE_NOT_SET),
        (409, "Maintenance active", UPDATING),
        (409, "ERR:full", FULL),
        (409, "no_free_slot", FULL),
        (409, "something new", REFUSED),
        (500, "Failed to add fan", FULL),
        (500, "boom", REFUSED),
        (503, "System not ready", STARTING),
        (503, "Fan controller not available", STARTING),
        (503, '{"error":"MAINTENANCE_MODE","reason":"ota"}', UPDATING),
        (403, "Forbidden", FIRMWARE_TOO_OLD),
    ],
)
def test_error_mapping_follows_the_homewind_answers(status, body, message):
    assert _error_message(status, body) == message


# -- no secrets in logs or exceptions -------------------------------------------------

def test_unreachable_add_does_not_leak_the_token(caplog):
    caplog.set_level("DEBUG")
    with pytest.raises(HomewindError) as caught:
        add("127.0.0.1:1", TOKEN, timeout=0.5)
    exc = caught.value
    chain = []
    while exc is not None:
        chain.append(repr(exc))
        exc = exc.__cause__ or exc.__context__  # also the suppressed context
    assert len(chain) == 1
    assert TOKEN not in " ".join(chain)
    assert TOKEN not in caplog.text


def test_failed_add_does_not_log_the_token(homewind, caplog):
    quiet_http_logs()  # the app calls this at start
    caplog.set_level("DEBUG")
    with pytest.raises(HomewindError):
        add(homewind.host, FULL_TOKEN)
    assert FULL_TOKEN not in caplog.text


def test_full_matches_the_word_only():
    assert _error_message(409, "Removed successfully, retry") == REFUSED
    assert _error_message(409, "full") == FULL


def test_set_fan_type_other_409_is_an_error_not_a_wait():
    server = _Server(_info("none"))
    server.type_answer = (409, b"Maintenance active")
    clock = _Clock()
    try:
        with pytest.raises(HomewindError) as caught:
            set_fan_type(server.host, "xiaomi", sleep=clock.sleep, clock=clock)
        assert str(caught.value) == UPDATING
        assert clock.now == 0.0
    finally:
        server.close()


def test_wait_for_fan_type_raises_other_errors_at_once(monkeypatch):
    import homewind_tokenextractor.homewind_client as hc

    def forbidden(target, timeout=2.0):
        raise HomewindError(FIRMWARE_TOO_OLD, status=403)

    monkeypatch.setattr(hc, "fan_type", forbidden)
    clock = _Clock()
    with pytest.raises(HomewindError) as caught:
        wait_for_fan_type("x", timeout=30, sleep=clock.sleep, clock=clock)
    assert str(caught.value) == FIRMWARE_TOO_OLD
    assert clock.now == 0.0


def test_wait_for_fan_type_retries_503(monkeypatch):
    import homewind_tokenextractor.homewind_client as hc

    answers = [HomewindError(STARTING, status=503), "xiaomi"]

    def flaky(target, timeout=2.0):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(hc, "fan_type", flaky)
    clock = _Clock()
    assert wait_for_fan_type("x", timeout=30, sleep=clock.sleep, clock=clock, retry_unreachable=False) == "xiaomi"


def _stub_flow(monkeypatch, set_result="xiaomi", add_errors=()):
    import homewind_tokenextractor.homewind_client as hc

    calls = []
    errors = list(add_errors)
    monkeypatch.setattr(hc, "set_fan_type", lambda target, kind, **kw: calls.append(("type", kind)) or set_result)
    monkeypatch.setattr(hc, "wait_for_fan_type", lambda target, **kw: calls.append(("wait", kw.get("want"))) or "xiaomi")

    def fake_add(target, token, timeout=5.0):
        calls.append(("add", token))
        if errors:
            raise errors.pop(0)

    monkeypatch.setattr(hc, "add", fake_add)
    return calls


def test_add_xiaomi_does_not_send_the_token_when_homewind_became_dyson(monkeypatch):
    calls = _stub_flow(monkeypatch, set_result="dyson")
    with pytest.raises(HomewindError) as caught:
        add_xiaomi("x", TOKEN, set_type=True)
    assert str(caught.value) == SET_TO_DYSON
    assert calls == [("type", "xiaomi")]


def test_add_xiaomi_stops_when_cancelled_after_the_type_change(monkeypatch):
    calls = _stub_flow(monkeypatch)
    with pytest.raises(Cancelled):
        add_xiaomi("x", TOKEN, set_type=True, cancelled=lambda: True)
    assert ("add", TOKEN) not in calls


def test_add_xiaomi_retries_once_while_homewind_still_reboots(monkeypatch):
    calls = _stub_flow(monkeypatch, add_errors=[HomewindError(UNREACHABLE)])
    status = []
    add_xiaomi("x", TOKEN, set_type=True, status=status.append)
    assert calls == [("type", "xiaomi"), ("add", TOKEN), ("wait", "xiaomi"), ("add", TOKEN)]
    assert status[0] and status[-1] == ""


def test_add_xiaomi_without_type_change_just_adds(monkeypatch):
    calls = _stub_flow(monkeypatch)
    add_xiaomi("x", TOKEN)
    assert calls == [("add", TOKEN)]


def test_add_to_a_dyson_homewind_maps_to_the_dyson_message(homewind):
    with pytest.raises(HomewindError) as caught:
        add(homewind.host, DYSON_TOKEN)
    assert str(caught.value) == SET_TO_DYSON


@pytest.mark.parametrize(
    "error",
    [HomewindError(STARTING, status=503), HomewindError(FAN_TYPE_NOT_SET, status=409)],
)
def test_add_xiaomi_retries_once_on_503_or_type_not_loaded_yet(monkeypatch, error):
    calls = _stub_flow(monkeypatch, add_errors=[error])
    add_xiaomi("x", TOKEN, set_type=True)
    assert calls == [("type", "xiaomi"), ("add", TOKEN), ("wait", "xiaomi"), ("add", TOKEN)]


def test_add_xiaomi_does_not_retry_other_errors(monkeypatch):
    calls = _stub_flow(monkeypatch, add_errors=[HomewindError(FULL, status=500)])
    with pytest.raises(HomewindError):
        add_xiaomi("x", TOKEN, set_type=True)
    assert calls == [("type", "xiaomi"), ("add", TOKEN)]


def test_wait_for_fan_type_keeps_the_maintenance_message(monkeypatch):
    import homewind_tokenextractor.homewind_client as hc

    def maintenance(target, timeout=2.0):
        raise HomewindError(UPDATING, status=503)

    monkeypatch.setattr(hc, "fan_type", maintenance)
    clock = _Clock()
    with pytest.raises(HomewindError) as caught:
        wait_for_fan_type("x", timeout=5, sleep=clock.sleep, clock=clock)
    assert str(caught.value) == UPDATING
