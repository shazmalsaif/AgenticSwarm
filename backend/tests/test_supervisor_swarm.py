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

    def __init__(self, goals: list[dict[str, Any]], request_persona_brief: str | None = None) -> None:
        self.goals = goals
        self.request_persona_brief = request_persona_brief
        self._persona_requested = False
        self.calls = 0

    def decide_next_turn(self, *, memory, turn_number: int, **kwargs):
        from backend.app.agent.planner_agent import ChecklistItem, SupervisorTurnDecision, TestStepPlan

        self.calls += 1
        if self.request_persona_brief and not self._persona_requested:
            self._persona_requested = True
            return (
                SupervisorTurnDecision(
                    thought="Need persona data before testing form flow",
                    decision="request_persona",
                    active_task_id=self.goals[0]["goal_id"] if self.goals else "T1",
                    persona_brief=self.request_persona_brief,
                ),
                "stub-model",
            )
        idx = self.calls - (2 if self._persona_requested else 1)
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

    planner = _StubSequencePlanner(goals, request_persona_brief="Buyer persona for checkout")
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

    assert planner.calls == 4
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

    nav = NavigatorAgent()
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


def test_duplicate_name_nth_coverage_and_locator() -> None:
    from backend.app.agent.planner_agent import ChecklistItem, SupervisorTurnDecision, TestStepPlan
    from backend.app.browser.browser_tools import BrowserToolkit

    assert BrowserToolkit.element_coverage_key("button", "DETAILS") == "button:details"
    assert BrowserToolkit.element_coverage_key("button", "DETAILS", 0) == "button:details"
    assert BrowserToolkit.element_coverage_key("button", "DETAILS", 1) == "button:details#1"

    state = {
        "url": "https://site.test",
        "title": "Cards",
        "blocking_overlays": [],
        "headings": [],
        "visible_text": "",
        "interactive_elements": [
            {"role": "button", "name": "DETAILS", "nth": 0, "same_name_count": 2, "in_viewport": True},
            {"role": "button", "name": "DETAILS", "nth": 1, "same_name_count": 2, "in_viewport": False},
            {"role": "link", "name": "CONTACT", "nth": 0, "same_name_count": 1, "in_viewport": False},
        ],
    }
    tested = {BrowserToolkit.element_coverage_key("button", "DETAILS", 0)}
    rendered = BrowserToolkit.format_live_state_for_llm(state, tested_keys=tested)
    assert "Coverage: 1/3 visible interactive elements tested" in rendered
    assert "Untested Interactive Elements (2):" in rendered
    assert 'name="DETAILS" nth=1 (UNTESTED)' in rendered
    assert 'name="CONTACT" (UNTESTED)' in rendered
    assert "Already Tested (1): button:DETAILS#0" in rendered
    assert rendered.index("Untested Interactive Elements") < rendered.index("Already Tested")

    class _FakeLoc:
        def __init__(self, label: str, idx: int | None = None) -> None:
            self.label = label
            self.idx = idx

        def count(self) -> int:
            return 2

        def nth(self, i: int):
            return _FakeLoc(self.label, i)

    class _FakePage:
        def get_by_role(self, role: str, name: str | None = None, exact: bool = False):
            return _FakeLoc(f"{role}:{name}:{exact}")

    loc, disp = BrowserToolkit.build_playwright_locator(
        _FakePage(),
        strategy="role",
        role="button",
        name="DETAILS",
        nth=1,
    )
    assert loc.idx == 1
    assert disp == "getByRole('button', { name: \"DETAILS\" }).nth(1)"

    class _NthPlanner:
        def decide_next_turn(self, *, turn_number: int, **kwargs):
            if turn_number == 1:
                return (
                    SupervisorTurnDecision(
                        thought="Test first DETAILS card",
                        decision="act",
                        active_task_id="T1",
                        checklist_updates=[ChecklistItem(id="T1", title="Cards", status="in_progress")],
                        actions=[TestStepPlan(step_number=1, action="click", role="button", target_hint="DETAILS", nth=0, description="Click card 1")],
                    ),
                    "test-model",
                )
            if turn_number == 2:
                return (
                    SupervisorTurnDecision(
                        thought="Test second DETAILS card",
                        decision="act",
                        active_task_id="T1",
                        checklist_updates=[],
                        actions=[TestStepPlan(step_number=1, action="click", role="button", target_hint="DETAILS", nth=1, description="Click card 2")],
                    ),
                    "test-model",
                )
            return (
                SupervisorTurnDecision(
                    thought="Both cards tested",
                    decision="finish",
                    active_task_id="T1",
                    checklist_updates=[ChecklistItem(id="T1", title="Cards", status="done")],
                    completion_summary="Done",
                ),
                "test-model",
            )

    nav = _StubNavigator(
        lambda state, calls: (
            {
                "scenario_id": "T1",
                "overall_status": "passed",
                "steps": [{"action": {"description": "DETAILS"}, "status": "passed", "dom_changed": False}],
                "failures": [],
            },
            [],
        )
    )
    graph = build_swarm_graph(
        planner_agent=_NthPlanner(),
        persona_agent=_StubPersona([{"persona_id": "P1", "name": "Explorer", "target_scenarios": []}]),
        navigator_agent=nav,
        triage_agent=_StubTriage("CONSOLE_EXCEPTION", False),
        healing_agent=_StubHealing(),
    )
    out = graph.invoke({"target_url": "https://site.test", "max_turns": 6}, config={"recursion_limit": 80})
    assert len(nav.calls) == 2
    assert out["supervisor_phase"] == "done"


def test_navigator_appends_steps_on_same_task_id() -> None:
    from backend.app.agent.navigator_agent import NavigatorAgent, NavigationStepResult
    from backend.app.browser.trace_manager import TraceManager

    class _FakeCollector:
        def build_failure_evidence(self, **kwargs):
            raise AssertionError("Unexpected failure")

    class _FakePage:
        url = "https://site.test"

    class _FakeSession:
        def __init__(self) -> None:
            self.page = _FakePage()
            self.trace_manager = TraceManager()
            self.collector = _FakeCollector()

        def ensure_no_blocking_overlay(self, goal_text: str = "") -> str | None:
            return None

        def observe(self, force_refresh: bool = False):
            return ({"url": "https://site.test", "dom_excerpt": "<button>A</button>"}, "dom", False)

        def execute_single_action(self, *, goal_id, goal_title, action, step_number, max_steps, goal_text, trace_id):
            return (
                NavigationStepResult(
                    step_number=step_number,
                    action=action,
                    status="passed",
                    duration_ms=5.0,
                    current_url="https://site.test",
                ),
                None,
            )

    nav = NavigatorAgent()
    session = _FakeSession()
    turn1 = nav.run_node(
        {
            "target_url": "https://site.test",
            "browser_session": session,
            "current_goal": {
                "goal_id": "T9",
                "title": "Toggle Content",
                "steps": [{"step_number": 1, "action": "click", "role": "button", "target_hint": "READ MORE", "description": "Expand"}],
            },
            "navigation_results": [],
        }
    )
    turn2 = nav.run_node(
        {
            "target_url": "https://site.test",
            "browser_session": session,
            "current_goal": {
                "goal_id": "T9",
                "title": "Toggle Content",
                "steps": [{"step_number": 1, "action": "click", "role": "button", "target_hint": "SHOW LESS", "description": "Collapse"}],
            },
            "navigation_results": turn1["navigation_results"],
        }
    )
    assert len(turn2["navigation_results"]) == 1
    steps = turn2["navigation_results"][0]["steps"]
    assert [s["step_number"] for s in steps] == [1, 2]
    assert [s["action"]["name"] for s in steps] == ["READ MORE", "SHOW LESS"]


