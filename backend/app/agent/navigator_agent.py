from __future__ import annotations

import json
import logging
import re
from typing import Any, Literal, Optional, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from ..browser.browser_tools import BrowserToolkit
from ..browser.playwright_runner import BrowserSession, PlaywrightRunner

logger = logging.getLogger(__name__)


def _parse_healed_locator_hint(hint: str) -> tuple[str, Optional[str], str]:
    """Parse Playwright-style locator strings including quoted names and JS regex literals (/foo/i)."""
    raw = (hint or "").strip()
    m_role = re.search(
        r"""getByRole\(\s*['"]([^'"]+)['"](?:\s*,\s*\{\s*name\s*:\s*(?:['"]([^'"]+)['"]|(/[^/]+/[gimsuy]*))\s*\})?""",
        raw,
    )
    if m_role:
        return "role", m_role.group(1).strip(), (m_role.group(2) or m_role.group(3) or "").strip()
    m_label = re.search(r"""getByLabel\(\s*(?:['"]([^'"]+)['"]|(/[^/]+/[gimsuy]*))""", raw)
    if m_label:
        return "label", None, (m_label.group(1) or m_label.group(2) or "").strip()
    m_text = re.search(r"""getByText\(\s*(?:['"]([^'"]+)['"]|(/[^/]+/[gimsuy]*))""", raw)
    if m_text:
        return "text", None, (m_text.group(1) or m_text.group(2) or "").strip()
    m_placeholder = re.search(r"""getByPlaceholder\(\s*(?:['"]([^'"]+)['"]|(/[^/]+/[gimsuy]*))""", raw)
    if m_placeholder:
        return "placeholder", None, (m_placeholder.group(1) or m_placeholder.group(2) or "").strip()
    m_testid = re.search(r"""getByTestId\(\s*['"]([^'"]+)['"]""", raw)
    if m_testid:
        return "testid", None, m_testid.group(1).strip()
    return "text", None, raw


class BrowserAction(BaseModel):
    """Atomic Playwright browser action using accessible locators and 8-10s timeouts."""

    step_number: int = Field(..., ge=1)
    action_type: Literal[
        "goto",
        "click",
        "fill",
        "press",
        "scroll",
        "select",
        "wait_for_visible",
        "assert_visible",
        "assert_url",
    ]
    locator_strategy: Optional[str] = None
    role: Optional[str] = None
    name: Optional[str] = None
    nth: Optional[int] = Field(None, ge=0)
    selector: Optional[str] = None
    value: Optional[str] = None
    description: str = ""
    timeout_ms: int = Field(9000, ge=100)


class NavigationStepResult(BaseModel):
    """Execution outcome of one autonomous agent step under a goal."""

    step_number: int
    action: BrowserAction
    thought: str = ""
    status: Literal["passed", "failed", "skipped"]
    duration_ms: float = 0.0
    current_url: str = ""
    error_message: Optional[str] = None
    failed_selector: Optional[str] = None
    http_status: Optional[int] = None
    console_errors: list[str] = Field(default_factory=list)
    network_failures: list[str] = Field(default_factory=list)
    dom_excerpt: Optional[str] = None
    blocking_overlay: Optional[str] = None
    screenshot_b64: Optional[str] = None
    target_box: Optional[dict[str, Any]] = None
    dom_changed: Optional[bool] = None


class NavigationRunResult(BaseModel):
    """Aggregated step log and final status ('passed', 'failed', 'stuck') for a single QA goal."""

    scenario_id: str
    scenario_title: str
    goal_objective: str = ""
    target_url: str
    overall_status: Literal["passed", "failed", "stuck"]
    completion_reason: str = ""
    steps: list[NavigationStepResult] = Field(default_factory=list)
    failures: list[dict[str, Any]] = Field(default_factory=list)
    execution_mode: Literal["playwright", "simulated"] = "playwright"
    trace_id: Optional[str] = None
    video_url: Optional[str] = None


class NavigatorGraphState(TypedDict, total=False):
    target_url: str
    goal: dict[str, Any]
    browser_session: Optional[Any]
    dom_summary: Optional[str]
    persona_hint: str
    healed_locator_hint: Optional[str]
    failed_step_number: Optional[int]
    max_steps: int
    use_live_browser: bool
    record_traces: bool
    run_id: Optional[str]
    stream_id: Optional[str]
    run_result: NavigationRunResult


