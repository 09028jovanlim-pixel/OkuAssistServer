"""
Tests the order in which routing tries things, with a pretend routing service (no internet).
Run from the OkuAssistServer folder:   python -m unittest discover -s tests -v
"""
import asyncio
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Let the tests run even where httpx / pydantic-settings are not installed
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
    cfg.settings = types.SimpleNamespace(ors_api_key="test-key", ors_base_url="https://ors.example")
    sys.modules["app.config"] = cfg

from app import routing  # noqa: E402
from app.config import settings  # noqa: E402
from test_route_analysis import fake_geojson, prefs  # noqa: E402

START, END = (3.0, 101.0), (3.0036, 101.0)
OK_BODY = fake_geojson(steepness=[[0, 4, 1]], surface=[[0, 4, 3]])


class FakeNetworkError(Exception):
    """Stands in for httpx.HTTPError (a network problem)."""


class FakeResponse:
    def __init__(self, status, body=None, error_code=None):
        self.status_code = status
        self._body = body if body is not None else ({"error": {"code": error_code, "message": "fake"}} if error_code else {})
        self.text = str(self._body)

    def json(self):
        return self._body


def fake_http(script, calls):
    """script: list of FakeResponse, given out in order. calls collects (url, body)."""

    class Client:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            calls.append((url, json))
            return script.pop(0)

    return types.SimpleNamespace(AsyncClient=Client, HTTPError=FakeNetworkError, Response=FakeResponse)


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self._real = routing.httpx
        settings.ors_api_key = "test-key"

    def tearDown(self):
        routing.httpx = self._real

    def run_route(self, script, p=None, start=START, end=END):
        calls = []
        routing.httpx = fake_http(list(script), calls)
        try:
            result = asyncio.run(routing.get_route(start, end, p or prefs()))
            return result, calls, None
        except routing.RouteError as e:
            return None, calls, e

    def test_first_try_wheelchair_with_slope_limit(self):
        r, calls, err = self.run_route([FakeResponse(200, OK_BODY)])
        self.assertIsNone(err)
        self.assertEqual(len(calls), 1)
        self.assertIn("/wheelchair/geojson", calls[0][0])
        self.assertEqual(calls[0][1]["options"]["profile_params"]["restrictions"]["maximum_incline"], 6)
        self.assertTrue(r["slope_limit_applied"])
        self.assertIsNone(r["fallback_note"])

    def test_slope_choices_use_only_values_the_service_accepts(self):
        for choice, expected in (("gentle", 6), ("moderate", 10), ("any", "any")):
            _, calls, _ = self.run_route([FakeResponse(200, OK_BODY)], prefs(max_slope=choice))
            self.assertEqual(calls[0][1]["options"]["profile_params"]["restrictions"]["maximum_incline"], expected)
            self.assertIn(expected, (3, 6, 10, 15, "any"))

    def test_400_retries_without_slope_limit_and_says_so(self):
        r, calls, _ = self.run_route([FakeResponse(400, error_code=2099), FakeResponse(200, OK_BODY)])
        self.assertNotIn("options", calls[1][1])
        self.assertFalse(r["slope_limit_applied"])

    def test_404_retries_with_wider_search_radius(self):
        r, calls, _ = self.run_route([FakeResponse(404, error_code=2010), FakeResponse(200, OK_BODY)])
        self.assertNotIn("radiuses", calls[0][1])
        self.assertEqual(calls[1][1]["radiuses"], [-1, -1])
        self.assertEqual(r["profile"], "wheelchair")
        self.assertIsNone(r["fallback_note"])

    def test_falls_back_to_walking_with_clear_note(self):
        script = [FakeResponse(404, error_code=2010), FakeResponse(404, error_code=2010), FakeResponse(200, OK_BODY)]
        r, calls, _ = self.run_route(script)
        self.assertEqual(r["profile"], "foot-walking")
        self.assertIn("/foot-walking/geojson", calls[-1][0])
        self.assertIn("may include steps", r["fallback_note"])
        self.assertNotIn("options", calls[-1][1])

    def test_everything_fails_gives_helpful_404(self):
        script = [FakeResponse(404, error_code=2010)] * 4
        r, calls, err = self.run_route(script)
        self.assertIsNone(r)
        self.assertEqual(err.status, 404)
        self.assertIn("2010", err.message)
        self.assertIn("Choose start point", err.message)
        self.assertEqual(len(calls), 4)

    def test_step_free_off_uses_walking_only_without_fallback_note(self):
        r, calls, _ = self.run_route([FakeResponse(200, OK_BODY)], prefs(step_free=False))
        self.assertEqual(len(calls), 1)
        self.assertIn("/foot-walking/", calls[0][0])
        self.assertIsNone(r["fallback_note"])

    def test_bad_key_and_rate_limit_stop_immediately(self):
        _, calls, err = self.run_route([FakeResponse(403)])
        self.assertEqual(err.status, 502)
        self.assertIn("ORS_API_KEY", err.message)
        self.assertEqual(len(calls), 1)
        _, calls, err = self.run_route([FakeResponse(429)])
        self.assertEqual(err.status, 429)

    def test_too_far_and_missing_key(self):
        _, calls, err = self.run_route([], start=(3.0, 101.0), end=(5.0, 101.0))
        self.assertEqual(err.status, 422)
        self.assertIn("km", err.message)
        self.assertEqual(calls, [])
        settings.ors_api_key = ""
        _, _, err = self.run_route([])
        self.assertEqual(err.status, 503)

    def test_network_problem_is_a_clean_503(self):
        class Boom:
            def __init__(self, **kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, *a, **k):
                raise FakeNetworkError("down")

        routing.httpx = types.SimpleNamespace(AsyncClient=Boom, HTTPError=FakeNetworkError, Response=FakeResponse)
        with self.assertRaises(routing.RouteError) as cm:
            asyncio.run(routing.get_route(START, END, prefs()))
        self.assertEqual(cm.exception.status, 503)

    def test_unreadable_answer_is_a_clean_error(self):
        _, _, err = self.run_route([FakeResponse(200, {"features": []})])
        self.assertEqual(err.status, 502)


if __name__ == "__main__":
    unittest.main()
