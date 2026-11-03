"""Integration constants."""

from __future__ import annotations

import logging

DOMAIN = "everlights_v3"
VERSION = "0.1.0"
LOGGER = logging.getLogger(__package__)
PLATFORMS = ["light", "sensor", "binary_sensor", "switch", "number", "select", "button"]

# Zone color orders accepted by PUT /v1/zones/:serial/colorOrder.
COLOR_ORDERS = [
    "rgb",
    "rbg",
    "grb",
    "gbr",
    "brg",
    "bgr",
    "rgbw",
    "rbgw",
    "grbw",
    "gbrw",
    "brgw",
    "bgrw",
]
