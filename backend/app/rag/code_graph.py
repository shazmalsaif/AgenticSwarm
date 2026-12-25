from __future__ import annotations

import re
from collections import deque
from pathlib import PurePosixPath
from typing import Any, Literal, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, Field

NodeType = Literal["test_spec", "ui_component", "api_route", "source", "selector", "route_path"]
EdgeType = Literal["IMPORTS", "TESTS_SELECTOR", "DEFINES_SELECTOR", "CALLS_API", "EXPOSES_ROUTE"]

_FILE_NODE_TYPES: set[str] = {"test_spec", "ui_component", "api_route", "source"}
_CONNECTOR_NODE_TYPES: set[str] = {"selector", "route_path"}

# JS/TS import/export/require patterns
_JS_IMPORT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"""(?:import|export)\s+(?:type\s+)?(?:[\s\S]*?\s+from\s+)?['"]([^'"]+)['"]"""),
    re.compile(r"""\brequire\(\s*['"]([^'"]+)['"]\s*\)"""),
    re.compile(r"""\bimport\(\s*['"]([^'"]+)['"]\s*\)"""),
)

# Python import patterns
_PY_FROM_IMPORT_RE = re.compile(r"""^\s*from\s+(\.{0,3}[A-Za-z0-9_.]*)\s+import\s+([^\n#]+)""", re.M)
_PY_IMPORT_RE = re.compile(r"""^\s*import\s+([A-Za-z0-9_.,\s]+)""", re.M)

# Frontend / test API & navigation calls
_API_CALL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"""\b(?:fetch|apiFetch)\(\s*[`'"]([^`'"]+)[`'"]"""),
    re.compile(r"""\baxios(?:\.(?:get|post|put|patch|delete|request))?\(\s*[`'"]([^`'"]+)[`'"]"""),
    re.compile(r"""\b(?:page\.goto|cy\.visit)\(\s*[`'"]([^`'"]+)[`'"]"""),
    re.compile(r"""\brequest\.(?:get|post|put|patch|delete)\(\s*[`'"]([^`'"]+)[`'"]"""),
)

# Backend route definitions
_FASTAPI_PREFIX_RE = re.compile(r"""APIRouter\([^)]*prefix\s*=\s*['"]([^'"]+)['"]""", re.S)
_FASTAPI_ROUTER_VAR_RE = re.compile(
    r"""([A-Za-z_][A-Za-z0-9_]*)\s*=\s*APIRouter\([^)]*prefix\s*=\s*['"]([^'"]+)['"]""",
    re.S,
)
_PY_ROUTE_RE = re.compile(r"""@([A-Za-z_][A-Za-z0-9_]*)\.(?:get|post|put|patch|delete|api_route)\(\s*['"]([^'"]*)['"]""")
_EXPRESS_ROUTE_RE = re.compile(r"""\b(?:router|app)\.(?:get|post|put|patch|delete)\(\s*['"]([^'"]+)['"]""")
_REACT_ROUTE_RE = re.compile(r"""<Route[^>]*\bpath\s*=\s*['"]([^'"]+)['"]""")

_EXT_CANDIDATES: tuple[str, ...] = (
    "",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".py",
    ".vue",
    ".svelte",
    "/index.ts",
    "/index.tsx",
    "/index.js",
    "/index.jsx",
    "/__init__.py",
)

_HIGH_PRIORITY_EDGES: set[str] = {"IMPORTS", "CALLS_API", "EXPOSES_ROUTE"}


class CodeGraphNode(BaseModel):
    """Node in the lightweight in-process repository code knowledge graph."""

    id: str
    node_type: NodeType
    label: str
    file_path: Optional[str] = None
    chunk_ids: list[str] = Field(default_factory=list)


class CodeGraphEdge(BaseModel):
    """Directed edge linking files, selectors, and API/page routes."""

    source: str
    target: str
    edge_type: EdgeType
    detail: Optional[str] = None


class CodeGraphExpansion(BaseModel):
    """Neighbor file discovered via 1–2 hop BFS traversal across `CodeGraph`."""

    file_path: str
    node_type: NodeType
    hop_distance: int
    graph_score: float
    via_edges: list[str] = Field(default_factory=list)


def _norm_posix(path: str) -> str:
    return path.replace("\\", "/").lstrip("/").strip()


