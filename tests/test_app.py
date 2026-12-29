"""Pytest suite for FastAPI web app in main.py (uses fake Gemini client in tests only)."""

import copy
from fastapi.testclient import TestClient

import agent
import main
import tools

client = TestClient(main.app)

CONSTRAINTS = {
    "adults": 2,
    "grandparents": 1,
    "children": 2,
    "budget": 8000,
    "date": "Wednesday",
    "start_time": "09:30",
    "home_area": "Gulbahar",
    "rain": False,
}


def _sample_agent_result():
    plan_a = tools.validate_plan(["v02", "v01", "v06", "v07"], CONSTRAINTS)
    plan_a["label"] = "Indoor Heritage & Play"
    plan_b = tools.validate_plan(["v08", "v01", "v10", "v13"], CONSTRAINTS)
    plan_b["label"] = "Park & Chapli Day"
    return {
        "status": "awaiting_approval",
        "model": "fake-gemini",
        "constraints": CONSTRAINTS,
        "steps": [
            {"tool": "set_constraints", "input": CONSTRAINTS, "short_result": "Locked", "reason": "Extract constraints"},
            {"tool": "validate_plan", "input": {"stops": ["v02", "v01", "v06", "v07"]}, "short_result": "Valid", "reason": "Validate Plan A"},
        ],
        "plan_a": plan_a,
        "plan_b": plan_b,
        "comparison": {
            "plan_a": agent._plan_metrics(plan_a),
            "plan_b": agent._plan_metrics(plan_b),
        },
        "chosen_plan": "A",
        "choice_reason": "Plan A is all-indoor with low walking distances.",
        "rejected_summary": [{"item": "Shahi Bagh", "reason": "450m walk exceeds 300m limit"}],
        "offers_redeemed": False,
        "mock_data": True,
    }


def test_index_page_loads():
    resp = client.get("/")
    assert resp.status_code == 200
    assert "Day Agent" in resp.text
    assert "All prices, hours and offers are mock data" in resp.text
    assert "Plan our day" in resp.text


def test_plan_endpoint_with_fake_client(monkeypatch):
    monkeypatch.setattr(agent, "plan_day", lambda req: _sample_agent_result())
    resp = client.post("/api/plan", json={"request": "Family of five with Rs 8,000 on Wednesday."})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "awaiting_approval"
    assert data["offers_redeemed"] is False
    assert data["plan_a"]["valid"] is True
    assert data["plan_b"]["valid"] is True