def test_supervisor_log_shows_planner_persona_instructing_navigator() -> None:
    from backend.app.agent.planner_agent import ChecklistItem, SupervisorTurnDecision, TestStepPlan
    from backend.app.api.test_runs import TestRunCreateRequest
    from backend.app.browser.trace_manager import get_stream_manager

    assert TestRunCreateRequest().max_turns == 60
    assert TestRunCreateRequest().max_duration_seconds == 600
    assert TestRunCreateRequest(max_turns=250, max_duration_seconds=1800).max_turns == 250

    stream_id = "test_supervisor_log_stream"
    stream_mgr = get_stream_manager()
    stream_mgr.init_stream(stream_id, target_url="https://site.test")

    class _LogPlanner:
        def decide_next_turn(self, *, turn_number: int, **kwargs):
            if turn_number == 1:
                return (
                    SupervisorTurnDecision(
                        thought="Need Power Reviewer persona",
                        decision="request_persona",
                        active_task_id="T1",
                        persona_brief="Power Reviewer for nav check",
                    ),
                    "test-model",
                )
            if turn_number == 2:
                return (
                    SupervisorTurnDecision(
                        thought="Verify top nav links together",
                        decision="act",
                        active_task_id="T1",
                        checklist_updates=[ChecklistItem(id="T1", title="Top Nav", status="in_progress")],
                        actions=[
                            TestStepPlan(step_number=1, action="click", role="link", target_hint="WORK", description="Open Work"),
                            TestStepPlan(step_number=2, action="click", role="button", target_hint="DETAILS", nth=1, description="Open card 2"),
                        ],
                    ),
                    "test-model",
                )
            return (
                SupervisorTurnDecision(
                    thought="Done",
                    decision="finish",
                    active_task_id="T1",
                    checklist_updates=[ChecklistItem(id="T1", title="Top Nav", status="done")],
                    completion_summary="All done",
                ),
                "test-model",
            )

    nav = _StubNavigator(
        lambda state, calls: (
            {
                "scenario_id": "T1",
                "overall_status": "passed",
                "steps": [{"action": {"description": "ok"}, "status": "passed", "dom_changed": True}],
                "failures": [],
            },
            [],
        )
    )
    graph = build_swarm_graph(
        planner_agent=_LogPlanner(),
        persona_agent=_StubPersona([{"persona_id": "P1", "name": "Power Reviewer", "target_scenarios": ["T1"]}]),
        navigator_agent=nav,
        triage_agent=_StubTriage("CONSOLE_EXCEPTION", False),
        healing_agent=_StubHealing(),
    )
    graph.invoke({"target_url": "https://site.test", "stream_id": stream_id}, config={"recursion_limit": 120})

    logs = (stream_mgr.get_state(stream_id) or {}).get("logs") or []
    sup_logs = [entry["message"] for entry in logs if entry.get("agent") == "Planner Supervisor"]
    assert any("(Persona: Power Reviewer) -> Navigator [T1: Top Nav]: Verify top nav links together | Plan (2):" in msg for msg in sup_logs)
    assert any("[nth=1]" in msg for msg in sup_logs)
    assert not any(
        entry.get("agent") == "Navigator Agent" and "executing assigned goal" in entry.get("message", "")
        for entry in logs
    )
    assert not any(
        entry.get("agent") == "Navigator Agent" and "Finished T1: PASSED." in entry.get("message", "")
        for entry in logs
    )


def test_disabled_and_loading_buttons_excluded_from_untested() -> None:
    from backend.app.browser.browser_tools import BrowserToolkit

    state = {
        "url": "https://site.test/#contact",
        "title": "Contact",
        "blocking_overlays": [],
        "headings": [],
        "visible_text": "",
        "interactive_elements": [
            {"role": "button", "name": "SENDING...", "nth": 0, "same_name_count": 1, "disabled": False},
            {"role": "button", "name": "Save", "nth": 0, "same_name_count": 1, "disabled": True},
            {"role": "link", "name": "PROJECTS", "nth": 0, "same_name_count": 1, "disabled": False},
        ],
    }
    rendered = BrowserToolkit.format_live_state_for_llm(state, tested_keys=set())
    assert "Coverage: 0/1 visible interactive elements tested" in rendered
    assert "Untested Interactive Elements (1):" in rendered
    assert 'name="PROJECTS"' in rendered
    untested_section = rendered.split("Disabled/Loading")[0]
    assert "SENDING..." not in untested_section
    assert '"Save"' not in untested_section
    assert "Disabled/Loading (do not click): button:SENDING..., button:Save" in rendered


def test_regex_healed_locator_parsing_and_triage_transient_guard() -> None:
    import re
    from backend.app.agent.navigator_agent import _parse_healed_locator_hint
    from backend.app.agent.triage_agent import TriageAgent
    from backend.app.browser.browser_tools import BrowserToolkit

    strat, role, name = _parse_healed_locator_hint("getByRole('button', { name: /submit contact form/i })")
    assert (strat, role, name) == ("role", "button", "/submit contact form/i")
    assert _parse_healed_locator_hint("getByText(/hello world/i)") == ("text", None, "/hello world/i")

    seen_args: dict[str, Any] = {}

    class _FakePage:
        def get_by_role(self, role: str, name=None, exact: bool = False):
            seen_args["role"] = role
            seen_args["name"] = name
            seen_args["exact"] = exact
            return object()

    BrowserToolkit.build_playwright_locator(_FakePage(), strategy=strat, role=role, name=name)
    assert seen_args["role"] == "button"
    assert isinstance(seen_args["name"], re.Pattern)
    assert seen_args["name"].search("Submit Contact Form")

    diag = TriageAgent._check_environment_root_cause(
        TriageAgent._coerce_evidence(
            {
                "failure_id": "T3-STEP-1",
                "target_url": "https://site.test/#contact",
                "failed_selector": "getByRole('button', { name: \"SENDING...\" })",
                "action_description": "Click SENDING... button",
                "error_message": "Locator.click: Timeout 9000ms exceeded.",
            }
        )
    )
    assert diag is not None
    assert diag.category == "ASSERTION_FAILURE"
    assert diag.needs_healing is False
    assert diag.recommended_next_agent == "human_review"


def test_md5_dom_sig_distinguishes_changes_on_same_long_url() -> None:
    from backend.app.agent.planner_agent import ChecklistItem, SupervisorTurnDecision, TestStepPlan

    long_url = "https://www.shazamalsaif.dev/#contact-section-very-long-url"
    hashes = [f"{long_url}||title||overlay-a||els1", f"{long_url}||title||overlay-b||els2"]
    call_idx = {"n": 0}

    class _FakeSession:
        def observe(self, force_refresh: bool = True):
            idx = min(call_idx["n"], len(hashes) - 1)
            return ({"url": long_url, "dom_hash": hashes[idx]}, "live dom", False)

        def get_coverage_summary(self):
            return {"total_discovered": 5, "total_tested": call_idx["n"], "untested_samples": []}

    class _SameActionPlanner:
        def decide_next_turn(self, *, turn_number: int, **kwargs):
            if turn_number <= 2:
                return (
                    SupervisorTurnDecision(
                        thought=f"Action on dom state {turn_number}",
                        decision="act",
                        active_task_id="T1",
                        checklist_updates=[ChecklistItem(id="T1", title="Dynamic", status="in_progress")],
                        actions=[TestStepPlan(step_number=1, action="click", role="button", target_hint="Toggle", description="Click Toggle")],
                    ),
                    "test-model",
                )
            return (
                SupervisorTurnDecision(
                    thought="Finished",
                    decision="finish",
                    active_task_id="T1",
                    checklist_updates=[ChecklistItem(id="T1", title="Dynamic", status="done")],
                    completion_summary="Done",
                ),
                "test-model",
            )

    def _nav(state, calls):
        call_idx["n"] += 1
        return (
            {
                "scenario_id": "T1",
                "overall_status": "passed",
                "steps": [{"action": {"description": "Toggle"}, "status": "passed", "dom_changed": True}],
                "failures": [],
            },
            [],
        )

    nav = _StubNavigator(_nav)
    graph = build_swarm_graph(
        planner_agent=_SameActionPlanner(),
        persona_agent=_StubPersona([]),
        navigator_agent=nav,
        triage_agent=_StubTriage("CONSOLE_EXCEPTION", False),
        healing_agent=_StubHealing(),
    )
    out = graph.invoke(
        {"target_url": long_url, "browser_session": _FakeSession(), "max_turns": 6},
        config={"recursion_limit": 80},
    )
    assert len(nav.calls) == 2
    assert out["supervisor_phase"] == "done"


