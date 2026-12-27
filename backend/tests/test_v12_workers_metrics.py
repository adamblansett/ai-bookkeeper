from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.config import Settings
from app.core.rbac import sign_rbac_token
from app.main import create_app
from app.workers.celery_app import SCHEDULE_BY_KEY, celery_app, configure_celery_app
from app.workers.tasks import (
    audit_chain_integrity_sweep,
    bank_feed_reconciliation_sweep,
    compliance_1099_sweep,
    unmatched_receipts_check,
)


def _make_v12_settings(
    tmp_path: Path,
    *,
    db_name: str = "bookkeeper_v12_test.db",
    rate_limit_rpm: int = 120,
    rate_limit_enabled: bool = True,
) -> Settings:
    db_file = tmp_path / db_name
    return Settings(
        app_env="development",
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        auto_seed_demo_data=True,
        llm_default_provider="mock",
        task_execution_mode="inline",
        celery_task_always_eager=True,
        rate_limit_enabled=rate_limit_enabled,
        rate_limit_requests_per_minute=rate_limit_rpm,
    )


@pytest.mark.asyncio
async def test_worker_schedules_and_rbac_enforcement(tmp_path: Path) -> None:
    cfg = _make_v12_settings(tmp_path)
    test_app = create_app(cfg)

    # Confirm all 4 periodic sweeps are registered in Celery Beat schedule
    assert set(SCHEDULE_BY_KEY.keys()) == {
        "bank_feed_reconciliation_sweep",
        "unmatched_receipts_check",
        "compliance_1099_sweep",
        "audit_chain_integrity_sweep",
    }
    for task_key in SCHEDULE_BY_KEY:
        assert task_key in celery_app.conf.beat_schedule

    async with (
        test_app.router.lifespan_context(test_app),
        AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client,
    ):
        sched_res = await client.get("/api/v1/workers/schedules")
        assert sched_res.status_code == 200
        sched_body = sched_res.json()
        assert sched_body["execution_mode"] == "inline"
        assert sched_body["task_always_eager"] is True
        returned_keys = {item["task_key"] for item in sched_body["schedules"]}
        assert returned_keys == set(SCHEDULE_BY_KEY.keys())

        # Missing credentials -> 401
        no_auth = await client.post("/api/v1/workers/tasks/compliance_1099_sweep/run")
        assert no_auth.status_code == 401

        # Tampered bearer token -> 401
        bad_bearer = await client.post(
            "/api/v1/workers/tasks/compliance_1099_sweep/run",
            headers={"Authorization": "Bearer alice:admin:badsignature"},
        )
        assert bad_bearer.status_code == 401

        # Low-privilege roles -> 403
        for forbidden_role in ("viewer", "bookkeeper"):
            denied = await client.post(
                "/api/v1/workers/tasks/compliance_1099_sweep/run",
                headers={"X-User-Role": forbidden_role},
            )
            assert denied.status_code == 403

        # Unknown task key with authorized role -> 404
        not_found = await client.post(
            "/api/v1/workers/tasks/nonexistent_sweep/run",
            headers={"X-User-Role": "admin"},
        )
        assert not_found.status_code == 404

        # Valid HMAC-signed bearer token for CPA role -> 200
        token = sign_rbac_token("cpa.jane", "cpa", cfg.auth_secret_key)
        allowed = await client.post(
            "/api/v1/workers/tasks/compliance_1099_sweep/run",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert allowed.status_code == 200
        data = allowed.json()
        assert data["task_key"] == "compliance_1099_sweep"
        assert data["role"] == "cpa"
        assert data["triggered_by"] == "cpa.jane"
        assert data["result"]["contractors_requiring_1099"] == 2
        assert "Jordan Dev Studio" in data["result"]["missing_w9_vendors"]


@pytest.mark.asyncio
async def test_all_four_worker_tasks_via_api_and_eager_celery(tmp_path: Path) -> None:
    cfg = _make_v12_settings(tmp_path, db_name="workers_eager.db")
    configure_celery_app(celery_app, cfg)
    test_app = create_app(cfg)

    async with (
        test_app.router.lifespan_context(test_app),
        AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client,
    ):
        admin_headers = {"X-User-Role": "admin", "X-Actor": "ops-admin"}

        # 1) Bank-feed stale reconciliation sweep
        bf_res = await client.post(
            "/api/v1/workers/tasks/bank_feed_reconciliation_sweep/run",
            headers=admin_headers,
        )
        assert bf_res.status_code == 200
        bf_result = bf_res.json()["result"]
        assert bf_result["status"] == "completed"
        assert bf_result["pending_before"] == 2
        assert bf_result["auto_categorized"] == 2
        assert bf_result["pending_remaining"] == 0

        # 2) Unmatched receipt OCR & categorization check
        rcpt_res = await client.post(
            "/api/v1/workers/tasks/unmatched_receipts_check/run",
            headers=admin_headers,
        )
        assert rcpt_res.status_code == 200
        rcpt_result = rcpt_res.json()["result"]
        assert rcpt_result["status"] == "completed"
        assert rcpt_result["unmatched_before"] == 2
        assert rcpt_result["newly_matched"] == 2
        assert rcpt_result["unmatched_remaining"] == 0
        assert rcpt_result["missing_receipt_reminders"] >= 1

        # 3) 1099-NEC $600 threshold compliance sweep
        c1099_res = await client.post(
            "/api/v1/workers/tasks/compliance_1099_sweep/run",
            headers=admin_headers,
        )
        assert c1099_res.status_code == 200
        c1099_result = c1099_res.json()["result"]
        assert c1099_result["threshold"] == 600.0
        assert c1099_result["contractors_requiring_1099"] == 2
        assert c1099_result["ready_for_1099"] == 1
        assert c1099_result["missing_w9_tin"] == 1

        # 4) SHA-256 audit-chain integrity verification
        audit_res = await client.post(
            "/api/v1/workers/tasks/audit_chain_integrity_sweep/run",
            headers=admin_headers,
        )
        assert audit_res.status_code == 200
        audit_result = audit_res.json()["result"]
        assert audit_result["status"] == "completed"
        assert audit_result["valid"] is True
        assert audit_result["broken_at_sequence"] is None
        assert audit_result["total_entries"] >= 8

        # Offline Celery task_always_eager dispatch directly via .delay() (no Redis)
        assert celery_app.conf.task_always_eager is True
        eager_bf = bank_feed_reconciliation_sweep.delay(database_url=cfg.database_url)
        assert eager_bf.get()["status"] == "completed"

        eager_rcpt = unmatched_receipts_check.delay(database_url=cfg.database_url)
        assert eager_rcpt.get()["status"] == "completed"

        eager_1099 = compliance_1099_sweep.delay(database_url=cfg.database_url)
        assert eager_1099.get()["contractors_requiring_1099"] == 2

        eager_audit = audit_chain_integrity_sweep.delay(database_url=cfg.database_url)
        assert eager_audit.get()["valid"] is True


@pytest.mark.asyncio
async def test_prometheus_metrics_rate_limit_exemption_and_live_tamper_gauge(
    tmp_path: Path,
) -> None:
    cfg = _make_v12_settings(tmp_path, db_name="metrics_test.db", rate_limit_rpm=50)
    test_app = create_app(cfg)

    async with (
        test_app.router.lifespan_context(test_app),
        AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client,
    ):
        # Generate HTTP traffic, worker run, blocked 409 HITL sign-off, and approved HITL sign-off
        await client.get("/api/v1/dashboard/summary")
        await client.post(
            "/api/v1/workers/tasks/bank_feed_reconciliation_sweep/run",
            headers={"X-User-Role": "admin"},
        )

        # Blocked 409 sign-off on 2026-11 (missing W-9 high exception)
        wp_nov = await client.post("/api/v1/workpapers/generate", json={"period": "2026-11"})
        assert wp_nov.status_code == 201
        blocked = await client.post(
            f"/api/v1/workpapers/{wp_nov.json()['id']}/signoff",
            json={"reviewer": "CPA Jane Doe", "notes": "Early sign-off test"},
        )
        assert blocked.status_code == 409

        # Approved sign-off on clean period 2026-12
        tx_dec = await client.post(
            "/api/v1/categorization/transactions",
            json={
                "tx_date": "2026-12-03",
                "vendor": "Vercel",
                "description": "Production hosting",
                "amount": 45.0,
                "tx_type": "expense",
                "coa_code": "6100",
            },
        )
        assert tx_dec.status_code == 201
        wp_dec = await client.post("/api/v1/workpapers/generate", json={"period": "2026-12"})
        assert wp_dec.status_code == 201
        approved = await client.post(
            f"/api/v1/workpapers/{wp_dec.json()['id']}/signoff",
            json={"reviewer": "CPA Jane Doe", "notes": "Clean close"},
        )
        assert approved.status_code == 200

        # Scrape root GET /metrics
        metrics_res = await client.get("/metrics")
        assert metrics_res.status_code == 200
        assert "text/plain" in metrics_res.headers["content-type"]
        assert "0.0.4" in metrics_res.headers["content-type"]

        body = metrics_res.text
        assert "ai_bookkeeper_http_requests_total" in body
        assert "ai_bookkeeper_http_request_duration_seconds_bucket" in body
        assert "ai_bookkeeper_reconciliation_pending_transactions 0.0" in body
        assert "ai_bookkeeper_reconciliation_unmatched_receipts" in body
        assert "ai_bookkeeper_compliance_1099_threshold_contractors 2.0" in body
        assert 'ai_bookkeeper_workpaper_hitl_approvals_total{outcome="blocked_409"} 1.0' in body
        assert 'ai_bookkeeper_workpaper_hitl_approvals_total{outcome="approved"} 1.0' in body
        assert (
            'ai_bookkeeper_worker_task_runs_total{status="success",'
            'task_key="bank_feed_reconciliation_sweep"} 1.0' in body
        )
        assert "ai_bookkeeper_audit_chain_healthy 1.0" in body

        # Live tamper detection: mutate audit_logs directly in SQLite and re-scrape /metrics
        async with test_app.state.session_factory() as db:
            await db.execute(
                text(
                    "UPDATE audit_logs SET summary = 'TAMPERED_LEDGER_ENTRY' "
                    "WHERE sequence_num = 1"
                )
            )
            await db.commit()

        tampered_metrics = await client.get("/metrics")
        assert tampered_metrics.status_code == 200
        assert "ai_bookkeeper_audit_chain_healthy 0.0" in tampered_metrics.text

        # Worker audit integrity sweep must also raise an alert on the tampered chain
        alert_run = await client.post(
            "/api/v1/workers/tasks/audit_chain_integrity_sweep/run",
            headers={"X-User-Role": "cpa"},
        )
        assert alert_run.status_code == 200
        assert alert_run.json()["status"] == "alert"
        assert alert_run.json()["result"]["valid"] is False
        assert alert_run.json()["result"]["broken_at_sequence"] == 1


@pytest.mark.asyncio
async def test_metrics_endpoint_is_exempt_from_rate_limiting(tmp_path: Path) -> None:
    cfg = _make_v12_settings(
        tmp_path,
        db_name="ratelimit_test.db",
        rate_limit_rpm=2,
        rate_limit_enabled=True,
    )
    test_app = create_app(cfg)

    async with (
        test_app.router.lifespan_context(test_app),
        AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client,
    ):
        assert (await client.get("/api/v1/dashboard/summary")).status_code == 200
        assert (await client.get("/api/v1/dashboard/summary")).status_code == 200

        # Third API call within the 1-minute window must be rate-limited
        limited = await client.get("/api/v1/dashboard/summary")
        assert limited.status_code == 429
        assert "retry-after" in limited.headers

        # Root /metrics and health probes must remain exempt even while API is rate-limited
        for _ in range(3):
            m_res = await client.get("/metrics")
            assert m_res.status_code == 200
            h_res = await client.get("/api/v1/health/live")
            assert h_res.status_code == 200
