"""
Real places from OpenStreetMap (volunteer-made map data) through the Overpass API.

What we do NOT do: guess. OpenStreetMap only tells us a few things about accessibility, so only those are
filled in; everything else stays unknown, and the app then says "check before you go".

Tag meanings were checked on the OpenStreetMap wiki (December 2026):
  wheelchair=yes         full access, stepless entrance and rooms
  wheelchair=limited     partial access, entrance may have a step up to 7 cm
  wheelchair=no          no unrestricted access, entrance step higher than 7 cm
  wheelchair=designated  built for wheelchair users
  toilets:wheelchair     yes / no / limited / designated; a missing tag means unknown
A map edit date is NOT a check date, so a place only gets a "checked on" date when a mapper wrote one
(check_date:wheelchair, check_date or survey:date). Without it the app treats the data as needing a re-check.
"""
import asyncio
import logging
import re
import time
from datetime import date

import httpx

from .config import settings
from .route_analysis import haversine_m

log = logging.getLogger("oku.places")

# From the OpenStreetMap wiki list of public Overpass servers (December 2026):
#  - overpass.private.coffee: open, no rate limit (notify them before large-scale use)
#  - overpass-api.de: the main server, "for use by the OSM community only"; apps are strongly discouraged there,
#    so it is only the second choice. Long term, run your own server or use a provider meant for apps.
DEFAULT_OVERPASS_URLS = ["https://overpass.private.coffee/api/interpreter", "https://overpass-api.de/api/interpreter"]
# Set OVERPASS_URLS in .env (comma separated) to use other public servers
OVERPASS_URLS = [u.strip() for u in (getattr(settings, "overpass_urls", "") or "").split(",") if u.strip()] or DEFAULT_OVERPASS_URLS
USER_AGENT = "OKU-Assist/0.2 (student accessibility project)"
CACHE_SECONDS = 6 * 3600
# A busy server (502/503/504/429) is asked again after a short wait (2 s, then 4 s) before moving on to the next server
BUSY_STATUSES = (429, 502, 503, 504)
RETRY_DELAY_S = 2.0
ATTEMPTS = 3
MAX_PLACES = 120
MIN_RADIUS_M, MAX_RADIUS_M = 200, 3000

_cache: dict[tuple, tuple[float, dict]] = {}

# What we have learned about each map server in this run: a server that just failed is tried last for a while,
# and the one that worked most recently is tried first.
BAD_FOR_SECONDS = 600
_server_state: dict[str, dict] = {}


def _state(url: str) -> dict:
    return _server_state.setdefault(url, {"bad_until": 0.0, "last_ok": 0.0})


def ordered_urls(now: float | None = None) -> list[str]:
    now = time.time() if now is None else now
    good = [u for u in OVERPASS_URLS if _state(u)["bad_until"] <= now]
    bad = [u for u in OVERPASS_URLS if u not in good]  # still tried, but last: they may have recovered
    good.sort(key=lambda u: -_state(u)["last_ok"])
    return good + bad


def _mark_bad(url: str) -> None:
    _state(url)["bad_until"] = time.time() + BAD_FOR_SECONDS


def _mark_ok(url: str) -> None:
    st = _state(url)
    st["bad_until"] = 0.0
    st["last_ok"] = time.time()

# Named places of these kinds are included even when nobody has mapped their accessibility (shown as "unknown")
AMENITIES = (
    "hospital|clinic|doctors|dentist|pharmacy|bank|post_office|townhall|library|police|bus_station|"
    "community_centre|restaurant|cafe|fast_food|marketplace|cinema|theatre|place_of_worship|college|school|university"
)
SHOPS = "mall|supermarket|department_store"
TOURISM = "museum|attraction|hotel"

CATEGORY_LABELS = {
    "hospital": "Hospital", "clinic": "Clinic", "doctors": "Clinic", "dentist": "Dentist", "pharmacy": "Pharmacy",
    "bank": "Bank", "post_office": "Post office", "townhall": "Government office", "library": "Library",
    "police": "Police", "bus_station": "Bus station", "community_centre": "Community centre",
    "restaurant": "Restaurant", "cafe": "Cafe", "fast_food": "Fast food", "marketplace": "Market",
    "cinema": "Cinema", "theatre": "Theatre", "place_of_worship": "Place of worship", "college": "College",
    "school": "School", "university": "University", "mall": "Shopping mall", "supermarket": "Supermarket",
    "department_store": "Department store", "museum": "Museum", "attraction": "Attraction", "hotel": "Hotel",
    "station": "Train station", "halt": "Train station",
}


