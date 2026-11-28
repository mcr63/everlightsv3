"""Push stream (GET /v1/stream) behavior with mocked local HTTP."""

from __future__ import annotations

import asyncio
from unittest import mock

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")
import aiohttp
from aiohttp import StreamReader
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)
from yarl import URL as YURL

from . import test_integration as base

DOMAIN, HOST, URL = base.DOMAIN, base.HOST, base.URL
bridge = base.bridge  # reuse the mocked-bridge fixture

STREAM = URL + "/stream"
SSE = {"Content-Type": "text/event-stream"}
HELLO = 'event: hello\ndata: {"bridge":"test-bridge","fw":"lora-1","boot":%d}\n\n'
CHANGE = 'event: change\ndata: {"zones":["test-zone"],"reason":"sequence"}\n\n'


class LiveResponse(AiohttpClientMockResponse):
    """A held-open event stream the test writes to."""

    def __init__(self, status=200, headers=SSE):
        super().__init__("GET", YURL(STREAM), status=status, headers=headers)
        self.stream = StreamReader(mock.Mock(_reading_paused=False), limit=2**16)
        self.closed = False

    @property
    def content(self):
        return self.stream

    def send(self, text):
        self.stream.feed_data(text.encode())

    def end(self):
        self.stream.feed_eof()

    def close(self):
        self.closed = True


def stream_responses(bridge, responses):
    """Serve stream responses in order; once used up, hold one open silently."""
    bridge._mocks = [m for m in bridge._mocks if str(m._url) != STREAM]
    queue = list(responses)

    async def side_effect(method, url, data):
        return queue.pop(0) if queue else LiveResponse()

    bridge.get(STREAM, side_effect=side_effect)
    return queue


async def setup(hass, options=None):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"host": HOST},
        unique_id="test-bridge",
        options={"show_panel": False, "clock_sync": False, **(options or {})},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def zone_fetches(bridge):
    return len([c for c in bridge.mock_calls if str(c[1]) == URL + "/zones"])


def stream_requests(bridge):
    return len([c for c in bridge.mock_calls if str(c[1]) == STREAM])


async def settle(hass, seconds=0.0):
    await asyncio.sleep(seconds)
    await hass.async_block_till_done()


@pytest.fixture
def waits():
    """Record reconnect delays instead of sleeping."""
    delays = []

    async def wait(self, delay):
        delays.append(delay)
        await asyncio.sleep(0)

    with mock.patch(
        "custom_components.everlights_v3.coordinator.StreamListener._wait", wait
    ):
        yield delays


async def test_change_burst_causes_one_refresh(hass, bridge, waits):
    live = LiveResponse()
    stream_responses(bridge, [live])
    entry = await setup(hass)
    stream = entry.runtime_data.stream
    live.send(HELLO % 1)
    await settle(hass)
    assert stream.connected and stream.state == "connected"
    before = zone_fetches(bridge)
    live.send(CHANGE + ": ping\n\n" + CHANGE + CHANGE)
    await settle(hass)
    assert zone_fetches(bridge) == before  # still inside the debounce window
    await settle(hass, 0.5)
    assert zone_fetches(bridge) == before + 1
    assert stream.last_event is not None
    await hass.config_entries.async_unload(entry.entry_id)


async def test_change_during_refresh_is_not_lost(hass, bridge, waits):
    live = LiveResponse()
    stream_responses(bridge, [live])
    entry = await setup(hass)
    live.send(HELLO % 1)
    await settle(hass)
    # Make GET /v1/zones hang until released, so a refresh is "in flight".
    zones = next(m for m in bridge._mocks if str(m._url) == URL + "/zones")
    gate, started = asyncio.Event(), asyncio.Event()
    payload = zones._response

    async def slow(method, url, data):
        started.set()
        await gate.wait()
        return AiohttpClientMockResponse("GET", YURL(URL + "/zones"), response=payload)

    zones.side_effect = slow
    before = zone_fetches(bridge)
    live.send(CHANGE)  # change A starts refresh R1
    await asyncio.wait_for(started.wait(), 2)
    live.send(CHANGE)  # change B arrives while R1 is still running
    await settle(hass)
    gate.set()
    await settle(hass, 0.6)
    assert zone_fetches(bridge) == before + 2  # R1 plus one catch-up for B
    await hass.config_entries.async_unload(entry.entry_id)


