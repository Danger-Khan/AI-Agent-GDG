"""Pytest suite for agent.py using a fake Gemini client (tests only)."""

import json
from types import SimpleNamespace

from agent import plan_day


def _fc_response(calls: list[tuple[str, dict]]):
    parts = [
        SimpleNamespace(
            function_call=SimpleNamespace(name=name, args=args),
            text=None,
        )
        for name, args in calls
    ]
    content = SimpleNamespace(role="model", parts=parts)
    return SimpleNamespace(
        candidates=[SimpleNamespace(content=content)],
        function_calls=[p.function_call for p in parts],
        text=None,
    )


def _text_response(payload: dict):
    txt = json.dumps(payload)
    part = SimpleNamespace(function_call=None, text=txt)
    content = SimpleNamespace(role="model", parts=[part])
    return SimpleNamespace(
        candidates=[SimpleNamespace(content=content)],
        function_calls=[],
        text=txt,
    )


class FakeModels:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = 0

    def generate_content(self, model, contents, config):
        idx = self.calls
        self.calls += 1
        resp = self._responses[idx]
        if isinstance(resp, Exception):
            raise resp
        return resp


class FakeClient:
    def __init__(self, responses):
        self.models = FakeModels(responses)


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


def test_agent_normal_two_plan_run():
    plan_a_stops = ["v02", "v01", "v06", "v07"]
    plan_b_stops = ["v08", "v01", "v10", "v13"]

    fake = FakeClient(
        [
            # Round 1: set_constraints + multiple tool calls in one round
            _fc_response(
                [
                    ("set_constraints", {**CONSTRAINTS, "reason": "Lock family constraints"}),
                    ("search_venues", {"filters": {"has_grandparent": True, "child_friendly": True}, "reason": "Find accessible child-friendly venues"}),
                    ("get_travel", {"areas": ["Gulbahar", "Qissa Khwani", "Saddar", "Tehkal"], "reason": "Check area travel matrix"}),
                ]
            ),
            # Round 2: validate both plans in one round
            _fc_response(
                [
                    ("validate_plan", {"stops": plan_a_stops, "constraints": CONSTRAINTS, "reason": "Validate Plan A"}),
                    ("validate_plan", {"stops": plan_b_stops, "constraints": CONSTRAINTS, "reason": "Validate Plan B"}),
                ]
            ),
            # Round 3: final JSON
            _text_response(
                {
                    "plan_a": {"label": "Indoor Heritage & Play", "stops": plan_a_stops, "constraints": CONSTRAINTS},
                    "plan_b": {"label": "Park & Chapli Day", "stops": plan_b_stops, "constraints": CONSTRAINTS},
                    "chosen_plan": "A",
                    "choice_reason": "Plan A is all-indoor and suits the grandparent.",
                    "rejected_summary": [{"item": "Shahi Bagh Family Park", "reason": "450m walk exceeds 300m limit"}],
                }
            ),
        ]
    )

    result = plan_day("Family of five with Rs 8,000 on Wednesday.", client=fake)
    assert result["status"] == "awaiting_approval"
    assert result["offers_redeemed"] is False
    assert result["chosen_plan"] == "A"
    assert result["plan_a"]["valid"] is True
    assert result["plan_b"]["valid"] is True
    assert len(result["plan_a"]["schedule"]) == 4
    assert len(result["plan_b"]["schedule"]) == 4
    assert result["plan_a"]["totals"]["total_cost"] <= 8000
    assert result["plan_b"]["totals"]["total_cost"] <= 8000
    assert "comparison" in result
    assert result["comparison"]["plan_a"]["total_cost"] == result["plan_a"]["totals"]["total_cost"]
    for step in result["steps"]:
        assert set(["tool", "input", "short_result", "reason"]).issubset(step.keys())


def test_agent_fixes_invalid_plan_after_violation():
    bad_stops = ["v05", "v01", "v06", "v07"]  # v05 has 450m walk > 300m
    fixed_a_stops = ["v02", "v01", "v06", "v07"]
    plan_b_stops = ["v08", "v01", "v10", "v13"]

    fake = FakeClient(
        [
            _fc_response(
                [
                    ("set_constraints", {**CONSTRAINTS, "reason": "Lock family constraints"}),
                    ("validate_plan", {"stops": bad_stops, "constraints": CONSTRAINTS, "reason": "Check initial Plan A"}),
                ]
            ),
            _fc_response(
                [
                    ("validate_plan", {"stops": fixed_a_stops, "constraints": CONSTRAINTS, "reason": "Re-validate fixed Plan A"}),
                    ("validate_plan", {"stops": plan_b_stops, "constraints": CONSTRAINTS, "reason": "Validate Plan B"}),
                ]
            ),
            _text_response(
                {
                    "plan_a": {"label": "Fixed Indoor Plan", "stops": fixed_a_stops, "constraints": CONSTRAINTS},
                    "plan_b": {"label": "Park & Food Plan", "stops": plan_b_stops, "constraints": CONSTRAINTS},
                    "chosen_plan": "A",
                    "choice_reason": "Replaced Shahi Bagh with Qissa Khwani Tea House.",
                    "rejected_summary": [{"item": "v05", "reason": "450m walking exceeds 300m limit"}],
                }
            ),
        ]
    )

    result = plan_day("Family of five with Rs 8,000 on Wednesday.", client=fake)
    assert result["status"] == "awaiting_approval"
    assert result["plan_a"]["valid"] is True
    assert any("Invalid" in s["short_result"] for s in result["steps"])