def _collapse_posix(path: str) -> str:
    parts: list[str] = []
    for seg in path.replace("\\", "/").split("/"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            if parts:
                parts.pop()
            continue
        parts.append(seg)
    return "/".join(parts)


class CodeGraph(BaseModel):
    """Pure-Python directed code knowledge graph persisted as JSON/JSONB."""

    repo_id: str
    nodes: dict[str, CodeGraphNode] = Field(default_factory=dict)
    edges: list[CodeGraphEdge] = Field(default_factory=list)

    @property
    def node_count(self) -> int:
        return len(self.nodes)

    @property
    def edge_count(self) -> int:
        return len(self.edges)

    def _build_adjacency(self) -> dict[str, list[tuple[str, str]]]:
        adj: dict[str, list[tuple[str, str]]] = {}
        for edge in self.edges:
            adj.setdefault(edge.source, []).append((edge.target, edge.edge_type))
            adj.setdefault(edge.target, []).append((edge.source, edge.edge_type))
        return adj

    def expand(
        self,
        seed_files: list[str],
        *,
        seed_url: Optional[str] = None,
        seed_selector: Optional[str] = None,
        max_hops: int = 3,
        max_neighbors: int = 10,
    ) -> list[CodeGraphExpansion]:
        """
        File-centric BFS expansion from seed files, URL route, and/or selector.

        Passing through connector hub nodes (`selector:*`, `route:*`) costs 0 hops;
        stepping into a `file:*` node costs 1 hop. Guarantees cycle safety and
        caps scores below exact selector-hit confidence (>= 0.86).
        """
        if not self.nodes or not self.edges or max_hops <= 0:
            return []

        adj = self._build_adjacency()
        seed_file_ids: set[str] = set()
        queue: deque[tuple[str, int, list[str]]] = deque()
        best_hops: dict[str, int] = {}

        for fp in seed_files:
            nid = f"file:{_norm_posix(fp)}"
            if nid in self.nodes and nid not in best_hops:
                seed_file_ids.add(nid)
                best_hops[nid] = 0
                queue.append((nid, 0, []))

        if seed_url:
            norm_route = CodeGraphBuilder.normalize_route_path(seed_url)
            if norm_route:
                rid = f"route:{norm_route}"
                if rid in self.nodes and rid not in best_hops:
                    best_hops[rid] = 0
                    queue.append((rid, 0, [f"ROUTE:{norm_route}"]))

        if seed_selector:
            sel_key = CodeGraphBuilder.normalize_selector_key(seed_selector)
            if sel_key:
                sid = f"selector:{sel_key}"
                if sid in self.nodes and sid not in best_hops:
                    best_hops[sid] = 0
                    queue.append((sid, 0, [f"SELECTOR:{sel_key}"]))

        if not queue:
            return []

        discovered: dict[str, CodeGraphExpansion] = {}

        while queue:
            curr_id, curr_hops, curr_path = queue.popleft()
            if curr_hops >= max_hops and curr_id in seed_file_ids:
                continue

            for nbr_id, edge_type in adj.get(curr_id, ()):
                nbr_node = self.nodes.get(nbr_id)
                if nbr_node is None:
                    continue

                is_file = nbr_node.node_type in _FILE_NODE_TYPES
                next_hops = curr_hops + (1 if is_file else 0)
                if next_hops > max_hops:
                    continue

                prev_best = best_hops.get(nbr_id)
                if prev_best is not None and prev_best <= next_hops:
                    continue

                best_hops[nbr_id] = next_hops
                next_path = [*curr_path, edge_type]

                if is_file and nbr_id not in seed_file_ids and nbr_node.file_path:
                    edge_bonus = 0.04 if any(e in _HIGH_PRIORITY_EDGES for e in next_path) else 0.0
                    if next_hops == 1:
                        score = min(0.80, 0.76 + edge_bonus)
                    elif next_hops == 2:
                        score = min(0.66, 0.62 + edge_bonus)
                    elif next_hops == 3:
                        score = min(0.54, 0.50 + edge_bonus)
                    else:
                        score = max(0.40, 0.50 - 0.08 * (next_hops - 3))
                    score = min(0.82, round(score, 4))

                    existing = discovered.get(nbr_node.file_path)
                    if existing is None or score > existing.graph_score or (
                        score == existing.graph_score and next_hops < existing.hop_distance
                    ):
                        discovered[nbr_node.file_path] = CodeGraphExpansion(
                            file_path=nbr_node.file_path,
                            node_type=nbr_node.node_type,
                            hop_distance=next_hops,
                            graph_score=score,
                            via_edges=next_path,
                        )

                if next_hops < max_hops or nbr_node.node_type in _CONNECTOR_NODE_TYPES:
                    queue.append((nbr_id, next_hops, next_path))

        results = list(discovered.values())
        results.sort(key=lambda item: (item.graph_score, -item.hop_distance, item.file_path), reverse=True)
        return results[: max(1, max_neighbors)]


class CodeGraphBuilder:
    """Static builder constructing a `CodeGraph` from indexed repository files and chunks."""

    @staticmethod
    def normalize_route_path(raw: str) -> Optional[str]:
        """Normalize a URL or route pattern; returns None for empty or bare '/'."""
        if not raw:
            return None
        val = raw.strip()
        if not val or val.startswith(("#", "mailto:", "tel:", "javascript:")):
            return None

        if "://" in val:
            try:
                val = urlparse(val).path or ""
            except Exception:
                return None

        # Strip query string and fragment
        val = val.split("?", 1)[0].split("#", 1)[0].strip()
        if not val:
            return None
        if not val.startswith("/"):
            return None

        # Normalize dynamic segments (${id}, :id, {id}, [id]) -> {param}
        segments: list[str] = []
        for seg in val.split("/"):
            if not seg:
                continue
            if (
                seg.startswith("${") and seg.endswith("}")
                or seg.startswith(":")
                or (seg.startswith("{") and seg.endswith("}"))
                or (seg.startswith("[") and seg.endswith("]"))
            ):
                segments.append("{param}")
            else:
                segments.append(seg.lower())

        if not segments:
            return None
        return "/" + "/".join(segments)

    @staticmethod
    def normalize_selector_key(raw: str) -> Optional[str]:
        """Normalize CSS/Playwright/testid selectors so `#btn_v1` and `btn_v1` link."""
        if not raw:
            return None
        val = raw.strip()
        if not val:
            return None

        testid = re.search(r"""data-(?:testid|cy|test|qa)\s*=\s*['"]?([A-Za-z0-9_.:-]+)['"]?""", val, re.I)
        if testid:
            return testid.group(1).strip().lower()

        quoted = re.search(r"""['"]([A-Za-z0-9_.:/\s-]{2,80})['"]""", val)
        if quoted and ("getBy" in val or "locator" in val or "find_element" in val):
            val = quoted.group(1).strip()

        val = val.lstrip("#.").strip()
        if len(val) < 2:
            return None
        return val.lower()

    @staticmethod
    def _dominant_file_type(chunks_for_file: list[dict[str, Any]]) -> NodeType:
        priority: dict[str, int] = {
            "test_spec": 4,
            "api_route": 3,
            "ui_component": 2,
            "source": 1,
        }
        best = "source"
        best_rank = 0
        for ch in chunks_for_file:
            ctype = str(ch.get("chunk_type") or "source")
            rank = priority.get(ctype, 1)
            if rank > best_rank:
                best_rank = rank
                best = ctype
        return best  # type: ignore[return-value]

    @staticmethod
    def _resolve_import_path(
        source_file: str,
        specifier: str,
        known_files: set[str],
        suffix_index: dict[str, list[str]],
    ) -> Optional[str]:
        spec = specifier.strip()
        if not spec:
            return None

        src_dir = str(PurePosixPath(source_file).parent)
        if src_dir == ".":
            src_dir = ""

        candidates: list[str] = []
        if spec.startswith(("./", "../")):
            base = _collapse_posix(f"{src_dir}/{spec}" if src_dir else spec)
            candidates.append(base)
        elif spec.startswith("@/"):
            rel = spec[2:].lstrip("/")
            candidates.extend([rel, f"src/{rel}", f"frontend/{rel}", f"frontend/src/{rel}"])
        elif spec.startswith(".") and not spec.startswith("./"):
            # Python relative import like ".models" or "..services.foo"
            dots = len(spec) - len(spec.lstrip("."))
            rest = spec.lstrip(".").replace(".", "/")
            parent_parts = [p for p in src_dir.split("/") if p]
            up = max(0, dots - 1)
            base_dir = "/".join(parent_parts[: max(0, len(parent_parts) - up)])
            combined = _collapse_posix(f"{base_dir}/{rest}" if rest else base_dir)
            if combined:
                candidates.append(combined)
        elif "/" not in spec and "." in spec:
            # Python absolute dotted import like "app.api.orders"
            rel = spec.replace(".", "/")
            candidates.extend([rel, f"backend/{rel}", f"src/{rel}"])
        else:
            return None

        for cand in candidates:
            clean = _collapse_posix(cand)
            if not clean:
                continue
            for ext in _EXT_CANDIDATES:
                probe = f"{clean}{ext}"
                if probe in known_files and probe != source_file:
                    return probe
            # Unambiguous suffix match (handles monorepo prefixes like frontend/ or backend/)
            for ext in (".ts", ".tsx", ".js", ".jsx", ".py", ""):
                key = f"{clean}{ext}".lower()
                matches = [m for m in suffix_index.get(key, []) if m != source_file]
                if len(matches) == 1:
                    return matches[0]
        return None

    @staticmethod
    def _extract_file_imports(
        file_path: str,
        content: str,
        known_files: set[str],
        suffix_index: dict[str, list[str]],
    ) -> list[tuple[str, str]]:
        resolved: list[tuple[str, str]] = []
        seen: set[str] = set()
        ext = PurePosixPath(file_path).suffix.lower()

        if ext in {".ts", ".tsx", ".js", ".jsx", ".mjs", ".vue", ".svelte"}:
            for pat in _JS_IMPORT_PATTERNS:
                for m in pat.finditer(content):
                    spec = m.group(1).strip()
                    target = CodeGraphBuilder._resolve_import_path(file_path, spec, known_files, suffix_index)
                    if target and target not in seen:
                        seen.add(target)
                        resolved.append((target, spec))
        elif ext == ".py":
            for m in _PY_FROM_IMPORT_RE.finditer(content):
                mod = m.group(1).strip()
                names = [n.strip().split(" as ")[0].strip() for n in m.group(2).split(",")]
                target = CodeGraphBuilder._resolve_import_path(file_path, mod, known_files, suffix_index)
                if target and target not in seen:
                    seen.add(target)
                    resolved.append((target, mod))
                for name in names:
                    if not name or name == "*":
                        continue
                    sub_mod = f"{mod}.{name}" if mod and not mod.endswith(".") else f"{mod}{name}"
                    sub_target = CodeGraphBuilder._resolve_import_path(file_path, sub_mod, known_files, suffix_index)
                    if sub_target and sub_target not in seen:
                        seen.add(sub_target)
                        resolved.append((sub_target, sub_mod))
            for m in _PY_IMPORT_RE.finditer(content):
                for raw_mod in m.group(1).split(","):
                    mod = raw_mod.strip().split(" as ")[0].strip()
                    target = CodeGraphBuilder._resolve_import_path(file_path, mod, known_files, suffix_index)
                    if target and target not in seen:
                        seen.add(target)
                        resolved.append((target, mod))
        return resolved

    @classmethod
    def _extract_exposed_routes(cls, file_path: str, content: str) -> list[str]:
        routes: list[str] = []
        seen: set[str] = set()

        def _add(raw_path: str) -> None:
            norm = cls.normalize_route_path(raw_path)
            if norm and norm not in seen:
                seen.add(norm)
                routes.append(norm)

        # FastAPI APIRouter prefix mapping
        router_prefixes: dict[str, str] = {}
        for m in _FASTAPI_ROUTER_VAR_RE.finditer(content):
            router_prefixes[m.group(1)] = m.group(2).rstrip("/")
        default_prefix = ""
        if not router_prefixes:
            pm = _FASTAPI_PREFIX_RE.search(content)
            if pm:
                default_prefix = pm.group(1).rstrip("/")

        for m in _PY_ROUTE_RE.finditer(content):
            var_name, sub_path = m.group(1), m.group(2).strip()
            prefix = router_prefixes.get(var_name, default_prefix)
            if prefix:
                combined = f"{prefix}/{sub_path.lstrip('/')}" if sub_path else prefix
            else:
                combined = sub_path
            _add(combined)

        # Express routes
        for m in _EXPRESS_ROUTE_RE.finditer(content):
            _add(m.group(1))

        # React Router <Route path="...">
        for m in _REACT_ROUTE_RE.finditer(content):
            _add(m.group(1))

        # Next.js App Router / Pages Router file conventions
        norm_file = _norm_posix(file_path)
        next_api = re.search(r"""(?:^|/)app/(api(?:/[^/]+)*)/route\.[jt]sx?$""", norm_file)
        if next_api:
            _add("/" + next_api.group(1))
        next_page = re.search(r"""(?:^|/)app/(.+?)/page\.[jt]sx?$""", norm_file)
        if next_page:
            cleaned = "/".join(seg for seg in next_page.group(1).split("/") if not (seg.startswith("(") and seg.endswith(")")))
            if cleaned:
                _add("/" + cleaned)
        pages_route = re.search(r"""(?:^|/)pages/(.+?)\.[jt]sx?$""", norm_file)
        if pages_route:
            route_part = re.sub(r"""/index$""", "", pages_route.group(1))
            if route_part and route_part not in {"_app", "_document", "_error"}:
                _add("/" + route_part)

        return routes

    @classmethod
    def _extract_called_routes(cls, content: str) -> list[str]:
        routes: list[str] = []
        seen: set[str] = set()
        for pat in _API_CALL_PATTERNS:
            for m in pat.finditer(content):
                norm = cls.normalize_route_path(m.group(1))
                if norm and norm not in seen:
                    seen.add(norm)
                    routes.append(norm)
        return routes

    @classmethod
    def build(
        cls,
        repo_id: str,
        files: list[tuple[str, str]],
        chunks: list[Any],
    ) -> CodeGraph:
        """Build a directed `CodeGraph` from repository files and their indexed chunks."""
        chunk_dicts = [c.model_dump() if hasattr(c, "model_dump") else dict(c) for c in chunks]
        chunks_by_file: dict[str, list[dict[str, Any]]] = {}
        for ch in chunk_dicts:
            fp = _norm_posix(str(ch.get("file_path") or ""))
            if fp:
                chunks_by_file.setdefault(fp, []).append(ch)

        file_contents: dict[str, str] = {}
        for fp, content in files:
            clean = _norm_posix(fp)
            if clean:
                file_contents[clean] = content

        known_files = set(file_contents.keys()) | set(chunks_by_file.keys())
        suffix_index: dict[str, list[str]] = {}
        for kf in known_files:
            parts = kf.split("/")
            for i in range(len(parts)):
                suf = "/".join(parts[i:]).lower()
                suffix_index.setdefault(suf, []).append(kf)

        nodes: dict[str, CodeGraphNode] = {}
        edges: list[CodeGraphEdge] = []
        seen_edges: set[tuple[str, str, str]] = set()

        def _ensure_node(
            node_id: str,
            node_type: NodeType,
            label: str,
            file_path: Optional[str] = None,
            chunk_ids: Optional[list[str]] = None,
        ) -> None:
            if node_id not in nodes:
                nodes[node_id] = CodeGraphNode(
                    id=node_id,
                    node_type=node_type,
                    label=label,
                    file_path=file_path,
                    chunk_ids=list(chunk_ids or []),
                )
            elif chunk_ids:
                existing = set(nodes[node_id].chunk_ids)
                for cid in chunk_ids:
                    if cid not in existing:
                        nodes[node_id].chunk_ids.append(cid)
                        existing.add(cid)

        def _add_edge(source: str, target: str, edge_type: EdgeType, detail: Optional[str] = None) -> None:
            key = (source, target, edge_type)
            if source == target or key in seen_edges:
                return
            seen_edges.add(key)
            edges.append(CodeGraphEdge(source=source, target=target, edge_type=edge_type, detail=detail))

        # 1. File nodes + selector edges from chunks
        for fp in sorted(known_files):
            fchunks = chunks_by_file.get(fp, [])
            ftype = cls._dominant_file_type(fchunks)
            fnode_id = f"file:{fp}"
            _ensure_node(
                fnode_id,
                ftype,
                PurePosixPath(fp).name,
                file_path=fp,
                chunk_ids=[str(c.get("chunk_id")) for c in fchunks if c.get("chunk_id")],
            )

            for ch in fchunks:
                ctype = str(ch.get("chunk_type") or ftype)
                edge_type: EdgeType = "TESTS_SELECTOR" if ctype == "test_spec" else "DEFINES_SELECTOR"
                for sel in ch.get("selectors") or []:
                    sel_key = cls.normalize_selector_key(str(sel))
                    if not sel_key:
                        continue
                    snode_id = f"selector:{sel_key}"
                    _ensure_node(snode_id, "selector", str(sel).strip()[:80])
                    _add_edge(fnode_id, snode_id, edge_type, detail=str(sel).strip()[:80])

        # 2. Import edges + route/API edges from raw file contents
        for fp in sorted(file_contents.keys()):
            content = file_contents[fp]
            fnode_id = f"file:{fp}"

            for target_fp, raw_spec in cls._extract_file_imports(fp, content, known_files, suffix_index):
                _add_edge(fnode_id, f"file:{target_fp}", "IMPORTS", detail=raw_spec)

            for route in cls._extract_exposed_routes(fp, content):
                rnode_id = f"route:{route}"
                _ensure_node(rnode_id, "route_path", route)
                _add_edge(fnode_id, rnode_id, "EXPOSES_ROUTE", detail=route)

            for route in cls._extract_called_routes(content):
                rnode_id = f"route:{route}"
                _ensure_node(rnode_id, "route_path", route)
                _add_edge(fnode_id, rnode_id, "CALLS_API", detail=route)

        return CodeGraph(repo_id=repo_id, nodes=nodes, edges=edges)