async def test_404_disables_stream_and_polling_continues(hass, bridge, freezer):
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    entry = await setup(hass)
    stream = entry.runtime_data.stream
    await settle(hass)
    assert stream.state == "unsupported"
    assert stream.disabled_reason == "HTTP 404"
    assert entry.runtime_data.update_interval.total_seconds() == 10
    before = zone_fetches(bridge)
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert zone_fetches(bridge) == before + 1
    assert stream_requests(bridge) == 1  # never retried
    await hass.config_entries.async_unload(entry.entry_id)


async def test_non_event_stream_disables(hass, bridge):
    stream_responses(bridge, [LiveResponse(headers={"Content-Type": "text/html"})])
    entry = await setup(hass)
    await settle(hass)
    assert entry.runtime_data.stream.state == "unsupported"
    assert "Not an event stream" in entry.runtime_data.stream.disabled_reason
    await hass.config_entries.async_unload(entry.entry_id)


async def test_reconnect_backoff(hass, bridge, waits):
    short = LiveResponse()
    short.send(HELLO % 1)
    short.end()
    stream_responses(
        bridge,
        [
            AiohttpClientMockResponse("GET", YURL(STREAM), status=503),
            AiohttpClientMockResponse(
                "GET", YURL(STREAM), exc=aiohttp.ClientConnectionError()
            ),
            LiveResponse(status=500),
            short,
        ],
    )
    with mock.patch(
        "custom_components.everlights_v3.coordinator.random.random", return_value=0
    ):
        entry = await setup(hass)
        await settle(hass)
    stream = entry.runtime_data.stream
    # 503, connect error, 500 back off 1, 2, 4 s; a hello that drops at once
    # does not reset the backoff.
    assert waits == [1, 2, 4, 8]
    assert stream.reconnect_count == 4
    assert stream_requests(bridge) == 5
    assert stream.state == "connecting"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_retry_hint_is_minimum_delay(hass, bridge, waits):
    short = LiveResponse()
    short.send("retry: 5000\n\n" + HELLO % 1)
    short.end()
    stream_responses(bridge, [short])
    with mock.patch(
        "custom_components.everlights_v3.coordinator.random.random", return_value=0
    ):
        entry = await setup(hass)
        await settle(hass)
    assert waits == [5]
    await hass.config_entries.async_unload(entry.entry_id)


async def test_commands_skip_delayed_refresh_while_streaming(hass, bridge, waits):
    live = LiveResponse()
    stream_responses(bridge, [live])
    entry = await setup(hass)
    light = entry.runtime_data.lights["test-zone"]
    bridge.post(URL + "/zones/test-zone/sequence", status=200)
    bridge.delete(URL + "/zones/test-zone/sequence", status=204)
    await light.async_set_pattern(["FF8040"])
    assert len(entry.runtime_data.pending_refreshes) == 1  # not streaming yet
    live.send(HELLO % 1)
    await settle(hass)
    await light.async_set_pattern(["FF8040"])
    await light.async_turn_off()
    assert len(entry.runtime_data.pending_refreshes) == 1
    await hass.config_entries.async_unload(entry.entry_id)


def flapping(count):
    responses = []
    for boot in range(count):
        short = LiveResponse()
        short.send(HELLO % (boot + 1))
        short.end()
        responses.append(short)
    return responses


async def test_flapping_bridge_keeps_backing_off(hass, bridge, waits):
    stream_responses(bridge, flapping(6))
    with mock.patch(
        "custom_components.everlights_v3.coordinator.random.random", return_value=0
    ):
        entry = await setup(hass)
        before = zone_fetches(bridge)
        await settle(hass, 0.5)
    assert waits == [1, 2, 4, 8, 16, 32]
    # Refreshes are coalesced: at most one per hello and one per drop.
    assert zone_fetches(bridge) - before <= 12
    await hass.config_entries.async_unload(entry.entry_id)


