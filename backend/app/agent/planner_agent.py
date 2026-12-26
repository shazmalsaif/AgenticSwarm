from __future__ import annotations

import logging
from typing import Any, Literal, Optional

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, Field

from ..services.llm_service import invoke_with_model_fallback, resolve_chat_model

logger = logging.getLogger(__name__)


class TestStepPlan(BaseModel):
    """Concrete accessible browser step planned by PlannerSupervisor for NavigatorAgent."""

    step_number: int = Field(1, ge=1)
    action: Literal["click", "fill", "press", "select", "scroll", "assert_visible", "wait"] = "click"
    description: str = ""
    locator_strategy: Literal["role", "label", "placeholder", "text", "testid"] = "role"
    role: Optional[str] = None
    target_hint: Optional[str] = None
    nth: Optional[int] = Field(None, ge=0)
    input_value: Optional[str] = None
    expected_outcome: str = ""


class ChecklistItem(BaseModel):
    """Single item in PlannerSupervisor's temporary per-run working memory checklist."""

    id: str = Field(..., description="Short task identifier (e.g., T1, T2)")
    title: str = Field(..., description="Concise E2E verification task title")
    status: Literal["pending", "in_progress", "done", "failed", "blocked"] = "pending"
    result_note: str = ""


class PlannerMemory(BaseModel):
    """Temporary per-run state memory tracking planned tasks, full history, and deferred failures."""

    checklist: list[ChecklistItem] = Field(default_factory=list)
    action_log: list[str] = Field(default_factory=list)
    executed_signatures: list[str] = Field(default_factory=list)
    discovered_issues: list[str] = Field(default_factory=list)
    deferred_failures: list[dict[str, Any]] = Field(default_factory=list)
    permanently_failed: list[str] = Field(default_factory=list)
    visited_urls: list[str] = Field(default_factory=list)

    def apply_updates(self, updates: list[ChecklistItem]) -> None:
        by_id = {item.id: idx for idx, item in enumerate(self.checklist)}
        for upd in updates:
            tid = (upd.id or "").strip()
            if not tid:
                continue
            if tid in by_id:
                existing = self.checklist[by_id[tid]]
                self.checklist[by_id[tid]] = ChecklistItem(
                    id=tid,
                    title=(upd.title or existing.title).strip() or existing.title,
                    status=upd.status,
                    result_note=(upd.result_note or existing.result_note).strip(),
                )
            else:
                self.checklist.append(
                    ChecklistItem(
                        id=tid,
                        title=(upd.title or tid).strip(),
                        status=upd.status,
                        result_note=(upd.result_note or "").strip(),
                    )
                )
                by_id[tid] = len(self.checklist) - 1

    def append_log(self, entry: str) -> None:
        clean = (entry or "").strip()
        if clean:
            self.action_log.append(clean)

    def to_prompt_text(self) -> str:
        lines: list[str] = []
        if self.checklist:
            lines.append("Checklist:")
            for item in self.checklist:
                note = f" — {item.result_note}" if item.result_note else ""
                lines.append(f"- [{item.status.upper()}] {item.id}: {item.title}{note}")
        else:
            lines.append("Checklist: (empty — create initial E2E tasks covering major visible interactive areas)")
        if self.visited_urls:
            lines.append("Visited URLs: " + ", ".join(self.visited_urls))
        if self.action_log:
            lines.append(f"Full Action & Outcome History ({len(self.action_log)}):")
            for entry in self.action_log:
                lines.append(f"- {entry}")
        if self.discovered_issues:
            lines.append("Discovered Issues:")
            for issue in self.discovered_issues:
                lines.append(f"- {issue}")
        if self.deferred_failures:
            lines.append("Deferred / Exhausted Failures (will retry ONCE at end of run):")
            for item in self.deferred_failures:
                tid = item.get("task_id") or "TASK"
                title = item.get("title") or tid
                reason = item.get("reason") or "exhausted"
                lines.append(f"- {tid}: {title} — {reason}")
        if self.permanently_failed:
            lines.append("Permanently Failed (DO NOT retry): " + ", ".join(self.permanently_failed))
        return "\n".join(lines)

    def to_test_plan_dict(
        self,
        target_url: str,
        generated_by: str = "langchain",
        summary_override: Optional[str] = None,
    ) -> dict[str, Any]:
        goals: list[dict[str, Any]] = []
        scenarios: list[dict[str, Any]] = []
        for idx, item in enumerate(self.checklist, start=1):
            gid = item.id or f"T{idx}"
            status_note = item.result_note or f"Status: {item.status}"
            goals.append(
                {
                    "goal_id": gid,
                    "title": item.title,
                    "objective": item.title,
                    "category": "e2e",
                    "priority": "high" if idx <= 2 else "medium",
                    "status": item.status,
                    "result_note": item.result_note,
                    "success_criteria": status_note,
                    "steps": [],
                }
            )
            scenarios.append(
                {
                    "scenario_id": gid,
                    "title": item.title,
                    "category": "e2e",
                    "priority": "high" if idx <= 2 else "medium",
                    "status": item.status,
                    "result_note": item.result_note,
                    "description": status_note,
                    "preconditions": ["Single continuous browser session ready on target URL"],
                    "steps": [],
                    "expected_result": status_note,
                }
            )
        summary_text = (summary_override or "").strip() or f"Adaptive ReAct QA plan ({len(self.checklist)} task(s))"
        return {
            "target_url": target_url,
            "summary": summary_text,
            "goals": goals,
            "scenarios": scenarios,
            "generated_by": generated_by,
        }


