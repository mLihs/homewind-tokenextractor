"""Dyson Check against a fake cloud and a fake fan. No real account, no real fan."""

from __future__ import annotations

import homewind_tokenextractor
from homewind_dysoncheck import __version__
from homewind_dysoncheck.cloud import DysonClient, DysonCloudError, decrypt_credential, http_error
from homewind_dysoncheck.commands import build_hmod, build_state_set
from homewind_dysoncheck.discover import instance_matches, parse_instance
from homewind_dysoncheck.mask import mask_text
from homewind_dysoncheck.mqtt import build_connect, build_publish
from homewind_dysoncheck.cloud import DysonDevice
from homewind_dysoncheck.runner import run_check

from tests.fake_dyson_broker import BrokerConfig, FakeDysonBroker
from tests.fake_dyson_cloud import CRED_A, CRED_B, CRED_C, EMAIL, PASSWORD, TOKEN, encrypt, start

SERIAL = "Y5D-EU-RFA0001A"
STAGE5 = (
    '{"msg":"STATE-SET","time":"2026-01-01T00:00:00Z",'
    '"mode-reason":"LAPP","data":{"fpwr":"ON","auto":"OFF","oson":"OFF","fnsp":"0005"}}'
)
STAGE2 = STAGE5.replace("0005", "0002")
OFF = (
    '{"msg":"STATE-SET","time":"2026-01-01T00:00:00Z",'
    '"mode-reason":"LAPP","data":{"fpwr":"OFF","auto":"OFF"}}'
)
POWER_ONLY = (
    '{"msg":"STATE-SET","time":"2026-01-01T00:00:00Z",'
    '"mode-reason":"LAPP","data":{"fpwr":"ON","auto":"OFF","oson":"OFF"}}'
)
HMOD_OFF = (
    '{"msg":"STATE-SET","time":"2026-01-01T00:00:00Z",'
    '"mode-reason":"LAPP","data":{"hmod":"OFF"}}'
)


def test_extractor_version_unchanged():
    assert homewind_tokenextractor.__version__ == "0.1.4"
    assert __version__ == "0.1.0"


def test_state_set_bytes_match_library():
    assert build_state_set(5) == STAGE5
    assert build_state_set(2) == STAGE2
    assert build_state_set(0) == OFF
    assert "oson" not in build_state_set(0)
    assert "fnsp" not in build_state_set(0)
    assert build_state_set(1, power_only=True) == POWER_ONLY
    assert "fnsp" not in build_state_set(1, power_only=True)
    assert build_hmod("OFF") == HMOD_OFF
    assert build_hmod("OFF").count('{"hmod":"OFF"}') == 1
    packet = build_publish(7, f"438E/{SERIAL}/command", STAGE5)
    assert packet[0] == 0x32
    assert STAGE5.encode("ascii") in packet


def test_connect_packet_has_clean_session():
    packet = build_connect("hw-dysoncheck", SERIAL, "secret-password")
    at = packet.index(b"MQTT")
    assert packet[at + 4] == 4
    assert packet[at + 5] == 0xC2  # username + password + clean session
    assert packet[at + 6 : at + 8] == b"\x00\x1e"


def test_mask_hides_secrets_but_keeps_status_words():
    serial = SERIAL
    credential = "C" * 88
    line = f"fpwr=OFF email={EMAIL} pw={PASSWORD} token={TOKEN} cred={credential} sn={serial}"
    out = mask_text(line, serial=serial, secrets=[EMAIL, PASSWORD, TOKEN, credential, "OFF"])
    assert EMAIL not in out
    assert PASSWORD not in out
    assert TOKEN not in out
    assert credential not in out
    assert serial not in out
    assert serial[-4:] in out
    assert "fpwr=OFF" in out  # a short secret must not wipe ordinary status words


def test_mdns_name_prefix_is_not_the_topic_type():
    assert parse_instance("438_Y5D-EU-RFA0001A._dyson_mqtt._tcp.local.") == ("438", "Y5D-EU-RFA0001A")
    assert parse_instance("noserial._dyson_mqtt._tcp.local.") is None
    assert instance_matches("438_y5d-eu-rfa0001a._dyson_mqtt._tcp.local.", SERIAL)


def test_decrypt_accepts_padding_styles():
    assert decrypt_credential(encrypt(SERIAL, CRED_A)) == CRED_A
    assert decrypt_credential(encrypt("A1B-EU-HP00002B", CRED_B, pad_byte=8)) == CRED_B
    assert decrypt_credential(encrypt("R2D-EU-VAC0003C", CRED_C, tail=b'{"more":[1,2]}')) == CRED_C
    assert decrypt_credential("QUJDREVGR0hJSktMTU5PUA==") == ""