def test_on_demand_persona_only_when_supervisor_requests() -> None:
    from backend.app.agent.persona_agent import PersonaAgent
    from backend.app.agent.planner_agent import ChecklistItem, SupervisorTurnDecision, TestStepPlan
    from backend.app.browser.trace_manager import get_stream_manager

    assert not hasattr(PersonaAgent, "_build_fallback_personas")
    pa = PersonaAgent(provider="deterministic")
    empty_suite = pa.generate_personas("https://portfolio.test", app_context="Portfolio contact form")
    assert empty_suite.personas == []
    assert empty_suite.generated_by == "none"

    class _NavOnlyPlanner:
        def decide_next_turn(self, *, turn_number: int, **kwargs):
            if turn_number == 1:
                return (
                    SupervisorTurnDecision(
                        thought="Click nav link without any persona",
                        decision="act",
                        active_task_id="T1",
                        checklist_updates=[ChecklistItem(id="T1", title="Nav", status="in_progress")],
                        actions=[TestStepPlan(step_number=1, action="click", role="link", target_hint="WORK", description="Open Work")],
                    ),
                    "test-model",
                )
            return (
                SupervisorTurnDecision(
                    thought="Done",
                    decision="finish",
                    active_task_id="T1",
                    checklist_updates=[ChecklistItem(id="T1", title="Nav", status="done")],
                    completion_summary="Done",
                ),
                "test-model",
            )

    stream_id = "test_no_persona_stream"
    stream_mgr = get_stream_manager()
    stream_mgr.init_stream(stream_id, target_url="https://portfolio.test")
    persona_stub = _StubPersona([{"persona_id": "P1", "name": "ShouldNotRun"}])
    nav = _StubNavigator(
        lambda state, calls: (
            {
                "scenario_id": "T1",
                "overall_status": "passed",
                "steps": [{"action": {"description": "Open Work"}, "status": "passed", "dom_changed": True}],
                "failures": [],
            },
            [],
        )
    )
    graph = build_swarm_graph(
        planner_agent=_NavOnlyPlanner(),
        persona_agent=persona_stub,
        navigator_agent=nav,
        triage_agent=_StubTriage("CONSOLE_EXCEPTION", False),
        healing_agent=_StubHealing(),
    )
    graph.invoke({"target_url": "https://portfolio.test", "stream_id": stream_id}, config={"recursion_limit": 80})
    assert persona_stub.calls == 0
    logs = (stream_mgr.get_state(stream_id) or {}).get("logs") or []
    assert not any("(Persona:" in entry.get("message", "") for entry in logs)

    captured_requests: list[str | None] = []

    class _CapturingPersona:
        def run_node(self, state: dict[str, Any]) -> dict[str, Any]:
            captured_requests.append(state.get("persona_request"))
            return {
                "personas": {"personas": [{"persona_id": "P-FORM", "name": "Visitor", "synthetic_data": {"name": "Sam"}}], "generated_by": "stub"},
                "persona_request": None,
                "current_agent": "persona",
            }

    class _FormPlanner:
        def decide_next_turn(self, *, turn_number: int, **kwargs):
            if turn_number == 1:
                return (
                    SupervisorTurnDecision(
                        thought="Contact form visible",
                        decision="request_persona",
                        active_task_id="T1",
                        persona_brief="Portfolio visitor filling YOUR NAME, YOUR EMAIL, MESSAGE",
                    ),
                    "test-model",
                )
            if turn_number == 2:
                return (
                    SupervisorTurnDecision(
                        thought="Fill contact form",
                        decision="act",
                        active_task_id="T1",
                        checklist_updates=[ChecklistItem(id="T1", title="Contact form", status="in_progress")],
                        actions=[TestStepPlan(step_number=1, action="fill", role="textbox", target_hint="YOUR NAME", input_value="Sam", description="Fill name")],
                    ),
                    "test-model",
                )
            return (
                SupervisorTurnDecision(
                    thought="Done",
                    decision="finish",
                    active_task_id="T1",
                    checklist_updates=[ChecklistItem(id="T1", title="Contact form", status="done")],
                    completion_summary="Done",
                ),
                "test-model",
            )

    graph2 = build_swarm_graph(
        planner_agent=_FormPlanner(),
        persona_agent=_CapturingPersona(),
        navigator_agent=nav,
        triage_agent=_StubTriage("CONSOLE_EXCEPTION", False),
        healing_agent=_StubHealing(),
    )
    graph2.invoke({"target_url": "https://portfolio.test"}, config={"recursion_limit": 80})
    assert captured_requests == ["Portfolio visitor filling YOUR NAME, YOUR EMAIL, MESSAGE"]


def test_label_fill_marks_textbox_coverage_tested() -> None:
    from backend.app.browser.playwright_runner import BrowserSession

    session = BrowserSession("https://site.test")
    session.discovered_elements = {
        "textbox:your name": "textbox: YOUR NAME",
        "textbox:your email": "textbox: YOUR EMAIL",
    }
    session.record_tested_element(None, "YOUR NAME", None, action_type="fill")
    assert "textbox:your name" in session.tested_elements
    assert "textbox:your email" not in session.tested_elements


def test_summarize_goal_result_keeps_tail_steps() -> None:
    from backend.app.agent.planner_agent import ChecklistItem, SupervisorTurnDecision, TestStepPlan

    def _run_with_step_count(step_count: int, last_desc: str) -> list[str]:
        class _BatchPlanner:
            def decide_next_turn(self, *, turn_number: int, **kwargs):
                if turn_number == 1:
                    return (
                        SupervisorTurnDecision(
                            thought="Run multi-step batch",
                            decision="act",
                            active_task_id="T1",
                            checklist_updates=[ChecklistItem(id="T1", title="Batch", status="in_progress")],
                            actions=[TestStepPlan(step_number=1, action="click", role="button", target_hint="Submit", description="Submit")],
                        ),
                        "test-model",
                    )
                return (
                    SupervisorTurnDecision(
                        thought="Done",
                        decision="finish",
                        active_task_id="T1",
                        checklist_updates=[ChecklistItem(id="T1", title="Batch", status="done")],
                        completion_summary="Done",
                    ),
                    "test-model",
                )

        def _nav(state, calls):
            steps = [
                {"action": {"description": f"Step {i}"}, "status": "passed", "dom_changed": False}
                for i in range(1, step_count)
            ]
            steps.append({"action": {"description": last_desc}, "status": "passed", "dom_changed": True})
            return ({"scenario_id": "T1", "overall_status": "passed", "steps": steps, "failures": []}, [])

        graph = build_swarm_graph(
            planner_agent=_BatchPlanner(),
            persona_agent=_StubPersona([]),
            navigator_agent=_StubNavigator(_nav),
            triage_agent=_StubTriage("CONSOLE_EXCEPTION", False),
            healing_agent=_StubHealing(),
        )
        out = graph.invoke({"target_url": "https://site.test", "max_turns": 4}, config={"recursion_limit": 80})
        return list(out["planner_memory"]["action_log"])

    log_5 = "\n".join(_run_with_step_count(5, "SEND MESSAGE"))
    assert "SEND MESSAGE" in log_5
    assert "omitted" not in log_5

    log_16 = "\n".join(_run_with_step_count(16, "Step 16 Final Submit"))
    assert "omitted" not in log_16
    assert "Step 5" in log_16
    assert "Step 10" in log_16
    assert "Step 16 Final Submit" in log_16


def test_failed_task_marked_failed_and_dedup_recovers_on_third_attempt() -> None:
    from backend.app.agent.planner_agent import ChecklistItem, SupervisorTurnDecision, TestStepPlan

    class _FailPlanner:
        def decide_next_turn(self, *, turn_number: int, **kwargs):
            if turn_number == 1:
                return (
                    SupervisorTurnDecision(
                        thought="Attempt flaky step",
                        decision="act",
                        active_task_id="T1",
                        checklist_updates=[ChecklistItem(id="T1", title="Contact Submit", status="in_progress")],
                        actions=[TestStepPlan(step_number=1, action="click", role="button", target_hint="Submit", description="Submit")],
                    ),
                    "test-model",
                )
            return (
                SupervisorTurnDecision(
                    thought="Wrap up after failure",
                    decision="finish",
                    active_task_id="T1",
                    checklist_updates=[],
                    completion_summary="Done",
                ),
                "test-model",
            )

    fail_nav = _StubNavigator(
        lambda state, calls: (
            {"scenario_id": "T1", "overall_status": "failed", "failures": [{"failure_id": "F1"}]},
            [{"failure_id": "F1"}],
        )
    )
    graph_fail = build_swarm_graph(
        planner_agent=_FailPlanner(),
        persona_agent=_StubPersona([]),
        navigator_agent=fail_nav,
        triage_agent=_StubTriage("ASSERTION_FAILURE", False),
        healing_agent=_StubHealing(),
    )
    out_fail = graph_fail.invoke({"target_url": "https://site.test", "max_turns": 4}, config={"recursion_limit": 80})
    t1_item = next(c for c in out_fail["planner_memory"]["checklist"] if c["id"] == "T1")
    assert t1_item["status"] == "failed"

    class _RecoverPlanner:
        def decide_next_turn(self, *, turn_number: int, **kwargs):
            if turn_number in (1, 2, 3):
                return (
                    SupervisorTurnDecision(
                        thought="Repeat action",
                        decision="act",
                        active_task_id="T1",
                        checklist_updates=[ChecklistItem(id="T1", title="Explore", status="in_progress")],
                        actions=[TestStepPlan(step_number=1, action="click", role="button", target_hint="SameBtn", description="Click SameBtn")],
                    ),
                    "test-model",
                )
            if turn_number == 4:
                return (
                    SupervisorTurnDecision(
                        thought="Pivot to new button on 3rd dedup retry",
                        decision="act",
                        active_task_id="T2",
                        checklist_updates=[ChecklistItem(id="T2", title="Chat", status="in_progress")],
                        actions=[TestStepPlan(step_number=1, action="click", role="button", target_hint="OpenChat", description="Click OpenChat")],
                    ),
                    "test-model",
                )
            return (
                SupervisorTurnDecision(
                    thought="Done",
                    decision="finish",
                    active_task_id="T2",
                    checklist_updates=[ChecklistItem(id="T2", title="Chat", status="done")],
                    completion_summary="Done",
                ),
                "test-model",
            )

    rec_nav = _StubNavigator(
        lambda state, calls: (
            {
                "scenario_id": state["current_goal"]["goal_id"],
                "overall_status": "passed",
                "steps": [{"action": {"description": "ok"}, "status": "passed", "dom_changed": False}],
                "failures": [],
            },
            [],
        )
    )
    graph_rec = build_swarm_graph(
        planner_agent=_RecoverPlanner(),
        persona_agent=_StubPersona([]),
        navigator_agent=rec_nav,
        triage_agent=_StubTriage("CONSOLE_EXCEPTION", False),
        healing_agent=_StubHealing(),
    )
    out_rec = graph_rec.invoke({"target_url": "https://site.test", "max_turns": 8}, config={"recursion_limit": 80})
    assert [c["goal_id"] for c in rec_nav.calls] == ["T1", "T2"]
    assert out_rec["supervisor_phase"] == "done"


