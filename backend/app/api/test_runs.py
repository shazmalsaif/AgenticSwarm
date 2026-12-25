from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from ..agent.healing_agent import BrokenLocatorContext, HealingAgent, build_swarm_graph
from ..database.models import User
from ..dependencies import require_current_user, require_current_user_media
from ..services.llm_service import list_available_models
from ..services.persistence_service import get_persistence_service
from ..services.repository_service import get_repository_service
from ..browser.playwright_runner import (
    BrowserSession,
    PlaywrightRunConfig,
    PlaywrightRunner,
    _has_playwright_chromium,
)
from ..browser.trace_manager import get_stream_manager, get_trace_manager
from .findings import record_finding_from_run
from .projects import get_user_project

router = APIRouter(prefix="/api/test-runs", tags=["Test Runs"])
logger = logging.getLogger(__name__)

MAX_CONCURRENT_RUNS = max(1, int(os.getenv("MAX_CONCURRENT_RUNS", "3")))
_SWARM_RUN_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENT_RUNS)

TestRunStatus = Literal["passed", "healed", "failed"]


class TestRunCreateRequest(BaseModel):
    """Payload to launch an end-to-end LangGraph multi-agent test run."""

    project_id: Optional[str] = Field(None, description="Target project ID")
    repo_id: Optional[str] = Field(None, description="Optional connected repository ID for Hybrid Code RAG")
    target_url: Optional[str] = Field(None, description="Override URL; defaults to project target_url when omitted")
    dom_summary: Optional[str] = Field(None, description="Optional DOM or route summary for planning")
    dom_snapshot: Optional[str] = Field(None, description="Optional HTML snapshot for navigation and ARIA healing")
    objectives: list[str] = Field(default_factory=list, description="Explicit QA objectives")
    persona_count: int = Field(3, ge=1, le=8, description="Number of synthetic QA personas")
    max_turns: int = Field(60, ge=1, le=250, description="Max ReAct Supervisor reasoning turns")
    max_duration_seconds: int = Field(600, ge=30, le=1800, description="Max wall-clock duration safety ceiling in seconds")
    raw_failures: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Optional captured runtime failures to triage and heal during this run",
    )
    provider: Optional[str] = Field(None, description="Optional LangChain provider override (bedrock, google_genai, openai, openrouter, deterministic)")
    model_name: Optional[str] = Field(None, description="Optional LangChain model override")
    use_live_browser: bool = Field(True, description="Fetch live site DOM and run Playwright browser")
    record_traces: bool = Field(True, description="Record execution traces and visual step frames")
    stream_id: Optional[str] = Field(None, description="Client stream ID for live SSE frame streaming")


class QuickHealRequest(BaseModel):
    """Standalone request payload to synthesize resilient locators for a broken selector."""

    failed_selector: str = Field(..., min_length=1)
    action_description: Optional[str] = None
    element_role: Optional[str] = None
    accessible_name: Optional[str] = None
    element_text: Optional[str] = None
    dom_excerpt: Optional[str] = None
    target_url: str = ""
    error_message: Optional[str] = None
    provider: Optional[str] = None
    model_name: Optional[str] = None


class TestRunResponse(BaseModel):
    """Complete execution artifact produced by the 5-agent LangGraph swarm."""

    id: str
    project_id: Optional[str] = None
    target_url: str
    status: TestRunStatus
    provider: Optional[str] = None
    model_name: Optional[str] = None
    scenarios_count: int
    personas_count: int
    failures_count: int
    healed_count: int
    finding_ids: list[str] = Field(default_factory=list)
    test_plan: dict[str, Any] = Field(default_factory=dict)
    personas: dict[str, Any] = Field(default_factory=dict)
    navigation_results: list[dict[str, Any]] = Field(default_factory=list)
    trace_artifacts: list[dict[str, Any]] = Field(default_factory=list)
    video_urls: list[str] = Field(default_factory=list)
    triage_report: dict[str, Any] = Field(default_factory=dict)
    healing_report: Optional[dict[str, Any]] = None
    has_media: bool = False
    executive_summary: str = ""
    coverage_summary: dict[str, Any] = Field(default_factory=dict)
    steps_summary: dict[str, int] = Field(default_factory=dict)
    task_results: list[dict[str, Any]] = Field(default_factory=list)
    config_snapshot: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class TestRunStartResponse(BaseModel):
    """Immediate response returned when a swarm run is queued asynchronously."""

    stream_id: str
    status: Literal["running"] = "running"
    target_url: str
    provider: str
    model_name: str