def test_approve_endpoint_marks_offers_redeemed():
    sample = _sample_agent_result()
    resp = client.post("/api/approve", json={"plan": sample["plan_a"], "chosen_plan": "A"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "approved"
    assert data["offers_redeemed"] is True
    assert len(data["redeemed_offers"]) >= 1


def test_approve_rejects_tampered_plan():
    sample = _sample_agent_result()
    tampered = copy.deepcopy(sample["plan_a"])
    tampered["totals"]["total_cost"] = 100  # Tampered total cost!
    resp = client.post("/api/approve", json={"plan": tampered, "chosen_plan": "A"})
    assert resp.status_code == 400
    assert "mismatch" in resp.json()["detail"].lower()


def test_plan_endpoint_gemini_error(monkeypatch):
    monkeypatch.setattr(
        agent,
        "plan_day",
        lambda req: {"status": "error", "error": "Gemini request failed: 403 BILLING_DISABLED", "steps": []},
    )
    resp = client.post("/api/plan", json={"request": "Plan a day"})
    assert resp.status_code == 502
    assert "BILLING_DISABLED" in resp.json()["detail"]["message"]


def test_approve_rejects_faked_locked_stops_with_zero_cost():
    sample = _sample_agent_result()
    faked = copy.deepcopy(sample["plan_a"])
    for s in faked["schedule"]:
        s["locked"] = True
        s["net_cost"] = 0
        s["taxi_cost"] = 0
        s["gross_cost"] = 0
        s["discount"] = 0
    faked["totals"]["venue_net"] = 0
    faked["totals"]["taxi_cost"] = 320
    faked["totals"]["total_cost"] = 320

    resp = client.post("/api/approve", json={"plan": faked, "chosen_plan": "A"})
    assert resp.status_code == 400
    assert "locked" in resp.json()["detail"].lower()


def test_change_note_overrides_original_budget(monkeypatch):
    sample = _sample_agent_result()
    captured = {}

    def fake_plan_day(prompt, **kwargs):
        captured["prompt"] = prompt
        budget = agent._extract_budget_from_request(prompt)
        captured["extracted_budget"] = budget
        return _sample_agent_result()

    monkeypatch.setattr(agent, "plan_day", fake_plan_day)
    resp = client.post(
        "/api/change",
        json={
            "request": "Family of five with Rs 8,000 for a day in Peshawar on Wednesday.",
            "note": "Actually our budget is Rs 5,500 and move to Thursday.",
            "state": sample,
        },
    )
    assert resp.status_code == 200
    assert captured["extracted_budget"] == 5500


def test_replan_endpoint_and_reapprove_with_server_rebuilt_locks(monkeypatch):
    from types import SimpleNamespace
    import json

    approved = tools.validate_plan(["v08", "v01", "v06", "v07"], CONSTRAINTS)
    assert approved["valid"] is True

    # Fake Gemini client for replan_day:
    # At 12:00, v08 (09:46-11:01) and v01 (11:09-12:24) are locked.
    # v06 (12:32-13:32) closes early at 13:02 -> broken! v07 (13:40-14:55) is kept or replaced.
    # Option A: ["v10", "v07"] (food in Tehkal + Playland)
    # Option B: ["v10", "v02"] (food in Tehkal + Tea House)
    class FakeReplanModels:
        def __init__(self):
            self.calls = 0

        def generate_content(self, model, contents, config):
            self.calls += 1
            if self.calls == 1:
                fc = SimpleNamespace(
                    id="c1",
                    name="search_venues",
                    args={"filters": {"rain": True, "has_grandparent": True}, "reason": "Find indoor options"},
                )
                return SimpleNamespace(
                    candidates=[SimpleNamespace(content=SimpleNamespace(role="model", parts=[SimpleNamespace(function_call=fc, text=None)]))],
                    function_calls=[fc],
                    text=None,
                )
            txt = json.dumps(
                {
                    "no_valid_plan": False,
                    "plan_a": {"label": "Chapli & Playland", "new_stops": ["v10", "v07"]},
                    "plan_b": {"label": "Chapli & Tea House", "new_stops": ["v10", "v02"]},
                    "chosen_plan": "A",
                    "choice_reason": "Keeps Playland for the children indoors while replacing the early-closing restaurant.",
                    "rejected_summary": [{"item": "v06", "reason": "Closes early at 13:02"}],
                }
            )
            return SimpleNamespace(
                candidates=[SimpleNamespace(content=SimpleNamespace(role="model", parts=[SimpleNamespace(function_call=None, text=txt)]))],
                function_calls=[],
                text=txt,
            )

    fake_client = SimpleNamespace(models=FakeReplanModels())
    orig_replan_day = agent.replan_day
    monkeypatch.setattr(
        agent,
        "replan_day",
        lambda ap, ct, ev: orig_replan_day(ap, ct, ev, client=fake_client),
    )

    resp = client.post(
        "/api/replan",
        json={
            "approved_plan": approved,
            "current_time": "12:00",
            "rain": True,
            "early_close_venue_id": "v06",
            "early_close_time": "13:02",
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["status"] == "awaiting_approval"
    assert data["offers_redeemed"] is False
    assert [s["venue_id"] for s in data["plan_a"]["schedule"][:2]] == ["v08", "v01"]
    assert all(s["indoor"] for s in data["plan_a"]["schedule"][2:])
    assert data["plan_a"]["schedule"][2]["arrival_time"] >= "12:00"
    assert data["plan_a"]["totals"]["total_cost"] <= 8000
    assert "diff" in data

    # Now approve the replanned day using original_plan + replan_event
    approve_resp = client.post(
        "/api/approve",
        json={
            "plan": data["plan_a"],
            "chosen_plan": "A",
            "original_plan": data["original_plan"],
            "replan_event": data["replan_event"],
        },
    )
    assert approve_resp.status_code == 200, approve_resp.text
    app_data = approve_resp.json()
    assert app_data["status"] == "approved"
    assert app_data["offers_redeemed"] is True


DETAILS = {
    "adults": 3, "grandparents": 0, "children": 1, "budget": 9000,
    "start_time": "10:00", "end_time": "18:00",
}


def test_finish_time_is_enforced():
    stops = ["v02", "v01", "v06", "v07"]
    home = tools.validate_plan(stops, CONSTRAINTS)["home_return"]["arrival_time"]
    on_time = tools.validate_plan(stops, {**CONSTRAINTS, "end_time": home})
    assert on_time["valid"] and on_time["constraints"]["end_time"] == home
    late = tools.validate_plan(stops, {**CONSTRAINTS, "end_time": "13:00"})
    assert not late["valid"]
    assert any("finish time 13:00" in v for v in late["violations"])


def test_plan_passes_form_details_as_fixed(monkeypatch):
    seen = {}

    def fake(prompt, **kwargs):
        seen.update(kwargs)
        return _sample_agent_result()

    monkeypatch.setattr(agent, "plan_day", fake)
    resp = client.post("/api/plan", json={"request": "A day out", "details": DETAILS})
    assert resp.status_code == 200
    assert seen["fixed"] == DETAILS


def test_plan_rejects_bad_form_details():
    for bad in ({"end_time": "09:00"}, {"adults": 0}):
        resp = client.post("/api/plan", json={"request": "A day out", "details": {**DETAILS, **bad}})
        assert resp.status_code == 400


def test_gemini_cannot_change_fixed_details():
    from types import SimpleNamespace as NS

    call = NS(name="set_constraints", id="1", args={"adults": 9, "budget": 100, "date": "Wednesday"})
    reply = NS(candidates=[NS(content=NS(parts=[]))], function_calls=[call], text=None)
    fake = NS(models=NS(generate_content=lambda **kwargs: reply))
    result = agent.plan_day("A day out for Rs 5,000", client=fake, max_rounds=1, fixed=DETAILS)
    assert "Locked" in result["steps"][0]["short_result"]
    assert "9000" in result["steps"][0]["short_result"].replace(",", "")


GROUP = {
    "adults": 2, "grandparents": 1, "children": 2, "budget": 8000, "date": "Wednesday",
    "start_time": "10:00", "end_time": "18:00",
}


def _brute_force_lowest(constraints):
    """Slow check through validate_plan itself, for 4-stop days."""
    from itertools import permutations

    best = {}
    ids = [v["id"] for v in tools._get_venues()]
    for stops in permutations(ids, 4):
        plan = tools.validate_plan(list(stops), {**constraints, "budget": 10**7})
        if plan["valid"]:
            key = frozenset(stops)
            best[key] = min(best.get(key, 10**7), plan["totals"]["total_cost"])
    seen = []
    for stops, cost in sorted(best.items(), key=lambda item: item[1]):
        if any(len(stops - o) >= 2 and len(o - stops) >= 2 for o in seen):
            return cost
        seen.append(stops)
    return None


def test_lowest_budget_matches_validate_plan():
    pair = tools.cheapest_pair(GROUP)
    assert pair["lowest_budget"] == _brute_force_lowest(GROUP)
    for stops in pair["plans"]:
        assert tools.validate_plan(stops, {**GROUP, "budget": pair["lowest_budget"]})["valid"]


def test_low_budget_message_is_clear():
    pair = tools.cheapest_pair(GROUP)
    lowest = pair["lowest_budget"]
    message = tools.why_not_possible({**GROUP, "budget": 1000}, pair)
    assert "Rs 1,000 is too low for 5 people" in message
    assert f"Rs {lowest:,}" in message
    assert tools.why_not_possible({**GROUP, "budget": lowest - 1}, pair)
    assert tools.why_not_possible({**GROUP, "budget": lowest}, pair) is None


def test_short_day_message_is_about_time():
    short = {**GROUP, "end_time": "12:00"}
    message = tools.why_not_possible(short, tools.cheapest_pair(short))
    assert "not enough time between 10:00 and 12:00" in message


def test_low_budget_stops_after_one_gemini_call(monkeypatch):
    from types import SimpleNamespace as NS

    calls = []
    call = NS(name="set_constraints", id="1", args={"adults": 2, "budget": 1000, "date": "Wednesday"})
    reply = NS(candidates=[NS(content=NS(parts=[]))], function_calls=[call], text=None)
    fake = NS(models=NS(generate_content=lambda **kwargs: calls.append(1) or reply))
    real = agent.plan_day
    monkeypatch.setattr(agent, "plan_day", lambda text, **kw: real(text, client=fake, **kw))
    details = {k: v for k, v in GROUP.items() if k != "date"}
    resp = client.post("/api/plan", json={"request": "A day out", "details": {**details, "budget": 1000}})
    assert resp.status_code == 422
    assert "too low" in resp.json()["detail"]["message"]
    assert len(calls) == 1