def test_floating_widget_prioritized_and_overlay_guard_allows_chat() -> None:
    from backend.app.browser.browser_tools import BrowserToolkit
    from backend.app.browser.playwright_runner import BrowserSession

    els = [
        {"role": "link", "name": f"Link {i}", "nth": 0, "same_name_count": 1, "is_fixed": False}
        for i in range(80)
    ]
    els.append({"role": "button", "name": "Chat Assistant", "nth": 0, "same_name_count": 1, "is_fixed": True})
    state = {
        "url": "https://site.test",
        "title": "Portfolio",
        "blocking_overlays": [],
        "headings": [],
        "visible_text": "Message sent!",
        "interactive_elements": els,
    }
    rendered = BrowserToolkit.format_live_state_for_llm(state, tested_keys=set())
    assert 'name="Chat Assistant" (UNTESTED, floating)' in rendered
    assert "Visible Viewport & Status Text: Message sent!" in rendered
    assert rendered.index("Chat Assistant") < rendered.index("Link 0")

    actions_called: list[str] = []

    class _FakeKeyboard:
        def press(self, key: str) -> None:
            actions_called.append(f"press:{key}")

    class _FakeDialogPage:
        url = "https://site.test"
        keyboard = _FakeKeyboard()

        def evaluate(self, script, *args):
            return {
                "url": "https://site.test",
                "title": "Portfolio",
                "blocking_overlays": [{"selector": '[role="dialog"]', "tag": "div", "id": "", "role": "dialog", "is_intro": False, "text": "AI Chat"}],
                "interactive_elements": [],
                "headings": [],
                "visible_text": "AI Chat",
                "dom_excerpt": "",
                "dom_hash": "h1",
            }

        def get_by_role(self, *args, **kwargs):
            actions_called.append("get_by_role")
            raise AssertionError("Should not attempt to close chat dialog")

    session = BrowserSession("https://site.test", injected_page=_FakeDialogPage())
    session.page = _FakeDialogPage()
    assert session.ensure_no_blocking_overlay(goal_text="Test AI chatbot") is None
    assert actions_called == []


def test_reused_task_id_does_not_leak_retry_state_or_skip_triage() -> None:
    from backend.app.agent.planner_agent import ChecklistItem, SupervisorTurnDecision, TestStepPlan

    class _ReuseT4Planner:
        def decide_next_turn(self, *, turn_number: int, **kwargs):
            if turn_number <= 3:
                return (
                    SupervisorTurnDecision(
                        thought=f"Turn {turn_number} reusing T4",
                        decision="act",
                        active_task_id="T4",
                        checklist_updates=[ChecklistItem(id="T4", title="Widget", status="in_progress")],
                        actions=[TestStepPlan(step_number=1, action="click", role="button", target_hint=f"Btn{turn_number}", description=f"Click Btn{turn_number}")],
                    ),
                    "test-model",
                )
            return (
                SupervisorTurnDecision(
                    thought="Done",
                    decision="finish",
                    active_task_id="T4",
                    checklist_updates=[ChecklistItem(id="T4", title="Widget", status="done")],
                    completion_summary="Done",
                ),
                "test-model",
            )

    def _nav_handler(state, calls):
        n = len(calls)
        if n == 1:
            return (
                {"scenario_id": "T4", "overall_status": "failed", "failures": [{"failure_id": "F1", "failed_selector": "#sel-a", "step_number": 1}]},
                [{"failure_id": "F1", "failed_selector": "#sel-a", "step_number": 1}],
            )
        if n in (2, 3):
            return ({"scenario_id": "T4", "overall_status": "passed", "failures": []}, [])
        return (
            {"scenario_id": "T4", "overall_status": "failed", "failures": [{"failure_id": "F2", "failed_selector": "#sel-b", "step_number": 1}]},
            [{"failure_id": "F2", "failed_selector": "#sel-b", "step_number": 1}],
        )

    nav = _StubNavigator(_nav_handler)
    triage = _StubTriage("SELECTOR_DRIFT", True)
    healing = _StubHealing("getByRole('button', { name: /retry/i })")
    graph = build_swarm_graph(
        planner_agent=_ReuseT4Planner(),
        persona_agent=_StubPersona([]),
        navigator_agent=nav,
        triage_agent=triage,
        healing_agent=healing,
    )
    out = graph.invoke({"target_url": "https://site.test", "max_turns": 8}, config={"recursion_limit": 120})
    assert triage.calls == 2
    assert healing.calls == 2
    verified = [h for h in out["supervisor_history"] if h == "supervisor:verified_heal:T4"]
    assert len(verified) == 1


def test_multistep_healed_retry_targets_failed_step_with_regex() -> None:
    from backend.app.agent.navigator_agent import NavigatorAgent, NavigationStepResult
    from backend.app.browser.trace_manager import TraceManager

    executed: list[tuple[int, str | None, str | None]] = []

    class _FakeCollector:
        def build_failure_evidence(self, **kwargs):
            raise AssertionError("Unexpected failure")

    class _FakePage:
        url = "https://site.test"

    class _FakeSession:
        def __init__(self) -> None:
            self.page = _FakePage()
            self.trace_manager = TraceManager()
            self.collector = _FakeCollector()

        def ensure_no_blocking_overlay(self, goal_text: str = "") -> str | None:
            return None

        def observe(self, force_refresh: bool = False):
            return ({"url": "https://site.test", "dom_excerpt": "<button>Dismiss</button>"}, "dom", False)

        def execute_single_action(self, *, goal_id, goal_title, action, step_number, max_steps, goal_text, trace_id):
            executed.append((step_number, action.role, action.name))
            return (
                NavigationStepResult(
                    step_number=step_number,
                    action=action,
                    status="passed",
                    duration_ms=5.0,
                    current_url="https://site.test",
                ),
                None,
            )

    nav = NavigatorAgent()
    goal = {
        "goal_id": "T5",
        "title": "Dismiss banner",
        "steps": [
            {"step_number": 1, "action": "fill", "locator_strategy": "label", "target_hint": "Name", "input_value": "Sam"},
            {"step_number": 2, "action": "fill", "locator_strategy": "label", "target_hint": "Email", "input_value": "s@test.dev"},
            {"step_number": 3, "action": "click", "locator_strategy": "role", "role": "button", "target_hint": "Dismiss message"},
            {"step_number": 4, "action": "click", "locator_strategy": "role", "role": "link", "target_hint": "Next"},
        ],
    }
    res = nav.execute_goal(
        target_url="https://site.test",
        goal=goal,
        browser_session=_FakeSession(),  # type: ignore[arg-type]
        healed_locator_hint="getByRole('button', { name: /dismiss/i })",
        failed_step_number=3,
    )
    assert res.overall_status == "passed"
    assert executed == [
        (3, "button", "/dismiss/i"),
        (4, "link", "Next"),
    ]


