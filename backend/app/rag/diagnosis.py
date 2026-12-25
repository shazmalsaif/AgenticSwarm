from __future__ import annotations

import re
from typing import Any, Optional

from pydantic import BaseModel, Field

from ..browser.browser_tools import BrowserToolkit
from ..services.persistence_service import PersistenceService, get_persistence_service
from .code_retriever import CodeRetriever, RetrievedCodeChunk
from .repository_indexer import split_code_tokens


class CodeAwareDiagnosis(BaseModel):
    """Structured code-level diagnosis linking browser failure telemetry to repository files."""

    failure_id: str
    repo_id: str
    target_test_file: Optional[str] = None
    test_file_path: Optional[str] = None
    test_line_number: Optional[int] = None
    suspected_source_file: Optional[str] = None
    inferred_aria_role: Optional[str] = None
    inferred_accessible_name: Optional[str] = None
    code_root_cause: str
    recommended_fix: str
    graph_hops_used: int = 0
    graph_trace: list[str] = Field(default_factory=list)
    retrieved_chunks: list[RetrievedCodeChunk] = Field(default_factory=list)


class RepositoryDiagnosisEngine:
    """
    Fuses Playwright `FailureEvidence` with retrieved test-spec and application
    UI/API code chunks from `CodeRetriever` to explain *where* and *why* a test
    broke in the repository and guide `TriageAgent` and `HealingAgent`.
    """

    def __init__(
        self,
        retriever: Optional[CodeRetriever] = None,
        persistence: Optional[PersistenceService] = None,
    ) -> None:
        store = persistence or get_persistence_service()
        self._retriever = retriever or CodeRetriever(persistence=store)

    @staticmethod
    def _infer_ui_semantics_from_chunk(
        snippet: str,
        hint_text: str,
    ) -> tuple[Optional[str], Optional[str]]:
        """Extract ARIA role and accessible label from a JSX/HTML UI component chunk."""
        if "<" in snippet:
            elements = BrowserToolkit.extract_interactive_elements(snippet)
            if elements:
                hint_tokens = set(split_code_tokens(hint_text)) - {"btn", "button", "v1", "v2", "legacy", "click"}
                best = max(
                    elements,
                    key=lambda el: (
                        sum(1 for t in hint_tokens if t in f"{el.accessible_name} {el.text} {el.element_id}".lower())
                        + (2 if el.accessible_name else 0)
                        + (1 if el.text else 0)
                    ),
                )
                name = (best.accessible_name or best.text or best.placeholder or "").strip() or None
                return best.role or None, name

        aria_match = re.search(r"""aria-label\s*=\s*['"]([^'"]{2,80})['"]""", snippet)
        if aria_match:
            role_match = re.search(r"""<(button|a|input|select|textarea)\b""", snippet, re.I)
            tag = (role_match.group(1).lower() if role_match else "button")
            role = "link" if tag == "a" else ("textbox" if tag in ("input", "textarea") else "button")
            return role, aria_match.group(1).strip()

        btn_match = re.search(r"""<button[^>]*>\s*([^<{]{2,60})\s*</button>""", snippet, re.I)
        if btn_match:
            return "button", btn_match.group(1).strip()

        return None, None

    def diagnose_failure(
        self,
        repo_id: str,
        evidence: Any,
        *,
        top_k: int = 6,
    ) -> CodeAwareDiagnosis:
        ev = evidence.model_dump() if hasattr(evidence, "model_dump") else dict(evidence or {})
        failure_id = str(ev.get("failure_id") or "FAIL-001")
        failed_selector = (ev.get("failed_selector") or "").strip() or None
        target_url = str(ev.get("current_url") or ev.get("target_url") or "")
        action_desc = str(ev.get("action_description") or "")
        error_msg = str(ev.get("error_message") or "")
        http_status = ev.get("http_status")

        chunks = self._retriever.retrieve(
            repo_id=repo_id,
            query=f"{action_desc} {failed_selector or ''}".strip(),
            failed_selector=failed_selector,
            target_url=target_url,
            action_description=action_desc,
            error_message=error_msg,
            top_k=top_k,
        )

        exact_loc = (
            self._retriever.find_exact_selector_line(repo_id=repo_id, failed_selector=failed_selector)
            if failed_selector
            else None
        )

        test_chunks = [c for c in chunks if c.chunk_type == "test_spec"]
        ui_chunks = [c for c in chunks if c.chunk_type == "ui_component"]
        api_chunks = [c for c in chunks if c.chunk_type == "api_route"]
        other_source = [c for c in chunks if c.chunk_type == "source"]

        test_file_path: Optional[str] = None
        test_line_num: Optional[int] = None
        target_test_file: Optional[str] = None
        if exact_loc:
            test_file_path = exact_loc["file_path"]
            test_line_num = int(exact_loc["line_number"])
            target_test_file = f"{test_file_path}:{test_line_num}"
        elif test_chunks:
            top_t = test_chunks[0]
            test_file_path = top_t.file_path
            test_line_num = top_t.start_line
            target_test_file = f"{top_t.file_path}:{top_t.start_line}"

        suspected_source_file: Optional[str] = None
        inferred_role: Optional[str] = None
        inferred_name: Optional[str] = None

        if http_status and int(http_status) >= 400 and api_chunks:
            top_api = api_chunks[0]
            suspected_source_file = f"{top_api.file_path}:{top_api.start_line}"
            code_root_cause = (
                f"HTTP {http_status} failure correlates with backend route handler in "
                f"{suspected_source_file} ({', '.join(top_api.symbols[:2]) or 'endpoint'})."
            )
            recommended_fix = (
                f"Inspect {suspected_source_file} for server/validation errors before modifying E2E test selectors."
            )
        elif ui_chunks:
            top_ui = ui_chunks[0]
            inferred_role, inferred_name = self._infer_ui_semantics_from_chunk(
                top_ui.snippet,
                f"{failed_selector or ''} {action_desc}",
            )
            if not (inferred_role and inferred_name):
                for candidate_ui in ui_chunks[1:]:
                    cand_role, cand_name = self._infer_ui_semantics_from_chunk(
                        candidate_ui.snippet,
                        f"{failed_selector or ''} {action_desc}",
                    )
                    if cand_role and cand_name:
                        top_ui = candidate_ui
                        inferred_role, inferred_name = cand_role, cand_name
                        break
            suspected_source_file = f"{top_ui.file_path}:{top_ui.start_line}"
            if failed_selector and failed_selector not in top_ui.snippet:
                sem_desc = (
                    f"role='{inferred_role}', accessible name='{inferred_name}'"
                    if (inferred_role and inferred_name)
                    else "updated semantic markup"
                )
                code_root_cause = (
                    f"Selector '{failed_selector}' referenced at {target_test_file or 'test suite'} "
                    f"is absent in {suspected_source_file}; component now renders {sem_desc}."
                )
            else:
                code_root_cause = (
                    f"Matched UI component {suspected_source_file} for selector '{failed_selector or action_desc}'."
                )
            locator_preview = (
                f"page.getByRole('{inferred_role}', {{ name: /{inferred_name}/i }})"
                if (inferred_role and inferred_name)
                else "an accessible ARIA role/label locator"
            )
            recommended_fix = (
                f"Update {target_test_file or 'the E2E spec'} to use {locator_preview} matching {suspected_source_file}."
            )
        elif other_source or test_chunks:
            ref = (other_source[0] if other_source else test_chunks[0])
            suspected_source_file = f"{ref.file_path}:{ref.start_line}"
            code_root_cause = (
                f"Retrieved repository context in {suspected_source_file} "
                f"(score={ref.score:.2f}) matching '{failed_selector or error_msg[:60]}'."
            )
            recommended_fix = (
                f"Replace brittle selector in {target_test_file or suspected_source_file} with semantic ARIA query."
            )
        else:
            code_root_cause = "No matching indexed repository chunks found for this failure."
            recommended_fix = "Index the connected repository or rely on live DOM accessibility tree for healing."

        graph_hops_used = max((ch.graph_hops or 0 for ch in chunks), default=0)
        graph_trace = [
            f"[{ch.chunk_type}] {ch.file_path} ({ch.graph_hops}-hop via {' -> '.join(ch.graph_path)})"
            for ch in chunks
            if ch.graph_hops
        ]

        return CodeAwareDiagnosis(
            failure_id=failure_id,
            repo_id=repo_id,
            target_test_file=target_test_file,
            test_file_path=test_file_path,
            test_line_number=test_line_num,
            suspected_source_file=suspected_source_file,
            inferred_aria_role=inferred_role,
            inferred_accessible_name=inferred_name,
            code_root_cause=code_root_cause,
            recommended_fix=recommended_fix,
            graph_hops_used=graph_hops_used,
            graph_trace=graph_trace,
            retrieved_chunks=chunks,
        )

    @staticmethod
    def format_for_agent_prompt(diag: Optional[CodeAwareDiagnosis], max_chunks: int = 3) -> str:
        if diag is None or not diag.retrieved_chunks:
            return "None"
        lines = [
            f"Code Root Cause: {diag.code_root_cause}",
            f"Target Test File: {diag.target_test_file or 'N/A'}",
            f"Suspected Source File: {diag.suspected_source_file or 'N/A'}",
        ]
        if diag.graph_trace:
            lines.append(f"Graph Traversal: {'; '.join(diag.graph_trace[:4])}")
        if diag.inferred_aria_role or diag.inferred_accessible_name:
            lines.append(
                f"Component ARIA Hint: role={diag.inferred_aria_role or 'N/A'}, "
                f"name={diag.inferred_accessible_name or 'N/A'}"
            )
        for ch in diag.retrieved_chunks[:max_chunks]:
            lines.append(
                f"--- [{ch.chunk_type}] {ch.file_path}:{ch.start_line}-{ch.end_line} (score={ch.score}) ---\n"
                f"{ch.snippet[:700]}"
            )
        return "\n".join(lines)