def test_http_429_mentions_user_agent():
    assert "User-Agent" in http_error("Anmeldung", 429)


def test_cloud_login_lists_fans_and_decrypts():
    server = start()
    try:
        client = DysonClient("DE", base_url=f"http://127.0.0.1:{server.server_address[1]}")
        client.request_code(EMAIL)
        client.verify(EMAIL, "123456", PASSWORD)
        devices = client.devices()
        client.close()
        assert server.state.problems == []
        by_model = {device.model: device for device in devices}
        assert by_model["TP09"].mqtt_type == "438E"
        assert by_model["TP09"].type == "438"
        assert by_model["TP09"].firmware == "438MPF.00.01.007.0002"
        assert by_model["TP09"].credential == CRED_A
        assert by_model["HP07"].mqtt_type == "527K"
        assert by_model["HP07"].credential == CRED_B
        assert by_model["RB03"].credential == CRED_C
        assert by_model["V15"].credential == ""
        assert by_model["V15"].selectable is False
        assert by_model["BP02"].credential == ""
        assert by_model["BP02"].support == "Entschlüsselung fehlgeschlagen"
        assert "iot-credentials" not in " ".join(server.state.calls)
    finally:
        server.shutdown()


def test_cloud_wrong_code_does_not_echo_the_password():
    server = start()
    try:
        client = DysonClient("de", base_url=f"http://127.0.0.1:{server.server_address[1]}")
        client.request_code(EMAIL)
        try:
            client.verify(EMAIL, "000000", PASSWORD)
        except DysonCloudError as exc:
            assert exc.status == 401
            assert PASSWORD not in str(exc)
        else:
            raise AssertionError("wrong code was accepted")
    finally:
        server.shutdown()


def test_cloud_inactive_account():
    server = start()
    server.state.account_status = "INACTIVE"
    try:
        client = DysonClient("DE", base_url=f"http://127.0.0.1:{server.server_address[1]}")
        try:
            client.request_code(EMAIL)
        except DysonCloudError as exc:
            assert "nicht aktiv" in str(exc)
        else:
            raise AssertionError("inactive account continued")
    finally:
        server.shutdown()


def _device(credential: str, **overrides) -> DysonDevice:
    fields = dict(
        name="Wohnzimmer",
        model="TP09",
        serial=SERIAL,
        type="438",
        variant="K",
        mqtt_type="438E",
        firmware="438MPF.00.01.007.0002",
        category="ec",
        credential=credential,
        support="ok",
    )
    fields.update(overrides)
    return DysonDevice(**fields)


def _run(cfg: BrokerConfig, device: DysonDevice, secrets: list[str], timeout: float = 2.0):
    broker = FakeDysonBroker(cfg)
    try:
        report = run_check(
            host="127.0.0.1",
            port=broker.port,
            device=device,
            secrets=secrets,
            mdns_prefix="438",
            step_timeout=timeout,
        )
        return broker, report
    except Exception:
        broker.stop()
        raise


def _applied(broker: FakeDysonBroker) -> list[str]:
    return [entry["body"] for entry in broker.commands if entry["applied"]]


def test_run_passes_and_log_has_no_secrets():
    credential = "C" * 88
    secrets = [EMAIL, PASSWORD, TOKEN, credential]
    cfg = BrokerConfig(serial=SERIAL, product="438E", password=credential, echo_serial=True)
    broker, report = _run(cfg, _device(credential, name=EMAIL), secrets)
    try:
        text = report.text
        assert report.failed == 0
        for secret in (EMAIL, PASSWORD, TOKEN, credential, SERIAL):
            assert secret not in text
        assert SERIAL[-4:] in text
        assert "fpwr=OFF" in text
        assert "Roh:" in text
        assert "product-state" in text
        assert STAGE5 in text
        bodies = _applied(broker)
        assert STAGE5 in bodies
        assert STAGE2 in bodies
        assert OFF in bodies
        assert bodies[-1].startswith('{"msg":"STATE-SET"')
        assert '"fnsp":"0001"' in bodies[-1]
        assert '"fpwr":"OFF"' in bodies[-1]
        assert "hmod" not in bodies[-1]
        assert any(step.name == "Stufe 5" and step.ok for step in report.steps)
        # [old, new] pairs in STATE-CHANGE are read directly, no fallback query needed
        assert not any("per Abfrage" in step.detail for step in report.steps)
        assert any(step.name == "Wiederherstellen" and step.ok for step in report.steps)
        assert "Heizfähig: nein" in text
    finally:
        broker.stop()


