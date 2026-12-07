"""
Asks OpenRouteService for a path, then hands the answer to route_analysis.

Facts checked against the OpenRouteService docs and forum (December 2026):
  - the old address api.openrouteservice.org was shut down in November 2026; the address is now
    https://api.heigit.org/openrouteservice (existing keys work there)
  - wheelchair restriction maximum_incline accepts only 3, 6, 10, 15 or "any"
  - the default search radius for the nearest path is 350 m; radiuses = [-1, -1] means "as far as allowed"
  - "no path near this point" comes back as HTTP 404 with error code 2010
  - the wheelchair profile needs well-mapped footpaths, so in places with poor data it can find nothing

So we try in this order and stop at the first answer:
  1. wheelchair profile with the user's slope limit (if step-free is on)
  2. same, with a wider search radius for the nearest path (and without the slope limit if the service refuses it)
  3. normal walking profile - ONLY as a last resort, and the result carries a clear fallback_note
"""
import logging

import httpx

from .config import settings
from .route_analysis import analyse_route, haversine_m

log = logging.getLogger("oku.routing")

# Routes are refused when the place is further than this straight-line distance.
# 100 km covers cross-city trips (e.g. KL to Seremban) while stopping nonsense requests.
MAX_STRAIGHT_LINE_M = 100_000
# Values the wheelchair profile accepts for maximum_incline
SLOPE_TO_INCLINE = {"gentle": 6, "moderate": 10, "any": "any"}

FALLBACK_NOTE = (
    "No step-free route could be found here, so this is a normal walking route. "
    "It may include steps, stairs or kerbs. Do not rely on it for step-free access."
)


class RouteError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _ors_error(response: httpx.Response) -> tuple[int | None, str]:
    """(code, message) from an OpenRouteService error answer."""
    try:
        err = response.json().get("error")
    except (ValueError, AttributeError):
        return None, ""
    if isinstance(err, dict):
        try:
            code = int(err.get("code"))
        except (TypeError, ValueError):
            code = None
        return code, str(err.get("message") or "")[:200]
    return None, str(err or "")[:200]


def _body(origin, destination, profile: str, prefs: dict, with_options: bool, wide_radius: bool) -> dict:
    body: dict = {
        "coordinates": [[origin[1], origin[0]], [destination[1], destination[0]]],  # ORS wants [lng, lat]
        "instructions": True,
        "language": "en",
        "elevation": True,
        "extra_info": ["steepness", "surface"],
    }
    if profile == "wheelchair" and with_options:
        body["options"] = {
            "profile_params": {"restrictions": {"maximum_incline": SLOPE_TO_INCLINE[prefs["max_slope"]]}}
        }
    if wide_radius:
        body["radiuses"] = [-1, -1]
    return body


async def _try_profile(client, url, headers, profile, origin, destination, prefs):
    """Up to 3 requests for one profile. Returns (response, slope_limit_applied)."""
    with_options = profile == "wheelchair"
    wide = False
    r = None
    for _ in range(3):
        r = await client.post(url, json=_body(origin, destination, profile, prefs, with_options, wide), headers=headers)
        code, message = _ors_error(r) if r.status_code != 200 else (None, "")
        log.info("ORS %s options=%s wide_radius=%s -> %s code=%s %s", profile, with_options, wide, r.status_code, code, message)
        if r.status_code == 200:
            return r, with_options
        if r.status_code == 400 and with_options:
            with_options = False  # the slope limit was refused: try without it
            continue
        if r.status_code == 404 and not wide:
            wide = True  # no path within 350 m: look further
            continue
        break
    return r, with_options


def _error_for(r: httpx.Response) -> RouteError:
    code, message = _ors_error(r)
    suffix = f" (service code {code})" if code else f" (service status {r.status_code})"
    if r.status_code == 404 or code == 2010:
        return RouteError(
            404,
            "No walkable path was found near your start point or the place in the map data" + suffix + ". "
            "Try 'Choose start point on map' and tap a spot on a street or footpath.",
        )
    if code in (2003, 2004):
        return RouteError(422, "That place is too far away for this kind of route" + suffix + ".")
    return RouteError(502, "The route service could not make a route" + suffix + ".")


async def get_route(origin: tuple[float, float], destination: tuple[float, float], prefs: dict, transport=None) -> dict:
    """origin and destination are (lat, lng). `transport` is only for tests."""
    if not settings.ors_api_key:
        raise RouteError(503, "The route service is not set up yet. Add ORS_API_KEY to the server .env file.")

    straight = haversine_m(*origin, *destination)
    if straight > MAX_STRAIGHT_LINE_M:
        raise RouteError(
            422,
            f"That place is about {straight / 1000:.0f} km away. Routes are limited to {MAX_STRAIGHT_LINE_M // 1000} km.",
        )

    profiles = ["wheelchair", "foot-walking"] if prefs["step_free"] else ["foot-walking"]
    headers = {"Authorization": settings.ors_api_key, "Content-Type": "application/json"}
    base = settings.ors_base_url.rstrip("/")
    last = None

    try:
        async with httpx.AsyncClient(timeout=30, transport=transport) as client:
            for profile in profiles:
                r, applied = await _try_profile(
                    client, f"{base}/v2/directions/{profile}/geojson", headers, profile, origin, destination, prefs
                )
                if r.status_code == 200:
                    note = FALLBACK_NOTE if (profile == "foot-walking" and prefs["step_free"]) else None
                    try:
                        return analyse_route(r.json(), prefs, profile, applied, origin, destination, note)
                    except (KeyError, IndexError, TypeError, ValueError):
                        log.exception("Unexpected answer from OpenRouteService")
                        raise RouteError(502, "The route service gave an answer the server could not read.")
                if r.status_code in (401, 403):
                    raise RouteError(502, "The route service did not accept the server's key. Check ORS_API_KEY.")
                if r.status_code == 429:
                    raise RouteError(429, "Too many route requests. Please wait a minute and try again.")
                last = r
    except httpx.HTTPError:
        log.exception("Could not reach OpenRouteService")
        raise RouteError(503, "Could not reach the route service. Please try again.")

    raise _error_for(last)
