"""Polling, push stream, and shared bridge runtime."""

from __future__ import annotations

import asyncio
import json
import random
from datetime import timedelta
from urllib.parse import quote

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import ApiError, SseParser, StreamUnsupported
from .const import (
    DOMAIN,
    LOGGER,
    PUSH_POLL_INTERVAL,
    STREAM_BACKOFF_MAX,
    STREAM_BACKOFF_MIN,
    STREAM_DEBOUNCE,
    STREAM_READ_TIMEOUT,
    STREAM_STABLE_AFTER,
)

# Cooldown between coordinator refreshes requested by entities. The Home
# Assistant default is 10 s; stream refreshes do not go through it.
REQUEST_REFRESH_COOLDOWN = 2.0


class BridgeCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, entry, api):
        self.poll_interval = timedelta(seconds=entry.options.get("scan_interval", 10))
        super().__init__(
            hass,
            LOGGER,
            name=DOMAIN,
            update_interval=self.poll_interval,
            request_refresh_debouncer=Debouncer(
                hass, LOGGER, cooldown=REQUEST_REFRESH_COOLDOWN, immediate=True
            ),
        )
        self.api = api
        self.entry = entry
        self.lights = {}
        self.pending_refreshes = set()
        self.push_healthy = False
        self.stream = StreamListener(hass, self)

    @callback
    def set_push_healthy(self, healthy: bool) -> None:
        """Poll slowly while the stream is up; return to normal when it drops."""
        if healthy == self.push_healthy:
            return
        self.push_healthy = healthy
        if healthy:
            self.update_interval = max(self.poll_interval, PUSH_POLL_INTERVAL)
            return
        self.update_interval = self.poll_interval
        # Catch up on anything missed and reschedule at the normal interval.
        self.stream.request_refresh()

    async def _async_update_data(self):
        try:
            bridge = await self.api.request("GET")
            zones = await self.api.request("GET", "/zones")
            presets = await self.api.request("GET", "/sequences")
            if (
                not isinstance(bridge, dict)
                or not bridge.get("serial")
                or not isinstance(zones, list)
                or not isinstance(presets, list)
            ):
                raise ApiError("Invalid bridge data")
            result = {}
            for zone in zones:
                serial = zone["serial"]
                sequence = await self.api.request(
                    "GET", f"/zones/{quote(serial, safe='')}/sequence"
                )
                result[serial] = {**zone, "sequence": sequence}
            return {"bridge": bridge, "zones": result, "presets": presets}
        except (ApiError, KeyError, TypeError) as err:
            raise UpdateFailed("Unable to update bridge") from err

    def delayed_refresh(self):
        from homeassistant.helpers.event import async_call_later

        cancel = None

        async def refresh(_now):
            self.pending_refreshes.discard(cancel)
            await self.async_request_refresh()

        cancel = async_call_later(self.hass, 5, refresh)
        self.pending_refreshes.add(cancel)


def backoff_delay(attempt: int, rand=None) -> float:
    """Exponential reconnect delay: about 1 s, 2 s, 4 s ... up to 60 s.

    Up to 20 % jitter is taken off so bridges and restarts do not line up.
    """
    base = min(STREAM_BACKOFF_MAX, STREAM_BACKOFF_MIN * 2 ** max(attempt - 1, 0))
    return base * (1 - 0.2 * (rand or random.random)())


