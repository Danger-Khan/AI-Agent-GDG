"""Deterministic planning and validation tools for Family Day Agent.

All time, distance, discount, and budget calculations are performed in pure Python.
"""

from __future__ import annotations

import json
from datetime import date as DateType, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).parent / "data"
WEDNESDAY_DATE = DateType(2026, 12, 30)
GRANDPARENT_WALK_LIMIT_M = 300
MIN_STOPS_FULL_DAY = 4


@lru_cache(maxsize=None)
def _load_json(filename: str) -> dict[str, Any]:
    with (DATA_DIR / filename).open("r", encoding="utf-8") as f:
        return json.load(f)


def _get_venues() -> list[dict[str, Any]]:
    return _load_json("venues.json")["venues"]


def _get_venue_map() -> dict[str, dict[str, Any]]:
    return {v["id"]: v for v in _get_venues()}


def _get_offers() -> list[dict[str, Any]]:
    return _load_json("offers.json")["offers"]


def _get_travel_routes() -> dict[str, dict[str, dict[str, int]]]:
    return _load_json("travel.json")["routes"]


def _parse_time(hhmm: str) -> int:
    parts = hhmm.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid time format '{hhmm}', expected HH:MM")
    hours, minutes = int(parts[0]), int(parts[1])
    if not (0 <= hours <= 23 and 0 <= minutes <= 59):
        raise ValueError(f"Time out of range: '{hhmm}'")
    return hours * 60 + minutes