def test_hot_cool_hmod_off_and_speed_keeps_heat():
    credential = "H" * 88
    cfg = BrokerConfig(serial=SERIAL, product="527K", password=credential, heating=True)
    device = _device(
        credential,
        model="HP09",
        type="527",
        variant="K",
        mqtt_type="527K",
        firmware="527.1",
    )
    broker, report = _run(cfg, device, [credential])
    try:
        text = report.text
        assert report.failed == 0
        assert "Heizfähig: ja" in text
        assert "heizt gleich kurz" in text
        assert "Heizung nach Homewind-Stufe 5: hmod=HEAT hsta=HEAT" in text
        assert report.hmod_off == "PASS"
        assert HMOD_OFF in _applied(broker)
        assert '"hmod":"OFF"' in _applied(broker)[-1]
        assert credential not in text
        assert SERIAL not in text
    finally:
        broker.stop()


def test_hmod_off_ignored_fails():
    credential = "H" * 88
    cfg = BrokerConfig(serial=SERIAL, product="438E", password=credential, heating=True, ignore_hmod_off=True)
    _broker, report = _run(cfg, _device(credential), [credential], timeout=0.8)
    try:
        assert report.hmod_off == "FAIL"
        assert any(step.name == "Heizung aus (hmod OFF)" and step.ok is False for step in report.steps)
    finally:
        _broker.stop()


def test_speed_command_clearing_heat_is_logged():
    credential = "H" * 88
    cfg = BrokerConfig(serial=SERIAL, product="438E", password=credential, heating=True, clear_heat_on_speed=True)
    broker, report = _run(cfg, _device(credential), [credential])
    try:
        assert "Heizung nach Homewind-Stufe 5: hmod=OFF hsta=OFF" in report.text
        assert report.hmod_off.startswith("nicht belegt")
        assert HMOD_OFF in _applied(broker)
    finally:
        broker.stop()


def test_wrong_prefix_gets_no_status():
    credential = "C" * 88
    cfg = BrokerConfig(serial=SERIAL, product="438E", password=credential)
    device = _device(credential, mqtt_type="438")
    broker, report = _run(cfg, device, [credential], timeout=0.6)
    try:
        assert any(step.name == "Ausgangszustand" and step.ok is False for step in report.steps)
        assert "Topic-Präfix" in report.text
        assert not any(step.name == "Stufe 5" and step.ok for step in report.steps)
    finally:
        broker.stop()


def test_puback_without_state_change_fails_the_step():
    credential = "C" * 88
    cfg = BrokerConfig(serial=SERIAL, product="438E", password=credential, ignore_commands=True)
    broker, report = _run(cfg, _device(credential), [credential], timeout=0.6)
    try:
        step = next(step for step in report.steps if step.name == "Stufe 5")
        assert step.ok is False
        assert "PUBACK" in step.detail
    finally:
        broker.stop()


def test_target_state_already_set_is_confirmed_by_query():
    credential = "C" * 88
    cfg = BrokerConfig(
        serial=SERIAL, product="438E", password=credential, start_stage=5, silent_when_unchanged=True
    )
    broker, report = _run(cfg, _device(credential), [credential], timeout=0.6)
    try:
        step = next(step for step in report.steps if step.name == "Stufe 5")
        assert step.ok is True
        assert "per Abfrage" in step.detail
        assert report.failed == 0
    finally:
        broker.stop()


def test_mqtt_length_field_is_capped_at_every_byte():
    import pytest
    from homewind_dysoncheck.mqtt import MqttError, pop_packet

    with pytest.raises(MqttError):
        pop_packet(bytearray(b"\x30\x80\x80\x80\x7f"))  # announces about 266 MB


def test_discovery_keeps_only_one_lan_address_per_fan():
    from homewind_dysoncheck.discover import is_lan_ipv4, resolve

    assert is_lan_ipv4("192.168.178.171") and is_lan_ipv4("10.0.0.5") and is_lan_ipv4("169.254.1.2")
    for bad in ("8.8.8.8", "127.0.0.1", "0.0.0.0", "224.0.0.1", "fe80::1", "fan.local", ""):
        assert not is_lan_ipv4(bad)
    found = resolve({"A": ({"192.168.1.20"}, "438"), "B": ({"192.168.1.20", "192.168.1.66"}, "527")})
    assert found["A"] == ("192.168.1.20", "438")
    assert found["B"] == ("", "527")
