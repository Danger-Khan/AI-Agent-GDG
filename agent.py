"""Family Day Agent powered by Gemini on Vertex AI (ADC only, no API key)."""

from __future__ import annotations

import json
import os
import re
from typing import Any

from google import genai
from google.genai import types

import tools

MAX_ROUNDS = 12
TIGHT_BUDGET_FACTOR = 1.5  # below this multiple of the lowest budget, show Gemini the cheapest plans
DEFAULT_LOCATION = "global"
DEFAULT_MODEL = "gemini-3.8-flash"

SYSTEM_INSTRUCTION = """You are Family Day Agent, a fast, careful Peshawar day-trip planner for groups.
In labels, reasons and summaries, say "group" or "everyone", never "family", unless it is part of a venue or offer name. Say "older adults", never "grandparents".
You MUST use the provided tools for all venue lookups, offer checks, travel times/costs, and plan validation.
NEVER calculate money, discounts, or travel/visit times yourself — always rely on tool outputs.

Fast Workflow (minimize rounds):
1. Round 1: Call set_constraints ONCE with adults, grandparents, children, budget, date, home_area (default "Gulbahar"), and needs extracted from the request. Include start_time ONLY if the user explicitly stated one, and end_time ONLY if the user stated when to be home. Older adults count as grandparents. In the SAME round (or Round 2), make ALL needed search_venues, check_offers, and get_travel(areas=[...]) calls in parallel.
2. Next round: Build TWO genuinely different complete plans (Plan A and Plan B) that differ by at least 2 venues (same venues reordered is NOT allowed). Each plan must have at least 4 stops and at least 1 food venue. Call validate_plan on BOTH plans in the same round. Do not repeat an identical validate_plan call.
3. If validate_plan reports violations, fix the stops and re-validate only the changed plan.
4. Final response: Return ONLY a valid JSON object (no markdown fences). Do NOT include any rupee costs, discounts, budgets, or clock times in choice_reason; explain only qualitative reasons (indoor/outdoor, walking distance, variety, child-friendliness).

JSON format:
{
  "plan_a": {
    "label": "Short title for Plan A",
    "stops": ["<venue_id_1>", "<venue_id_2>", "<venue_id_3>", "<venue_id_4>"],
    "start_time": "<HH:MM>"
  },
  "plan_b": {
    "label": "Short title for Plan B",
    "stops": ["<venue_id_5>", "<venue_id_6>", "<venue_id_7>", "<venue_id_8>"],
    "start_time": "<HH:MM>"
  },
  "chosen_plan": "A",
  "choice_reason": "Qualitative explanation without numbers, costs, or times.",
  "rejected_summary": [
    {"item": "Venue or offer name", "reason": "Why it was rejected"}
  ]
}
"""

CONSTRAINTS_SCHEMA = types.Schema(
    type=types.Type.OBJECT,
    properties={
        "adults": types.Schema(type=types.Type.INTEGER),
        "grandparents": types.Schema(type=types.Type.INTEGER),
        "children": types.Schema(type=types.Type.INTEGER),
        "budget": types.Schema(type=types.Type.INTEGER),
        "date": types.Schema(type=types.Type.STRING),
        "home_area": types.Schema(type=types.Type.STRING),
        "start_time": types.Schema(type=types.Type.STRING),
        "end_time": types.Schema(type=types.Type.STRING),
        "rain": types.Schema(type=types.Type.BOOLEAN),
    },
)

