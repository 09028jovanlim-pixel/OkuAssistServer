"""
Checks route planning from your own computer, with your own key, and shows what happens at every step.

    python -m app.check_route
    python -m app.check_route 3.1579,101.7116 3.1490,101.7134      (start and end as lat,lng)

Use the coordinates of where you really are and a place near you if you want to test your own area.
"""
import asyncio
import logging
import sys

from .config import settings
from .routing import RouteError, get_route

# Two points about 1 km apart in Kuala Lumpur (approximate)
DEFAULT_START = (3.1579, 101.7116)
DEFAULT_END = (3.1490, 101.7134)


def _parse(text: str) -> tuple[float, float]:
    lat, lng = text.split(",")
    return float(lat), float(lng)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    start = _parse(sys.argv[1]) if len(sys.argv) > 2 else DEFAULT_START
    end = _parse(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_END
    print(f"ORS key set: {bool(settings.ors_api_key)}   start={start}   end={end}\n")
    prefs = {"step_free": True, "max_slope": "gentle", "max_distance_m": None, "rest_every_m": 200}
    try:
        r = await get_route(start, end, prefs)
    except RouteError as e:
        print(f"\nFAILED ({e.status}): {e.message}")
        return
    print(f"\nOK: {r['profile']} route, {r['distance_m']:.0f} m, {r['duration_s'] / 60:.0f} min")
    if r.get("fallback_note"):
        print("NOTE:", r["fallback_note"])
    for w in r["warnings"]:
        print("WARNING:", w)


if __name__ == "__main__":
    asyncio.run(main())