def test_active_modal_scopes_dom_and_preserves_tail_sections() -> None:
    from backend.app.agent.planner_agent import PlannerAgent
    from backend.app.browser.browser_tools import BrowserToolkit

    els = [
        {"role": "button", "name": f"Background {i}", "nth": 0, "same_name_count": 1, "in_modal": False}
        for i in range(120)
    ]
    els.append({"role": "button", "name": "Previous benchmark screenshot", "nth": 0, "same_name_count": 1, "in_modal": True})
    els.append({"role": "button", "name": "Close benchmark viewer", "nth": 0, "same_name_count": 1, "in_modal": True})
    state = {
        "url": "https://site.test",
        "title": "Portfolio",
        "blocking_overlays": [{"selector": "#benchmark-modal", "text": "Benchmark chart"}],
        "active_modal_selector": "#benchmark-modal",
        "headings": [],
        "visible_text": "Benchmark loaded cleanly",
        "interactive_elements": els,
    }
    rendered = BrowserToolkit.format_live_state_for_llm(state, tested_keys={"button:background 0"})
    assert "ACTIVE MODAL (#benchmark-modal):" in rendered
    assert 'name="Previous benchmark screenshot"' in rendered
    assert 'name="Close benchmark viewer"' in rendered
    assert "Background 1" not in rendered.split("Already Tested")[0]
    assert "Already Tested (1): button:Background 0" in rendered

    long_dom = (
        "URL: https://site.test\nUntested Interactive Elements (200):\n"
        + "\n".join(f"- [{i}] role=button name=\"Item {i} padding description\"" for i in range(600))
        + "\nAlready Tested (2): button:SEND MESSAGE, textbox:YOUR NAME"
        + "\nVisible Viewport & Status Text: Thanks for reaching out!"
    )
    fitted = PlannerAgent._fit_live_dom(long_dom, limit=4000)
    assert len(fitted) <= 4000
    assert "Already Tested (2): button:SEND MESSAGE, textbox:YOUR NAME" in fitted
    assert "Visible Viewport & Status Text: Thanks for reaching out!" in fitted


def test_stop_request_and_duration_ceiling_halt_swarm_cleanly() -> None:
    import time
    from backend.app.agent.planner_agent import ChecklistItem, SupervisorTurnDecision, TestStepPlan
    from backend.app.browser.trace_manager import get_stream_manager

    class _EndlessPlanner:
        def decide_next_turn(self, *, turn_number: int, **kwargs):
            return (
                SupervisorTurnDecision(
                    thought="Keep going",
                    decision="act",
                    active_task_id=f"T{turn_number}",
                    checklist_updates=[ChecklistItem(id=f"T{turn_number}", title=f"Task {turn_number}", status="in_progress")],
                    actions=[TestStepPlan(step_number=1, action="click", role="button", target_hint=f"Btn{turn_number}")],
                ),
                "test-model",
            )

    nav = _StubNavigator(lambda state, calls: ({"scenario_id": state["current_goal"]["goal_id"], "overall_status": "passed", "failures": []}, []))
    stream_id = "test_stop_stream_clean"
    stream_mgr = get_stream_manager()
    stream_mgr.init_stream(stream_id, target_url="https://site.test")
    assert stream_mgr.request_stop(stream_id) is True

    graph = build_swarm_graph(
        planner_agent=_EndlessPlanner(),
        persona_agent=_StubPersona([]),
        navigator_agent=nav,
        triage_agent=_StubTriage("CONSOLE_EXCEPTION", False),
        healing_agent=_StubHealing(),
    )
    out_stop = graph.invoke({"target_url": "https://site.test", "stream_id": stream_id, "max_turns": 60}, config={"recursion_limit": 120})
    assert out_stop["supervisor_phase"] == "done"
    assert len(nav.calls) == 0
    assert any("Stopped by user request" in e.get("message", "") for e in (stream_mgr.get_state(stream_id) or {}).get("logs") or [])

    out_dur = graph.invoke(
        {"target_url": "https://site.test", "max_turns": 60, "max_duration_seconds": 1, "run_started_at": time.monotonic() - 5},
        config={"recursion_limit": 120},
    )
    assert out_dur["supervisor_phase"] == "done"
    assert len(nav.calls) == 0


def test_external_popup_tab_verified_captured_and_closed() -> None:
    from unittest.mock import patch
    from backend.app.agent.navigator_agent import BrowserAction
    from backend.app.browser.browser_tools import BrowserToolkit
    from backend.app.browser.playwright_runner import BrowserSession

    events: list[str] = []

    class _FakePopup:
        url = "https://github.com/shazmalsaif"

        def wait_for_load_state(self, *args, **kwargs):
            events.append("popup:wait_load")

        def screenshot(self, **kwargs):
            events.append("popup:screenshot")
            return b"fake-jpeg-bytes"

        def close(self):
            events.append("popup:close")

    class _FakeContext:
        def __init__(self, main_page) -> None:
            self.pages = [main_page]

    class _FakeMainPage:
        def __init__(self) -> None:
            self.url = "https://www.shazamalsaif.dev/"
            self.context = _FakeContext(self)

        def bring_to_front(self):
            events.append("main:bring_to_front")

    main_page = _FakeMainPage()
    session = BrowserSession("https://www.shazamalsaif.dev/", injected_page=main_page)
    session.page = main_page
    session.context = main_page.context

    def _fake_exec(page, action, target_url):
        page.context.pages.append(_FakePopup())
        return None, "getByRole('link', { name: \"GITHUB\" })"

    action = BrowserAction(
        step_number=1,
        action_type="click",
        locator_strategy="role",
        role="link",
        name="GITHUB",
        selector="getByRole('link', { name: \"GITHUB\" })",
        description="Click GitHub link",
    )
    with patch.object(BrowserToolkit, "execute_playwright_action", side_effect=_fake_exec):
        res, fail = session.execute_single_action(
            goal_id="T9",
            goal_title="External Links",
            action=action,
            step_number=1,
            max_steps=1,
        )
    assert fail is None
    assert res.status == "passed"
    assert res.current_url == "https://github.com/shazmalsaif"
    assert "Opened new tab -> https://github.com/shazmalsaif (verified & closed)" in res.action.description
    assert res.screenshot_b64 and res.screenshot_b64.startswith("data:image/jpeg;base64,")
    assert "popup:wait_load" in events
    assert "popup:screenshot" in events
    assert "popup:close" in events
    assert "main:bring_to_front" in events


def test_off_origin_same_tab_click_auto_returns_to_app() -> None:
    from unittest.mock import patch
    from backend.app.agent.navigator_agent import BrowserAction
    from backend.app.browser.browser_tools import BrowserToolkit
    from backend.app.browser.playwright_runner import BrowserSession

    events: list[str] = []

    class _FakeContext:
        def __init__(self, p) -> None:
            self.pages = [p]

    class _FakePage:
        def __init__(self) -> None:
            self.url = "https://www.shazamalsaif.dev/"
            self.context = _FakeContext(self)

        def screenshot(self, **kwargs):
            events.append(f"shot:{self.url}")
            return b"fake-jpeg"

        def go_back(self, **kwargs):
            events.append("go_back")
            self.url = "https://www.shazamalsaif.dev/"

    page = _FakePage()
    session = BrowserSession("https://www.shazamalsaif.dev/", injected_page=page)
    session.page = page
    session.context = page.context

    def _fake_exec(page, action, target_url):
        page.url = "https://facebook.com/profile"
        return None, "getByRole('link', { name: \"Facebook\" })"

    action = BrowserAction(
        step_number=1,
        action_type="click",
        locator_strategy="role",
        role="link",
        name="Facebook",
        selector="getByRole('link', { name: \"Facebook\" })",
        description="Click Facebook",
    )
    with patch.object(BrowserToolkit, "execute_playwright_action", side_effect=_fake_exec):
        res, fail = session.execute_single_action(
            goal_id="T10",
            goal_title="Social Links",
            action=action,
            step_number=1,
            max_steps=1,
        )
    assert fail is None
    assert res.status == "passed"
    assert res.current_url == "https://facebook.com/profile"
    assert "Navigated off-origin -> https://facebook.com/profile (verified & returned to app)" in res.action.description
    assert "go_back" in events
    assert page.url == "https://www.shazamalsaif.dev/"
    assert "shot:https://facebook.com/profile" in events


def test_post_action_runtime_error_inside_modal_triages_as_console_exception() -> None:
    from backend.app.agent.triage_agent import TriageAgent

    item = TriageAgent._coerce_evidence(
        {
            "failure_id": "T11-STEP-1",
            "target_url": "https://www.shazamalsaif.dev/#work",
            "blocking_overlay": "#project-modal",
            "error_message": "Runtime error after Test the VIEW CODE REPOSITORY link: Failed to execute 'querySelector' on 'Document': 'https://github.com/shazmalsaif' is not a valid selector.",
            "console_errors": ["SyntaxError: Failed to execute 'querySelector' on 'Document'"],
        }
    )
    diag = TriageAgent._classify_deterministically(item)
    assert diag.category == "CONSOLE_EXCEPTION"
    assert diag.needs_healing is False
    assert diag.recommended_next_agent == "human_review"


