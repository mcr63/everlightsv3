"""Integration constants."""

from __future__ import annotations

import logging
from datetime import timedelta

DOMAIN = "everlights_v3"
VERSION = "0.2.0"
LOGGER = logging.getLogger(__package__)
PLATFORMS = ["light", "sensor", "binary_sensor", "switch"]

# Push stream (GET /v1/stream on LoRa Lights firmware).
PUSH_POLL_INTERVAL = timedelta(seconds=60)  # safety-net poll while the stream is up
STREAM_READ_TIMEOUT = 45  # seconds without any bytes (pings come every 15 s)
STREAM_BACKOFF_MIN = 1
STREAM_BACKOFF_MAX = 60
STREAM_STABLE_AFTER = 60  # seconds up before a drop resets the backoff
STREAM_DEBOUNCE = 0.3  # seconds; one refresh per burst of change events
