from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from fastapi import APIRouter, Body, HTTPException, Query, status
from pydantic import BaseModel, Field

from ..rag.code_retriever import RetrievedCodeChunk
from ..rag.diagnosis import CodeAwareDiagnosis
from ..rag.repository_indexer import SourceFileInput
from ..services.repository_service import get_repository_service

router = APIRouter(prefix="/api/repositories", tags=["Repositories"])


class RepositoryConnectRequest(BaseModel):
    """Payload to connect a Git repository for Hybrid Code-Aware RAG indexing and PR previews."""

    project_id: Optional[str] = Field("proj-staging-demo", description="Associated AgentSwarm project ID")
    repo_url: str = Field(..., min_length=2, description="GitHub repository URL (e.g., https://github.com/org/repo)")
    branch: str = Field("main", min_length=1, max_length=120)
    framework: Literal["playwright", "cypress", "selenium"] = "playwright"
    test_directory: str = Field("e2e", min_length=1, max_length=200)
    auto_pr_enabled: bool = Field(False, description="Require human review before opening automated PRs")


class RepositoryUpdateRequest(BaseModel):
    """Partial update payload for repository settings."""

    branch: Optional[str] = Field(None, min_length=1, max_length=120)
    framework: Optional[Literal["playwright", "cypress", "selenium"]] = None
    test_directory: Optional[str] = Field(None, min_length=1, max_length=200)
    auto_pr_enabled: Optional[bool] = None


class RepositoryIndexSummary(BaseModel):
    """Summary of indexed RAG chunks, files, and UI selectors within a repository."""

    indexed: bool = False
    last_indexed_at: Optional[datetime] = None
    test_files_count: int = 0
    total_chunks: int = 0
    indexed_files: list[str] = Field(default_factory=list)
    detected_selectors: list[str] = Field(default_factory=list)
    detected_selectors_count: int = 0
    storage_backend: str = "memory"
    index_notes: str = "Not indexed yet"


class RepositoryResponse(BaseModel):
    """Serialized connected repository record."""

    id: str
    project_id: Optional[str] = None
    repo_url: str
    branch: str
    framework: Literal["playwright", "cypress", "selenium"]
    test_directory: str
    auto_pr_enabled: bool
    index_summary: RepositoryIndexSummary
    created_at: datetime
    updated_at: datetime


class RepositoryIndexRequest(BaseModel):
    """Optional inline files or hints when triggering repository RAG indexing."""

    inline_files: Optional[list[SourceFileInput]] = Field(
        None,
        description="Optional inline source/spec files to index directly without network clone",
    )
    test_files: Optional[list[str]] = Field(None, description="Optional list of discovered spec paths to index")
    selectors_hint: Optional[list[str]] = Field(None, description="Optional selectors detected during indexing")
    max_files: int = Field(45, ge=1, le=120)


class CodeRetrieveRequest(BaseModel):
    """Hybrid vector + lexical code retrieval query payload."""

    query: str = Field("", description="Natural-language, symbol, or selector query")
    failed_selector: Optional[str] = Field(None, description="Optional broken selector to match with exact boost")
    target_url: Optional[str] = Field(None, description="Optional page URL / route hint")
    action_description: Optional[str] = None
    error_message: Optional[str] = None
    chunk_types: Optional[list[Literal["test_spec", "ui_component", "api_route", "source"]]] = None
    top_k: int = Field(6, ge=1, le=25)


class RepositoryDiagnoseRequest(BaseModel):
    """Failure telemetry payload for repository-aware RAG diagnosis."""

    failure_id: Optional[str] = "FAIL-RAG-001"
    failed_selector: Optional[str] = None
    target_url: Optional[str] = None
    action_description: Optional[str] = None
    error_message: str = "Locator failed to resolve"
    http_status: Optional[int] = None
    top_k: int = Field(6, ge=1, le=20)


class PullRequestPreviewRequest(BaseModel):
    """Request to build a line-accurate unified git diff and PR preview for a healed locator."""

    file_path: Optional[str] = Field(None, description="Relative path to test file in repository")
    failed_selector: str = Field(..., min_length=1, description="Original brittle selector that failed")
    healed_selector: Optional[str] = Field(
        None,
        description="Optional explicit replacement selector; synthesized via HealingAgent + RAG if omitted",
    )
    action_description: Optional[str] = Field(None, description="Human-readable intent of the healed UI control")
    dom_excerpt: Optional[str] = Field(None, description="Optional DOM HTML excerpt around target element")
    provider: Optional[str] = None
    model_name: Optional[str] = None


class PullRequestPreviewResponse(BaseModel):
    """Non-destructive git diff & Pull Request preview gated on human approval."""

    repository_id: str
    repo_url: str
    base_branch: str
    proposed_branch: str
    pr_title: str
    pr_body: str
    file_path: str
    line_number: Optional[int] = None
    suspected_source_file: Optional[str] = None
    code_root_cause: Optional[str] = None
    framework: Literal["playwright", "cypress", "selenium"]
    failed_selector: str
    healed_selector: str
    unified_diff: str
    requires_human_approval: bool = True


class CreatePullRequestRequest(PullRequestPreviewRequest):
    """Human-approved request to open a live GitHub Pull Request."""

    human_approved: bool = Field(False, description="Must be True to authorize opening a GitHub Pull Request")