class StreamListener:
    """Keep GET /v1/stream open and refresh the coordinator on change events."""

    def __init__(self, hass, coordinator: BridgeCoordinator):
        self.hass = hass
        self.coordinator = coordinator
        self.state = "off"
        self.connected = False
        self.disabled_reason = None
        self.last_error = None
        self.last_event = None
        self.last_connected = None
        self.reconnect_count = 0
        self.boot = None
        self.firmware = None
        self._failures = 0
        self._up_since = None
        self._retry_ms = None
        self._task = None
        self._listeners = []
        self._change_seq = 0
        self._refresher = None

    @callback
    def start(self) -> None:
        if self._task is not None:
            return
        self.state = "connecting"
        # Background tasks are cancelled on unload and at Home Assistant stop.
        self._task = self.coordinator.entry.async_create_background_task(
            self.hass, self._run(), f"{DOMAIN} push stream"
        )

    async def async_stop(self) -> None:
        for name in ("_refresher", "_task"):
            task = getattr(self, name)
            setattr(self, name, None)
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    if (current := asyncio.current_task()) and current.cancelling():
                        raise
        self.connected = False

    @callback
    def request_refresh(self) -> None:
        """Mark the bridge data stale; one refresher task catches up.

        A burst of calls within STREAM_DEBOUNCE gives one refresh. A call that
        arrives while a refresh is running gives one more refresh after it, so
        no change is lost (HA's request debouncer can drop such a call).
        """
        self._change_seq += 1
        if self._refresher is None or self._refresher.done():
            self._refresher = self.coordinator.entry.async_create_background_task(
                self.hass, self._refresh_loop(), f"{DOMAIN} push refresh"
            )

    async def _refresh_loop(self) -> None:
        done = None
        while done != self._change_seq:
            await asyncio.sleep(STREAM_DEBOUNCE)
            done = self._change_seq
            await self.coordinator.async_refresh()

    @callback
    def async_add_listener(self, update_callback):
        self._listeners.append(update_callback)

        def remove():
            if update_callback in self._listeners:
                self._listeners.remove(update_callback)

        return remove

    @callback
    def _set_state(self, state: str) -> None:
        changed = state != self.state
        self.state = state
        self.connected = state == "connected"
        self.coordinator.set_push_healthy(self.connected)
        if changed:
            for update_callback in list(self._listeners):
                update_callback()

    def as_dict(self) -> dict:
        return {
            "enabled": self.coordinator.entry.options.get("push_updates", True),
            "state": self.state,
            "connected": self.connected,
            "last_event": self.last_event.isoformat() if self.last_event else None,
            "last_connected": (
                self.last_connected.isoformat() if self.last_connected else None
            ),
            "reconnect_count": self.reconnect_count,
            "disabled_reason": self.disabled_reason,
            "last_error": self.last_error,
            "boot": self.boot,
            "firmware": self.firmware,
            "poll_interval": self.coordinator.update_interval.total_seconds(),
        }

    async def _wait(self, delay: float) -> None:
        await asyncio.sleep(delay)

    async def _run(self) -> None:
        while True:
            try:
                await self._listen()
                self.last_error = "Stream closed by bridge"
            except StreamUnsupported as err:
                self.disabled_reason = str(err)
                LOGGER.info(
                    "Bridge has no push stream (%s); using polling until reload", err
                )
                self._set_state("unsupported")
                return
            except asyncio.CancelledError:
                raise
            except TimeoutError:
                self.last_error = f"No data for {STREAM_READ_TIMEOUT} s"
            except Exception as err:  # noqa: BLE001 - never let the task die
                self.last_error = str(err) or type(err).__name__
            # Only a connection that stayed up resets the backoff, so a bridge
            # that says hello and drops keeps backing off instead of looping.
            if (
                self._up_since is not None
                and self.hass.loop.time() - self._up_since >= STREAM_STABLE_AFTER
            ):
                self._failures = 0
            self._up_since = None
            self._failures += 1
            delay = backoff_delay(self._failures)
            if self._retry_ms is not None:
                # The server's "retry:" hint is a floor, capped at the maximum.
                delay = max(delay, min(self._retry_ms / 1000, STREAM_BACKOFF_MAX))
            LOGGER.debug(
                "Push stream down (%s); retrying in %.1f s", self.last_error, delay
            )
            self._set_state("disconnected")
            await self._wait(delay)
            self.reconnect_count += 1
            self._set_state("connecting")

    async def _listen(self) -> None:
        parser = SseParser()
        try:
            async with self.coordinator.api.stream() as content:
                while True:
                    async with asyncio.timeout(STREAM_READ_TIMEOUT):
                        chunk = await content.readany()
                    if not chunk:
                        return
                    for event in parser.feed(chunk):
                        self._handle(event)
        finally:
            if parser.retry is not None:
                self._retry_ms = parser.retry

    @callback
    def _handle(self, event) -> None:
        self.last_event = dt_util.utcnow()
        if event.event == "hello":
            try:
                hello = json.loads(event.data)
            except ValueError:
                hello = {}
            if not isinstance(hello, dict):
                hello = {}
            boot = hello.get("boot")
            reconnect = self.last_connected is not None
            rebooted = self.boot is not None and boot != self.boot
            self.boot, self.firmware = boot, hello.get("fw")
            self.last_connected = self.last_event
            self.last_error = None
            self._up_since = self.hass.loop.time()
            self._set_state("connected")
            if reconnect or rebooted:
                # Changes may have been missed while disconnected or rebooting.
                self.request_refresh()
        elif event.event == "change":
            self.request_refresh()


type EverlightsConfigEntry = ConfigEntry[BridgeCoordinator]