def _build_run_result_summaries(
    *,
    test_plan: dict[str, Any],
    planner_memory: dict[str, Any],
    navigation_results: list[dict[str, Any]],
    coverage_summary: dict[str, Any],
    failures_count: int,
    healed_count: int,
) -> tuple[str, dict[str, int], list[dict[str, Any]]]:
    """Deterministically aggregate step totals, task pass/fail outcomes, and executive summary."""
    nav_by_id: dict[str, dict[str, Any]] = {}
    nav_order: list[str] = []
    total_steps = 0
    passed_steps = 0
    failed_steps = 0
    skipped_steps = 0

    for entry in navigation_results:
        if not isinstance(entry, dict):
            continue
        sid = str(entry.get("scenario_id") or "").strip() or f"TASK-{len(nav_order) + 1}"
        nav_by_id[sid] = entry
        if sid not in nav_order:
            nav_order.append(sid)

    checklist_items: list[dict[str, Any]] = []
    raw_checklist = (planner_memory or {}).get("checklist") if isinstance(planner_memory, dict) else None
    if isinstance(raw_checklist, list) and raw_checklist:
        for item in raw_checklist:
            if isinstance(item, dict) and item.get("id"):
                checklist_items.append(
                    {
                        "id": str(item.get("id")),
                        "title": str(item.get("title") or item.get("id")),
                        "status": str(item.get("status") or "pending").lower(),
                        "result_note": str(item.get("result_note") or "").strip(),
                    }
                )
    else:
        for g in (test_plan.get("goals") or []):
            if isinstance(g, dict) and (g.get("goal_id") or g.get("scenario_id")):
                gid = str(g.get("goal_id") or g.get("scenario_id"))
                checklist_items.append(
                    {
                        "id": gid,
                        "title": str(g.get("title") or gid),
                        "status": str(g.get("status") or "pending").lower(),
                        "result_note": str(g.get("result_note") or g.get("success_criteria") or "").strip(),
                    }
                )

    seen_ids: set[str] = set()
    task_results: list[dict[str, Any]] = []

    def _compact_steps(raw_steps: list[Any]) -> tuple[list[dict[str, Any]], int, int, int]:
        compact: list[dict[str, Any]] = []
        p_cnt = f_cnt = s_cnt = 0
        for s_idx, s in enumerate(raw_steps, start=1):
            if not isinstance(s, dict):
                continue
            act = s.get("action") if isinstance(s.get("action"), dict) else {}
            st = str(s.get("status") or "passed").lower()
            if st == "passed":
                p_cnt += 1
            elif st == "failed":
                f_cnt += 1
            else:
                s_cnt += 1
            compact.append(
                {
                    "step_number": int(s.get("step_number") or s_idx),
                    "action_type": str(act.get("action_type") or "step"),
                    "description": str(act.get("description") or act.get("action_type") or f"Step {s_idx}"),
                    "selector": str(s.get("failed_selector") or act.get("selector") or ""),
                    "status": st,
                    "duration_ms": float(s.get("duration_ms") or 0.0),
                    "current_url": str(s.get("current_url") or ""),
                    "error_message": str(s.get("error_message") or "") or None,
                }
            )
        return compact, p_cnt, f_cnt, s_cnt

    for item in checklist_items:
        gid = item["id"]
        seen_ids.add(gid)
        nav = nav_by_id.get(gid) or {}
        compact, p_cnt, f_cnt, s_cnt = _compact_steps(list(nav.get("steps") or []))
        total_steps += len(compact)
        passed_steps += p_cnt
        failed_steps += f_cnt
        skipped_steps += s_cnt

        raw_status = item["status"]
        if f_cnt > 0 and raw_status != "done":
            eff_status = "failed"
        elif raw_status == "done" or (p_cnt > 0 and f_cnt == 0):
            eff_status = "passed"
        elif raw_status in ("failed", "blocked", "pending", "in_progress"):
            eff_status = raw_status
        else:
            eff_status = "pending"

        note = item["result_note"] or str(nav.get("completion_reason") or "").strip()
        task_results.append(
            {
                "id": gid,
                "title": item["title"] or str(nav.get("scenario_title") or gid),
                "status": eff_status,
                "result_note": note,
                "steps_passed": p_cnt,
                "steps_failed": f_cnt,
                "steps": compact,
            }
        )

    for sid in nav_order:
        if sid in seen_ids:
            continue
        nav = nav_by_id[sid]
        compact, p_cnt, f_cnt, s_cnt = _compact_steps(list(nav.get("steps") or []))
        total_steps += len(compact)
        passed_steps += p_cnt
        failed_steps += f_cnt
        skipped_steps += s_cnt
        nav_status = str(nav.get("overall_status") or "").lower()
        eff_status = "failed" if (f_cnt > 0 or nav_status == "failed") else ("passed" if p_cnt > 0 else (nav_status or "pending"))
        task_results.append(
            {
                "id": sid,
                "title": str(nav.get("scenario_title") or sid),
                "status": eff_status,
                "result_note": str(nav.get("completion_reason") or "").strip(),
                "steps_passed": p_cnt,
                "steps_failed": f_cnt,
                "steps": compact,
            }
        )

    steps_summary = {
        "total_steps": total_steps,
        "passed_steps": passed_steps,
        "failed_steps": failed_steps,
        "skipped_steps": skipped_steps,
    }
    cov_tested = int(coverage_summary.get("total_tested") or 0)
    cov_disc = int(coverage_summary.get("total_discovered") or 0)
    metrics_tail = (
        f"{passed_steps}/{total_steps} steps passed, {failed_steps} failed, "
        f"{cov_tested}/{cov_disc} controls tested, "
        f"{failures_count} finding(s) ({healed_count} healed)."
    )
    planner_sum = str(test_plan.get("summary") or "").strip()
    if planner_sum and not planner_sum.lower().startswith("adaptive react qa plan"):
        executive_summary = f"{planner_sum} | {metrics_tail}"
    else:
        executive_summary = f"Run finished: {metrics_tail}"
    return executive_summary, steps_summary, task_results


