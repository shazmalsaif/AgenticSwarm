from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from ..services.persistence_service import PersistenceService, get_persistence_service
from .code_graph import CodeGraph
from .repository_indexer import ChunkType, compute_code_embedding, split_code_tokens

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "when", "waiting",
    "timeout", "ms", "locator", "selector", "element", "error", "failed", "click",
    "page", "http", "https", "www", "com", "dev", "org", "net", "none", "null",
}


def _cosine_dot(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return float(sum(x * y for x, y in zip(a, b)))


def _extract_selector_cores(failed_selector: Optional[str]) -> list[str]:
    """Extract exact and bare core strings from CSS/Playwright/XPath selectors."""
    if not failed_selector:
        return []
    raw = failed_selector.strip()
    cores = [raw]
    # Strip leading '#' or '.' or attribute wrappers like [data-testid='pay-btn']
    if raw.startswith(("#", ".")) and len(raw) > 2:
        cores.append(raw[1:])
    for m in re.finditer(r"""['"]([A-Za-z0-9_.:/-]{2,80})['"]""", raw):
        val = m.group(1).strip()
        if val and val not in cores:
            cores.append(val)
    for m in re.finditer(r"""#([A-Za-z0-9_-]{2,80})""", raw):
        val = m.group(1).strip()
        if val and val not in cores:
            cores.append(val)
    return cores


class RetrievedCodeChunk(BaseModel):
    """Ranked code snippet returned by `CodeRetriever.retrieve`."""

    chunk_id: str
    file_path: str
    language: str = "text"
    chunk_type: ChunkType = "source"
    start_line: int
    end_line: int
    score: float
    vector_score: float = 0.0
    lexical_score: float = 0.0
    graph_score: float = 0.0
    graph_hops: Optional[int] = None
    graph_path: list[str] = Field(default_factory=list)
    matched_terms: list[str] = Field(default_factory=list)
    selectors: list[str] = Field(default_factory=list)
    symbols: list[str] = Field(default_factory=list)
    snippet: str


class CodeRetriever:
    """
    Hybrid Code-Aware Retriever combining:
    1. Cosine similarity over 128-dim embeddings (native PostgreSQL `pgvector` `<=>` or in-memory dot product),
    2. Exact selector & identifier lexical boosting so broken IDs (e.g. `#checkout_btn_v1`),
       routes, and refactored UI components rank reliably at the top.
    """

    def __init__(self, persistence: Optional[PersistenceService] = None) -> None:
        self._persistence = persistence or get_persistence_service()

    def retrieve(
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
        chunks = self._persistence.get_repo_chunks(repo_id)
        if not chunks:
            return []

        allowed_types = set(chunk_types) if chunk_types else None

        url_path = ""
        if target_url:
            try:
                parsed = urlparse(target_url)
                url_path = f"{parsed.path or ''} {parsed.fragment or ''}".strip()
            except Exception:
                url_path = target_url

        composite_query = " ".join(
            part for part in (query, failed_selector or "", action_description or "", url_path, error_message or "") if part
        ).strip()
        if not composite_query:
            composite_query = "test selector component route"

        query_emb = compute_code_embedding(composite_query)
        pgvec_scores = self._persistence.query_pgvector_similarity(
            repo_id=repo_id,
            query_embedding=query_emb,
            limit=max(top_k * 4, 24),
        )

        selector_cores = _extract_selector_cores(failed_selector)
        query_tokens = [
            t for t in split_code_tokens(composite_query)
            if len(t) >= 2 and t not in _STOPWORDS
        ]
        unique_q_tokens = list(dict.fromkeys(query_tokens))[:30]

        scored: list[RetrievedCodeChunk] = []
        for ch in chunks:
            cid = str(ch["chunk_id"])
            content = str(ch.get("content") or "")
            content_low = content.lower()
            file_path = str(ch.get("file_path") or "")
            path_low = file_path.lower()
            selectors = [str(s) for s in (ch.get("selectors") or [])]
            symbols = [str(s) for s in (ch.get("symbols") or [])]

            if pgvec_scores is not None and cid in pgvec_scores:
                vec_sim = max(0.0, min(1.0, float(pgvec_scores[cid])))
            else:
                vec_sim = max(0.0, min(1.0, _cosine_dot(query_emb, list(ch.get("embedding") or []))))

            matched_terms: list[str] = []
            exact_selector_hit = False
            for core in selector_cores:
                core_low = core.lower()
                if core_low and (core_low in content_low or any(core_low in s.lower() for s in selectors)):
                    matched_terms.append(core)
                    exact_selector_hit = True

            token_hits = 0
            for tok in unique_q_tokens:
                if tok in content_low or tok in path_low or any(tok in s.lower() for s in symbols):
                    token_hits += 1
                    if tok not in matched_terms and len(matched_terms) < 8:
                        matched_terms.append(tok)

            token_ratio = (token_hits / max(len(unique_q_tokens), 1)) if unique_q_tokens else 0.0
            lex_score = min(1.0, (0.60 if exact_selector_hit else 0.0) + 0.50 * token_ratio)

            hybrid = 0.42 * vec_sim + 0.58 * lex_score
            if exact_selector_hit:
                hybrid = max(hybrid, 0.86 + 0.12 * min(1.0, vec_sim + token_ratio))

            scored.append(
                RetrievedCodeChunk(
                    chunk_id=cid,
                    file_path=file_path,
                    language=str(ch.get("language") or "text"),
                    chunk_type=ch.get("chunk_type") or "source",
                    start_line=int(ch.get("start_line") or 1),
                    end_line=int(ch.get("end_line") or 1),
                    score=round(min(0.99, hybrid), 4),
                    vector_score=round(vec_sim, 4),
                    lexical_score=round(lex_score, 4),
                    matched_terms=matched_terms,
                    selectors=selectors,
                    symbols=symbols,
                    snippet=content,
                )
            )

        scored.sort(key=lambda item: (item.score, item.lexical_score, item.vector_score), reverse=True)

        if use_graph_expansion and max_graph_hops > 0:
            graph_data = self._persistence.get_repo_graph(repo_id)
            if graph_data:
                try:
                    code_graph = CodeGraph.model_validate(graph_data)
                except Exception:
                    code_graph = None

                if code_graph and code_graph.edges:
                    seed_files: list[str] = []
                    for item in scored:
                        if item.score >= 0.45 and item.file_path not in seed_files:
                            seed_files.append(item.file_path)
                        if len(seed_files) >= 2:
                            break
                    if not seed_files and scored:
                        seed_files.append(scored[0].file_path)

                    expansions = code_graph.expand(
                        seed_files=seed_files,
                        seed_url=target_url,
                        seed_selector=failed_selector,
                        max_hops=max_graph_hops,
                        max_neighbors=max(top_k * 2, 10),
                    )
                    best_by_file: dict[str, RetrievedCodeChunk] = {}
                    for item in scored:
                        prev = best_by_file.get(item.file_path)
                        if prev is None or item.score > prev.score:
                            best_by_file[item.file_path] = item

                    for exp in expansions:
                        target_chunk = best_by_file.get(exp.file_path)
                        if target_chunk is None:
                            continue
                        boosted = min(0.84, max(target_chunk.score, exp.graph_score + 0.15 * target_chunk.score))
                        target_chunk.score = round(boosted, 4)
                        target_chunk.graph_score = round(exp.graph_score, 4)
                        target_chunk.graph_hops = exp.hop_distance
                        target_chunk.graph_path = list(exp.via_edges)

                    scored.sort(
                        key=lambda item: (item.score, item.lexical_score, item.graph_score, item.vector_score),
                        reverse=True,
                    )

        if allowed_types is not None:
            scored = [item for item in scored if item.chunk_type in allowed_types]
        return scored[: max(1, top_k)]

    def find_exact_selector_line(
        self,
        repo_id: str,
        failed_selector: str,
        preferred_file_path: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """
        Locate the exact file and 1-based line number containing `failed_selector`
        within an indexed repository so PR diffs patch the real line.
        """
        chunks = self._persistence.get_repo_chunks(repo_id)
        if not chunks or not failed_selector.strip():
            return None

        cores = _extract_selector_cores(failed_selector)
        ordered_chunks = sorted(
            chunks,
            key=lambda c: (
                0 if (preferred_file_path and c.get("file_path") == preferred_file_path) else 1,
                0 if c.get("chunk_type") == "test_spec" else 1,
            ),
        )

        for ch in ordered_chunks:
            content = str(ch.get("content") or "")
            start_line = int(ch.get("start_line") or 1)
            for offset, line in enumerate(content.splitlines()):
                if any(core and core in line for core in cores):
                    return {
                        "file_path": str(ch["file_path"]),
                        "line_number": start_line + offset,
                        "line_text": line,
                        "chunk_start_line": start_line,
                        "chunk_content": content,
                    }
        return None
