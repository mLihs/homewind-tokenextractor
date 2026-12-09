"""Dyson account login, as in Homewind's fan setup.

E-mail, then the code Dyson sends, then the code together with the password.
The device list carries the local MQTT password, encrypted. Nothing is written
to disk. The login token is dropped after the list has been read.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import requests
from Crypto.Cipher import AES

USER_AGENT = "okhttp/4.12.0"
_KEY = bytes(range(1, 33))
_IV = bytes(16)

_CULTURE = {
    "DE": "de-DE",
    "AT": "de-AT",
    "CH": "de-CH",
    "GB": "en-GB",
    "US": "en-US",
    "AU": "en-AU",
    "CA": "en-CA",
    "FR": "fr-FR",
    "NL": "nl-NL",
    "IT": "it-IT",
    "ES": "es-ES",
    "CN": "zh-CN",
}


class DysonCloudError(Exception):
    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


def culture_for(country: str) -> str:
    country = country.strip().upper()
    return _CULTURE.get(country, f"en-{country}" if country else "de-DE")


def http_error(step: str, status: int) -> str:
    if status == 0:
        return f"Dyson {step}: keine Verbindung"
    text = f"Dyson {step}: HTTP {status}"
    if status == 429:
        text += " (zu viele Versuche oder User-Agent geblockt)"
    if status == 401:
        text += " (Code oder Passwort falsch)"
    return text


def decrypt_credential(encrypted_b64: str) -> str:
    """localBrokerCredentials -> apPasswordHash. Ignores padding and bytes after the JSON."""
    raw = "".join(encrypted_b64.split())
    if not raw:
        return ""
    raw += "=" * (-len(raw) % 4)
    try:
        enc = base64.b64decode(raw, validate=False)
    except (ValueError, TypeError):
        return ""
    if not enc or len(enc) % 16:
        return ""
    plain = AES.new(_KEY, AES.MODE_CBC, _IV).decrypt(enc)
    start = plain.find(b"{")
    if start < 0:
        return ""
    try:
        text = plain[start:].decode("utf-8")
        obj, _ = json.JSONDecoder().raw_decode(text)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return ""
    value = obj.get("apPasswordHash") if isinstance(obj, dict) else ""
    return value if isinstance(value, str) else ""


@dataclass
class DysonDevice:
    name: str
    model: str
    serial: str
    type: str
    variant: str
    mqtt_type: str
    firmware: str
    category: str
    credential: str = field(default="", repr=False)
    support: str = ""

    @property
    def selectable(self) -> bool:
        return bool(self.credential and self.mqtt_type)

    def label(self) -> str:
        name = self.name or "Dyson"
        kind = self.model or self.type or "Dyson"
        if not self.mqtt_type:
            topic = "kein MQTT"
        elif not self.credential:
            topic = f"{self.mqtt_type} · Zugangsdaten nicht lesbar"
        else:
            topic = self.mqtt_type
        return f"{name}  ·  {kind}  ·  {topic}"


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


class DysonClient:
    def __init__(self, country: str = "DE", base_url: str | None = None, timeout: float = 15) -> None:
        self.country = (country or "DE").strip().upper() or "DE"
        self.culture = culture_for(self.country)
        if base_url:
            self.base_url = base_url.rstrip("/")
        elif self.country == "CN":
            self.base_url = "https://appapi.cp.dyson.cn"
        else:
            self.base_url = "https://appapi.cp.dyson.com"
        self.timeout = timeout
        self._token = ""
        self._challenge = ""
        self._provisioned = False
        self._http = requests.Session()
        if self.base_url.startswith(("http://127.0.0.1", "http://localhost")):
            self._http.trust_env = False

    def close(self) -> None:
        self._token = ""
        self._challenge = ""
        self._http.close()

    def request_code(self, email: str) -> None:
        self._challenge = ""
        self._token = ""
        if not self._provisioned:
            response = self._call("GET", "/v1/provisioningservice/application/Android/version")
            if response.status_code != 200:
                raise DysonCloudError(http_error("Provisioning", response.status_code), response.status_code)
            self._provisioned = True
        body = {"email": email}
        response = self._call(
            "POST", "/v3/userregistration/email/userstatus?country=" + quote(self.country), body
        )
        if response.status_code != 200:
            raise DysonCloudError(http_error("Kontostatus", response.status_code), response.status_code)
        account = _field(response, "accountStatus")
        if account != "ACTIVE":
            raise DysonCloudError(f"Dyson: Konto nicht aktiv ({account or 'unbekannt'})")
        response = self._call(
            "POST",
            "/v3/userregistration/email/auth?country=" + quote(self.country) + "&culture=" + quote(self.culture),
            body,
        )
        if response.status_code != 200:
            raise DysonCloudError(http_error("Code anfordern", response.status_code), response.status_code)
        self._challenge = _field(response, "challengeId")
        if not self._challenge:
            raise DysonCloudError("Dyson: Antwort ohne challengeId")

    def verify(self, email: str, code: str, password: str) -> None:
        if not self._challenge:
            raise DysonCloudError("Dyson: zuerst den Code anfordern")
        body = {"challengeId": self._challenge, "email": email, "otpCode": code, "password": password}
        response = self._call(
            "POST",
            "/v3/userregistration/email/verify?country=" + quote(self.country) + "&culture=" + quote(self.culture),
            body,
        )
        if response.status_code != 200:
            raise DysonCloudError(http_error("Anmeldung", response.status_code), response.status_code)
        self._token = _field(response, "token")
        if not self._token:
            raise DysonCloudError("Dyson: Antwort ohne Token")

    def devices(self) -> list[DysonDevice]:
        if not self._token:
            raise DysonCloudError("Dyson: nicht angemeldet")
        response = self._call("GET", "/v3/manifest", auth=True)
        if response.status_code != 200:
            raise DysonCloudError(http_error("Geräteliste", response.status_code), response.status_code)
        try:
            payload = response.json()
        except ValueError as exc:
            raise DysonCloudError("Dyson Geräteliste: Antwort nicht lesbar") from exc
        if not isinstance(payload, list):
            raise DysonCloudError("Dyson Geräteliste: Antwort nicht lesbar")
        return [_device(item) for item in payload if isinstance(item, dict)]

    def _call(self, method: str, path: str, body: dict | None = None, auth: bool = False) -> requests.Response:
        headers = {"User-Agent": USER_AGENT, "Accept": "*/*", "Accept-Encoding": "identity"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        if auth:
            headers["Authorization"] = "Bearer " + self._token
        try:
            return self._http.request(method, self.base_url + path, headers=headers, data=data, timeout=self.timeout)
        except requests.Timeout as exc:
            raise DysonCloudError("Dyson: keine Antwort") from exc
        except requests.RequestException as exc:
            raise DysonCloudError("Dyson: keine Verbindung") from exc


def _field(response: requests.Response, key: str) -> str:
    try:
        payload = response.json()
    except ValueError:
        return ""
    if not isinstance(payload, dict):
        return ""
    return _text(payload.get(key))


def _device(item: dict) -> DysonDevice:
    cfg = item.get("connectedConfiguration") if isinstance(item.get("connectedConfiguration"), dict) else {}
    firmware = cfg.get("firmware") if isinstance(cfg.get("firmware"), dict) else {}
    mqtt = cfg.get("mqtt") if isinstance(cfg.get("mqtt"), dict) else {}
    encrypted = _text(mqtt.get("localBrokerCredentials"))
    mqtt_type = _text(mqtt.get("mqttRootTopicLevel"))
    credential = decrypt_credential(encrypted) if encrypted else ""
    if not mqtt_type and not encrypted:
        support = "kein MQTT"
    elif encrypted and not credential:
        support = "Entschlüsselung fehlgeschlagen"
    else:
        support = "ok"
    name = _text(item.get("name"))
    model = _text(item.get("model"))
    return DysonDevice(
        name=name or (f"Dyson {model}" if model else "Dyson"),
        model=model,
        serial=_text(item.get("serialNumber")),
        type=_text(item.get("type")),
        variant=_text(item.get("variant")),
        mqtt_type=mqtt_type,
        firmware=_text(firmware.get("version")),
        category=_text(item.get("category")),
        credential=credential,
        support=support,
    )
