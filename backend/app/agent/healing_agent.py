from __future__ import annotations

import hashlib
import logging
import re
import time
from typing import Any, Literal, Optional, TypedDict

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.prompts import ChatPromptTemplate
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from ..browser.browser_tools import BrowserToolkit
from ..services.llm_service import invoke_with_model_fallback, resolve_chat_model

logger = logging.getLogger(__name__)


class BrokenLocatorContext(BaseModel):
    """Context supplied to HealingAgent for synthesizing resilient replacement selectors."""

    failure_id: Optional[str] = None
    failed_selector: str
    action_description: Optional[str] = None
    element_role: Optional[str] = None
    accessible_name: Optional[str] = None
    element_text: Optional[str] = None
    dom_excerpt: Optional[str] = None
    blocking_overlay: Optional[str] = None
    target_url: str = ""
    error_message: Optional[str] = None
    repo_id: Optional[str] = None
    code_context: Optional[str] = None
    target_test_file: Optional[str] = None
    suspected_source_file: Optional[str] = None


class FrameworkPatch(BaseModel):
    """Framework-specific healed locator and drop-in test code snippet."""

    framework: Literal["playwright", "cypress", "selenium"]
    healed_selector: str
    code_snippet: str
    explanation: str


class HealingSuggestion(BaseModel):
    """Synthesized semantic self-healing patch across Playwright, Cypress, and Selenium."""

    failure_id: str
    failed_selector: str
    primary_healed_locator: str
    locator_strategy: str = "aria_role"
    confidence: float = Field(..., ge=0.0, le=1.0)
    rationale: str
    playwright: FrameworkPatch
    cypress: FrameworkPatch
    selenium: FrameworkPatch
    target_test_file: Optional[str] = None
    suspected_source_file: Optional[str] = None


class HealingReport(BaseModel):
    """Consolidated self-healing report for all eligible selector failures."""

    target_url: str = ""
    total_healed: int
    suggestions: list[HealingSuggestion] = Field(default_factory=list)
    generated_by: str = Field("langchain", description="Origin engine identifier")


class HealingGraphState(TypedDict, total=False):
    target_url: str
    repo_id: Optional[str]
    items: list[Any]
    coerced_items: list[BrokenLocatorContext]
    healing_report: HealingReport


class SwarmGraphState(TypedDict, total=False):
    """End-to-end multi-agent LangGraph state connecting all 5 AgentSwarm agents."""

    target_url: str
    repo_id: Optional[str]
    dom_summary: Optional[str]
    dom_snapshot: Optional[str]
    app_context: Optional[str]
    objectives: list[str]
    persona_count: int
    persona_request: Optional[str]
    persona_requests_count: int
    browser_session: Optional[Any]
    max_steps_per_goal: int
    use_live_browser: bool
    record_traces: bool
    run_id: Optional[str]
    stream_id: Optional[str]
    test_plan: dict[str, Any]
    personas: dict[str, Any]
    navigation_results: list[dict[str, Any]]
    raw_failures: list[dict[str, Any]]
    triage_report: dict[str, Any]
    healing_candidates: list[dict[str, Any]]
    needs_healing: bool
    healing_report: dict[str, Any]
    current_agent: str
    next_agent: str
    supervisor_phase: str
    current_goal_index: int
    current_goal: Optional[dict[str, Any]]
    assigned_persona: Optional[dict[str, Any]]
    healed_locator_hint: Optional[str]
    is_retry_dispatch: bool
    failed_step_number: Optional[int]
    goal_retries: dict[str, int]
    max_heal_retries_per_goal: int
    pending_failures: list[dict[str, Any]]
    last_goal_result: Optional[dict[str, Any]]
    last_goal_failures: list[dict[str, Any]]
    last_triage_diagnoses: list[dict[str, Any]]
    last_healing_suggestions: list[dict[str, Any]]
    supervisor_history: list[str]
    planner_memory: dict[str, Any]
    max_turns: int
    max_duration_seconds: int
    run_started_at: float
    turns_used: int
    consecutive_dedup_skips: int
    total_dedup_exhaustions: int
    final_recheck_active: bool
    final_recheck_done: bool
    recheck_target_id: Optional[str]
    last_observation: str
    coverage_summary: dict[str, Any]


