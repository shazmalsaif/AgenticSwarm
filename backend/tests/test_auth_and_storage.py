from __future__ import annotations

import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT / "backend"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.api.findings as findings_api
import app.api.repositories as repos_api
import app.api.storage as storage_api
import app.api.test_runs as test_runs_api
from app.auth import create_access_token, hash_password
from app.database.connection import Base, get_db
from app.database.models import AuthToken, User
from app.main import app
from app.services import email_service
from app.services.email_service import EmailDeliveryError
from app.services.persistence_service import PersistenceService
from app.services.repository_service import RepositoryService


def _make_sqlite_session_factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine, tables=[User.__table__, AuthToken.__table__])
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)


def _sample_run(run_id: str, *, user_id: int, created_at: datetime, screenshot: str, video_name: str = "") -> dict:
    video_urls = [f"/api/test-runs/videos/{video_name}"] if video_name else []
    return {
        "id": run_id,
        "user_id": user_id,
        "project_id": None,
        "target_url": "https://example.com",
        "status": "failed",
        "provider": "deterministic",
        "model_name": "rule-engine",
        "scenarios_count": 1,
        "personas_count": 1,
        "failures_count": 1,
        "healed_count": 0,
        "finding_ids": [],
        "test_plan": {"summary": "Test summary"},
        "personas": {},
        "navigation_results": [
            {"scenario_id": "T1", "status": "failed", "screenshot_b64": screenshot}
        ],
        "trace_artifacts": [
            {
                "trace_id": f"trc-{run_id}",
                "video_url": video_urls[0] if video_urls else None,
                "events": [{"step_number": 1, "action_type": "click", "status": "failed", "screenshot_b64": screenshot}],
            }
        ],
        "video_urls": video_urls,
        "triage_report": {},
        "healing_report": None,
        "executive_summary": "1/1 failed",
        "coverage_summary": {"total_tested": 2, "total_discovered": 4},
        "steps_summary": {"total_steps": 1, "passed_steps": 0, "failed_steps": 1, "skipped_steps": 0},
        "task_results": [{"id": "T1", "title": "Check CTA", "status": "failed", "steps_passed": 0, "steps_failed": 1, "steps": []}],
        "config_snapshot": {"target_url": "https://example.com", "dom_snapshot": "<html>huge dom</html>"},
        "created_at": created_at.isoformat(),
    }


def _sample_finding(fid: str, *, user_id: int, run_id: str, created_at: datetime, screenshot: str) -> dict:
    return {
        "id": fid,
        "user_id": user_id,
        "project_id": None,
        "repo_id": None,
        "test_run_id": run_id,
        "scenario_id": "T1",
        "scenario_title": "Check CTA",
        "step_number": 1,
        "target_url": "https://example.com",
        "error_message": "Button not found",
        "failed_selector": "#buy",
        "http_status": 200,
        "category": "SELECTOR_DRIFT",
        "severity": "high",
        "confidence": 0.9,
        "root_cause_summary": "Selector drifted",
        "verdict": "Heal locator",
        "needs_healing": True,
        "recommended_next_agent": "HealingAgent",
        "evidence_highlights": ["Button moved"],
        "console_errors": [],
        "network_failures": [],
        "dom_excerpt": "<button>Buy now</button>",
        "screenshot_b64": screenshot,
        "status": "open",
        "created_at": created_at.isoformat(),
        "updated_at": created_at.isoformat(),
    }


def _patch_persistence(mem_store: PersistenceService):
    repo_svc = RepositoryService(persistence=mem_store)
    originals = (
        test_runs_api.get_persistence_service,
        findings_api.get_persistence_service,
        storage_api.get_persistence_service,
        repos_api.get_repository_service,
        findings_api.get_repository_service,
        test_runs_api.get_repository_service,
    )
    test_runs_api.get_persistence_service = lambda: mem_store
    findings_api.get_persistence_service = lambda: mem_store
    storage_api.get_persistence_service = lambda: mem_store
    repos_api.get_repository_service = lambda: repo_svc
    findings_api.get_repository_service = lambda: repo_svc
    test_runs_api.get_repository_service = lambda: repo_svc

    def restore():
        (
            test_runs_api.get_persistence_service,
            findings_api.get_persistence_service,
            storage_api.get_persistence_service,
            repos_api.get_repository_service,
            findings_api.get_repository_service,
            test_runs_api.get_repository_service,
        ) = originals

    return restore


