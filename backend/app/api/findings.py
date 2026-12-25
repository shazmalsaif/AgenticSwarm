from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Optional
from uuid import uuid4

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from ..agent.healing_agent import BrokenLocatorContext, HealingAgent
from ..agent.triage_agent import FailureEvidence, TriageAgent
from ..database.models import User
from ..dependencies import require_current_user
from ..services.persistence_service import get_persistence_service
from ..services.repository_service import get_repository_service

router = APIRouter(prefix="/api/findings", tags=["Findings"])

FindingCategory = Literal[
    "NAVIGATION_MISSING",
    "OVERLAY_BLOCKING",
    "SELECTOR_DRIFT",
    "BACKEND_API_ERROR",
    "NETWORK_TIMEOUT",
    "ASSERTION_FAILURE",
    "CONSOLE_EXCEPTION",
]
FindingSeverity = Literal["critical", "high", "medium", "low"]
FindingStatus = Literal["open", "healed", "acknowledged", "ignored", "resolved"]


class FindingCreateRequest(BaseModel):
    """Payload to ingest failure telemetry, triage root cause, and optionally synthesize locator patches."""

    project_id: Optional[str] = Field(None, description="Associated project ID")
    repo_id: Optional[str] = Field(None, description="Optional connected repository ID for RAG diagnosis")
    test_run_id: Optional[str] = Field(None, description="Associated test run ID if part of a run")
    scenario_id: Optional[str] = None
    scenario_title: Optional[str] = None
    step_number: Optional[int] = None
    target_url: str = Field("", description="Page URL where the failure occurred")
    error_message: str = Field(..., min_length=1, description="Captured error or timeout message")
    failed_selector: Optional[str] = Field(None, description="Broken CSS/XPath selector if applicable")
    http_status: Optional[int] = Field(None, description="Observed HTTP status code around failure")
    console_errors: list[str] = Field(default_factory=list)
    network_failures: list[str] = Field(default_factory=list)
    dom_excerpt: Optional[str] = Field(None, description="HTML fragment around the failure state")
    screenshot_b64: Optional[str] = Field(None, description="Captured failure screenshot data URL")
    blocking_overlay: Optional[str] = Field(None, description="Visible blocking overlay detected at failure")
    action_description: Optional[str] = Field(None, description="Step intent when failure happened")


class FindingStatusUpdate(BaseModel):
    """Update status or resolution notes for an existing finding."""

    status: FindingStatus
    resolution_notes: Optional[str] = Field(None, max_length=1000)


class FindingHealRequest(BaseModel):
    """Optional overrides when triggering self-healing on an existing finding."""

    failed_selector: Optional[str] = None
    dom_excerpt: Optional[str] = None
    element_role: Optional[str] = None
    accessible_name: Optional[str] = None
    element_text: Optional[str] = None
    repo_id: Optional[str] = None


class FindingResponse(BaseModel):
    """Full bug finding with TriageAgent diagnosis, RAG code mapping, and HealingAgent code patches."""

    id: str
    project_id: Optional[str] = None
    repo_id: Optional[str] = None
    test_run_id: Optional[str] = None
    scenario_id: Optional[str] = None
    scenario_title: Optional[str] = None
    step_number: Optional[int] = None
    target_url: str
    error_message: str
    failed_selector: Optional[str] = None
    http_status: Optional[int] = None
    category: FindingCategory
    severity: FindingSeverity
    confidence: float
    root_cause_summary: str
    verdict: str
    needs_healing: bool
    recommended_next_agent: str
    evidence_highlights: list[str] = Field(default_factory=list)
    target_test_file: Optional[str] = None
    suspected_source_file: Optional[str] = None
    code_root_cause: Optional[str] = None
    console_errors: list[str] = Field(default_factory=list)
    network_failures: list[str] = Field(default_factory=list)
    dom_excerpt: Optional[str] = None
    screenshot_b64: Optional[str] = None
    has_screenshot: bool = False
    blocking_overlay: Optional[str] = None
    action_description: Optional[str] = None
    healing_patch: Optional[dict[str, Any]] = None
    status: FindingStatus
    resolution_notes: Optional[str] = None
    created_at: datetime
    updated_at: datetime


