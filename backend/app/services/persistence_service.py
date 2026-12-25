from __future__ import annotations

import copy
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from typing import Any, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

MAX_RUNS_IN_RAM = max(1, int(os.getenv("MAX_RUNS_IN_RAM", "8")))
MAX_FINDINGS_IN_RAM = max(1, int(os.getenv("MAX_FINDINGS_IN_RAM", "20")))
MAX_DOM_SNAPSHOT_CHARS = 8000
MEDIA_TTL_HOURS = float(os.getenv("MEDIA_TTL_HOURS", "12"))


def _json_safe(value: Any) -> Any:
    """Recursively convert datetimes and Pydantic objects into JSON-serializable primitives."""
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


def _parse_dt(val: Any) -> datetime:
    if isinstance(val, datetime):
        return val if val.tzinfo is not None else val.replace(tzinfo=timezone.utc)
    if isinstance(val, str) and val:
        try:
            dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def _extract_video_filenames(payload: dict[str, Any]) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()

    def _add(url: Any) -> None:
        if not isinstance(url, str) or not url.strip():
            return
        name = Path(url.split("?", 1)[0]).name
        if name and name not in seen:
            seen.add(name)
            names.append(name)

    for v in payload.get("video_urls") or []:
        _add(v)
    for art in payload.get("trace_artifacts") or []:
        if isinstance(art, dict):
            _add(art.get("video_url"))
    for nav in payload.get("navigation_results") or []:
        if isinstance(nav, dict):
            _add(nav.get("video_url"))
    return names


def _count_run_screenshots(payload: dict[str, Any]) -> int:
    count = 0
    for art in payload.get("trace_artifacts") or []:
        if not isinstance(art, dict):
            continue
        for ev in art.get("events") or []:
            if isinstance(ev, dict) and ev.get("screenshot_b64"):
                count += 1
    for nav in payload.get("navigation_results") or []:
        if not isinstance(nav, dict):
            continue
        if nav.get("screenshot_b64"):
            count += 1
        for st in nav.get("steps") or []:
            if isinstance(st, dict) and st.get("screenshot_b64"):
                count += 1
    return count


def _run_has_media(payload: dict[str, Any]) -> bool:
    if _count_run_screenshots(payload) > 0:
        return True
    if _extract_video_filenames(payload):
        return True
    cfg = payload.get("config_snapshot")
    if isinstance(cfg, dict) and cfg.get("dom_snapshot"):
        return True
    return False


def _strip_run_media(payload: dict[str, Any]) -> tuple[dict[str, Any], int, list[str]]:
    cleaned = copy.deepcopy(payload)
    removed_screenshots = 0
    removed_videos = _extract_video_filenames(cleaned)

    for art in cleaned.get("trace_artifacts") or []:
        if not isinstance(art, dict):
            continue
        art["video_url"] = None
        for ev in art.get("events") or []:
            if isinstance(ev, dict) and ev.get("screenshot_b64"):
                ev["screenshot_b64"] = None
                removed_screenshots += 1

    for nav in cleaned.get("navigation_results") or []:
        if not isinstance(nav, dict):
            continue
        nav["video_url"] = None
        if nav.get("screenshot_b64"):
            nav["screenshot_b64"] = None
            removed_screenshots += 1
        for st in nav.get("steps") or []:
            if isinstance(st, dict) and st.get("screenshot_b64"):
                st["screenshot_b64"] = None
                removed_screenshots += 1

    cleaned["video_urls"] = []
    cfg = cleaned.get("config_snapshot")
    if isinstance(cfg, dict) and cfg.get("dom_snapshot"):
        cfg["dom_snapshot"] = None
    cleaned["has_media"] = False
    return cleaned, removed_screenshots, removed_videos


def _lightweight_run_summary(payload: dict[str, Any]) -> dict[str, Any]:
    summary = dict(payload)
    summary["has_media"] = bool(payload.get("has_media") or _run_has_media(payload))
    summary["trace_artifacts"] = []
    summary["navigation_results"] = []
    cfg = payload.get("config_snapshot")
    if isinstance(cfg, dict):
        cfg_copy = dict(cfg)
        cfg_copy.pop("dom_snapshot", None)
        summary["config_snapshot"] = cfg_copy
    return summary


def _strip_finding_media(payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    cleaned = copy.deepcopy(payload)
    removed = 1 if cleaned.get("screenshot_b64") else 0
    cleaned["screenshot_b64"] = None
    cleaned["dom_excerpt"] = None
    cleaned["has_screenshot"] = False
    return cleaned, removed


def _lightweight_finding_summary(payload: dict[str, Any]) -> dict[str, Any]:
    summary = dict(payload)
    summary["has_screenshot"] = bool(payload.get("has_screenshot") or payload.get("screenshot_b64"))
    summary["screenshot_b64"] = None
    summary["dom_excerpt"] = None
    return summary


def _trim_cache_locked(store: dict[str, dict[str, Any]], max_items: int) -> None:
    if len(store) <= max_items:
        return
    ordered = sorted(store.items(), key=lambda kv: _parse_dt(kv[1].get("created_at")))
    for key, _ in ordered[: len(ordered) - max_items]:
        store.pop(key, None)


def _resolve_videos_dir(videos_dir: Optional[Path] = None) -> Path:
    if videos_dir is not None:
        return Path(videos_dir)
    from ..browser.trace_manager import get_trace_manager

    return get_trace_manager().artifacts_dir / "videos"


def _delete_video_files(filenames: list[str], videos_dir: Optional[Path] = None) -> int:
    if not filenames:
        return 0
    target_dir = _resolve_videos_dir(videos_dir)
    if not target_dir.is_dir():
        return 0
    removed = 0
    for raw_name in filenames:
        safe = Path(raw_name).name
        if not safe:
            continue
        candidate = target_dir / safe
        try:
            if candidate.is_file():
                candidate.unlink(missing_ok=True)
                removed += 1
        except OSError as exc:
            logger.warning("[PersistenceService] Failed removing video %s: %s", candidate, exc)
    return removed


def _estimate_bytes(value: Any) -> int:
    try:
        return len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))
    except Exception:
        return 0


