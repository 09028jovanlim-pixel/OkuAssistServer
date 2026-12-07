"""
Tests for the osm_places mirror: reading saved places from Supabase, saving live results back,
and the order in which /places is answered. No internet: the answers below are made up.

Run:   python -m unittest discover -s tests -v
"""
import asyncio
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    import httpx  # noqa: F401
except ImportError:
    stub = types.ModuleType("httpx")
    stub.HTTPError = type("HTTPError", (Exception,), {})
    sys.modules["httpx"] = stub

from app import places_mirror as pm  # noqa: E402
from app.places_osm import PlacesError  # noqa: E402


class Resp:
    def __init__(self, status=200, body=None, text=""):
        self.status_code = status
        self._body = body
        self.text = text

    def json(self):
        if self._body is None:
            raise ValueError("not json")
        return self._body


class Client:
    """httpx.AsyncClient stand-in: answers get/post from a script the test fills in."""

    gets: list = []   # (url, params) of every GET
    posts: list = []  # (url, params, headers, json) of every POST
    script: list = []  # Responses for GET, in order
    post_script: list = []  # Responses for POST, in order

    def __init__(self, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, params=None):
        Client.gets.append((url, params))
        return Client.script.pop(0) if Client.script else Resp(200, [])

    async def post(self, url, params=None, headers=None, json=None):
        Client.posts.append((url, params, headers, json))
        return Client.post_script.pop(0) if Client.post_script else Resp(201, None)


ON = types.SimpleNamespace(
    supabase_url="https://demo.supabase.co", supabase_service_key="svc-key", mirror_max_age_days=0
)
OFF = types.SimpleNamespace(supabase_url="", supabase_service_key="")


def row(pid, name, lat, lng, features=None, fetched="2026-12-01", **extra):
    return {"id": pid, "name": name, "category": "Clinic", "area": "Cheras", "lat": lat, "lng": lng,
            "features": features if features is not None else {}, "fetched_at": fetched, **extra}


CLINIC = {"id": "osm:node/111", "name": "Klinik Contoh", "category": "Clinic", "area": "Cheras",
          "lat": 3.1500, "lng": 101.7000, "features": {"ramp": {"status": "yes", "source": "osm"}},
          "route": [], "osmUrl": "https://www.openstreetmap.org/node/111"}

LIVE_RESULT = {"places": [CLINIC], "source": "OpenStreetMap", "fetched_at": "2026-12-05", "truncated": False}


async def live_ok(*a, **kw):
    return LIVE_RESULT


async def live_down(*a, **kw):
    raise PlacesError(503, "The map data service is not available right now.")


class Helper(unittest.TestCase):
    def setUp(self):
        pm.settings = ON
        Client.gets, Client.posts, Client.script, Client.post_script = [], [], [], []
        self.real_httpx = pm.httpx
        pm.httpx = types.SimpleNamespace(AsyncClient=Client, HTTPError=type("E", (Exception,), {}))
        pm._write_tasks.clear()

    def tearDown(self):
        pm.httpx = self.real_httpx
        pm._write_tasks.clear()

    def run_flow(self):
        async def scenario():
            result = await pm.nearby_places_with_mirror(3.15, 101.70, 1000)
            await pm.drain_writes()
            return result

        return asyncio.run(scenario())


class RowTests(unittest.TestCase):
    def test_row_to_place_shapes_and_validation(self):
        p = pm.row_to_place(row("osm:node/1", "A", 3.0, 101.0, {"ramp": {"status": "yes", "source": "osm"}},
                                phone="+6012", osm_url="https://x", info="hi"))
        self.assertEqual(p["osmUrl"], "https://x")
        self.assertEqual(p["route"], [])
        self.assertIsNone(pm.row_to_place(None))
        self.assertIsNone(pm.row_to_place(row("x", "", 3.0, 101.0)))
        self.assertIsNone(pm.row_to_place(row("x", "A", "3", 101.0)))

    def test_place_to_row_shapes_and_name_limit(self):
        r = pm.place_to_row({"id": "osm:node/1", "name": "A" * 300, "category": "Clinic", "area": "X",
                             "lat": 3.0, "lng": 101.0, "features": {"ramp": {"status": "no", "source": "osm"}},
                             "phone": "p", "osmUrl": "https://x", "info": "i"})
        self.assertEqual(r["osm_url"], "https://x")
        self.assertEqual(len(r["name"]), 120)
        self.assertEqual(r["features"]["ramp"]["status"], "no")
        self.assertIsNone(pm.place_to_row({"id": 1, "name": "A", "lat": 1, "lng": 1}))


