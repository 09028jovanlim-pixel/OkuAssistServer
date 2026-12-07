"""
Turns the answer of the routing service (OpenRouteService, GeoJSON) into what the app needs:
coloured pieces of path, rest points, warnings in plain language.

Pure Python, no web calls, so it can be tested without internet (see tests/test_route_analysis.py).

The warnings matter as much as the route. Routing data comes from OpenStreetMap, which can be
incomplete in Malaysia, so we always say what the data does NOT tell us.
"""
from __future__ import annotations

import math
from typing import Any, Callable

EARTH_RADIUS_M = 6_371_000

# OpenRouteService "steepness" categories (negative = downhill). From the ORS docs:
# 0 = 0-1% (flat), 1 = 1-4%, 2 = 4-7%, 3 = 7-10%, 4 = 10-16%, 5 = 16% or more
BAND_TEXT = {0: "flat", 1: "1-4%", 2: "4-7%", 3: "7-10%", 4: "10-16%", 5: "16% or more"}
# How steep a path the user accepts, as the highest category allowed
ALLOWED_CATEGORY = {"gentle": 2, "moderate": 3, "any": 5}
LIMIT_TEXT = {"gentle": "about 6% or less", "moderate": "about 10% or less", "any": "any"}
# Warn when the first or last part of the way is not on a mapped path
GAP_WARN_M = 100

# OpenRouteService "surface" codes that are usually hard going for a wheelchair
# 2 unpaved, 5 cobblestone, 9 fine gravel, 10 gravel, 11 dirt, 12 ground, 13 ice, 15 sand, 16 woodchips, 17 grass, 18 grass paver
ROUGH_SURFACES = {2, 5, 9, 10, 11, 12, 13, 15, 16, 17, 18}

DATA_NOTE = (
    "This route uses OpenStreetMap data, which may be incomplete in Malaysia. "
    "Steps, kerbs, broken pavement and lifts inside buildings may be missing. "
    "Please check the path on site."
)


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(h))


def _segment_lengths(coords: list[list[float]]) -> list[float]:
    return [
        haversine_m(coords[i][1], coords[i][0], coords[i + 1][1], coords[i + 1][0])
        for i in range(len(coords) - 1)
    ]


def _levels_from_spans(
    n_segments: int,
    spans: list[Any] | None,
    classify: Callable[[int], str],
    default: str,
) -> list[str]:
    """
    A span is [from_point, to_point, value] and covers the path between those two points.
    Returns one label for each little segment between two neighbouring points.
    """
    levels = [default] * n_segments
    for span in spans or []:
        try:
            a, b, v = int(span[0]), int(span[1]), int(span[2])
        except (TypeError, ValueError, IndexError):
            continue
        label = classify(v)
        for i in range(max(a, 0), min(b, n_segments)):
            levels[i] = label
    return levels


def _pieces(coords: list[list[float]], levels: list[str]) -> list[dict]:
    """Group neighbouring segments with the same label into one piece of path."""
    pieces: list[dict] = []
    start = 0
    for i in range(1, len(levels) + 1):
        if i == len(levels) or levels[i] != levels[start]:
            pts = coords[start : i + 1]
            pieces.append(
                {
                    "level": levels[start],
                    "coordinates": [{"latitude": c[1], "longitude": c[0]} for c in pts],
                }
            )
            start = i
    return pieces


def _rest_points(coords: list[list[float]], lengths: list[float], every_m: int | None) -> list[dict]:
    """Points along the route at every `every_m` metres. We do not know where benches are."""
    if not every_m or every_m <= 0:
        return []
    total = sum(lengths)
    points: list[dict] = []
    target = float(every_m)
    walked = 0.0
    for i, seg in enumerate(lengths):
        while target < walked + seg and target < total - 30 and len(points) < 20:
            t = (target - walked) / seg if seg else 0.0
            points.append(
                {
                    "latitude": coords[i][1] + t * (coords[i + 1][1] - coords[i][1]),
                    "longitude": coords[i][0] + t * (coords[i + 1][0] - coords[i][0]),
                    "at_m": int(round(target)),
                }
            )
            target += every_m
        walked += seg
    return points


def _slope_label(category: int | None) -> str | None:
    if category is None:
        return None
    return BAND_TEXT[min(abs(category), 5)]


