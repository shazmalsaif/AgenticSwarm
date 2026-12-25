from __future__ import annotations

import hashlib
import math
import re
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from ..services.persistence_service import PersistenceService, get_persistence_service
from .code_graph import CodeGraphBuilder

ChunkType = Literal["test_spec", "ui_component", "api_route", "source"]

EMBEDDING_DIM = 128

_EXT_LANG_MAP: dict[str, str] = {
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "jsx",
    ".mjs": "javascript",
    ".py": "python",
    ".html": "html",
    ".htm": "html",
    ".vue": "vue",
    ".svelte": "svelte",
    ".css": "css",
}

_SELECTOR_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"""(?:locator|get|find_element)\(\s*(?:By\.[A-Z_]+\s*,\s*)?['"`]([^'"`\n]{2,120})['"`]"""),
    re.compile(r"""getBy(?:Role|Label|Text|Placeholder|TestId)\(\s*['"`]([^'"`\n]{1,80})['"`]"""),
    re.compile(r"""findBy(?:Role|LabelText|Text|TestId)\(\s*['"`]([^'"`\n]{1,80})['"`]"""),
    re.compile(r"""data-(?:testid|cy|test|qa)\s*=\s*['"]([^'"]{1,80})['"]"""),
    re.compile(r"""\bid\s*=\s*['"]([A-Za-z0-9_-]{2,80})['"]"""),
    re.compile(r"""aria-label\s*=\s*['"]([^'"]{2,90})['"]"""),
)

_SYMBOL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"""^\s*(?:export\s+)?(?:async\s+)?(?:function|def|class)\s+([A-Za-z_][A-Za-z0-9_]*)""", re.M),
    re.compile(r"""^\s*(?:export\s+)?const\s+([A-Za-z_][A-Za-z0-9_]*)\s*=""", re.M),
    re.compile(r"""\b(?:test|it|describe)\(\s*['"`]([^'"`\n]{3,90})['"`]"""),
    re.compile(r"""@(?:router|app)\.(?:get|post|put|patch|delete)\(\s*['"]([^'"]{1,90})['"]"""),
)

_BOUNDARY_RE = re.compile(
    r"""^\s*(?:export\s+|async\s+)*(?:def\s+|class\s+|function\s+|test\s*\(|it\s*\(|describe\s*\(|@(?:router|app)\.)"""
)


def split_code_tokens(text: str) -> list[str]:
    """Split camelCase, snake_case, CSS selectors, and identifiers into lowercase tokens."""
    if not text:
        return []
    expanded = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    raw = re.findall(r"[#.]?[A-Za-z0-9][A-Za-z0-9_-]{1,64}", expanded)
    tokens: list[str] = []
    for tok in raw:
        low = tok.lower()
        tokens.append(low)
        stripped = low.lstrip("#.")
        if stripped != low and len(stripped) >= 2:
            tokens.append(stripped)
        for sub in re.split(r"[_-]+", stripped):
            if len(sub) >= 2 and sub != stripped:
                tokens.append(sub)
    return tokens


def compute_code_embedding(text: str, dim: int = EMBEDDING_DIM) -> list[float]:
    """
    Compute an L2-normalized 128-dim feature-hashed embedding over code tokens,
    bigrams, and character trigrams.

    Works offline and with free OpenRouter keys (zero external embedding API latency)
    while aligning directly with PostgreSQL `vector(128)` cosine similarity.
    """
    vec = [0.0] * dim
    tokens = split_code_tokens(text)
    if not tokens:
        return vec

    features: list[tuple[str, float]] = []
    for i, tok in enumerate(tokens[:400]):
        weight = 2.2 if tok.startswith(("#", ".")) else 1.4
        features.append((f"tok:{tok}", weight))
        if i + 1 < len(tokens):
            features.append((f"bi:{tok}_{tokens[i + 1]}", 1.1))
        if len(tok) >= 4:
            for j in range(len(tok) - 2):
                features.append((f"tri:{tok[j:j + 3]}", 0.45))

    for feat, weight in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign * weight

    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 1e-9:
        vec = [round(v / norm, 6) for v in vec]
    return vec