def build_query(lat: float, lng: float, radius_m: int, include_unknown: bool) -> str:
    """Overpass QL. Numbers are formatted by us, so nothing from the app is pasted into the query as text."""
    around = f"(around:{int(radius_m)},{float(lat):.6f},{float(lng):.6f})"
    parts = [f'nwr{around}["name"]["wheelchair"~"^(yes|limited|no|designated)$"];']
    if include_unknown:
        parts += [
            f'nwr{around}["name"]["amenity"~"^({AMENITIES})$"];',
            f'nwr{around}["name"]["shop"~"^({SHOPS})$"];',
            f'nwr{around}["name"]["tourism"~"^({TOURISM})$"];',
            f'nwr{around}["name"]["railway"~"^(station|halt)$"];',
            f'nwr{around}["name"]["public_transport"="station"];',
        ]
    body = "\n  ".join(parts)
    return f"[out:json][timeout:25];\n(\n  {body}\n);\nout tags center qt 300;"


def _category(tags: dict) -> str:
    for key in ("amenity", "shop", "tourism", "railway"):
        v = tags.get(key)
        if v:
            return CATEGORY_LABELS.get(v, v.replace("_", " ").capitalize())
    if tags.get("public_transport") == "station":
        return "Transport station"
    return "Place"


def _area(tags: dict) -> str:
    parts = [tags.get("addr:suburb") or tags.get("addr:district"), tags.get("addr:city")]
    return ", ".join(p for p in parts if p)


def _check_date(tags: dict) -> str | None:
    """A date a mapper wrote down as 'checked'. Only full YYYY-MM-DD dates in the past are accepted."""
    for key in ("check_date:wheelchair", "check_date", "survey:date"):
        v = (tags.get(key) or "").strip()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            try:
                if date.fromisoformat(v) <= date.today():
                    return v
            except ValueError:
                pass
    return None


def _clean_text(value: str | None, limit: int) -> str | None:
    if not value:
        return None
    text = re.sub(r"\s+", " ", value).strip()
    return text[:limit] or None


def _features(tags: dict) -> dict:
    checked = _check_date(tags)

    def info(status: str, note: str | None = None) -> dict:
        d: dict = {"status": status, "source": "osm"}
        if checked:
            d["verifiedOn"] = checked
        if note:
            d["note"] = note
        return d

    feats: dict[str, dict] = {}

    w = tags.get("wheelchair")
    if w in ("yes", "designated"):
        feats["ramp"] = info("yes", "Map data says wheelchair access is full (step-free entrance).")
    elif w == "limited":
        feats["ramp"] = info("no", "Map data says access is only partial: the entrance may have a step up to 7 cm.")
    elif w == "no":
        feats["ramp"] = info("no", "Map data says wheelchairs have no unrestricted access.")

    tw = tags.get("toilets:wheelchair")
    if tw in ("yes", "designated"):
        feats["accessibleToilet"] = info("yes")
    elif tw == "limited":
        feats["accessibleToilet"] = info("no", "Map data says the toilet is only partly accessible (may need help).")
    elif tw == "no":
        feats["accessibleToilet"] = info("no")

    door = tags.get("automatic_door")
    if door in ("yes", "button", "motion", "continuous", "slowdown_button"):
        feats["autoDoor"] = info("yes")
    elif door == "no":
        feats["autoDoor"] = info("no")

    cap = (tags.get("capacity:disabled") or "").strip()
    if cap.isdigit():
        feats["okuParking"] = info("yes" if int(cap) > 0 else "no")
    elif cap == "no":
        feats["okuParking"] = info("no")

    tp = tags.get("tactile_paving")
    if tp in ("yes", "no"):
        feats["tactilePaving"] = info(tp)

    # Not in map data at all: lift working, smooth path, wide doors, audio signals, alerts, quiet space.
    # They stay unknown on purpose. A lift that exists may still be broken.
    return feats


def element_to_place(el: dict) -> dict | None:
    tags = el.get("tags") or {}
    name = _clean_text(tags.get("name") or tags.get("name:en"), 120)
    kind, osm_id = el.get("type"), el.get("id")
    if not name or kind not in ("node", "way", "relation") or osm_id is None:
        return None
    if kind == "node":
        lat, lng = el.get("lat"), el.get("lon")
    else:
        center = el.get("center") or {}
        lat, lng = center.get("lat"), center.get("lon")
    if not isinstance(lat, (int, float)) or not isinstance(lng, (int, float)):
        return None

    phone = _clean_text(tags.get("phone") or tags.get("contact:phone"), 40)
    if phone and not re.fullmatch(r"[+\d][\d\s\-()+/;,]{4,}", phone):
        phone = None
    if phone and ";" in phone:
        phone = phone.split(";")[0].strip()  # several numbers: keep the first

    place = {
        "id": f"osm:{kind}/{osm_id}",
        "name": name,
        "category": _category(tags),
        "area": _area(tags),
        "lat": lat,
        "lng": lng,
        "features": _features(tags),
        "route": [],
        "osmUrl": f"https://www.openstreetmap.org/{kind}/{osm_id}",
    }
    if phone:
        place["phone"] = phone
    info_text = _clean_text(tags.get("wheelchair:description:en") or tags.get("wheelchair:description"), 300)
    if info_text:
        place["info"] = info_text
    return place


