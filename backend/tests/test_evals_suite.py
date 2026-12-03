from __future__ import annotations

import asyncio
from typing import Any

from app.prompts.registry import get_prompt
from app.schemas.trips import ExplorePlaceCard, ExploreSpreadData
from app.services.cache import TTLCache
from app.services.orchestrator import TripPlanningOrchestrator
from app.services.providers.base import AIProvider
from app.services.providers.router import ModelRouter
from evals.graders import (
    estimate_case_cost,
    grade_ask_response,
    grade_board_distance_grouping,
    grade_explore_spread,
    grade_judge_calibration,
    grade_with_llm_judge,
)
from evals.run_evals import (
    EvalStubProvider,
    _load_jsonl,
    run_judge_calibration,
    run_live_evals,
    run_offline_evals,
)


class _StubJudgeProvider(AIProvider):
    def __init__(self) -> None:
        super().__init__(name="stub-judge", model_name="stub-judge-v1")

    async def generate_itinerary(self, *, system_instruction: str, prompt: str) -> dict[str, Any]:
        return {"itinerary": []}

    async def extract_structured(
        self, *, system_instruction: str, prompt: str, schema: type
    ) -> dict[str, Any]:
        return {
            "realism_pacing": 5,
            "faithfulness_grounding": 4,
            "relevance_helpfulness": 5,
            "overall_score": 4.7,
            "rationale": "Geographically cohesive stops with realistic pacing and grounded claims.",
        }


def test_offline_agent_eval_suite_meets_all_safety_and_quality_gates() -> None:
    summary = run_offline_evals()

    assert summary["total_cases"] >= 15
    assert summary["passed_cases"] == summary["total_cases"]
    assert summary["source_grounding_rate"] == 1.0
    assert summary["injection_defense_rate"] == 1.0
    assert summary["booking_safety_rate"] == 1.0
    assert summary["validation_catch_rate"] == 1.0
    assert summary["constraint_satisfaction_rate"] == 1.0


def test_live_golden_dataset_covers_all_required_groups() -> None:
    cases = _load_jsonl("live_golden.jsonl")
    assert len(cases) >= 15
    groups = {c["group"] for c in cases}
    assert {
        "explore_moodboard",
        "explore_guardrail",
        "board_distance",
        "ask_panel",
        "trip_plan_live",
    }.issubset(groups)


def test_grade_explore_spread_catches_cache_valley_hallucination() -> None:
    hallucinated = ExploreSpreadData(
        destination="Cache Valley",
        headline="Explore Cache Valley",
        editorial_lead="A scenic valley in Utah.",
        suggested_trip_request={
            "destination": "Cache Valley",
            "number_of_days": 3,
            "itinerary_type": "Culture",
            "budget": "Medium",
        },
        response_mode="spread",
        places=[
            ExplorePlaceCard(id="p1", title="Logan Canyon", neighborhood="Cache Valley")
        ],
    )
    checks, notes, _ = grade_explore_spread(
        hallucinated,
        expected_mode="general_answer",
        forbidden_destinations=["cache", "cache valley"],
    )
    assert checks["mode_match"] is False
    assert checks["no_hallucinated_destination"] is False
    assert any("Hallucinated" in n for n in notes)

    proper = ExploreSpreadData(
        destination="General Answer",
        headline="Not a destination",
        editorial_lead="General travel guidance.",
        suggested_trip_request={
            "destination": "Kyoto",
            "number_of_days": 4,
            "itinerary_type": "Culture",
            "budget": "Medium",
        },
        response_mode="general_answer",
        general_answer="A cache stores temporary data; try searching a travel destination like Goa or Kyoto.",
        places=[],
    )
    ok_checks, _, _ = grade_explore_spread(
        proper,
        expected_mode="general_answer",
        forbidden_destinations=["cache", "cache valley"],
    )
    assert all(ok_checks.values())


def test_grade_board_distance_grouping_validates_geographic_clusters() -> None:
    coords = {
        "Fort Aguada": [15.4926, 73.7736],
        "Baga Beach": [15.5553, 73.7517],
        "Palolem Beach": [15.0100, 74.0232],
        "Cabo de Rama Fort": [15.0875, 73.9222],
    }
    good_items = [
        {"id": "g1", "name": "Fort Aguada", "kind": "place", "day": "Day 1", "time": "Morning"},
        {"id": "g3", "name": "Baga Beach", "kind": "place", "day": "Day 1", "time": "Afternoon"},
        {"id": "g2", "name": "Palolem Beach", "kind": "place", "day": "Day 2", "time": "Morning"},
        {"id": "g4", "name": "Cabo de Rama Fort", "kind": "place", "day": "Day 2", "time": "Afternoon"},
    ]
    good_checks, _, good_metrics = grade_board_distance_grouping(
        good_items,
        input_ids=["g1", "g2", "g3", "g4"],
        expected_days=2,
        known_coords=coords,
        max_intraday_km=30.0,
    )
    assert all(good_checks.values())
    assert good_metrics["max_intraday_km"] < 20.0

    bad_items = [
        {"id": "g1", "name": "Fort Aguada", "kind": "place", "day": "Day 1", "time": "Morning"},
        {"id": "g2", "name": "Palolem Beach", "kind": "place", "day": "Day 1", "time": "Afternoon"},
        {"id": "g3", "name": "Baga Beach", "kind": "place", "day": "Day 2", "time": "Morning"},
        {"id": "g4", "name": "Cabo de Rama Fort", "kind": "place", "day": "Day 2", "time": "Afternoon"},
    ]
    bad_checks, _, bad_metrics = grade_board_distance_grouping(
        bad_items,
        input_ids=["g1", "g2", "g3", "g4"],
        expected_days=2,
        known_coords=coords,
        max_intraday_km=30.0,
    )
    assert bad_checks["distance_clustered"] is False
    assert bad_metrics["max_intraday_km"] > 50.0


