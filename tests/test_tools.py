"""Pytest suite for deterministic planning tools in tools.py."""

import copy

from tools import check_offers, get_travel, replan_context, search_venues, validate_plan

BASE_CONSTRAINTS = {
    "adults": 2,
    "grandparents": 1,
    "children": 2,
    "budget": 8000,
    "date": "Wednesday",
    "start_time": "09:30",
    "home_area": "Gulbahar",
    "rain": False,
}


def test_expired_offer_rejected():
    res = check_offers("v03", "Wednesday", "11:00", 600)
    rejected = {o["id"]: o for o in res["rejected_offers"]}
    assert "o06" in rejected
    assert "expired" in rejected["o06"]["reason"].lower()


def test_wrong_day_offer_rejected():
    res = check_offers("v04", "Wednesday", "11:00", 500)
    rejected = {o["id"]: o for o in res["rejected_offers"]}
    assert "o08" in rejected
    assert "wednesday" in rejected["o08"]["reason"].lower()


def test_minimum_spend_rejected():
    # o11 at v06 requires min_spend 1500
    res = check_offers("v06", "Wednesday", "13:00", 1000)
    rejected = {o["id"]: o for o in res["rejected_offers"]}
    assert "o11" in rejected
    assert "minimum spend" in rejected["o11"]["reason"].lower()


def test_discount_cap_and_bogo_cap():
    # o01 at v01: 20% off, max_discount 150. 20% of 1000 = 200 -> capped at 150.
    res = check_offers("v01", "Wednesday", "10:30", 1000)
    valid = {o["id"]: o for o in res["valid_offers"]}
    assert valid["o01"]["discount"] == 150

    # o14 at v07: bogo with value 400, min_spend 800, max_discount 400
    res_bogo = check_offers("v07", "Wednesday", "14:00", 1100)
    valid_bogo = {o["id"]: o for o in res_bogo["valid_offers"]}
    assert valid_bogo["o14"]["discount"] == 400


def test_over_budget_violation():
    # Use expensive stops + far travel to exceed a tight budget of Rs 2000
    stops = ["v06", "v07", "v10", "v11"]
    constraints = {**BASE_CONSTRAINTS, "budget": 2000}
    result = validate_plan(stops, constraints)
    assert result["valid"] is False
    assert any("exceeds budget" in v.lower() for v in result["violations"])


def test_closed_venue_at_arrival():
    # Start at 07:30 from Gulbahar -> Saddar (16m -> 07:46); v01 opens at 09:00
    constraints = {**BASE_CONSTRAINTS, "start_time": "07:30"}
    result = validate_plan(["v01", "v06", "v07", "v02"], constraints)
    assert result["valid"] is False
    assert any("closed at arrival" in v.lower() for v in result["violations"])


def test_visit_running_past_closing_time():
    # Start late at 16:00 -> Saddar (16m -> 16:16); v01 closes at 17:00, typical_minutes=75 -> 17:31
    constraints = {**BASE_CONSTRAINTS, "start_time": "16:00"}
    result = validate_plan(["v01", "v06", "v07", "v02"], constraints)
    assert result["valid"] is False
    assert any("past closing time" in v.lower() for v in result["violations"])


def test_walking_limit_violation():
    # v05 has walk_metres 450 (> 300m grandparent limit)
    result = validate_plan(["v05", "v06", "v07", "v02"], BASE_CONSTRAINTS)
    assert result["valid"] is False
    assert any("300m grandparent limit" in v for v in result["violations"])


def test_rain_rejects_outdoor_venue():
    # v04 is outdoor
    constraints = {**BASE_CONSTRAINTS, "rain": True}
    result = validate_plan(["v04", "v06", "v07", "v02"], constraints)
    assert result["valid"] is False
    assert any("outdoor" in v.lower() and "rain" in v.lower() for v in result["violations"])

    # search_venues with rain=True must exclude outdoor venues
    search = search_venues({"rain": True})
    assert all(v["indoor"] for v in search["venues"])


def test_early_closure_violation():
    # v07 normally closes at 21:30; force early closure at 13:00
    constraints = {
        **BASE_CONSTRAINTS,
        "early_closures": {"v07": "13:00"},
    }
    result = validate_plan(["v01", "v06", "v07", "v02"], constraints)
    assert result["valid"] is False
    assert any("13:00" in v for v in result["violations"])