def parse_overpass(data: dict, lat: float, lng: float) -> tuple[list[dict], bool]:
    """Returns (places nearest first, truncated)."""
    seen: set[str] = set()
    places: list[dict] = []
    for el in data.get("elements") or []:
        p = element_to_place(el)
        if p and p["id"] not in seen:
            seen.add(p["id"])
            places.append(p)
    places.sort(key=lambda p: haversine_m(lat, lng, p["lat"], p["lng"]))
    return places[:MAX_PLACES], len(places) > MAX_PLACES


def visible_text(body: str, limit: int = 300) -> str:
    """The readable words of an HTML error page (tags and the page header removed)."""
    text = re.sub(r"(?is)<(script|style|head).*?</\1>", " ", body or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"&nbsp;", " ", text)
    return re.sub(r"\s+", " ", text).strip()[:limit]


def explain_problem(text: str) -> str:
    """A short reason, for the server log and for the app."""
    low = text.lower()
    if "rate_limited" in low or "overcrowded" in low or "too many requests" in low:
        return "the server is overcrowded or limiting requests"
    if "timed out" in low or "timeout" in low:
        return "the query timed out"
    if "no such file" in low:
        return "that server's map database is down"
    if "out of memory" in low or "memory" in low:
        return "the server ran out of memory"
    if "parse error" in low or "syntax" in low:
        return "the server did not understand the query"
    return "unreadable answer"


class PlacesError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


async def nearby_places(lat: float, lng: float, radius_m: int, include_unknown: bool = True, transport=None) -> dict:
    radius_m = max(MIN_RADIUS_M, min(MAX_RADIUS_M, int(radius_m)))
    key = (round(lat, 3), round(lng, 3), radius_m, include_unknown)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]

    query = build_query(lat, lng, radius_m, include_unknown)
    last_problem = "no answer"
    async with httpx.AsyncClient(timeout=40, headers={"User-Agent": USER_AGENT}, transport=transport) as client:
        for url in ordered_urls():
            r = None
            for attempt in range(ATTEMPTS):
                try:
                    r = await client.post(url, data={"data": query})
                except httpx.HTTPError as e:
                    # This server cannot be reached (down, blocked or too slow): try the next one
                    log.warning("Could not reach %s: %s %s", url, type(e).__name__, e)
                    last_problem = "a server could not be reached"
                    _mark_bad(url)
                    r = None
                    break
                if r.status_code in BUSY_STATUSES and attempt < ATTEMPTS - 1:
                    wait = RETRY_DELAY_S * (attempt + 1)
                    log.warning("Overpass %s answered %s (busy): trying again in %.0f s", url, r.status_code, wait)
                    await asyncio.sleep(wait)
                    continue
                break
            if r is None:
                continue

            if r.status_code != 200:
                last_problem = f"status {r.status_code}"
                log.warning("Overpass %s answered %s", url, r.status_code)
                _mark_bad(url)
                continue

            try:
                data = r.json()
            except ValueError:
                # A 200 that is not JSON: an error page. Log the words on it, then try the next server.
                words = visible_text(getattr(r, "text", ""))
                log.warning("Overpass %s answered 200 but not JSON: %s", url, words)
                last_problem = explain_problem(words)
                _mark_bad(url)
                continue
            if not isinstance(data, dict):
                log.warning("Overpass %s answered JSON that is not an object: %r", url, str(data)[:200])
                last_problem = "unexpected answer"
                _mark_bad(url)
                continue
            if data.get("remark") and not data.get("elements"):
                # Overpass reports a failed or timed-out query inside a normal-looking answer
                log.warning("Overpass %s reported: %s", url, str(data["remark"])[:300])
                last_problem = explain_problem(str(data["remark"]))
                _mark_bad(url)
                continue

            _mark_ok(url)
            places, truncated = parse_overpass(data, lat, lng)
            result = {
                "places": places,
                "source": "OpenStreetMap",
                "fetched_at": date.today().isoformat(),
                "truncated": truncated,
            }
            _cache[key] = (time.time(), result)
            return result

    if hit:
        # Every server failed, but we have an older answer for this area: better than nothing.
        log.warning("All map data servers failed (%s): using the saved answer from %s", last_problem, hit[1].get("fetched_at"))
        return hit[1]
    raise PlacesError(503, f"The map data service is not available right now ({last_problem}). Please try again in a minute.")