class SourceFileInput(BaseModel):
    """Single repository file supplied for RAG indexing."""

    file_path: str = Field(..., min_length=1)
    content: str = Field(default="")


class IndexedChunk(BaseModel):
    """Line-numbered repository code chunk with extracted UI selectors and symbols."""

    chunk_id: str
    repo_id: str
    file_path: str
    language: str
    chunk_type: ChunkType
    start_line: int
    end_line: int
    symbols: list[str] = Field(default_factory=list)
    selectors: list[str] = Field(default_factory=list)
    content: str
    embedding: list[float] = Field(default_factory=list)


class IndexResult(BaseModel):
    """Structured output returned by `RepositoryIndexer.index_files`."""

    repo_id: str
    indexed_files_count: int
    indexed_files: list[str] = Field(default_factory=list)
    total_chunks: int
    detected_selectors: list[str] = Field(default_factory=list)
    detected_selectors_count: int = 0
    graph_nodes_count: int = 0
    graph_edges_count: int = 0
    storage_backend: str = "memory"
    indexed_at: datetime
    notes: str = ""


class RepositoryIndexer:
    """
    Scans source and E2E test files, extracts selectors/routes/symbols, splits into
    line-preserving chunks, and stores 128-dim embeddings in PostgreSQL (`pgvector`)
    or the persistence fallback store.
    """

    def __init__(
        self,
        persistence: Optional[PersistenceService] = None,
        max_chunk_lines: int = 45,
        overlap_lines: int = 6,
    ) -> None:
        self._persistence = persistence or get_persistence_service()
        self._max_chunk_lines = max(15, max_chunk_lines)
        self._overlap_lines = max(0, min(overlap_lines, self._max_chunk_lines // 3))

    @staticmethod
    def detect_language(file_path: str) -> str:
        ext = PurePosixPath(file_path.replace("\\", "/")).suffix.lower()
        return _EXT_LANG_MAP.get(ext, "text")

    @staticmethod
    def classify_chunk_type(file_path: str, content: str) -> ChunkType:
        norm_path = file_path.replace("\\", "/").lower()
        name = PurePosixPath(norm_path).name

        if (
            any(seg in norm_path for seg in ("/e2e/", "/tests/", "/test/", "/cypress/", "/__tests__/", "playwright"))
            or any(tag in name for tag in (".spec.", ".test.", ".cy.", "test_"))
            or any(tok in content for tok in ("page.locator(", "page.getByRole(", "cy.get(", "webdriver"))
        ):
            return "test_spec"

        if (
            norm_path.endswith((".tsx", ".jsx", ".html", ".vue", ".svelte"))
            or any(tok in content for tok in ("<button", "<input", "<form", "aria-label=", "data-testid="))
        ):
            return "ui_component"

        if any(tok in content for tok in ("@router.", "@app.", "APIRouter(", "NextResponse", "express.Router")):
            return "api_route"

        return "source"

    @staticmethod
    def extract_selectors(content: str) -> list[str]:
        found: list[str] = []
        seen: set[str] = set()
        for idx, pattern in enumerate(_SELECTOR_PATTERNS):
            for match in pattern.finditer(content):
                raw = match.group(1).strip()
                if not raw or len(raw) > 120:
                    continue
                # Normalize bare HTML id="..." matches to `#id` so they pair with CSS selectors
                if idx == 4 and not raw.startswith("#"):
                    normalized = f"#{raw}"
                elif idx == 3 and not raw.startswith("["):
                    normalized = f"[data-testid='{raw}']"
                else:
                    normalized = raw
                if normalized not in seen:
                    seen.add(normalized)
                    found.append(normalized)
        return found[:40]

    @staticmethod
    def extract_symbols(content: str) -> list[str]:
        symbols: list[str] = []
        seen: set[str] = set()
        for pattern in _SYMBOL_PATTERNS:
            for match in pattern.finditer(content):
                sym = match.group(1).strip()
                if sym and sym not in seen:
                    seen.add(sym)
                    symbols.append(sym)
        return symbols[:25]

    def chunk_file(self, repo_id: str, file_path: str, content: str) -> list[IndexedChunk]:
        clean_path = file_path.replace("\\", "/").lstrip("/")
        lines = content.splitlines()
        if not lines:
            return []

        language = self.detect_language(clean_path)
        chunks: list[IndexedChunk] = []
        total = len(lines)
        start_idx = 0
        seq = 1

        while start_idx < total:
            end_idx = min(start_idx + self._max_chunk_lines, total)
            if end_idx < total:
                # Prefer breaking just before a new function, class, route, or test block
                for candidate in range(end_idx, max(start_idx + 12, end_idx - 15), -1):
                    if _BOUNDARY_RE.match(lines[candidate]):
                        end_idx = candidate
                        break

            snippet = "\n".join(lines[start_idx:end_idx]).strip("\r\n")
            if snippet.strip():
                chunk_type = self.classify_chunk_type(clean_path, snippet)
                selectors = self.extract_selectors(snippet)
                symbols = self.extract_symbols(snippet)
                embed_source = (
                    f"file:{clean_path} type:{chunk_type} "
                    f"selectors:{' '.join(selectors)} symbols:{' '.join(symbols)}\n{snippet}"
                )
                chunk_hash = hashlib.sha1(f"{repo_id}:{clean_path}:{start_idx + 1}:{seq}".encode("utf-8")).hexdigest()[:12]
                chunks.append(
                    IndexedChunk(
                        chunk_id=f"chk-{chunk_hash}",
                        repo_id=repo_id,
                        file_path=clean_path,
                        language=language,
                        chunk_type=chunk_type,
                        start_line=start_idx + 1,
                        end_line=end_idx,
                        symbols=symbols,
                        selectors=selectors,
                        content=snippet,
                        embedding=compute_code_embedding(embed_source),
                    )
                )
                seq += 1

            if end_idx >= total:
                break
            next_start = end_idx - self._overlap_lines
            start_idx = next_start if next_start > start_idx else end_idx

        return chunks

    def index_files(
        self,
        repo_id: str,
        files: list[SourceFileInput | dict[str, Any]],
    ) -> IndexResult:
        all_chunks: list[IndexedChunk] = []
        indexed_paths: list[str] = []
        normalized_files: list[tuple[str, str]] = []
        all_selectors: list[str] = []
        seen_selectors: set[str] = set()

        for item in files:
            src = item if isinstance(item, SourceFileInput) else SourceFileInput.model_validate(item)
            clean_path = src.file_path.replace("\\", "/").lstrip("/")
            if not clean_path or not src.content.strip():
                continue
            file_chunks = self.chunk_file(repo_id=repo_id, file_path=clean_path, content=src.content)
            if not file_chunks:
                continue
            indexed_paths.append(clean_path)
            normalized_files.append((clean_path, src.content))
            all_chunks.extend(file_chunks)
            for ch in file_chunks:
                for sel in ch.selectors:
                    if sel not in seen_selectors:
                        seen_selectors.add(sel)
                        all_selectors.append(sel)

        backend_used = self._persistence.replace_repo_chunks(
            repo_id=repo_id,
            chunks=[c.model_dump() for c in all_chunks],
        )
        code_graph = CodeGraphBuilder.build(
            repo_id=repo_id,
            files=normalized_files,
            chunks=all_chunks,
        )
        self._persistence.save_repo_graph(repo_id, code_graph.model_dump(mode="json"))
        now = datetime.now(timezone.utc)
        return IndexResult(
            repo_id=repo_id,
            indexed_files_count=len(indexed_paths),
            indexed_files=indexed_paths,
            total_chunks=len(all_chunks),
            detected_selectors=all_selectors[:100],
            detected_selectors_count=len(all_selectors),
            graph_nodes_count=code_graph.node_count,
            graph_edges_count=code_graph.edge_count,
            storage_backend=backend_used,
            indexed_at=now,
            notes=(
                f"Indexed {len(indexed_paths)} file(s) into {len(all_chunks)} hybrid RAG chunk(s) "
                f"({len(all_selectors)} UI selector(s); "
                f"graph={code_graph.node_count} nodes/{code_graph.edge_count} edges; "
                f"store={backend_used})."
            ),
        )
