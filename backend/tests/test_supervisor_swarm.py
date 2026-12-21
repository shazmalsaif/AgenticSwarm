from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.agent.healing_agent import build_swarm_graph


class _StubSequencePlanner:
    """Stub ReAct planner that emits one task per turn from a goal list, then finishes."""

    def __init__(self, goals: list[dict[str, Any]]) -> None:
        self.goals = goals
        self.calls = 0

    def decide_next_turn(self, *, memory, turn_number: int, **kwargs):
        from backend.app.agent.planner_agent import ChecklistItem, SupervisorTurnDecision, TestStepPlan

        idx = self.calls
        self.calls += 1
        if idx < len(self.goals):
            g = self.goals[idx]
            gid = g["goal_id"]
            title = g["title"]
            steps = g.get("steps") or [
                TestStepPlan(
                    step_number=1,
                    action="click",
                    role="button",
                    target_hint=f"Trigger-{gid}",
                    description=f"Run {title}",
                )
            ]
            return (
                SupervisorTurnDecision(
                    thought=f"Execute {gid}: {title}",
                    decision="act",
                    active_task_id=gid,
                    checklist_updates=[ChecklistItem(id=gid, title=title, status="in_progress")],
                    actions=steps,
                ),
                "stub-model",
            )
        return (
            SupervisorTurnDecision(
                thought="All queued test goals complete",
                decision="finish",
                active_task_id=self.goals[-1]["goal_id"] if self.goals else "T1",
                checklist_updates=[
                    ChecklistItem(id=g["goal_id"], title=g["title"], status="done", result_note="Completed")
                    for g in self.goals
                ],
                completion_summary="All goals completed.",
            ),
            "stub-model",
        )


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

    planner = _StubSequencePlanner(goals)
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

    assert planner.calls == 3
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
        planner_agent=_StubSequencePlanner(goals),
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
        planner_agent=_StubSequencePlanner(goals),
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
        planner_agent=_StubSequencePlanner(goals),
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


def test_plan_guided_navigator_executes_steps_without_llm() -> None:
    from backend.app.agent.navigator_agent import NavigatorAgent, NavigationStepResult
    from backend.app.browser.trace_manager import TraceManager

    executed_actions: list[tuple[str, str | None, str | None]] = []

    class _FakeCollector:
        def build_failure_evidence(self, **kwargs):
            raise AssertionError("No failure expected on happy path")

    class _FakePage:
        url = "https://example.com"

    class _FakeSession:
        def __init__(self) -> None:
            self.page = _FakePage()
            self.trace_manager = TraceManager()
            self.collector = _FakeCollector()

        def ensure_no_blocking_overlay(self, goal_text: str = "") -> str | None:
            return None

        def observe(self, force_refresh: bool = False):
            return ({"url": "https://example.com", "dom_excerpt": "<button>About</button>"}, "compact dom", False)

        def execute_single_action(self, *, goal_id, goal_title, action, step_number, max_steps, goal_text, trace_id):
            executed_actions.append((action.action_type, action.role, action.name))
            return (
                NavigationStepResult(
                    step_number=step_number,
                    action=action,
                    status="passed",
                    duration_ms=10.0,
                    current_url="https://example.com",
                ),
                None,
            )

    nav = NavigatorAgent(provider="deterministic")
    assert not hasattr(nav, "_llm") and not hasattr(nav, "_chain")
    goal = {
        "goal_id": "G-NAV",
        "title": "Navigate Section",
        "objective": "Open section and assert heading",
        "steps": [
            {
                "step_number": 1,
                "action": "click",
                "locator_strategy": "role",
                "role": "link",
                "target_hint": "About",
                "description": "Click About link",
            },
            {
                "step_number": 2,
                "action": "assert_visible",
                "locator_strategy": "role",
                "role": "heading",
                "target_hint": "About Me",
                "description": "Verify About Me heading is visible",
            },
        ],
    }
    res = nav.execute_goal(
        target_url="https://example.com",
        goal=goal,
        browser_session=_FakeSession(),  # type: ignore[arg-type]
    )
    assert res.overall_status == "passed"
    assert executed_actions == [
        ("click", "link", "About"),
        ("assert_visible", "heading", "About Me"),
    ]


def test_google_model_filter_blocks_image_and_retired_models() -> None:
    from backend.app.services.llm_service import _is_supported_google_chat_model

    for bad in (
        "gemini-nano-banana-3",
        "gemini-3-pro-image",
        "gemini-3.1-flash-lite-image",
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash-lite",
        "gemini-1.5-pro",
        "gemini-embedding-001",
        "gemini-2.5-flash-tts",
        "gemini-2.5-flash-native-audio",
    ):
        assert not _is_supported_google_chat_model(bad), f"Expected blocked model: {bad}"

    for good in (
        "gemini-helium",
        "gemini-4-hydrogen",
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "gemini-2.5-flash",
    ):
        assert _is_supported_google_chat_model(good), f"Expected allowed model: {good}"