def test_is_visible_js_checks_ancestors_and_aria_hidden() -> None:
    from backend.app.browser.browser_tools import _INTERACTIVE_COLLECT_JS

    for token in (
        "checkVisibility",
        "parentElement",
        "aria-hidden",
        "inert",
        "pointerEvents === 'none'",
        "acs.position === 'fixed'",
    ):
        assert token in _INTERACTIVE_COLLECT_JS, f"Missing visibility check token: {token}"


def test_run_result_summaries_and_persistence_roundtrip() -> None:
    from datetime import datetime, timezone
    from backend.app.agent.planner_agent import ChecklistItem, PlannerMemory
    from backend.app.api import test_runs as tr
    from backend.app.services.persistence_service import PersistenceService

    assert not hasattr(tr, "_TEST_RUNS")
    assert not hasattr(tr, "_STORE_LOCK")

    mem = PlannerMemory(
        checklist=[
            ChecklistItem(id="T1", title="Theme toggle", status="done", result_note="Switched cleanly"),
            ChecklistItem(id="T2", title="Project repo link", status="failed", result_note="JS querySelector error"),
        ]
    )
    tp = mem.to_test_plan_dict(
        "https://www.shazamalsaif.dev/",
        generated_by="langchain:nova-2-lite",
        summary_override="Verified theme & modals; found 1 JS selector error on repo link.",
    )
    assert tp["summary"] == "Verified theme & modals; found 1 JS selector error on repo link."
    assert tp["goals"][0]["status"] == "done"
    assert tp["goals"][1]["result_note"] == "JS querySelector error"

    nav_results = [
        {
            "scenario_id": "T1",
            "scenario_title": "Theme toggle",
            "overall_status": "passed",
            "steps": [{"step_number": 1, "action": {"action_type": "click", "description": "Toggle dark theme"}, "status": "passed", "duration_ms": 210.0}],
        },
        {
            "scenario_id": "T2",
            "scenario_title": "Project repo link",
            "overall_status": "failed",
            "steps": [
                {"step_number": 1, "action": {"action_type": "click", "description": "Click repo link"}, "status": "failed", "duration_ms": 480.0, "error_message": "querySelector failed", "screenshot_b64": "data:image/jpeg;base64,HUGE"},
            ],
        },
        {
            "scenario_id": "T3",
            "scenario_title": "Media controls",
            "overall_status": "passed",
            "completion_reason": "Played cleanly",
            "steps": [{"step_number": 1, "action": {"action_type": "click", "description": "Play"}, "status": "passed", "duration_ms": 150.0}],
        },
    ]
    exec_sum, steps_sum, task_res = tr._build_run_result_summaries(
        test_plan=tp,
        planner_memory=mem.model_dump(),
        navigation_results=nav_results,
        coverage_summary={"total_tested": 18, "total_discovered": 24, "visited_urls": ["https://www.shazamalsaif.dev/"]},
        failures_count=1,
        healed_count=0,
    )
    assert steps_sum == {"total_steps": 3, "passed_steps": 2, "failed_steps": 1, "skipped_steps": 0}
    assert "Verified theme & modals; found 1 JS selector error on repo link." in exec_sum
    assert "2/3 steps passed, 1 failed, 18/24 controls tested, 1 finding(s) (0 healed)." in exec_sum
    assert [t["id"] for t in task_res] == ["T1", "T2", "T3"]
    assert [t["status"] for t in task_res] == ["passed", "failed", "passed"]
    assert task_res[1]["steps"][0]["error_message"] == "querySelector failed"
    assert "screenshot_b64" not in task_res[1]["steps"][0]

    svc = PersistenceService(enable_db=False)
    rec = tr.TestRunResponse(
        id="run-persist-1",
        target_url="https://www.shazamalsaif.dev/",
        status="failed",
        provider="bedrock",
        model_name="nova-2-lite",
        scenarios_count=3,
        personas_count=0,
        failures_count=1,
        healed_count=0,
        finding_ids=[],
        test_plan=tp,
        personas={},
        navigation_results=nav_results,
        triage_report={},
        executive_summary=exec_sum,
        coverage_summary={"total_tested": 18, "total_discovered": 24},
        steps_summary=steps_sum,
        task_results=task_res,
        created_at=datetime.now(timezone.utc),
    )
    svc.save_test_run(rec)
    loaded = tr.TestRunResponse.model_validate(svc.get_test_run("run-persist-1"))
    assert loaded.executive_summary == exec_sum
    assert loaded.steps_summary == steps_sum
    assert len(loaded.task_results) == 3
    assert len(svc.list_test_runs()) == 1
    assert svc.delete_test_run("run-persist-1") is True
    assert svc.get_test_run("run-persist-1") is None


def test_stream_manager_evicts_completed_but_keeps_running():
    from backend.app.browser.trace_manager import LiveStreamManager

    mgr = LiveStreamManager(max_completed_streams=2)
    mgr.init_stream("s-running", target_url="https://example.com/live")
    for idx in range(4):
        sid = f"s-done-{idx}"
        mgr.init_stream(sid, target_url=f"https://example.com/{idx}")
        mgr.complete_stream(sid, run_id=f"run-{idx}", status="completed")

    assert mgr.get_state("s-running") is not None
    assert mgr.get_state("s-done-0") is None
    assert mgr.get_state("s-done-1") is None
    assert mgr.get_state("s-done-2") is not None
    assert mgr.get_state("s-done-3") is not None


def test_trace_manager_evicts_traces_and_prunes_videos():
    import os
    import tempfile
    from pathlib import Path
    from backend.app.browser.trace_manager import TraceManager

    with tempfile.TemporaryDirectory() as tmpdir:
        base = Path(tmpdir)
        videos_dir = base / "videos"
        videos_dir.mkdir(parents=True, exist_ok=True)
        for i in range(4):
            vf = videos_dir / f"run_{i}.webm"
            vf.write_bytes(b"webm")
            ts = 1700000000 + i * 10
            os.utime(vf, (ts, ts))

        mgr = TraceManager(artifacts_dir=base, max_completed_traces=2, max_video_files=2)
        running = mgr.start_trace("T0", "Running", "https://example.com", run_id="r0")
        done_ids = []
        for i in range(1, 5):
            art = mgr.start_trace(f"T{i}", f"Task {i}", "https://example.com", run_id=f"r{i}")
            mgr.stop_trace(
                art.trace_id,
                overall_status="passed",
                video_url=f"/api/test-runs/videos/run_{i}.webm",
            )
            done_ids.append(art.trace_id)

        assert mgr.get_trace(running.trace_id) is not None
        assert mgr.get_trace(done_ids[0]) is None
        assert mgr.get_trace(done_ids[1]) is None
        assert mgr.get_trace(done_ids[2]) is not None
        assert mgr.get_trace(done_ids[3]) is not None
        remaining_videos = sorted(p.name for p in videos_dir.glob("*.webm"))
        assert remaining_videos == ["run_2.webm", "run_3.webm"]


def test_queued_swarm_run_cancel_does_not_leak_semaphore():
    import threading
    from backend.app.api import test_runs as tr
    from backend.app.browser.trace_manager import get_stream_manager

    orig_sem = tr._SWARM_RUN_SEMAPHORE
    orig_max = tr.MAX_CONCURRENT_RUNS
    test_sem = threading.BoundedSemaphore(1)
    tr._SWARM_RUN_SEMAPHORE = test_sem
    tr.MAX_CONCURRENT_RUNS = 1
    assert test_sem.acquire(blocking=False) is True

    stream_id = "stream_queue_cancel_test"
    mgr = get_stream_manager()
    mgr.init_stream(stream_id, target_url="https://example.com")
    mgr.request_stop(stream_id)

    try:
        payload = tr.TestRunCreateRequest(
            target_url="https://example.com",
            use_live_browser=False,
            stream_id=stream_id,
        )
        try:
            tr._execute_swarm_run(payload)
            raise AssertionError("Expected RuntimeError when queued run is cancelled")
        except RuntimeError as exc:
            assert "cancelled while waiting" in str(exc).lower()

        st = mgr.get_state(stream_id)
        assert st is not None
        assert st["status"] == "failed"
        assert any("busy" in str(l.get("message", "")).lower() for l in st["logs"])

        # Releasing the holder slot should restore the single slot cleanly (no leak or over-release)
        test_sem.release()
        assert test_sem.acquire(blocking=False) is True
        test_sem.release()
    finally:
        tr._SWARM_RUN_SEMAPHORE = orig_sem
        tr.MAX_CONCURRENT_RUNS = orig_max


