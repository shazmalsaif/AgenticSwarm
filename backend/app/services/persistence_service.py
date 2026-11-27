from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from threading import RLock
from typing import Any, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)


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
        return val
    if isinstance(val, str) and val:
        try:
            return datetime.fromisoformat(val.replace("Z", "+00:00"))
        except ValueError:
            pass
    return datetime.now(timezone.utc)


class PersistenceService:
    """
    Write-through persistence layer backed by PostgreSQL (+ optional pgvector)
    with an automatic thread-safe in-memory fallback when PostgreSQL is offline.

    Prevents data loss across Render container restarts while keeping offline
    development and unit tests fast via a circuit-breaker cooldown.
    """

    def __init__(self, *, enable_db: bool = True, cooldown_seconds: float = 30.0) -> None:
        self._enable_db = enable_db
        self._cooldown_seconds = cooldown_seconds
        self._db_backoff_until: float = 0.0
        self._hydrated_tables: set[str] = set()
        self._lock = RLock()

        # In-memory mirrors
        self._repositories: dict[str, dict[str, Any]] = {}
        self._chunks_by_repo: dict[str, list[dict[str, Any]]] = {}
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
    def _hydrate_repositories(self) -> None:
        if "repositories" in self._hydrated_tables or not self._db_ready():
            return
        try:
            from ..database.connection import SessionLocal
            from ..database.models import RepositoryRecord

            db = SessionLocal()
            try:
                rows = db.query(RepositoryRecord).all()
                with self._lock:
                    for row in rows:
                        self._repositories[row.id] = {
                            "id": row.id,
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
                    self._hydrated_tables.add("repositories")
            finally:
                db.close()
        except Exception as exc:
            self._trip_breaker(exc)

    def save_repository(self, repo: Any) -> dict[str, Any]:
        payload = _json_safe(repo)
        repo_id = str(payload["id"])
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

    def get_repository(self, repo_id: str) -> Optional[dict[str, Any]]:
        self._hydrate_repositories()
        with self._lock:
            item = self._repositories.get(repo_id)
            return dict(item) if item else None

    def list_repositories(self, project_id: Optional[str] = None) -> list[dict[str, Any]]:
        self._hydrate_repositories()
        with self._lock:
            items = [dict(v) for v in self._repositories.values()]
        if project_id:
            items = [r for r in items if r.get("project_id") == project_id]
        items.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
        return items

    def delete_repository(self, repo_id: str) -> bool:
        self._hydrate_repositories()
        with self._lock:
            existed = self._repositories.pop(repo_id, None) is not None
            self._chunks_by_repo.pop(repo_id, None)

        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import CodeChunkRecord, RepositoryRecord

                db = SessionLocal()
                try:
                    db.query(CodeChunkRecord).filter(CodeChunkRecord.repo_id == repo_id).delete()
                    deleted = db.query(RepositoryRecord).filter(RepositoryRecord.id == repo_id).delete()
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
    # Test Runs
    # ------------------------------------------------------------------
    def _hydrate_test_runs(self) -> None:
        if "test_runs" in self._hydrated_tables or not self._db_ready():
            return
        try:
            from ..database.connection import SessionLocal
            from ..database.models import TestRunRecord

            db = SessionLocal()
            try:
                rows = db.query(TestRunRecord).order_by(TestRunRecord.created_at.desc()).limit(100).all()
                with self._lock:
                    for row in rows:
                        if isinstance(row.payload_json, dict):
                            self._test_runs[row.id] = row.payload_json
                    self._hydrated_tables.add("test_runs")
            finally:
                db.close()
        except Exception as exc:
            self._trip_breaker(exc)

    def save_test_run(self, run: Any) -> dict[str, Any]:
        payload = _json_safe(run)
        run_id = str(payload["id"])
        with self._lock:
            self._test_runs[run_id] = payload

        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import TestRunRecord

                db = SessionLocal()
                try:
                    existing = db.query(TestRunRecord).filter(TestRunRecord.id == run_id).first()
                    if existing:
                        existing.status = str(payload.get("status") or "passed")
                        existing.payload_json = payload
                    else:
                        db.add(
                            TestRunRecord(
                                id=run_id,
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

    def get_test_run(self, run_id: str) -> Optional[dict[str, Any]]:
        self._hydrate_test_runs()
        with self._lock:
            item = self._test_runs.get(run_id)
            return dict(item) if item else None

    def list_test_runs(
        self,
        project_id: Optional[str] = None,
        status: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        self._hydrate_test_runs()
        with self._lock:
            items = [dict(v) for v in self._test_runs.values()]
        if project_id:
            items = [r for r in items if r.get("project_id") == project_id]
        if status:
            items = [r for r in items if r.get("status") == status]
        items.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
        return items

    def delete_test_run(self, run_id: str) -> bool:
        self._hydrate_test_runs()
        with self._lock:
            existed = self._test_runs.pop(run_id, None) is not None
        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import TestRunRecord

                db = SessionLocal()
                try:
                    deleted = db.query(TestRunRecord).filter(TestRunRecord.id == run_id).delete()
                    db.commit()
                    existed = existed or bool(deleted)
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)
        return existed

    # ------------------------------------------------------------------
    # Findings
    # ------------------------------------------------------------------
    def _hydrate_findings(self) -> None:
        if "findings" in self._hydrated_tables or not self._db_ready():
            return
        try:
            from ..database.connection import SessionLocal
            from ..database.models import FindingRecord

            db = SessionLocal()
            try:
                rows = db.query(FindingRecord).order_by(FindingRecord.created_at.desc()).limit(200).all()
                with self._lock:
                    for row in rows:
                        if isinstance(row.payload_json, dict):
                            self._findings[row.id] = row.payload_json
                    self._hydrated_tables.add("findings")
            finally:
                db.close()
        except Exception as exc:
            self._trip_breaker(exc)

    def save_finding(self, finding: Any) -> dict[str, Any]:
        payload = _json_safe(finding)
        fid = str(payload["id"])
        with self._lock:
            self._findings[fid] = payload

        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import FindingRecord

                db = SessionLocal()
                try:
                    existing = db.query(FindingRecord).filter(FindingRecord.id == fid).first()
                    if existing:
                        existing.status = str(payload.get("status") or "open")
                        existing.needs_healing = bool(payload.get("needs_healing", False))
                        existing.payload_json = payload
                        existing.updated_at = _parse_dt(payload.get("updated_at"))
                    else:
                        db.add(
                            FindingRecord(
                                id=fid,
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

    def get_finding(self, finding_id: str) -> Optional[dict[str, Any]]:
        self._hydrate_findings()
        with self._lock:
            item = self._findings.get(finding_id)
            return dict(item) if item else None

    def list_findings(
        self,
        *,
        test_run_id: Optional[str] = None,
        project_id: Optional[str] = None,
        severity: Optional[str] = None,
        category: Optional[str] = None,
        status: Optional[str] = None,
        needs_healing: Optional[bool] = None,
    ) -> list[dict[str, Any]]:
        self._hydrate_findings()
        with self._lock:
            items = [dict(v) for v in self._findings.values()]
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
        return items

    def delete_finding(self, finding_id: str) -> bool:
        self._hydrate_findings()
        with self._lock:
            existed = self._findings.pop(finding_id, None) is not None
        if self._db_ready():
            try:
                from ..database.connection import SessionLocal
                from ..database.models import FindingRecord

                db = SessionLocal()
                try:
                    deleted = db.query(FindingRecord).filter(FindingRecord.id == finding_id).delete()
                    db.commit()
                    existed = existed or bool(deleted)
                finally:
                    db.close()
            except Exception as exc:
                self._trip_breaker(exc)
        return existed


_PERSISTENCE_SINGLETON: Optional[PersistenceService] = None


def get_persistence_service() -> PersistenceService:
    global _PERSISTENCE_SINGLETON
    if _PERSISTENCE_SINGLETON is None:
        _PERSISTENCE_SINGLETON = PersistenceService()
    return _PERSISTENCE_SINGLETON
