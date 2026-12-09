"""Find a Dyson fan on the LAN via mDNS `_dyson_mqtt._tcp`.

The instance name is `<prefix>_<serial>`. The prefix is not the product type
that belongs in the MQTT topic (a TP09 advertises `438` and answers to `438E`).
"""

from __future__ import annotations

import time


def parse_instance(name: str) -> tuple[str, str] | None:
    """`438_Y5D-EU-RFA0001A._dyson_mqtt._tcp.local.` -> (`438`, `Y5D-EU-RFA0001A`)."""
    host = name.split("._", 1)[0]
    sep = host.find("_")
    if sep <= 0 or sep >= len(host) - 1:
        return None
    return host[:sep], host[sep + 1 :]


def instance_matches(name: str, serial: str) -> bool:
    parsed = parse_instance(name)
    return bool(serial) and parsed is not None and parsed[1].upper() == serial.upper()


def find_fans(timeout: float = 6.0) -> dict[str, tuple[str, str]]:
    """Map a serial (upper case) to `(ipv4, mDNS prefix)`. Blocks; call off the UI thread."""
    from zeroconf import ServiceBrowser, Zeroconf

    found: dict[str, tuple[str, str]] = {}

    class _Listener:
        def add_service(self, zc: Zeroconf, type_: str, name: str) -> None:
            info = zc.get_service_info(type_, name, timeout=3000)
            parsed = parse_instance(name)
            if not parsed or info is None:
                return
            prefix, serial = parsed
            addresses = info.parsed_addresses()
            ipv4 = next((addr for addr in addresses if ":" not in addr), "")
            if ipv4:
                found[serial.upper()] = (ipv4, prefix)

        def update_service(self, zc: Zeroconf, type_: str, name: str) -> None:
            self.add_service(zc, type_, name)

        def remove_service(self, zc: Zeroconf, type_: str, name: str) -> None:
            return None

    zc = Zeroconf()
    browser = ServiceBrowser(zc, "_dyson_mqtt._tcp.local.", _Listener())
    try:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            time.sleep(0.2)
    finally:
        browser.cancel()
        zc.close()
    return found