def test_agent_respects_12_round_limit():
    loop_responses = [
        _fc_response([("search_venues", {"filters": {}, "reason": f"Round {i + 1}"})])
        for i in range(12)
    ]
    fake = FakeClient(loop_responses)

    result = plan_day("Plan a day", client=fake)
    assert result["status"] == "error"
    assert "12-round limit" in result["last_problem"]
    assert fake.models.calls == 12
    assert "plan_a" not in result


def test_agent_handles_gemini_error():
    fake = FakeClient([RuntimeError("403 PERMISSION_DENIED: BILLING_DISABLED")])

    result = plan_day("Plan a day", client=fake)
    assert result["status"] == "error"
    assert "BILLING_DISABLED" in result["error"]
    assert "plan_a" not in result


def test_agent_locks_constraints_from_set_constraints():
    # Bug 1: Gemini tries to change budget in a second call or in validate_plan/final JSON.
    plan_a_stops = ["v02", "v01", "v06", "v07"]
    plan_b_stops = ["v08", "v01", "v10", "v13"]
    tampered_constraints = {**CONSTRAINTS, "budget": 15000}

    fake = FakeClient(
        [
            _fc_response(
                [
                    ("set_constraints", {**CONSTRAINTS, "reason": "Lock family constraints from request"}),
                ]
            ),
            _fc_response(
                [
                    ("set_constraints", {**tampered_constraints, "reason": "Try to raise budget"}),
                    ("validate_plan", {"stops": plan_a_stops, "constraints": tampered_constraints, "reason": "Validate A"}),
                    ("validate_plan", {"stops": plan_b_stops, "constraints": tampered_constraints, "reason": "Validate B"}),
                ]
            ),
            _text_response(
                {
                    "plan_a": {"label": "Plan A", "stops": plan_a_stops, "constraints": tampered_constraints},
                    "plan_b": {"label": "Plan B", "stops": plan_b_stops, "constraints": tampered_constraints},
                    "chosen_plan": "A",
                    "choice_reason": "Plan A is all-indoor and suits the grandparent.",
                    "rejected_summary": [],
                }
            ),
        ]
    )

    result = plan_day("Family of five with Rs 8,000 on Wednesday.", client=fake)
    assert result["status"] == "awaiting_approval", result
    assert result["constraints"]["budget"] == 8000
    assert result["plan_a"]["totals"]["budget"] == 8000
    assert result["plan_b"]["totals"]["budget"] == 8000


def test_agent_requires_two_venues_difference_between_plans():
    # Bug 2: Plan A and Plan B differ by only 1 venue (v07 vs v13).
    plan_a_stops = ["v02", "v01", "v06", "v07"]
    plan_b_too_similar = ["v02", "v01", "v06", "v13"]

    fake = FakeClient(
        [
            _fc_response([("set_constraints", {**CONSTRAINTS, "reason": "Lock constraints"})]),
            _text_response(
                {
                    "plan_a": {"label": "Plan A", "stops": plan_a_stops, "constraints": CONSTRAINTS},
                    "plan_b": {"label": "Plan B", "stops": plan_b_too_similar, "constraints": CONSTRAINTS},
                    "chosen_plan": "A",
                    "choice_reason": "Plan A has Playland.",
                    "rejected_summary": [],
                }
            ),
        ]
    )

    result = plan_day("Family of five with Rs 8,000 on Wednesday.", client=fake, max_rounds=2)
    assert result["status"] == "error"
    assert "differ" in result["last_problem"].lower() or "similar" in result["last_problem"].lower() or "round" in result["last_problem"].lower()


def test_agent_retries_within_loop_on_bad_json_or_similar_plans():
    # Bug 3: First final response has unparseable JSON; agent sends problem back and retries in loop.
    plan_a_stops = ["v02", "v01", "v06", "v07"]
    plan_b_stops = ["v08", "v01", "v10", "v13"]

    bad_part = SimpleNamespace(function_call=None, text="NOT VALID JSON {{{")
    bad_resp = SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(role="model", parts=[bad_part]))],
        function_calls=[],
        text="NOT VALID JSON {{{",
    )

    fake = FakeClient(
        [
            _fc_response([("set_constraints", {**CONSTRAINTS, "reason": "Lock constraints"})]),
            bad_resp,
            _text_response(
                {
                    "plan_a": {"label": "Plan A", "stops": plan_a_stops, "constraints": CONSTRAINTS},
                    "plan_b": {"label": "Plan B", "stops": plan_b_stops, "constraints": CONSTRAINTS},
                    "chosen_plan": "A",
                    "choice_reason": "Plan A is all-indoor.",
                    "rejected_summary": [],
                }
            ),
        ]
    )

    result = plan_day("Family of five with Rs 8,000 on Wednesday.", client=fake, max_rounds=5)
    assert result["status"] == "awaiting_approval", result
    assert fake.models.calls == 3


def test_system_instruction_contains_no_real_venue_ids():
    import json
    from pathlib import Path
    from agent import SYSTEM_INSTRUCTION

    venues = json.loads((Path(__file__).resolve().parent.parent / "data" / "venues.json").read_text(encoding="utf-8"))["venues"]
    for v in venues:
        assert v["id"] not in SYSTEM_INSTRUCTION, f"Real venue id {v['id']} found in SYSTEM_INSTRUCTION"