def test_unauth_and_demo_rejected():
    Session = _make_sqlite_session_factory()

    def override_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    mem = PersistenceService(enable_db=False)
    restore_p = _patch_persistence(mem)
    app.dependency_overrides[get_db] = override_db
    try:
        client = TestClient(app)
        for path in [
            "/api/auth/me",
            "/api/test-runs",
            "/api/findings",
            "/api/repositories",
            "/api/projects",
            "/api/storage/usage",
            "/api/test-runs/models",
        ]:
            r = client.get(path)
            assert r.status_code == 401, f"Expected 401 for {path}, got {r.status_code}"

        # Demo email must not log in
        r = client.post("/api/auth/login", json={"email": "demo@agentswarm.dev", "password": "password123"})
        assert r.status_code == 401, f"Demo login should fail with 401, got {r.status_code}"

        # Legacy id=0 token must be rejected
        forged = create_access_token({"sub": "0", "email": "demo@agentswarm.dev"})
        r = client.get("/api/auth/me", headers={"Authorization": f"Bearer {forged}"})
        assert r.status_code == 401, f"id=0 token should return 401, got {r.status_code}"
    finally:
        app.dependency_overrides.clear()
        restore_p()


def test_user_isolation_and_lightweight_lists():
    Session = _make_sqlite_session_factory()
    db_init = Session()
    u1 = User(email="alice@example.com", hashed_password=hash_password("secret123"), full_name="Alice", email_verified=True)
    u2 = User(email="bob@example.com", hashed_password=hash_password("secret123"), full_name="Bob", email_verified=True)
    db_init.add_all([u1, u2])
    db_init.commit()
    db_init.refresh(u1)
    db_init.refresh(u2)
    u1_id, u2_id = u1.id, u2.id
    db_init.close()

    def override_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    mem = PersistenceService(enable_db=False, max_runs_in_ram=8, max_findings_in_ram=20)
    now = datetime.now(timezone.utc)
    mem.save_test_run(_sample_run("run-alice-1", user_id=u1_id, created_at=now, screenshot="AAA_PNG_BASE64"), user_id=u1_id)
    mem.save_finding(_sample_finding("fnd-alice-1", user_id=u1_id, run_id="run-alice-1", created_at=now, screenshot="AAA_FND_B64"), user_id=u1_id)

    h1 = {"Authorization": f"Bearer {create_access_token({'sub': str(u1_id), 'email': 'alice@example.com'})}"}
    h2 = {"Authorization": f"Bearer {create_access_token({'sub': str(u2_id), 'email': 'bob@example.com'})}"}

    restore_p = _patch_persistence(mem)
    app.dependency_overrides[get_db] = override_db
    try:
        client = TestClient(app)

        # Alice sees lightweight list (no heavy media) + full detail on click
        r_list = client.get("/api/test-runs", headers=h1)
        assert r_list.status_code == 200
        runs = r_list.json()
        assert len(runs) == 1
        assert runs[0]["has_media"] is True
        assert runs[0]["trace_artifacts"] == []
        assert runs[0]["navigation_results"] == []

        r_detail = client.get("/api/test-runs/run-alice-1", headers=h1)
        assert r_detail.status_code == 200
        assert r_detail.json()["trace_artifacts"][0]["events"][0]["screenshot_b64"] == "AAA_PNG_BASE64"

        rf_list = client.get("/api/findings", headers=h1)
        assert rf_list.status_code == 200
        fnds = rf_list.json()
        assert len(fnds) == 1
        assert fnds[0]["has_screenshot"] is True
        assert fnds[0]["screenshot_b64"] is None
        assert fnds[0]["dom_excerpt"] is None

        rf_detail = client.get("/api/findings/fnd-alice-1", headers=h1)
        assert rf_detail.status_code == 200
        assert rf_detail.json()["screenshot_b64"] == "AAA_FND_B64"

        # Bob is completely isolated
        assert client.get("/api/test-runs", headers=h2).json() == []
        assert client.get("/api/findings", headers=h2).json() == []
        assert client.get("/api/test-runs/run-alice-1", headers=h2).status_code == 404
        assert client.get("/api/findings/fnd-alice-1", headers=h2).status_code == 404
        assert client.delete("/api/test-runs/run-alice-1", headers=h2).status_code == 404
        assert client.delete("/api/findings/fnd-alice-1/media", headers=h2).status_code == 404

        # Repositories & Projects isolation
        rc = client.post("/api/repositories", headers=h1, json={"repo_url": "https://github.com/alice/app"})
        assert rc.status_code == 201
        repo_id = rc.json()["id"]
        assert client.get("/api/repositories", headers=h2).json() == []
        assert client.get(f"/api/repositories/{repo_id}", headers=h2).status_code == 404

        pc = client.post("/api/projects", headers=h1, json={"name": "Alice App", "target_url": "https://alice.dev"})
        assert pc.status_code == 201
        proj_id = pc.json()["id"]
        assert client.get("/api/projects", headers=h2).json() == []
        assert client.get(f"/api/projects/{proj_id}", headers=h2).status_code == 404

        # Storage usage & manual cleanup
        usage = client.get("/api/storage/usage", headers=h1).json()
        assert usage["runs_count"] == 1
        assert usage["findings_count"] == 1
        assert usage["screenshots_count"] == 3  # nav + trace event + finding
        assert usage["media_ttl_hours"] == 12.0

        # Delete single finding screenshot
        dm = client.delete("/api/findings/fnd-alice-1/media", headers=h1)
        assert dm.status_code == 200
        assert dm.json()["screenshots_removed"] == 1
        assert client.get("/api/findings/fnd-alice-1", headers=h1).json()["screenshot_b64"] is None

        # Delete all Alice media -> report survives
        pm = client.delete("/api/storage/media", headers=h1)
        assert pm.status_code == 200
        assert pm.json()["runs_cleaned"] == 1
        kept = client.get("/api/test-runs/run-alice-1", headers=h1).json()
        assert kept["executive_summary"] == "1/1 failed"
        assert kept["has_media"] is False
        assert kept["trace_artifacts"][0]["events"][0]["screenshot_b64"] is None

        # Delete all Alice history -> repositories preserved
        dh = client.delete("/api/storage/history", headers=h1)
        assert dh.status_code == 200
        assert dh.json()["runs_deleted"] == 1
        assert dh.json()["findings_deleted"] == 1
        assert len(client.get("/api/repositories", headers=h1).json()) == 1
    finally:
        app.dependency_overrides.clear()
        restore_p()