class SupervisorTurnDecision(BaseModel):
    """Single ReAct turn decision emitted by PlannerSupervisor with working memory updates."""

    thought: str = ""
    decision: Literal["act", "request_persona", "finish"] = "act"
    active_task_id: str = "T1"
    persona_brief: str = ""
    checklist_updates: list[ChecklistItem] = Field(default_factory=list)
    actions: list[TestStepPlan] = Field(default_factory=list)
    completion_summary: str = ""


class PlannerAgent:
    """
    Single-Brain ReAct QA Planner Supervisor powered by LangChain.

    Maintains temporary per-run working memory (PlannerMemory) of planned E2E tasks
    and observed outcomes, dispatching 1-4 concrete accessible actions per turn to
    the pure-Playwright NavigatorAgent worker.
    """

    SUPERVISOR_REACT_PROMPT = (
        "You are the Lead QA Planner Supervisor operating a single-brain ReAct loop with working memory.\n"
        "On each turn you inspect the live DOM (untested elements listed first, already-tested summarized), your "
        "temporary PlannerMemory checklist and recent outcomes, and the latest observation. You update the checklist "
        "AND instruct NavigatorAgent to execute 1 to 6 concrete accessible Playwright actions (Navigator has NO LLM).\n\n"
        "Rules:\n"
        "1. Maintain `checklist` via `checklist_updates`: on turn 1 create concise E2E tasks covering all major "
        "interactive areas visible on the page. Update statuses (`in_progress`, `done`, `failed`, `blocked`) with "
        "real observed outcomes in `result_note`. Dynamically add NEW tasks with NEW IDs (e.g. T6, T7, ...) whenever "
        "a click opens a modal, tab set, drawer, or new route — NEVER reuse an unrelated failed task ID.\n"
        "2. Batch 2 to 6 cohesive actions whenever controls are already visible in the current view (e.g., clicking "
        "multiple nav/tab/filter controls in sequence, filling all form inputs + submitting). Dispatch 1 exploratory "
        "action ONLY when a click opens a modal, dialog, drawer, or route whose inner controls are not visible yet.\n"
        "3. Target `[UNTESTED]` interactive elements using accessible locators only (`role`, `label`, `placeholder`, "
        "`text`, `testid`) and exact visible names copied verbatim from Live Visible Page State. NEVER invent CSS "
        "selectors or controls not currently visible. When duplicate-name elements show `nth=0`, `nth=1`, etc., pass "
        "`nth` to test distinct items instead of clicking the first one repeatedly.\n"
        "4. Skip low-value toggle-back clicks (such as clicking `SHOW LESS` right after `READ MORE`) unless verifying "
        "state reset or closing a blocking modal/dialog. NEVER click `disabled` or transient loading buttons "
        "(`SENDING...`, `LOADING...`, `SUBMITTING...`); after a form submit passes, verify the post-submit UI and "
        "move to remaining `[UNTESTED]` areas. NEVER invent wait/assert_visible steps for guessed toast text not "
        "present in the DOM (e.g. 'Message sent successfully!'); click submit and inspect Visible Viewport & Status "
        "Text on the next turn. Once a task is done or failed, immediately pivot to remaining [UNTESTED] controls or "
        "floating widgets instead of re-filling the same form. NEVER re-fill or re-submit a form whose submit button "
        "already appears in `Already Tested`. When `ACTIVE MODAL` is shown, interact ONLY with controls inside the modal "
        "or close it before clicking background page elements. NEVER repeat an action already executed on an unchanged DOM. "
        "After verifying an open modal/dialog, close it (click its close button or `press` `Escape`) before testing other sections.\n"
        "5. On-demand Personas: `PersonaAgent` is called ONLY when needed. Do NOT request personas for navigation, "
        "theme toggles, accordions, or modals without user-input forms. Emit `decision='request_persona'` with a "
        "concise `persona_brief` (naming the visible form/fields) ONLY when a visible form, login, search, or user "
        "workflow needs synthetic persona data and no suitable persona is listed under `Personas / Synthetic Data`.\n"
        "6. Full History & Exhausted Failures: `PlannerMemory` contains the FULL chronological history of the run. "
        "NEVER repeat any task or action already completed in `Full Action & Outcome History`, `Already Tested`, "
        "`Deferred / Exhausted`, or `Permanently Failed` during the main pass. When notified that `FINAL RE-CHECK PASS` "
        "is active (after the main pass completes), retry each listed deferred/exhausted item ONCE now; if it passes it "
        "becomes `done`, and if it fails again it is permanently failed and the run stops.\n"
        "7. Set `decision='finish'` with a concise `completion_summary` ONLY when checklist tasks are done/failed/blocked "
        "and no high-value `[UNTESTED]` controls remain (or remaining turns are exhausted)."
    )

    def __init__(
        self,
        api_key: Optional[str] = None,
        model_name: Optional[str] = None,
        provider: Optional[str] = None,
        llm: Optional[BaseChatModel] = None,
    ) -> None:
        self._api_key = api_key
        self._model_name = model_name
        self._provider = provider
        self._custom_llm_injected = llm is not None
        self._llm: Optional[BaseChatModel] = llm or resolve_chat_model(
            model_name=model_name,
            provider=provider,
            api_key=api_key,
            temperature=0.2,
        )
        self._react_prompt = ChatPromptTemplate.from_messages(
            [
                ("system", self.SUPERVISOR_REACT_PROMPT),
                (
                    "human",
                    "Target URL: {target_url}\n"
                    "Turn: {turn_number}/{max_turns}\n"
                    "Explicit Objectives:\n{objectives_text}\n\n"
                    "Personas / Synthetic Data:\n{personas_summary}\n\n"
                    "Coverage Summary: {coverage_text}\n\n"
                    "Working Memory (PlannerMemory):\n{memory_text}\n\n"
                    "Latest Observation:\n{last_observation}\n\n"
                    "Live Visible Page State:\n{live_dom}\n\n"
                    "Update the checklist and choose the next 1-6 concrete accessible actions (or finish).",
                ),
            ]
        )
        self._react_chain = (
            (self._react_prompt | self._llm.with_structured_output(SupervisorTurnDecision))
            if self._llm
            else None
        )

    @staticmethod
    def _fit_live_dom(live_dom: str, limit: int = 120000) -> str:
        """Fit live DOM text within budget while preserving tail sections (Already Tested / Viewport Status)."""
        text = live_dom or "No live DOM available"
        if len(text) <= limit:
            return text
        tail_idx = -1
        for marker in (
            "\nFinal Re-check Targets (",
            "\nAlready Tested (",
            "\nDeferred / Exhausted (",
            "\nPermanently Failed (",
            "\nDisabled/Loading (",
            "\nVisible Viewport & Status Text:",
        ):
            pos = text.find(marker)
            if pos != -1:
                tail_idx = pos
                break
        if tail_idx == -1:
            return text[:limit]
        tail = text[tail_idx:]
        marker_note = "\n... (middle untested elements truncated to preserve coverage memory) ...\n"
        head_budget = limit - len(tail) - len(marker_note)
        if head_budget <= 500:
            return (text[:500] + marker_note + tail)[-limit:]
        return text[:head_budget] + marker_note + tail

    def decide_next_turn(
        self,
        *,
        target_url: str,
        objectives: list[str],
        memory: PlannerMemory,
        personas_summary: str,
        live_dom: str,
        coverage_summary: dict[str, Any],
        turn_number: int,
        max_turns: int,
        last_observation: str = "",
    ) -> tuple[SupervisorTurnDecision, Optional[str]]:
        """Run one ReAct planning turn using PlannerMemory and live DOM coverage."""
        if not self._react_chain:
            raise RuntimeError(
                "No active AI LLM configured. Set AWS_BEARER_TOKEN_BEDROCK, OPENROUTER_API_KEY, GEMINI_API_KEY, or OPENAI_API_KEY."
            )
        objectives_text = (
            "\n".join(f"- {obj}" for obj in objectives)
            if objectives
            else "- Autonomously test all primary interactive features visible on the site"
        )
        total_disc = coverage_summary.get("total_discovered", 0)
        total_test = coverage_summary.get("total_tested", 0)
        untested = coverage_summary.get("untested_samples") or []
        coverage_text = f"{total_test}/{total_disc} discovered interactive elements tested."
        if untested:
            coverage_text += " Untested samples: " + ", ".join(str(x) for x in untested)
        prompt_input = {
            "target_url": self._normalize_url(target_url),
            "turn_number": turn_number,
            "max_turns": max_turns,
            "objectives_text": objectives_text,
            "personas_summary": personas_summary
            or "None created yet (call decision='request_persona' ONLY if a visible form/workflow needs synthetic persona data)",
            "coverage_text": coverage_text,
            "memory_text": memory.to_prompt_text(),
            "last_observation": last_observation or "Initial page load after pre-flight.",
            "live_dom": self._fit_live_dom(live_dom, limit=120000),
        }
        raw, resolved_model = invoke_with_model_fallback(
            self._react_prompt,
            SupervisorTurnDecision,
            prompt_input,
            primary_chain=self._react_chain,
            provider=self._provider,
            model_name=self._model_name,
            api_key=self._api_key,
            temperature=0.15,
            allow_fallback=not self._custom_llm_injected,
        )
        decision = raw if isinstance(raw, SupervisorTurnDecision) else SupervisorTurnDecision.model_validate(raw)
        return decision, resolved_model

    @staticmethod
    def _normalize_url(target_url: str) -> str:
        url = (target_url or "").strip()
        if not url:
            return "https://example.com"
        return url if url.startswith(("http://", "https://")) else f"https://{url}"

    def preview_plan(
        self,
        target_url: str,
        dom_summary: Optional[str] = None,
        objectives: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Generate a turn-1 checklist preview from the live DOM without launching a full swarm run."""
        memory = PlannerMemory()
        decision, resolved_model = self.decide_next_turn(
            target_url=target_url,
            objectives=objectives or [],
            memory=memory,
            personas_summary="Methodical QA Explorer (use safe synthetic data)",
            live_dom=dom_summary or "No live DOM available",
            coverage_summary={"total_discovered": 0, "total_tested": 0, "untested_samples": []},
            turn_number=1,
            max_turns=60,
            last_observation="Initial plan preview requested.",
        )
        if decision.checklist_updates:
            memory.apply_updates(decision.checklist_updates)
        gen_by = f"langchain:{resolved_model}" if resolved_model else "langchain"
        return memory.to_test_plan_dict(self._normalize_url(target_url), generated_by=gen_by)
