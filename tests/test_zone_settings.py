"""Zone telemetry sensors and zone settings (LED count, color order, reboot)."""

from __future__ import annotations

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

DOMAIN = "everlights_v3"
HOST = "bridge.test"
URL = f"http://{HOST}/v1"

FULL_ZONE = {
    "serial": "aaaaaaaaaaaa",
    "alias": "Front",
    "active": True,
    "firmwareVersion": "N3063",
    "configuredLength": 333,
    "colorOrder": "grb",
    "rebootCount": 7,
    "rssi": -81,
    "snr": 9,
    "current": 12,
    "temperature": 2981,
    "voltage": 12040,
}
# Older or partial report: no telemetry, no length, colorOrder null.
SPARSE_ZONE = {
    "serial": "bbbbbbbbbbbb",
    "alias": "Back",
    "active": False,
    "colorOrder": None,
    "rssi": -94,
    "snr": 3,
}


@pytest.fixture
def bridge(aioclient_mock):
    aioclient_mock.get(URL, json={"serial": "test-bridge", "firmwareVersion": "B4042"})
    aioclient_mock.get(URL + "/zones", json=[FULL_ZONE, SPARSE_ZONE])
    for zone in (FULL_ZONE, SPARSE_ZONE):
        aioclient_mock.get(f"{URL}/zones/{zone['serial']}/sequence", json={})
    aioclient_mock.get(URL + "/sequences", json=[])
    return aioclient_mock


async def setup(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"host": HOST},
        unique_id="test-bridge",
        options={"show_panel": False, "clock_sync": False},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def entity_id(hass, domain, unique_id):
    return er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)


async def test_existing_unique_ids_unchanged(hass, bridge):
    await setup(hass)
    registry = er.async_get(hass)
    expected = {
        ("light", "aaaaaaaaaaaa_light"): "light.front",
        ("switch", "aaaaaaaaaaaa_playlist"): "switch.front_playlist",
        ("sensor", "aaaaaaaaaaaa_rssi"): "sensor.front_rssi",
        ("sensor", "aaaaaaaaaaaa_snr"): "sensor.front_snr",
        ("sensor", "aaaaaaaaaaaa_rebootCount"): "sensor.front_reboot_count",
        ("sensor", "test-bridge_rebootCount"): "sensor.everlights_bridge_reboot_count",
        ("sensor", "test-bridge_mqttOutageMs"): "sensor.everlights_bridge_cloud_outage",
        ("sensor", "test-bridge_firmwareVersion"): "sensor.everlights_bridge_firmware",
        ("binary_sensor", "test-bridge_cloud"): (
            "binary_sensor.everlights_bridge_cloud_reachable"
        ),
    }
    for (domain, unique_id), eid in expected.items():
        assert registry.async_get_entity_id(domain, DOMAIN, unique_id) == eid


async def test_sensors_full_zone(hass, bridge):
    await setup(hass)
    temp = hass.states.get(entity_id(hass, "sensor", "aaaaaaaaaaaa_temperature"))
    assert temp.entity_id == "sensor.front_temperature"
    assert float(temp.state) == pytest.approx(24.95, abs=0.06)
    assert temp.attributes["unit_of_measurement"] == "°C"
    volt = hass.states.get(entity_id(hass, "sensor", "aaaaaaaaaaaa_voltage"))
    assert volt.entity_id == "sensor.front_supply_voltage"
    assert float(volt.state) == pytest.approx(12.04)
    assert volt.attributes["unit_of_measurement"] == "V"
    fw = hass.states.get(entity_id(hass, "sensor", "aaaaaaaaaaaa_firmwareVersion"))
    assert fw.state == "N3063"
    leds = hass.states.get(entity_id(hass, "sensor", "aaaaaaaaaaaa_configuredLength"))
    assert leds.entity_id == "sensor.front_led_count"
    assert leds.state == "333"
    # Current is raw, so it is created but disabled by default.
    current = er.async_get(hass).async_get(
        entity_id(hass, "sensor", "aaaaaaaaaaaa_current")
    )
    assert current.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert current.entity_category == "diagnostic"