def test_supervisor_turn_decision_requires_actions_when_acting() -> None:
    from backend.app.agent.planner_agent import SupervisorTurnDecision
    from backend.app.services.llm_service import _coerce_structured_payload

    try:
        _coerce_structured_payload(
            SupervisorTurnDecision,
            {"thought": "Acting without steps", "decision": "act", "actions": []},
        )
        raise AssertionError("Expected ValueError for act without actions")
    except ValueError:
        pass

    finish_payload = _coerce_structured_payload(
        SupervisorTurnDecision,
        {
            "thought": "Done checking site",
            "decision": "finish",
            "checklist_updates": [{"id": "T1", "title": "Smoke", "status": "done"}],
            "actions": [],
            "completion_summary": "Finished cleanly",
        },
    )
    validated = SupervisorTurnDecision.model_validate(finish_payload)
    assert validated.decision == "finish"
    assert validated.actions == []
    assert validated.checklist_updates[0].status == "done"


def test_bedrock_provider_parsing_and_catalog() -> None:
    import os
    from pathlib import Path
    from backend.app.services import llm_service as ls

    assert ls.parse_provider_and_model(model_name="bedrock:global.amazon.nova-2-lite-v1:0") == (
        "bedrock",
        "global.amazon.nova-2-lite-v1:0",
    )
    assert ls.parse_provider_and_model("bedrock", "global.amazon.nova-2-lite-v1:0") == (
        "bedrock",
        "global.amazon.nova-2-lite-v1:0",
    )
    assert ls.parse_provider_and_model(model_name="global.amazon.nova-2-lite-v1:0") == (
        "bedrock",
        "global.amazon.nova-2-lite-v1:0",
    )

    orig_env_path = ls._ENV_PATH
    saved_env = {k: os.environ.get(k) for k in ("AWS_BEARER_TOKEN_BEDROCK", "BEDROCK_API_KEY", "LLM_PROVIDER", "LLM_MODEL", "BEDROCK_MODEL")}
    try:
        ls._ENV_PATH = Path("__nonexistent_test_env__")
        os.environ["AWS_BEARER_TOKEN_BEDROCK"] = "test-bedrock-token"
        os.environ.pop("LLM_PROVIDER", None)
        os.environ.pop("LLM_MODEL", None)
        os.environ.pop("BEDROCK_MODEL", None)
        catalog = ls.list_available_models()
        assert catalog["default_provider"] == "bedrock"
        assert catalog["default_model"] == "global.amazon.nova-2-lite-v1:0"
        assert catalog["configured_providers"]["bedrock"] is True
    finally:
        ls._ENV_PATH = orig_env_path
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_bedrock_converse_strips_reasoning_and_parses_steps() -> None:
    import json
    from unittest.mock import patch
    from langchain_core.messages import HumanMessage, SystemMessage
    from backend.app.agent.planner_agent import SupervisorTurnDecision
    from backend.app.services.llm_service import _BedrockConverseChatModel

    captured: dict = {}

    class _FakeResp:
        status_code = 200
        text = ""

        def json(self):
            return {
                "output": {
                    "message": {
                        "role": "assistant",
                        "content": [
                            {"reasoningContent": {"reasoningText": {"text": "internal thought"}}},
                            {
                                "text": json.dumps(
                                    {
                                        "thought": "Open primary CTA",
                                        "decision": "act",
                                        "active_task_id": "T1",
                                        "checklist_updates": [
                                            {"id": "T1", "title": "Inspect CTA", "status": "in_progress"}
                                        ],
                                        "actions": [
                                            {
                                                "step_number": 1,
                                                "action": "click",
                                                "locator_strategy": "role",
                                                "role": "button",
                                                "target_hint": "Open Menu",
                                                "description": "Click Open Menu",
                                                "expected_outcome": "Menu expands",
                                            }
                                        ],
                                    }
                                )
                            },
                        ],
                    }
                }
            }

    def _fake_post(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        return _FakeResp()

    model = _BedrockConverseChatModel(
        model_name="global.amazon.nova-2-lite-v1:0",
        api_key="test-token",
        region="ap-south-1",
    )
    chain = model.with_structured_output(SupervisorTurnDecision)
    with patch("httpx.post", side_effect=_fake_post):
        out = chain.invoke([SystemMessage(content="You are a QA planner."), HumanMessage(content="Plan https://site.test")])

    assert captured["url"] == "https://bedrock-runtime.ap-south-1.amazonaws.com/model/global.amazon.nova-2-lite-v1%3A0/converse"
    assert captured["headers"]["Authorization"] == "Bearer test-token"
    assert captured["json"]["system"] == [{"text": "You are a QA planner."}]
    assert [m["role"] for m in captured["json"]["messages"]] == ["user"]
    assert len(out.checklist_updates) == 1 and len(out.actions) == 1
    assert out.actions[0].target_hint == "Open Menu"


def test_bedrock_converse_merges_consecutive_roles() -> None:
    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
    from backend.app.services.llm_service import _BedrockConverseChatModel

    sys_blocks, msgs = _BedrockConverseChatModel._convert_messages(
        [
            SystemMessage(content="Rule 1"),
            SystemMessage(content="Rule 2"),
            HumanMessage(content="First user"),
            HumanMessage(content="Second user"),
            AIMessage(content="Reply"),
            HumanMessage(content="Follow up"),
        ]
    )
    assert sys_blocks == [{"text": "Rule 1\n\nRule 2"}]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert len(msgs[0]["content"]) == 2


def test_schema_hint_has_no_domain_anchoring() -> None:
    from backend.app.agent.planner_agent import SupervisorTurnDecision
    from backend.app.services.llm_service import _build_compact_schema_hint, _coerce_structured_payload

    turn_hint = _build_compact_schema_hint(SupervisorTurnDecision)
    assert "Navigate all primary sections" not in turn_hint
    assert "Click the About navigation link" not in turn_hint
    assert "https://example.com" not in turn_hint
    assert "checklist_updates" in turn_hint
    assert "actions" in turn_hint

    coerced = _coerce_structured_payload(
        SupervisorTurnDecision,
        {
            "turn": {
                "thought": "Open dialog to inspect controls",
                "decision": "act",
                "active_task_id": "T1",
                "checklist_updates": [{"id": "T1", "title": "Inspect dialog", "status": "in_progress"}],
                "actions": [{"action": "click", "role": "button", "target_hint": "Open"}],
            }
        },
    )
    validated = SupervisorTurnDecision.model_validate(coerced)
    assert validated.decision == "act"
    assert len(validated.actions) == 1
    assert validated.checklist_updates[0].id == "T1"


def test_react_supervisor_memory_and_dynamic_checklist() -> None:
    from backend.app.agent.planner_agent import ChecklistItem, PlannerMemory, SupervisorTurnDecision, TestStepPlan

    class _StubReactPlanner:
        force_react = True

        def __init__(self) -> None:
            self.turns: list[dict[str, Any]] = []

        def decide_next_turn(self, *, memory: PlannerMemory, turn_number: int, **kwargs):
            self.turns.append({"turn": turn_number, "checklist_len": len(memory.checklist), "log_len": len(memory.action_log)})
            if turn_number == 1:
                return (
                    SupervisorTurnDecision(
                        thought="Create initial checklist and probe modal button",
                        decision="act",
                        active_task_id="T1",
                        checklist_updates=[
                            ChecklistItem(id="T1", title="Open details modal", status="in_progress"),
                            ChecklistItem(id="T2", title="Verify footer link", status="pending"),
                        ],
                        actions=[TestStepPlan(step_number=1, action="click", role="button", target_hint="Details", description="Click Details")],
                    ),
                    "test-model",
                )
            if turn_number == 2:
                return (
                    SupervisorTurnDecision(
                        thought="Modal opened; dynamically add T3 and test close",
                        decision="act",
                        active_task_id="T3",
                        checklist_updates=[
                            ChecklistItem(id="T1", title="Open details modal", status="done", result_note="Modal opened"),
                            ChecklistItem(id="T3", title="Close modal", status="in_progress"),
                        ],
                        actions=[TestStepPlan(step_number=1, action="press", input_value="Escape", description="Press Escape")],
                    ),
                    "test-model",
                )
            return (
                SupervisorTurnDecision(
                    thought="All checklist items complete",
                    decision="finish",
                    active_task_id="T3",
                    checklist_updates=[
                        ChecklistItem(id="T2", title="Verify footer link", status="done", result_note="Checked"),
                        ChecklistItem(id="T3", title="Close modal", status="done", result_note="Closed"),
                    ],
                    completion_summary="All dynamic tasks verified.",
                ),
                "test-model",
            )

    def _nav_handler(state, calls):
        gid = state["current_goal"]["goal_id"]
        return (
            {
                "scenario_id": gid,
                "overall_status": "passed",
                "steps": [{"action": {"description": "ok"}, "status": "passed", "dom_changed": True}],
                "failures": [],
            },
            [],
        )

    rp = _StubReactPlanner()
    nav = _StubNavigator(_nav_handler)
    graph = build_swarm_graph(
        planner_agent=rp,
        persona_agent=_StubPersona([{"persona_id": "P1", "name": "Explorer", "target_scenarios": []}]),
        navigator_agent=nav,
        triage_agent=_StubTriage("CONSOLE_EXCEPTION", False),
        healing_agent=_StubHealing(),
    )
    out = graph.invoke({"target_url": "https://site.test", "max_turns": 6}, config={"recursion_limit": 80})
    assert len(rp.turns) == 3
    assert rp.turns[0]["checklist_len"] == 0
    assert rp.turns[1]["checklist_len"] == 2
    assert rp.turns[2]["checklist_len"] == 3
    assert len(nav.calls) == 2
    assert out["supervisor_phase"] == "done"
    assert [c["status"] for c in out["planner_memory"]["checklist"]] == ["done", "done", "done"]
    assert len(out["test_plan"]["goals"]) == 3


def test_react_supervisor_dedup_blocks_loop() -> None:
    from backend.app.agent.planner_agent import ChecklistItem, SupervisorTurnDecision, TestStepPlan

    class _LoopingReactPlanner:
        force_react = True

        def decide_next_turn(self, *, turn_number: int, **kwargs):
            return (
                SupervisorTurnDecision(
                    thought="Keep clicking the exact same button",
                    decision="act",
                    active_task_id="T1",
                    checklist_updates=[ChecklistItem(id="T1", title="Click Same", status="in_progress")],
                    actions=[TestStepPlan(step_number=1, action="click", role="button", target_hint="SameBtn", description="Click SameBtn")],
                ),
                "test-model",
            )

    def _nav_handler(state, calls):
        return (
            {
                "scenario_id": state["current_goal"]["goal_id"],
                "overall_status": "passed",
                "steps": [{"action": {"description": "Click SameBtn"}, "status": "passed", "dom_changed": False}],
                "failures": [],
            },
            [],
        )

    nav = _StubNavigator(_nav_handler)
    graph = build_swarm_graph(
        planner_agent=_LoopingReactPlanner(),
        persona_agent=_StubPersona([{"persona_id": "P1", "name": "Explorer", "target_scenarios": []}]),
        navigator_agent=nav,
        triage_agent=_StubTriage("CONSOLE_EXCEPTION", False),
        healing_agent=_StubHealing(),
    )
    out = graph.invoke({"target_url": "https://site.test", "max_turns": 6}, config={"recursion_limit": 80})
    assert len(nav.calls) == 1
    assert out["supervisor_phase"] == "done"
    assert any("Skipped duplicate" in line for line in out["planner_memory"]["action_log"])


def test_step_delta_flags_runtime_pageerror_and_5xx() -> None:
    from backend.app.browser.evidence_collector import EvidenceCollector

    ec = EvidenceCollector()
    ec.ingest_simulated_telemetry(console_errors=["old warning"], network_failures=["HTTP 404 GET /favicon.ico"])
    cursor = ec.mark_step_cursor()
    ec.page_errors.append("TypeError: Cannot read properties of undefined")
    ec.ingest_simulated_telemetry(network_failures=["HTTP 500 POST /api/contact"])
    delta = ec.get_step_delta(cursor)
    assert delta["console_errors"] == []
    assert delta["page_errors"] == ["TypeError: Cannot read properties of undefined"]
    assert delta["server_errors"] == ["HTTP 500 POST /api/contact"]
    assert delta["client_errors"] == []


if __name__ == "__main__":
    test_closed_loop_healing_and_persona_assignment()
    test_real_bug_skips_healing_and_retry()
    test_retry_cap_prevents_infinite_loop()
    test_presupplied_raw_failures_still_triaged_and_healed()
    test_plan_guided_navigator_executes_steps_without_llm()
    test_google_model_filter_blocks_image_and_retired_models()
    test_supervisor_turn_decision_requires_actions_when_acting()
    test_bedrock_provider_parsing_and_catalog()
    test_bedrock_converse_strips_reasoning_and_parses_steps()
    test_bedrock_converse_merges_consecutive_roles()
    test_schema_hint_has_no_domain_anchoring()
    test_react_supervisor_memory_and_dynamic_checklist()
    test_react_supervisor_dedup_blocks_loop()
    test_step_delta_flags_runtime_pageerror_and_5xx()
    print("OK: 14/14 supervisor swarm tests passed")
