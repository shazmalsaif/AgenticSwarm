from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.agent.healing_agent import build_swarm_graph


class _StubPlanner:
    def __init__(self, goals: list[dict[str, Any]]) -> None:
        self.goals = goals
        self.calls = 0

    def run_node(self, state: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        return {
            "test_plan": {"goals": self.goals, "scenarios": self.goals, "generated_by": "stub"},
            "current_agent": "planner",
        }


class _StubPersona:
    def __init__(self, personas: list[dict[str, Any]]) -> None:
        self.personas = personas
        self.calls = 0

    def run_node(self, state: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        return {
            "personas": {"personas": self.personas, "generated_by": "stub"},
            "current_agent": "persona",
        }


class _StubNavigator:
    def __init__(self, handler) -> None:
        self.handler = handler
        self.calls: list[dict[str, Any]] = []

    def run_node(self, state: dict[str, Any]) -> dict[str, Any]:
        goal = state["current_goal"]
        self.calls.append(
            {
                "goal_id": goal["goal_id"],
                "persona": (state.get("assigned_persona") or {}).get("name"),
                "hint": state.get("healed_locator_hint"),
            }
        )
        res_dict, goal_failures = self.handler(state, self.calls)
        existing = list(state.get("navigation_results") or [])
        for idx, entry in enumerate(existing):
            if entry.get("scenario_id") == res_dict["scenario_id"]:
                existing[idx] = res_dict
                break
        else:
            existing.append(res_dict)
        return {
            "navigation_results": existing,
            "last_goal_result": res_dict,
            "last_goal_failures": goal_failures,
            "current_agent": "navigator",
        }


class _StubTriage:
    def __init__(self, category: str, needs_healing: bool) -> None:
        self.category = category
        self.needs_healing = needs_healing
        self.calls = 0

    def run_node(self, state: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        pending = list(state.get("pending_failures") or state.get("raw_failures") or [])
        diags = [
            {
                "failure_id": f["failure_id"],
                "category": self.category,
                "needs_healing": self.needs_healing,
                "recommended_next_agent": "healing_agent" if self.needs_healing else "human_review",
            }
            for f in pending
        ]
        candidates = pending if self.needs_healing else []
        prior = (state.get("triage_report") or {}).get("diagnoses") or []
        merged = {d["failure_id"]: d for d in [*prior, *diags]}
        return {
            "triage_report": {
                "total_failures": len(merged),
                "healing_candidates": sum(1 for d in merged.values() if d.get("needs_healing")),
                "diagnoses": list(merged.values()),
            },
            "last_triage_diagnoses": diags,
            "healing_candidates": candidates,
            "needs_healing": bool(candidates),
            "pending_failures": [],
            "current_agent": "triage",
        }


class _StubHealing:
    def __init__(self, locator: str = "getByRole('button', { name: 'Checkout' })") -> None:
        self.locator = locator
        self.calls = 0

    def run_node(self, state: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        cands = list(state.get("healing_candidates") or [])
        sugs = [
            {"failure_id": c["failure_id"], "primary_healed_locator": self.locator}
            for c in cands
        ]
        prior = (state.get("healing_report") or {}).get("suggestions") or []
        merged = {s["failure_id"]: s for s in [*prior, *sugs]}
        return {
            "healing_report": {"total_healed": len(merged), "suggestions": list(merged.values())},
            "last_healing_suggestions": sugs,
            "healing_candidates": [],
            "current_agent": "healing",
        }


def test_closed_loop_healing_and_persona_assignment() -> None:
    goals = [
        {"goal_id": "G1", "title": "Checkout"},
        {"goal_id": "G2", "title": "Search"},
    ]
    personas = [
        {"persona_id": "P1", "name": "Buyer", "target_scenarios": ["G1"]},
        {"persona_id": "P2", "name": "Searcher", "target_scenarios": ["G2"]},
    ]

    def nav_handler(state, calls):
        gid = state["current_goal"]["goal_id"]
        hint = state.get("healed_locator_hint")
        if gid == "G1" and not hint:
            return (
                {"scenario_id": gid, "overall_status": "failed", "failures": [{"failure_id": "F1", "failed_selector": "#old-checkout"}]},
                [{"failure_id": "F1", "failed_selector": "#old-checkout"}],
            )
        return (
            {"scenario_id": gid, "overall_status": "passed", "failures": []},
            [],
        )

    planner = _StubPlanner(goals)
    persona = _StubPersona(personas)
    navigator = _StubNavigator(nav_handler)
    triage = _StubTriage("SELECTOR_DRIFT", True)
    healing = _StubHealing()
    graph = build_swarm_graph(
        planner_agent=planner,
        persona_agent=persona,
        navigator_agent=navigator,
        triage_agent=triage,
        healing_agent=healing,
    )
    out = graph.invoke({"target_url": "https://example.com", "max_heal_retries_per_goal": 1}, config={"recursion_limit": 80})

    assert planner.calls == 1
    assert persona.calls == 1
    assert triage.calls == 1
    assert healing.calls == 1
    assert len(navigator.calls) == 3
    assert navigator.calls[0] == {"goal_id": "G1", "persona": "Buyer", "hint": None}
    assert navigator.calls[1] == {"goal_id": "G1", "persona": "Buyer", "hint": "getByRole('button', { name: 'Checkout' })"}
    assert navigator.calls[2] == {"goal_id": "G2", "persona": "Searcher", "hint": None}
    assert [r["overall_status"] for r in out["navigation_results"]] == ["passed", "passed"]
    assert out["healing_report"]["total_healed"] == 1
    assert "supervisor:verified_heal:G1" in out["supervisor_history"]


def test_real_bug_skips_healing_and_retry() -> None:
    goals = [{"goal_id": "G1", "title": "Crash"}]
    personas = [{"persona_id": "P1", "name": "Buyer", "target_scenarios": ["G1"]}]

    def nav_handler(state, calls):
        return (
            {"scenario_id": "G1", "overall_status": "failed", "failures": [{"failure_id": "F-JS"}]},
            [{"failure_id": "F-JS"}],
        )

    navigator = _StubNavigator(nav_handler)
    triage = _StubTriage("CONSOLE_EXCEPTION", False)
    healing = _StubHealing()
    graph = build_swarm_graph(
        planner_agent=_StubPlanner(goals),
        persona_agent=_StubPersona(personas),
        navigator_agent=navigator,
        triage_agent=triage,
        healing_agent=healing,
    )
    out = graph.invoke({"target_url": "https://example.com"}, config={"recursion_limit": 80})

    assert len(navigator.calls) == 1
    assert triage.calls == 1
    assert healing.calls == 0
    assert out["raw_failures"] == [{"failure_id": "F-JS"}]
    assert out["navigation_results"][0]["overall_status"] == "failed"


def test_retry_cap_prevents_infinite_loop() -> None:
    goals = [{"goal_id": "G1", "title": "Stubborn Selector"}]
    personas = [{"persona_id": "P1", "name": "Buyer", "target_scenarios": ["G1"]}]

    def nav_handler(state, calls):
        return (
            {"scenario_id": "G1", "overall_status": "failed", "failures": [{"failure_id": "F-1", "failed_selector": "#broken"}]},
            [{"failure_id": "F-1", "failed_selector": "#broken"}],
        )

    navigator = _StubNavigator(nav_handler)
    triage = _StubTriage("SELECTOR_DRIFT", True)
    healing = _StubHealing()
    graph = build_swarm_graph(
        planner_agent=_StubPlanner(goals),
        persona_agent=_StubPersona(personas),
        navigator_agent=navigator,
        triage_agent=triage,
        healing_agent=healing,
    )
    out = graph.invoke({"target_url": "https://example.com", "max_heal_retries_per_goal": 1}, config={"recursion_limit": 80})

    assert len(navigator.calls) == 2
    assert triage.calls == 1
    assert healing.calls == 1
    assert out["supervisor_phase"] == "done"


def test_presupplied_raw_failures_still_triaged_and_healed() -> None:
    goals = [{"goal_id": "G1", "title": "Smoke"}]
    personas = [{"persona_id": "P1", "name": "Buyer", "target_scenarios": ["G1"]}]

    def nav_handler(state, calls):
        return ({"scenario_id": "G1", "overall_status": "passed", "failures": []}, [])

    triage = _StubTriage("SELECTOR_DRIFT", True)
    healing = _StubHealing()
    graph = build_swarm_graph(
        planner_agent=_StubPlanner(goals),
        persona_agent=_StubPersona(personas),
        navigator_agent=_StubNavigator(nav_handler),
        triage_agent=triage,
        healing_agent=healing,
    )
    out = graph.invoke(
        {
            "target_url": "https://example.com",
            "raw_failures": [{"failure_id": "PRE-1", "failed_selector": "#legacy"}],
        },
        config={"recursion_limit": 80},
    )

    assert triage.calls == 1
    assert healing.calls == 1
    assert out["healing_report"]["total_healed"] == 1
    assert out["triage_report"]["total_failures"] == 1


if __name__ == "__main__":
    test_closed_loop_healing_and_persona_assignment()
    test_real_bug_skips_healing_and_retry()
    test_retry_cap_prevents_infinite_loop()
    test_presupplied_raw_failures_still_triaged_and_healed()
    print("OK: 4/4 supervisor swarm tests passed")