def _get_or_404(finding_id: str, user_id: int) -> FindingResponse:
    record = get_persistence_service().get_finding(finding_id, user_id=user_id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Finding '{finding_id}' not found")
    return FindingResponse.model_validate(record)


def record_finding_from_run(
    evidence: FailureEvidence | dict[str, Any],
    *,
    user_id: Optional[int] = None,
    project_id: Optional[str] = None,
    repo_id: Optional[str] = None,
    test_run_id: Optional[str] = None,
    diagnosis: Optional[dict[str, Any]] = None,
    healing_patch: Optional[dict[str, Any]] = None,
) -> FindingResponse:
    """
    Create and persist a structured finding from a failure event, enriched with
    repository RAG diagnosis when an indexed repository is connected.
    """
    ev = evidence if isinstance(evidence, FailureEvidence) else FailureEvidence.model_validate(evidence)
    repo_svc = get_repository_service()
    effective_repo_id = repo_id or ev.repo_id
    if not effective_repo_id:
        active_repo = repo_svc.get_active_repo_for_project(project_id, user_id=user_id)
        if active_repo:
            effective_repo_id = str(active_repo["id"])

    if diagnosis is None:
        diag_obj = TriageAgent().triage_failure(ev, repo_id=effective_repo_id)
        diag_dict = diag_obj.model_dump()
    else:
        diag_dict = dict(diagnosis)

    needs_healing = bool(diag_dict.get("needs_healing"))
    resolved_patch = dict(healing_patch) if healing_patch else None

    if resolved_patch is None and needs_healing and ev.failed_selector:
        suggestion = HealingAgent().heal_batch(
            [
                BrokenLocatorContext(
                    failure_id=ev.failure_id,
                    failed_selector=ev.failed_selector,
                    action_description=ev.action_description,
                    element_role=ev.inferred_aria_role,
                    accessible_name=ev.inferred_accessible_name,
                    dom_excerpt=ev.dom_excerpt,
                    target_url=ev.target_url,
                    error_message=ev.error_message,
                    repo_id=effective_repo_id,
                )
            ],
            target_url=ev.target_url,
            repo_id=effective_repo_id,
        ).suggestions[0]
        resolved_patch = suggestion.model_dump()

    now = datetime.now(timezone.utc)
    finding = FindingResponse(
        id=f"fnd-{uuid4().hex[:8]}",
        project_id=project_id,
        repo_id=effective_repo_id,
        test_run_id=test_run_id,
        scenario_id=ev.scenario_id,
        scenario_title=ev.scenario_title,
        step_number=ev.step_number,
        target_url=ev.target_url,
        error_message=ev.error_message,
        failed_selector=ev.failed_selector,
        http_status=ev.http_status,
        category=diag_dict["category"],
        severity=diag_dict["severity"],
        confidence=float(diag_dict.get("confidence", 0.85)),
        root_cause_summary=str(diag_dict.get("root_cause_summary", ev.error_message)),
        verdict=str(diag_dict.get("verdict", "")),
        needs_healing=needs_healing,
        recommended_next_agent=str(diag_dict.get("recommended_next_agent", "human_review")),
        evidence_highlights=list(diag_dict.get("evidence_highlights") or []),
        target_test_file=diag_dict.get("target_test_file") or ev.target_test_file,
        suspected_source_file=diag_dict.get("suspected_source_file") or ev.suspected_source_file,
        code_root_cause=diag_dict.get("code_root_cause") or ev.code_root_cause,
        console_errors=list(ev.console_errors),
        network_failures=list(ev.network_failures),
        dom_excerpt=ev.dom_excerpt,
        screenshot_b64=ev.screenshot_b64,
        has_screenshot=bool(ev.screenshot_b64),
        blocking_overlay=ev.blocking_overlay,
        action_description=ev.action_description,
        healing_patch=resolved_patch,
        status="healed" if resolved_patch is not None else "open",
        resolution_notes=None,
        created_at=now,
        updated_at=now,
    )
    get_persistence_service().save_finding(finding, user_id=user_id)
    return finding


@router.get("", response_model=list[FindingResponse], summary="List Findings")
def list_findings(
    test_run_id: Optional[str] = Query(None),
    project_id: Optional[str] = Query(None),
    severity: Optional[FindingSeverity] = Query(None),
    category: Optional[FindingCategory] = Query(None),
    finding_status: Optional[FindingStatus] = Query(None, alias="status"),
    needs_healing: Optional[bool] = Query(None),
    current_user: User = Depends(require_current_user),
) -> list[FindingResponse]:
    """List triaged QA findings owned by the signed-in user (lightweight, screenshots omitted)."""
    rows = get_persistence_service().list_findings(
        test_run_id=test_run_id,
        project_id=project_id,
        severity=severity,
        category=category,
        status=finding_status,
        needs_healing=needs_healing,
        user_id=current_user.id,
        include_media=False,
    )
    return [FindingResponse.model_validate(f) for f in rows]


@router.post("", response_model=FindingResponse, status_code=status.HTTP_201_CREATED, summary="Triage & Record Finding")
def create_finding(
    payload: FindingCreateRequest,
    current_user: User = Depends(require_current_user),
) -> FindingResponse:
    """Ingest failure evidence, classify root cause via TriageAgent (+ RAG), and synthesize healing patches."""
    evidence = FailureEvidence(
        scenario_id=payload.scenario_id,
        scenario_title=payload.scenario_title,
        step_number=payload.step_number,
        target_url=payload.target_url,
        error_message=payload.error_message,
        failed_selector=payload.failed_selector,
        http_status=payload.http_status,
        console_errors=payload.console_errors,
        network_failures=payload.network_failures,
        dom_excerpt=payload.dom_excerpt,
        screenshot_b64=payload.screenshot_b64,
        blocking_overlay=payload.blocking_overlay,
        action_description=payload.action_description,
        repo_id=payload.repo_id,
    )
    return record_finding_from_run(
        evidence,
        user_id=current_user.id,
        project_id=payload.project_id,
        repo_id=payload.repo_id,
        test_run_id=payload.test_run_id,
    )


@router.get("/{finding_id}", response_model=FindingResponse, summary="Get Finding Details")
def get_finding(
    finding_id: str,
    current_user: User = Depends(require_current_user),
) -> FindingResponse:
    """Retrieve a single finding including full screenshot, DOM excerpt, and healing snippets."""
    return _get_or_404(finding_id, current_user.id)


@router.patch("/{finding_id}", response_model=FindingResponse, summary="Update Finding Status")
def update_finding_status(
    finding_id: str,
    payload: FindingStatusUpdate,
    current_user: User = Depends(require_current_user),
) -> FindingResponse:
    """Update a finding's workflow status and optional resolution notes."""
    existing = _get_or_404(finding_id, current_user.id)
    updates: dict[str, Any] = {
        "status": payload.status,
        "updated_at": datetime.now(timezone.utc),
    }
    if payload.resolution_notes is not None:
        updates["resolution_notes"] = payload.resolution_notes

    updated = existing.model_copy(update=updates)
    get_persistence_service().save_finding(updated, user_id=current_user.id)
    return updated


@router.post("/{finding_id}/heal", response_model=FindingResponse, summary="Trigger HealingAgent on Finding")
def heal_finding(
    finding_id: str,
    payload: Optional[FindingHealRequest] = Body(default=None),
    current_user: User = Depends(require_current_user),
) -> FindingResponse:
    """Trigger or refresh HealingAgent locator synthesis for a finding."""
    existing = _get_or_404(finding_id, current_user.id)
    opts = payload or FindingHealRequest()
    selector = (opts.failed_selector or existing.failed_selector or "").strip()
    if not selector:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Finding does not have a failed_selector to heal.",
        )

    effective_repo = opts.repo_id or existing.repo_id
    suggestion = HealingAgent().heal_batch(
        [
            BrokenLocatorContext(
                failure_id=existing.id,
                failed_selector=selector,
                action_description=existing.action_description,
                element_role=opts.element_role,
                accessible_name=opts.accessible_name,
                element_text=opts.element_text,
                dom_excerpt=opts.dom_excerpt or existing.dom_excerpt,
                target_url=existing.target_url,
                error_message=existing.error_message,
                repo_id=effective_repo,
            )
        ],
        target_url=existing.target_url,
        repo_id=effective_repo,
    ).suggestions[0]

    updated = existing.model_copy(
        update={
            "failed_selector": selector,
            "repo_id": effective_repo,
            "dom_excerpt": opts.dom_excerpt or existing.dom_excerpt,
            "target_test_file": suggestion.target_test_file or existing.target_test_file,
            "suspected_source_file": suggestion.suspected_source_file or existing.suspected_source_file,
            "healing_patch": suggestion.model_dump(),
            "status": "healed",
            "updated_at": datetime.now(timezone.utc),
        }
    )
    get_persistence_service().save_finding(updated, user_id=current_user.id)
    return updated


@router.delete("/{finding_id}/media", summary="Delete Finding Screenshot & DOM Excerpt")
def delete_finding_media(
    finding_id: str,
    current_user: User = Depends(require_current_user),
) -> dict[str, Any]:
    """Strip stored screenshot and DOM excerpt from a finding while keeping triage details."""
    _get_or_404(finding_id, current_user.id)
    result = get_persistence_service().purge_user_media(current_user.id, finding_id=finding_id)
    return {"finding_id": finding_id, **result}


@router.delete("/{finding_id}", summary="Delete Finding")
def delete_finding(
    finding_id: str,
    current_user: User = Depends(require_current_user),
) -> dict[str, Any]:
    """Remove a finding record owned by the signed-in user."""
    if not get_persistence_service().delete_finding(finding_id, user_id=current_user.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Finding '{finding_id}' not found")
    return {"deleted": True, "finding_id": finding_id}
