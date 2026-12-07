"""
A saved copy of OpenStreetMap places in your own Supabase project (table `osm_places`, see
migration 006 in the app repo). This makes the map data outages of the shared public Overpass
servers invisible to the app:

  - /places asks this mirror FIRST. If the area was saved before, the public servers are not
    contacted at all.
  - A new area is fetched live once (with all the retries in places_osm) and then saved into the
    mirror in the background, so it is safe forever after.
  - When every public server is down AND the mirror has nothing for the area, the user still gets
    the old in-memory answer (places_osm) or a clear error.

Fill the mirror for your areas (weekly / monthly, or whenever you like) with:
    python -m app.refresh_mirror

Only the service role key is used (SUPABASE_SERVICE_KEY in the server .env). The anon key cannot
read the table, and the key must never be put in the phone app.
"""
import asyncio
import logging
import math
from datetime import date, timedelta

import httpx

from .places_osm import MAX_PLACES, MIN_RADIUS_M, MAX_RADIUS_M, PlacesError, nearby_places

try:
    from .config import settings
except ImportError:  # pragma: no cover - only when running without the real settings
    settings = None  # type: ignore

log = logging.getLogger("oku.mirror")

MIRROR_SOURCE = "OpenStreetMap (saved copy)"
TABLE = "osm_places"
MAX_ROWS = 300          # rows read from the table for one area
UPSERT_CHUNK = 200      # rows sent to Supabase in one request
TIMEOUT_S = 10.0

# Background write-backs, so a request is never delayed by saving
_write_tasks: set[asyncio.Task] = set()


def _cfg(name: str, default: str = "") -> str:
    return str(getattr(settings, name, default) or "")


def mirror_configured() -> bool:
    return bool(_cfg("supabase_url") and _cfg("supabase_service_key"))