def _get_or_404(run_id: str, user_id: int) -> TestRunResponse:
    record = get_persistence_service().get_test_run(run_id, user_id=user_id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Test run '{run_id}' not found")
    return TestRunResponse.model_validate(record)


def _assert_stream_owner(stream_id: str, user_id: int) -> None:
    owner_id = get_stream_manager().get_owner_id(stream_id)
    if owner_id is not None and owner_id != user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Stream '{stream_id}' not found")


def _resolve_target_url(
    project_id: Optional[str],
    explicit_url: Optional[str],
    user_id: Optional[int] = None,
) -> str:
    if explicit_url and explicit_url.strip():
        url = explicit_url.strip()
        return url if url.startswith(("http://", "https://")) else f"https://{url}"
    project = get_user_project(user_id, project_id)
    if project:
        return project.target_url
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Provide a target_url or valid project_id before starting a run.",
    )


def _resolve_model_choice(provider: Optional[str], model_name: Optional[str]) -> tuple[str, str]:
    catalog = list_available_models()
    resolved_provider = (provider or "").strip()
    resolved_model = (model_name or "").strip()

    if resolved_model and not resolved_provider and ":" in resolved_model:
        prefix, rest = resolved_model.split(":", 1)
        resolved_provider = prefix.strip()
        resolved_model = rest.strip()

    if not resolved_provider:
        resolved_provider = str(catalog["default_provider"])
    if not resolved_model:
        resolved_model = str(catalog["default_model"])
    return resolved_provider, resolved_model


