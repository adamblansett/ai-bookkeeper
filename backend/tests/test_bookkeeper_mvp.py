from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.core.pii import redact_pii
from app.main import create_app


def _make_test_settings(tmp_path: Path) -> Settings:
    db_file = tmp_path / "bookkeeper_test.db"
    return Settings(
        app_env="development",
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        auto_seed_demo_data=True,
        llm_default_provider="mock",
    )


def test_pii_redaction_masks_ssn_ein_and_accounts() -> None:
    raw = (
        "Contractor email alice@vendor.example SSN 123-45-6789 "
        "EIN 12-3456789 Account #9988776655"
    )
    res = redact_pii(raw)
    assert "[REDACTED_EMAIL]" in res.redacted_text
    assert "[REDACTED_SSN]" in res.redacted_text
    assert "[REDACTED_TAX_ID]" in res.redacted_text
    assert "[REDACTED_ACCOUNT]" in res.redacted_text
    assert res.redactions_count >= 4


@pytest.mark.asyncio
async def test_categorization_csv_splits_and_receipt_matching(tmp_path: Path) -> None:
    test_app = create_app(_make_test_settings(tmp_path))
    async with test_app.router.lifespan_context(test_app), AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://test"
    ) as client:
        summary = await client.get("/api/v1/dashboard/summary")
        assert summary.status_code == 200
        assert summary.json()["total_transactions"] == 6

        classify_res = await client.post("/api/v1/categorization/classify", json={})
        assert classify_res.status_code == 200
        assert classify_res.json()["processed_count"] == 2
        assert classify_res.json()["categorized_count"] == 2

        # Ingest CSV and verify split validation + valid split
        csv_res = await client.post(
            "/api/v1/categorization/ingest-csv",
            json={
                "csv_text": (
                    "tx_date,vendor,description,amount,tx_type\n"
                    "2026-11-24,Office Depot,Printer paper and laptop dock,200.00,expense\n"
                )
            },
        )
        assert csv_res.status_code == 201
        tx_id = csv_res.json()["transaction_ids"][0]

        bad_split = await client.post(
            f"/api/v1/categorization/transactions/{tx_id}/split",
            json={
                "lines": [
                    {"coa_code": "6500", "amount": 100.00, "memo": "Supplies"},
                    {"coa_code": "6100", "amount": 50.00, "memo": "Mismatch"},
                ]
            },
        )
        assert bad_split.status_code == 422

        good_split = await client.post(
            f"/api/v1/categorization/transactions/{tx_id}/split",
            json={
                "lines": [
                    {"coa_code": "6500", "amount": 120.00, "memo": "Hardware"},
                    {"coa_code": "6100", "amount": 80.00, "memo": "Software"},
                ]
            },
        )
        assert good_split.status_code == 200
        assert good_split.json()["is_split"] is True
        assert len(good_split.json()["splits"]) == 2

        # Receipt matching & missing-receipt reminders
        match_res = await client.post("/api/v1/receipts/match", json={})
        assert match_res.status_code == 200
        assert match_res.json()["matched_count"] == 2

        missing_res = await client.get("/api/v1/receipts/missing")
        assert missing_res.status_code == 200
        missing_vendors = {m["vendor"] for m in missing_res.json()}
        assert "Delta Air Lines" in missing_vendors


@pytest.mark.asyncio
async def test_tax_1099_workpaper_hitl_signoff_and_audit_chain(tmp_path: Path) -> None:
    test_app = create_app(_make_test_settings(tmp_path))
    async with test_app.router.lifespan_context(test_app), AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://test"
    ) as client:
        contractors = (await client.get("/api/v1/tax/1099-summary")).json()
        by_vendor = {c["vendor"]: c for c in contractors}
        assert by_vendor["Jordan Dev Studio"]["filing_status"] == "missing_w9_tin"
        assert by_vendor["Apex Bookkeeping Advisory"]["filing_status"] == "ready_for_1099"

        # Classify pending items first so only missing_w9_tin blocks signoff
        await client.post("/api/v1/categorization/classify", json={})

        wp_res = await client.post(
            "/api/v1/workpapers/generate", json={"period": "2026-11"}
        )
        assert wp_res.status_code == 201
        wp = wp_res.json()
        assert wp["trial_balance_balanced"] is True
        assert wp["open_high_exceptions"] >= 1

        # HITL CPA sign-off must return 409 while high-severity exceptions remain
        blocked = await client.post(
            f"/api/v1/workpapers/{wp['id']}/signoff",
            json={"reviewer": "CPA Jane Doe", "notes": "Attempting early close"},
        )
        assert blocked.status_code == 409

        # Test clean period 2026-12 -> generate + CPA signoff + lock enforcement
        clean_tx = await client.post(
            "/api/v1/categorization/transactions",
            json={
                "tx_date": "2026-12-02",
                "vendor": "Vercel",
                "description": "Production hosting",
                "amount": 40.00,
                "tx_type": "expense",
                "coa_code": "6100",
            },
        )
        assert clean_tx.status_code == 201

        wp_dec = await client.post(
            "/api/v1/workpapers/generate", json={"period": "2026-12"}
        )
        assert wp_dec.status_code == 201
        wp_dec_id = wp_dec.json()["id"]
        assert wp_dec.json()["open_high_exceptions"] == 0

        signed = await client.post(
            f"/api/v1/workpapers/{wp_dec_id}/signoff",
            json={"reviewer": "CPA Jane Doe", "notes": "Tie-out verified"},
        )
        assert signed.status_code == 200
        assert signed.json()["status"] == "signed_off"

        # Locked period rejects regeneration & duplicate signoff with 409
        regen_locked = await client.post(
            "/api/v1/workpapers/generate", json={"period": "2026-12"}
        )
        assert regen_locked.status_code == 409

        export_res = await client.get(f"/api/v1/workpapers/{wp_dec_id}/export")
        assert export_res.status_code == 200
        assert "Period-End Workpaper Pack — 2026-12" in export_res.json()["markdown_report"]

        audit_verify = await client.get("/api/v1/audit/verify")
        assert audit_verify.status_code == 200
        assert audit_verify.json()["valid"] is True
        assert audit_verify.json()["total_entries"] >= 6