def _format_assigned_persona(persona: Optional[dict[str, Any]], fallback_personas: list[Any]) -> str:
    if isinstance(persona, dict) and persona:
        parts = [
            f"{persona.get('name', 'QA Explorer')} ({persona.get('role', 'QA')}, style={persona.get('behavior_profile', 'methodical')})",
        ]
        if persona.get("risk_focus"):
            parts.append(f"risk_focus={persona['risk_focus']}")
        if persona.get("synthetic_data"):
            compact_data = json.dumps(persona["synthetic_data"], default=str)[:260]
            parts.append(f"synthetic_data={compact_data}")
        return " | ".join(parts)
    return "; ".join(
        f"{p.get('name', 'QA')}: {p.get('risk_focus', '')}" for p in fallback_personas[:3] if isinstance(p, dict)
    )


class NavigatorAgent:
    """
    Pure Playwright browser execution worker driven by PlannerSupervisor.

    Executes the supervisor's 1-4 concrete accessible actions per turn with 0 LLM calls,
    enforces overlay guards, stops immediately on the first failure or runtime error,
    and returns fresh telemetry + screenshots back to PlannerSupervisor.
    """

    def __init__(self) -> None:
        self._graph = self.build_navigator_graph()

    def build_navigator_graph(self):
        builder = StateGraph(NavigatorGraphState)
        builder.add_node("execute_goal_loop", self._node_execute_goal_loop)
        builder.add_edge(START, "execute_goal_loop")
        builder.add_edge("execute_goal_loop", END)
        return builder.compile()

    def _execute_simulated_goal(
        self,
        *,
        goal_id: str,
        goal_title: str,
        goal_objective: str,
        target_url: str,
        dom_summary: Optional[str],
        stream_id: Optional[str],
        run_id: Optional[str],
    ) -> NavigationRunResult:
        runner = PlaywrightRunner()
        trace = runner.trace_manager.start_trace(
            scenario_id=goal_id,
            scenario_title=goal_title,
            target_url=target_url,
            run_id=run_id,
            execution_mode="simulated",
        )
        act = BrowserAction(
            step_number=1,
            action_type="assert_visible",
            locator_strategy="role",
            role="main",
            selector="main",
            description=f"Simulated verification of goal '{goal_title}'",
        )
        shot = PlaywrightRunner.build_synthetic_frame_b64(
            target_url=target_url,
            scenario_title=goal_title,
            action=act,
            step_number=1,
            total_steps=1,
            status="passed",
            dom_snapshot=dom_summary,
        )
        PlaywrightRunner.emit_step_telemetry(
            runner.trace_manager,
            trace_id=trace.trace_id,
            stream_id=stream_id,
            scenario_id=goal_id,
            scenario_title=goal_title,
            action=act,
            total_steps=1,
            status="passed",
            duration_ms=25.0,
            selector="main",
            current_url=target_url,
            screenshot_b64=shot,
            execution_mode="simulated",
        )
        runner.trace_manager.stop_trace(trace.trace_id, overall_status="passed")
        return NavigationRunResult(
            scenario_id=goal_id,
            scenario_title=goal_title,
            goal_objective=goal_objective,
            target_url=target_url,
            overall_status="passed",
            completion_reason="Verified in simulated offline mode.",
            steps=[
                NavigationStepResult(
                    step_number=1,
                    action=act,
                    thought="Simulated offline verification",
                    status="passed",
                    duration_ms=25.0,
                    current_url=target_url,
                    screenshot_b64=shot,
                )
            ],
            failures=[],
            execution_mode="simulated",
            trace_id=trace.trace_id,
        )

    def _run_goal_on_session(
        self,
        *,
        goal: dict[str, Any],
        target_url: str,
        browser_session: Optional[BrowserSession],
        dom_summary: Optional[str] = None,
        persona_hint: str = "",
        healed_locator_hint: Optional[str] = None,
        failed_step_number: Optional[int] = None,
        max_steps: int = 15,
        stream_id: Optional[str] = None,
        run_id: Optional[str] = None,
    ) -> NavigationRunResult:
        goal_id = str(goal.get("goal_id") or goal.get("scenario_id") or "GOAL-01")
        goal_title = str(goal.get("title") or "Dispatched Task")
        goal_objective = str(goal.get("objective") or goal.get("description") or goal_title)
        goal_text = f"{goal_title} {goal_objective}"

        if browser_session is None:
            return self._execute_simulated_goal(
                goal_id=goal_id,
                goal_title=goal_title,
                goal_objective=goal_objective,
                target_url=target_url,
                dom_summary=dom_summary,
                stream_id=stream_id,
                run_id=run_id,
            )

        from ..browser.trace_manager import get_stream_manager

        stream_mgr = get_stream_manager() if stream_id else None
        trace = browser_session.trace_manager.start_trace(
            scenario_id=goal_id,
            scenario_title=goal_title,
            target_url=target_url,
            run_id=run_id,
            context=None,
            execution_mode="playwright",
        )

        step_results: list[NavigationStepResult] = []
        failures: list[dict[str, Any]] = []
        force_refresh = False
        final_status: Literal["passed", "failed", "stuck"] = "passed"
        completion_reason = "No actions dispatched."

        planned_steps = [
            s.model_dump() if hasattr(s, "model_dump") else dict(s)
            for s in (goal.get("steps") or [])
            if isinstance(s, (dict, BaseModel))
        ]
        if planned_steps:
            total_planned = len(planned_steps)
            parsed_heal: Optional[tuple[str, Optional[str], str]] = None
            heal_hint_used = False
            if healed_locator_hint and not healed_locator_hint.startswith("OVERLAY_DISMISS:"):
                parsed_heal = _parse_healed_locator_hint(healed_locator_hint)
            retry_start_idx = 1
            if (
                parsed_heal
                and failed_step_number is not None
                and 1 <= int(failed_step_number) <= total_planned
            ):
                retry_start_idx = int(failed_step_number)
            completion_reason = f"Executed all {total_planned} dispatched step(s) cleanly."

            for idx, p_step in enumerate(planned_steps, start=1):
                if idx < retry_start_idx:
                    continue
                blocker = browser_session.ensure_no_blocking_overlay(goal_text=goal_text)
                live_state, compact_dom, _ = browser_session.observe(force_refresh=force_refresh)
                force_refresh = False
                live_url = str(live_state.get("url") or getattr(browser_session.page, "url", "") or "")

                if not live_url or live_url.startswith("about:blank") or blocker == "#intro-overlay":
                    err_msg = (
                        f"Page is at '{live_url or 'about:blank'}' (navigation missing)."
                        if (not live_url or live_url.startswith("about:blank"))
                        else f"Blocking overlay '{blocker}' prevented action on {goal_id}."
                    )
                    act = BrowserAction(
                        step_number=idx,
                        action_type="assert_visible",
                        selector=blocker or "body",
                        description=f"Pre-step check for {goal_id}",
                    )
                    shot_b64, _ = PlaywrightRunner._highlight_and_capture(
                        page=browser_session.page,
                        action=act,
                        used_selector=blocker or "body",
                        step_number=idx,
                        total_steps=total_planned,
                        scenario_title=goal_title,
                        target_url=live_url or "about:blank",
                        status="failed",
                        dom_snapshot=live_state.get("dom_excerpt"),
                        error_message=err_msg,
                    )
                    ev = browser_session.collector.build_failure_evidence(
                        failure_id=f"{goal_id}-STEP-{idx}",
                        scenario_id=goal_id,
                        scenario_title=goal_title,
                        step_number=idx,
                        current_url=live_url or "about:blank",
                        error_message=err_msg,
                        failed_selector=blocker or "body",
                        blocking_overlay=blocker,
                        dom_excerpt=live_state.get("dom_excerpt"),
                        screenshot_b64=shot_b64,
                        action_description=act.description,
                        page=browser_session.page,
                    )
                    step_results.append(
                        NavigationStepResult(
                            step_number=idx,
                            action=act,
                            thought="Aborted planned step due to missing navigation or blocking overlay",
                            status="failed",
                            current_url=ev.current_url or "about:blank",
                            error_message=err_msg,
                            failed_selector=ev.failed_selector,
                            dom_excerpt=ev.dom_excerpt,
                            blocking_overlay=blocker,
                            screenshot_b64=shot_b64,
                        )
                    )
                    failures.append(ev.model_dump())
                    final_status = "failed"
                    completion_reason = err_msg
                    break

                raw_act = str(p_step.get("action") or "click").strip().lower()
                exec_type = "wait_for_visible" if raw_act == "wait" else raw_act
                if exec_type not in (
                    "goto", "click", "fill", "press", "scroll",
                    "select", "wait_for_visible", "assert_visible", "assert_url",
                ):
                    exec_type = "click"
                loc_strat = str(p_step.get("locator_strategy") or "role").strip().lower()
                role_val = p_step.get("role")
                target_name = p_step.get("target_hint") or p_step.get("name")
                raw_nth = p_step.get("nth")
                nth_val: Optional[int] = None
                if isinstance(raw_nth, int) and not isinstance(raw_nth, bool) and raw_nth >= 0:
                    nth_val = raw_nth
                elif isinstance(raw_nth, str) and raw_nth.strip().isdigit():
                    nth_val = int(raw_nth.strip())
                input_val = p_step.get("input_value") or p_step.get("value")
                desc_val = str(p_step.get("description") or "").strip()

                if parsed_heal and not heal_hint_used and exec_type not in ("press", "scroll", "wait_for_visible"):
                    h_strat, h_role, h_name = parsed_heal
                    should_apply_heal = (
                        (failed_step_number is not None and idx == int(failed_step_number))
                        or (failed_step_number is None and bool(h_name))
                    )
                    if should_apply_heal and h_name:
                        loc_strat, role_val, target_name = h_strat, h_role, h_name
                        nth_val = None
                        heal_hint_used = True

                acc_selector = BrowserToolkit.format_accessible_locator(loc_strat, role_val, target_name, nth=nth_val)
                if not desc_val:
                    desc_val = f"{exec_type} {acc_selector or input_val or ''}".strip()

                action = BrowserAction(
                    step_number=idx,
                    action_type=exec_type,  # type: ignore[arg-type]
                    locator_strategy=loc_strat,
                    role=role_val,
                    name=str(target_name) if target_name is not None else None,
                    nth=nth_val,
                    selector=acc_selector,
                    value=str(input_val) if input_val is not None else None,
                    description=desc_val,
                    timeout_ms=9000,
                )

                step_res, fail_dict = browser_session.execute_single_action(
                    goal_id=goal_id,
                    goal_title=goal_title,
                    action=action,
                    step_number=idx,
                    max_steps=total_planned,
                    goal_text=goal_text,
                    trace_id=trace.trace_id,
                )
                step_res.thought = f"Executing PlannerAgent step {idx}/{total_planned}"
                step_results.append(step_res)

                if step_res.status == "passed":
                    continue

                if fail_dict:
                    failures.append(fail_dict)
                final_status = "failed"
                completion_reason = step_res.error_message or f"Step {idx}/{total_planned} failed on {goal_id}."
                if stream_mgr and stream_id:
                    stream_mgr.push_log(stream_id, "Navigator Agent", f"{goal_id} FAILED: {completion_reason}", status="error")
                break

        browser_session.trace_manager.stop_trace(trace.trace_id, overall_status=final_status)
        return NavigationRunResult(
            scenario_id=goal_id,
            scenario_title=goal_title,
            goal_objective=goal_objective,
            target_url=target_url,
            overall_status=final_status,
            completion_reason=completion_reason,
            steps=step_results,
            failures=failures,
            execution_mode="playwright",
            trace_id=trace.trace_id,
        )

    def _node_execute_goal_loop(self, state: NavigatorGraphState) -> dict[str, Any]:
        run_result = self._run_goal_on_session(
            goal=state["goal"],
            target_url=state["target_url"],
            browser_session=state.get("browser_session"),
            dom_summary=state.get("dom_summary"),
            persona_hint=state.get("persona_hint", ""),
            healed_locator_hint=state.get("healed_locator_hint"),
            failed_step_number=state.get("failed_step_number"),
            max_steps=int(state.get("max_steps", 15)),
            stream_id=state.get("stream_id"),
            run_id=state.get("run_id"),
        )
        return {"run_result": run_result}

    def execute_goal(
        self,
        *,
        target_url: str,
        goal: dict[str, Any],
        browser_session: Optional[BrowserSession] = None,
        dom_summary: Optional[str] = None,
        persona_hint: str = "",
        healed_locator_hint: Optional[str] = None,
        failed_step_number: Optional[int] = None,
        max_steps: int = 15,
        stream_id: Optional[str] = None,
        run_id: Optional[str] = None,
    ) -> NavigationRunResult:
        res = self._graph.invoke(
            {
                "target_url": target_url,
                "goal": goal,
                "browser_session": browser_session,
                "dom_summary": dom_summary,
                "persona_hint": persona_hint,
                "healed_locator_hint": healed_locator_hint,
                "failed_step_number": failed_step_number,
                "max_steps": max_steps,
                "stream_id": stream_id,
                "run_id": run_id,
            }
        )
        return res["run_result"]

    @staticmethod
    def _extract_goal_failures(res: NavigationRunResult) -> list[dict[str, Any]]:
        if res.overall_status in ("failed", "stuck"):
            return list(res.failures)
        fatal: list[dict[str, Any]] = []
        for f in res.failures:
            http_st = f.get("http_status")
            if f.get("blocking_overlay") or str(f.get("current_url", "")).startswith("about:blank") or (http_st and int(http_st) >= 400):
                fatal.append(f)
        return fatal

    def run_node(self, state: dict[str, Any]) -> dict[str, Any]:
        """LangGraph worker node executing a single dispatched task for PlannerSupervisor."""
        target_url = state.get("target_url", "https://example.com")
        dom_summary = state.get("dom_summary") or state.get("dom_snapshot")
        run_id = state.get("run_id")
        stream_id = state.get("stream_id")
        max_steps = int(state.get("max_steps_per_goal", 15))
        injected_session: Optional[BrowserSession] = state.get("browser_session")
        personas_data = (state.get("personas") or {}).get("personas") or []
        from ..browser.trace_manager import get_stream_manager

        stream_mgr = get_stream_manager() if stream_id else None
        current_goal = state.get("current_goal") or {}
        if isinstance(current_goal, BaseModel):
            current_goal = current_goal.model_dump()
        healed_hint = state.get("healed_locator_hint")
        failed_step_num = state.get("failed_step_number")
        persona_hint = _format_assigned_persona(state.get("assigned_persona"), personas_data)
        res = self.execute_goal(
            target_url=target_url,
            goal=current_goal,
            browser_session=injected_session,
            dom_summary=dom_summary,
            persona_hint=persona_hint,
            healed_locator_hint=healed_hint,
            failed_step_number=int(failed_step_num) if failed_step_num is not None else None,
            max_steps=max_steps,
            stream_id=stream_id,
            run_id=run_id,
        )
        if res.overall_status == "passed" and healed_hint:
            res = res.model_copy(
                update={"completion_reason": f"Verified after Supervisor self-healing retry: {res.completion_reason}"}
            )
        res_dict = res.model_dump()
        goal_failures = self._extract_goal_failures(res)

        existing_nav = list(state.get("navigation_results") or [])
        replaced = False
        for idx, entry in enumerate(existing_nav):
            if isinstance(entry, dict) and entry.get("scenario_id") == res.scenario_id:
                prev_steps = list(entry.get("steps") or [])
                new_steps = list(res_dict.get("steps") or [])
                merged_steps: list[dict[str, Any]] = []
                for s_idx, s in enumerate([*prev_steps, *new_steps], start=1):
                    if isinstance(s, dict):
                        copied = dict(s)
                        copied["step_number"] = s_idx
                        merged_steps.append(copied)
                merged_failures = [*list(entry.get("failures") or []), *list(res_dict.get("failures") or [])]
                prev_status = str(entry.get("overall_status") or "passed")
                new_status = str(res_dict.get("overall_status") or "passed")
                merged_status = "failed" if (prev_status == "failed" or new_status == "failed") else new_status
                prev_reason = str(entry.get("completion_reason") or "").strip()
                new_reason = str(res_dict.get("completion_reason") or "").strip()
                merged_reason = " | ".join(r for r in (prev_reason, new_reason) if r)
                existing_nav[idx] = {
                    **entry,
                    **res_dict,
                    "overall_status": merged_status,
                    "completion_reason": merged_reason,
                    "steps": merged_steps,
                    "failures": merged_failures,
                }
                replaced = True
                break
        if not replaced:
            existing_nav.append(res_dict)

        if stream_mgr and stream_id:
            stream_mgr.update_partial(stream_id, "navigation_results", list(existing_nav))

        return {
            "navigation_results": existing_nav,
            "last_goal_result": res_dict,
            "last_goal_failures": goal_failures,
            "current_agent": "navigator",
        }