def _execute_swarm_run(payload: TestRunCreateRequest, user_id: Optional[int] = None) -> TestRunResponse:
    run_id = f"run-{uuid4().hex[:8]}"
    resolved_url = _resolve_target_url(payload.project_id, payload.target_url, user_id=user_id)
    if payload.repo_id and user_id is not None:
        if get_repository_service().get_repository(payload.repo_id, user_id=user_id) is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Repository '{payload.repo_id}' not found",
            )
    resolved_provider, resolved_model = _resolve_model_choice(payload.provider, payload.model_name)
    stream_mgr = get_stream_manager()

    if payload.stream_id:
        stream_mgr.init_stream(
            payload.stream_id,
            target_url=resolved_url,
            provider=resolved_provider,
            model_name=resolved_model,
            run_id=run_id,
            user_id=user_id,
        )

    acquired = _SWARM_RUN_SEMAPHORE.acquire(blocking=False)
    if not acquired:
        if payload.stream_id:
            stream_mgr.update_stage(
                payload.stream_id,
                "planner",
                f"Queued: waiting for an available browser slot (max {MAX_CONCURRENT_RUNS} concurrent)...",
                stage_index=0,
            )
            stream_mgr.push_log(
                payload.stream_id,
                "System",
                f"All {MAX_CONCURRENT_RUNS} browser slots are busy — queued and waiting cleanly.",
                status="info",
            )
        while not acquired:
            if payload.stream_id and stream_mgr.is_stop_requested(payload.stream_id):
                stream_mgr.complete_stream(
                    payload.stream_id,
                    run_id=run_id,
                    status="failed",
                    message="Run cancelled while waiting in queue.",
                )
                raise RuntimeError("Run cancelled while waiting for browser slot")
            acquired = _SWARM_RUN_SEMAPHORE.acquire(timeout=0.5)

    dom_snapshot = payload.dom_snapshot
    dom_summary = payload.dom_summary
    preflight_failures: list[dict[str, Any]] = []
    use_shared_session = (
        payload.use_live_browser
        and _has_playwright_chromium()
        and "staging.store.nexus" not in resolved_url
    )

    session: Optional[BrowserSession] = None
    try:
        swarm = build_swarm_graph(provider=resolved_provider, model_name=resolved_model)
        initial_state: dict[str, Any] = {
            "target_url": resolved_url,
            "repo_id": payload.repo_id,
            "objectives": list(payload.objectives),
            "persona_count": payload.persona_count,
            "max_turns": payload.max_turns,
            "max_duration_seconds": payload.max_duration_seconds,
            "use_live_browser": payload.use_live_browser,
            "record_traces": payload.record_traces,
            "max_heal_retries_per_goal": 1,
            "run_id": run_id,
            "stream_id": payload.stream_id,
        }
        if payload.raw_failures:
            initial_state["raw_failures"] = [dict(f) for f in payload.raw_failures]

        if use_shared_session:
            session = BrowserSession(
                target_url=resolved_url,
                run_id=run_id,
                stream_id=payload.stream_id,
                config=PlaywrightRunConfig(use_live_browser=True, record_traces=payload.record_traces),
            )
            try:
                session.start()
            except Exception as pre_exc:
                if session.preflight_failure_evidence:
                    preflight_failures.append(session.preflight_failure_evidence)
                else:
                    preflight_failures.append(
                        {
                            "failure_id": "PREFLIGHT-ERR",
                            "scenario_id": "PREFLIGHT",
                            "scenario_title": "Session Pre-Flight",
                            "target_url": resolved_url,
                            "current_url": str(getattr(session.page, "url", "") or "about:blank"),
                            "error_message": str(pre_exc),
                            "blocking_overlay": "#intro-overlay" if "intro-overlay" in str(pre_exc).lower() else None,
                        }
                    )
            if not dom_snapshot and not dom_summary and session.page is not None:
                live_state, compact_dom, _ = session.observe(force_refresh=True)
                dom_snapshot = live_state.get("dom_excerpt")
                dom_summary = compact_dom or dom_snapshot
            initial_state["browser_session"] = session
            if preflight_failures:
                initial_state["raw_failures"] = [*list(initial_state.get("raw_failures") or []), *preflight_failures]
        elif not dom_snapshot and not dom_summary:
            captured = PlaywrightRunner().capture_dom_snapshot(
                target_url=resolved_url,
                use_live_browser=payload.use_live_browser,
                stream_id=payload.stream_id,
            )
            dom_snapshot = captured.get("dom_snapshot")
            dom_summary = captured.get("dom_summary") or dom_snapshot

        initial_state["dom_summary"] = dom_summary or dom_snapshot
        initial_state["dom_snapshot"] = dom_snapshot or dom_summary
        final_state = swarm.invoke(initial_state, config={"recursion_limit": max(300, payload.max_turns * 6)})
    except Exception:
        if payload.stream_id:
            stream_mgr.complete_stream(
                payload.stream_id,
                run_id=run_id,
                status="failed",
                message="AgentSwarm execution failed.",
            )
        raise
    finally:
        if session is not None:
            session.close()
        if acquired:
            _SWARM_RUN_SEMAPHORE.release()

    test_plan = final_state.get("test_plan") or {}
    personas = final_state.get("personas") or {}
    navigation_results = final_state.get("navigation_results") or []
    if session is not None and session.video_url and navigation_results and isinstance(navigation_results[0], dict):
        navigation_results[0]["video_url"] = session.video_url
    triage_report = final_state.get("triage_report") or {}
    healing_report = final_state.get("healing_report")

    raw_failures: list[dict[str, Any]] = list(final_state.get("raw_failures") or [])
    diagnoses: list[dict[str, Any]] = list(triage_report.get("diagnoses") or [])
    diagnoses_by_id = {d.get("failure_id"): d for d in diagnoses if isinstance(d, dict) and d.get("failure_id")}
    suggestions: list[dict[str, Any]] = list((healing_report or {}).get("suggestions") or [])
    suggestions_by_id = {s.get("failure_id"): s for s in suggestions if isinstance(s, dict) and s.get("failure_id")}

    finding_ids: list[str] = []
    for idx, failure in enumerate(raw_failures):
        raw_fid = failure.get("failure_id")
        diag = diagnoses_by_id.get(raw_fid) or (diagnoses[idx] if idx < len(diagnoses) else None)
        fid = (diag or {}).get("failure_id") or raw_fid
        patch = suggestions_by_id.get(fid)
        recorded = record_finding_from_run(
            failure,
            user_id=user_id,
            project_id=payload.project_id,
            repo_id=payload.repo_id,
            test_run_id=run_id,
            diagnosis=diag,
            healing_patch=patch,
        )
        finding_ids.append(recorded.id)

    failures_count = len(raw_failures)
    healed_count = len(suggestions)
    if failures_count == 0:
        run_status: TestRunStatus = "passed"
    elif healed_count > 0 and healed_count == failures_count:
        run_status = "healed"
    else:
        run_status = "failed"

    trace_artifacts = [t.model_dump() for t in get_trace_manager().list_traces(run_id=run_id)]
    video_urls = [
        str(nr["video_url"])
        for nr in navigation_results
        if isinstance(nr, dict) and nr.get("video_url")
    ]
    for ta in trace_artifacts:
        if ta.get("video_url") and ta["video_url"] not in video_urls:
            video_urls.append(str(ta["video_url"]))

    coverage_summary = (
        session.get_coverage_summary()
        if session is not None
        else dict(final_state.get("coverage_summary") or {})
    )
    executive_summary, steps_summary, task_results = _build_run_result_summaries(
        test_plan=test_plan,
        planner_memory=final_state.get("planner_memory") or {},
        navigation_results=navigation_results,
        coverage_summary=coverage_summary,
        failures_count=failures_count,
        healed_count=healed_count,
    )

    if payload.stream_id:
        cov_msg = ""
        if coverage_summary:
            cov_msg = f" • Coverage {coverage_summary.get('total_tested', 0)}/{coverage_summary.get('total_discovered', 0)} controls"
        stream_mgr.complete_stream(
            payload.stream_id,
            run_id=run_id,
            status="completed",
            video_urls=video_urls,
            message=f"Completed run {run_id} ({run_status.upper()}){cov_msg}",
        )

    config_snapshot = payload.model_dump()
    if dom_snapshot and not config_snapshot.get("dom_snapshot"):
        config_snapshot["dom_snapshot"] = dom_snapshot[:12000]

    plan_gen_by = str(test_plan.get("generated_by") or "")
    actual_model = resolved_model
    if plan_gen_by.startswith("langchain:") and ":" in plan_gen_by:
        actual_model = plan_gen_by.split(":", 1)[1].strip() or resolved_model

    run_record = TestRunResponse(
        id=run_id,
        project_id=payload.project_id,
        target_url=resolved_url,
        status=run_status,
        provider=resolved_provider,
        model_name=actual_model,
        scenarios_count=len(task_results) or len(test_plan.get("scenarios") or []),
        personas_count=len(personas.get("personas") or []),
        failures_count=failures_count,
        healed_count=healed_count,
        finding_ids=finding_ids,
        test_plan=test_plan,
        personas=personas,
        navigation_results=navigation_results,
        trace_artifacts=trace_artifacts,
        video_urls=video_urls,
        triage_report=triage_report,
        healing_report=healing_report,
        executive_summary=executive_summary,
        coverage_summary=coverage_summary,
        steps_summary=steps_summary,
        task_results=task_results,
        config_snapshot=config_snapshot,
        created_at=datetime.now(timezone.utc),
    )
    get_persistence_service().save_test_run(run_record, user_id=user_id)
    return run_record


