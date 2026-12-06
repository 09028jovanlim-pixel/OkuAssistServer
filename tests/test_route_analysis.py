"""
Run from the OkuAssistServer folder:   python -m unittest discover -s tests -v
No internet needed: it uses a made-up answer in the same shape as the routing service's.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.route_analysis import analyse_route, haversine_m  # noqa: E402

# 5 points going north, about 100 m apart (0.0009 degrees of latitude is roughly 100 m)
COORDS = [[101.0, 3.0 + 0.0009 * i, 10.0] for i in range(5)]


def fake_geojson(steepness=None, surface=None):
    extras = {}
    if steepness is not None:
        extras["steepness"] = {"values": steepness}
    if surface is not None:
        extras["surface"] = {"values": surface}
    return {
        "features": [
            {
                "geometry": {"coordinates": COORDS},
                "properties": {
                    "summary": {"distance": 400.0, "duration": 360.0},
                    "ascent": 5.0,
                    "descent": 1.0,
                    "segments": [
                        {
                            "steps": [
                                {"instruction": "Head north", "distance": 400.0},
                                {"instruction": "Arrive", "distance": 0.0},
                            ]
                        }
                    ],
                    "extras": extras,
                },
            }
        ]
    }


def prefs(**kw):
    base = {"step_free": True, "max_slope": "gentle", "max_distance_m": None, "rest_every_m": None}
    base.update(kw)
    return base


class RouteAnalysisTests(unittest.TestCase):
    def test_haversine_about_100m(self):
        d = haversine_m(3.0, 101.0, 3.0009, 101.0)
        self.assertTrue(99 < d < 101, d)

    def test_steep_part_flagged_when_over_limit(self):
        g = fake_geojson(steepness=[[0, 2, 1], [2, 4, 4]], surface=[[0, 4, 3]])
        r = analyse_route(g, prefs(max_slope="gentle"), "wheelchair", True)
        self.assertEqual([p["level"] for p in r["pieces"]], ["ok", "steep"])
        self.assertEqual(r["max_slope_label"], "10-16%")
        self.assertTrue(any("steeper than your limit" in w for w in r["warnings"]))

    def test_pieces_join_without_gaps(self):
        g = fake_geojson(steepness=[[0, 2, 1], [2, 4, 4]])
        r = analyse_route(g, prefs(), "wheelchair", True)
        first_end = r["pieces"][0]["coordinates"][-1]
        second_start = r["pieces"][1]["coordinates"][0]
        self.assertEqual(first_end, second_start)

    def test_any_slope_flags_nothing(self):
        g = fake_geojson(steepness=[[0, 2, 1], [2, 4, 5]], surface=[[0, 4, 3]])
        r = analyse_route(g, prefs(max_slope="any"), "wheelchair", True)
        self.assertEqual([p["level"] for p in r["pieces"]], ["ok"])
        self.assertFalse(any("steeper" in w for w in r["warnings"]))

    def test_downhill_counts_as_steep_too(self):
        g = fake_geojson(steepness=[[0, 4, -4]])
        r = analyse_route(g, prefs(max_slope="gentle"), "wheelchair", True)
        self.assertEqual(r["pieces"][0]["level"], "steep")

    def test_missing_slope_data_is_unknown_and_warned(self):
        r = analyse_route(fake_geojson(), prefs(), "wheelchair", True)
        self.assertEqual([p["level"] for p in r["pieces"]], ["unknown"])
        self.assertTrue(any("no slope information" in w for w in r["warnings"]))

    def test_rough_and_unknown_surface_warned(self):
        g = fake_geojson(steepness=[[0, 4, 1]], surface=[[0, 2, 10], [2, 4, 0]])
        r = analyse_route(g, prefs(), "wheelchair", True)
        text = " ".join(r["warnings"])
        self.assertIn("rough surface", text)
        self.assertIn("no surface information", text)

    def test_rest_points_every_150m(self):
        g = fake_geojson(steepness=[[0, 4, 1]])
        r = analyse_route(g, prefs(rest_every_m=150), "wheelchair", True)
        self.assertEqual([p["at_m"] for p in r["rest_points"]], [150, 300])

    def test_no_rest_points_when_off(self):
        r = analyse_route(fake_geojson(steepness=[[0, 4, 1]]), prefs(), "wheelchair", True)
        self.assertEqual(r["rest_points"], [])

    def test_distance_limit_warning(self):
        g = fake_geojson(steepness=[[0, 4, 1]])
        r = analyse_route(g, prefs(max_distance_m=300), "wheelchair", True)
        self.assertTrue(any("longer than the 300 m" in w for w in r["warnings"]))

    def test_walking_profile_gets_honest_note(self):
        g = fake_geojson(steepness=[[0, 4, 1]])
        r = analyse_route(g, prefs(step_free=False, max_slope="gentle"), "foot-walking", False)
        self.assertTrue(any("cannot avoid steep paths" in w for w in r["warnings"]))

    def test_gap_warning_when_nearest_path_is_far(self):
        g = fake_geojson(steepness=[[0, 4, 1]])
        far_origin = (3.0 + 0.0045, 101.0)  # about 500 m from the first point
        r = analyse_route(g, prefs(), "wheelchair", True, origin=far_origin, destination=(3.0036, 101.0))
        self.assertTrue(r["start_gap_m"] > 400)
        self.assertTrue(any("nearest mapped path is about" in w and "start point" in w for w in r["warnings"]))
        self.assertEqual(r["end_gap_m"], 0)

    def test_no_gap_warning_when_close(self):
        g = fake_geojson(steepness=[[0, 4, 1]])
        r = analyse_route(g, prefs(), "wheelchair", True, origin=(3.0, 101.0), destination=(3.0036, 101.0))
        self.assertFalse(any("nearest mapped path" in w for w in r["warnings"]))

    def test_fallback_note_is_passed_through(self):
        g = fake_geojson(steepness=[[0, 4, 1]])
        r = analyse_route(g, prefs(), "foot-walking", False, fallback_note="NOTE")
        self.assertEqual(r["fallback_note"], "NOTE")

    def test_summary_fields_and_steps(self):
        r = analyse_route(fake_geojson(steepness=[[0, 4, 1]]), prefs(), "wheelchair", True)
        self.assertEqual(r["distance_m"], 400.0)
        self.assertEqual(r["duration_s"], 360.0)
        self.assertEqual((r["ascent_m"], r["descent_m"]), (5.0, 1.0))
        self.assertEqual(r["steps"][0]["text"], "Head north")
        self.assertIn("OpenStreetMap", r["data_note"])


if __name__ == "__main__":
    unittest.main()
