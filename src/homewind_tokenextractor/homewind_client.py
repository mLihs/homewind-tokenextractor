"""Find a Homewind on the LAN and add or update a fan token.

Discovery browses ``_http._tcp`` and keeps hosts named ``homewind-…``, then
checks ``GET /api/v1/system/info``. Actions are ``POST`` with ``X-Homewind: 1``.
``discover`` blocks for a few seconds; call it off the UI thread.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import Callable, Iterable, List, Optional, Union
from urllib.parse import urlsplit

import requests
from zeroconf import ServiceBrowser, Zeroconf

from .fans import is_valid_token

_LOGGER = logging.getLogger("homewind_tokenextractor.homewind")

DISCOVER_TIMEOUT = 3.0
PROBE_TIMEOUT = 2.0
ACTION_TIMEOUT = 5.0

HEADER = "X-Homewind"
SERVICE_TYPE = "_http._tcp.local."

FAN_TYPE_TIMEOUT = 30.0
FAN_TYPE_POLL = 2.5

TOKEN_NOT_ACCEPTED = "Token not accepted"
FIRMWARE_TOO_OLD = "Homewind firmware too old or not a Homewind"
FULL = "Homewind is full (4/4)"
UPDATING = "Homewind is updating, try again later"
STARTING = "Homewind is starting, try again in a moment"
UNREACHABLE = "Homewind not reachable"
NOT_IN_HOMEWIND = "Fan is not in Homewind"
REFUSED = "Homewind refused the request"
ADDED = "Added"
SET_TO_DYSON = "Homewind is set to Dyson fans. To switch, run Fan Reset in Homewind."
FAN_TYPE_NOT_SET = "Homewind has no fan brand set yet"
RESTART_TIMEOUT = "Homewind did not come back after the restart"
RESTARTING = "Homewind is restarting …"

# ``fan_type`` values from ``system/info``. A missing line means firmware
# without the Dyson driver (all releases up to 2.5.0): Xiaomi only.
FAN_TYPE_LEGACY = ""
FAN_TYPE_XIAOMI = "xiaomi"
FAN_TYPE_DYSON = "dyson"
FAN_TYPE_NONE = "none"
FAN_TYPE_UNKNOWN = "unknown"
BRAND_OTHER = "other"

Target = Union["HomewindDevice", str]


class HomewindError(Exception):
    """A Homewind call failed. ``str(exc)`` is the text for the fan tile."""

    def __init__(self, message: str, status: Optional[int] = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class HomewindDevice:
    """One Homewind that answered ``system/info`` with ``name=Homewind`` and ``ready=1``."""

    host: str
    address: str
    hostname: str
    version: str
    fan_type: str = FAN_TYPE_LEGACY  # as in system/info; "" = firmware without the line

    @property
    def brand(self) -> str:
        """``xiaomi``, ``dyson``, ``none`` (not chosen), ``unknown`` (starting) or ``other``.

        Legacy firmware (no ``fan_type`` line) is Xiaomi; ``other`` is a brand this app does not know.
        """
        if self.fan_type in (FAN_TYPE_LEGACY, FAN_TYPE_XIAOMI):
            return FAN_TYPE_XIAOMI
        if self.fan_type in (FAN_TYPE_DYSON, FAN_TYPE_NONE, FAN_TYPE_UNKNOWN):
            return self.fan_type
        return BRAND_OTHER

    @property
    def label(self) -> str:
        ident = _hex_id(self.hostname)
        place = self.address or ("" if ident else self.host)
        if ident and place:
            return f"Homewind {ident} · {place}"
        if ident:
            return f"Homewind {ident}"
        return f"Homewind · {self.address or self.host}"


def probe(
    host: str,
    *,
    hostname: str = "",
    address: str = "",
    timeout: float = PROBE_TIMEOUT,
) -> Optional[HomewindDevice]:
    """Return the device when ``host`` is a ready Homewind, else None."""
    try:
        response = requests.get(f"{_base(host)}/api/v1/system/info", timeout=timeout)
    except requests.RequestException as exc:
        _LOGGER.debug("probe %s failed: %s", host, type(exc).__name__)
        return None
    if response.status_code != 200:
        return None
    info = _parse_info(response.text)
    if info.get("name") != "Homewind" or info.get("ready") != "1":
        return None
    hostname = hostname or _hostname_of(host)
    address = address or _address_of(host)
    return HomewindDevice(
        host=host,
        address=address,
        hostname=hostname,
        version=info.get("version", ""),
        fan_type=info.get("fan_type", FAN_TYPE_LEGACY).strip().lower(),
    )


def discover(
    timeout: float = DISCOVER_TIMEOUT,
    browse: Optional[Callable[[float], Iterable[object]]] = None,
) -> List[HomewindDevice]:
    """Browse ``_http._tcp`` for ``timeout`` seconds and probe each ``homewind-`` host."""
    found: List[HomewindDevice] = []
    seen = set()
    for hit in (browse or _browse_http)(timeout):
        host, hostname, address = _hit(hit)
        device = probe(host, hostname=hostname, address=address)
        if device is None:
            continue
        key = (device.address or device.hostname or device.host).lower()
        if key in seen:
            continue
        seen.add(key)
        found.append(device)
    return found


def quiet_http_logs() -> None:
    """Keep ``urllib3`` below DEBUG: its request lines contain the URL, and the
    Xiaomi ``fan/add`` URL carries the token. Call once at app start."""
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def fan_type(target: Target, timeout: float = PROBE_TIMEOUT) -> str:
    """Read ``fan_type`` from ``system/info``.

    Returns ``""`` (line missing, firmware without the Dyson driver), ``xiaomi``,
    ``dyson``, ``none`` or ``unknown``. Any other value is returned as is.
    Raises ``HomewindError(UNREACHABLE)`` when Homewind does not answer.
    """
    info = _info(_host_of(target), timeout)
    return info.get("fan_type", FAN_TYPE_LEGACY).strip().lower()


def xiaomi_allowed(kind: str) -> bool:
    """True when a Xiaomi token can be added to a Homewind with this ``fan_type``."""
    return kind in (FAN_TYPE_LEGACY, FAN_TYPE_XIAOMI)


def wait_for_fan_type(
    target: Target,
    timeout: float = FAN_TYPE_TIMEOUT,
    poll: float = FAN_TYPE_POLL,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    want: Optional[str] = None,
    retry_unreachable: bool = True,
) -> str:
    """Poll ``system/info`` until ``fan_type`` is known (not ``unknown``).

    With ``want``, keep polling until ``fan_type`` equals it (after ``fan/type``
    Homewind may still answer ``none`` until it reboots). Retries while Homewind
    answers ``unknown``, 503, or (with ``retry_unreachable``) not at all; any
    other error is raised at once. Gives up after ``timeout`` seconds.
    """
    deadline = clock() + timeout
    while True:
        last_error: Optional[HomewindError] = None
        kind: Optional[str] = None
        try:
            kind = fan_type(target)
        except HomewindError as exc:
            retry = exc.status == 503 or (str(exc) == UNREACHABLE and retry_unreachable)
            if not retry:
                raise
            last_error = exc
        if kind is not None and kind != FAN_TYPE_UNKNOWN and (want is None or kind == want):
            return kind
        if clock() >= deadline:
            if want is not None:
                raise HomewindError(RESTART_TIMEOUT)
            if last_error is not None:
                raise HomewindError(str(last_error), status=last_error.status)
            raise HomewindError(STARTING)
        sleep(poll)


def set_fan_type(
    target: Target,
    kind: str,
    timeout: float = ACTION_TIMEOUT,
    wait: float = FAN_TYPE_TIMEOUT,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> str:
    """Set the fan brand on a Homewind that has none (``fan_type=none``).

    ``POST /api/v1/action/fan/type?type=<kind>``. Homewind answers 202 and
    reboots; this waits (at most ``wait`` seconds in total) until it reports the
    new type. A 409 ``fan_type_already_set`` means the type was set meanwhile;
    the current type is returned and may differ from ``kind``, so check it.
    The choice stays until a Fan Reset in Homewind; ask the user first.
    """
    if kind not in (FAN_TYPE_XIAOMI, FAN_TYPE_DYSON):
        raise ValueError(f"unsupported fan type: {kind!r}")
    host = _host_of(target)
    started = clock()
    response = _request("POST", host, "/api/v1/action/fan/type", {"type": kind}, timeout)
    if response.status_code == 409 and "fan_type_already_set" in response.text.lower():
        return wait_for_fan_type(host, timeout=wait, sleep=sleep, clock=clock)
    if response.status_code != 202:
        raise HomewindError(_error_message(response.status_code, response.text), status=response.status_code)
    # Give the reboot a head start so the first poll does not hit the old state.
    sleep(FAN_TYPE_POLL)
    left = max(0.0, wait - (clock() - started))
    return wait_for_fan_type(host, timeout=left, sleep=sleep, clock=clock, want=kind)


def add(target: Target, token: str, timeout: float = ACTION_TIMEOUT) -> None:
    """``POST /api/v1/action/fan/add`` for a Xiaomi token. Raises ``HomewindError`` with a tile message.

    The token goes in the query string because that is how Homewind reads it.
    Check ``fan_type`` first (``xiaomi_allowed``); a Dyson Homewind rejects tokens.
    """
    _post(_host_of(target), "/api/v1/action/fan/add", {"token": _token(token)}, timeout)


class Cancelled(Exception):
    """The user left (Sign out, reload) before the add finished."""


def add_xiaomi(
    target: Target,
    token: str,
    set_type: bool = False,
    cancelled: Callable[[], bool] = lambda: False,
    status: Callable[[str], None] = lambda _text: None,
) -> None:
    """Add a Xiaomi token; with ``set_type``, first set an unset Homewind to Xiaomi.

    After ``fan/type`` Homewind reboots. If it still reboots when the token is
    sent (unreachable), wait for it once more and retry once.
    """
    if not set_type:
        add(target, token)
        return
    status(RESTARTING)
    kind = set_fan_type(target, FAN_TYPE_XIAOMI)
    if not xiaomi_allowed(kind):
        raise HomewindError(SET_TO_DYSON if kind == FAN_TYPE_DYSON else FAN_TYPE_NOT_SET)
    if cancelled():
        raise Cancelled()
    status("")
    try:
        add(target, token)
    except HomewindError as exc:
        # Right after the reboot Homewind may not answer yet (unreachable), still
        # start (503), or not have loaded the new type (409 fan_type_not_set).
        # A read timeout also maps to unreachable; fan/add is idempotent, so a
        # second send of the same token is harmless.
        if not (str(exc) in (UNREACHABLE, FAN_TYPE_NOT_SET) or exc.status == 503):
            raise
        status(RESTARTING)
        wait_for_fan_type(target, want=FAN_TYPE_XIAOMI)
        if cancelled():
            raise Cancelled()
        status("")
        add(target, token)


def update_token(target: Target, old_token: str, new_token: str, timeout: float = ACTION_TIMEOUT) -> None:
    """``POST /api/v1/action/fan/update``.

    The firmware reads ``oldToken`` and ``newToken`` (the WebUI names). The
    documented ``old_token`` / ``new_token`` query names are ignored.
    """
    _post(
        _host_of(target),
        "/api/v1/action/fan/update",
        {"oldToken": _token(old_token), "newToken": _token(new_token)},
        timeout,
    )


def _request(method: str, host: str, path: str, params: Optional[dict], timeout: float) -> requests.Response:
    """One HTTP call. Connection errors become ``HomewindError(UNREACHABLE)``.

    The exception is raised ``from None``: a ``requests`` error repeats the URL,
    and for ``fan/add`` the URL carries the token.
    """
    headers = {HEADER: "1"} if method == "POST" else None
    failed = False
    try:
        return requests.request(method, f"{_base(host)}{path}", params=params, headers=headers, timeout=timeout)
    except requests.RequestException:
        failed = True
    # Raised outside the except block, so the requests error is not even in __context__.
    if failed:
        raise HomewindError(UNREACHABLE)
    raise AssertionError("unreachable")


def _info(host: str, timeout: float) -> dict:
    response = _request("GET", host, "/api/v1/system/info", None, timeout)
    if response.status_code != 200:
        raise HomewindError(_error_message(response.status_code, response.text), status=response.status_code)
    return _parse_info(response.text)


def _post(host: str, path: str, params: dict, timeout: float) -> None:
    response = _request("POST", host, path, params, timeout)
    if response.status_code == 200:
        return
    raise HomewindError(_error_message(response.status_code, response.text), status=response.status_code)


def _error_message(status: int, body: str) -> str:
    """Tile text for a failed Homewind call.

    Homewind answers plain text without an ``ERR:`` prefix (firmware 2.x); older
    builds and the docs used ``ERR:<text>``. Match on the text, not only the status.
    """
    text = (body or "").strip().lower()
    if text.startswith("err:"):
        text = text[4:].strip()
    if status == 400:
        if "serial" in text and "cred" in text:
            # The request reached the Dyson add: Homewind is set to Dyson.
            return SET_TO_DYSON
        return TOKEN_NOT_ACCEPTED
    if status == 403:
        return FIRMWARE_TOO_OLD
    if status == 404:
        return NOT_IN_HOMEWIND
    if status == 409:
        if "fan_type_not_set" in text:
            return FAN_TYPE_NOT_SET
        if re.search(r"\bfull\b", text) or "no_free_slot" in text:
            return FULL
        if "maintenance" in text:
            return UPDATING
        return REFUSED
    if status == 500 and "failed to add fan" in text:
        # Firmware 2.x answers 500 when all 4 places are used (the docs say 409).
        return FULL
    if status == 503:
        if "maintenance" in text:
            return UPDATING
        return STARTING
    return REFUSED


def _token(token: str) -> str:
    token = token.strip().lower()
    if not is_valid_token(token):
        raise HomewindError(TOKEN_NOT_ACCEPTED)
    return token


def _parse_info(text: str) -> dict:
    info = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            info[key.strip()] = value.strip()
    return info


def _browse_http(timeout: float) -> List[tuple]:
    """Listen for ``homewind-`` names, then ask for their addresses.

    Resolving every ``_http._tcp`` device inside the callback blocks the
    listener, so a printer or NAS can use up the whole window and the
    Homewind answer arrives only on the next search. Names are recorded
    immediately. If the first window is empty, listen once more: the first
    question on a cold cache often gets its answer just after that window.
    """
    names: List[str] = []

    class _Listener:
        def add_service(self, zc: Zeroconf, type_: str, name: str) -> None:
            if _homewind_hostname(name) and name not in names:
                names.append(name)

        def update_service(self, zc: Zeroconf, type_: str, name: str) -> None:
            self.add_service(zc, type_, name)

        def remove_service(self, zc: Zeroconf, type_: str, name: str) -> None:
            return None

    zc = Zeroconf()
    browser = ServiceBrowser(zc, SERVICE_TYPE, _Listener())
    try:
        time.sleep(timeout)
        if not names:
            time.sleep(timeout)
        hits: List[tuple] = []
        for name in names:
            hit = _service_hit(zc, name)
            if hit is not None:
                hits.append(hit)
        return hits
    finally:
        browser.cancel()
        zc.close()


def _service_hit(zc: Zeroconf, name: str) -> Optional[tuple]:
    try:
        info = zc.get_service_info(SERVICE_TYPE, name, timeout=2000)
    except Exception as exc:  # noqa: BLE001 - one bad reply should not end the browse
        _LOGGER.debug("service info %s failed: %s", name, type(exc).__name__)
        return None
    if info is None:
        return None
    server = info.server or ""
    if isinstance(server, bytes):
        server = server.decode("utf-8", "replace")
    hostname = _homewind_hostname(server, name)
    if not hostname:
        return None
    address = _ipv4(info.parsed_addresses())
    host = address or f"{hostname}.local"
    return host, f"{hostname}.local", address


def _homewind_hostname(*labels: str) -> str:
    """Host label starting with ``homewind-``, or empty."""
    for label in labels:
        host = label.strip().rstrip(".").lower()
        if host.endswith(".local"):
            host = host[: -len(".local")]
        host = host.split("._", 1)[0]
        if host.startswith("homewind-") and len(host) > len("homewind-"):
            return host
    return ""


def _ipv4(addresses: Iterable[str]) -> str:
    for address in addresses:
        if ":" not in address:
            return address
    return ""


def _hit(hit: object) -> tuple:
    if isinstance(hit, str):
        return hit, _hostname_of(hit), _address_of(hit)
    if isinstance(hit, tuple) and len(hit) == 3:
        return hit
    raise TypeError(f"browse yielded {type(hit).__name__}, expected str or (host, hostname, address)")


def _host_of(target: Target) -> str:
    return target.host if isinstance(target, HomewindDevice) else target


def _base(host: str) -> str:
    raw = host.strip()
    if raw.startswith(("http://", "https://")):
        return raw.rstrip("/")
    if ":" in raw and not raw.startswith("[") and raw.count(":") > 1:
        return f"http://[{raw}]"
    return f"http://{raw}"


def _address_of(host: str) -> str:
    bare = host.strip()
    if bare.startswith(("http://", "https://")):
        bare = urlsplit(bare).netloc
    if bare.startswith("["):
        return bare.split("]")[0][1:]
    host_only = bare.rsplit(":", 1)[0] if bare.count(":") == 1 else bare
    if host_only.replace(".", "").isdigit():
        return host_only
    return ""


def _hostname_of(host: str) -> str:
    bare = host.strip()
    if bare.startswith(("http://", "https://")):
        bare = urlsplit(bare).hostname or ""
    else:
        bare = bare.rsplit(":", 1)[0] if bare.count(":") == 1 else bare
    name = _homewind_hostname(bare)
    return f"{name}.local" if name else ""


def _hex_id(hostname: str) -> str:
    name = _homewind_hostname(hostname)
    if not name:
        return ""
    return name.split("-", 1)[1]
