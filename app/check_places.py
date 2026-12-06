"""
Shows exactly what each public map-data (Overpass) server answers, from your own computer.

    python -m app.check_places 2.0562918 102.5843694 1000       (latitude, longitude, radius in metres)

If the real places screen shows an error, run this and read the lines it prints.
"""
import asyncio
import sys

import httpx

from .places_osm import OVERPASS_URLS, USER_AGENT, build_query, explain_problem, visible_text


async def main() -> None:
    lat = float(sys.argv[1]) if len(sys.argv) > 1 else 3.1579
    lng = float(sys.argv[2]) if len(sys.argv) > 2 else 101.7116
    radius = int(sys.argv[3]) if len(sys.argv) > 3 else 1000
    query = build_query(lat, lng, radius, True)
    print(f"Searching around {lat}, {lng} radius {radius} m\n")
    async with httpx.AsyncClient(timeout=40, headers={"User-Agent": USER_AGENT}) as client:
        for url in OVERPASS_URLS:
            print("==", url)
            try:
                r = await client.post(url, data={"data": query})
            except httpx.HTTPError as e:
                print(f"   could not connect: {type(e).__name__} {e}\n")
                continue
            print("   status:", r.status_code, "  content-type:", r.headers.get("content-type"))
            ok = False
            try:
                data = r.json()
                print("   JSON ok. places found:", len(data.get("elements") or []))
                ok = True
                if data.get("remark"):
                    print("   remark from server:", data["remark"])
            except ValueError:
                words = visible_text(r.text, 600)
                print("   NOT JSON. The page says:")
                print("   ", words or "(no readable text)")
                print("    -> meaning:", explain_problem(words))
            if not ok:
                # Does the server answer a trivial question? Tells "server is broken" apart from "my query is the problem".
                try:
                    t = await client.post(url, data={"data": "[out:json][timeout:5];node(1);out;"})
                    okj = t.status_code == 200 and "elements" in t.text
                    print("   simple test query (node 1):", "answered correctly" if okj else f"FAILED (status {t.status_code})")
                    if okj:
                        print("   -> this server works, so the places query itself is the problem (send me this output)")
                    else:
                        print("   -> this server is broken even for a trivial question, so the problem is theirs, not ours")
                except httpx.HTTPError as e:
                    print(f"   simple test query could not connect: {type(e).__name__} {e}")
            print()


if __name__ == "__main__":
    asyncio.run(main())
