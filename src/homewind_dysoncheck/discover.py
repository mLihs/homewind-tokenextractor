"""Find a Dyson fan on the LAN via mDNS `_dyson_mqtt._tcp`.

The instance name is `<prefix>_<serial>`. The prefix is not the product type
that belongs in the MQTT topic (a TP09 advertises `438` and answers to `438E`).
"""

from __future__ import annotations

import ipaddress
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


def is_lan_ipv4(text: str) -> bool:
    """A private or link-local IPv4 address: the only kind a fan at home can have."""
    try:
        addr = ipaddress.ip_address(text.strip())
    except ValueError:
        return False
    return addr.version == 4 and (addr.is_private or addr.is_link_local) and not (
        addr.is_loopback or addr.is_unspecified or addr.is_multicast
    )


def resolve(seen: dict[str, tuple[set[str], str]]) -> dict[str, tuple[str, str]]:
    """Serial -> `(ipv4, prefix)`. The address is empty when answers disagree, so it is not filled in."""
    return {serial: (next(iter(addrs)) if len(addrs) == 1 else "", prefix) for serial, (addrs, prefix) in seen.items()}


def find_fans(timeout: float = 6.0) -> dict[str, tuple[str, str]]:
    """Map a serial (upper case) to `(ipv4, mDNS prefix)`. Blocks; call off the UI thread.

    Any device on the network can answer for a serial, and the fan password goes
    to this address in plain text: only LAN addresses count, and a serial with
    more than one address gets none.
    """
    from zeroconf import ServiceBrowser, Zeroconf

    seen: dict[str, tuple[set[str], str]] = {}

    class _Listener:
        def add_service(self, zc: Zeroconf, type_: str, name: str) -> None:
            info = zc.get_service_info(type_, name, timeout=3000)
            parsed = parse_instance(name)
            if not parsed or info is None:
                return
            prefix, serial = parsed
            for addr in info.parsed_addresses():
                if is_lan_ipv4(addr):
                    seen.setdefault(serial.upper(), (set(), prefix))[0].add(addr)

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
    return resolve(seen)