def test_12h_ttl_and_bounded_ram_cache():
    mem = PersistenceService(enable_db=False, max_runs_in_ram=3, max_findings_in_ram=5)
    now = datetime.now(timezone.utc)
    old_ts = now - timedelta(hours=13)
    fresh_ts = now - timedelta(hours=2)

    with tempfile.TemporaryDirectory() as tmp:
        vdir = Path(tmp) / "videos"
        vdir.mkdir(parents=True)
        old_vid = vdir / "old-run.webm"
        fresh_vid = vdir / "fresh-run.webm"
        old_vid.write_bytes(b"old-video")
        fresh_vid.write_bytes(b"fresh-video")
        old_mtime = old_ts.timestamp()
        os.utime(old_vid, (old_mtime, old_mtime))

        mem.save_test_run(_sample_run("run-old", user_id=1, created_at=old_ts, screenshot="OLD_SC", video_name="old-run.webm"), user_id=1)
        mem.save_test_run(_sample_run("run-fresh", user_id=1, created_at=fresh_ts, screenshot="FRESH_SC", video_name="fresh-run.webm"), user_id=1)
        mem.save_finding(_sample_finding("fnd-old", user_id=1, run_id="run-old", created_at=old_ts, screenshot="OLD_FND"), user_id=1)

        res = mem.purge_expired_screenshots(max_age_hours=12, videos_dir=vdir)
        assert res["runs_cleaned"] == 1
        assert res["findings_cleaned"] == 1
        assert res["screenshots_removed"] == 3
        assert res["videos_removed"] >= 1

        old_loaded = mem.get_test_run("run-old", user_id=1)
        assert old_loaded is not None
        assert old_loaded["executive_summary"] == "1/1 failed"
        assert old_loaded["task_results"][0]["id"] == "T1"
        assert old_loaded["trace_artifacts"][0]["events"][0]["screenshot_b64"] is None
        assert not old_vid.exists()

        fresh_loaded = mem.get_test_run("run-fresh", user_id=1)
        assert fresh_loaded is not None
        assert fresh_loaded["trace_artifacts"][0]["events"][0]["screenshot_b64"] == "FRESH_SC"
        assert fresh_vid.exists()

        old_fnd = mem.get_finding("fnd-old", user_id=1)
        assert old_fnd is not None
        assert old_fnd["screenshot_b64"] is None
        assert old_fnd["error_message"] == "Button not found"

    # Bounded RAM cache eviction (max_runs_in_ram=3)
    for idx in range(5):
        mem.save_test_run(
            _sample_run(f"run-cap-{idx}", user_id=1, created_at=now + timedelta(seconds=idx), screenshot="SC"),
            user_id=1,
        )
    assert len(mem._test_runs) == 3
    assert "run-cap-4" in mem._test_runs
    assert "run-cap-3" in mem._test_runs
    assert "run-cap-2" in mem._test_runs