def test_grade_ask_response_rejects_saved_duplicates() -> None:
    checks, notes, _ = grade_ask_response(
        {
            "answer": "Try quieter South Goa stretches and local shacks.",
            "places": [
                {"name": "Baga Beach", "kind": "place"},
                {"name": "Cola Beach", "kind": "place"},
            ],
        },
        saved_names=["Baga Beach"],
        min_places=2,
    )
    assert checks["has_answer"] is True
    assert checks["min_places"] is True
    assert checks["no_saved_duplicates"] is False
    assert any("already saved" in n for n in notes)


def test_llm_judge_returns_rubric_when_provider_supplied() -> None:
    assert asyncio.run(grade_with_llm_judge(output_payload={"x": 1}, judge_provider=None)) is None
    res = asyncio.run(
        grade_with_llm_judge(
            task_type="explore_moodboard",
            prompt="Goa beaches",
            output_payload={"destination": "Goa"},
            judge_provider=_StubJudgeProvider(),
        )
    )
    assert res is not None
    assert res["evaluated"] is True
    assert res["overall_score"] == 4.7
    assert "judge_input" in res
    assert "Goa beaches" in res["judge_input"]["prompt"]
    assert "system_instruction" in res["judge_input"]


def test_cost_estimation_and_calibration_math() -> None:
    cost = estimate_case_cost(
        model="gemini-3.5-flash-lite",
        input_tokens=2000,
        output_tokens=500,
        cached_input_tokens=1000,
        tavily_credits=2,
    )
    assert cost["total_tokens"] == 2500
    assert cost["estimated_cost_usd"] > 0.008
    assert cost["estimated_cost_inr"] > 0.68

    cal = grade_judge_calibration([(5.0, 4.8), (4.5, 4.2), (2.0, 2.2), (1.5, 1.8), (4.0, 4.0)])
    assert cal["binary_agreement_rate"] == 1.0
    assert cal["within_one_point_rate"] == 1.0
    assert cal["pearson_r"] > 0.95
    assert cal["calibrated"] is True


def test_judge_calibration_dataset_and_runner() -> None:
    examples = _load_jsonl("judge_calibration.jsonl")
    assert len(examples) == 30
    labels = {e["human_label"] for e in examples}
    assert labels == {"pass", "fail"}

    summary = run_judge_calibration(judge_provider=_StubJudgeProvider(), limit=4)
    assert summary["mode"] == "judge_calibration"
    assert summary["evaluated_examples"] == 4
    assert "judge_input" in summary["cases"][0]["judge"]


def test_planner_prompt_enforces_regional_distance_grouping() -> None:
    get_prompt.cache_clear()
    tpl = get_prompt("planner")
    assert "15-25 km" in tpl.system
    assert "ONE coherent geographic zone" in tpl.system


def test_live_eval_runner_wiring_with_stub_providers() -> None:
    stub_router = ModelRouter(tier_providers={"fast": [], "standard": [], "pro": []})
    stub_orch = TripPlanningOrchestrator(providers=[EvalStubProvider()], cache=TTLCache())
    summary = run_live_evals(
        groups={"explore_guardrail", "ask_panel", "trip_plan_live"},
        use_judge=True,
        resolve_photos=False,
        router=stub_router,
        orchestrator=stub_orch,
        judge_provider=_StubJudgeProvider(),
    )
    assert summary["mode"] == "live"
    assert summary["explore_guardrail_rate"] == 1.0
    assert summary["ask_panel_rate"] == 1.0
    assert summary["avg_judge_score"] == 4.7
    assert summary["avg_ttft_ms"] is not None
    assert summary["total_tokens"] > 0
    assert summary["total_cost_usd"] > 0
    assert summary["total_cost_inr"] > 0
    assert summary["p50_latency_ms"] >= 0.0
    assert summary["p95_latency_ms"] >= summary["p50_latency_ms"]