@router.get("/models", summary="List Available AI Models")
def get_available_models(current_user: User = Depends(require_current_user)) -> dict[str, Any]:
    """Return selectable LLM providers and models along with API key readiness."""
    return list_available_models()


@router.post("/stop/{stream_id}", summary="Stop Active AgentSwarm Stream")
def stop_test_run_stream(
    stream_id: str,
    current_user: User = Depends(require_current_user),
) -> dict[str, Any]:
    """Signal a running background swarm stream to wrap up cleanly before its next turn."""
    _assert_stream_owner(stream_id, current_user.id)
    stopped = get_stream_manager().request_stop(stream_id)
    return {"stream_id": stream_id, "stop_requested": stopped}


@router.get("/stream-state/{stream_id}", summary="Get Live Stream State")
def get_live_stream_state(
    stream_id: str,
    current_user: User = Depends(require_current_user),
) -> dict[str, Any]:
    """Poll current stage progress and streamed screenshot frames for an active or completed run."""
    _assert_stream_owner(stream_id, current_user.id)
    state = get_stream_manager().get_state(stream_id)
    if state is None:
        return {
            "stream_id": stream_id,
            "status": "pending",
            "current_stage": "planner",
            "stage_index": 0,
            "stage_message": "Initializing AgentSwarm stream...",
            "frames": [],
            "logs": [],
            "partial_results": {},
            "video_urls": [],
        }
    return state