TOOL_DECLARATIONS = [
    types.FunctionDeclaration(
        name="set_constraints",
        description="Lock the family's constraints extracted from the request. Must be called once, first.",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "adults": types.Schema(type=types.Type.INTEGER),
                "grandparents": types.Schema(type=types.Type.INTEGER),
                "children": types.Schema(type=types.Type.INTEGER),
                "budget": types.Schema(type=types.Type.INTEGER),
                "date": types.Schema(type=types.Type.STRING, description="Date YYYY-MM-DD or weekday like 'Wednesday'"),
                "home_area": types.Schema(type=types.Type.STRING, description="Default 'Gulbahar'"),
                "rain": types.Schema(type=types.Type.BOOLEAN, description="True if raining"),
                "start_time": types.Schema(type=types.Type.STRING, description="Only set if user explicitly stated a start time"),
                "end_time": types.Schema(type=types.Type.STRING, description="HH:MM to be home by. Only set if the user stated it"),
                "needs": types.Schema(
                    type=types.Type.ARRAY,
                    items=types.Schema(type=types.Type.STRING),
                    description="Special needs such as child_friendly, low_walking",
                ),
                "reason": types.Schema(type=types.Type.STRING, description="Short reason for calling this tool."),
            },
            required=["adults", "grandparents", "children", "budget", "date"],
        ),
    ),
    types.FunctionDeclaration(
        name="search_venues",
        description="Search Peshawar venues by filters.",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "filters": types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "category": types.Schema(type=types.Type.STRING),
                        "area": types.Schema(type=types.Type.STRING),
                        "indoor": types.Schema(type=types.Type.BOOLEAN),
                        "rain": types.Schema(type=types.Type.BOOLEAN),
                        "max_walk_metres": types.Schema(type=types.Type.INTEGER),
                        "has_grandparent": types.Schema(type=types.Type.BOOLEAN),
                        "child_friendly": types.Schema(type=types.Type.BOOLEAN),
                        "has_seating": types.Schema(type=types.Type.BOOLEAN),
                        "open_at": types.Schema(type=types.Type.STRING),
                        "open_until": types.Schema(type=types.Type.STRING),
                    },
                ),
                "reason": types.Schema(type=types.Type.STRING, description="Short reason for calling this tool."),
            },
        ),
    ),
    types.FunctionDeclaration(
        name="check_offers",
        description="Check valid and rejected offers for a venue at a given date, time, and gross spend.",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "venue_id": types.Schema(type=types.Type.STRING),
                "date": types.Schema(type=types.Type.STRING, description="Date YYYY-MM-DD or weekday like 'Wednesday'"),
                "time": types.Schema(type=types.Type.STRING, description="HH:MM"),
                "spend": types.Schema(type=types.Type.NUMBER, description="Gross spend in Rs"),
                "reason": types.Schema(type=types.Type.STRING, description="Short reason for calling this tool."),
            },
            required=["venue_id", "date", "time", "spend"],
        ),
    ),
    types.FunctionDeclaration(
        name="get_travel",
        description="Get travel minutes and taxi cost between two areas, or a full matrix for a list of areas in one call.",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "from_area": types.Schema(type=types.Type.STRING),
                "to_area": types.Schema(type=types.Type.STRING),
                "areas": types.Schema(
                    type=types.Type.ARRAY,
                    items=types.Schema(type=types.Type.STRING),
                    description="List of areas to get all pairwise travel times and taxi costs in one call.",
                ),
                "reason": types.Schema(type=types.Type.STRING, description="Short reason for calling this tool."),
            },
        ),
    ),
    types.FunctionDeclaration(
        name="validate_plan",
        description="Validate a list of stops against locked constraints. Returns schedule, cost breakdown, totals, warnings, and violations.",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "stops": types.Schema(
                    type=types.Type.ARRAY,
                    items=types.Schema(type=types.Type.STRING),
                    description="Ordered list of venue IDs.",
                ),
                "constraints": CONSTRAINTS_SCHEMA,
                "start_time": types.Schema(type=types.Type.STRING, description="Optional start time if not stated by user"),
                "reason": types.Schema(type=types.Type.STRING, description="Short reason for calling this tool."),
            },
            required=["stops"],
        ),
    ),
]


def _get_travel_multi(args: dict[str, Any]) -> dict[str, Any]:
    areas = args.get("areas")
    if areas:
        matrix: dict[str, dict[str, dict[str, Any]]] = {}
        for a1 in areas:
            matrix[a1] = {}
            for a2 in areas:
                matrix[a1][a2] = tools.get_travel(a1, a2)
        return {"areas": list(areas), "matrix": matrix}
    return tools.get_travel(
        from_area=args["from_area"],
        to_area=args["to_area"],
    )


def _extract_budget_from_request(request_text: str) -> int | None:
    matches = re.findall(r"(?:rs\.?|pkr)\s*([\d,]+)", request_text, flags=re.IGNORECASE)
    if not matches:
        return None
    return int(matches[-1].replace(",", ""))


def _user_stated_start_time(request_text: str) -> bool:
    return bool(
        re.search(r"\b\d{1,2}:\d{2}\b|\b\d{1,2}\s*(?:am|pm)\b", request_text, flags=re.IGNORECASE)
    )