class HealingAgent:
    """
    Model-agnostic self-healing locator synthesis agent powered by LangChain & LangGraph.

    Synthesizes accessible ARIA locators (`getByRole`/`getByLabel`/`getByText`) and explicitly waits
    for blocking overlays (`#intro-overlay` / dialogs) to clear rather than silently skipping hidden targets.
    """

    SYSTEM_PROMPT = (
        "You are the Self-Healing Locator Agent for AgentSwarm. Synthesize resilient, "
        "semantic ARIA-based locators (preferring getByRole / getByLabel / getByText) that survive CSS changes.\n"
        "STRICT SAFETY RULE: NEVER emit 'skip if not visible', 'if (await ...isVisible())', or swallowed '.catch()' blocks. "
        "If an overlay such as #intro-overlay may block interaction, explicitly wait for it to become hidden/detached "
        "(e.g. await page.locator('#intro-overlay').waitFor({{ state: 'hidden', timeout: 10000 }})) before interacting, "
        "so failures surface loudly instead of skipping."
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
            temperature=0.1,
        )
        self._prompt = ChatPromptTemplate.from_messages(
            [
                ("system", self.SYSTEM_PROMPT),
                (
                    "human",
                    "Failure ID: {failure_id}\n"
                    "Target URL: {target_url}\n"
                    "Broken Selector: {failed_selector}\n"
                    "Blocking Overlay: {blocking_overlay}\n"
                    "Action Description: {action_description}\n"
                    "Element Role Hint: {element_role}\n"
                    "Accessible Name Hint: {accessible_name}\n"
                    "Element Text Hint: {element_text}\n"
                    "Error Message: {error_message}\n"
                    "Repository RAG Context:\n{code_context}\n"
                    "DOM Excerpt:\n{dom_excerpt}\n",
                ),
            ]
        )
        self._chain = (self._prompt | self._llm.with_structured_output(HealingSuggestion)) if self._llm else None
        self._graph = self.build_healing_graph()

    @staticmethod
    def _coerce_context(context: BrokenLocatorContext | dict[str, Any], index: int = 1) -> BrokenLocatorContext:
        ctx = context.model_copy() if isinstance(context, BrokenLocatorContext) else BrokenLocatorContext.model_validate(context)
        if not ctx.failure_id:
            ctx.failure_id = f"HEAL-{index:03d}"
        return ctx

    @staticmethod
    def _has_overlay_context(ctx: BrokenLocatorContext) -> Optional[str]:
        if ctx.blocking_overlay:
            return ctx.blocking_overlay
        hay = f"{ctx.dom_excerpt or ''} {ctx.error_message or ''} {ctx.failed_selector}".lower()
        if "intro-overlay" in hay or "intro overlay" in hay:
            return "#intro-overlay"
        return None

    @classmethod
    def _enforce_no_silent_skip(cls, suggestion: HealingSuggestion, ctx: BrokenLocatorContext) -> HealingSuggestion:
        """Guarantee healed patches NEVER silently skip hidden buttons when blocking overlays may be present."""
        overlay = cls._has_overlay_context(ctx)
        forbidden = ("skip if", "if (await", ".isvisible())", ".catch(() =>", "pass  # skip")

        def _clean_pw(code: str, selector: str) -> str:
            low = code.lower()
            cleaned = code
            if any(tok in low for tok in forbidden):
                cleaned = (
                    f"const target = {selector if selector.startswith('page.') else f'page.{selector}'};\n"
                    f"await target.waitFor({{ state: 'visible', timeout: 9000 }});\n"
                    f"await target.click();"
                )
            if overlay and "waitFor" not in cleaned and overlay not in cleaned:
                cleaned = f"await page.locator('{overlay}').waitFor({{ state: 'hidden', timeout: 10000 }});\n" + cleaned
            elif overlay and "hidden" not in cleaned:
                cleaned = f"await page.locator('{overlay}').waitFor({{ state: 'hidden', timeout: 10000 }});\n" + cleaned
            return cleaned

        def _clean_cy(code: str, selector: str) -> str:
            low = code.lower()
            cleaned = f"{selector}.should('be.visible').click();" if any(t in low for t in forbidden) else code
            if overlay and overlay not in cleaned:
                cleaned = f"cy.get('{overlay}', {{ timeout: 10000 }}).should('not.be.visible');\n" + cleaned
            return cleaned

        def _clean_sel(code: str, selector: str) -> str:
            low = code.lower()
            cleaned = (
                f"target = WebDriverWait(driver, 9).until(EC.element_to_be_clickable(({selector})))\ntarget.click()"
                if any(t in low for t in forbidden)
                else code
            )
            if overlay and overlay not in cleaned:
                ov_id = overlay.lstrip("#")
                cleaned = (
                    f"WebDriverWait(driver, 10).until(EC.invisibility_of_element_located((By.ID, '{ov_id}')))\n"
                    + cleaned
                )
            return cleaned

        return suggestion.model_copy(
            update={
                "playwright": suggestion.playwright.model_copy(
                    update={"code_snippet": _clean_pw(suggestion.playwright.code_snippet, suggestion.playwright.healed_selector)}
                ),
                "cypress": suggestion.cypress.model_copy(
                    update={"code_snippet": _clean_cy(suggestion.cypress.code_snippet, suggestion.cypress.healed_selector)}
                ),
                "selenium": suggestion.selenium.model_copy(
                    update={"code_snippet": _clean_sel(suggestion.selenium.code_snippet, suggestion.selenium.healed_selector)}
                ),
            }
        )

    def _invoke_chain(self, ctx: BrokenLocatorContext) -> HealingSuggestion:
        prompt_input = {
            "failure_id": ctx.failure_id or "HEAL-001",
            "target_url": ctx.target_url,
            "failed_selector": ctx.failed_selector,
            "blocking_overlay": ctx.blocking_overlay or "None",
            "action_description": ctx.action_description or "Interact with UI element",
            "element_role": ctx.element_role or "N/A",
            "accessible_name": ctx.accessible_name or "N/A",
            "element_text": ctx.element_text or "N/A",
            "error_message": ctx.error_message or "N/A",
            "code_context": (ctx.code_context or "None")[:2200],
            "dom_excerpt": (ctx.dom_excerpt or "N/A")[:2500],
        }
        result, _ = invoke_with_model_fallback(
            self._prompt,
            HealingSuggestion,
            prompt_input,
            primary_chain=self._chain,
            provider=self._provider,
            model_name=self._model_name,
            api_key=self._api_key,
            temperature=0.1,
            allow_fallback=not self._custom_llm_injected,
        )
        if not isinstance(result, HealingSuggestion):
            result = HealingSuggestion.model_validate(result)
        result.failure_id = ctx.failure_id or result.failure_id
        result.failed_selector = ctx.failed_selector
        result.target_test_file = result.target_test_file or ctx.target_test_file
        result.suspected_source_file = result.suspected_source_file or ctx.suspected_source_file
        return self._enforce_no_silent_skip(result, ctx)

    @staticmethod
    def _enrich_context_with_rag(ctx: BrokenLocatorContext, repo_id: Optional[str] = None) -> BrokenLocatorContext:
        effective_repo = ctx.repo_id or repo_id
        if not effective_repo or ctx.code_context:
            return ctx
        try:
            from ..services.repository_service import get_repository_service

            repo_svc = get_repository_service()
            code_diag = repo_svc.diagnose_failure(repo_id=effective_repo, evidence=ctx, top_k=5)
            if code_diag.retrieved_chunks:
                ctx.repo_id = effective_repo
                ctx.code_context = repo_svc.format_diagnosis_for_prompt(code_diag)
                ctx.target_test_file = ctx.target_test_file or code_diag.target_test_file
                ctx.suspected_source_file = ctx.suspected_source_file or code_diag.suspected_source_file
                ctx.element_role = ctx.element_role or code_diag.inferred_aria_role
                ctx.accessible_name = ctx.accessible_name or code_diag.inferred_accessible_name
        except Exception as exc:
            logger.debug("[HealingAgent] Optional RAG enrichment skipped: %s", exc)
        return ctx

    def _node_parse_dom_context(self, state: HealingGraphState) -> dict[str, Any]:
        target_url = state.get("target_url", "")
        repo_id = state.get("repo_id")
        coerced: list[BrokenLocatorContext] = []
        for idx, raw in enumerate(state.get("items") or [], start=1):
            ctx = self._coerce_context(raw, index=idx)
            if target_url and not ctx.target_url:
                ctx.target_url = target_url
            ctx = self._enrich_context_with_rag(ctx, repo_id=repo_id)
            if ctx.dom_excerpt and (not ctx.element_role or not ctx.accessible_name):
                role, name, _ = self._infer_target_from_dom(ctx)
                ctx.element_role = ctx.element_role or role
                ctx.accessible_name = ctx.accessible_name or name
            coerced.append(ctx)
        return {"coerced_items": coerced}

    def _node_synthesize_patches(self, state: HealingGraphState) -> dict[str, Any]:
        target_url = state.get("target_url", "")
        suggestions: list[HealingSuggestion] = []
        used_llm = False
        for ctx in state.get("coerced_items") or []:
            if self._chain:
                try:
                    suggestions.append(self._invoke_chain(ctx))
                    used_llm = True
                    continue
                except Exception as exc:
                    logger.warning("[HealingAgent] Item %s LangChain synthesis failed, using fallback: %s", ctx.failure_id, exc)
            suggestions.append(self._synthesize_deterministically(ctx))
        return {
            "healing_report": HealingReport(
                target_url=target_url,
                total_healed=len(suggestions),
                suggestions=suggestions,
                generated_by="langchain" if used_llm else "deterministic_fallback",
            )
        }

    def build_healing_graph(self):
        builder = StateGraph(HealingGraphState)
        builder.add_node("parse_dom_context", self._node_parse_dom_context)
        builder.add_node("synthesize_patches", self._node_synthesize_patches)
        builder.add_edge(START, "parse_dom_context")
        builder.add_edge("parse_dom_context", "synthesize_patches")
        builder.add_edge("synthesize_patches", END)
        return builder.compile()

    def heal_locator(self, context: BrokenLocatorContext | dict[str, Any]) -> HealingSuggestion:
        return self._graph.invoke({"items": [context], "target_url": ""})["healing_report"].suggestions[0]

    @staticmethod
    def _infer_target_from_dom(ctx: BrokenLocatorContext) -> tuple[str, str, str]:
        role = (ctx.element_role or "").strip().lower()
        name = (ctx.accessible_name or ctx.element_text or "").strip()
        html_tag = "button"

        if ctx.dom_excerpt and "<" in ctx.dom_excerpt:
            elements = BrowserToolkit.extract_interactive_elements(ctx.dom_excerpt)
            if elements:
                hint_tokens = set(
                    re.findall(r"[a-z0-9]+", f"{ctx.failed_selector} {ctx.action_description or ''} {ctx.element_text or ''}".lower())
                ) - {"btn", "button", "cta", "v1", "v2", "input", "legacy", "the", "and", "click"}
                best = max(
                    elements,
                    key=lambda el: (
                        sum(1 for tok in hint_tokens if tok in f"{el.accessible_name} {el.text} {el.placeholder} {el.element_id} {el.tag}".lower())
                        + (1 if (el.accessible_name or el.text) else 0)
                    ),
                )
                html_tag = best.tag if best.tag in ("button", "a", "input", "select", "textarea") else "button"
                role = role or best.role
                name = name or best.accessible_name or best.text or best.placeholder

        if not role:
            desc_low = f"{ctx.failed_selector} {ctx.action_description or ''}".lower()
            role, html_tag = (
                ("textbox", "input") if any(t in desc_low for t in ("email", "password", "input", "fill", "search"))
                else (("link", "a") if any(t in desc_low for t in ("link", "href", "navigate")) else ("button", "button"))
            )
        elif role == "link":
            html_tag = "a"
        elif role in ("textbox", "combobox"):
            html_tag = "input"

        if not name:
            if ctx.action_description:
                name = re.sub(r"^(click|press|fill|submit|trigger|open)\s+(the\s+)?", "", ctx.action_description.strip(), flags=re.I)[:40].strip() or "Submit"
            else:
                tokens = [t for t in re.findall(r"[a-z]+", ctx.failed_selector.lower()) if t not in ("btn", "button", "cta", "v1", "v2", "legacy", "el", "id")]
                name = " ".join(tokens).title() or "Continue"
        return role, name, html_tag

    def _synthesize_deterministically(self, ctx: BrokenLocatorContext) -> HealingSuggestion:
        role, accessible_name, html_tag = self._infer_target_from_dom(ctx)
        safe_regex = re.sub(r"[/\\^$*+?.()|[\]{}]", "", accessible_name).strip().lower() or "submit"
        escaped_xpath = accessible_name.replace("'", "")

        pw_locator = f"page.getByRole('{role}', {{ name: /{safe_regex}/i }})"
        pw_action = (
            f"const target = {pw_locator};\n"
            "await target.waitFor({ state: 'visible', timeout: 9000 });\n"
            + ("await target.fill('...');" if role == "textbox" else "await target.click();")
        )
        cy_locator = f"cy.findByRole('{role}', {{ name: /{safe_regex}/i }})"
        cy_action = f"{cy_locator}.should('be.visible')." + ("type('...');" if role == "textbox" else "click();")
        sel_xpath = (
            f"//input[contains(@aria-label, '{escaped_xpath}') or contains(@placeholder, '{escaped_xpath}')]"
            if html_tag == "input"
            else f"//{html_tag}[contains(., '{escaped_xpath}') or contains(@aria-label, '{escaped_xpath}')]"
        )
        sel_locator = f'By.XPATH, "{sel_xpath}"'
        sel_snippet = (
            f'element = WebDriverWait(driver, 9).until(EC.element_to_be_clickable((By.XPATH, "{sel_xpath}")))\n'
            + ("element.send_keys('...')" if role == "textbox" else "element.click()")
        )

        suggestion = HealingSuggestion(
            failure_id=ctx.failure_id or "HEAL-001",
            failed_selector=ctx.failed_selector,
            primary_healed_locator=pw_locator,
            locator_strategy="aria_role",
            confidence=0.94 if ctx.dom_excerpt else 0.86,
            rationale=(
                f"Replaced brittle selector '{ctx.failed_selector}' with accessible ARIA locator "
                f"and strict explicit visibility wait (never silently skips blocked targets)."
            ),
            playwright=FrameworkPatch(
                framework="playwright",
                healed_selector=pw_locator,
                code_snippet=pw_action,
                explanation="Uses Playwright ARIA role locator with explicit 9s visibility wait (fails loudly if blocked).",
            ),
            cypress=FrameworkPatch(
                framework="cypress",
                healed_selector=cy_locator,
                code_snippet=cy_action,
                explanation="Uses Cypress Testing Library ARIA role query with visibility assertion.",
            ),
            selenium=FrameworkPatch(
                framework="selenium",
                healed_selector=sel_locator,
                code_snippet=sel_snippet,
                explanation="Uses WebDriverWait clickable wait with accessible XPath matcher.",
            ),
            target_test_file=ctx.target_test_file,
            suspected_source_file=ctx.suspected_source_file,
        )
        return self._enforce_no_silent_skip(suggestion, ctx)

    def heal_batch(
        self,
        items: list[BrokenLocatorContext | dict[str, Any]],
        target_url: str = "",
        repo_id: Optional[str] = None,
    ) -> HealingReport:
        return self._graph.invoke({"items": items, "target_url": target_url, "repo_id": repo_id})["healing_report"]

    def run_node(self, state: dict[str, Any]) -> dict[str, Any]:
        target_url = state.get("target_url", "")
        repo_id = state.get("repo_id")
        candidates: list[Any] = list(state.get("healing_candidates") or [])
        if not candidates and state.get("triage_report") and state.get("raw_failures"):
            diagnoses = state["triage_report"].get("diagnoses", []) if isinstance(state["triage_report"], dict) else []
            heal_ids = {d.get("failure_id") for d in diagnoses if isinstance(d, dict) and d.get("needs_healing")}
            for raw in state["raw_failures"]:
                if isinstance(raw, dict) and raw.get("failed_selector") and (not heal_ids or raw.get("failure_id") in heal_ids):
                    candidates.append(raw)
        report = self.heal_batch(candidates, target_url=target_url, repo_id=repo_id)
        new_report = report.model_dump()
        new_suggestions: list[dict[str, Any]] = list(new_report.get("suggestions") or [])
        prior_report = state.get("healing_report") or {}
        if isinstance(prior_report, dict) and prior_report.get("suggestions"):
            by_id: dict[str, dict[str, Any]] = {}
            for sug in prior_report.get("suggestions") or []:
                if isinstance(sug, dict):
                    by_id[str(sug.get("failure_id") or len(by_id))] = sug
            for sug in new_suggestions:
                if isinstance(sug, dict):
                    by_id[str(sug.get("failure_id") or len(by_id))] = sug
            merged_suggestions = list(by_id.values())
            merged_report = {
                **new_report,
                "total_healed": len(merged_suggestions),
                "suggestions": merged_suggestions,
            }
        else:
            merged_report = new_report
        return {
            "healing_report": merged_report,
            "last_healing_suggestions": new_suggestions,
            "healing_candidates": [],
            "current_agent": "healing",
        }


