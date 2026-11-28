"""Asynchronous local bridge API, based on theOrakle's client."""

from __future__ import annotations

import asyncio
import codecs
import json
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass
from urllib.parse import quote

import aiohttp

STREAM_CONNECT_TIMEOUT = 10
# Statuses that mean "this bridge has no event stream" (vendor bridge or older
# firmware). Anything else is treated as a temporary failure.
STREAM_UNSUPPORTED_STATUSES = frozenset({404, 405, 501})
MAX_SSE_BUFFER = 64 * 1024
_LINE_END = re.compile(r"\r\n|\r|\n")


class ApiError(Exception):
    """Bridge request or response failed."""


class StreamUnsupported(ApiError):
    """The bridge does not offer /v1/stream; stop trying until reload."""


class StreamUnavailable(ApiError):
    """The stream failed for now; reconnect later."""


@dataclass(frozen=True, slots=True)
class SseEvent:
    event: str
    data: str
    id: str | None = None


class SseParser:
    """Incremental text/event-stream parser (WHATWG server-sent events rules).

    Feed raw bytes as they arrive; complete events are returned when a blank
    line is seen. Comments are ignored, multi-line data is joined with "\n",
    and an event cut off by the end of the stream is dropped.
    """

    def __init__(self):
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._buffer = ""
        self._started = False
        self.last_event_id = None
        self.retry = None
        self._event = ""
        self._data = []

    def feed(self, chunk: bytes) -> list[SseEvent]:
        text = self._buffer + self._decoder.decode(chunk)
        if not self._started and text:
            self._started = True
            text = text.removeprefix("\ufeff")
        events = []
        start = 0
        for match in _LINE_END.finditer(text):
            # A trailing "\r" may be the first half of "\r\n": wait for more.
            if match.group() == "\r" and match.end() == len(text):
                break
            if (event := self._line(text[start : match.start()])) is not None:
                events.append(event)
            start = match.end()
        self._buffer = text[start:]
        if len(self._buffer) > MAX_SSE_BUFFER:
            raise StreamUnavailable("Stream line too long")
        return events

    def _line(self, line: str) -> SseEvent | None:
        if not line:
            if not self._data:
                self._event = ""
                return None
            event = SseEvent(
                self._event or "message", "\n".join(self._data), self.last_event_id
            )
            self._event, self._data = "", []
            return event
        if line.startswith(":"):
            return None
        field, sep, value = line.partition(":")
        if sep and value.startswith(" "):
            value = value[1:]
        if field == "event":
            self._event = value
        elif field == "data":
            self._data.append(value)
            if sum(map(len, self._data)) > MAX_SSE_BUFFER:
                raise StreamUnavailable("Stream event too large")
        elif field == "id" and "\0" not in value:
            self.last_event_id = value
        elif field == "retry" and value.isascii() and value.isdigit():
            self.retry = int(value)
        return None


class BridgeApi:
    def __init__(self, host: str, session: aiohttp.ClientSession):
        self.host = host
        self.session = session
        self.lock = asyncio.Lock()

    async def request(self, method: str, path: str = "", data=None):
        try:
            async with asyncio.timeout(10):
                async with self.session.request(
                    method,
                    f"http://{self.host}/v1{path}",
                    json=data,
                    headers={"Connection": "close"},
                ) as response:
                    response.raise_for_status()
                    body = await response.text()
                    return json.loads(body) if body else None
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise ApiError("Bridge request failed") from err

    async def write(self, method, path, data=None):
        async with self.lock:
            return await self.request(method, path, data)

    async def sequence(self, serial, body=None):
        return await self.write(
            "DELETE" if body is None else "POST",
            f"/zones/{quote(serial, safe='')}/sequence",
            body,
        )

    @asynccontextmanager
    async def stream(self):
        """Open GET /v1/stream and yield the response's byte stream."""
        try:
            async with asyncio.timeout(STREAM_CONNECT_TIMEOUT):
                response = await self.session.get(
                    f"http://{self.host}/v1/stream",
                    headers={
                        "Accept": "text/event-stream",
                        "Cache-Control": "no-cache",
                    },
                    timeout=aiohttp.ClientTimeout(
                        total=None, sock_connect=STREAM_CONNECT_TIMEOUT
                    ),
                )
        except (aiohttp.ClientError, TimeoutError) as err:
            raise StreamUnavailable(f"Cannot connect: {err!r}") from err
        try:
            if response.status in STREAM_UNSUPPORTED_STATUSES:
                raise StreamUnsupported(f"HTTP {response.status}")
            if response.status != 200:
                raise StreamUnavailable(f"HTTP {response.status}")
            content_type = response.headers.get("Content-Type", "")
            if content_type.split(";")[0].strip().lower() != "text/event-stream":
                raise StreamUnsupported(
                    f"Not an event stream ({content_type or 'none'})"
                )
            yield response.content
        finally:
            # close(), not release(): the stream never ends on its own.
            response.close()