class MirrorReadTests(Helper):
    def test_rows_are_converted_sorted_and_capped(self):
        Client.script = [Resp(200, [row("osm:node/1", "Far", 3.1600, 101.7100, {"ramp": {"status": "yes", "source": "osm"}}),
                                    row("osm:node/2", "Near", 3.1501, 101.7001)])]
        result = asyncio.run(pm.fetch_mirror_places(3.15, 101.70, 1000))
        self.assertEqual([p["name"] for p in result["places"]], ["Near", "Far"])
        self.assertEqual(result["source"], pm.MIRROR_SOURCE)
        self.assertFalse(result["truncated"])
        url, params = Client.gets[0]
        self.assertIn("/rest/v1/osm_places", url)
        lat_filters = [v for k, v in params if k == "lat"]
        self.assertEqual(len(lat_filters), 2)
        self.assertTrue(lat_filters[0].startswith("gte."))
        self.assertTrue(lat_filters[1].startswith("lte."))
        limit = [v for k, v in params if k == "limit"]
        self.assertEqual(limit, [str(pm.MAX_ROWS)])

    def test_mirror_not_configured_or_unreachable_returns_none(self):
        pm.settings = OFF
        self.assertIsNone(asyncio.run(pm.fetch_mirror_places(3.15, 101.7, 1000)))
        pm.settings = ON
        Client.script = [Resp(503, None, "database is down")]
        self.assertIsNone(asyncio.run(pm.fetch_mirror_places(3.15, 101.7, 1000)))

    def test_include_unknown_false_only_keeps_places_with_facts(self):
        Client.script = [Resp(200, [row("osm:node/1", "Known", 3.15, 101.70, {"ramp": {"status": "yes", "source": "osm"}}),
                                    row("osm:node/2", "Unknown", 3.1501, 101.7001, {})]),
                         Resp(200, [row("osm:node/1", "Known", 3.15, 101.70, {"ramp": {"status": "yes", "source": "osm"}}),
                                    row("osm:node/2", "Unknown", 3.1501, 101.7001, {})])]
        result = asyncio.run(pm.fetch_mirror_places(3.15, 101.70, 1000, include_unknown=False))
        self.assertEqual([p["name"] for p in result["places"]], ["Known"])
        all_places = asyncio.run(pm.fetch_mirror_places(3.15, 101.70, 1000, include_unknown=True))
        self.assertEqual(len(all_places["places"]), 2)

    def test_rows_older_than_the_limit_are_ignored(self):
        pm.settings = types.SimpleNamespace(supabase_url="https://demo.supabase.co",
                                            supabase_service_key="svc-key", mirror_max_age_days=30)
        Client.script = [Resp(200, [row("osm:node/1", "Old", 3.15, 101.70, fetched="2026-01-01"),
                                    row("osm:node/2", "Fresh", 3.1501, 101.7001, fetched="2026-12-01")])]
        result = asyncio.run(pm.fetch_mirror_places(3.15, 101.70, 1000))
        self.assertEqual([p["name"] for p in result["places"]], ["Fresh"])
        self.assertEqual(result["fetched_at"], "2026-12-01")