def test_home_taxi_costs_included():
    # v02 (09:42-10:27) -> v01 (10:42-11:57) -> v06 (12:05-13:05) -> v07 (13:13-14:28)
    stops = ["v02", "v01", "v06", "v07"]
    result = validate_plan(stops, BASE_CONSTRAINTS)
    assert result["valid"] is True, result["violations"]

    expected_taxi = (
        get_travel("Gulbahar", "Qissa Khwani")["taxi_cost"]
        + get_travel("Qissa Khwani", "Saddar")["taxi_cost"]
        + get_travel("Saddar", "Saddar")["taxi_cost"]
        + get_travel("Saddar", "Saddar")["taxi_cost"]
        + get_travel("Saddar", "Gulbahar")["taxi_cost"]
    )
    assert result["totals"]["taxi_cost"] == expected_taxi
    assert result["home_return"]["to_area"] == "Gulbahar"
    assert result["totals"]["total_cost"] == result["totals"]["venue_net"] + expected_taxi


def test_replan_locks_finished_and_in_progress_stops():
    # v01 (09:46-11:01) -> v02 (11:16-12:01) -> v06 (12:16-13:16) -> v04 (13:41-14:56, outdoor)
    plan = validate_plan(["v01", "v02", "v06", "v04"], BASE_CONSTRAINTS)
    assert plan["valid"] is True, plan["violations"]

    snapshot = copy.deepcopy(plan["schedule"])
    # At 12:10, v01 & v02 are finished; v06 (12:16) & v04 (13:41) are upcoming
    ctx = replan_context(plan, "12:10", {"rain": True, "early_close": {"venue_id": "v06", "close": "13:00"}})

    assert len(ctx["locked_stops"]) == 2
    assert [s["venue_id"] for s in ctx["locked_stops"]] == ["v01", "v02"]
    for locked, orig in zip(ctx["locked_stops"], snapshot[:2]):
        assert locked["arrival_time"] == orig["arrival_time"]
        assert locked["departure_time"] == orig["departure_time"]
        assert locked["net_cost"] == orig["net_cost"]
        assert locked["taxi_cost"] == orig["taxi_cost"]

    expected_spent = sum(s["net_cost"] + s["taxi_cost"] for s in snapshot[:2])
    assert ctx["spent_so_far"] == expected_spent
    assert ctx["remaining_budget"] == 8000 - expected_spent

    broken_ids = {s["venue_id"]: s for s in ctx["broken_stops"]}
    assert "v04" in broken_ids  # outdoor in rain
    assert "v06" in broken_ids  # closes early at 13:00 before 13:16 departure
    assert ctx["kept_stops"] == []

    # At 13:00, v06 (12:16-13:16) is in progress so it counts as locked along with v01 & v02
    ctx_in_progress = replan_context(plan, "13:00", {"rain": True})
    assert [s["venue_id"] for s in ctx_in_progress["locked_stops"]] == ["v01", "v02", "v06"]
    assert ctx_in_progress["locked_stops"][2]["locked"] is True


def test_locked_outdoor_stop_not_rejected_on_rain_replan():
    # Bug 1: Morning outdoor park v08 is finished & locked before rain starts at 13:15.
    orig = validate_plan(["v08", "v01", "v06", "v02"], BASE_CONSTRAINTS)
    assert orig["valid"] is True, orig["violations"]

    ctx = replan_context(orig, "12:25", {"rain": True})
    # v08 (09:46-11:01) and v01 (11:09-12:24) are locked
    assert [s["venue_id"] for s in ctx["locked_stops"]] == ["v08", "v01"]

    replanned = validate_plan(
        ctx["locked_stops"] + ["v06", "v02"],
        ctx["updated_constraints"],
    )
    assert replanned["valid"] is True, replanned["violations"]
    assert replanned["schedule"][0]["arrival_time"] == orig["schedule"][0]["arrival_time"]
    assert replanned["schedule"][0]["departure_time"] == orig["schedule"][0]["departure_time"]
    assert replanned["schedule"][0]["net_cost"] == orig["schedule"][0]["net_cost"]
    assert replanned["schedule"][0]["taxi_cost"] == orig["schedule"][0]["taxi_cost"]


