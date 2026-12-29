"""FastAPI server for Family Day Agent (stateless; browser holds plan state)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

import agent
import tools

BASE_DIR = Path(__file__).parent
INDEX_HTML = BASE_DIR / "static" / "index.html"

app = FastAPI(title="Family Day Agent", version="1.0.0")


TIME_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d$"


class PlanDetails(BaseModel):
    """Values chosen in the form. The server enforces them."""

    adults: int = Field(..., ge=0, le=20)
    grandparents: int = Field(0, ge=0, le=20)
    children: int = Field(0, ge=0, le=20)
    budget: int = Field(..., ge=0, le=10_000_000)
    start_time: str = Field(..., pattern=TIME_PATTERN)
    end_time: str = Field(..., pattern=TIME_PATTERN)


class PlanRequest(BaseModel):
    request: str = Field(..., min_length=1)
    details: PlanDetails | None = None


class ApproveRequest(BaseModel):
    plan: dict[str, Any]
    chosen_plan: str = "A"
    original_plan: dict[str, Any] | None = None
    replan_event: dict[str, Any] | None = None
    new_stops: list[Any] | None = None


class ChangeRequest(BaseModel):
    request: str = Field(..., min_length=1)
    note: str = Field(..., min_length=1)
    state: dict[str, Any]


class ReplanRequest(BaseModel):
    approved_plan: dict[str, Any]
    current_time: str = Field(..., min_length=4)
    rain: bool = False
    early_close_venue_id: str | None = None
    early_close_time: str | None = None


def _revalidate_browser_plan(plan: dict[str, Any]) -> dict[str, Any]:
    """Revalidate a non-replanned plan from scratch. Rejects any browser-supplied locked stops."""
    schedule = plan.get("schedule")
    constraints = plan.get("constraints")
    if not isinstance(schedule, list) or not schedule or not isinstance(constraints, dict):
        raise HTTPException(status_code=400, detail="Invalid or incomplete plan state.")

    if any(bool(s.get("locked")) for s in schedule if isinstance(s, dict)):
        raise HTTPException(
            status_code=400,
            detail="Locked stops cannot be trusted directly from the browser; send original_plan and replan_event.",
        )

    stops = [
        {
            "venue_id": s.get("venue_id", ""),
            "offer_id": (s.get("offer_used") or {}).get("id") if isinstance(s.get("offer_used"), dict) else None,
        }
        for s in schedule
    ]

    revalidated = tools.validate_plan(stops, constraints)
    if not revalidated["valid"]:
        raise HTTPException(
            status_code=400,
            detail=f"Plan failed server validation: {'; '.join(revalidated['violations'])}",
        )

    _assert_plan_matches(plan, revalidated)
    revalidated["label"] = plan.get("label", "Approved Plan")
    return revalidated


def _assert_plan_matches(sent_plan: dict[str, Any], server_plan: dict[str, Any]) -> None:
    sent_totals = sent_plan.get("totals") or {}
    if sent_totals.get("total_cost") != server_plan["totals"]["total_cost"]:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Plan total cost mismatch (sent Rs {sent_totals.get('total_cost')}, "
                f"server calculated Rs {server_plan['totals']['total_cost']})."
            ),
        )

    schedule = sent_plan.get("schedule") or []
    if len(schedule) != len(server_plan["schedule"]):
        raise HTTPException(status_code=400, detail="Plan stop count mismatch.")

    for sent_stop, srv_stop in zip(schedule, server_plan["schedule"]):
        if (
            sent_stop.get("venue_id") != srv_stop["venue_id"]
            or sent_stop.get("net_cost") != srv_stop["net_cost"]
            or sent_stop.get("arrival_time") != srv_stop["arrival_time"]
        ):
            raise HTTPException(
                status_code=400,
                detail="Plan stop details do not match server validation.",
            )


def _raise_if_failed(result: dict[str, Any], fallback: str) -> None:
    """422 when no plan can fit the request, 502 when the agent itself failed."""
    status = result.get("status")
    if status in ("error", "not_possible"):
        raise HTTPException(
            status_code=422 if status == "not_possible" else 502,
            detail={"message": result.get("error", fallback), "steps": result.get("steps", [])},
        )


@app.get("/")
def index() -> FileResponse:
    return FileResponse(INDEX_HTML)


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "mock_data": True}


@app.post("/api/plan")
def create_plan(body: PlanRequest) -> dict[str, Any]:
    if body.details is None:
        result = agent.plan_day(body.request)
    else:
        d = body.details
        if d.adults + d.grandparents < 1:
            raise HTTPException(status_code=400, detail="At least one adult is needed.")
        if d.end_time <= d.start_time:
            raise HTTPException(status_code=400, detail="The finish time must be after the start time.")
        result = agent.plan_day(body.request, fixed=d.model_dump())
    _raise_if_failed(result, "Planning failed.")
    return result


@app.post("/api/approve")
def approve_plan(body: ApproveRequest) -> dict[str, Any]:
    if body.original_plan is not None and body.replan_event is not None:
        orig_revalidated = _revalidate_browser_plan(body.original_plan)
        event = {
            "rain": bool(body.replan_event.get("rain", False)),
            **(
                {"early_close": body.replan_event["early_close"]}
                if body.replan_event.get("early_close")
                else {}
            ),
        }
        ctx = tools.replan_context(
            orig_revalidated,
            str(body.replan_event.get("current_time", "12:00")),
            event,
        )
        if body.new_stops is not None:
            new_stops = list(body.new_stops)
        else:
            locked_count = len(ctx["locked_stops"])
            new_stops = [
                {
                    "venue_id": s.get("venue_id", ""),
                    "offer_id": (s.get("offer_used") or {}).get("id")
                    if isinstance(s.get("offer_used"), dict)
                    else None,
                }
                for s in (body.plan.get("schedule") or [])[locked_count:]
            ]
        revalidated = tools.validate_plan(ctx["locked_stops"] + new_stops, ctx["updated_constraints"])
        if not revalidated["valid"]:
            raise HTTPException(
                status_code=400,
                detail=f"Replanned day failed server validation: {'; '.join(revalidated['violations'])}",
            )
        _assert_plan_matches(body.plan, revalidated)
        revalidated["label"] = body.plan.get("label", "Approved Replan")
    else:
        revalidated = _revalidate_browser_plan(body.plan)

    redeemed_offers = [
        {
            "venue_id": s["venue_id"],
            "venue_name": s["venue_name"],
            "offer_id": s["offer_used"]["id"],
            "title": s["offer_used"]["title"],
            "discount": s["offer_used"]["discount"],
        }
        for s in revalidated["schedule"]
        if isinstance(s.get("offer_used"), dict)
    ]
    return {
        "status": "approved",
        "offers_redeemed": True,
        "redeemed_offers": redeemed_offers,
        "chosen_plan": body.chosen_plan,
        "approved_plan": revalidated,
        "mock_data": True,
    }


@app.post("/api/change")
def request_changes(body: ChangeRequest) -> dict[str, Any]:
    state = body.state
    chosen = str(state.get("chosen_plan", "A")).upper()
    plan_key = "plan_b" if chosen == "B" else "plan_a"
    current_plan = state.get(plan_key)
    if not isinstance(current_plan, dict):
        raise HTTPException(status_code=400, detail="Missing current plan in browser state.")

    revalidated = _revalidate_browser_plan(current_plan)
    prev_stops = ", ".join(f"{s['venue_name']} ({s['venue_id']})" for s in revalidated["schedule"])
    combined_prompt = (
        f"Original request: {body.request}\n"
        f"Previous chosen plan stops: {prev_stops}\n"
        f"User requested changes (override the original budget, date, or people count if specified here): {body.note}\n"
        "Generate two updated valid plans (Plan A and Plan B) that respect the updated constraints and this change request."
    )
    kept_times = {k: revalidated["constraints"][k] for k in ("start_time", "end_time") if k in revalidated["constraints"]}
    result = agent.plan_day(combined_prompt, defaults=kept_times)
    _raise_if_failed(result, "Replanning failed.")
    return result


@app.post("/api/replan")
def replan_day_endpoint(body: ReplanRequest) -> dict[str, Any]:
    event: dict[str, Any] = {"rain": body.rain}
    if body.early_close_venue_id and body.early_close_time:
        event["early_close"] = {
            "venue_id": body.early_close_venue_id,
            "close": body.early_close_time,
        }
    result = agent.replan_day(body.approved_plan, body.current_time, event)
    if result.get("status") == "error":
        raise HTTPException(
            status_code=502,
            detail={"message": result.get("error", "Replanning failed."), "steps": result.get("steps", [])},
        )
    return result


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", "8080"))
    uvicorn.run("main:app", host="0.0.0.0", port=port)
