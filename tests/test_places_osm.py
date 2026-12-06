"""
Tests turning OpenStreetMap data into places. No internet: the data below is made up in the same shape
Overpass returns. Run:   python -m unittest discover -s tests -v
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
    stub.Response = type("Response", (), {})
    stub.AsyncClient = object
    sys.modules["httpx"] = stub

try:
    import pydantic_settings  # noqa: F401
except ImportError:
    cfg = types.ModuleType("app.config")
    cfg.settings = types.SimpleNamespace(overpass_urls="")
    sys.modules["app.config"] = cfg

from app import places_osm as po  # noqa: E402

po.RETRY_DELAY_S = 0  # do not really wait in tests

CLINIC = {
    "type": "node", "id": 111, "lat": 3.1500, "lon": 101.7000,
    "tags": {
        "name": "Klinik Contoh", "amenity": "clinic", "wheelchair": "yes", "toilets:wheelchair": "yes",
        "phone": "+60 3-1234 5678", "addr:suburb": "Cheras", "addr:city": "Kuala Lumpur",
        "check_date:wheelchair": "2026-03-01", "wheelchair:description": "Ramp   at\nthe side door",
    },
}
MALL = {
    "type": "way", "id": 222, "center": {"lat": 3.1510, "lon": 101.7010},
    "tags": {"name": "Contoh Mall", "shop": "mall", "wheelchair": "limited", "toilets:wheelchair": "no",
             "automatic_door": "button", "capacity:disabled": "4"},
}
CAFE_UNKNOWN = {"type": "node", "id": 333, "lat": 3.1490, "lon": 101.6990, "tags": {"name": "Kedai Kopi", "amenity": "cafe"}}
NO_NAME = {"type": "node", "id": 444, "lat": 3.1, "lon": 101.7, "tags": {"amenity": "clinic", "wheelchair": "yes"}}
NO_COORD = {"type": "way", "id": 555, "tags": {"name": "Broken", "amenity": "bank"}}


class PlacesTests(unittest.TestCase):
    def setUp(self):
        po._cache.clear()
        po._server_state.clear()

    def test_wheelchair_yes_and_toilet_mapped_with_check_date(self):
        p = po.element_to_place(CLINIC)
        self.assertEqual(p["id"], "osm:node/111")
        self.assertEqual(p["category"], "Clinic")
        self.assertEqual(p["area"], "Cheras, Kuala Lumpur")
        self.assertEqual(p["features"]["ramp"]["status"], "yes")
        self.assertEqual(p["features"]["ramp"]["verifiedOn"], "2026-03-01")
        self.assertEqual(p["features"]["accessibleToilet"]["status"], "yes")
        self.assertEqual(p["features"]["ramp"]["source"], "osm")
        self.assertEqual(p["info"], "Ramp at the side door")
        self.assertEqual(p["phone"], "+60 3-1234 5678")
        self.assertEqual(p["osmUrl"], "https://www.openstreetmap.org/node/111")

    def test_lift_is_never_claimed(self):
        for el in (CLINIC, MALL):
            self.assertNotIn("workingLift", po.element_to_place(el)["features"])

    def test_limited_and_no_count_as_not_available_with_explanation(self):
        p = po.element_to_place(MALL)
        self.assertEqual(p["features"]["ramp"]["status"], "no")
        self.assertIn("7 cm", p["features"]["ramp"]["note"])
        self.assertEqual(p["features"]["accessibleToilet"]["status"], "no")
        self.assertEqual(p["features"]["autoDoor"]["status"], "yes")
        self.assertEqual(p["features"]["okuParking"]["status"], "yes")
        self.assertEqual(p["lat"], 3.1510)

    def test_no_check_date_means_no_verified_date(self):
        p = po.element_to_place(MALL)
        self.assertNotIn("verifiedOn", p["features"]["ramp"])

    def test_future_or_partial_check_dates_are_ignored(self):
        self.assertIsNone(po._check_date({"check_date": "2999-01-01"}))
        self.assertIsNone(po._check_date({"check_date": "2026-03"}))
        self.assertIsNone(po._check_date({"survey:date": "yesterday"}))
        self.assertEqual(po._check_date({"survey:date": "2025-12-31"}), "2025-12-31")

    def test_unmapped_place_has_no_features(self):
        p = po.element_to_place(CAFE_UNKNOWN)
        self.assertEqual(p["features"], {})
        self.assertEqual(p["category"], "Cafe")

    def test_unusable_elements_are_skipped(self):
        self.assertIsNone(po.element_to_place(NO_NAME))
        self.assertIsNone(po.element_to_place(NO_COORD))
        self.assertIsNone(po.element_to_place({"type": "node", "id": 1, "lat": 1, "lon": 1, "tags": {"name": "x"}, "x": 1} | {"type": "other"}))

    def test_bad_phone_is_dropped_and_first_of_many_kept(self):
        el = {"type": "node", "id": 9, "lat": 1.0, "lon": 1.0, "tags": {"name": "A", "phone": "<script>"}}
        self.assertNotIn("phone", po.element_to_place(el))
        el["tags"]["phone"] = "+6012345678; +6019999999"
        self.assertEqual(po.element_to_place(el)["phone"], "+6012345678")

    def test_parse_sorts_nearest_first_and_removes_duplicates(self):
        data = {"elements": [MALL, CAFE_UNKNOWN, CLINIC, CLINIC]}
        places, truncated = po.parse_overpass(data, 3.1500, 101.7000)
        self.assertEqual([p["id"] for p in places], ["osm:node/111", "osm:way/222", "osm:node/333"])
        self.assertFalse(truncated)

    def test_parse_truncates(self):
        els = [{"type": "node", "id": i, "lat": 3.0 + i * 1e-5, "lon": 101.0, "tags": {"name": f"P{i}"}} for i in range(1, 200)]
        places, truncated = po.parse_overpass({"elements": els}, 3.0, 101.0)
        self.assertEqual(len(places), po.MAX_PLACES)
        self.assertTrue(truncated)

    def test_query_text(self):
        q = po.build_query(3.15, 101.7, 1000, True)
        self.assertIn("(around:1000,3.150000,101.700000)", q)
        self.assertIn('"wheelchair"~"^(yes|limited|no|designated)$"', q)
        self.assertIn("amenity", q)
        self.assertTrue(q.rstrip().endswith("out tags center qt 300;"))
        only = po.build_query(3.15, 101.7, 1000, False)
        self.assertNotIn("amenity", only)

    def test_busy_server_is_retried_then_result_is_cached(self):
        po._cache.clear()
        calls = []

        class Resp:
            def __init__(self, status, body=None):
                self.status_code, self._b = status, body

            def json(self):
                return self._b

        script = [Resp(504), Resp(200, {"elements": [CLINIC]})]

        class Client:
            def __init__(self, **kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, data=None):
                calls.append(url)
                return script.pop(0)

        real = po.httpx
        po.httpx = types.SimpleNamespace(AsyncClient=Client, HTTPError=type("E", (Exception,), {}))
        try:
            r1 = asyncio.run(po.nearby_places(3.15, 101.7, 1000))
            r2 = asyncio.run(po.nearby_places(3.15, 101.7, 1000))  # served from the cache: no more calls
        finally:
            po.httpx = real
        # a busy answer is retried once on the same server before moving on
        self.assertEqual(calls, [po.OVERPASS_URLS[0], po.OVERPASS_URLS[0]])
        self.assertEqual(r1["places"][0]["id"], "osm:node/111")
        self.assertIs(r1, r2)

    def _run_script(self, script):
        po._cache.clear()
        calls = []

        class Client:
            def __init__(self, **kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, data=None):
                calls.append(url)
                return script.pop(0)

        real = po.httpx
        po.httpx = types.SimpleNamespace(AsyncClient=Client, HTTPError=type("E", (Exception,), {}))
        try:
            return asyncio.run(po.nearby_places(3.3, 101.9, 800)), calls
        finally:
            po.httpx = real

    def test_200_that_is_not_json_moves_on_to_next_server(self):
        class Html:
            status_code = 200
            text = "<html>Service busy</html>"
            headers = {"content-type": "text/html"}

            def json(self):
                raise ValueError("not json")

        class Good:
            status_code = 200

            def json(self):
                return {"elements": [CLINIC]}

        result, calls = self._run_script([Html(), Good()])
        self.assertEqual(len(calls), 2)
        self.assertEqual(result["places"][0]["name"], "Klinik Contoh")

    def test_first_server_unreachable_still_tries_the_second(self):
        class Down:
            pass

        class Good:
            status_code = 200

            def json(self):
                return {"elements": [CLINIC]}

        script = [Down(), Good()]

        class Client:
            def __init__(self, **kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, data=None):
                item = script.pop(0)
                if isinstance(item, Down):
                    raise NetErr("connect timeout")
                return item

        NetErr = type("NetErr", (Exception,), {})
        po._cache.clear()
        real = po.httpx
        po.httpx = types.SimpleNamespace(AsyncClient=Client, HTTPError=NetErr)
        try:
            result = asyncio.run(po.nearby_places(3.4, 101.9, 700))
        finally:
            po.httpx = real
        self.assertEqual(result["places"][0]["id"], "osm:node/111")

    def test_three_busy_answers_move_on_to_the_next_server(self):
        class Busy:
            status_code = 502

        class Good:
            status_code = 200

            def json(self):
                return {"elements": [CLINIC]}

        result, calls = self._run_script([Busy(), Busy(), Busy(), Good()])
        self.assertEqual(calls, [po.OVERPASS_URLS[0]] * 3 + [po.OVERPASS_URLS[1]])
        self.assertEqual(result["places"][0]["id"], "osm:node/111")

    def test_old_saved_answer_is_used_when_every_server_fails(self):
        class Good:
            status_code = 200

            def json(self):
                return {"elements": [CLINIC]}

        class Busy:
            status_code = 502

        first, _ = self._run_script([Good()])
        key = next(iter(po._cache))
        po._cache[key] = (0.0, first)  # make the saved answer very old
        calls = []

        class Client:
            def __init__(self, **kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, data=None):
                calls.append(url)
                return Busy()

        real = po.httpx
        po.httpx = types.SimpleNamespace(AsyncClient=Client, HTTPError=type("E", (Exception,), {}))
        try:
            again = asyncio.run(po.nearby_places(3.3, 101.9, 800))
        finally:
            po.httpx = real
        self.assertIs(again, first)
        self.assertEqual(len(calls), 2 * po.ATTEMPTS)

    def test_failed_server_is_tried_last_and_working_one_first_next_time(self):
        class Html:
            status_code = 200
            text = "Error : runtime error: open64: 2 No such file or directory"

            def json(self):
                raise ValueError("no")

        class Good:
            status_code = 200

            def json(self):
                return {"elements": [CLINIC]}

        _, calls = self._run_script([Html(), Good()])
        self.assertEqual(calls, [po.OVERPASS_URLS[0], po.OVERPASS_URLS[1]])
        # a different area (so nothing is cached): the server that worked goes first, the broken one last
        po._cache.clear()
        calls2 = []

        class Client:
            def __init__(self, **kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, data=None):
                calls2.append(url)
                return Good()

        real = po.httpx
        po.httpx = types.SimpleNamespace(AsyncClient=Client, HTTPError=type("E", (Exception,), {}))
        try:
            asyncio.run(po.nearby_places(3.31, 101.91, 900))
        finally:
            po.httpx = real
        self.assertEqual(calls2, [po.OVERPASS_URLS[1]])
        self.assertEqual(po.ordered_urls(), [po.OVERPASS_URLS[1], po.OVERPASS_URLS[0]])

    def test_server_is_tried_again_after_the_wait(self):
        po._mark_bad(po.OVERPASS_URLS[0])
        self.assertEqual(po.ordered_urls()[-1], po.OVERPASS_URLS[0])
        self.assertEqual(po.ordered_urls(now=__import__("time").time() + po.BAD_FOR_SECONDS + 1)[0], po.OVERPASS_URLS[0])

    def test_default_servers_are_the_verified_open_one_first(self):
        self.assertEqual(po.DEFAULT_OVERPASS_URLS[0], "https://overpass.private.coffee/api/interpreter")
        self.assertNotIn("kumi", " ".join(po.DEFAULT_OVERPASS_URLS))

    def test_broken_backup_server_page_is_explained(self):
        page = "Error : runtime error: open64: 2 No such file or directory /opt/osm/db//osm3s_osm_base Unix_Socket::7"
        self.assertEqual(po.explain_problem(po.visible_text(page)), "that server's map database is down")

    def test_overcrowded_error_page_is_explained(self):
        page = (
            '<?xml version="1.0"?><!DOCTYPE html><html><head><title>OSM3S Response</title></head><body>'
            "<p>The data included in this document is from www.openstreetmap.org.</p>"
            "<p><strong>Error</strong>: runtime error: open64: 0 Success /osm3s_osm_base "
            "Dispatcher_Client::request_read_and_idx::rate_limited. Probably the server is overcrowded.</p></body></html>"
        )
        words = po.visible_text(page)
        self.assertIn("overcrowded", words)
        self.assertNotIn("<", words)
        self.assertEqual(po.explain_problem(words), "the server is overcrowded or limiting requests")
        self.assertEqual(po.explain_problem("Query timed out"), "the query timed out")
        self.assertEqual(po.explain_problem("hello"), "unreadable answer")

    def test_overpass_remark_with_no_elements_counts_as_failure(self):
        class Remark:
            status_code = 200

            def json(self):
                return {"elements": [], "remark": "runtime error: Query timed out"}

        class Good:
            status_code = 200

            def json(self):
                return {"elements": [MALL]}

        result, calls = self._run_script([Remark(), Good()])
        self.assertEqual(len(calls), 2)
        self.assertEqual(result["places"][0]["name"], "Contoh Mall")

    def test_all_servers_busy_is_a_clean_error(self):
        po._cache.clear()

        class Resp:
            status_code = 429

        class Client:
            def __init__(self, **kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, data=None):
                return Resp()

        real = po.httpx
        po.httpx = types.SimpleNamespace(AsyncClient=Client, HTTPError=type("E", (Exception,), {}))
        try:
            with self.assertRaises(po.PlacesError) as cm:
                asyncio.run(po.nearby_places(3.2, 101.8, 500))
        finally:
            po.httpx = real
        self.assertEqual(cm.exception.status, 503)


if __name__ == "__main__":
    unittest.main()
