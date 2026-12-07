"""
Imports the curated places from the app repo's migration files into Supabase.

The Supabase SQL Editor refuses files this large, so instead of pasting
007_curated_places_import.sql and 008_more_curated_places.sql by hand, run:

    python -m app.import_curated

Before the first run:
  1. Run supabase/migrations/007_curated_places_table.sql in the Supabase SQL editor
     (it is the small table-creation part of 007).
  2. Put SUPABASE_SERVICE_KEY in the server .env.

The import is idempotent: places already in the table (same name and spot) are updated,
everything else is inserted. Run it as often as you like.
"""
import asyncio
import re
import sys
from pathlib import Path

import httpx

from .config import settings

DEFAULT_DIR = Path(__file__).resolve().parents[2] / "OkuAssist" / "supabase" / "migrations"
FILES = ["007_curated_places_import.sql", "008_more_curated_places.sql", "009_oku_friendly_places.sql", "010_more_green_places.sql"]
INSERT = re.compile(r"^insert into public\.curated_places \(([^)]*)\) values \((.*)\) on conflict", re.IGNORECASE)
CHUNK = 200


def _cfg(name: str) -> str:
    return str(getattr(settings, name, "") or "")


def split_values(text: str) -> list:
    """Splits one VALUES list on commas that are outside single-quoted strings.
    Returns the values without their surrounding quotes ('' stays as one ')."""
    values, buf, in_str, i = [], [], False, 0
    while i < len(text):
        ch = text[i]
        if in_str:
            if ch == "'":
                if i + 1 < len(text) and text[i + 1] == "'":  # an escaped quote ('')
                    buf.append("'")
                    i += 2
                    continue
                in_str = False  # closing quote: not part of the value
                i += 1
                continue
            buf.append(ch)
        elif ch == "'":
            in_str = True  # opening quote: not part of the value
        elif ch == ",":
            values.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
        i += 1
    values.append("".join(buf).strip())
    return values


def parse_file(path: Path) -> list:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        m = INSERT.match(line.strip())
        if not m:
            continue
        cols = [c.strip() for c in m.group(1).split(",")]
        raw = split_values(m.group(2))
        row = {}
        for col, value in zip(cols, raw):
            if value == "null":
                row[col] = None
            elif col in ("lat", "lng"):
                row[col] = float(value)
            else:
                row[col] = value
        rows.append(row)
    return rows


async def main() -> int:
    url, key = _cfg("supabase_url").rstrip("/"), _cfg("supabase_service_key")
    if not url or not key:
        print("Add SUPABASE_URL and SUPABASE_SERVICE_KEY to the server .env first.")
        return 1
    migrations = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DIR

    rows = []
    for name in FILES:
        path = migrations / name
        if not path.exists():
            print(f"warning: {path} not found, skipped")
            continue
        found = parse_file(path)
        print(f"{name}: {len(found)} places")
        rows.extend(found)
    if not rows:
        print("Nothing to import.")
        return 1

    # Nominatim can return the same place as both a node and a way: keep one of each (name, spot)
    seen_spots: set = set()
    unique_rows = []
    for row in rows:
        spot = (str(row.get("name", "")).lower(), row.get("lat"), row.get("lng"))
        if spot in seen_spots:
            continue
        seen_spots.add(spot)
        unique_rows.append(row)
    dropped = len(rows) - len(unique_rows)
    rows = unique_rows
    if dropped:
        print(f"{dropped} duplicate row(s) in the files were skipped")

    headers = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    async with httpx.AsyncClient(timeout=30, headers=headers) as client:
        # a probe insert of zero rows would still need the table; ask for one row instead
        probe = await client.get(f"{url}/rest/v1/curated_places", params={"select": "id", "limit": "1"})
        if probe.status_code == 404 or "PGRST205" in probe.text:
            print("The curated_places table does not exist yet. Run 007_curated_places_table.sql in the Supabase SQL editor first.")
            return 1

        done, failed = 0, 0
        for i in range(0, len(rows), CHUNK):
            chunk = rows[i : i + CHUNK]
            r = await client.post(
                f"{url}/rest/v1/curated_places",
                params={"on_conflict": "name,lat,lng"},
                headers={**headers, "Prefer": "resolution=merge-duplicates"},
                json=chunk,
            )
            if r.status_code not in (200, 201):
                print(f"chunk {i // CHUNK + 1} failed ({r.status_code}): {r.text[:300]}")
                failed += len(chunk)
                continue
            done += len(chunk)
            print(f"  {done}/{len(rows)} saved")

        # how many rows are in the table now?
        r = await client.get(f"{url}/rest/v1/curated_places", params={"select": "id", "limit": "1"},
                             headers={**headers, "Prefer": "count=exact"})
        total = r.headers.get("content-range", "?").split("/")[-1]
        total_msg = f" The curated_places table now holds {total} row(s)."

    if failed:
        print(f"\n{failed} row(s) failed; run the script again.")
        return 1
    print(f"\nDone: {len(rows)} places imported.{total_msg}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
