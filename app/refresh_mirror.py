"""
Fills the osm_places mirror table in Supabase with real OpenStreetMap places.

    python -m app.refresh_mirror                      (the default areas below)
    python -m app.refresh_mirror 2.7258,101.9378,3000 3.1579,101.7116,3000
    MIRROR_AREAS="2.7258,101.9378,3000;1.4890,103.7420,3000" python -m app.refresh_mirror

Each area is "latitude,longitude,radius metres". The script uses the same patient retry logic as
the live server (several public Overpass servers, retries when busy), then saves every place it
found. Rows that overlap between areas are merged, so radii can overlap freely.

Run it now and then (weekly / monthly). While a row exists, /places serves it from Supabase and
the public servers are not contacted for it at all. Areas nobody ever fetched or refreshed keep
using the live servers, with the app's own offline cache as backup.

Before the first run:
  1. Run supabase/migrations/006_osm_places_mirror.sql in the Supabase SQL editor.
  2. Put SUPABASE_SERVICE_KEY in this server's .env (Project Settings > API > service_role).
     That key may never go into the phone app.
"""
import asyncio
import os
import sys

from .places_mirror import mirror_configured, upsert_mirror_places
from .places_osm import PlacesError, nearby_places

# lat, lng, radius, label. These cover the areas the project's own curated data (places*.csv) is about.
DEFAULT_AREAS = [
    (3.1579, 101.7116, 3000, "Kuala Lumpur (KLCC area)"),
    (3.1343, 101.6865, 3000, "Kuala Lumpur (KL Sentral)"),
    (3.0734, 101.5185, 3000, "Shah Alam"),
    (3.1073, 101.6067, 3000, "Petaling Jaya"),
    (2.9264, 101.6966, 3000, "Putrajaya"),
    (2.7258, 101.9378, 3000, "Seremban"),
    (2.7456, 101.7099, 3000, "KLIA (Sepang)"),
    (5.4141, 100.3280, 3000, "George Town (Penang)"),
    (4.5975, 101.0880, 3000, "Ipoh"),
    (2.1960, 102.2490, 3000, "Melaka city"),
    (3.8167, 103.3333, 3000, "Kuantan"),
    (1.4890, 103.7420, 3000, "Johor Bahru"),
    (1.5494, 110.3618, 3000, "Kuching"),
    (5.9804, 116.0735, 3000, "Kota Kinabalu"),
]


def _parse_area(text: str, index: int) -> tuple[float, float, int, str] | None:
    parts = [p.strip() for p in text.split(",")]
    if len(parts) < 3:
        return None
    try:
        lat, lng, radius = float(parts[0]), float(parts[1]), int(parts[2])
    except ValueError:
        return None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180 and 200 <= radius <= 3000):
        return None
    return lat, lng, radius, f"area {index + 1} ({lat}, {lng}, {radius} m)"


def areas_from_args(argv: list[str]) -> list[tuple[float, float, int, str]]:
    if argv:
        parsed = [_parse_area(a, i) for i, a in enumerate(argv)]
        return [a for a in parsed if a is not None] if all(p is not None for p in parsed) else []
    env = os.environ.get("MIRROR_AREAS", "").strip()
    if env:
        parsed = [_parse_area(a, i) for i, a in enumerate(env.split(";")) if a.strip()]
        return [a for a in parsed if a is not None]
    return DEFAULT_AREAS


async def main() -> int:
    if not mirror_configured():
        print("The mirror is not set up. Add SUPABASE_URL and SUPABASE_SERVICE_KEY to the server .env file,")
        print("and run supabase/migrations/006_osm_places_mirror.sql in the Supabase SQL editor first.")
        return 1

    areas = areas_from_args(sys.argv[1:])
    if not areas:
        print('Areas must look like "latitude,longitude,radius", for example 2.7258,101.9378,3000')
        return 1

    print(f"Refreshing {len(areas)} area(s). Public map servers are only asked once per area.\n")
    total_written = 0
    failed = 0
    for lat, lng, radius, label in areas:
        print(f"== {label}")
        try:
            result = await nearby_places(lat, lng, radius, True)
        except PlacesError as e:
            print(f"   FAILED: {e.message}")
            failed += 1
            continue
        places = result.get("places") or []
        if not places:
            print("   no places found in this area (nothing to save)")
            continue
        written = await upsert_mirror_places(places)
        total_written += written
        print(f"   found {len(places)} places, saved/updated {written} rows in Supabase")

    print(f"\nDone. {total_written} row(s) saved or updated.")
    if failed:
        print(f"{failed} of {len(areas)} area(s) failed; run the script again later for those.")
    return 1 if failed == len(areas) else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