def test_replan_new_travel_never_starts_in_past():
    # Bug 2: Last locked stop v01 ends at 12:24, but current_time is 13:15.
    # New travel must start at 13:15 (max of current_time and last locked departure), not 12:24.
    orig = validate_plan(["v08", "v01", "v06", "v02"], BASE_CONSTRAINTS)
    assert orig["valid"] is True, orig["violations"]

    ctx = replan_context(orig, "13:15", {"rain": True})
    # Wait: v06 starts at 12:32 so at 13:15 v06 is locked; use 12:30? No, use a plan where stop 2 ends at 12:01 and stop 3 starts at 13:30?
    # Even simpler: pass only first 2 locked stops (ending 12:24) with current_time 13:15 via a 2-stop gap or check replan_context directly:
    plan_with_gap = validate_plan(["v08", "v01", "v02", "v06"], BASE_CONSTRAINTS)
    # In plan_with_gap: v08 (09:46-11:01), v01 (11:09-12:24), v02 (12:39-13:24), v06 (13:39-14:39)
    # Test no-locked-stops case at 13:15: available_from must be 13:15, and with locked stops ending 12:01 at 12:15:
    ctx_no_lock = replan_context(plan_with_gap, "09:40", {"rain": True})
    assert ctx_no_lock["locked_stops"] == []
    assert ctx_no_lock["available_from"] == "09:40"

    # Build a synthetic plan where stop 1 ends at 11:01 and stop 2 starts at 13:30
    # Wait: using ctx_gap directly by calling replan_context at 12:15 on a plan where v02 ends at 12:01:
    # Gulbahar->v02 (09:42-10:27), v01 (10:42-11:57), v06 (12:05-13:05) -> at 12:02, v01 ended at 11:57
    plan2 = validate_plan(["v02", "v01", "v06", "v07"], BASE_CONSTRAINTS)
    ctx2 = replan_context(plan2, "12:02", {"rain": True})
    assert [s["venue_id"] for s in ctx2["locked_stops"]] == ["v02", "v01"]
    assert ctx2["available_from"] == "12:02"

    replanned = validate_plan(ctx2["locked_stops"] + ["v06", "v07"], ctx2["updated_constraints"])
    assert replanned["valid"] is True, replanned["violations"]
    # v01 -> v06 is Saddar -> Saddar (8 min): must arrive at 12:02 + 8 = 12:10, NOT 11:57 + 8 = 12:05
    assert replanned["schedule"][2]["arrival_time"] == "12:10"


def test_duplicate_venue_is_violation():
    # Bug 3: Visiting the same venue twice (including repeating a locked stop) must be a violation.
    res = validate_plan(["v02", "v01", "v06", "v02"], BASE_CONSTRAINTS)
    assert res["valid"] is False
    assert any("twice" in v.lower() or "duplicate" in v.lower() for v in res["violations"])


def test_e2e_morning_park_rain_and_early_closure_replan():
    # Approve valid plan starting with outdoor park v08 (Garrison Park)
    # v08 (09:46-11:01) -> v01 (11:09-12:24) -> v06 (12:32-13:32) -> v07 (13:40-14:55)
    approved = validate_plan(["v08", "v01", "v06", "v07"], BASE_CONSTRAINTS)
    assert approved["valid"] is True, approved["violations"]

    # At 13:15, rain starts and next venue (v07) closes early at 14:00
    ctx = replan_context(
        approved,
        "13:15",
        {"rain": True, "early_close": {"venue_id": "v07", "close": "14:00"}},
    )
    assert [s["venue_id"] for s in ctx["locked_stops"]] == ["v08", "v01", "v06"]
    assert any(s["venue_id"] == "v07" for s in ctx["broken_stops"])

    # Replace broken afternoon stop with indoor venue v02 (Qissa Khwani Tea & Kehwa House, open until 22:00)
    replanned = validate_plan(ctx["locked_stops"] + ["v02"], ctx["updated_constraints"])
    assert replanned["valid"] is True, replanned["violations"]

    # Locked stops are identical to approved plan
    for locked, orig in zip(replanned["schedule"][:3], approved["schedule"][:3]):
        assert locked["venue_id"] == orig["venue_id"]
        assert locked["arrival_time"] == orig["arrival_time"]
        assert locked["departure_time"] == orig["departure_time"]
        assert locked["net_cost"] == orig["net_cost"]
        assert locked["taxi_cost"] == orig["taxi_cost"]

    # No new stop is outdoors
    assert all(s["indoor"] for s in replanned["schedule"][3:])
    # No new travel starts before 13:15 (v06 departs at 13:32, travel is 15m -> arrives 13:47)
    assert replanned["schedule"][3]["arrival_time"] >= "13:15"
    # At least 4 stops and total including trip home <= Rs 8,000
    assert len(replanned["schedule"]) >= 4
    assert replanned["home_return"]["to_area"] == "Gulbahar"
    assert replanned["totals"]["total_cost"] <= 8000