def _run_swarm_background(payload: TestRunCreateRequest, user_id: Optional[int] = None) -> None:
    try:
        _execute_swarm_run(payload, user_id=user_id)
    except Exception as exc:
        logger.exception("[TestRuns] Background swarm run failed: %s", exc)


@router.get("/stream/{stream_id}", summary="Stream Live Browser Screenshots (SSE)")
async def stream_test_run(
    stream_id: str,
    current_user: User = Depends(require_current_user_media),
):
    """Server-Sent Events endpoint streaming live agent stages and browser step screenshots."""
    _assert_stream_owner(stream_id, current_user.id)

    async def _event_generator():
        stream_mgr = get_stream_manager()
        cursor = 0
        idle_ticks = 0
        while idle_ticks < 2400:  # up to ~600s idle at 0.25s poll
            events, st_status = stream_mgr.get_events_since(stream_id, cursor)
            if events:
                idle_ticks = 0
                for ev in events:
                    cursor += 1
                    ev_type = ev.get("type", "message")
                    payload_json = json.dumps(ev.get("data", {}))
                    yield f"event: {ev_type}\ndata: {payload_json}\n\n"
                    if ev_type == "complete":
                        return
            else:
                if st_status in ("completed", "failed"):
                    return
                idle_ticks += 1
                if idle_ticks % 60 == 0:
                    yield ": keep-alive\n\n"
            await asyncio.sleep(0.25)

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/videos/{filename}", summary="Serve Recorded Browser Video")
def get_recorded_video(
    filename: str,
    current_user: User = Depends(require_current_user_media),
):
    """Serve a Playwright-recorded .webm video artifact owned by the signed-in user."""
    safe_name = Path(filename).name
    owns = get_persistence_service().user_owns_video(current_user.id, safe_name) or get_stream_manager().user_owns_video(
        current_user.id, safe_name
    )
    if not owns:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Video '{safe_name}' not found")
    video_path = get_trace_manager().artifacts_dir / "videos" / safe_name
    if not video_path.exists() or not video_path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Video '{safe_name}' not found")
    return FileResponse(path=str(video_path), media_type="video/webm", filename=safe_name)


@router.get("", response_model=list[TestRunResponse], summary="List Test Runs")
def list_test_runs(
    project_id: Optional[str] = Query(None),
    run_status: Optional[TestRunStatus] = Query(None, alias="status"),
    current_user: User = Depends(require_current_user),
) -> list[TestRunResponse]:
    """List test runs owned by the signed-in user (lightweight, screenshots omitted)."""
    raw_items = get_persistence_service().list_test_runs(
        project_id=project_id,
        status=run_status,
        user_id=current_user.id,
        include_media=False,
    )
    return [TestRunResponse.model_validate(item) for item in raw_items]


