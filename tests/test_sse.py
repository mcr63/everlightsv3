"""Server-sent events parser and reconnect backoff."""

from __future__ import annotations

import pytest

pytest.importorskip("homeassistant")
from custom_components.everlights_v3.api import (
    SseEvent,
    SseParser,
    StreamUnavailable,
)
from custom_components.everlights_v3.coordinator import backoff_delay


def parse(*chunks):
    parser = SseParser()
    events = []
    for chunk in chunks:
        events.extend(parser.feed(chunk.encode() if isinstance(chunk, str) else chunk))
    return events


def test_hello_and_change():
    events = parse(
        'event: hello\ndata: {"bridge":"x","fw":"1","boot":3}\n\n'
        'event: change\ndata: {"zones":["a"],"reason":"seq"}\n\n'
    )
    assert events == [
        SseEvent("hello", '{"bridge":"x","fw":"1","boot":3}'),
        SseEvent("change", '{"zones":["a"],"reason":"seq"}'),
    ]


def test_multiline_data_and_default_type():
    assert parse("data: one\ndata:two\ndata:  three\n\n") == [
        SseEvent("message", "one\ntwo\n three")
    ]


def test_comments_and_empty_blocks_dispatch_nothing():
    assert parse(": ping\n\n: ping\n\n\n") == []
    # An event line with no data is dropped and its type does not leak.
    assert parse("event: change\n\ndata: x\n\n") == [SseEvent("message", "x")]


def test_line_endings():
    expected = [SseEvent("change", "x"), SseEvent("change", "y")]
    assert parse("event: change\r\ndata: x\r\n\r\nevent: change\rdata: y\r\r\n") == (
        expected
    )


def test_split_chunks():
    text = 'event: change\r\ndata: {"zones":[]}\r\n\r\n'
    # Feed one byte at a time, including a split between "\r" and "\n".
    assert parse(*[text[i] for i in range(len(text))]) == [
        SseEvent("change", '{"zones":[]}')
    ]


def test_utf8_split_and_bom():
    data = "﻿data: café\n\n".encode()
    cut = data.index("é".encode()) + 1
    assert parse(data[:cut], data[cut:]) == [SseEvent("message", "café")]


def test_field_rules():
    parser = SseParser()
    events = parser.feed(
        b"id: 7\nretry: 1500\nretry: soon\nretry: \xc2\xb2\nfoo: bar\ndata\n\n"
    )
    assert events == [SseEvent("message", "", "7")]
    assert parser.retry == 1500


def test_incomplete_event_is_not_dispatched():
    assert parse("event: change\ndata: x\n") == []


def test_oversized_line_raises():
    with pytest.raises(StreamUnavailable):
        parse(b"data: " + b"x" * 70000)


def test_backoff_delay():
    no_jitter = [backoff_delay(n, rand=lambda: 0) for n in range(1, 10)]
    assert no_jitter == [1, 2, 4, 8, 16, 32, 60, 60, 60]
    assert backoff_delay(3, rand=lambda: 1) == pytest.approx(3.2)
    assert all(0.8 <= backoff_delay(1) <= 1 for _ in range(50))
