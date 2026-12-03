"""Placement and per-lamp tone: where a lamp samples the field and how Ambilight drives it.

Moved out of the reference's Home Assistant binding into the engine. Devices are keyed by their
own config ids. A placement entry is a dict with:

  side     "l" | "r"   left/right of the screen seen from the viewer (x = -1 | +1, otherwise 0)
  reverse  bool        mounted upside down (segment 0 at the top)
  gain     [r, g, b]   white balance, each <= 1
  curve, floor, tau    per-lamp calibration (engine.mapper.parse_*), defaults TONE
"""
import logging

from .field import Point, column
from .mapper import parse_curve, parse_floor, parse_tau

log = logging.getLogger("ambientlightengine.placement")

SIDES = {"l": -1.0, "r": 1.0}       # side of the screen -> x of the lamp

# what a placement entry may set for Ambilight: key -> (validator, default)
TONE = {"curve": (parse_curve, "codes"), "floor": (parse_floor, 0.0), "tau": (parse_tau, 0.18)}

# calibration accepted on real lamps (H6076, two locations, 2026-12): documented example, not a default
REFERENCE_CALIBRATION = {"curve": 1.4, "floor": 0.04, "tau": 0.10}


def points(n: int, place: dict | None) -> list[Point]:
    """Sample points of a lamp from its placement: side l|r (x = -1|1, else 0), reverse = upside down
    (segment 0 on top). Applies to every effect; a room position may be added here later."""
    place = place or {}
    x = SIDES.get(str(place.get("side")), 0.0)
    pts = column(n, x)
    return [(px, 1 - py) for px, py in pts] if place.get("reverse") else pts


def tone(device_id: str, place: dict) -> dict:
    """curve/floor/tau of a placement entry; invalid values are logged and fall back to the default."""
    out = {}
    for key, (parse, default) in TONE.items():
        try:
            out[key] = parse(place.get(key, default))
        except ValueError as e:
            log.warning("placement %s: %s, using %s", device_id, e, default)
            out[key] = default
    return out