def test_email_verification_and_password_reset_flow():
    Session = _make_sqlite_session_factory()

    def override_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    sent: list[dict[str, str]] = []
    orig_send_email = email_service.send_email

    def fake_send_email(*, to_email: str, subject: str, html_body: str, text_body: str) -> None:
        sent.append({"to": to_email, "subject": subject, "text": text_body, "html": html_body})

    email_service.send_email = fake_send_email
    app.dependency_overrides[get_db] = override_db
    try:
        client = TestClient(app)

        # 1) Signup sends verification email and blocks login until verified
        r = client.post(
            "/api/auth/signup",
            json={"email": "newuser@example.com", "password": "oldpassword", "full_name": "New User"},
            headers={"Origin": "http://localhost:3000"},
        )
        assert r.status_code == 201, r.text
        data = r.json()
        assert data["requires_verification"] is True
        assert data["access_token"] is None
        assert len(sent) == 1
        m = re.search(r"http://localhost:3000/verify-email\?token=([A-Za-z0-9_\-]+)", sent[0]["text"])
        assert m, f"Missing verify link in: {sent[0]['text']}"
        verify_token = m.group(1)

        # Login blocked while unverified
        r_login = client.post("/api/auth/login", json={"email": "newuser@example.com", "password": "oldpassword"})
        assert r_login.status_code == 403

        # Unverified user JWT rejected on /api/auth/me
        db_chk = Session()
        u = db_chk.query(User).filter(User.email == "newuser@example.com").first()
        u_id = u.id
        db_chk.close()
        tok_unverified = create_access_token({"sub": str(u_id), "email": "newuser@example.com"})
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok_unverified}"}).status_code == 403

        # Resend within 60s hits cooldown (429)
        assert client.post("/api/auth/resend-verification", json={"email": "newuser@example.com"}).status_code == 429

        # Verify email succeeds & logs user in
        r_ver = client.post("/api/auth/verify-email", json={"token": verify_token})
        assert r_ver.status_code == 200, r_ver.text
        jwt_tok = r_ver.json()["access_token"]
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {jwt_tok}"}).json()["email_verified"] is True

        # Reusing verification token fails
        assert client.post("/api/auth/verify-email", json={"token": verify_token}).status_code == 400

        # 2) Forgot password + reset password
        r_forgot = client.post(
            "/api/auth/forgot-password",
            json={"email": "newuser@example.com"},
            headers={"Origin": "http://localhost:3000"},
        )
        assert r_forgot.status_code == 200
        assert len(sent) == 2
        m2 = re.search(r"http://localhost:3000/reset-password\?token=([A-Za-z0-9_\-]+)", sent[1]["text"])
        assert m2, f"Missing reset link in: {sent[1]['text']}"
        reset_token = m2.group(1)

        r_reset = client.post("/api/auth/reset-password", json={"token": reset_token, "new_password": "newpassword"})
        assert r_reset.status_code == 200, r_reset.text

        # Old password fails, new password works, token cannot be reused
        assert client.post("/api/auth/login", json={"email": "newuser@example.com", "password": "oldpassword"}).status_code == 401
        assert client.post("/api/auth/login", json={"email": "newuser@example.com", "password": "newpassword"}).status_code == 200
        assert client.post("/api/auth/reset-password", json={"token": reset_token, "new_password": "another"}).status_code == 400

        # 3) EmailDeliveryError rolls back signup cleanly (503, no orphan row)
        def fail_send_email(*, to_email: str, subject: str, html_body: str, text_body: str) -> None:
            raise EmailDeliveryError("SMTP down")

        email_service.send_email = fail_send_email
        r_fail = client.post("/api/auth/signup", json={"email": "orphan@example.com", "password": "password123"})
        assert r_fail.status_code == 503
        db_chk2 = Session()
        assert db_chk2.query(User).filter(User.email == "orphan@example.com").first() is None
        db_chk2.close()
    finally:
        email_service.send_email = orig_send_email
        app.dependency_overrides.clear()


if __name__ == "__main__":
    tests = [
        test_unauth_and_demo_rejected,
        test_user_isolation_and_lightweight_lists,
        test_12h_ttl_and_bounded_ram_cache,
        test_email_verification_and_password_reset_flow,
    ]
    for fn in tests:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"\nAll {len(tests)}/{len(tests)} auth & storage tests passed.")