async def test_stable_connection_resets_backoff(hass, bridge, waits):
    stream_responses(bridge, flapping(3))
    with (
        mock.patch(
            "custom_components.everlights_v3.coordinator.random.random",
            return_value=0,
        ),
        mock.patch(
            "custom_components.everlights_v3.coordinator.STREAM_STABLE_AFTER", 0
        ),
    ):
        entry = await setup(hass)
        await settle(hass)
    assert waits == [1, 1, 1]
    await hass.config_entries.async_unload(entry.entry_id)


async def test_silent_stream_times_out(hass, bridge, waits):
    stream_responses(bridge, [LiveResponse()])
    with mock.patch(
        "custom_components.everlights_v3.coordinator.STREAM_READ_TIMEOUT", 0.05
    ):
        entry = await setup(hass)
        await settle(hass, 0.2)
    stream = entry.runtime_data.stream
    assert waits
    assert stream.reconnect_count >= 1
    await hass.config_entries.async_unload(entry.entry_id)


async def test_poll_interval_switching(hass, bridge, waits):
    first, second = LiveResponse(), LiveResponse()
    stream_responses(bridge, [first, second])
    entry = await setup(hass)
    coordinator = entry.runtime_data
    assert coordinator.update_interval.total_seconds() == 10
    first.send(HELLO % 1)
    await settle(hass)
    assert coordinator.update_interval.total_seconds() == 60
    before = zone_fetches(bridge)
    first.end()
    await settle(hass, 0.5)
    # Stream down: back to normal polling at once, with a catch-up refresh.
    assert coordinator.update_interval.total_seconds() == 10
    assert zone_fetches(bridge) == before + 1
    second.send(HELLO % 2)  # bridge rebooted
    await settle(hass, 1.1)  # past the coordinator's request cooldown
    assert coordinator.update_interval.total_seconds() == 60
    assert coordinator.stream.boot == 2
    assert zone_fetches(bridge) >= before + 2
    await hass.config_entries.async_unload(entry.entry_id)


async def test_catch_up_when_scan_interval_is_slow(hass, bridge, waits):
    live = LiveResponse()
    stream_responses(bridge, [live])
    entry = await setup(hass, {"scan_interval": 120})
    coordinator = entry.runtime_data
    live.send(HELLO % 1)
    await settle(hass)
    assert coordinator.update_interval.total_seconds() == 120
    before = zone_fetches(bridge)
    live.end()
    await settle(hass, 0.5)
    assert not coordinator.push_healthy
    assert zone_fetches(bridge) == before + 1
    await hass.config_entries.async_unload(entry.entry_id)


async def test_unload_cancels_stream(hass, bridge):
    live = LiveResponse()
    stream_responses(bridge, [live])
    entry = await setup(hass)
    live.send(HELLO % 1)
    await settle(hass)
    stream = entry.runtime_data.stream
    task = stream._task
    assert task is not None and not task.done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert task.done()
    assert live.closed
    assert not stream.connected


async def test_option_off_skips_stream(hass, bridge):
    entry = await setup(hass, {"push_updates": False})
    assert stream_requests(bridge) == 0
    assert entry.runtime_data.stream.state == "off"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_diagnostics_and_sensor(hass, bridge):
    from homeassistant.helpers import entity_registry as er

    from custom_components.everlights_v3.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    live = LiveResponse()
    stream_responses(bridge, [live])
    entry = await setup(hass)
    live.send(HELLO % 9)
    await settle(hass)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["stream"]["connected"] is True
    assert diagnostics["stream"]["boot"] == 9
    assert diagnostics["stream"]["reconnect_count"] == 0
    assert diagnostics["stream"]["disabled_reason"] is None
    assert "test-bridge" not in str(diagnostics["stream"])
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "binary_sensor", DOMAIN, "test-bridge_push_stream"
    )
    assert registry.async_get(entity_id).disabled_by is not None
    await hass.config_entries.async_unload(entry.entry_id)