def _short_result(tool_name: str, result: dict[str, Any]) -> str:
    if "error" in result:
        return f"Error: {result['error']}"
    if tool_name == "set_constraints":
        if result.get("status") == "already_locked":
            return "Ignored (constraints already locked)"
        c = result.get("constraints", {})
        return f"Locked budget Rs {c.get('budget')}, date {c.get('date')}, home {c.get('home_area')}"
    if tool_name == "search_venues":
        return f"Found {result.get('count', 0)} venues"
    if tool_name == "check_offers":
        valid_n = len(result.get("valid_offers", []))
        rej_n = len(result.get("rejected_offers", []))
        best = result.get("best_offer")
        best_txt = f", best discount Rs {best['discount']}" if best else ""
        return f"{valid_n} valid, {rej_n} rejected{best_txt}"
    if tool_name == "get_travel":
        if "matrix" in result:
            return f"Matrix for {len(result.get('areas', []))} areas"
        return f"{result.get('minutes')} min, Rs {result.get('taxi_cost')}"
    if tool_name == "validate_plan":
        total = result.get("totals", {}).get("total_cost", "?")
        if result.get("valid"):
            return f"Valid plan, total Rs {total}"
        viols = result.get("violations", [])
        return f"Invalid ({len(viols)} violation(s)): {viols[0] if viols else ''}"
    return "OK"


def _extract_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return json.loads(cleaned)


def _plan_metrics(validated: dict[str, Any]) -> dict[str, Any]:
    totals = validated["totals"]
    schedule = validated["schedule"]
    home_ret = validated.get("home_return") or {}
    total_walking = sum(int(s.get("walk_metres", 0)) for s in schedule)
    travel_minutes = sum(int(s.get("travel_minutes", 0)) for s in schedule) + int(home_ret.get("minutes", 0))
    return {
        "total_cost": totals["total_cost"],
        "remaining_budget": totals["remaining_budget"],
        "finish_time": home_ret.get("arrival_time", schedule[-1]["departure_time"] if schedule else ""),
        "total_walking": total_walking,
        "travel_minutes": travel_minutes,
        "total_discount": totals["total_discount"],
    }


def _create_vertex_client() -> tuple[genai.Client | None, str | None]:
    project = os.environ.get("GOOGLE_CLOUD_PROJECT")
    if not project:
        return None, "GOOGLE_CLOUD_PROJECT environment variable is not set."
    location = os.environ.get("GOOGLE_CLOUD_LOCATION", DEFAULT_LOCATION)
    try:
        client = genai.Client(vertexai=True, project=project, location=location)
    except Exception as exc:
        return None, f"Failed to initialize Vertex AI client or credentials: {exc}"
    return client, None