def analyse_route(
    geojson: dict,
    prefs: dict,
    profile: str,
    slope_limit_applied: bool,
    origin: tuple[float, float] | None = None,
    destination: tuple[float, float] | None = None,
    fallback_note: str | None = None,
) -> dict:
    """
    prefs keys: step_free (bool), max_slope ('gentle'|'moderate'|'any'),
                max_distance_m (int|None), rest_every_m (int|None)
    origin / destination are (lat, lng) as the user gave them. The route starts and ends on the
    nearest mapped path, which can be far from them; we measure and say so.
    """
    feature = geojson["features"][0]
    coords: list[list[float]] = feature["geometry"]["coordinates"]
    props: dict = feature.get("properties") or {}
    segment: dict = (props.get("segments") or [{}])[0]
    summary: dict = props.get("summary") or {}
    extras: dict = props.get("extras") or {}

    lengths = _segment_lengths(coords)
    total_m = float(summary.get("distance") or sum(lengths))
    n = len(lengths)

    # ---- slope ----
    allowed = ALLOWED_CATEGORY[prefs.get("max_slope", "gentle")]
    steep_spans = (extras.get("steepness") or {}).get("values")
    slope_levels = _levels_from_spans(
        n, steep_spans, lambda v: "steep" if abs(v) > allowed else "ok", default="unknown"
    )
    steep_m = sum(l for l, lv in zip(lengths, slope_levels) if lv == "steep")
    unknown_slope_m = sum(l for l, lv in zip(lengths, slope_levels) if lv == "unknown")

    categories = []
    for s in steep_spans or []:
        try:
            categories.append(abs(int(s[2])))
        except (TypeError, ValueError, IndexError):
            pass
    steepest = max(categories) if categories else None

    # ---- surface ----
    surface_levels = _levels_from_spans(
        n,
        (extras.get("surface") or {}).get("values"),
        lambda v: "unknown" if v == 0 else ("rough" if v in ROUGH_SURFACES else "ok"),
        default="unknown",
    )
    rough_m = sum(l for l, lv in zip(lengths, surface_levels) if lv == "rough")
    unknown_surface_m = sum(l for l, lv in zip(lengths, surface_levels) if lv == "unknown")

    # ---- warnings, in plain language ----
    warnings: list[str] = []
    limit_name = prefs.get("max_slope", "gentle")

    if steep_m > 0:
        warnings.append(
            f"About {round(steep_m)} m of this route is steeper than your limit ({LIMIT_TEXT[limit_name]}). "
            f"The steepest part is {_slope_label(steepest)}. These parts are red and dashed on the map. "
            "Think about asking for help, or choose another place."
        )
    if profile == "foot-walking" and limit_name != "any":
        warnings.append(
            "A normal walking route cannot avoid steep paths by itself, so please check the red parts."
        )
    if total_m > 0 and unknown_slope_m / max(sum(lengths), 1) > 0.3:
        warnings.append(
            f"There is no slope information for about {round(100 * unknown_slope_m / max(sum(lengths), 1))}% "
            "of this route (grey dotted on the map). Steep parts may not be shown."
        )
    if rough_m > 0:
        warnings.append(
            f"About {round(rough_m)} m may have a rough surface (gravel, grass, sand, cobblestones or similar)."
        )
    if sum(lengths) > 0 and unknown_surface_m / sum(lengths) > 0.25:
        warnings.append(
            f"There is no surface information for about {round(100 * unknown_surface_m / sum(lengths))}% of this route."
        )
    max_distance = prefs.get("max_distance_m")
    if max_distance and total_m > max_distance:
        warnings.append(
            f"This route is {round(total_m)} m, longer than the {max_distance} m you set as your limit."
        )

    start_gap = haversine_m(origin[0], origin[1], coords[0][1], coords[0][0]) if origin else 0.0
    end_gap = haversine_m(destination[0], destination[1], coords[-1][1], coords[-1][0]) if destination else 0.0
    if start_gap > GAP_WARN_M:
        warnings.append(
            f"The nearest mapped path is about {round(start_gap)} m from your start point. "
            "The first part (grey dotted line) is not on a mapped path."
        )
    if end_gap > GAP_WARN_M:
        warnings.append(
            f"The nearest mapped path ends about {round(end_gap)} m from the place. "
            "The last part (grey dotted line) is not on a mapped path."
        )

    ascent = props.get("ascent", segment.get("ascent"))
    descent = props.get("descent", segment.get("descent"))

    return {
        "profile": profile,
        "distance_m": total_m,
        "duration_s": float(summary.get("duration") or 0),
        "ascent_m": float(ascent) if ascent is not None else None,
        "descent_m": float(descent) if descent is not None else None,
        "max_slope_label": _slope_label(steepest),
        "slope_limit_applied": slope_limit_applied,
        "pieces": _pieces(coords, slope_levels),
        "rest_points": _rest_points(coords, lengths, prefs.get("rest_every_m")),
        "steps": [
            {"text": str(s.get("instruction") or "Continue"), "distance_m": float(s.get("distance") or 0)}
            for s in segment.get("steps", [])
        ],
        "warnings": warnings,
        "fallback_note": fallback_note,
        "start_gap_m": round(start_gap),
        "end_gap_m": round(end_gap),
        "data_note": DATA_NOTE,
    }
