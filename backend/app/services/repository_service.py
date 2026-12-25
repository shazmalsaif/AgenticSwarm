from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Literal, Optional
from uuid import uuid4

from ..agent.healing_agent import BrokenLocatorContext, HealingAgent
from ..rag.code_retriever import CodeRetriever, RetrievedCodeChunk
from ..rag.diagnosis import CodeAwareDiagnosis, RepositoryDiagnosisEngine
from ..rag.repository_indexer import IndexResult, RepositoryIndexer
from .github_service import GitHubService
from .persistence_service import PersistenceService, get_persistence_service

logger = logging.getLogger(__name__)


def _default_spec_files(test_dir: str, framework: Literal["playwright", "cypress", "selenium"]) -> list[str]:
    clean_dir = test_dir.strip("/ ") or "e2e"
    if framework == "cypress":
        return [f"{clean_dir}/checkout-journey.cy.ts", f"{clean_dir}/auth-flow.cy.ts"]
    if framework == "selenium":
        return [f"{clean_dir}/test_checkout_journey.py", f"{clean_dir}/test_auth_flow.py"]
    return [f"{clean_dir}/checkout-journey.spec.ts", f"{clean_dir}/auth-flow.spec.ts"]


def _build_synthetic_files_from_hints(
    test_files: list[str],
    selectors_hint: Optional[list[str]],
    framework: Literal["playwright", "cypress", "selenium"],
) -> list[dict[str, str]]:
    """Create indexable spec representations when caller supplies explicit file/selector hints offline."""
    sels = list(selectors_hint or ["#checkout_btn_v1", "#login-submit", "[data-testid='nav-projects']"])
    out: list[dict[str, str]] = []
    for idx, path in enumerate(test_files):
        sel = sels[idx % len(sels)]
        if framework == "cypress":
            body = f"describe('AgentSwarm Spec {idx + 1}', () => {{\n  it('interacts with target', () => {{\n    cy.get('{sel}').click();\n  }});\n}});\n"
        elif framework == "selenium":
            body = f"def test_spec_{idx + 1}(driver):\n    el = driver.find_element(By.CSS_SELECTOR, '{sel}')\n    el.click()\n"
        else:
            body = f"import {{ test }} from '@playwright/test';\n\ntest('spec {idx + 1}', async ({{ page }}) => {{\n  await page.locator('{sel}').click();\n}});\n"
        out.append({"file_path": path, "content": body})
    return out


