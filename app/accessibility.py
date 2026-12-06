"""
The reliability rule, ported from the app's accessibility.ts.

The server is the final judge: the AI is not allowed to decide on its own that a place is suitable.
It must call the assess_place tool, which uses this code.
"""
from __future__ import annotations

from datetime import date

FEATURE_LABELS: dict[str, str] = {
    "ramp": "Wheelchair ramp at entrance",
    "workingLift": "Lift is working",
    "accessibleToilet": "Wheelchair-accessible toilet",
    "smoothPath": "Safe, smooth pedestrian path",
    "wideDoors": "Wide doorways",
    "autoDoor": "Automatic door",
    "tactilePaving": "Tactile paving",
    "audioSignals": "Audio crossing signals",
    "visualAlerts": "Visual alerts / display boards",
    "quietSpace": "Quiet / low-stimulation space",
    "okuParking": "OKU parking bay",
}

DISABILITY_LABELS: dict[str, str] = {
    "wheelchair": "Wheelchair / mobility",
    "visual": "Blind / low vision",
    "hearing": "Deaf / hard of hearing",
    "cognitive": "Learning / cognitive / autism",
    "dexterity": "Limited hand or arm use",
}

VERDICT_TEXT: dict[str, str] = {
    "suitable": "Matches the user's needs (all confirmed and recently checked)",
    "check": "Needs checking before going (some information is unknown, old or unverified)",
    "unsuitable": "Not suitable (at least one needed feature is reported as missing)",
}

STALE_AFTER_DAYS = 180
# Reports (visitors' "it was fine" / "problem") are the same rule as the app's reportLogic.ts
MIN_CONFIRMATIONS = 2

SOURCE_TEXT: dict[str, str] = {
    "official": "official / verified",
    "community": "community report",
    "ai-photo": "estimated from a photo (unverified)",
    "osm": "OpenStreetMap (volunteer-made map, not checked)",
}


def _days_since(iso: str | None, today: date) -> float:
    if not iso:
        return float("inf")
    try:
        return (today - date.fromisoformat(iso)).days
    except ValueError:
        return float("inf")


def assess_place(place: dict, needs: list[str], today: date) -> dict:
    """
    Compare a place with the user's needs. Same rule as assessPlace() in the app, so the chat and the map agree.
    Unknown, old (over 180 days) or unverified data never counts as 'suitable'.

    place["features"][need] = {"status": "yes"|"no"|"unknown", "source": ..., "verified_on": "YYYY-MM-DD"|None}
    place["reports"]        = {"features": {need: {"problems": n, "oks": n}}}   (optional, last 90 days)
    """
    missing: list[str] = []
    unknown: list[str] = []
    stale: list[str] = []
    reported: list[str] = []
    community_ok: list[str] = []
    report_features = (place.get("reports") or {}).get("features") or {}

    for need in needs:
        info = place["features"].get(need)
        r = report_features.get(need) or {}
        if not info or info["status"] == "unknown":
            state = "unknown"
        elif info["status"] == "no":
            state = "missing"
        elif info["source"] in ("ai-photo",) or _days_since(info.get("verified_on"), today) > STALE_AFTER_DAYS:
            state = "stale"
        else:
            state = "ok"

        if state == "missing":
            missing.append(need)  # a visitor's "it was fine" never overrides "not available"
        elif r.get("problems", 0) >= 1:
            reported.append(need)  # one recent problem report is enough to ask the user to check
        elif state in ("unknown", "stale") and r.get("oks", 0) >= MIN_CONFIRMATIONS:
            community_ok.append(need)
        elif state == "unknown":
            unknown.append(need)
        elif state == "stale":
            stale.append(need)

    if missing:
        verdict = "unsuitable"
    elif unknown or stale or reported:
        verdict = "check"
    else:
        verdict = "suitable"

    return {
        "verdict": verdict,
        "missing": missing,
        "unknown": unknown,
        "stale": stale,
        "reported": reported,
        "community_ok": community_ok,
    }