def _estimate_run_media_bytes(payload: dict[str, Any]) -> int:
    total = 0
    for art in payload.get("trace_artifacts") or []:
        if not isinstance(art, dict):
            continue
        for ev in art.get("events") or []:
            if isinstance(ev, dict) and isinstance(ev.get("screenshot_b64"), str):
                total += len(ev["screenshot_b64"])
    for nav in payload.get("navigation_results") or []:
        if not isinstance(nav, dict):
            continue
        if isinstance(nav.get("screenshot_b64"), str):
            total += len(nav["screenshot_b64"])
        for st in nav.get("steps") or []:
            if isinstance(st, dict) and isinstance(st.get("screenshot_b64"), str):
                total += len(st["screenshot_b64"])
    cfg = payload.get("config_snapshot")
    if isinstance(cfg, dict) and isinstance(cfg.get("dom_snapshot"), str):
        total += len(cfg["dom_snapshot"])
    return total


def _matches_user(record_user_id: Any, target_user_id: Optional[int]) -> bool:
    if target_user_id is None:
        return True
    return record_user_id == target_user_id


class PersistenceService:
    """
    Write-through persistence layer backed by PostgreSQL (+ optional pgvector)
    with strict per-user scoping, bounded RAM caching, and 12-hour screenshot TTL.
    """

    def __init__(
        self,
        *,
        enable_db: bool = True,
        cooldown_seconds: float = 30.0,
        max_runs_in_ram: Optional[int] = None,
        max_findings_in_ram: Optional[int] = None,
    ) -> None:
        self._enable_db = enable_db
        self._cooldown_seconds = cooldown_seconds
        self._max_runs_in_ram = max(1, int(max_runs_in_ram if max_runs_in_ram is not None else MAX_RUNS_IN_RAM))
        self._max_findings_in_ram = max(1, int(max_findings_in_ram if max_findings_in_ram is not None else MAX_FINDINGS_IN_RAM))
        self._db_backoff_until: float = 0.0
        self._lock = RLock()

        # Bounded in-memory caches (never bulk-hydrated with screenshots)
        self._repositories: dict[str, dict[str, Any]] = {}
        self._chunks_by_repo: dict[str, list[dict[str, Any]]] = {}
        self._graphs_by_repo: dict[str, dict[str, Any]] = {}
        self._test_runs: dict[str, dict[str, Any]] = {}
        self._findings: dict[str, dict[str, Any]] = {}

    def _db_ready(self) -> bool:
        return self._enable_db and (time.monotonic() >= self._db_backoff_until)

    def _trip_breaker(self, exc: Exception) -> None:
        self._db_backoff_until = time.monotonic() + self._cooldown_seconds
        logger.debug("[PersistenceService] PostgreSQL unavailable, using in-memory store for %.0fs: %s", self._cooldown_seconds, exc)

    def storage_backend_name(self) -> str:
        if not self._db_ready():
            return "memory"
        try:
            from ..database.connection import SessionLocal, is_pgvector_available

            db = SessionLocal()
            try:
                db.execute(text("SELECT 1"))
                return "pgvector" if is_pgvector_available() else "postgresql"
            finally:
                db.close()
        except Exception as exc:
            self._trip_breaker(exc)
            return "memory"

    # ------------------------------------------------------------------
    # Repositories
    # ------------------------------------------------------------------
    def _repo_row_to_dict(self, row: Any) -> dict[str, Any]:
        return {
            "id": row.id,
            "user_id": row.user_id,
            "project_id": row.project_id,
            "repo_url": row.repo_url,
            "branch": row.branch,
            "framework": row.framework,
            "test_directory": row.test_directory,
            "auto_pr_enabled": bool(row.auto_pr_enabled),
            "index_summary": row.index_summary_json or {},
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }

    def save_repository(self, repo: Any, user_id: Optional[int] = None) -> dict[str, Any]:
        payload = _json_safe(repo)
        repo_id = str(payload["id"])
        effective_user_id = user_id if user_id is not None else payload.get("user_id")
        if effective_user_id is not None:
            payload["user_id"] = effective_user_id
        with self._lock:
            self._repositories[repo_id] = payload

        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import RepositoryRecord

                db = SessionLocal()
                try:
                    existing = db.query(RepositoryRecord).filter(RepositoryRecord.id == repo_id).first()
                    if existing:
                        if effective_user_id is not None:
                            existing.user_id = effective_user_id
                        existing.project_id = payload.get("project_id")
                        existing.repo_url = payload["repo_url"]
                        existing.branch = payload.get("branch", "main")
                        existing.framework = payload.get("framework", "playwright")
                        existing.test_directory = payload.get("test_directory", "e2e")
                        existing.auto_pr_enabled = bool(payload.get("auto_pr_enabled", False))
                        existing.index_summary_json = payload.get("index_summary") or {}
                        existing.updated_at = _parse_dt(payload.get("updated_at"))
                    else:
                        db.add(
                            RepositoryRecord(
                                id=repo_id,
                                user_id=effective_user_id,
                                project_id=payload.get("project_id"),
                                repo_url=payload["repo_url"],
                                branch=payload.get("branch", "main"),
                                framework=payload.get("framework", "playwright"),
                                test_directory=payload.get("test_directory", "e2e"),
                                auto_pr_enabled=bool(payload.get("auto_pr_enabled", False)),
                                index_summary_json=payload.get("index_summary") or {},
                                created_at=_parse_dt(payload.get("created_at")),
                                updated_at=_parse_dt(payload.get("updated_at")),
                            )
                        )
                    db.commit()
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)
        return payload

    def get_repository(self, repo_id: str, user_id: Optional[int] = None) -> Optional[dict[str, Any]]:
        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import RepositoryRecord

                db = SessionLocal()
                try:
                    q = db.query(RepositoryRecord).filter(RepositoryRecord.id == repo_id)
                    if user_id is not None:
                        q = q.filter(RepositoryRecord.user_id == user_id)
                    row = q.first()
                    if row is None:
                        return None
                    loaded = self._repo_row_to_dict(row)
                    with self._lock:
                        self._repositories[repo_id] = loaded
                    return dict(loaded)
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)

        with self._lock:
            item = self._repositories.get(repo_id)
            if item and _matches_user(item.get("user_id"), user_id):
                return dict(item)
            return None

    def list_repositories(
        self,
        project_id: Optional[str] = None,
        user_id: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import RepositoryRecord

                db = SessionLocal()
                try:
                    q = db.query(RepositoryRecord)
                    if user_id is not None:
                        q = q.filter(RepositoryRecord.user_id == user_id)
                    if project_id:
                        q = q.filter(RepositoryRecord.project_id == project_id)
                    rows = q.order_by(RepositoryRecord.created_at.desc()).all()
                    return [self._repo_row_to_dict(r) for r in rows]
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)

        with self._lock:
            items = [
                dict(v)
                for v in self._repositories.values()
                if _matches_user(v.get("user_id"), user_id)
            ]
        if project_id:
            items = [r for r in items if r.get("project_id") == project_id]
        items.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
        return items

    def delete_repository(self, repo_id: str, user_id: Optional[int] = None) -> bool:
        existing = self.get_repository(repo_id, user_id=user_id)
        if user_id is not None and existing is None:
            return False

        with self._lock:
            existed = existing is not None
            existed = (self._repositories.pop(repo_id, None) is not None) or existed
            existed = (self._chunks_by_repo.pop(repo_id, None) is not None) or existed
            existed = (self._graphs_by_repo.pop(repo_id, None) is not None) or existed

        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import CodeChunkRecord, CodeGraphRecord, RepositoryRecord

                db = SessionLocal()
                try:
                    db.query(CodeChunkRecord).filter(CodeChunkRecord.repo_id == repo_id).delete()
                    db.query(CodeGraphRecord).filter(CodeGraphRecord.repo_id == repo_id).delete()
                    q = db.query(RepositoryRecord).filter(RepositoryRecord.id == repo_id)
                    if user_id is not None:
                        q = q.filter(RepositoryRecord.user_id == user_id)
                    deleted = q.delete()
                    db.commit()
                    existed = existed or bool(deleted)
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)
        return existed

    # ------------------------------------------------------------------
    # RAG Code Chunks (PostgreSQL + optional pgvector)
    # ------------------------------------------------------------------
    def replace_repo_chunks(self, repo_id: str, chunks: list[dict[str, Any]]) -> str:
        serialized = [_json_safe(c) for c in chunks]
        with self._lock:
            self._chunks_by_repo[repo_id] = serialized

        if not self._db_ready():
            return "memory"

        try:
            from ..database.connection import SessionLocal, is_pgvector_available
            from ..database.models import CodeChunkRecord

            db = SessionLocal()
            try:
                db.query(CodeChunkRecord).filter(CodeChunkRecord.repo_id == repo_id).delete()
                for ch in serialized:
                    db.add(
                        CodeChunkRecord(
                            id=str(ch["chunk_id"]),
                            repo_id=repo_id,
                            file_path=str(ch["file_path"]),
                            language=str(ch.get("language") or "text"),
                            chunk_type=str(ch.get("chunk_type") or "source"),
                            start_line=int(ch.get("start_line") or 1),
                            end_line=int(ch.get("end_line") or 1),
                            symbols_json=list(ch.get("symbols") or []),
                            selectors_json=list(ch.get("selectors") or []),
                            content=str(ch.get("content") or ""),
                            embedding_json=list(ch.get("embedding") or []),
                        )
                    )
                db.commit()

                if is_pgvector_available():
                    try:
                        for ch in serialized:
                            emb = ch.get("embedding") or []
                            if len(emb) == 128:
                                vec_lit = "[" + ",".join(f"{float(x):.6f}" for x in emb) + "]"
                                db.execute(
                                    text(
                                        "UPDATE agenticswarm.code_chunks "
                                        "SET embedding_vec = CAST(:vec AS vector) "
                                        "WHERE id = :cid"
                                    ),
                                    {"vec": vec_lit, "cid": str(ch["chunk_id"])},
                                )
                        db.commit()
                        return "pgvector"
                    except Exception:
                        db.rollback()
                return "postgresql"
            finally:
                db.close()
        except Exception as exc:
            self._trip_breaker(exc)
            return "memory"

    def get_repo_chunks(self, repo_id: str) -> list[dict[str, Any]]:
        with self._lock:
            cached = self._chunks_by_repo.get(repo_id)
            if cached is not None:
                return [dict(c) for c in cached]

        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import CodeChunkRecord

                db = SessionLocal()
                try:
                    rows = (
                        db.query(CodeChunkRecord)
                        .filter(CodeChunkRecord.repo_id == repo_id)
                        .order_by(CodeChunkRecord.file_path, CodeChunkRecord.start_line)
                        .all()
                    )
                    loaded = [
                        {
                            "chunk_id": r.id,
                            "repo_id": r.repo_id,
                            "file_path": r.file_path,
                            "language": r.language,
                            "chunk_type": r.chunk_type,
                            "start_line": r.start_line,
                            "end_line": r.end_line,
                            "symbols": r.symbols_json or [],
                            "selectors": r.selectors_json or [],
                            "content": r.content,
                            "embedding": r.embedding_json or [],
                        }
                        for r in rows
                    ]
                    with self._lock:
                        self._chunks_by_repo[repo_id] = loaded
                    return [dict(c) for c in loaded]
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)
        return []

    def query_pgvector_similarity(
        self,
        repo_id: str,
        query_embedding: list[float],
        limit: int = 20,
    ) -> Optional[dict[str, float]]:
        """Return `{chunk_id: cosine_similarity}` via native pgvector `<=>` when available."""
        if not self._db_ready() or len(query_embedding) != 128:
            return None
        try:
            from ..database.connection import SessionLocal, is_pgvector_available

            if not is_pgvector_available():
                return None
            vec_lit = "[" + ",".join(f"{float(x):.6f}" for x in query_embedding) + "]"
            db = SessionLocal()
            try:
                rows = db.execute(
                    text(
                        "SELECT id, 1 - (embedding_vec <=> CAST(:vec AS vector)) AS sim "
                        "FROM agenticswarm.code_chunks "
                        "WHERE repo_id = :rid AND embedding_vec IS NOT NULL "
                        "ORDER BY embedding_vec <=> CAST(:vec AS vector) "
                        "LIMIT :lim"
                    ),
                    {"vec": vec_lit, "rid": repo_id, "lim": int(limit)},
                ).fetchall()
                if not rows:
                    return None
                return {str(r[0]): float(r[1]) for r in rows if r[1] is not None}
            finally:
                db.close()
        except Exception:
            return None

    # ------------------------------------------------------------------
    # Code Knowledge Graph (PostgreSQL JSON + in-memory mirror)
    # ------------------------------------------------------------------
    def save_repo_graph(self, repo_id: str, graph_data: dict[str, Any]) -> str:
        serialized = _json_safe(graph_data)
        with self._lock:
            self._graphs_by_repo[repo_id] = serialized

        if not self._db_ready():
            return "memory"

        try:
            from ..database.connection import SessionLocal
            from ..database.models import CodeGraphRecord

            node_count = len(serialized.get("nodes") or {})
            edge_count = len(serialized.get("edges") or [])
            db = SessionLocal()
            try:
                existing = db.query(CodeGraphRecord).filter(CodeGraphRecord.repo_id == repo_id).first()
                now = datetime.now(timezone.utc)
                if existing:
                    existing.node_count = node_count
                    existing.edge_count = edge_count
                    existing.graph_json = serialized
                    existing.updated_at = now
                else:
                    db.add(
                        CodeGraphRecord(
                            repo_id=repo_id,
                            node_count=node_count,
                            edge_count=edge_count,
                            graph_json=serialized,
                            updated_at=now,
                        )
                    )
                db.commit()
                return "postgresql"
            finally:
                db.close()
        except Exception as exc:
            self._trip_breaker(exc)
            return "memory"

    def get_repo_graph(self, repo_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            cached = self._graphs_by_repo.get(repo_id)
            if cached is not None:
                return dict(cached)

        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import CodeGraphRecord

                db = SessionLocal()
                try:
                    row = db.query(CodeGraphRecord).filter(CodeGraphRecord.repo_id == repo_id).first()
                    if row and row.graph_json:
                        loaded = dict(row.graph_json)
                        with self._lock:
                            self._graphs_by_repo[repo_id] = loaded
                        return dict(loaded)
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)
        return None

    # ------------------------------------------------------------------
    # Test Runs (bounded RAM cache + Postgres source of truth)
    # ------------------------------------------------------------------
    def save_test_run(self, run: Any, user_id: Optional[int] = None) -> dict[str, Any]:
        payload = _json_safe(run)
        run_id = str(payload["id"])
        effective_user_id = user_id if user_id is not None else payload.get("user_id")
        if effective_user_id is not None:
            payload["user_id"] = effective_user_id

        cfg = payload.get("config_snapshot")
        if isinstance(cfg, dict) and isinstance(cfg.get("dom_snapshot"), str):
            if len(cfg["dom_snapshot"]) > MAX_DOM_SNAPSHOT_CHARS:
                cfg["dom_snapshot"] = cfg["dom_snapshot"][:MAX_DOM_SNAPSHOT_CHARS]

        payload["has_media"] = _run_has_media(payload)

        with self._lock:
            self._test_runs[run_id] = payload
            _trim_cache_locked(self._test_runs, self._max_runs_in_ram)

        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import TestRunRecord

                db = SessionLocal()
                try:
                    existing = db.query(TestRunRecord).filter(TestRunRecord.id == run_id).first()
                    if existing:
                        if effective_user_id is not None:
                            existing.user_id = effective_user_id
                        existing.status = str(payload.get("status") or "passed")
                        existing.payload_json = payload
                    else:
                        db.add(
                            TestRunRecord(
                                id=run_id,
                                user_id=effective_user_id,
                                project_id=payload.get("project_id"),
                                target_url=str(payload.get("target_url") or ""),
                                status=str(payload.get("status") or "passed"),
                                provider=payload.get("provider"),
                                model_name=payload.get("model_name"),
                                payload_json=payload,
                                created_at=_parse_dt(payload.get("created_at")),
                            )
                        )
                    db.commit()
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)
        return payload

    def get_test_run(self, run_id: str, user_id: Optional[int] = None) -> Optional[dict[str, Any]]:
        with self._lock:
            cached = self._test_runs.get(run_id)
            if cached is not None:
                if _matches_user(cached.get("user_id"), user_id):
                    return dict(cached)
                return None

        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import TestRunRecord

                db = SessionLocal()
                try:
                    q = db.query(TestRunRecord).filter(TestRunRecord.id == run_id)
                    if user_id is not None:
                        q = q.filter(TestRunRecord.user_id == user_id)
                    row = q.first()
                    if row and isinstance(row.payload_json, dict):
                        loaded = dict(row.payload_json)
                        loaded["user_id"] = row.user_id
                        loaded["has_media"] = _run_has_media(loaded)
                        with self._lock:
                            self._test_runs[run_id] = loaded
                            _trim_cache_locked(self._test_runs, self._max_runs_in_ram)
                        return dict(loaded)
                    return None
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)
        return None

    def list_test_runs(
        self,
        project_id: Optional[str] = None,
        status: Optional[str] = None,
        user_id: Optional[int] = None,
        include_media: bool = False,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import TestRunRecord

                db = SessionLocal()
                try:
                    q = db.query(TestRunRecord)
                    if user_id is not None:
                        q = q.filter(TestRunRecord.user_id == user_id)
                    if project_id:
                        q = q.filter(TestRunRecord.project_id == project_id)
                    if status:
                        q = q.filter(TestRunRecord.status == status)
                    rows = q.order_by(TestRunRecord.created_at.desc()).limit(max(1, min(limit, 200))).all()
                    out: list[dict[str, Any]] = []
                    for row in rows:
                        if not isinstance(row.payload_json, dict):
                            continue
                        item = dict(row.payload_json)
                        item["user_id"] = row.user_id
                        out.append(item if include_media else _lightweight_run_summary(item))
                    return out
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)

        with self._lock:
            items = [
                dict(v)
                for v in self._test_runs.values()
                if _matches_user(v.get("user_id"), user_id)
            ]
        if project_id:
            items = [r for r in items if r.get("project_id") == project_id]
        if status:
            items = [r for r in items if r.get("status") == status]
        items.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
        items = items[: max(1, min(limit, 200))]
        return items if include_media else [_lightweight_run_summary(r) for r in items]

    def delete_test_run(
        self,
        run_id: str,
        user_id: Optional[int] = None,
        cascade_findings: bool = True,
        videos_dir: Optional[Path] = None,
    ) -> bool:
        existing = self.get_test_run(run_id, user_id=user_id)
        if existing is None:
            return False

        video_files = _extract_video_filenames(existing)
        with self._lock:
            self._test_runs.pop(run_id, None)
            if cascade_findings:
                linked = [
                    fid
                    for fid, f in self._findings.items()
                    if f.get("test_run_id") == run_id and _matches_user(f.get("user_id"), user_id)
                ]
                for fid in linked:
                    self._findings.pop(fid, None)

        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import FindingRecord, TestRunRecord

                db = SessionLocal()
                try:
                    if cascade_findings:
                        fq = db.query(FindingRecord).filter(FindingRecord.test_run_id == run_id)
                        if user_id is not None:
                            fq = fq.filter(FindingRecord.user_id == user_id)
                        fq.delete()
                    rq = db.query(TestRunRecord).filter(TestRunRecord.id == run_id)
                    if user_id is not None:
                        rq = rq.filter(TestRunRecord.user_id == user_id)
                    rq.delete()
                    db.commit()
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)

        _delete_video_files(video_files, videos_dir=videos_dir)
        return True

    # ------------------------------------------------------------------
    # Findings (bounded RAM cache + Postgres source of truth)
    # ------------------------------------------------------------------
    def save_finding(self, finding: Any, user_id: Optional[int] = None) -> dict[str, Any]:
        payload = _json_safe(finding)
        fid = str(payload["id"])
        effective_user_id = user_id if user_id is not None else payload.get("user_id")
        if effective_user_id is not None:
            payload["user_id"] = effective_user_id
        payload["has_screenshot"] = bool(payload.get("screenshot_b64"))

        with self._lock:
            self._findings[fid] = payload
            _trim_cache_locked(self._findings, self._max_findings_in_ram)

        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import FindingRecord

                db = SessionLocal()
                try:
                    existing = db.query(FindingRecord).filter(FindingRecord.id == fid).first()
                    if existing:
                        if effective_user_id is not None:
                            existing.user_id = effective_user_id
                        existing.status = str(payload.get("status") or "open")
                        existing.needs_healing = bool(payload.get("needs_healing", False))
                        existing.payload_json = payload
                        existing.updated_at = _parse_dt(payload.get("updated_at"))
                    else:
                        db.add(
                            FindingRecord(
                                id=fid,
                                user_id=effective_user_id,
                                project_id=payload.get("project_id"),
                                test_run_id=payload.get("test_run_id"),
                                category=str(payload.get("category") or "ASSERTION_FAILURE"),
                                severity=str(payload.get("severity") or "medium"),
                                status=str(payload.get("status") or "open"),
                                needs_healing=bool(payload.get("needs_healing", False)),
                                payload_json=payload,
                                created_at=_parse_dt(payload.get("created_at")),
                                updated_at=_parse_dt(payload.get("updated_at")),
                            )
                        )
                    db.commit()
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)
        return payload

    def get_finding(self, finding_id: str, user_id: Optional[int] = None) -> Optional[dict[str, Any]]:
        with self._lock:
            cached = self._findings.get(finding_id)
            if cached is not None:
                if _matches_user(cached.get("user_id"), user_id):
                    return dict(cached)
                return None

        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import FindingRecord

                db = SessionLocal()
                try:
                    q = db.query(FindingRecord).filter(FindingRecord.id == finding_id)
                    if user_id is not None:
                        q = q.filter(FindingRecord.user_id == user_id)
                    row = q.first()
                    if row and isinstance(row.payload_json, dict):
                        loaded = dict(row.payload_json)
                        loaded["user_id"] = row.user_id
                        loaded["has_screenshot"] = bool(loaded.get("screenshot_b64"))
                        with self._lock:
                            self._findings[finding_id] = loaded
                            _trim_cache_locked(self._findings, self._max_findings_in_ram)
                        return dict(loaded)
                    return None
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)
        return None

    def list_findings(
        self,
        *,
        test_run_id: Optional[str] = None,
        project_id: Optional[str] = None,
        severity: Optional[str] = None,
        category: Optional[str] = None,
        status: Optional[str] = None,
        needs_healing: Optional[bool] = None,
        user_id: Optional[int] = None,
        include_media: bool = False,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import FindingRecord

                db = SessionLocal()
                try:
                    q = db.query(FindingRecord)
                    if user_id is not None:
                        q = q.filter(FindingRecord.user_id == user_id)
                    if test_run_id:
                        q = q.filter(FindingRecord.test_run_id == test_run_id)
                    if project_id:
                        q = q.filter(FindingRecord.project_id == project_id)
                    if severity:
                        q = q.filter(FindingRecord.severity == severity)
                    if category:
                        q = q.filter(FindingRecord.category == category)
                    if status:
                        q = q.filter(FindingRecord.status == status)
                    if needs_healing is not None:
                        q = q.filter(FindingRecord.needs_healing == needs_healing)
                    rows = q.order_by(FindingRecord.created_at.desc()).limit(max(1, min(limit, 250))).all()
                    out: list[dict[str, Any]] = []
                    for row in rows:
                        if not isinstance(row.payload_json, dict):
                            continue
                        item = dict(row.payload_json)
                        item["user_id"] = row.user_id
                        out.append(item if include_media else _lightweight_finding_summary(item))
                    return out
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)

        with self._lock:
            items = [
                dict(v)
                for v in self._findings.values()
                if _matches_user(v.get("user_id"), user_id)
            ]
        if test_run_id:
            items = [f for f in items if f.get("test_run_id") == test_run_id]
        if project_id:
            items = [f for f in items if f.get("project_id") == project_id]
        if severity:
            items = [f for f in items if f.get("severity") == severity]
        if category:
            items = [f for f in items if f.get("category") == category]
        if status:
            items = [f for f in items if f.get("status") == status]
        if needs_healing is not None:
            items = [f for f in items if bool(f.get("needs_healing")) is needs_healing]
        items.sort(key=lambda f: str(f.get("created_at") or ""), reverse=True)
        items = items[: max(1, min(limit, 250))]
        return items if include_media else [_lightweight_finding_summary(f) for f in items]

    def delete_finding(self, finding_id: str, user_id: Optional[int] = None) -> bool:
        existing = self.get_finding(finding_id, user_id=user_id)
        if existing is None:
            return False

        with self._lock:
            self._findings.pop(finding_id, None)

        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import FindingRecord

                db = SessionLocal()
                try:
                    q = db.query(FindingRecord).filter(FindingRecord.id == finding_id)
                    if user_id is not None:
                        q = q.filter(FindingRecord.user_id == user_id)
                    q.delete()
                    db.commit()
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)
        return True

    # ------------------------------------------------------------------
    # Media TTL (12h auto-expiry) & Per-User Storage Controls
    # ------------------------------------------------------------------
    def purge_expired_screenshots(
        self,
        max_age_hours: float = MEDIA_TTL_HOURS,
        videos_dir: Optional[Path] = None,
    ) -> dict[str, int]:
        """
        Strip screenshots, oversized DOM snapshots, and .webm/.zip files older than
        max_age_hours while preserving test run summaries, pass/fail tasks, findings, and RAG data.
        """
        cutoff = datetime.now(timezone.utc) - timedelta(hours=max(0.0, float(max_age_hours)))
        runs_cleaned = 0
        findings_cleaned = 0
        screenshots_removed = 0
        expired_videos: list[str] = []

        # 1) RAM cache
        with self._lock:
            for rid, payload in list(self._test_runs.items()):
                if _parse_dt(payload.get("created_at")) < cutoff and _run_has_media(payload):
                    cleaned, sc_cnt, vids = _strip_run_media(payload)
                    self._test_runs[rid] = cleaned
                    runs_cleaned += 1
                    screenshots_removed += sc_cnt
                    expired_videos.extend(vids)
            for fid, payload in list(self._findings.items()):
                if _parse_dt(payload.get("created_at")) < cutoff and (
                    payload.get("screenshot_b64") or payload.get("dom_excerpt")
                ):
                    cleaned, sc_cnt = _strip_finding_media(payload)
                    self._findings[fid] = cleaned
                    findings_cleaned += 1
                    screenshots_removed += sc_cnt

        # 2) PostgreSQL rows
        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import FindingRecord, TestRunRecord

                db = SessionLocal()
                try:
                    run_rows = db.query(TestRunRecord).filter(TestRunRecord.created_at < cutoff).all()
                    for row in run_rows:
                        if isinstance(row.payload_json, dict) and _run_has_media(row.payload_json):
                            cleaned, sc_cnt, vids = _strip_run_media(row.payload_json)
                            row.payload_json = cleaned
                            runs_cleaned += 1
                            screenshots_removed += sc_cnt
                            expired_videos.extend(vids)
                            with self._lock:
                                if row.id in self._test_runs:
                                    self._test_runs[row.id] = cleaned

                    fnd_rows = db.query(FindingRecord).filter(FindingRecord.created_at < cutoff).all()
                    for row in fnd_rows:
                        if isinstance(row.payload_json, dict) and (
                            row.payload_json.get("screenshot_b64") or row.payload_json.get("dom_excerpt")
                        ):
                            cleaned, sc_cnt = _strip_finding_media(row.payload_json)
                            row.payload_json = cleaned
                            findings_cleaned += 1
                            screenshots_removed += sc_cnt
                            with self._lock:
                                if row.id in self._findings:
                                    self._findings[row.id] = cleaned
                    db.commit()
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)

        # 3) Disk videos & trace.zip artifacts older than cutoff
        videos_removed = _delete_video_files(list(dict.fromkeys(expired_videos)), videos_dir=videos_dir)
        target_videos_dir = _resolve_videos_dir(videos_dir)
        cutoff_ts = cutoff.timestamp()
        if target_videos_dir.is_dir():
            for p in target_videos_dir.glob("*.webm"):
                try:
                    if p.is_file() and p.stat().st_mtime < cutoff_ts:
                        p.unlink(missing_ok=True)
                        videos_removed += 1
                except OSError:
                    pass
        traces_root = target_videos_dir.parent
        if traces_root.is_dir():
            for zp in traces_root.glob("*.zip"):
                try:
                    if zp.is_file() and zp.stat().st_mtime < cutoff_ts:
                        zp.unlink(missing_ok=True)
                except OSError:
                    pass

        return {
            "runs_cleaned": runs_cleaned,
            "findings_cleaned": findings_cleaned,
            "screenshots_removed": screenshots_removed,
            "videos_removed": videos_removed,
        }

    def purge_user_media(
        self,
        user_id: int,
        *,
        run_id: Optional[str] = None,
        finding_id: Optional[str] = None,
        videos_dir: Optional[Path] = None,
    ) -> dict[str, int]:
        """Strip screenshots, DOM excerpts, and videos for one run, one finding, or all user items."""
        runs_cleaned = 0
        findings_cleaned = 0
        screenshots_removed = 0
        removed_videos: list[str] = []

        # Single run mode
        if run_id is not None:
            existing = self.get_test_run(run_id, user_id=user_id)
            if existing is None:
                return {"runs_cleaned": 0, "findings_cleaned": 0, "screenshots_removed": 0, "videos_removed": 0}
            if _run_has_media(existing):
                cleaned, sc_cnt, vids = _strip_run_media(existing)
                runs_cleaned = 1
                screenshots_removed += sc_cnt
                removed_videos.extend(vids)
                with self._lock:
                    self._test_runs[run_id] = cleaned
                if self._db_ready():
                    try:
                        from ..database.connection import SessionLocal
                        from ..database.models import TestRunRecord

                        db = SessionLocal()
                        try:
                            row = (
                                db.query(TestRunRecord)
                                .filter(TestRunRecord.id == run_id, TestRunRecord.user_id == user_id)
                                .first()
                            )
                            if row:
                                row.payload_json = cleaned
                                db.commit()
                        finally:
                            db.close()
                    except Exception as exc:
                        self._trip_breaker(exc)
            vids_removed = _delete_video_files(removed_videos, videos_dir=videos_dir)
            return {
                "runs_cleaned": runs_cleaned,
                "findings_cleaned": 0,
                "screenshots_removed": screenshots_removed,
                "videos_removed": vids_removed,
            }

        # Single finding mode
        if finding_id is not None:
            existing_f = self.get_finding(finding_id, user_id=user_id)
            if existing_f is None:
                return {"runs_cleaned": 0, "findings_cleaned": 0, "screenshots_removed": 0, "videos_removed": 0}
            if existing_f.get("screenshot_b64") or existing_f.get("dom_excerpt"):
                cleaned, sc_cnt = _strip_finding_media(existing_f)
                findings_cleaned = 1
                screenshots_removed += sc_cnt
                with self._lock:
                    self._findings[finding_id] = cleaned
                if self._db_ready():
                    try:
                        from ..database.connection import SessionLocal
                        from ..database.models import FindingRecord

                        db = SessionLocal()
                        try:
                            row = (
                                db.query(FindingRecord)
                                .filter(FindingRecord.id == finding_id, FindingRecord.user_id == user_id)
                                .first()
                            )
                            if row:
                                row.payload_json = cleaned
                                db.commit()
                        finally:
                            db.close()
                    except Exception as exc:
                        self._trip_breaker(exc)
            return {
                "runs_cleaned": 0,
                "findings_cleaned": findings_cleaned,
                "screenshots_removed": screenshots_removed,
                "videos_removed": 0,
            }

        # Bulk mode: all media belonging to user_id
        with self._lock:
            for rid, payload in list(self._test_runs.items()):
                if payload.get("user_id") == user_id and _run_has_media(payload):
                    cleaned, sc_cnt, vids = _strip_run_media(payload)
                    self._test_runs[rid] = cleaned
                    runs_cleaned += 1
                    screenshots_removed += sc_cnt
                    removed_videos.extend(vids)
            for fid, payload in list(self._findings.items()):
                if payload.get("user_id") == user_id and (
                    payload.get("screenshot_b64") or payload.get("dom_excerpt")
                ):
                    cleaned, sc_cnt = _strip_finding_media(payload)
                    self._findings[fid] = cleaned
                    findings_cleaned += 1
                    screenshots_removed += sc_cnt

        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import FindingRecord, TestRunRecord

                db = SessionLocal()
                try:
                    for row in db.query(TestRunRecord).filter(TestRunRecord.user_id == user_id).all():
                        if isinstance(row.payload_json, dict) and _run_has_media(row.payload_json):
                            cleaned, sc_cnt, vids = _strip_run_media(row.payload_json)
                            row.payload_json = cleaned
                            runs_cleaned += 1
                            screenshots_removed += sc_cnt
                            removed_videos.extend(vids)
                            with self._lock:
                                if row.id in self._test_runs:
                                    self._test_runs[row.id] = cleaned
                    for row in db.query(FindingRecord).filter(FindingRecord.user_id == user_id).all():
                        if isinstance(row.payload_json, dict) and (
                            row.payload_json.get("screenshot_b64") or row.payload_json.get("dom_excerpt")
                        ):
                            cleaned, sc_cnt = _strip_finding_media(row.payload_json)
                            row.payload_json = cleaned
                            findings_cleaned += 1
                            screenshots_removed += sc_cnt
                            with self._lock:
                                if row.id in self._findings:
                                    self._findings[row.id] = cleaned
                    db.commit()
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)

        vids_removed = _delete_video_files(list(dict.fromkeys(removed_videos)), videos_dir=videos_dir)
        return {
            "runs_cleaned": runs_cleaned,
            "findings_cleaned": findings_cleaned,
            "screenshots_removed": screenshots_removed,
            "videos_removed": vids_removed,
        }

    def delete_all_user_history(self, user_id: int, videos_dir: Optional[Path] = None) -> dict[str, int]:
        """Delete all test runs, findings, screenshots, and videos for user_id (keeps repos/RAG)."""
        runs_deleted = 0
        findings_deleted = 0
        videos_to_delete: list[str] = []

        with self._lock:
            for rid in [k for k, v in self._test_runs.items() if v.get("user_id") == user_id]:
                payload = self._test_runs.pop(rid)
                videos_to_delete.extend(_extract_video_filenames(payload))
                runs_deleted += 1
            for fid in [k for k, v in self._findings.items() if v.get("user_id") == user_id]:
                self._findings.pop(fid, None)
                findings_deleted += 1

        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import FindingRecord, TestRunRecord

                db = SessionLocal()
                try:
                    run_rows = db.query(TestRunRecord).filter(TestRunRecord.user_id == user_id).all()
                    for row in run_rows:
                        if isinstance(row.payload_json, dict):
                            videos_to_delete.extend(_extract_video_filenames(row.payload_json))
                    findings_deleted = int(
                        db.query(FindingRecord).filter(FindingRecord.user_id == user_id).delete() or 0
                    )
                    runs_deleted = int(
                        db.query(TestRunRecord).filter(TestRunRecord.user_id == user_id).delete() or 0
                    )
                    db.commit()
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)

        videos_removed = _delete_video_files(list(dict.fromkeys(videos_to_delete)), videos_dir=videos_dir)
        return {
            "runs_deleted": runs_deleted,
            "findings_deleted": findings_deleted,
            "videos_removed": videos_removed,
        }

    def user_owns_video(self, user_id: int, filename: str) -> bool:
        safe = Path(filename).name
        if not safe:
            return False
        with self._lock:
            for payload in self._test_runs.values():
                if payload.get("user_id") == user_id and safe in _extract_video_filenames(payload):
                    return True
        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import TestRunRecord

                db = SessionLocal()
                try:
                    for row in db.query(TestRunRecord).filter(TestRunRecord.user_id == user_id).all():
                        if isinstance(row.payload_json, dict) and safe in _extract_video_filenames(row.payload_json):
                            return True
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)
        return False

    def get_user_storage_stats(self, user_id: int) -> dict[str, Any]:
        runs_count = 0
        findings_count = 0
        repositories_count = 0
        screenshots_count = 0
        video_names: set[str] = set()
        estimated_media_bytes = 0
        estimated_total_bytes = 0

        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import FindingRecord, RepositoryRecord, TestRunRecord

                db = SessionLocal()
                try:
                    run_rows = db.query(TestRunRecord).filter(TestRunRecord.user_id == user_id).all()
                    fnd_rows = db.query(FindingRecord).filter(FindingRecord.user_id == user_id).all()
                    repositories_count = int(
                        db.query(RepositoryRecord).filter(RepositoryRecord.user_id == user_id).count()
                    )
                    runs_count = len(run_rows)
                    findings_count = len(fnd_rows)
                    for row in run_rows:
                        if isinstance(row.payload_json, dict):
                            screenshots_count += _count_run_screenshots(row.payload_json)
                            video_names.update(_extract_video_filenames(row.payload_json))
                            estimated_media_bytes += _estimate_run_media_bytes(row.payload_json)
                            estimated_total_bytes += _estimate_bytes(row.payload_json)
                    for row in fnd_rows:
                        if isinstance(row.payload_json, dict):
                            sc = row.payload_json.get("screenshot_b64")
                            de = row.payload_json.get("dom_excerpt")
                            if isinstance(sc, str) and sc:
                                screenshots_count += 1
                                estimated_media_bytes += len(sc)
                            if isinstance(de, str) and de:
                                estimated_media_bytes += len(de)
                            estimated_total_bytes += _estimate_bytes(row.payload_json)
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)
        else:
            with self._lock:
                user_runs = [v for v in self._test_runs.values() if v.get("user_id") == user_id]
                user_fnds = [v for v in self._findings.values() if v.get("user_id") == user_id]
                repositories_count = sum(1 for v in self._repositories.values() if v.get("user_id") == user_id)
            runs_count = len(user_runs)
            findings_count = len(user_fnds)
            for payload in user_runs:
                screenshots_count += _count_run_screenshots(payload)
                video_names.update(_extract_video_filenames(payload))
                estimated_media_bytes += _estimate_run_media_bytes(payload)
                estimated_total_bytes += _estimate_bytes(payload)
            for payload in user_fnds:
                sc = payload.get("screenshot_b64")
                de = payload.get("dom_excerpt")
                if isinstance(sc, str) and sc:
                    screenshots_count += 1
                    estimated_media_bytes += len(sc)
                if isinstance(de, str) and de:
                    estimated_media_bytes += len(de)
                estimated_total_bytes += _estimate_bytes(payload)

        with self._lock:
            ram_cached_runs = sum(1 for v in self._test_runs.values() if v.get("user_id") == user_id)
            ram_cached_findings = sum(1 for v in self._findings.values() if v.get("user_id") == user_id)

        return {
            "runs_count": runs_count,
            "findings_count": findings_count,
            "repositories_count": repositories_count,
            "screenshots_count": screenshots_count,
            "videos_count": len(video_names),
            "estimated_media_bytes": estimated_media_bytes,
            "estimated_total_bytes": estimated_total_bytes,
            "media_ttl_hours": MEDIA_TTL_HOURS,
            "ram_cached_runs": ram_cached_runs,
            "ram_cached_findings": ram_cached_findings,
        }


_PERSISTENCE_SINGLETON: Optional[PersistenceService] = None


def get_persistence_service() -> PersistenceService:
    global _PERSISTENCE_SINGLETON
    if _PERSISTENCE_SINGLETON is None:
        _PERSISTENCE_SINGLETON = PersistenceService()
    return _PERSISTENCE_SINGLETON