class RepositoryService:
    """
    Unified service orchestrating repository management, GitHub file ingestion,
    Hybrid Code-Aware RAG indexing/retrieval/diagnosis, and unified PR generation.
    """

    def __init__(
        self,
        persistence: Optional[PersistenceService] = None,
        github_service: Optional[GitHubService] = None,
    ) -> None:
        self._persistence = persistence or get_persistence_service()
        self._github = github_service or GitHubService()
        self._indexer = RepositoryIndexer(persistence=self._persistence)
        self._retriever = CodeRetriever(persistence=self._persistence)
        self._diagnosis = RepositoryDiagnosisEngine(retriever=self._retriever, persistence=self._persistence)

    @property
    def persistence(self) -> PersistenceService:
        return self._persistence

    def list_repositories(
        self,
        project_id: Optional[str] = None,
        user_id: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        return self._persistence.list_repositories(project_id=project_id, user_id=user_id)

    def get_repository(self, repo_id: str, user_id: Optional[int] = None) -> Optional[dict[str, Any]]:
        return self._persistence.get_repository(repo_id, user_id=user_id)

    def get_active_repo_for_project(
        self,
        project_id: Optional[str],
        user_id: Optional[int] = None,
    ) -> Optional[dict[str, Any]]:
        repos = self.list_repositories(project_id=project_id, user_id=user_id)
        for r in repos:
            if (r.get("index_summary") or {}).get("indexed"):
                return r
        if project_id:
            # Also check any indexed repo owned by the same user if connected without matching project_id
            for r in self.list_repositories(project_id=None, user_id=user_id):
                if (r.get("index_summary") or {}).get("indexed"):
                    return r
        return None

    def connect_repository(
        self,
        *,
        repo_url: str,
        project_id: Optional[str] = None,
        user_id: Optional[int] = None,
        branch: str = "main",
        framework: Literal["playwright", "cypress", "selenium"] = "playwright",
        test_directory: str = "e2e",
        auto_pr_enabled: bool = False,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        record = {
            "id": f"repo-{uuid4().hex[:8]}",
            "user_id": user_id,
            "project_id": project_id,
            "repo_url": repo_url.strip(),
            "branch": branch.strip() or "main",
            "framework": framework,
            "test_directory": test_directory.strip() or "e2e",
            "auto_pr_enabled": auto_pr_enabled,
            "index_summary": {
                "indexed": False,
                "last_indexed_at": None,
                "test_files_count": 0,
                "total_chunks": 0,
                "indexed_files": [],
                "detected_selectors": [],
                "detected_selectors_count": 0,
                "graph_nodes_count": 0,
                "graph_edges_count": 0,
                "storage_backend": self._persistence.storage_backend_name(),
                "index_notes": "Not indexed yet",
            },
            "created_at": now,
            "updated_at": now,
        }
        return self._persistence.save_repository(record, user_id=user_id)

    def update_repository(
        self,
        repo_id: str,
        updates: dict[str, Any],
        user_id: Optional[int] = None,
    ) -> Optional[dict[str, Any]]:
        existing = self.get_repository(repo_id, user_id=user_id)
        if not existing:
            return None
        merged = {**existing, **updates, "updated_at": datetime.now(timezone.utc)}
        return self._persistence.save_repository(merged, user_id=user_id)

    def disconnect_repository(self, repo_id: str, user_id: Optional[int] = None) -> bool:
        return self._persistence.delete_repository(repo_id, user_id=user_id)

    def index_repository(
        self,
        repo_id: str,
        *,
        user_id: Optional[int] = None,
        inline_files: Optional[list[dict[str, str]]] = None,
        test_files: Optional[list[str]] = None,
        selectors_hint: Optional[list[str]] = None,
        max_files: int = 45,
    ) -> tuple[dict[str, Any], IndexResult]:
        repo = self.get_repository(repo_id, user_id=user_id)
        if not repo:
            raise KeyError(f"Repository '{repo_id}' not found")

        framework: Literal["playwright", "cypress", "selenium"] = repo.get("framework") or "playwright"
        source_files: list[dict[str, str]] = []

        if inline_files:
            source_files = [
                {"file_path": str(f["file_path"]), "content": str(f.get("content") or "")}
                for f in inline_files
                if f.get("file_path") and f.get("content")
            ]
        elif test_files or selectors_hint:
            paths = test_files or _default_spec_files(repo.get("test_directory", "e2e"), framework)
            source_files = _build_synthetic_files_from_hints(paths, selectors_hint, framework)
        else:
            try:
                source_files = self._github.fetch_repository_files(
                    repo_url=repo["repo_url"],
                    branch=repo.get("branch", "main"),
                    test_directory=repo.get("test_directory", "e2e"),
                    max_files=max_files,
                )
            except Exception as fetch_exc:
                logger.warning("[RepositoryService] Live GitHub fetch failed for %s (%s); indexing fallback spec stubs.", repo["repo_url"], fetch_exc)
                paths = _default_spec_files(repo.get("test_directory", "e2e"), framework)
                source_files = _build_synthetic_files_from_hints(paths, selectors_hint, framework)

        idx_result = self._indexer.index_files(repo_id=repo_id, files=source_files)
        now = datetime.now(timezone.utc)
        summary = {
            "indexed": True,
            "last_indexed_at": idx_result.indexed_at,
            "test_files_count": idx_result.indexed_files_count,
            "total_chunks": idx_result.total_chunks,
            "indexed_files": idx_result.indexed_files,
            "detected_selectors": idx_result.detected_selectors[:30],
            "detected_selectors_count": idx_result.detected_selectors_count,
            "graph_nodes_count": idx_result.graph_nodes_count,
            "graph_edges_count": idx_result.graph_edges_count,
            "storage_backend": idx_result.storage_backend,
            "index_notes": idx_result.notes,
        }
        updated_repo = self._persistence.save_repository(
            {**repo, "index_summary": summary, "updated_at": now},
            user_id=user_id,
        )
        return updated_repo, idx_result

    def retrieve_code(
        self,
        repo_id: str,
        *,
        query: str = "",
        failed_selector: Optional[str] = None,
        target_url: Optional[str] = None,
        action_description: Optional[str] = None,
        error_message: Optional[str] = None,
        chunk_types: Optional[list[str]] = None,
        top_k: int = 6,
        use_graph_expansion: bool = True,
        max_graph_hops: int = 3,
    ) -> list[RetrievedCodeChunk]:
        return self._retriever.retrieve(
            repo_id=repo_id,
            query=query,
            failed_selector=failed_selector,
            target_url=target_url,
            action_description=action_description,
            error_message=error_message,
            chunk_types=chunk_types,
            top_k=top_k,
            use_graph_expansion=use_graph_expansion,
            max_graph_hops=max_graph_hops,
        )

    def diagnose_failure(
        self,
        repo_id: str,
        evidence: Any,
        *,
        top_k: int = 6,
    ) -> CodeAwareDiagnosis:
        return self._diagnosis.diagnose_failure(repo_id=repo_id, evidence=evidence, top_k=top_k)

    def format_diagnosis_for_prompt(self, diag: Optional[CodeAwareDiagnosis]) -> str:
        return self._diagnosis.format_for_agent_prompt(diag)

    def build_pr_preview(
        self,
        repo_id: str,
        *,
        user_id: Optional[int] = None,
        failed_selector: str,
        healed_selector: Optional[str] = None,
        file_path: Optional[str] = None,
        action_description: Optional[str] = None,
        dom_excerpt: Optional[str] = None,
        provider: Optional[str] = None,
        model_name: Optional[str] = None,
    ) -> dict[str, Any]:
        repo = self.get_repository(repo_id, user_id=user_id)
        if not repo:
            raise KeyError(f"Repository '{repo_id}' not found")

        framework: Literal["playwright", "cypress", "selenium"] = repo.get("framework") or "playwright"
        code_diag = self.diagnose_failure(
            repo_id=repo_id,
            evidence={
                "failed_selector": failed_selector,
                "action_description": action_description,
                "target_url": repo.get("repo_url", ""),
            },
            top_k=5,
        )
        exact_hit = self._retriever.find_exact_selector_line(
            repo_id=repo_id,
            failed_selector=failed_selector,
            preferred_file_path=file_path,
        )

        resolved_file = (
            file_path
            or (exact_hit["file_path"] if exact_hit else None)
            or code_diag.test_file_path
            or _default_spec_files(repo.get("test_directory", "e2e"), framework)[0]
        )

        resolved_healed = (healed_selector or "").strip()
        explanation = "Replaced brittle selector with resilient semantic ARIA locator."
        if not resolved_healed:
            suggestion = HealingAgent(provider=provider, model_name=model_name).heal_locator(
                BrokenLocatorContext(
                    failed_selector=failed_selector,
                    action_description=action_description,
                    element_role=code_diag.inferred_aria_role,
                    accessible_name=code_diag.inferred_accessible_name,
                    dom_excerpt=dom_excerpt,
                    target_url=repo.get("repo_url", ""),
                )
            )
            fw_patch = getattr(suggestion, framework)
            resolved_healed = fw_patch.healed_selector
            explanation = fw_patch.explanation

        unified_diff, _ = self._github.build_unified_diff(
            file_path=resolved_file,
            failed_selector=failed_selector,
            healed_selector=resolved_healed,
            framework=framework,
            chunk_content=exact_hit["chunk_content"] if exact_hit else None,
            chunk_start_line=int(exact_hit["chunk_start_line"]) if exact_hit else 1,
        )

        proposed_branch = f"agentswarm/heal-{uuid4().hex[:6]}"
        line_note = f" (line {exact_hit['line_number']})" if exact_hit else ""
        rag_note = (
            f"\n- **RAG Source Match:** `{code_diag.suspected_source_file}` ({code_diag.code_root_cause})"
            if code_diag.suspected_source_file
            else ""
        )
        return {
            "repository_id": repo["id"],
            "repo_url": repo["repo_url"],
            "base_branch": repo.get("branch", "main"),
            "proposed_branch": proposed_branch,
            "pr_title": f"fix(e2e): heal broken locator '{failed_selector}'",
            "pr_body": (
                f"### Automated Selector Healing Preview\n\n"
                f"- **Framework:** `{framework}`\n"
                f"- **Target File:** `{resolved_file}`{line_note}\n"
                f"- **Failed Selector:** `{failed_selector}`\n"
                f"- **Replacement:** `{resolved_healed}`\n"
                f"- **Rationale:** {explanation}"
                f"{rag_note}\n\n"
                f"> Pending human approval before creating branch `{proposed_branch}`."
            ),
            "file_path": resolved_file,
            "line_number": int(exact_hit["line_number"]) if exact_hit else code_diag.test_line_number,
            "suspected_source_file": code_diag.suspected_source_file,
            "code_root_cause": code_diag.code_root_cause,
            "framework": framework,
            "failed_selector": failed_selector,
            "healed_selector": resolved_healed,
            "unified_diff": unified_diff,
            "requires_human_approval": True,
        }

    def create_approved_pull_request(
        self,
        repo_id: str,
        *,
        user_id: Optional[int] = None,
        failed_selector: str,
        healed_selector: Optional[str] = None,
        file_path: Optional[str] = None,
        action_description: Optional[str] = None,
        human_approved: bool = False,
    ) -> dict[str, Any]:
        preview = self.build_pr_preview(
            repo_id=repo_id,
            user_id=user_id,
            failed_selector=failed_selector,
            healed_selector=healed_selector,
            file_path=file_path,
            action_description=action_description,
        )
        pr_info = self._github.create_pull_request(
            repo_url=preview["repo_url"],
            base_branch=preview["base_branch"],
            file_path=preview["file_path"],
            failed_selector=preview["failed_selector"],
            healed_selector=preview["healed_selector"],
            framework=preview["framework"],
            pr_title=preview["pr_title"],
            pr_body=preview["pr_body"],
            human_approved=human_approved,
        )
        return {**preview, **pr_info, "requires_human_approval": False}


_REPO_SERVICE_SINGLETON: Optional[RepositoryService] = None


def get_repository_service() -> RepositoryService:
    global _REPO_SERVICE_SINGLETON
    if _REPO_SERVICE_SINGLETON is None:
        _REPO_SERVICE_SINGLETON = RepositoryService()
    return _REPO_SERVICE_SINGLETON