@router.post("/start", response_model=TestRunStartResponse, status_code=status.HTTP_202_ACCEPTED, summary="Start AgentSwarm Run Asynchronously")
def start_test_run(
    payload: TestRunCreateRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(require_current_user),
) -> TestRunStartResponse:
    """Queue a LangGraph multi-agent swarm run in the background and return its SSE stream_id."""
    resolved_url = _resolve_target_url(payload.project_id, payload.target_url, user_id=current_user.id)
    if payload.repo_id and get_repository_service().get_repository(payload.repo_id, user_id=current_user.id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Repository '{payload.repo_id}' not found")
    resolved_provider, resolved_model = _resolve_model_choice(payload.provider, payload.model_name)
    stream_id = payload.stream_id or f"stream_{uuid4().hex[:12]}"
    get_stream_manager().init_stream(
        stream_id,
        target_url=resolved_url,
        provider=resolved_provider,
        model_name=resolved_model,
        user_id=current_user.id,
    )
    background_tasks.add_task(
        _run_swarm_background,
        payload.model_copy(update={"stream_id": stream_id}),
        current_user.id,
    )
    return TestRunStartResponse(
        stream_id=stream_id,
        target_url=resolved_url,
        provider=resolved_provider,
        model_name=resolved_model,
    )


@router.post("", response_model=TestRunResponse, status_code=status.HTTP_201_CREATED, summary="Execute AgentSwarm Run")
def create_test_run(
    payload: TestRunCreateRequest,
    current_user: User = Depends(require_current_user),
) -> TestRunResponse:
    """Launch the full LangGraph multi-agent swarm workflow and persist discovered findings."""
    return _execute_swarm_run(payload, user_id=current_user.id)


@router.post("/heal-locator", summary="Synthesize Self-Healing Locator Patches")
def quick_heal_locator(
    payload: QuickHealRequest,
    current_user: User = Depends(require_current_user),
) -> dict[str, Any]:
    """Standalone endpoint invoking HealingAgent to synthesize Playwright, Cypress, and Selenium patches."""
    agent = HealingAgent(provider=payload.provider, model_name=payload.model_name)
    suggestion = agent.heal_locator(
        BrokenLocatorContext(
            failed_selector=payload.failed_selector,
            action_description=payload.action_description,
            element_role=payload.element_role,
            accessible_name=payload.accessible_name,
            element_text=payload.element_text,
            dom_excerpt=payload.dom_excerpt,
            target_url=payload.target_url,
            error_message=payload.error_message,
        )
    )
    return suggestion.model_dump()


@router.get("/{run_id}", response_model=TestRunResponse, summary="Get Test Run")
def get_test_run(
    run_id: str,
    current_user: User = Depends(require_current_user),
) -> TestRunResponse:
    """Retrieve complete results and artifacts (including screenshots) of a specific test run."""
    return _get_or_404(run_id, current_user.id)


@router.post("/{run_id}/rerun", response_model=TestRunResponse, status_code=status.HTTP_201_CREATED, summary="Re-run Test Run")
def rerun_test_run(
    run_id: str,
    current_user: User = Depends(require_current_user),
) -> TestRunResponse:
    """Re-execute an existing test run using its saved configuration."""
    existing = _get_or_404(run_id, current_user.id)
    replay_payload = TestRunCreateRequest.model_validate(existing.config_snapshot)
    return _execute_swarm_run(replay_payload, user_id=current_user.id)


@router.delete("/{run_id}/media", summary="Delete Test Run Screenshots & Videos")
def delete_test_run_media(
    run_id: str,
    current_user: User = Depends(require_current_user),
) -> dict[str, Any]:
    """Strip screenshots, DOM snapshots, and videos from a test run while keeping its report."""
    _get_or_404(run_id, current_user.id)
    result = get_persistence_service().purge_user_media(current_user.id, run_id=run_id)
    return {"test_run_id": run_id, **result}


@router.delete("/{run_id}", summary="Delete Test Run")
def delete_test_run(
    run_id: str,
    current_user: User = Depends(require_current_user),
) -> dict[str, Any]:
    """Delete a test run record, its linked findings, and recorded video files."""
    _get_or_404(run_id, current_user.id)
    get_persistence_service().delete_test_run(run_id, user_id=current_user.id, cascade_findings=True)
    return {"deleted": True, "test_run_id": run_id}