def _format_time(minutes: int) -> str:
    hours = (minutes // 60) % 24
    mins = minutes % 60
    return f"{hours:02d}:{mins:02d}"


def _resolve_date(date_str: str) -> DateType:
    cleaned = date_str.strip()
    lower = cleaned.lower()
    weekdays = {
        "monday": 0,
        "tuesday": 1,
        "wednesday": 2,
        "thursday": 3,
        "friday": 4,
        "saturday": 5,
        "sunday": 6,
    }
    if lower == "wednesday":
        return WEDNESDAY_DATE
    if lower in weekdays:
        delta = weekdays[lower] - WEDNESDAY_DATE.weekday()
        return WEDNESDAY_DATE + timedelta(days=delta)
    return DateType.fromisoformat(cleaned)


def search_venues(filters: dict[str, Any] | None = None) -> dict[str, Any]:
    """Filter venues by category, area, indoor/rain, walking limit, child-friendliness, seating, and hours."""
    filters = filters or {}
    venues = _get_venues()
    matched: list[dict[str, Any]] = []
    warnings: list[str] = []

    category = filters.get("category")
    area = filters.get("area")
    indoor = filters.get("indoor")
    rain = bool(filters.get("rain", False))
    max_walk = filters.get("max_walk_metres")
    if filters.get("has_grandparent") and max_walk is None:
        max_walk = GRANDPARENT_WALK_LIMIT_M
    child_friendly = filters.get("child_friendly")
    has_seating = filters.get("has_seating")
    open_at = filters.get("open_at")
    open_until = filters.get("open_until")
    max_family_cost = filters.get("max_cost_family")

    for v in venues:
        if category is not None:
            cats = [category] if isinstance(category, str) else list(category)
            if v["category"] not in cats:
                continue
        if area is not None and v["area"].lower() != str(area).lower():
            continue
        if rain and not v["indoor"]:
            continue
        if indoor is not None and v["indoor"] is not bool(indoor):
            continue
        if max_walk is not None and v["walk_metres"] > int(max_walk):
            continue
        if child_friendly is not None and v["child_friendly"] is not bool(child_friendly):
            continue
        if has_seating is not None and v["has_seating"] is not bool(has_seating):
            continue
        if open_at is not None:
            t_at = _parse_time(open_at)
            if t_at < _parse_time(v["open"]) or t_at >= _parse_time(v["close"]):
                continue
        if open_until is not None:
            if _parse_time(v["close"]) < _parse_time(open_until):
                continue
        if max_family_cost is not None:
            family_cost = 3 * v["cost_adult"] + 2 * v["cost_child"]
            if family_cost > int(max_family_cost):
                continue

        matched.append(v)
        if not v["hours_verified"]:
            warnings.append(
                f"{v['name']} ({v['id']}) has unverified hours ({v['open']}-{v['close']})."
            )

    return {"venues": matched, "count": len(matched), "warnings": warnings}


def check_offers(venue_id: str, date: str, time: str, spend: int | float) -> dict[str, Any]:
    """Evaluate all offers for a venue at a given date, time, and spend."""
    venue_map = _get_venue_map()
    if venue_id not in venue_map:
        return {
            "venue_id": venue_id,
            "valid_offers": [],
            "rejected_offers": [],
            "best_offer": None,
            "error": f"Unknown venue_id: {venue_id}",
        }

    resolved_date = _resolve_date(date)
    day_name = resolved_date.strftime("%A")
    time_min = _parse_time(time)
    spend_val = max(0, int(round(spend)))

    valid_offers: list[dict[str, Any]] = []
    rejected_offers: list[dict[str, Any]] = []

    for o in _get_offers():
        if o["venue_id"] != venue_id:
            continue

        expiry = DateType.fromisoformat(o["expiry_date"])
        if expiry < resolved_date:
            rejected_offers.append(
                {
                    "id": o["id"],
                    "title": o["title"],
                    "reason": f"Offer expired on {o['expiry_date']}",
                }
            )
            continue

        if day_name not in o["valid_days"]:
            rejected_offers.append(
                {
                    "id": o["id"],
                    "title": o["title"],
                    "reason": f"Wrong day: not valid on {day_name}",
                }
            )
            continue

        vf_min = _parse_time(o["valid_from"])
        vu_min = _parse_time(o["valid_until"])
        if time_min < vf_min or time_min > vu_min:
            rejected_offers.append(
                {
                    "id": o["id"],
                    "title": o["title"],
                    "reason": f"Outside offer hours ({o['valid_from']}-{o['valid_until']}) at {time}",
                }
            )
            continue

        if spend_val < o["min_spend"]:
            rejected_offers.append(
                {
                    "id": o["id"],
                    "title": o["title"],
                    "reason": f"Minimum spend Rs {o['min_spend']} not met (spend is Rs {spend_val})",
                }
            )
            continue

        if o["type"] == "percent":
            raw_discount = round(spend_val * o["value"] / 100)
        elif o["type"] in ("bogo", "fixed"):
            raw_discount = int(o["value"])
        else:
            rejected_offers.append(
                {
                    "id": o["id"],
                    "title": o["title"],
                    "reason": f"Unsupported offer type: {o['type']}",
                }
            )
            continue

        discount = max(0, min(raw_discount, int(o["max_discount"]), spend_val))
        valid_offers.append(
            {
                "id": o["id"],
                "title": o["title"],
                "type": o["type"],
                "raw_discount": raw_discount,
                "discount": discount,
                "max_discount": int(o["max_discount"]),
                "final_spend": spend_val - discount,
                "excluded_items": o["excluded_items"],
            }
        )

    valid_offers.sort(key=lambda item: item["discount"], reverse=True)
    return {
        "venue_id": venue_id,
        "date": resolved_date.isoformat(),
        "time": time,
        "spend": spend_val,
        "valid_offers": valid_offers,
        "rejected_offers": rejected_offers,
        "best_offer": valid_offers[0] if valid_offers else None,
    }


def get_travel(from_area: str, to_area: str) -> dict[str, Any]:
    """Return travel minutes and taxi cost between two Peshawar areas."""
    routes = _get_travel_routes()
    if from_area not in routes:
        return {"error": f"Unknown origin area: {from_area}"}
    if to_area not in routes[from_area]:
        return {"error": f"Unknown destination area: {to_area}"}
    leg = routes[from_area][to_area]
    return {
        "from_area": from_area,
        "to_area": to_area,
        "minutes": int(leg["minutes"]),
        "taxi_cost": int(leg["taxi_cost"]),
    }


def _normalize_early_closures(early_closures: Any, venue_map: dict[str, dict[str, Any]]) -> dict[str, str]:
    result: dict[str, str] = {}
    if not early_closures:
        return result
    if isinstance(early_closures, dict):
        # Single closure object {"venue_id": ..., "close": ...} or mapping {"v04": "14:00"}
        if "close" in early_closures and ("venue_id" in early_closures or "venue_name" in early_closures):
            early_closures = [early_closures]
        else:
            for k, v in early_closures.items():
                result[str(k)] = str(v)
            return result
    if isinstance(early_closures, list):
        name_to_id = {v["name"].lower(): v["id"] for v in venue_map.values()}
        for item in early_closures:
            vid = item.get("venue_id")
            if not vid and item.get("venue_name"):
                vid = name_to_id.get(item["venue_name"].lower())
            if vid and item.get("close"):
                result[vid] = str(item["close"])
    return result


def validate_plan(stops: list[Any], constraints: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate a full-day plan against hours, travel, budget, walking limit, rain, and child rules."""
    constraints = dict(constraints or {})
    venue_map = _get_venue_map()

    adults = int(constraints.get("adults", 2))
    grandparents = int(constraints.get("grandparents", 1))
    children = int(constraints.get("children", 2))
    budget = int(constraints.get("budget", 8000))
    plan_date = str(constraints.get("date", WEDNESDAY_DATE.isoformat()))
    resolved_date = _resolve_date(plan_date).isoformat()
    start_time = str(constraints.get("start_time", "09:30"))
    end_time = str(constraints.get("end_time") or "") or None
    home_area = str(constraints.get("home_area", "Gulbahar"))
    rain = bool(constraints.get("rain", False))
    early_closures = _normalize_early_closures(constraints.get("early_closures"), venue_map)

    violations: list[str] = []
    warnings: list[str] = []
    schedule: list[dict[str, Any]] = []
    cost_breakdown: list[dict[str, Any]] = []
    rejected_offers_summary: list[dict[str, Any]] = []

    if len(stops) < MIN_STOPS_FULL_DAY:
        violations.append(
            f"Full-day plan requires at least {MIN_STOPS_FULL_DAY} stops, got {len(stops)}."
        )

    current_time_min = _parse_time(start_time)
    current_area = home_area
    total_venue_gross = 0
    total_discount = 0
    total_venue_net = 0
    total_taxi_cost = 0
    has_food = False
    seen_venue_ids: set[str] = set()
    had_locked = False
    applied_replan_start = False

    replan_start_str = constraints.get("available_from") or constraints.get("current_time")
    replan_start_min = _parse_time(str(replan_start_str)) if replan_start_str else None

    for idx, raw_stop in enumerate(stops):
        if isinstance(raw_stop, str):
            venue_id = raw_stop
            requested_offer_id = None
            is_locked = False
        elif isinstance(raw_stop, dict):
            venue_id = raw_stop.get("venue_id", "")
            requested_offer_id = raw_stop.get("offer_id")
            is_locked = bool(raw_stop.get("locked", False))
        else:
            violations.append(f"Stop {idx + 1}: invalid stop format.")
            continue

        if venue_id not in venue_map:
            violations.append(f"Stop {idx + 1}: unknown venue_id '{venue_id}'.")
            continue

        venue = venue_map[venue_id]
        if venue_id in seen_venue_ids:
            violations.append(
                f"Duplicate venue {venue['name']} ({venue_id}): cannot visit the same venue twice in one plan."
            )
        seen_venue_ids.add(venue_id)

        if venue["category"] == "food":
            has_food = True

        if is_locked and isinstance(raw_stop, dict):
            had_locked = True
            gross_cost = int(raw_stop.get("gross_cost", (adults + grandparents) * int(venue["cost_adult"]) + children * int(venue["cost_child"])))
            discount = int(raw_stop.get("discount", 0))
            net_cost = int(raw_stop.get("net_cost", gross_cost - discount))
            taxi_cost = int(raw_stop.get("taxi_cost", 0))
            applied_offer = raw_stop.get("offer_used")

            total_venue_gross += gross_cost
            total_discount += discount
            total_venue_net += net_cost
            total_taxi_cost += taxi_cost

            stop_entry = {
                "stop_number": len(schedule) + 1,
                "venue_id": venue_id,
                "venue_name": raw_stop.get("venue_name", venue["name"]),
                "area": raw_stop.get("area", venue["area"]),
                "category": raw_stop.get("category", venue["category"]),
                "indoor": raw_stop.get("indoor", venue["indoor"]),
                "walk_metres": raw_stop.get("walk_metres", venue["walk_metres"]),
                "hours_verified": raw_stop.get("hours_verified", venue["hours_verified"]),
                "travel_from": raw_stop.get("travel_from", current_area),
                "travel_minutes": int(raw_stop.get("travel_minutes", 0)),
                "taxi_cost": taxi_cost,
                "arrival_time": raw_stop["arrival_time"],
                "departure_time": raw_stop["departure_time"],
                "typical_minutes": int(raw_stop.get("typical_minutes", venue["typical_minutes"])),
                "open": raw_stop.get("open", venue["open"]),
                "close": raw_stop.get("close", venue["close"]),
                "gross_cost": gross_cost,
                "discount": discount,
                "net_cost": net_cost,
                "offer_used": applied_offer,
                "locked": True,
            }
            schedule.append(stop_entry)
            cost_breakdown.append(
                {
                    "stop_number": stop_entry["stop_number"],
                    "venue_id": venue_id,
                    "venue_name": stop_entry["venue_name"],
                    "taxi_cost": taxi_cost,
                    "gross_cost": gross_cost,
                    "discount": discount,
                    "net_cost": net_cost,
                    "stop_total_with_taxi": net_cost + taxi_cost,
                    "offer_id": applied_offer["id"] if isinstance(applied_offer, dict) else None,
                }
            )
            current_time_min = _parse_time(stop_entry["departure_time"])
            current_area = stop_entry["area"]
            continue

        if not applied_replan_start and replan_start_min is not None:
            if had_locked:
                current_time_min = max(current_time_min, replan_start_min)
            else:
                current_time_min = replan_start_min
            applied_replan_start = True

        travel = get_travel(current_area, venue["area"])
        if "error" in travel:
            violations.append(f"Stop {idx + 1} ({venue['name']}): {travel['error']}")
            continue

        travel_minutes = travel["minutes"]
        taxi_cost = travel["taxi_cost"]
        total_taxi_cost += taxi_cost

        arrival_min = current_time_min + travel_minutes
        departure_min = arrival_min + int(venue["typical_minutes"])
        arrival_str = _format_time(arrival_min)
        departure_str = _format_time(departure_min)

        effective_close = early_closures.get(venue_id, venue["close"])
        open_min = _parse_time(venue["open"])
        close_min = _parse_time(effective_close)

        if arrival_min < open_min:
            violations.append(
                f"{venue['name']} is closed at arrival {arrival_str} (opens at {venue['open']})."
            )
        if arrival_min >= close_min:
            violations.append(
                f"{venue['name']} is closed at arrival {arrival_str} (closes at {effective_close})."
            )
        elif departure_min > close_min:
            violations.append(
                f"{venue['name']} visit ({arrival_str}-{departure_str}) runs past closing time {effective_close}."
            )

        if grandparents > 0 and venue["walk_metres"] > GRANDPARENT_WALK_LIMIT_M:
            violations.append(
                f"{venue['name']} requires {venue['walk_metres']}m walking, exceeding the {GRANDPARENT_WALK_LIMIT_M}m grandparent limit."
            )

        if children > 0 and not venue["child_friendly"]:
            violations.append(f"{venue['name']} is not child-friendly.")

        if rain and not venue["indoor"]:
            violations.append(f"{venue['name']} is outdoor and not allowed when it rains.")

        if not venue["hours_verified"]:
            warnings.append(
                f"{venue['name']} has unverified opening hours ({venue['open']}-{venue['close']})."
            )

        gross_cost = (adults + grandparents) * int(venue["cost_adult"]) + children * int(venue["cost_child"])
        offer_check = check_offers(venue_id, resolved_date, arrival_str, gross_cost)
        for rej in offer_check["rejected_offers"]:
            rejected_offers_summary.append({"venue_id": venue_id, "venue_name": venue["name"], **rej})

        applied_offer = None
        discount = 0
        if requested_offer_id:
            matching = [o for o in offer_check["valid_offers"] if o["id"] == requested_offer_id]
            if matching:
                applied_offer = matching[0]
                discount = applied_offer["discount"]
            else:
                rej_match = [o for o in offer_check["rejected_offers"] if o["id"] == requested_offer_id]
                reason = rej_match[0]["reason"] if rej_match else "Offer not valid for this venue"
                violations.append(f"Requested offer {requested_offer_id} at {venue['name']} invalid: {reason}")
        elif offer_check["best_offer"] is not None:
            applied_offer = offer_check["best_offer"]
            discount = applied_offer["discount"]

        net_cost = gross_cost - discount
        total_venue_gross += gross_cost
        total_discount += discount
        total_venue_net += net_cost

        stop_entry = {
            "stop_number": len(schedule) + 1,
            "venue_id": venue_id,
            "venue_name": venue["name"],
            "area": venue["area"],
            "category": venue["category"],
            "indoor": venue["indoor"],
            "walk_metres": venue["walk_metres"],
            "hours_verified": venue["hours_verified"],
            "travel_from": current_area,
            "travel_minutes": travel_minutes,
            "taxi_cost": taxi_cost,
            "arrival_time": arrival_str,
            "departure_time": departure_str,
            "typical_minutes": int(venue["typical_minutes"]),
            "open": venue["open"],
            "close": effective_close,
            "gross_cost": gross_cost,
            "discount": discount,
            "net_cost": net_cost,
            "offer_used": applied_offer,
            "locked": is_locked,
        }
        schedule.append(stop_entry)
        cost_breakdown.append(
            {
                "stop_number": stop_entry["stop_number"],
                "venue_id": venue_id,
                "venue_name": venue["name"],
                "taxi_cost": taxi_cost,
                "gross_cost": gross_cost,
                "discount": discount,
                "net_cost": net_cost,
                "stop_total_with_taxi": net_cost + taxi_cost,
                "offer_id": applied_offer["id"] if applied_offer else None,
            }
        )

        current_time_min = departure_min
        current_area = venue["area"]

    home_return = None
    if schedule:
        ret_travel = get_travel(current_area, home_area)
        if "error" in ret_travel:
            violations.append(f"Return home from {current_area}: {ret_travel['error']}")
        else:
            total_taxi_cost += ret_travel["taxi_cost"]
            return_arrival_min = current_time_min + ret_travel["minutes"]
            home_return = {
                "from_area": current_area,
                "to_area": home_area,
                "minutes": ret_travel["minutes"],
                "taxi_cost": ret_travel["taxi_cost"],
                "departure_time": _format_time(current_time_min),
                "arrival_time": _format_time(return_arrival_min),
            }
            if end_time and return_arrival_min > _parse_time(end_time):
                violations.append(
                    f"Home at {_format_time(return_arrival_min)}, after the finish time {end_time}."
                )

    if stops and not has_food:
        violations.append("Full-day plan must include at least one food venue.")

    total_cost = total_venue_net + total_taxi_cost
    if total_cost > budget:
        violations.append(f"Total cost Rs {total_cost} exceeds budget Rs {budget}.")

    return {
        "valid": len(violations) == 0,
        "constraints": {
            "adults": adults,
            "grandparents": grandparents,
            "children": children,
            "budget": budget,
            "date": resolved_date,
            "start_time": start_time,
            **({"end_time": end_time} if end_time else {}),
            "home_area": home_area,
            "rain": rain,
            "early_closures": early_closures,
        },
        "schedule": schedule,
        "home_return": home_return,
        "cost_breakdown": cost_breakdown,
        "totals": {
            "venue_gross": total_venue_gross,
            "total_discount": total_discount,
            "venue_net": total_venue_net,
            "taxi_cost": total_taxi_cost,
            "total_cost": total_cost,
            "budget": budget,
            "remaining_budget": budget - total_cost,
        },
        "violations": violations,
        "warnings": warnings,
        "rejected_offers": rejected_offers_summary,
    }


def cheapest_pair(constraints: dict[str, Any]) -> dict[str, Any] | None:
    """Two cheapest different valid plans and the budget they need, or None if none fit the day.

    Checks every order of 4 or 5 stops, ignoring the budget. "Different" matches the agent's
    rule: each plan has at least two venues that the other does not.
    """
    c = validate_plan([], constraints)["constraints"]
    routes = _get_travel_routes()
    if c["home_area"] not in routes:
        raise ValueError(f"Unknown home area: {c['home_area']}")
    grown_ups, children = c["adults"] + c["grandparents"], c["children"]
    end_min = _parse_time(c["end_time"]) if c.get("end_time") else 24 * 60
    venues = {
        v["id"]: {
            "area": v["area"],
            "food": v["category"] == "food",
            "open": _parse_time(v["open"]),
            "close": _parse_time(c["early_closures"].get(v["id"], v["close"])),
            "minutes": int(v["typical_minutes"]),
            "gross": grown_ups * int(v["cost_adult"]) + children * int(v["cost_child"]),
        }
        for v in _get_venues()
        if not (c["grandparents"] > 0 and v["walk_metres"] > GRANDPARENT_WALK_LIMIT_M)
        and not (children > 0 and not v["child_friendly"])
        and not (c["rain"] and not v["indoor"])
    }
    net_cache: dict[tuple[str, int], int] = {}
    cheapest: dict[frozenset[str], tuple[int, tuple[str, ...]]] = {}

    def net_cost(venue_id: str, arrival: int) -> int:
        key = (venue_id, arrival)
        if key not in net_cache:
            gross = venues[venue_id]["gross"]
            best = check_offers(venue_id, c["date"], _format_time(arrival), gross)["best_offer"]
            net_cache[key] = gross - (best["discount"] if best else 0)
        return net_cache[key]

    def visit(path: tuple[str, ...], area: str, now: int, cost: int) -> None:
        if len(path) >= MIN_STOPS_FULL_DAY and any(venues[p]["food"] for p in path):
            home = routes[area][c["home_area"]]
            if now + home["minutes"] <= end_min:
                key = frozenset(path)
                option = (cost + home["taxi_cost"], path)
                cheapest[key] = min(cheapest.get(key, option), option)
        if len(path) == MIN_STOPS_FULL_DAY + 1:
            return
        for venue_id, v in venues.items():
            if venue_id in path:
                continue
            leg = routes[area][v["area"]]
            arrival = now + leg["minutes"]
            leaves = arrival + v["minutes"]
            if arrival < v["open"] or leaves > v["close"] or leaves > end_min:
                continue
            visit(path + (venue_id,), v["area"], leaves, cost + leg["taxi_cost"] + net_cost(venue_id, arrival))

    visit((), c["home_area"], _parse_time(c["start_time"]), 0)

    seen: list[tuple[str, ...]] = []
    for cost, path in sorted(cheapest.values()):
        for other in seen:
            if len(set(path) - set(other)) >= 2 and len(set(other) - set(path)) >= 2:
                return {"lowest_budget": cost, "plans": [list(other), list(path)]}
        seen.append(path)
    return None


def why_not_possible(constraints: dict[str, Any], pair: dict[str, Any] | None) -> str | None:
    """Plain message when no two plans can fit the budget or the day, else None.

    pair: the result of cheapest_pair for the same constraints.
    """
    if pair is None:
        end = f" and {constraints['end_time']}" if constraints.get("end_time") else " onwards"
        joiner = "between" if constraints.get("end_time") else "from"
        return (
            f"There is not enough time {joiner} {constraints.get('start_time', '09:30')}{end} for two plans "
            f"with at least {MIN_STOPS_FULL_DAY} stops and a meal. Try a longer day."
        )
    budget, lowest = int(constraints["budget"]), pair["lowest_budget"]
    if budget >= lowest:
        return None
    people = sum(int(constraints.get(k, 0)) for k in ("adults", "grandparents", "children"))
    suggested = (lowest // 500 + 1) * 500
    return (
        f"Rs {budget:,} is too low for {people} {'person' if people == 1 else 'people'}. "
        f"Two plans with at least {MIN_STOPS_FULL_DAY} stops and a meal need at least Rs {lowest:,}, including taxis. "
        f"Try Rs {suggested:,} or more{', or fewer people' if people > 1 else ''}."
    )


def replan_context(plan: dict[str, Any], current_time: str, event: dict[str, Any] | None = None) -> dict[str, Any]:
    """Lock finished or in-progress stops, compute remaining budget/time, and flag broken later stops."""
    event = event or {}
    venue_map = _get_venue_map()
    now_min = _parse_time(current_time)

    constraints = dict(plan.get("constraints", {}))
    budget = int(constraints.get("budget", plan.get("totals", {}).get("budget", 8000)))
    home_area = str(constraints.get("home_area", "Gulbahar"))
    rain = bool(event.get("rain", constraints.get("rain", False)))

    early_closures = dict(constraints.get("early_closures", {}))
    if "early_close" in event and event["early_close"]:
        early_closures.update(_normalize_early_closures(event["early_close"], venue_map))
    if "early_closures" in event and event["early_closures"]:
        early_closures.update(_normalize_early_closures(event["early_closures"], venue_map))

    locked_stops: list[dict[str, Any]] = []
    remaining_stops: list[dict[str, Any]] = []
    kept_stops: list[dict[str, Any]] = []
    broken_stops: list[dict[str, Any]] = []

    spent_so_far = 0
    for stop in plan.get("schedule", []):
        arr_min = _parse_time(stop["arrival_time"])
        if arr_min <= now_min:
            locked_copy = dict(stop)
            locked_copy["locked"] = True
            locked_stops.append(locked_copy)
            spent_so_far += int(stop["net_cost"]) + int(stop["taxi_cost"])
        else:
            remaining_stops.append(dict(stop))

    if locked_stops:
        last_locked = locked_stops[-1]
        current_area = last_locked["area"]
        available_from = _format_time(max(now_min, _parse_time(last_locked["departure_time"])))
    else:
        current_area = home_area
        available_from = current_time

    for stop in remaining_stops:
        vid = stop["venue_id"]
        venue = venue_map[vid]
        reasons: list[str] = []

        if rain and not venue["indoor"]:
            reasons.append(f"{venue['name']} is outdoor and not allowed in rain.")

        if vid in early_closures:
            new_close = early_closures[vid]
            if _parse_time(stop["departure_time"]) > _parse_time(new_close):
                reasons.append(
                    f"{venue['name']} closes early at {new_close} (visit ends {stop['departure_time']})."
                )

        if reasons:
            broken_stops.append({**stop, "broken_reasons": reasons})
        else:
            kept_stops.append(stop)

    updated_constraints = {
        **constraints,
        "rain": rain,
        "early_closures": early_closures,
        "available_from": available_from,
        "current_time": current_time,
    }

    return {
        "current_time": current_time,
        "home_area": home_area,
        "current_area": current_area,
        "available_from": available_from,
        "locked_stops": locked_stops,
        "spent_so_far": spent_so_far,
        "budget": budget,
        "remaining_budget": budget - spent_so_far,
        "remaining_stops": remaining_stops,
        "kept_stops": kept_stops,
        "broken_stops": broken_stops,
        "updated_constraints": updated_constraints,
    }