def test_option_a_exhausts_continues_and_final_recheck_permanently_stops_on_second_fail() -> None:
    from backend.app.agent.planner_agent import ChecklistItem, SupervisorTurnDecision, TestStepPlan

    class _ExhaustThenFinishPlanner:
        def __init__(self) -> None:
            self.observations: list[str] = []
            self.step = 0

        def decide_next_turn(self, *, memory, last_observation: str = "", **kwargs):
            self.observations.append(last_observation)
            self.step += 1
            if self.step == 1:
                return (
                    SupervisorTurnDecision(
                        thought="Test flaky T1",
                        decision="act",
                        active_task_id="T1",
                        checklist_updates=[ChecklistItem(id="T1", title="Flaky Submit", status="in_progress")],
                        actions=[TestStepPlan(step_number=1, action="click", role="button", target_hint="FlakyBtn", description="Click FlakyBtn")],
                    ),
                    "stub-model",
                )
            if self.step == 2:
                assert "deferred for 1 final re-check" in last_observation
                return (
                    SupervisorTurnDecision(
                        thought="Move to untested T2",
                        decision="act",
                        active_task_id="T2",
                        checklist_updates=[ChecklistItem(id="T2", title="Healthy Nav", status="in_progress")],
                        actions=[TestStepPlan(step_number=1, action="click", role="button", target_hint="NavBtn", description="Click NavBtn")],
                    ),
                    "stub-model",
                )
            if self.step == 3:
                return (
                    SupervisorTurnDecision(
                        thought="Main pass done",
                        decision="finish",
                        active_task_id="T2",
                        checklist_updates=[ChecklistItem(id="T2", title="Healthy Nav", status="done", result_note="OK")],
                        completion_summary="Main pass complete",
                    ),
                    "stub-model",
                )
            assert "FINAL RE-CHECK PASS" in last_observation
            return (
                SupervisorTurnDecision(
                    thought="Retry deferred T1 once",
                    decision="act",
                    active_task_id="T1",
                    checklist_updates=[],
                    actions=[TestStepPlan(step_number=1, action="click", role="button", target_hint="FlakyBtn", description="Retry FlakyBtn")],
                ),
                "stub-model",
            )

    def _nav_handler(state, calls):
        gid = state["current_goal"]["goal_id"]
        if gid == "T1":
            return (
                {"scenario_id": "T1", "overall_status": "failed", "failures": [{"failure_id": f"F-{len(calls)}", "failed_selector": "#flaky"}]},
                [{"failure_id": f"F-{len(calls)}", "failed_selector": "#flaky"}],
            )
        return (
            {"scenario_id": "T2", "overall_status": "passed", "steps": [{"action": {"description": "Nav"}, "status": "passed"}], "failures": []},
            [],
        )

    planner = _ExhaustThenFinishPlanner()
    nav = _StubNavigator(_nav_handler)
    triage = _StubTriage("SELECTOR_DRIFT", True)
    healing = _StubHealing("getByRole('button', { name: 'FlakyBtn' })")
    graph = build_swarm_graph(
        planner_agent=planner,
        persona_agent=_StubPersona([]),
        navigator_agent=nav,
        triage_agent=triage,
        healing_agent=healing,
    )
    out = graph.invoke({"target_url": "https://site.test", "max_heal_retries_per_goal": 1, "max_turns": 10}, config={"recursion_limit": 80})

    # T1 initial + T1 heal retry + T2 main pass + T1 final re-check = 4 navigator calls
    assert [c["goal_id"] for c in nav.calls] == ["T1", "T1", "T2", "T1"]
    assert triage.calls == 1
    assert healing.calls == 1
    assert out["supervisor_phase"] == "done"
    assert out["final_recheck_done"] is True
    assert out["planner_memory"]["permanently_failed"] == ["T1"]
    assert out["planner_memory"]["deferred_failures"] == []
    t1 = next(c for c in out["planner_memory"]["checklist"] if c["id"] == "T1")
    t2 = next(c for c in out["planner_memory"]["checklist"] if c["id"] == "T2")
    assert t1["status"] == "failed"
    assert "Permanently failed" in t1["result_note"]
    assert t2["status"] == "done"


def test_final_recheck_pass_recovers_deferred_failure() -> None:
    from backend.app.agent.planner_agent import ChecklistItem, SupervisorTurnDecision, TestStepPlan

    class _RecoverOnFinalRecheckPlanner:
        def __init__(self) -> None:
            self.step = 0

        def decide_next_turn(self, *, last_observation: str = "", **kwargs):
            self.step += 1
            if self.step == 1:
                return (
                    SupervisorTurnDecision(
                        thought="Test T1",
                        decision="act",
                        active_task_id="T1",
                        checklist_updates=[ChecklistItem(id="T1", title="Temp Glitch", status="in_progress")],
                        actions=[TestStepPlan(step_number=1, action="click", role="button", target_hint="GlitchBtn", description="Click GlitchBtn")],
                    ),
                    "stub-model",
                )
            if self.step == 2:
                return (
                    SupervisorTurnDecision(
                        thought="Main pass finished",
                        decision="finish",
                        active_task_id="T1",
                        checklist_updates=[],
                        completion_summary="Done main pass",
                    ),
                    "stub-model",
                )
            assert "FINAL RE-CHECK PASS" in last_observation
            return (
                SupervisorTurnDecision(
                    thought="Final re-check T1",
                    decision="act",
                    active_task_id="T1",
                    checklist_updates=[],
                    actions=[TestStepPlan(step_number=1, action="click", role="button", target_hint="GlitchBtn", description="Retry GlitchBtn")],
                ),
                "stub-model",
            )

    def _nav_handler(state, calls):
        if len(calls) <= 2:
            return (
                {"scenario_id": "T1", "overall_status": "failed", "failures": [{"failure_id": f"F-{len(calls)}", "failed_selector": "#glitch"}]},
                [{"failure_id": f"F-{len(calls)}", "failed_selector": "#glitch"}],
            )
        return (
            {"scenario_id": "T1", "overall_status": "passed", "steps": [{"action": {"description": "GlitchBtn ok"}, "status": "passed"}], "failures": []},
            [],
        )

    nav = _StubNavigator(_nav_handler)
    graph = build_swarm_graph(
        planner_agent=_RecoverOnFinalRecheckPlanner(),
        persona_agent=_StubPersona([]),
        navigator_agent=nav,
        triage_agent=_StubTriage("SELECTOR_DRIFT", True),
        healing_agent=_StubHealing("getByRole('button', { name: 'GlitchBtn' })"),
    )
    out = graph.invoke({"target_url": "https://site.test", "max_heal_retries_per_goal": 1, "max_turns": 10}, config={"recursion_limit": 80})

    assert [c["goal_id"] for c in nav.calls] == ["T1", "T1", "T1"]
    assert out["supervisor_phase"] == "done"
    assert out["planner_memory"]["deferred_failures"] == []
    assert out["planner_memory"]["permanently_failed"] == []
    t1 = next(c for c in out["planner_memory"]["checklist"] if c["id"] == "T1")
    assert t1["status"] == "done"
    assert "final end-of-run re-check" in t1["result_note"].lower()