def _get_or_404(repo_id: str) -> RepositoryResponse:
    record = get_repository_service().get_repository(repo_id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Repository '{repo_id}' not found")
    return RepositoryResponse.model_validate(record)


@router.get("", response_model=list[RepositoryResponse], summary="List Connected Repositories")
def list_repositories(project_id: Optional[str] = Query(None)) -> list[RepositoryResponse]:
    """List all connected repositories, optionally filtered by project_id."""
    rows = get_repository_service().list_repositories(project_id=project_id)
    return [RepositoryResponse.model_validate(r) for r in rows]


@router.post(
    "",
    response_model=RepositoryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Connect Repository",
)
def connect_repository(payload: RepositoryConnectRequest) -> RepositoryResponse:
    """Connect a Git repository to an AgentSwarm project."""
    created = get_repository_service().connect_repository(
        repo_url=payload.repo_url,
        project_id=payload.project_id,
        branch=payload.branch,
        framework=payload.framework,
        test_directory=payload.test_directory,
        auto_pr_enabled=payload.auto_pr_enabled,
    )
    return RepositoryResponse.model_validate(created)


@router.get("/{repo_id}", response_model=RepositoryResponse, summary="Get Repository")
def get_repository(repo_id: str) -> RepositoryResponse:
    """Retrieve repository metadata and current RAG indexing summary."""
    return _get_or_404(repo_id)


@router.patch("/{repo_id}", response_model=RepositoryResponse, summary="Update Repository")
def update_repository(repo_id: str, payload: RepositoryUpdateRequest) -> RepositoryResponse:
    """Update repository branch, framework, test directory, or PR preferences."""
    updates = payload.model_dump(exclude_unset=True)
    updated = get_repository_service().update_repository(repo_id, updates)
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Repository '{repo_id}' not found")
    return RepositoryResponse.model_validate(updated)


@router.delete("/{repo_id}", summary="Disconnect Repository")
def disconnect_repository(repo_id: str) -> dict[str, Any]:
    """Disconnect and remove a repository record and its indexed RAG chunks."""
    if not get_repository_service().disconnect_repository(repo_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Repository '{repo_id}' not found")
    return {"deleted": True, "repository_id": repo_id}


@router.post("/{repo_id}/index", response_model=RepositoryResponse, summary="Index Repository for Code RAG")
def index_repository(
    repo_id: str,
    payload: Optional[RepositoryIndexRequest] = Body(default=None),
) -> RepositoryResponse:
    """Fetch and index repository test & UI/API files into hybrid RAG chunks."""
    _get_or_404(repo_id)
    req = payload or RepositoryIndexRequest()
    inline = [f.model_dump() for f in req.inline_files] if req.inline_files else None
    updated_repo, _ = get_repository_service().index_repository(
        repo_id=repo_id,
        inline_files=inline,
        test_files=req.test_files,
        selectors_hint=req.selectors_hint,
        max_files=req.max_files,
    )
    return RepositoryResponse.model_validate(updated_repo)


@router.post(
    "/{repo_id}/retrieve",
    response_model=list[RetrievedCodeChunk],
    summary="Retrieve Relevant Code Chunks (Hybrid RAG)",
)
def retrieve_repository_code(repo_id: str, payload: CodeRetrieveRequest) -> list[RetrievedCodeChunk]:
    """Retrieve ranked test-spec and application source chunks matching a selector, URL, or query."""
    _get_or_404(repo_id)
    return get_repository_service().retrieve_code(
        repo_id=repo_id,
        query=payload.query,
        failed_selector=payload.failed_selector,
        target_url=payload.target_url,
        action_description=payload.action_description,
        error_message=payload.error_message,
        chunk_types=list(payload.chunk_types) if payload.chunk_types else None,
        top_k=payload.top_k,
    )


@router.post(
    "/{repo_id}/diagnose",
    response_model=CodeAwareDiagnosis,
    summary="Run Repository-Aware Failure Diagnosis",
)
def diagnose_with_repository(repo_id: str, payload: RepositoryDiagnoseRequest) -> CodeAwareDiagnosis:
    """Fuse failure evidence with retrieved repository chunks to pinpoint source & test spec lines."""
    _get_or_404(repo_id)
    return get_repository_service().diagnose_failure(
        repo_id=repo_id,
        evidence=payload.model_dump(),
        top_k=payload.top_k,
    )


@router.post(
    "/{repo_id}/pr-preview",
    response_model=PullRequestPreviewResponse,
    summary="Generate Self-Healing Pull Request Preview",
)
def generate_pr_preview(repo_id: str, payload: PullRequestPreviewRequest) -> PullRequestPreviewResponse:
    """Generate a line-accurate unified git diff and PR draft gated on human approval."""
    _get_or_404(repo_id)
    preview = get_repository_service().build_pr_preview(
        repo_id=repo_id,
        failed_selector=payload.failed_selector,
        healed_selector=payload.healed_selector,
        file_path=payload.file_path,
        action_description=payload.action_description,
        dom_excerpt=payload.dom_excerpt,
        provider=payload.provider,
        model_name=payload.model_name,
    )
    return PullRequestPreviewResponse.model_validate(preview)


@router.post(
    "/{repo_id}/pull-requests",
    summary="Open Human-Approved GitHub Pull Request",
)
def create_pull_request(repo_id: str, payload: CreatePullRequestRequest) -> dict[str, Any]:
    """Open a real GitHub Pull Request once explicitly approved (`human_approved=True`)."""
    _get_or_404(repo_id)
    try:
        return get_repository_service().create_approved_pull_request(
            repo_id=repo_id,
            failed_selector=payload.failed_selector,
            healed_selector=payload.healed_selector,
            file_path=payload.file_path,
            action_description=payload.action_description,
            human_approved=payload.human_approved,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