def healing_node(state: dict[str, Any]) -> dict[str, Any]:
    return HealingAgent().run_node(state)


def build_swarm_graph(
    llm: Optional[BaseChatModel] = None,
    provider: Optional[str] = None,
    model_name: Optional[str] = None,
    api_key: Optional[str] = None,
    *,
    planner_agent: Optional[Any] = None,
    persona_agent: Optional[Any] = None,
    navigator_agent: Optional[Any] = None,
    triage_agent: Optional[Any] = None,
    healing_agent: Optional[Any] = None,
):
    """
    Build and compile the Hub-and-Spoke AgentSwarm LangGraph workflow:
    planner_supervisor (Team Lead) dispatches persona, navigator, triage, and healing as subagents
    with bounded closed-loop self-healing verification (max_heal_retries_per_goal = 1).
    """
    from ..browser.trace_manager import get_stream_manager
    from .navigator_agent import NavigatorAgent
    from .persona_agent import PersonaAgent
    from .planner_agent import ChecklistItem, PlannerAgent, PlannerMemory
    from .triage_agent import TriageAgent

    planner = planner_agent or PlannerAgent(api_key=api_key, model_name=model_name, provider=provider, llm=llm)
    persona = persona_agent or PersonaAgent(api_key=api_key, model_name=model_name, provider=provider, llm=llm)
    navigator = navigator_agent or NavigatorAgent()
    triage = triage_agent or TriageAgent(api_key=api_key, model_name=model_name, provider=provider, llm=llm)
    healing = healing_agent or HealingAgent(api_key=api_key, model_name=model_name, provider=provider, llm=llm)

    def _goal_id(goal: Optional[dict[str, Any]], idx: int = 0) -> str:
        if isinstance(goal, dict):
            return str(goal.get("goal_id") or goal.get("scenario_id") or f"GOAL-{idx + 1:02d}")
        return f"GOAL-{idx + 1:02d}"

    def _pick_persona_for_goal(goal: dict[str, Any], goal_idx: int, personas_dict: dict[str, Any]) -> Optional[dict[str, Any]]:
        p_list = [p for p in (personas_dict.get("personas") or []) if isinstance(p, dict)]
        if not p_list:
            return None
        gid = _goal_id(goal, goal_idx)
        for p in p_list:
            targets = p.get("target_scenarios") or []
            if gid in targets:
                return p
        return p_list[goal_idx % len(p_list)]

    def _merge_raw_failures(existing: list[dict[str, Any]], incoming: list[dict[str, Any]]) -> list[dict[str, Any]]:
        merged: list[dict[str, Any]] = []
        seen: dict[str, int] = {}
        for item in [*existing, *incoming]:
            if not isinstance(item, dict):
                continue
            fid = str(item.get("failure_id") or "")
            if fid and fid in seen:
                merged[seen[fid]] = item
            else:
                if fid:
                    seen[fid] = len(merged)
                merged.append(item)
        return merged

    def _emit_stage_output(stage_name: str, out: dict[str, Any], stream_mgr: Optional[Any], stream_id: Optional[str]) -> None:
        if not stream_mgr or not stream_id or not isinstance(out, dict):
            return
        if stage_name == "persona" and out.get("personas"):
            pr = out["personas"]
            p_list = pr.get("personas") or []
            stream_mgr.update_partial(stream_id, "personas", pr)
            stream_mgr.push_log(stream_id, "Persona Agent", f"Synthesized {len(p_list)} persona(s) via {pr.get('generated_by', 'agent')}.", status="success")
        elif stage_name == "navigator" and out.get("navigation_results") is not None:
            nav = out["navigation_results"]
            stream_mgr.update_partial(stream_id, "navigation_results", nav)
            last_res = out.get("last_goal_result") or {}
            if isinstance(last_res, dict) and last_res.get("scenario_id"):
                st = str(last_res.get("overall_status") or "failed")
                if st != "passed":
                    stream_mgr.push_log(
                        stream_id,
                        "Navigator",
                        f"Finished {last_res['scenario_id']}: {st.upper()}.",
                        status="warning",
                    )
        elif stage_name == "triage" and out.get("triage_report"):
            tr = out["triage_report"]
            stream_mgr.update_partial(stream_id, "triage_report", tr)
            diags = out.get("last_triage_diagnoses") or tr.get("diagnoses") or []
            stream_mgr.push_log(
                stream_id,
                "Triage Agent",
                f"Triaged {len(diags)} failure(s) ({len(out.get('healing_candidates') or [])} healing candidate(s)).",
                status="info" if diags else "success",
            )
        elif stage_name == "healing" and out.get("healing_report"):
            hr = out["healing_report"]
            stream_mgr.update_partial(stream_id, "healing_report", hr)
            new_sugs = out.get("last_healing_suggestions") or hr.get("suggestions") or []
            stream_mgr.push_log(stream_id, "Healing Agent", f"Synthesized {len(new_sugs)} locator patch(es).", status="success")

    def _wrap_subagent(stage_name: str, stage_idx: int, phase_after: str, start_msg: str, fn):
        def _wrapped(state: SwarmGraphState) -> dict[str, Any]:
            stream_id = state.get("stream_id")
            stream_mgr = get_stream_manager() if stream_id else None
            if stream_mgr and stream_id:
                stream_mgr.update_stage(stream_id, stage_name, start_msg, stage_index=stage_idx)
                if stage_name != "navigator":
                    stream_mgr.push_log(stream_id, f"{stage_name.title()} Agent", start_msg, status="info")
            out = dict(fn(state) or {})
            out["supervisor_phase"] = phase_after
            _emit_stage_output(stage_name, out, stream_mgr, stream_id)
            return out

        return _wrapped

    def _format_personas_summary(personas_dict: dict[str, Any]) -> str:
        p_list = [p for p in (personas_dict.get("personas") or []) if isinstance(p, dict)]
        if not p_list:
            return ""
        lines: list[str] = []
        for p in p_list[:4]:
            synth = p.get("synthetic_data") or {}
            lines.append(
                f"{p.get('name', 'QA')} ({p.get('role', 'QA')}, risk={p.get('risk_focus', '')}, data={str(synth)[:120]})"
            )
        return " | ".join(lines)

    def _summarize_goal_result(res_dict: dict[str, Any]) -> str:
        gid = str(res_dict.get("scenario_id") or "TASK")
        st = str(res_dict.get("overall_status") or "failed").upper()
        steps = res_dict.get("steps") or []
        parts: list[str] = []
        for s in steps:
            if not isinstance(s, dict):
                continue
            act = s.get("action") or {}
            desc = str(act.get("description") or act.get("action_type") or "step")
            sst = str(s.get("status") or "").upper()
            chg = ""
            if s.get("dom_changed") is True:
                chg = ", DOM changed"
            elif s.get("dom_changed") is False:
                chg = ", DOM unchanged"
            err = f", err={str(s.get('error_message'))[:100]}" if s.get("error_message") else ""
            parts.append(f"[{sst}{chg}{err}] {desc}")
        reason = str(res_dict.get("completion_reason") or "").strip()
        summary = f"{gid} -> {st}"
        if parts:
            summary += ": " + " ; ".join(parts)
        elif reason:
            summary += f": {reason[:240]}"
        return summary

    def _extract_goal_elements(goal_or_actions: Any) -> list[dict[str, Any]]:
        if isinstance(goal_or_actions, dict):
            raw_items = goal_or_actions.get("steps") or []
        elif isinstance(goal_or_actions, list):
            raw_items = goal_or_actions
        else:
            raw_items = []
        extracted: list[dict[str, Any]] = []
        for item in raw_items:
            d = item.model_dump() if hasattr(item, "model_dump") else (dict(item) if isinstance(item, dict) else {})
            name = (d.get("target_hint") or d.get("name") or "").strip()
            if not name:
                continue
            extracted.append(
                {
                    "role": d.get("role") or ("textbox" if d.get("action") == "fill" else "button"),
                    "name": name,
                    "nth": d.get("nth"),
                }
            )
        return extracted

    def _defer_failed_task(
        memory: PlannerMemory,
        session: Optional[Any],
        gid: str,
        goal: Optional[dict[str, Any]],
        reason: str,
        *,
        actions_override: Optional[list[Any]] = None,
    ) -> None:
        clean_reason = (reason or "exhausted").strip()[:160]
        item = next((c for c in memory.checklist if c.id == gid), None)
        if item and item.status != "done":
            memory.apply_updates(
                [
                    ChecklistItem(
                        id=gid,
                        title=item.title,
                        status="failed",
                        result_note=f"Exhausted (deferred for final re-check): {clean_reason}"[:200],
                    )
                ]
            )
        elements = _extract_goal_elements(actions_override if actions_override is not None else goal)
        if session is not None and hasattr(session, "mark_element_exhausted"):
            for el in elements:
                session.mark_element_exhausted(el.get("role"), el.get("name"), el.get("nth"))
        if gid in memory.permanently_failed:
            return
        if any(d.get("task_id") == gid for d in memory.deferred_failures):
            return
        steps_copy = []
        if actions_override is not None:
            steps_copy = [a.model_dump() if hasattr(a, "model_dump") else dict(a) for a in actions_override]
        elif isinstance(goal, dict):
            steps_copy = [s.model_dump() if hasattr(s, "model_dump") else dict(s) for s in (goal.get("steps") or []) if isinstance(s, (dict,)) or hasattr(s, "model_dump")]
        memory.deferred_failures.append(
            {
                "task_id": gid,
                "title": (item.title if item else (goal.get("title") if isinstance(goal, dict) else gid)) or gid,
                "reason": clean_reason,
                "elements": elements,
                "steps": steps_copy,
            }
        )

    def _mark_permanently_failed(
        memory: PlannerMemory,
        session: Optional[Any],
        gid: str,
        goal: Optional[dict[str, Any]],
        reason: str,
        *,
        elements_override: Optional[list[dict[str, Any]]] = None,
    ) -> None:
        clean_reason = (reason or "failed final re-check").strip()[:160]
        item = next((c for c in memory.checklist if c.id == gid), None)
        if item:
            memory.apply_updates(
                [
                    ChecklistItem(
                        id=gid,
                        title=item.title,
                        status="failed",
                        result_note=f"Permanently failed after final re-check: {clean_reason}"[:200],
                    )
                ]
            )
        if gid not in memory.permanently_failed:
            memory.permanently_failed.append(gid)
        deferred_match = next((d for d in memory.deferred_failures if d.get("task_id") == gid), None)
        memory.deferred_failures = [d for d in memory.deferred_failures if d.get("task_id") != gid]
        elements = (
            elements_override
            if elements_override is not None
            else ((deferred_match.get("elements") if deferred_match else None) or _extract_goal_elements(goal))
        )
        if session is not None and hasattr(session, "mark_element_permanently_failed"):
            for el in elements:
                session.mark_element_permanently_failed(el.get("role"), el.get("name"), el.get("nth"))

    def _failure_retry_key(gid: str, failures: list[dict[str, Any]], fallback_step: Optional[int] = None) -> tuple[str, Optional[int]]:
        if failures and isinstance(failures[0], dict):
            sel = str(failures[0].get("failed_selector") or "").strip().lower()
            raw_step = failures[0].get("step_number")
            step_num = int(raw_step) if isinstance(raw_step, int) and not isinstance(raw_step, bool) and raw_step >= 1 else fallback_step
            return (f"{gid}:{sel}" if sel else gid, step_num)
        return (gid, fallback_step)

    def _run_react_turn(
        state: SwarmGraphState,
        memory: PlannerMemory,
        personas_dict: dict[str, Any],
        raw_failures: list[dict[str, Any]],
        history: list[str],
        stream_mgr: Optional[Any],
        stream_id: Optional[str],
        *,
        turns_used: int,
        dedup_skips: int,
        last_observation: str,
        final_recheck_active: Optional[bool] = None,
        final_recheck_done: Optional[bool] = None,
        total_dedup_exhaustions: Optional[int] = None,
    ) -> dict[str, Any]:
        target_url = str(state.get("target_url") or "")
        max_turns = int(state.get("max_turns") or 60)
        max_duration_seconds = int(state.get("max_duration_seconds") or 600)
        run_started_at = float(state.get("run_started_at") or time.monotonic())
        session = state.get("browser_session")
        recheck_active = bool(state.get("final_recheck_active")) if final_recheck_active is None else bool(final_recheck_active)
        recheck_done = bool(state.get("final_recheck_done")) if final_recheck_done is None else bool(final_recheck_done)
        dedup_exhaustions = int(state.get("total_dedup_exhaustions") or 0) if total_dedup_exhaustions is None else int(total_dedup_exhaustions)

        def _base_tracking_fields() -> dict[str, Any]:
            return {
                "final_recheck_active": recheck_active,
                "final_recheck_done": recheck_done,
                "total_dedup_exhaustions": dedup_exhaustions,
            }

        def _build_recheck_observation() -> str:
            items = [
                f"{d.get('task_id')}: {d.get('title')} ({d.get('reason')})"
                for d in memory.deferred_failures
            ]
            return (
                "FINAL RE-CHECK PASS: Main test pass is complete. Retry each deferred/exhausted failed item ONCE now: "
                + "; ".join(items)
                + ". If it fails again, it will be permanently marked failed and the run will stop."
            )

        def _refresh_live_state() -> tuple[str, str, dict[str, Any]]:
            if session is not None and hasattr(session, "observe"):
                live_state, dom_text, _ = session.observe(force_refresh=True)
                d_hash = str(live_state.get("dom_hash") or "")
                cov = session.get_coverage_summary() if hasattr(session, "get_coverage_summary") else {}
            else:
                dom_text = str(state.get("dom_summary") or state.get("dom_snapshot") or "")
                d_hash = str(target_url)
                cov = dict(state.get("coverage_summary") or {})
            for url in (cov.get("visited_urls") or []):
                clean_u = str(url or "").strip()
                if clean_u and clean_u not in memory.visited_urls:
                    memory.visited_urls.append(clean_u)
            return dom_text, d_hash, cov

        def _enter_final_recheck_state() -> None:
            nonlocal recheck_active, last_observation
            recheck_active = True
            memory.executed_signatures = []
            if session is not None and hasattr(session, "unlock_exhausted_for_final_recheck"):
                session.unlock_exhausted_for_final_recheck()
            ids = ", ".join(str(d.get("task_id") or "TASK") for d in memory.deferred_failures)
            recheck_log = (
                f"Main test pass complete. Starting 1 final end-of-run re-check for "
                f"{len(memory.deferred_failures)} exhausted/failed item(s): {ids}"
            )
            memory.append_log(recheck_log)
            history.append("supervisor:start_final_recheck")
            last_observation = _build_recheck_observation()
            if stream_mgr and stream_id:
                stream_mgr.push_log(stream_id, "Planner Supervisor", recheck_log, status="warning")

        def _finish(
            summary_msg: str,
            resolved_model: Optional[str] = None,
            *,
            allow_final_recheck: bool = True,
        ) -> dict[str, Any]:
            nonlocal recheck_active, recheck_done, last_observation
            user_stopped = bool(stream_mgr and stream_id and stream_mgr.is_stop_requested(stream_id))
            timed_out = bool(max_duration_seconds > 0 and (time.monotonic() - run_started_at) >= max_duration_seconds)
            if (
                allow_final_recheck
                and not recheck_active
                and not recheck_done
                and bool(memory.deferred_failures)
                and not user_stopped
                and not timed_out
                and turns_used < max_turns
            ):
                _enter_final_recheck_state()
                return _run_react_turn(
                    state,
                    memory,
                    personas_dict,
                    raw_failures,
                    history,
                    stream_mgr,
                    stream_id,
                    turns_used=turns_used,
                    dedup_skips=0,
                    last_observation=last_observation,
                    final_recheck_active=True,
                    final_recheck_done=False,
                    total_dedup_exhaustions=dedup_exhaustions,
                )

            gen_by = f"langchain:{resolved_model}" if resolved_model else "langchain"
            tp_dict = memory.to_test_plan_dict(target_url, generated_by=gen_by, summary_override=summary_msg)
            if raw_failures and not state.get("triage_report"):
                history.append("supervisor->triage:prefilled_failures")
                if stream_mgr and stream_id:
                    stream_mgr.update_partial(stream_id, "test_plan", tp_dict)
                    stream_mgr.push_log(
                        stream_id,
                        "Planner Supervisor",
                        f"Sending {len(raw_failures)} pre-supplied failure(s) to Triage Agent.",
                        status="info",
                    )
                return {
                    "test_plan": tp_dict,
                    "planner_memory": memory.model_dump(),
                    "turns_used": turns_used,
                    "consecutive_dedup_skips": dedup_skips,
                    "last_observation": last_observation,
                    "run_started_at": run_started_at,
                    "is_retry_dispatch": False,
                    "failed_step_number": None,
                    "current_goal": None,
                    "assigned_persona": None,
                    "healed_locator_hint": None,
                    "raw_failures": raw_failures,
                    "pending_failures": list(raw_failures),
                    "next_agent": "triage",
                    "supervisor_history": history,
                    "current_agent": "planner_supervisor",
                    **_base_tracking_fields(),
                }
            if stream_mgr and stream_id:
                stream_mgr.update_partial(stream_id, "test_plan", tp_dict)
                stream_mgr.push_log(stream_id, "Planner Supervisor", summary_msg, status="success")
            history.append("supervisor->finish")
            return {
                "test_plan": tp_dict,
                "planner_memory": memory.model_dump(),
                "turns_used": turns_used,
                "consecutive_dedup_skips": dedup_skips,
                "last_observation": last_observation,
                "run_started_at": run_started_at,
                "is_retry_dispatch": False,
                "failed_step_number": None,
                "current_goal": None,
                "assigned_persona": None,
                "healed_locator_hint": None,
                "raw_failures": raw_failures,
                "pending_failures": [],
                "supervisor_phase": "done",
                "next_agent": "finish",
                "supervisor_history": history,
                "current_agent": "planner_supervisor",
                **_base_tracking_fields(),
            }

        if stream_mgr and stream_id and stream_mgr.is_stop_requested(stream_id):
            return _finish("Stopped by user request. Wrapping up swarm run cleanly.", allow_final_recheck=False)

        if max_duration_seconds > 0 and (time.monotonic() - run_started_at) >= max_duration_seconds:
            return _finish(f"Reached max duration ({max_duration_seconds}s). Wrapping up swarm run.", allow_final_recheck=False)

        if turns_used >= max_turns:
            return _finish(f"Reached max {max_turns} ReAct turns. Wrapping up swarm run.", allow_final_recheck=False)

        live_dom, dom_hash, coverage = _refresh_live_state()

        personas_summary = _format_personas_summary(personas_dict)
        persona_requests_count = int(state.get("persona_requests_count") or 0)
        resolved_model: Optional[str] = None

        for _dedup_attempt in range(8):
            next_turn_num = turns_used + 1
            if stream_mgr and stream_id:
                stream_mgr.update_stage(
                    stream_id,
                    "planner",
                    f"Planner Supervisor ReAct turn {next_turn_num}/{max_turns}...",
                    stage_index=0,
                )
            decision = None
            last_exc: Optional[Exception] = None
            for _llm_attempt in range(2):
                try:
                    decision, resolved_model = planner.decide_next_turn(
                        target_url=target_url,
                        objectives=list(state.get("objectives") or []),
                        memory=memory,
                        personas_summary=personas_summary,
                        live_dom=live_dom,
                        coverage_summary=coverage,
                        turn_number=next_turn_num,
                        max_turns=max_turns,
                        last_observation=last_observation,
                    )
                    last_exc = None
                    break
                except Exception as exc:
                    last_exc = exc
                    if _llm_attempt == 0:
                        warn_msg = f"Planner Supervisor turn {next_turn_num} transient error (retrying once): {str(exc)[:140]}"
                        if stream_mgr and stream_id:
                            stream_mgr.push_log(stream_id, "Planner Supervisor", warn_msg, status="warning")
            if last_exc is not None or decision is None:
                msg = f"Planner Supervisor ReAct turn failed: {str(last_exc)[:180]}"
                if stream_mgr and stream_id:
                    stream_mgr.push_log(stream_id, "Planner Supervisor", msg, status="error")
                memory.discovered_issues.append(msg)
                return _finish(msg, allow_final_recheck=False)

            turns_used += 1
            if decision.checklist_updates:
                memory.apply_updates(decision.checklist_updates)

            tp_dict = memory.to_test_plan_dict(
                target_url,
                generated_by=f"langchain:{resolved_model}" if resolved_model else "langchain",
            )
            if stream_mgr and stream_id:
                stream_mgr.update_partial(stream_id, "test_plan", tp_dict)

            if decision.decision == "request_persona":
                if persona_requests_count < 8:
                    brief = (
                        decision.persona_brief
                        or decision.thought
                        or "Create synthetic persona for visible form/workflow"
                    ).strip()
                    persona_requests_count += 1
                    history.append(f"supervisor->persona:turn{turns_used}")
                    if stream_mgr and stream_id:
                        stream_mgr.push_log(
                            stream_id,
                            "Planner Supervisor",
                            f"Turn {turns_used}/{max_turns} -> Persona Agent: Requesting persona for: {brief[:200]}",
                            status="info",
                        )
                    return {
                        "test_plan": tp_dict,
                        "planner_memory": memory.model_dump(),
                        "coverage_summary": coverage,
                        "turns_used": turns_used,
                        "consecutive_dedup_skips": dedup_skips,
                        "last_observation": last_observation,
                        "run_started_at": run_started_at,
                        "is_retry_dispatch": False,
                        "failed_step_number": None,
                        "persona_request": brief,
                        "persona_requests_count": persona_requests_count,
                        "next_agent": "persona",
                        "supervisor_history": history,
                        "current_agent": "planner_supervisor",
                        **_base_tracking_fields(),
                    }
                limit_msg = "Persona request limit reached; act directly using existing personas or synthetic inputs."
                memory.append_log(limit_msg)
                last_observation = limit_msg
                continue

            if decision.decision == "finish" or not decision.actions:
                if stream_mgr and stream_id:
                    thought_preview = (decision.thought or "").strip()[:180]
                    if thought_preview:
                        stream_mgr.push_log(
                            stream_id,
                            "Planner Supervisor",
                            f"Turn {turns_used}/{max_turns} Thought: {thought_preview}",
                            status="info",
                        )
                if recheck_active:
                    for rem in list(memory.deferred_failures):
                        rem_id = str(rem.get("task_id") or "TASK")
                        _mark_permanently_failed(
                            memory,
                            session,
                            rem_id,
                            None,
                            str(rem.get("reason") or "not retried during final re-check"),
                            elements_override=rem.get("elements"),
                        )
                    recheck_active = False
                    recheck_done = True
                    done_msg = decision.completion_summary or "Final re-check pass finished. Wrapping up swarm run."
                    return _finish(done_msg, resolved_model=resolved_model, allow_final_recheck=False)
                done_msg = decision.completion_summary or "All planned checks completed. Wrapping up swarm run."
                return _finish(done_msg, resolved_model=resolved_model, allow_final_recheck=True)

            dom_sig = hashlib.md5(dom_hash.encode("utf-8", errors="ignore")).hexdigest()[:12] if dom_hash else "empty"
            filtered_actions: list[dict[str, Any]] = []
            new_sigs: list[str] = []
            for act in decision.actions:
                sig = f"{act.action}|{act.role or ''}|{(act.target_hint or '').strip().lower()}|{act.nth if act.nth is not None else ''}|{dom_sig}"
                if sig in memory.executed_signatures or sig in new_sigs:
                    continue
                new_sigs.append(sig)
                filtered_actions.append(act.model_dump())

            if not filtered_actions:
                dedup_skips += 1
                untested_samples = coverage.get("untested_samples") or []
                untested_hint = (
                    " Remaining untested: " + ", ".join(str(x) for x in untested_samples)
                    if untested_samples
                    else ""
                )
                if dedup_skips == 1:
                    warn = (
                        "Skipped duplicate action(s) already executed on unchanged DOM (attempt 1/2). "
                        f"Pick an [UNTESTED] control or finish.{untested_hint}"
                    )
                    memory.append_log(warn)
                    last_observation = warn
                    if turns_used >= max_turns:
                        return _finish("Reached max turns after duplicate action.", resolved_model=resolved_model, allow_final_recheck=False)
                    continue

                if recheck_active:
                    for rem in list(memory.deferred_failures):
                        rem_id = str(rem.get("task_id") or "TASK")
                        _mark_permanently_failed(
                            memory,
                            session,
                            rem_id,
                            None,
                            str(rem.get("reason") or "duplicate action during final re-check"),
                            elements_override=rem.get("elements"),
                        )
                    recheck_active = False
                    recheck_done = True
                    return _finish(
                        "Final re-check hit duplicate action; stopping cleanly.",
                        resolved_model=resolved_model,
                        allow_final_recheck=False,
                    )

                stuck_tid = (decision.active_task_id or f"T{turns_used}").strip() or f"T{turns_used}"
                if session is not None:
                    stuck_item = next((c for c in memory.checklist if c.id == stuck_tid), None)
                    if not stuck_item or stuck_item.status != "done":
                        _defer_failed_task(
                            memory,
                            session,
                            stuck_tid,
                            None,
                            "Duplicate action on unchanged DOM (2 attempts)",
                            actions_override=decision.actions,
                        )
                    else:
                        for el in _extract_goal_elements(decision.actions):
                            if hasattr(session, "mark_element_exhausted"):
                                session.mark_element_exhausted(el.get("role"), el.get("name"), el.get("nth"))
                    live_dom, dom_hash, coverage = _refresh_live_state()
                    untested_samples = coverage.get("untested_samples") or []
                    untested_hint = (
                        " Remaining untested: " + ", ".join(str(x) for x in untested_samples)
                        if untested_samples
                        else ""
                    )

                dedup_exhaustions += 1
                if untested_samples and dedup_exhaustions < 8 and turns_used < max_turns:
                    exhaust_msg = (
                        f"Skipped duplicate action(s) (attempt 2/2) — marked stuck control(s) exhausted "
                        f"for {stuck_tid} and continuing to remaining untested controls.{untested_hint}"
                    )
                    memory.append_log(exhaust_msg)
                    last_observation = exhaust_msg
                    dedup_skips = 0
                    if stream_mgr and stream_id:
                        stream_mgr.push_log(stream_id, "Planner Supervisor", exhaust_msg, status="warning")
                    continue

                if session is None and dedup_skips == 2 and turns_used < max_turns:
                    pivot_msg = (
                        "Skipped duplicate action(s) already executed on unchanged DOM (attempt 2/2). "
                        "Marked stuck action exhausted — pivot to a DIFFERENT control on the next turn or finish."
                    )
                    memory.append_log(pivot_msg)
                    last_observation = pivot_msg
                    continue

                return _finish(
                    "No remaining untested controls after exhausting duplicate actions.",
                    resolved_model=resolved_model,
                    allow_final_recheck=True,
                )

            dedup_skips = 0
            memory.executed_signatures.extend(new_sigs)
            task_id = (decision.active_task_id or f"T{turns_used}").strip() or f"T{turns_used}"
            task_title = next((c.title for c in memory.checklist if c.id == task_id), f"ReAct Turn {turns_used}")
            goal = {
                "goal_id": task_id,
                "title": task_title,
                "objective": decision.thought or task_title,
                "category": "e2e",
                "priority": "high",
                "success_criteria": f"Complete {len(filtered_actions)} action(s) cleanly and report observed outcome.",
                "steps": filtered_actions,
            }
            assigned = _pick_persona_for_goal(goal, turns_used - 1, personas_dict)
            pname = assigned.get("name", "") if isinstance(assigned, dict) else ""
            persona_tag = f"(Persona: {pname}) " if pname else ""
            history.append(f"supervisor->navigator:{task_id}:turn{turns_used}")
            if stream_mgr and stream_id:
                action_preview = "; ".join(
                    f"{i}) {a['action']} {a.get('target_hint') or a.get('input_value') or a.get('description', '')}"
                    + (f" [nth={a['nth']}]" if a.get("nth") is not None else "")
                    for i, a in enumerate(filtered_actions, start=1)
                )
                thought_short = (decision.thought or "").strip()[:140]
                stream_mgr.push_log(
                    stream_id,
                    "Planner Supervisor",
                    f"Turn {turns_used}/{max_turns} {persona_tag}-> Navigator [{task_id}: {task_title}]: {thought_short} | Plan ({len(filtered_actions)}): {action_preview[:240]}",
                    status="info",
                )
            return {
                "test_plan": tp_dict,
                "planner_memory": memory.model_dump(),
                "coverage_summary": coverage,
                "turns_used": turns_used,
                "consecutive_dedup_skips": dedup_skips,
                "last_observation": last_observation,
                "run_started_at": run_started_at,
                "is_retry_dispatch": False,
                "failed_step_number": None,
                "persona_requests_count": persona_requests_count,
                "current_goal_index": turns_used - 1,
                "current_goal": goal,
                "assigned_persona": assigned,
                "healed_locator_hint": None,
                "raw_failures": raw_failures,
                "pending_failures": [],
                "next_agent": "navigator",
                "supervisor_history": history,
                "current_agent": "planner_supervisor",
                **_base_tracking_fields(),
            }

        return _finish("Completed ReAct loop without new unique actions.", resolved_model=resolved_model, allow_final_recheck=True)

    def _planner_supervisor(state: SwarmGraphState) -> dict[str, Any]:
        stream_id = state.get("stream_id")
        stream_mgr = get_stream_manager() if stream_id else None
        phase = str(state.get("supervisor_phase") or "init")
        history = list(state.get("supervisor_history") or [])
        personas_dict = state.get("personas") or {}
        if hasattr(personas_dict, "model_dump"):
            personas_dict = personas_dict.model_dump()
        raw_failures = list(state.get("raw_failures") or [])
        idx = int(state.get("current_goal_index", 0))
        retries = dict(state.get("goal_retries") or {})
        max_retries = int(state.get("max_heal_retries_per_goal", 1))
        memory = PlannerMemory.model_validate(state.get("planner_memory") or {})
        turns_used = int(state.get("turns_used") or 0)
        dedup_skips = int(state.get("consecutive_dedup_skips") or 0)
        last_observation = str(state.get("last_observation") or "")
        session = state.get("browser_session")
        recheck_active = bool(state.get("final_recheck_active"))
        recheck_done = bool(state.get("final_recheck_done"))
        dedup_exhaustions = int(state.get("total_dedup_exhaustions") or 0)
        max_turns = int(state.get("max_turns") or 60)

        if phase in ("", "init"):
            return _run_react_turn(
                state, memory, personas_dict, raw_failures, history, stream_mgr, stream_id,
                turns_used=turns_used, dedup_skips=dedup_skips, last_observation=last_observation,
            )

        if phase == "personas_ready":
            p_list = [p for p in (personas_dict.get("personas") or []) if isinstance(p, dict)]
            if p_list:
                summary_parts = [
                    f"{p.get('name', 'QA')} (data={str(p.get('synthetic_data') or {})[:120]})"
                    for p in p_list[-2:]
                ]
                note = "PersonaAgent created: " + " | ".join(summary_parts) + ". Now execute the form/workflow using this persona."
            else:
                note = "PersonaAgent returned no personas; proceed directly with safe synthetic inputs."
            memory.append_log(note)
            return _run_react_turn(
                state, memory, personas_dict, raw_failures, history, stream_mgr, stream_id,
                turns_used=turns_used, dedup_skips=dedup_skips, last_observation=note,
            )

        if phase == "navigated":
            goal = state.get("current_goal") or {}
            gid = _goal_id(goal, idx)
            last_res = state.get("last_goal_result") or {}
            last_failures = list(state.get("last_goal_failures") or [])
            merged_failures = _merge_raw_failures(raw_failures, last_failures)
            obs = _summarize_goal_result(last_res) if isinstance(last_res, dict) and last_res else f"{gid} completed."
            memory.append_log(obs)
            last_observation = obs
            was_retry = bool(state.get("is_retry_dispatch"))
            retry_key, fail_step = _failure_retry_key(gid, last_failures)

            if recheck_active:
                deferred_match = next((d for d in memory.deferred_failures if d.get("task_id") == gid), None)
                if deferred_match is None and memory.deferred_failures:
                    deferred_match = memory.deferred_failures[0]
                matched_id = str(deferred_match.get("task_id") or gid) if deferred_match else gid
                matched_elements = deferred_match.get("elements") if deferred_match else None
                if not last_failures:
                    memory.deferred_failures = [d for d in memory.deferred_failures if d.get("task_id") != matched_id]
                    item = next((c for c in memory.checklist if c.id == matched_id), None)
                    if item:
                        memory.apply_updates(
                            [ChecklistItem(id=matched_id, title=item.title, status="done", result_note="Passed on final end-of-run re-check")]
                        )
                    if session is not None and hasattr(session, "record_tested_element"):
                        for el in (matched_elements or _extract_goal_elements(goal)):
                            session.record_tested_element(el.get("role"), el.get("name"), el.get("nth"))
                    history.append(f"supervisor:final_recheck_passed:{matched_id}")
                    memory.append_log(f"{matched_id} PASSED on final end-of-run re-check.")
                    if stream_mgr and stream_id:
                        stream_mgr.push_log(stream_id, "Planner Supervisor", f"{matched_id} PASSED on final end-of-run re-check.", status="success")
                else:
                    _mark_permanently_failed(memory, session, matched_id, goal, obs, elements_override=matched_elements)
                    history.append(f"supervisor:final_recheck_failed:{matched_id}")
                    memory.append_log(f"{matched_id} PERMANENTLY FAILED on final end-of-run re-check.")
                    if stream_mgr and stream_id:
                        stream_mgr.push_log(stream_id, "Planner Supervisor", f"{matched_id} FAILED again on final re-check — permanently failed.", status="error")

                if not memory.deferred_failures or turns_used >= max_turns:
                    recheck_active = False
                    recheck_done = True
                    target_url = str(state.get("target_url") or "")
                    summary_msg = (
                        f"Final re-check pass complete. "
                        f"Permanently failed: {', '.join(memory.permanently_failed) if memory.permanently_failed else 'none'}."
                    )
                    tp_dict = memory.to_test_plan_dict(target_url, generated_by="langchain", summary_override=summary_msg)
                    if stream_mgr and stream_id:
                        stream_mgr.update_partial(stream_id, "test_plan", tp_dict)
                        stream_mgr.push_log(stream_id, "Planner Supervisor", summary_msg, status="success")
                    history.append("supervisor->finish")
                    return {
                        "test_plan": tp_dict,
                        "planner_memory": memory.model_dump(),
                        "raw_failures": merged_failures,
                        "pending_failures": [],
                        "is_retry_dispatch": False,
                        "failed_step_number": None,
                        "current_goal": None,
                        "assigned_persona": None,
                        "healed_locator_hint": None,
                        "last_observation": summary_msg,
                        "supervisor_phase": "done",
                        "next_agent": "finish",
                        "supervisor_history": history,
                        "current_agent": "planner_supervisor",
                        "final_recheck_active": False,
                        "final_recheck_done": True,
                        "total_dedup_exhaustions": dedup_exhaustions,
                    }

                rem_list = "; ".join(f"{d.get('task_id')}: {d.get('title')}" for d in memory.deferred_failures)
                next_note = (
                    f"{matched_id} final re-check complete. "
                    f"Continue FINAL RE-CHECK PASS — retry remaining deferred item(s) ONCE now: {rem_list}."
                )
                return _run_react_turn(
                    {**state, "raw_failures": merged_failures, "is_retry_dispatch": False, "failed_step_number": None},
                    memory, personas_dict, merged_failures, history, stream_mgr, stream_id,
                    turns_used=turns_used, dedup_skips=0, last_observation=next_note,
                    final_recheck_active=True, final_recheck_done=False, total_dedup_exhaustions=dedup_exhaustions,
                )

            if last_failures and retries.get(retry_key, 0) < max_retries:
                err_preview = str((last_failures[0] or {}).get("error_message") or "failure")[:120]
                memory.discovered_issues.append(f"{gid}: {err_preview}")
                history.append(f"supervisor->triage:{gid}")
                if stream_mgr and stream_id:
                    stream_mgr.push_log(
                        stream_id,
                        "Planner Supervisor",
                        f"{gid} failed — extracted {len(last_failures)} failure log(s) for Triage Agent.",
                        status="warning",
                    )
                return {
                    "planner_memory": memory.model_dump(),
                    "last_observation": last_observation,
                    "is_retry_dispatch": False,
                    "failed_step_number": fail_step,
                    "raw_failures": merged_failures,
                    "pending_failures": last_failures,
                    "next_agent": "triage",
                    "supervisor_history": history,
                    "current_agent": "planner_supervisor",
                    "final_recheck_active": recheck_active,
                    "final_recheck_done": recheck_done,
                    "total_dedup_exhaustions": dedup_exhaustions,
                }
            if last_failures:
                attempts_done = retries.get(retry_key, 0) + 1
                _defer_failed_task(
                    memory,
                    session,
                    gid,
                    goal,
                    f"Failed after {attempts_done} attempts: {obs[:120]}",
                )
                last_observation = (
                    f"{obs} | NOTE: {gid} exhausted after {attempts_done} attempts and deferred for "
                    f"1 final re-check at end of run. Mark {gid} as 'failed' in checklist_updates "
                    "and move on to a DIFFERENT [UNTESTED] control now."
                )
                memory.append_log(f"{gid} exhausted ({attempts_done} attempts); deferred for final re-check, moving to next untested control.")
            elif was_retry:
                history.append(f"supervisor:verified_heal:{gid}")
                memory.append_log(f"{gid} healed retry VERIFIED PASSED.")
                if stream_mgr and stream_id:
                    stream_mgr.push_log(stream_id, "Planner Supervisor", f"{gid} healed retry VERIFIED PASSED.", status="success")
            return _run_react_turn(
                {**state, "raw_failures": merged_failures, "is_retry_dispatch": False, "failed_step_number": None},
                memory, personas_dict, merged_failures, history, stream_mgr, stream_id,
                turns_used=turns_used, dedup_skips=dedup_skips, last_observation=last_observation,
            )

        if phase == "triaged":
            candidates = list(state.get("healing_candidates") or [])
            last_diags = list(state.get("last_triage_diagnoses") or [])
            goal = state.get("current_goal")
            gid = _goal_id(goal, idx)
            retry_key, fail_step = _failure_retry_key(
                gid,
                list(state.get("last_goal_failures") or []),
                fallback_step=state.get("failed_step_number"),
            )
            if candidates:
                history.append(f"supervisor->healing:{gid if goal else 'prefilled'}")
                if stream_mgr and stream_id:
                    stream_mgr.push_log(
                        stream_id,
                        "Planner Supervisor",
                        f"Routing {len(candidates)} selector drift candidate(s) to Healing Agent.",
                        status="info",
                    )
                return {
                    "planner_memory": memory.model_dump(),
                    "failed_step_number": fail_step,
                    "next_agent": "healing",
                    "supervisor_history": history,
                    "current_agent": "planner_supervisor",
                    "final_recheck_active": recheck_active,
                    "final_recheck_done": recheck_done,
                    "total_dedup_exhaustions": dedup_exhaustions,
                }
            should_overlay_retry = bool(goal) and retries.get(retry_key, 0) < max_retries and any(
                isinstance(d, dict) and (d.get("category") == "OVERLAY_BLOCKING" or d.get("recommended_next_agent") == "retry_verification")
                for d in last_diags
            )
            if should_overlay_retry:
                retries[retry_key] = retries.get(retry_key, 0) + 1
                history.append(f"supervisor->navigator_retry:{gid}:overlay")
                if stream_mgr and stream_id:
                    stream_mgr.push_log(stream_id, "Planner Supervisor", f"Dispatching {gid} overlay-clear verification retry to Navigator.", status="info")
                return {
                    "planner_memory": memory.model_dump(),
                    "goal_retries": retries,
                    "is_retry_dispatch": True,
                    "failed_step_number": fail_step,
                    "healed_locator_hint": "OVERLAY_DISMISS:blocking_overlay",
                    "next_agent": "navigator",
                    "supervisor_history": history,
                    "current_agent": "planner_supervisor",
                    "final_recheck_active": recheck_active,
                    "final_recheck_done": recheck_done,
                    "total_dedup_exhaustions": dedup_exhaustions,
                }
            if not goal:
                history.append("supervisor->finish")
                return {
                    "planner_memory": memory.model_dump(),
                    "supervisor_phase": "done",
                    "next_agent": "finish",
                    "supervisor_history": history,
                    "current_agent": "planner_supervisor",
                    "final_recheck_active": recheck_active,
                    "final_recheck_done": recheck_done,
                    "total_dedup_exhaustions": dedup_exhaustions,
                }
            diag_summary = ", ".join(str(d.get("category") or "ERROR") for d in last_diags if isinstance(d, dict))
            _defer_failed_task(memory, session, gid, goal, f"Triage: {diag_summary or 'non-healable failure'}")
            note = (
                f"Triage verdict for {gid}: {diag_summary or 'non-healable failure'}. "
                f"{gid} marked exhausted & deferred for 1 final re-check at end of run. "
                "Move to a DIFFERENT [UNTESTED] control now."
            )
            memory.append_log(note)
            return _run_react_turn(
                state, memory, personas_dict, raw_failures, history, stream_mgr, stream_id,
                turns_used=turns_used, dedup_skips=dedup_skips, last_observation=note,
            )

        if phase == "healed":
            last_sugs = list(state.get("last_healing_suggestions") or [])
            goal = state.get("current_goal")
            gid = _goal_id(goal, idx)
            retry_key, fail_step = _failure_retry_key(
                gid,
                list(state.get("last_goal_failures") or []),
                fallback_step=state.get("failed_step_number"),
            )
            if goal and last_sugs and retries.get(retry_key, 0) < max_retries:
                retries[retry_key] = retries.get(retry_key, 0) + 1
                hint = str(last_sugs[0].get("primary_healed_locator") or "")
                history.append(f"supervisor->navigator_retry:{gid}:{hint}")
                if stream_mgr and stream_id:
                    stream_mgr.push_log(stream_id, "Planner Supervisor", f"Dispatching {gid} healed-locator retry ({hint}) to Navigator.", status="info")
                return {
                    "planner_memory": memory.model_dump(),
                    "goal_retries": retries,
                    "is_retry_dispatch": True,
                    "failed_step_number": fail_step,
                    "healed_locator_hint": hint,
                    "next_agent": "navigator",
                    "supervisor_history": history,
                    "current_agent": "planner_supervisor",
                    "final_recheck_active": recheck_active,
                    "final_recheck_done": recheck_done,
                    "total_dedup_exhaustions": dedup_exhaustions,
                }
            if not goal:
                history.append("supervisor->finish")
                return {
                    "planner_memory": memory.model_dump(),
                    "supervisor_phase": "done",
                    "next_agent": "finish",
                    "supervisor_history": history,
                    "current_agent": "planner_supervisor",
                    "final_recheck_active": recheck_active,
                    "final_recheck_done": recheck_done,
                    "total_dedup_exhaustions": dedup_exhaustions,
                }
            _defer_failed_task(memory, session, gid, goal, "Healing finished without retry")
            note = (
                f"Healing finished for {gid} without retry. "
                f"{gid} marked exhausted & deferred for 1 final re-check at end of run. "
                "Move to a DIFFERENT [UNTESTED] control now."
            )
            memory.append_log(note)
            return _run_react_turn(
                state, memory, personas_dict, raw_failures, history, stream_mgr, stream_id,
                turns_used=turns_used, dedup_skips=dedup_skips, last_observation=note,
            )

        return _run_react_turn(
            state, memory, personas_dict, raw_failures, history, stream_mgr, stream_id,
            turns_used=turns_used, dedup_skips=dedup_skips, last_observation=last_observation,
        )

    def _route_from_supervisor(state: SwarmGraphState) -> str:
        target = str(state.get("next_agent") or "finish")
        return target if target in ("persona", "navigator", "triage", "healing") else "finish"

    builder = StateGraph(SwarmGraphState)
    builder.add_node("planner_supervisor", _planner_supervisor)
    builder.add_node("persona", _wrap_subagent("persona", 1, "personas_ready", "Persona Agent synthesizing QA test personas...", persona.run_node))
    builder.add_node("navigator", _wrap_subagent("navigator", 2, "navigated", "Navigator Agent executing assigned goal...", navigator.run_node))
    builder.add_node("triage", _wrap_subagent("triage", 3, "triaged", "Triage Agent analyzing extracted failure logs...", triage.run_node))
    builder.add_node("healing", _wrap_subagent("healing", 4, "healed", "Healing Agent synthesizing resilient ARIA locators...", healing.run_node))

    builder.add_edge(START, "planner_supervisor")
    builder.add_conditional_edges(
        "planner_supervisor",
        _route_from_supervisor,
        {
            "persona": "persona",
            "navigator": "navigator",
            "triage": "triage",
            "healing": "healing",
            "finish": END,
        },
    )
    builder.add_edge("persona", "planner_supervisor")
    builder.add_edge("navigator", "planner_supervisor")
    builder.add_edge("triage", "planner_supervisor")
    builder.add_edge("healing", "planner_supervisor")
    return builder.compile()
