"""
DEMO places (fictional), same as the app's places.ts.
Later, replace this with a query to a `places` table in Supabase.
"""


def f(status: str, verified_on: str | None = None, source: str = "community") -> dict:
    return {"status": status, "verified_on": verified_on, "source": source}


PLACES: dict[str, dict] = {
    "mall-1": {
        "id": "mall-1",
        "name": "Pusat Beli-Belah Contoh",
        "category": "Shopping mall",
        "area": "Seremban (demo)",
        "features": {
            "ramp": f("yes", "2026-10-20", "official"),
            "workingLift": f("no", "2026-11-25", "community"),
            "accessibleToilet": f("yes", "2026-10-20", "official"),
            "smoothPath": f("yes", "2026-09-01", "community"),
            "wideDoors": f("yes", "2026-10-20", "official"),
            "autoDoor": f("yes", "2026-10-20", "official"),
            "okuParking": f("yes", "2026-10-20", "official"),
            "tactilePaving": f("yes", "2026-10-20", "official"),
            "visualAlerts": f("yes", "2026-10-20", "official"),
        },
        "route": [
            {"text": "Drop-off at the main entrance on Level G."},
            {"text": "Use the side ramp to the right of the stairs."},
            {
                "text": "Take the lift to Level 1.",
                "warning": "Lift was reported out of service on 25 Nov 2026. Ask at the information counter.",
            },
            {"text": "Accessible toilet is beside the food court."},
        ],
    },
    "clinic-1": {
        "id": "clinic-1",
        "name": "Klinik Kesihatan Contoh",
        "category": "Clinic",
        "area": "Kuala Pilah (demo)",
        "features": {
            "ramp": f("yes", "2026-11-10", "official"),
            "workingLift": f("yes", "2026-11-10", "official"),
            "accessibleToilet": f("yes", "2026-11-10", "official"),
            "smoothPath": f("yes", "2026-11-10", "official"),
            "wideDoors": f("yes", "2026-11-10", "official"),
            "autoDoor": f("no", "2026-11-10", "official"),
            "okuParking": f("yes", "2026-11-10", "official"),
            "tactilePaving": f("unknown", None, "community"),
            "visualAlerts": f("yes", "2026-11-10", "official"),
            "quietSpace": f("yes", "2026-11-10", "community"),
        },
        "route": [
            {"text": "OKU parking is directly in front of the building."},
            {"text": "Level ramp to the front door (no stairs)."},
            {"text": "Door is manual and heavy; ask the guard for help."},
            {"text": "Registration counter is on the left, lowered counter available."},
        ],
    },
    "station-1": {
        "id": "station-1",
        "name": "Stesen KTM Contoh",
        "category": "Train station",
        "area": "Nilai (demo)",
        "features": {
            "ramp": f("yes", "2025-03-02", "community"),
            "workingLift": f("unknown", None, "community"),
            "accessibleToilet": f("unknown", None, "community"),
            "smoothPath": f("no", "2026-08-15", "community"),
            "tactilePaving": f("yes", "2025-03-02", "community"),
            "audioSignals": f("unknown", None, "community"),
            "visualAlerts": f("yes", "2026-08-15", "ai-photo"),
        },
        "route": [
            {
                "text": "Walk from the car park to the station entrance.",
                "warning": "Pavement is broken in places. Wheelchair users should avoid the east footpath.",
            },
            {"text": "Use the ramp to the platform."},
        ],
    },
    "park-1": {
        "id": "park-1",
        "name": "Taman Rekreasi Contoh",
        "category": "Park",
        "area": "Rembau (demo)",
        "features": {
            "ramp": f("yes", "2026-10-01", "official"),
            "smoothPath": f("yes", "2026-10-01", "official"),
            "accessibleToilet": f("yes", "2026-10-01", "official"),
            "okuParking": f("yes", "2026-10-01", "official"),
            "quietSpace": f("yes", "2026-10-01", "community"),
            "tactilePaving": f("no", "2026-10-01", "official"),
            "visualAlerts": f("yes", "2026-10-01", "official"),
        },
        "route": [
            {"text": "OKU parking is next to the main gate."},
            {"text": "Follow the paved loop path (flat, 1.2 km)."},
            {"text": "Accessible toilet is at the midpoint of the loop."},
        ],
    },
}