def plan_day(
    request_text: str,
    *,
    client: Any = None,
    model: str | None = None,
    max_rounds: int = MAX_ROUNDS,
    fixed: dict[str, Any] | None = None,
    defaults: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run the Gemini tool-calling loop to produce and validate two day plans.

    fixed: constraints chosen in the form; Gemini cannot change them.
    defaults: constraints kept from an earlier plan unless the request changes them.
    """
    if not request_text or not request_text.strip():
        return {"status": "error", "error": "Request text cannot be empty.", "steps": []}

    if client is None:
        client, err = _create_vertex_client()
        if err:
            return {"status": "error", "error": err, "steps": []}

    model_name = model or os.environ.get("GEMINI_MODEL", DEFAULT_MODEL)
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        tools=[types.Tool(function_declarations=TOOL_DECLARATIONS)],
        thinking_config=types.ThinkingConfig(thinking_level="LOW"),
    )

    contents: list[Any] = [
        types.Content(role="user", parts=[types.Part.from_text(text=request_text)])
    ]
    steps: list[dict[str, Any]] = []
    stored_constraints: dict[str, Any] | None = None
    expected_budget = _extract_budget_from_request(request_text)
    user_has_start_time = _user_stated_start_time(request_text)
    if fixed:
        expected_budget = None
        user_has_start_time = user_has_start_time or "start_time" in fixed
    validate_cache: dict[str, dict[str, Any]] = {}
    last_error = f"Agent reached the {max_rounds}-round limit without completing two valid plans."

    def _effective_constraints(plan_spec: dict[str, Any] | None = None) -> dict[str, Any]:
        base = dict(stored_constraints or {})
        if not user_has_start_time and plan_spec:
            candidate_st = plan_spec.get("start_time") or (plan_spec.get("constraints") or {}).get("start_time")
            if candidate_st:
                base["start_time"] = candidate_st
        if not base.get("start_time"):
            base["start_time"] = "09:30"
        return base

    for _round_idx in range(max_rounds):
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=contents,
                config=config,
            )
        except Exception as exc:
            return {
                "status": "error",
                "error": f"Gemini request failed: {exc}",
                "steps": steps,
            }

        candidates = getattr(response, "candidates", None) or []
        if not candidates or not getattr(candidates[0], "content", None):
            return {
                "status": "error",
                "error": "Gemini returned an empty response.",
                "steps": steps,
            }

        model_content = candidates[0].content
        contents.append(model_content)

        function_calls = getattr(response, "function_calls", None)
        if not function_calls:
            parts = getattr(model_content, "parts", None) or []
            function_calls = [
                p.function_call for p in parts if getattr(p, "function_call", None) is not None
            ]

        if function_calls:
            response_parts: list[types.Part] = []
            for fc in function_calls:
                tool_name = fc.name
                raw_args = dict(fc.args or {})
                reason = str(raw_args.pop("reason", f"Run {tool_name}"))
                fc_id = getattr(fc, "id", None)

                if tool_name == "set_constraints":
                    if stored_constraints is not None:
                        tool_result: dict[str, Any] = {
                            "status": "already_locked",
                            "constraints": stored_constraints,
                            "note": "Constraints are already locked and cannot be changed.",
                        }
                    else:
                        budget_val = int(raw_args.get("budget", 8000))
                        if expected_budget is not None and budget_val != expected_budget:
                            tool_result = {
                                "error": (
                                    f"Budget mismatch: request states Rs {expected_budget}, "
                                    f"but set_constraints received Rs {budget_val}."
                                )
                            }
                        else:
                            stored_constraints = {
                                "adults": int(raw_args.get("adults", 2)),
                                "grandparents": int(raw_args.get("grandparents", 0)),
                                "children": int(raw_args.get("children", 0)),
                                "budget": budget_val,
                                "date": str(raw_args.get("date", "Wednesday")),
                                "home_area": str(raw_args.get("home_area") or "Gulbahar"),
                                "rain": bool(raw_args.get("rain", False)),
                            }
                            if user_has_start_time and raw_args.get("start_time"):
                                stored_constraints["start_time"] = str(raw_args["start_time"])
                            if re.fullmatch(r"\d{1,2}:\d{2}", str(raw_args.get("end_time") or "")):
                                stored_constraints["end_time"] = str(raw_args["end_time"])
                            for key, value in (defaults or {}).items():
                                stored_constraints.setdefault(key, value)
                            stored_constraints.update(fixed or {})
                            tool_result = {"status": "locked", "constraints": stored_constraints}
                elif tool_name == "search_venues":
                    try:
                        tool_result = tools.search_venues(raw_args.get("filters"))
                    except Exception as exc:
                        tool_result = {"error": f"Tool execution error: {exc}"}
                elif tool_name == "check_offers":
                    try:
                        tool_result = tools.check_offers(
                            venue_id=raw_args["venue_id"],
                            date=raw_args["date"],
                            time=raw_args["time"],
                            spend=raw_args["spend"],
                        )
                    except Exception as exc:
                        tool_result = {"error": f"Tool execution error: {exc}"}
                elif tool_name == "get_travel":
                    try:
                        tool_result = _get_travel_multi(raw_args)
                    except Exception as exc:
                        tool_result = {"error": f"Tool execution error: {exc}"}
                elif tool_name == "validate_plan":
                    if stored_constraints is None:
                        tool_result = {"error": "Call set_constraints first before validate_plan."}
                    else:
                        eff = _effective_constraints(raw_args)
                        cache_key = json.dumps(
                            {"stops": raw_args.get("stops", []), "constraints": eff},
                            sort_keys=True,
                        )
                        if cache_key in validate_cache:
                            tool_result = validate_cache[cache_key]
                        else:
                            try:
                                tool_result = tools.validate_plan(
                                    stops=raw_args["stops"],
                                    constraints=eff,
                                )
                                validate_cache[cache_key] = tool_result
                            except Exception as exc:
                                tool_result = {"error": f"Tool execution error: {exc}"}
                else:
                    tool_result = {"error": f"Unknown tool: {tool_name}"}

                steps.append(
                    {
                        "tool": tool_name,
                        "input": raw_args,
                        "short_result": _short_result(tool_name, tool_result),
                        "reason": reason,
                    }
                )
                # Stop early when no plan can fit, instead of letting Gemini try every round.
                if tool_result.get("status") == "locked" and stored_constraints.get("start_time"):
                    try:
                        pair = tools.cheapest_pair(stored_constraints)
                        problem = tools.why_not_possible(stored_constraints, pair)
                    except (KeyError, ValueError):
                        pair = problem = None  # unusual date or area: let the agent handle it
                    if problem:
                        steps.append(
                            {
                                "tool": "validate_plan",
                                "input": {"constraints": stored_constraints},
                                "short_result": problem,
                                "reason": "Check that a plan can fit the budget and time",
                            }
                        )
                        return {"status": "not_possible", "error": problem, "steps": steps}
                    if pair and stored_constraints["budget"] < TIGHT_BUDGET_FACTOR * pair["lowest_budget"]:
                        tool_result["tight_budget"] = {
                            "note": (
                                "Money is tight. These two stop orders fit the budget and times. "
                                "Validate them first, and change a stop only if the new plan stays valid."
                            ),
                            "plans": pair["plans"],
                        }
                response_parts.append(
                    types.Part.from_function_response(
                        name=tool_name,
                        response=tool_result,
                        id=fc_id,
                    )
                )

            contents.append(types.Content(role="user", parts=response_parts))
            continue

        # No function calls: validate final JSON and retry in loop on any problem
        raw_text = getattr(response, "text", None)
        if not raw_text:
            text_parts = [
                getattr(p, "text", "")
                for p in (getattr(model_content, "parts", None) or [])
                if getattr(p, "text", None)
            ]
            raw_text = "\n".join(text_parts)

        def _retry_with_feedback(msg: str) -> None:
            nonlocal last_error
            last_error = msg
            contents.append(types.Content(role="user", parts=[types.Part.from_text(text=msg)]))

        if stored_constraints is None:
            _retry_with_feedback("You must call set_constraints first before returning final plans.")
            continue

        try:
            payload = _extract_json(raw_text)
        except Exception as exc:
            _retry_with_feedback(f"Could not parse JSON output: {exc}. Return ONLY valid JSON.")
            continue

        plan_a_spec = payload.get("plan_a") or {}
        plan_b_spec = payload.get("plan_b") or {}
        stops_a = plan_a_spec.get("stops") or []
        stops_b = plan_b_spec.get("stops") or []

        set_a = set(stops_a)
        set_b = set(stops_b)
        if len(set_a - set_b) < 2 or len(set_b - set_a) < 2:
            _retry_with_feedback(
                "Plan A and Plan B are too similar: they must differ by at least two venues (not just reordered). "
                "Update one plan, validate it, and return valid JSON."
            )
            continue

        constraints_a = _effective_constraints(plan_a_spec)
        constraints_b = _effective_constraints(plan_b_spec)

        validated_a = tools.validate_plan(stops_a, constraints_a)
        validated_b = tools.validate_plan(stops_b, constraints_b)

        steps.append(
            {
                "tool": "validate_plan",
                "input": {"stops": stops_a, "constraints": constraints_a},
                "short_result": _short_result("validate_plan", validated_a),
                "reason": "Server-side final validation of Plan A",
            }
        )
        steps.append(
            {
                "tool": "validate_plan",
                "input": {"stops": stops_b, "constraints": constraints_b},
                "short_result": _short_result("validate_plan", validated_b),
                "reason": "Server-side final validation of Plan B",
            }
        )

        if not validated_a["valid"] or not validated_b["valid"]:
            parts_msg: list[str] = []
            for label, val in (("Plan A", validated_a), ("Plan B", validated_b)):
                if not val["valid"]:
                    totals = val.get("totals", {})
                    over = totals.get("total_cost", 0) - totals.get("budget", 0)
                    extra = f" (over budget by Rs {over})" if over > 0 else ""
                    parts_msg.append(f"{label}{extra}: {'; '.join(val['violations'])}")
            _retry_with_feedback(
                "Final server validation failed. "
                + " | ".join(parts_msg)
                + ". Fix the invalid plan(s), re-validate, and return valid JSON."
            )
            continue

        validated_a["label"] = plan_a_spec.get("label", "Plan A")
        validated_b["label"] = plan_b_spec.get("label", "Plan B")

        chosen = str(payload.get("chosen_plan", "A")).upper()
        if chosen not in ("A", "B"):
            chosen = "A"

        return {
            "status": "awaiting_approval",
            "model": model_name,
            "constraints": stored_constraints,
            "steps": steps,
            "plan_a": validated_a,
            "plan_b": validated_b,
            "comparison": {
                "plan_a": _plan_metrics(validated_a),
                "plan_b": _plan_metrics(validated_b),
            },
            "chosen_plan": chosen,
            "choice_reason": str(payload.get("choice_reason", "")),
            "rejected_summary": payload.get("rejected_summary", []),
            "offers_redeemed": False,
            "mock_data": True,
        }

    return {
        "status": "error",
        "error": (
            "The agent could not find two plans that fit. "
            "Try a higher budget, a longer day or a simpler request."
        ),
        "last_problem": last_error,
        "steps": steps,
    }


REPLAN_SYSTEM_INSTRUCTION = """You are Family Day Agent replanning the rest of a group's day in Peshawar after a disruption.
In labels, reasons and summaries, say "group" or "everyone", never "family", unless it is part of a venue or offer name. Say "older adults", never "grandparents".
Locked stops and money already spent are FIXED by the server and will be prepended automatically.
You MUST use the provided tools (search_venues, check_offers, get_travel, validate_plan).
When calling validate_plan, pass ONLY the NEW/REMAINING venue IDs for the rest of the day in "stops" — the server automatically prepends the locked stops and enforces rain, early closures, budget, and available_from.

Rules:
1. Keep any remaining stops from kept_stops that still work, and replace broken_stops.
2. Call search_venues / check_offers / get_travel in one round, then propose TWO different valid options (plan_a and plan_b) for the rest of the day and call validate_plan on both.
3. If no valid plan exists (e.g. budget or time is impossible), return JSON with "no_valid_plan": true and "what_must_be_cut": "..." explaining clearly what must be cut.
4. Do NOT include rupee costs or clock times in choice_reason.

JSON format when valid options exist:
{
  "no_valid_plan": false,
  "plan_a": {"label": "Option A title", "new_stops": ["<venue_id_1>"]},
  "plan_b": {"label": "Option B title", "new_stops": ["<venue_id_2>"]},
  "chosen_plan": "A",
  "choice_reason": "Qualitative explanation of the change.",
  "rejected_summary": [{"item": "Name", "reason": "Why rejected"}]
}
"""


def _diff_plans(old_plan: dict[str, Any], new_plan: dict[str, Any]) -> dict[str, Any]:
    old_stops = old_plan.get("schedule", [])
    new_stops = new_plan.get("schedule", [])
    old_ids = [s["venue_id"] for s in old_stops]
    new_ids = [s["venue_id"] for s in new_stops]
    old_set, new_set = set(old_ids), set(new_ids)

    kept = [{"venue_id": s["venue_id"], "venue_name": s["venue_name"]} for s in new_stops if s["venue_id"] in old_set]
    removed = [{"venue_id": s["venue_id"], "venue_name": s["venue_name"]} for s in old_stops if s["venue_id"] not in new_set]
    added = [{"venue_id": s["venue_id"], "venue_name": s["venue_name"]} for s in new_stops if s["venue_id"] not in old_set]

    old_ret = old_plan.get("home_return") or {}
    new_ret = new_plan.get("home_return") or {}
    return {
        "kept": kept,
        "removed": removed,
        "added": added,
        "old_total_cost": old_plan["totals"]["total_cost"],
        "new_total_cost": new_plan["totals"]["total_cost"],
        "remaining_budget": new_plan["totals"]["remaining_budget"],
        "old_finish_time": old_ret.get("arrival_time", ""),
        "new_finish_time": new_ret.get("arrival_time", ""),
    }


def replan_day(
    approved_plan: dict[str, Any],
    current_time: str,
    event: dict[str, Any],
    *,
    client: Any = None,
    model: str | None = None,
    max_rounds: int = MAX_ROUNDS,
) -> dict[str, Any]:
    """Lock finished/in-progress stops via replan_context and ask Gemini for two valid afternoon options."""
    orig_stops = [
        {
            "venue_id": s["venue_id"],
            "offer_id": (s.get("offer_used") or {}).get("id") if isinstance(s.get("offer_used"), dict) else None,
        }
        for s in approved_plan.get("schedule", [])
    ]
    orig_validated = tools.validate_plan(orig_stops, approved_plan.get("constraints", {}))
    if not orig_validated["valid"]:
        return {
            "status": "error",
            "error": f"Original plan failed server validation: {'; '.join(orig_validated['violations'])}",
            "steps": [],
        }

    ctx = tools.replan_context(orig_validated, current_time, event)

    if client is None:
        client, err = _create_vertex_client()
        if err:
            return {"status": "error", "error": err, "steps": []}

    model_name = model or os.environ.get("GEMINI_MODEL", DEFAULT_MODEL)
    replan_tools = [d for d in TOOL_DECLARATIONS if d.name != "set_constraints"]
    config = types.GenerateContentConfig(
        system_instruction=REPLAN_SYSTEM_INSTRUCTION,
        tools=[types.Tool(function_declarations=replan_tools)],
        thinking_config=types.ThinkingConfig(thinking_level="LOW"),
    )

    prompt = (
        f"Current time: {current_time}\n"
        f"Event: {json.dumps(event)}\n"
        f"Locked stops (cannot change): {json.dumps([{'venue_id': s['venue_id'], 'venue_name': s['venue_name'], 'departure_time': s['departure_time']} for s in ctx['locked_stops']])}\n"
        f"Current area: {ctx['current_area']}, available from: {ctx['available_from']}\n"
        f"Spent so far: Rs {ctx['spent_so_far']}, Remaining budget: Rs {ctx['remaining_budget']} (out of Rs {ctx['budget']})\n"
        f"Kept later stops that still work: {json.dumps([{'venue_id': s['venue_id'], 'venue_name': s['venue_name']} for s in ctx['kept_stops']])}\n"
        f"Broken later stops: {json.dumps([{'venue_id': s['venue_id'], 'venue_name': s['venue_name'], 'reasons': s['broken_reasons']} for s in ctx['broken_stops']])}\n"
        f"Updated constraints: {json.dumps(ctx['updated_constraints'])}\n"
        "Propose two valid options (plan_a and plan_b) for the rest of the day, keeping any kept_stops that still fit."
    )

    contents: list[Any] = [types.Content(role="user", parts=[types.Part.from_text(text=prompt)])]
    steps: list[dict[str, Any]] = [
        {
            "tool": "replan_context",
            "input": {"current_time": current_time, "event": event},
            "short_result": (
                f"{len(ctx['locked_stops'])} locked, {len(ctx['broken_stops'])} broken, "
                f"remaining Rs {ctx['remaining_budget']}"
            ),
            "reason": "Lock finished/in-progress stops and check which later stops are broken",
        }
    ]
    last_error = f"Replan did not finish within {max_rounds} rounds."

    for _ in range(max_rounds):
        try:
            response = client.models.generate_content(model=model_name, contents=contents, config=config)
        except Exception as exc:
            return {"status": "error", "error": f"Gemini request failed: {exc}", "steps": steps}

        candidates = getattr(response, "candidates", None) or []
        if not candidates or not getattr(candidates[0], "content", None):
            return {"status": "error", "error": "Gemini returned an empty response.", "steps": steps}

        model_content = candidates[0].content
        contents.append(model_content)

        function_calls = getattr(response, "function_calls", None)
        if not function_calls:
            parts = getattr(model_content, "parts", None) or []
            function_calls = [p.function_call for p in parts if getattr(p, "function_call", None) is not None]

        if function_calls:
            response_parts: list[types.Part] = []
            for fc in function_calls:
                tool_name = fc.name
                raw_args = dict(fc.args or {})
                reason = str(raw_args.pop("reason", f"Run {tool_name}"))
                fc_id = getattr(fc, "id", None)

                if tool_name == "search_venues":
                    tool_result = tools.search_venues(raw_args.get("filters"))
                elif tool_name == "check_offers":
                    tool_result = tools.check_offers(
                        venue_id=raw_args["venue_id"],
                        date=raw_args["date"],
                        time=raw_args["time"],
                        spend=raw_args["spend"],
                    )
                elif tool_name == "get_travel":
                    tool_result = _get_travel_multi(raw_args)
                elif tool_name == "validate_plan":
                    new_stops = raw_args.get("stops", [])
                    tool_result = tools.validate_plan(
                        ctx["locked_stops"] + list(new_stops),
                        ctx["updated_constraints"],
                    )
                else:
                    tool_result = {"error": f"Unknown tool: {tool_name}"}

                steps.append(
                    {
                        "tool": tool_name,
                        "input": raw_args,
                        "short_result": _short_result(tool_name, tool_result),
                        "reason": reason,
                    }
                )
                response_parts.append(
                    types.Part.from_function_response(name=tool_name, response=tool_result, id=fc_id)
                )
            contents.append(types.Content(role="user", parts=response_parts))
            continue

        raw_text = getattr(response, "text", None) or "\n".join(
            getattr(p, "text", "") for p in (getattr(model_content, "parts", None) or []) if getattr(p, "text", None)
        )
        try:
            payload = _extract_json(raw_text)
        except Exception as exc:
            last_error = f"Could not parse JSON: {exc}"
            contents.append(types.Content(role="user", parts=[types.Part.from_text(text=last_error)]))
            continue

        if payload.get("no_valid_plan"):
            return {
                "status": "no_valid_plan",
                "what_must_be_cut": str(payload.get("what_must_be_cut", "No valid plan fits remaining budget and hours.")),
                "replan_context": ctx,
                "original_plan": orig_validated,
                "replan_event": {"current_time": current_time, **event},
                "steps": steps,
                "mock_data": True,
            }

        spec_a = payload.get("plan_a") or {}
        spec_b = payload.get("plan_b") or {}
        new_a = spec_a.get("new_stops") if "new_stops" in spec_a else spec_a.get("stops", [])
        new_b = spec_b.get("new_stops") if "new_stops" in spec_b else spec_b.get("stops", [])

        if new_a == new_b:
            last_error = "Option A and Option B must propose different stops for the rest of the day."
            contents.append(types.Content(role="user", parts=[types.Part.from_text(text=last_error)]))
            continue

        val_a = tools.validate_plan(ctx["locked_stops"] + list(new_a or []), ctx["updated_constraints"])
        val_b = tools.validate_plan(ctx["locked_stops"] + list(new_b or []), ctx["updated_constraints"])

        steps.append(
            {
                "tool": "validate_plan",
                "input": {"new_stops": new_a},
                "short_result": _short_result("validate_plan", val_a),
                "reason": "Server-side final validation of Replan Option A",
            }
        )
        steps.append(
            {
                "tool": "validate_plan",
                "input": {"new_stops": new_b},
                "short_result": _short_result("validate_plan", val_b),
                "reason": "Server-side final validation of Replan Option B",
            }
        )

        if not val_a["valid"] or not val_b["valid"]:
            last_error = (
                f"Replan validation failed. Option A: {val_a['violations']}; Option B: {val_b['violations']}"
            )
            contents.append(
                types.Content(
                    role="user",
                    parts=[types.Part.from_text(text=last_error + " Fix the stops or return no_valid_plan=true with what_must_be_cut.")],
                )
            )
            continue

        val_a["label"] = spec_a.get("label", "Replan Option A")
        val_b["label"] = spec_b.get("label", "Replan Option B")
        chosen = str(payload.get("chosen_plan", "A")).upper()
        if chosen not in ("A", "B"):
            chosen = "A"

        return {
            "status": "awaiting_approval",
            "is_replan": True,
            "model": model_name,
            "constraints": val_a["constraints"],
            "steps": steps,
            "plan_a": val_a,
            "plan_b": val_b,
            "comparison": {"plan_a": _plan_metrics(val_a), "plan_b": _plan_metrics(val_b)},
            "diff": {
                "plan_a": _diff_plans(orig_validated, val_a),
                "plan_b": _diff_plans(orig_validated, val_b),
            },
            "chosen_plan": chosen,
            "choice_reason": str(payload.get("choice_reason", "")),
            "rejected_summary": payload.get("rejected_summary", []),
            "replan_context": ctx,
            "original_plan": orig_validated,
            "replan_event": {"current_time": current_time, **event},
            "offers_redeemed": False,
            "mock_data": True,
        }

    return {
        "status": "error",
        "error": f"Replan did not finish within {max_rounds} rounds. Last problem: {last_error}",
        "steps": steps,
    }