def test_duplicate_exhausts_stuck_control_and_continues_to_next_untested() -> None:
    from backend.app.agent.planner_agent import ChecklistItem, SupervisorTurnDecision, TestStepPlan
    from backend.app.browser.browser_tools import BrowserToolkit

    class _StubBrowserSession:
        def __init__(self) -> None:
            self.tested_elements: set[str] = set()
            self.exhausted_elements: set[str] = set()
            self.recheck_elements: set[str] = set()
            self.permanently_failed_elements: set[str] = set()
            self.discovered_elements = {"button:btna": "button: BtnA", "button:btnb": "button: BtnB"}
            self.visited_urls = ["https://site.test"]

        def mark_element_exhausted(self, role, name, nth=None):
            key = BrowserToolkit.element_coverage_key(role, name, nth)
            if key and key not in self.permanently_failed_elements:
                self.exhausted_elements.add(key)
            return key

        def unlock_exhausted_for_final_recheck(self):
            unlocked = sorted(self.exhausted_elements - self.permanently_failed_elements)
            self.recheck_elements.update(unlocked)
            self.exhausted_elements.clear()
            return unlocked

        def mark_element_permanently_failed(self, role, name, nth=None):
            key = BrowserToolkit.element_coverage_key(role, name, nth)
            if key:
                self.recheck_elements.discard(key)
                self.exhausted_elements.discard(key)
                self.permanently_failed_elements.add(key)
            return key

        def record_tested_element(self, role, name, nth=None, action_type=None):
            key = BrowserToolkit.element_coverage_key(role, name, nth)
            if key:
                self.tested_elements.add(key)
                self.exhausted_elements.discard(key)
                self.recheck_elements.discard(key)

        def get_coverage_summary(self):
            excl = self.tested_elements | self.exhausted_elements | self.permanently_failed_elements
            untested = [v for k, v in self.discovered_elements.items() if k not in excl]
            return {
                "total_discovered": len(self.discovered_elements),
                "total_tested": len(self.tested_elements),
                "untested_samples": untested,
                "visited_urls": list(self.visited_urls),
            }

        def observe(self, force_refresh=False):
            state = {
                "url": "https://site.test",
                "title": "Test",
                "interactive_elements": [
                    {"role": "button", "name": "BtnA"},
                    {"role": "button", "name": "BtnB"},
                ],
            }
            return (
                state,
                BrowserToolkit.format_live_state_for_llm(
                    state,
                    tested_keys=self.tested_elements,
                    exhausted_keys=self.exhausted_elements,
                    permanently_failed_keys=self.permanently_failed_elements,
                    recheck_keys=self.recheck_elements,
                ),
                "hash-1",
            )

    class _DupThenPivotPlanner:
        def __init__(self) -> None:
            self.step = 0

        def decide_next_turn(self, *, last_observation: str = "", **kwargs):
            self.step += 1
            if self.step in (1, 2, 3):
                return (
                    SupervisorTurnDecision(
                        thought="Click BtnA",
                        decision="act",
                        active_task_id="T1",
                        checklist_updates=[ChecklistItem(id="T1", title="BtnA", status="in_progress")],
                        actions=[TestStepPlan(step_number=1, action="click", role="button", target_hint="BtnA", description="Click BtnA")],
                    ),
                    "stub-model",
                )
            if self.step == 4:
                assert "BtnB" in last_observation
                assert "button:btna" in session.exhausted_elements
                return (
                    SupervisorTurnDecision(
                        thought="Continue to untested BtnB",
                        decision="act",
                        active_task_id="T2",
                        checklist_updates=[ChecklistItem(id="T2", title="BtnB", status="in_progress")],
                        actions=[TestStepPlan(step_number=1, action="click", role="button", target_hint="BtnB", description="Click BtnB")],
                    ),
                    "stub-model",
                )
            return (
                SupervisorTurnDecision(
                    thought="Done",
                    decision="finish",
                    active_task_id="T2",
                    checklist_updates=[ChecklistItem(id="T2", title="BtnB", status="done")],
                    completion_summary="Done",
                ),
                "stub-model",
            )

    session = _StubBrowserSession()
    def _nav_handler(state, calls):
        gid = state["current_goal"]["goal_id"]
        if gid == "T2":
            session.record_tested_element("button", "BtnB")
        return ({"scenario_id": gid, "overall_status": "passed", "steps": [{"action": {"description": gid}, "status": "passed"}], "failures": []}, [])

    nav = _StubNavigator(_nav_handler)
    graph = build_swarm_graph(
        planner_agent=_DupThenPivotPlanner(),
        persona_agent=_StubPersona([]),
        navigator_agent=nav,
        triage_agent=_StubTriage("CONSOLE_EXCEPTION", False),
        healing_agent=_StubHealing(),
    )
    out = graph.invoke({"target_url": "https://site.test", "browser_session": session, "max_turns": 10}, config={"recursion_limit": 80})

    assert [c["goal_id"] for c in nav.calls] == ["T1", "T2"]
    assert "button:btna" in session.permanently_failed_elements
    assert "button:btnb" in session.tested_elements
    assert out["supervisor_phase"] == "done"


def test_full_history_and_dom_have_no_truncation_caps() -> None:
    from backend.app.agent.planner_agent import PlannerMemory
    from backend.app.browser.browser_tools import BrowserToolkit

    mem = PlannerMemory()
    for i in range(1, 46):
        mem.append_log(f"Turn {i}: clicked control-{i} -> PASSED")
    for j in range(1, 21):
        mem.discovered_issues.append(f"Issue-{j}: minor warning")
    mem.visited_urls = ["https://site.test/", "https://site.test/pricing"]
    prompt_text = mem.to_prompt_text()
    assert "Turn 1: clicked control-1 -> PASSED" in prompt_text
    assert "Turn 25: clicked control-25 -> PASSED" in prompt_text
    assert "Turn 45: clicked control-45 -> PASSED" in prompt_text
    assert "Issue-1: minor warning" in prompt_text
    assert "Issue-20: minor warning" in prompt_text
    assert "https://site.test/pricing" in prompt_text

    elements = [{"role": "button", "name": f"LongActionButtonNameNumber_{i:03d}"} for i in range(1, 161)]
    elements.append({"role": "button", "name": "DeferredTarget"})
    elements.append({"role": "button", "name": "RecheckTarget"})
    tested_keys = {f"button:longactionbuttonnamenumber_{i:03d}" for i in range(1, 161)}
    rendered = BrowserToolkit.format_live_state_for_llm(
        {"url": "https://site.test", "title": "Big", "interactive_elements": elements},
        tested_keys=tested_keys,
        exhausted_keys={"button:deferredtarget"},
        recheck_keys={"button:rechecktarget"},
    )
    assert "LongActionButtonNameNumber_001" in rendered
    assert "LongActionButtonNameNumber_160" in rendered
    assert "Final Re-check Targets (1)" in rendered
    assert "Deferred / Exhausted (1)" in rendered


def test_planner_transient_error_retries_once_and_recovers() -> None:
    from backend.app.agent.planner_agent import ChecklistItem, SupervisorTurnDecision

    class _FlakyOncePlanner:
        def __init__(self) -> None:
            self.attempts = 0

        def decide_next_turn(self, **kwargs):
            self.attempts += 1
            if self.attempts == 1:
                raise RuntimeError("503 transient gateway blip")
            return (
                SupervisorTurnDecision(
                    thought="Recovered cleanly",
                    decision="finish",
                    active_task_id="T1",
                    checklist_updates=[ChecklistItem(id="T1", title="Smoke", status="done")],
                    completion_summary="Recovered",
                ),
                "stub-model",
            )

    planner = _FlakyOncePlanner()
    graph = build_swarm_graph(
        planner_agent=planner,
        persona_agent=_StubPersona([]),
        navigator_agent=_StubNavigator(lambda s, c: ({"scenario_id": "T1", "overall_status": "passed", "steps": [], "failures": []}, [])),
        triage_agent=_StubTriage("CONSOLE_EXCEPTION", False),
        healing_agent=_StubHealing(),
    )
    out = graph.invoke({"target_url": "https://site.test", "max_turns": 4}, config={"recursion_limit": 40})
    assert planner.attempts == 2
    assert out["supervisor_phase"] == "done"
    assert out["test_plan"]["summary"] == "Recovered"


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
    test_duplicate_name_nth_coverage_and_locator()
    test_navigator_appends_steps_on_same_task_id()
    test_supervisor_log_shows_planner_persona_instructing_navigator()
    test_disabled_and_loading_buttons_excluded_from_untested()
    test_regex_healed_locator_parsing_and_triage_transient_guard()
    test_md5_dom_sig_distinguishes_changes_on_same_long_url()
    test_on_demand_persona_only_when_supervisor_requests()
    test_label_fill_marks_textbox_coverage_tested()
    test_summarize_goal_result_keeps_tail_steps()
    test_failed_task_marked_failed_and_dedup_recovers_on_third_attempt()
    test_floating_widget_prioritized_and_overlay_guard_allows_chat()
    test_reused_task_id_does_not_leak_retry_state_or_skip_triage()
    test_multistep_healed_retry_targets_failed_step_with_regex()
    test_active_modal_scopes_dom_and_preserves_tail_sections()
    test_stop_request_and_duration_ceiling_halt_swarm_cleanly()
    test_external_popup_tab_verified_captured_and_closed()
    test_off_origin_same_tab_click_auto_returns_to_app()
    test_post_action_runtime_error_inside_modal_triages_as_console_exception()
    test_is_visible_js_checks_ancestors_and_aria_hidden()
    test_run_result_summaries_and_persistence_roundtrip()
    test_stream_manager_evicts_completed_but_keeps_running()
    test_trace_manager_evicts_traces_and_prunes_videos()
    test_queued_swarm_run_cancel_does_not_leak_semaphore()
    test_option_a_exhausts_continues_and_final_recheck_permanently_stops_on_second_fail()
    test_final_recheck_pass_recovers_deferred_failure()
    test_duplicate_exhausts_stuck_control_and_continues_to_next_untested()
    test_full_history_and_dom_have_no_truncation_caps()
    test_planner_transient_error_retries_once_and_recovers()
    print("OK: 42/42 supervisor swarm tests passed")