class FlowTests(Helper):
    def test_mirror_hit_is_served_without_public_servers(self):
        Client.script = [Resp(200, [row("osm:node/1", "Klinik Contoh", 3.15, 101.70,
                                        {"ramp": {"status": "yes", "source": "osm"}},
                                        phone="+60 3-1234 5678", osm_url="https://www.openstreetmap.org/node/111")])]

        async def boom(*a, **kw):
            raise AssertionError("the public servers must not be asked when the mirror has the area")

        real = pm.nearby_places
        pm.nearby_places = boom
        try:
            result = self.run_flow()
        finally:
            pm.nearby_places = real
        self.assertEqual(result["places"][0]["id"], "osm:node/1")
        self.assertEqual(result["places"][0]["osmUrl"], "https://www.openstreetmap.org/node/111")

    def test_new_area_goes_live_then_is_saved_to_the_mirror(self):
        Client.script = [Resp(200, [])]  # nothing saved for this area yet
        saved = []

        async def fake_save(places):
            saved.append(places)

        real_live, real_save = pm.nearby_places, pm._save_in_background
        pm.nearby_places = live_ok
        pm._save_in_background = fake_save
        try:
            result = self.run_flow()
        finally:
            pm.nearby_places, pm._save_in_background = real_live, real_save
        self.assertEqual(result, LIVE_RESULT)
        self.assertEqual(saved, [[CLINIC]])  # the live answer was written back to Supabase

    def test_all_public_servers_down_falls_back_to_the_saved_copy(self):
        Client.script = [Resp(200, []), Resp(200, [row("osm:node/2", "Saved Place", 3.1501, 101.7001)])]

        real = pm.nearby_places
        pm.nearby_places = live_down
        try:
            result = self.run_flow()
        finally:
            pm.nearby_places = real
        self.assertEqual(result["places"][0]["name"], "Saved Place")
        self.assertEqual(len(Client.gets), 2)  # the mirror is asked again as a last resort

    def test_no_mirror_no_live_no_answer_is_a_clean_error(self):
        Client.script = [Resp(200, []), Resp(200, [])]

        real = pm.nearby_places
        pm.nearby_places = live_down
        try:
            with self.assertRaises(PlacesError) as cm:
                self.run_flow()
        finally:
            pm.nearby_places = real
        self.assertEqual(cm.exception.status, 503)

    def test_mirror_off_means_live_only_and_no_write_back(self):
        pm.settings = OFF
        saved = []

        async def fake_save(places):
            saved.append(places)

        real_live, real_save = pm.nearby_places, pm._save_in_background
        pm.nearby_places = live_ok
        pm._save_in_background = fake_save
        try:
            result = self.run_flow()
        finally:
            pm.nearby_places, pm._save_in_background = real_live, real_save
        self.assertEqual(result, LIVE_RESULT)
        self.assertEqual(saved, [])  # nothing to write back without the service key


class UpsertTests(Helper):
    def test_upsert_posts_rows_with_merge_preference_and_chunks(self):
        places = [dict(CLINIC, id=f"osm:node/{i}", name=f"P{i}") for i in range(450)]
        written = asyncio.run(pm.upsert_mirror_places(places))
        self.assertEqual(written, 450)
        self.assertEqual(len(Client.posts), 3)  # 200 + 200 + 50
        url, params, headers, body = Client.posts[0]
        self.assertIn("/rest/v1/osm_places", url)
        self.assertEqual(params, {"on_conflict": "id"})
        self.assertEqual(headers["Prefer"], "resolution=merge-duplicates")
        self.assertEqual(body[0]["osm_url"], "https://www.openstreetmap.org/node/111")
        self.assertEqual(len(body), pm.UPSERT_CHUNK)

    def test_upsert_off_or_failing_is_best_effort(self):
        pm.settings = OFF
        self.assertEqual(asyncio.run(pm.upsert_mirror_places([CLINIC])), 0)
        pm.settings = ON
        Client.post_script = [Resp(500, None, "boom")]
        self.assertEqual(asyncio.run(pm.upsert_mirror_places([CLINIC])), 0)


if __name__ == "__main__":
    unittest.main()