def _headers() -> dict:
    key = _cfg("supabase_service_key")
    return {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def _max_age_days() -> int:
    try:
        return int(getattr(settings, "mirror_max_age_days", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _clamp_radius(radius_m: int) -> int:
    return max(MIN_RADIUS_M, min(MAX_RADIUS_M, int(radius_m)))


def _bbox(lat: float, lng: float, radius_m: int) -> tuple[float, float, float, float]:
    d_lat = radius_m / 111_320
    d_lng = radius_m / (111_320 * max(math.cos(math.radians(lat)), 0.01))
    return lat - d_lat, lat + d_lat, lng - d_lng, lng + d_lng


# ---------- rows in the table -> places like the /places API returns ----------

def row_to_place(row: object) -> dict | None:
    if not isinstance(row, dict):
        return None
    pid, name, lat, lng = row.get("id"), row.get("name"), row.get("lat"), row.get("lng")
    if not isinstance(pid, str) or not isinstance(name, str) or not name:
        return None
    if not isinstance(lat, (int, float)) or not isinstance(lng, (int, float)):
        return None
    features = row.get("features")
    place = {
        "id": pid,
        "name": name,
        "category": row.get("category") if isinstance(row.get("category"), str) and row.get("category") else "Place",
        "area": row.get("area") if isinstance(row.get("area"), str) else "",
        "lat": lat,
        "lng": lng,
        "features": features if isinstance(features, dict) else {},
        "route": [],
    }
    if isinstance(row.get("phone"), str):
        place["phone"] = row["phone"]
    if isinstance(row.get("osm_url"), str):
        place["osmUrl"] = row["osm_url"]
    if isinstance(row.get("info"), str):
        place["info"] = row["info"]
    return place


# ---------- places -> rows in the table ----------

def place_to_row(p: dict) -> dict | None:
    pid, name, lat, lng = p.get("id"), p.get("name"), p.get("lat"), p.get("lng")
    if not isinstance(pid, str) or not isinstance(name, str) or not name:
        return None
    if not isinstance(lat, (int, float)) or not isinstance(lng, (int, float)):
        return None
    features = p.get("features")
    return {
        "id": pid,
        "name": name[:120],
        "category": (p.get("category") or "Place")[:80],
        "area": (p.get("area") or "")[:150],
        "lat": lat,
        "lng": lng,
        "features": features if isinstance(features, dict) else {},
        "phone": p.get("phone"),
        "osm_url": p.get("osmUrl"),
        "info": p.get("info"),
        "fetched_at": date.today().isoformat(),
    }


# ---------- talking to Supabase (PostgREST) ----------

async def fetch_mirror_places(lat: float, lng: float, radius_m: int, include_unknown: bool = True) -> dict | None:
    """Places saved for this area, in the same shape as nearby_places(). None = nothing usable."""
    if not mirror_configured():
        return None
    radius_m = _clamp_radius(radius_m)
    min_lat, max_lat, min_lng, max_lng = _bbox(lat, lng, radius_m)
    base = _cfg("supabase_url").rstrip("/")
    params = [
        ("select", "id,name,category,area,lat,lng,features,phone,osm_url,info,fetched_at"),
        ("lat", f"gte.{min_lat}"), ("lat", f"lte.{max_lat}"),
        ("lng", f"gte.{min_lng}"), ("lng", f"lte.{max_lng}"),
        ("order", "fetched_at.desc"),
        ("limit", str(MAX_ROWS)),
    ]
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_S, headers=_headers()) as client:
            r = await client.get(f"{base}/rest/v1/{TABLE}", params=params)
    except httpx.HTTPError as e:
        log.warning("Could not read the places mirror: %s %s", type(e).__name__, e)
        return None
    if r.status_code != 200:
        log.warning("Places mirror answered %s: %s", r.status_code, r.text[:200])
        return None
    try:
        rows = r.json()
    except ValueError:
        log.warning("Places mirror answered something that is not JSON")
        return None
    if not isinstance(rows, list):
        return None

    cutoff = None
    age_days = _max_age_days()
    if age_days > 0:
        cutoff = (date.today() - timedelta(days=age_days)).isoformat()

    places = []
    newest = ""
    for row in rows:
        place = row_to_place(row)
        if not place:
            continue
        fetched = str(row.get("fetched_at") or "")
        if cutoff and fetched < cutoff:
            continue  # older than the allowed age: the mirror is not used for this area
        newest = max(newest, fetched)
        places.append(place)

    if not places:
        return None
    if not include_unknown:
        # like Overpass "only wheelchair-tagged places": keep only those with any known fact
        places = [p for p in places if p["features"]]

    # nearest first, and the same cap as a live answer
    places.sort(key=lambda p: (p["lat"] - lat) ** 2 + (p["lng"] - lng) ** 2)
    truncated = len(places) > MAX_PLACES
    return {
        "places": places[:MAX_PLACES],
        "source": MIRROR_SOURCE,
        "fetched_at": newest or date.today().isoformat(),
        "truncated": truncated,
    }


async def upsert_mirror_places(places: list[dict]) -> int:
    """Saves places into the mirror. Returns how many rows were written (best effort, never raises)."""
    if not mirror_configured():
        return 0
    rows = [r for r in (place_to_row(p) for p in places) if r is not None]
    if not rows:
        return 0
    base = _cfg("supabase_url").rstrip("/")
    written = 0
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_S, headers=_headers()) as client:
            for i in range(0, len(rows), UPSERT_CHUNK):
                chunk = rows[i : i + UPSERT_CHUNK]
                r = await client.post(
                    f"{base}/rest/v1/{TABLE}",
                    params={"on_conflict": "id"},
                    headers={**_headers(), "Prefer": "resolution=merge-duplicates"},
                    json=chunk,
                )
                if r.status_code not in (200, 201):
                    log.warning("Places mirror could not save rows (%s): %s", r.status_code, r.text[:200])
                    break
                written += len(chunk)
    except httpx.HTTPError as e:
        log.warning("Could not write the places mirror: %s %s", type(e).__name__, e)
    except Exception as e:  # the mirror is a convenience: never break a request over it
        log.warning("Could not write the places mirror: %s %s", type(e).__name__, e)
    return written


async def _save_in_background(places: list[dict]) -> None:
    try:
        await upsert_mirror_places(places)
    except Exception as e:  # pragma: no cover - upsert already catches, this is belt and braces
        log.warning("Background mirror save failed: %s %s", type(e).__name__, e)


async def drain_writes() -> None:
    """Wait until the background write-backs have finished (used by tests and the refresh script)."""
    if _write_tasks:
        await asyncio.gather(*list(_write_tasks), return_exceptions=True)


# ---------- the request flow used by /places ----------

async def nearby_places_with_mirror(lat: float, lng: float, radius_m: int, include_unknown: bool = True) -> dict:
    """
    1. Saved copy in Supabase, when the area was mirrored before (fast, no public servers needed).
    2. Live public Overpass servers (nearby_places: its own cache, retries and fallbacks).
       A success is saved into the mirror in the background, so the next person gets path 1.
    3. Every server down: the saved copy again, if it has anything for this area.
    """
    if mirror_configured():
        saved = await fetch_mirror_places(lat, lng, radius_m, include_unknown)
        if saved:
            return saved

    try:
        result = await nearby_places(lat, lng, radius_m, include_unknown)
    except PlacesError:
        if mirror_configured():
            saved = await fetch_mirror_places(lat, lng, radius_m, include_unknown)
            if saved:
                log.warning("All public map servers failed: served the saved copy of the area")
                return saved
        raise

    if mirror_configured() and result.get("places"):
        task = asyncio.ensure_future(_save_in_background(result["places"]))
        _write_tasks.add(task)
        task.add_done_callback(_write_tasks.discard)
    return result
