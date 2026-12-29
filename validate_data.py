"""Validate mock data files in /data for Family Day Agent."""

import itertools
import json
from datetime import date
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"
PLAN_DATE = date(2026, 12, 30)  # Wednesday
PLAN_DAY = PLAN_DATE.strftime("%A")

REQUIRED_VENUE_FIELDS = {
    "id",
    "name",
    "area",
    "category",
    "open",
    "close",
    "indoor",
    "walk_metres",
    "has_seating",
    "child_friendly",
    "cost_adult",
    "cost_child",
    "typical_minutes",
    "hours_verified",
}
VALID_CATEGORIES = {"heritage", "food", "shopping", "park", "play", "tea"}

REQUIRED_OFFER_FIELDS = {
    "id",
    "venue_id",
    "title",
    "type",
    "value",
    "max_discount",
    "min_spend",
    "valid_days",
    "valid_from",
    "valid_until",
    "expiry_date",
    "excluded_items",
}
VALID_OFFER_TYPES = {"percent", "bogo", "fixed"}


def load_json(name: str) -> dict:
    path = DATA_DIR / name
    assert path.exists(), f"Missing {path}"
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    assert data.get("mock") is True, f"{name} must have 'mock': true at top level"
    return data


def validate() -> None:
    venues_data = load_json("venues.json")
    offers_data = load_json("offers.json")
    travel_data = load_json("travel.json")

    venues = venues_data["venues"]
    offers = offers_data["offers"]
    areas = travel_data["areas"]
    routes = travel_data["routes"]

    # 1. Venues checks
    assert len(venues) == 14, f"Expected 14 venues, got {len(venues)}"
    venue_ids = set()
    venue_areas = set()
    indoor_late = 0
    unverified_count = 0
    indoor_count = 0
    outdoor_count = 0

    for v in venues:
        missing = REQUIRED_VENUE_FIELDS - set(v.keys())
        assert not missing, f"Venue {v.get('id')} missing fields: {missing}"
        assert v["id"] not in venue_ids, f"Duplicate venue id: {v['id']}"
        venue_ids.add(v["id"])
        assert v["category"] in VALID_CATEGORIES, f"Invalid category {v['category']} in {v['id']}"
        assert isinstance(v["indoor"], bool), f"indoor must be bool in {v['id']}"
        assert isinstance(v["hours_verified"], bool), f"hours_verified must be bool in {v['id']}"
        venue_areas.add(v["area"])
        if v["indoor"]:
            indoor_count += 1
            if v["close"] >= "18:00":
                indoor_late += 1
        else:
            outdoor_count += 1
        if not v["hours_verified"]:
            unverified_count += 1

    assert indoor_count > 0 and outdoor_count > 0, "Must have a mix of indoor and outdoor venues"
    assert indoor_late >= 5, f"Need at least 5 indoor venues open >= 18:00, got {indoor_late}"
    assert unverified_count == 2, f"Need exactly 2 venues with hours_verified=false, got {unverified_count}"

    # 2. Offers checks
    assert len(offers) == 30, f"Expected 30 offers, got {len(offers)}"
    offer_ids = set()
    expired_count = 0
    wrong_day_count = 0

    for o in offers:
        missing = REQUIRED_OFFER_FIELDS - set(o.keys())
        assert not missing, f"Offer {o.get('id')} missing fields: {missing}"
        assert o["id"] not in offer_ids, f"Duplicate offer id: {o['id']}"
        offer_ids.add(o["id"])
        assert o["venue_id"] in venue_ids, f"Offer {o['id']} references unknown venue_id {o['venue_id']}"
        assert o["type"] in VALID_OFFER_TYPES, f"Invalid offer type {o['type']} in {o['id']}"
        exp = date.fromisoformat(o["expiry_date"])
        if exp < PLAN_DATE:
            expired_count += 1
        if PLAN_DAY not in o["valid_days"]:
            wrong_day_count += 1

    assert expired_count == 4, f"Expected 4 expired offers before {PLAN_DATE}, got {expired_count}"
    assert wrong_day_count == 4, f"Expected 4 offers invalid on {PLAN_DAY}, got {wrong_day_count}"

    # 3. Travel checks
    for a in venue_areas:
        assert a in areas, f"Venue area '{a}' missing from travel.json areas"
        assert a in routes, f"Venue area '{a}' missing from travel.json routes"

    for a1 in areas:
        assert a1 in routes, f"Area '{a1}' missing from routes"
        assert a1 in routes[a1], f"Within-area route missing for '{a1}'"
        for a2 in areas:
            assert a2 in routes[a1], f"Missing route {a1} -> {a2}"
            assert a1 in routes[a2], f"Missing route {a2} -> {a1}"
            r12 = routes[a1][a2]
            r21 = routes[a2][a1]
            assert r12["minutes"] == r21["minutes"] and r12["taxi_cost"] == r21["taxi_cost"], (
                f"Asymmetric route between {a1} and {a2}: {r12} vs {r21}"
            )

    # 4. Budget feasibility check: 2 adults + 1 grandparent (adult rate) + 2 children, 4 stops <= Rs 8,000
    eligible = [
        v for v in venues
        if v["walk_metres"] <= 300 and v["has_seating"] and v["child_friendly"]
    ]
    under_budget_combos = 0
    for combo in itertools.combinations(eligible, 4):
        stop_cost = sum(3 * v["cost_adult"] + 2 * v["cost_child"] for v in combo)
        taxi_cost = sum(
            routes[combo[i]["area"]][combo[i + 1]["area"]]["taxi_cost"]
            for i in range(3)
        )
        if stop_cost + taxi_cost <= 8000:
            under_budget_combos += 1

    assert under_budget_combos >= 10, (
        f"Expected several 4-stop days under Rs 8,000, found only {under_budget_combos}"
    )

    print(
        f"PASS: {len(venues)} venues ({indoor_count} indoor, {outdoor_count} outdoor, "
        f"{indoor_late} indoor>=18:00, {unverified_count} unverified), "
        f"{len(offers)} offers ({expired_count} expired, {wrong_day_count} invalid on {PLAN_DAY}), "
        f"{len(areas)} areas with symmetric travel, "
        f"{under_budget_combos} valid 4-stop combinations under Rs 8,000."
    )


if __name__ == "__main__":
    validate()