async def test_sparse_zone_skips_missing_fields(hass, bridge):
    await setup(hass)
    for key in ("temperature", "voltage", "current", "firmwareVersion"):
        assert entity_id(hass, "sensor", f"bbbbbbbbbbbb_{key}") is None
    assert entity_id(hass, "sensor", "bbbbbbbbbbbb_configuredLength") is None
    assert entity_id(hass, "number", "bbbbbbbbbbbb_led_count") is None
    # colorOrder is reported (as null), so the select exists with no option.
    select = hass.states.get(entity_id(hass, "select", "bbbbbbbbbbbb_color_order"))
    assert select.state == "unknown"
    assert entity_id(hass, "button", "bbbbbbbbbbbb_reboot") == "button.back_reboot"
    # Legacy zone sensors are unchanged.
    assert hass.states.get("sensor.back_rssi").state == "-94"


async def test_field_goes_null_at_runtime(hass, bridge, caplog):
    entry = await setup(hass)
    coordinator = entry.runtime_data
    zone = dict(FULL_ZONE, temperature=None, voltage="bad", configuredLength=None)
    coordinator.async_set_updated_data(
        {
            **coordinator.data,
            "zones": {**coordinator.data["zones"], zone["serial"]: zone},
        }
    )
    await hass.async_block_till_done()
    assert hass.states.get("sensor.front_temperature").state == "unknown"
    assert hass.states.get("sensor.front_supply_voltage").state == "unknown"
    assert hass.states.get("number.front_led_count").state == "unknown"
    assert "Error" not in caplog.text


async def test_led_count_write(hass, bridge):
    await setup(hass)
    state = hass.states.get("number.front_led_count")
    assert state.state == "333"
    bridge.put(URL + "/zones/aaaaaaaaaaaa/length", text="Length updated")
    before = len([c for c in bridge.mock_calls if str(c[1]) == URL + "/zones"])
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": state.entity_id, "value": 300},
        blocking=True,
    )
    await hass.async_block_till_done()
    put = next(c for c in bridge.mock_calls if c[0] == "PUT")
    assert str(put[1]).endswith("/zones/aaaaaaaaaaaa/length")
    assert put[2] == {"configuredLength": 300}
    after = len([c for c in bridge.mock_calls if str(c[1]) == URL + "/zones"])
    assert after > before


async def test_color_order_write(hass, bridge):
    await setup(hass)
    state = hass.states.get("select.front_color_order")
    assert state.state == "grb"
    assert "bgrw" in state.attributes["options"]
    bridge.put(URL + "/zones/aaaaaaaaaaaa/colorOrder", text="Color order updated")
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": state.entity_id, "option": "rgb"},
        blocking=True,
    )
    put = next(c for c in bridge.mock_calls if c[0] == "PUT")
    assert str(put[1]).endswith("/zones/aaaaaaaaaaaa/colorOrder")
    assert put[2] == "rgb"


async def test_reboot_button(hass, bridge):
    await setup(hass)
    entry = er.async_get(hass).async_get("button.front_reboot")
    assert entry.entity_category == "config"
    assert entry.unique_id == "aaaaaaaaaaaa_reboot"
    bridge.post(URL + "/zones/aaaaaaaaaaaa/reboot", text="Length updated")
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.front_reboot"}, blocking=True
    )
    post = next(c for c in bridge.mock_calls if c[0] == "POST")
    assert str(post[1]).endswith("/zones/aaaaaaaaaaaa/reboot")


async def test_write_failure_raises(hass, bridge):
    await setup(hass)
    bridge.put(URL + "/zones/aaaaaaaaaaaa/colorOrder", status=400)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": "select.front_color_order", "option": "rgb"},
            blocking=True,
        )
