import base64
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.main import create_app


def _make_test_settings(tmp_path: Path) -> Settings:
    db_file = tmp_path / "bookkeeper_v11_test.db"
    return Settings(
        app_env="development",
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        auto_seed_demo_data=True,
        llm_default_provider="mock",
    )


@pytest.mark.asyncio
async def test_ofx_and_plaid_feed_import_with_dedup(tmp_path: Path) -> None:
    test_app = create_app(_make_test_settings(tmp_path))
    async with (
        test_app.router.lifespan_context(test_app),
        AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client,
    ):
        ofx_payload = """<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><BANKTRANLIST>
<STMTTRN>
<TRNTYPE>DEBIT
<DTPOSTED>20261125120000
<TRNAMT>-149.50
<FITID>FIT-9001
<NAME>AWS Cloud Services
<MEMO>November production compute
</STMTTRN>
<STMTTRN>
<TRNTYPE>CREDIT
<DTPOSTED>20261126
<TRNAMT>2400.00
<FITID>FIT-9002
<NAME>Acme Retainer Client
<MEMO>Monthly advisory retainer
</STMTTRN>
</BANKTRANLIST></STMTRS></STMTTRRS></BANKMSGSRSV1></OFX>"""
        res = await client.post(
            "/api/v1/categorization/import-feed",
            json={"provider": "ofx", "raw_ofx": ofx_payload, "auto_classify": True},
        )
        assert res.status_code == 201
        body = res.json()
        assert body["ingested_count"] == 2
        assert body["deduplicated_count"] == 0
        assert len(body["transaction_ids"]) == 2

        # Re-importing the exact same OFX feed deduplicates both FITIDs
        dup_res = await client.post(
            "/api/v1/categorization/import-feed",
            json={"provider": "ofx", "raw_ofx": ofx_payload, "auto_classify": False},
        )
        assert dup_res.status_code == 201
        assert dup_res.json()["ingested_count"] == 0
        assert dup_res.json()["deduplicated_count"] == 2

        # Plaid /transactions/sync payload (positive = expense, negative = income)
        plaid_res = await client.post(
            "/api/v1/categorization/import-feed",
            json={
                "provider": "plaid",
                "plaid_transactions": [
                    {
                        "transaction_id": "plaid-tx-101",
                        "date": "2026-11-27",
                        "amount": 88.25,
                        "name": "STAPLES #0421",
                        "merchant_name": "Staples",
                        "personal_finance_category": {"primary": "GENERAL_MERCHANDISE"},
                    }
                ],
                "auto_classify": True,
            },
        )
        assert plaid_res.status_code == 201
        plaid_body = plaid_res.json()
        assert plaid_body["ingested_count"] == 1
        assert plaid_body["transactions"][0]["tx_type"] == "expense"
        assert plaid_body["transactions"][0]["vendor"] == "Staples"


@pytest.mark.asyncio
async def test_receipt_ocr_pipeline_and_auto_match(tmp_path: Path) -> None:
    test_app = create_app(_make_test_settings(tmp_path))
    async with (
        test_app.router.lifespan_context(test_app),
        AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client,
    ):
        tx_res = await client.post(
            "/api/v1/categorization/transactions",
            json={
                "tx_date": "2026-11-28",
                "vendor": "GitHub Enterprise",
                "description": "Monthly seat renewal",
                "amount": 210.00,
                "tx_type": "expense",
            },
        )
        assert tx_res.status_code == 201

        receipt_txt = (
            "GitHub Enterprise\n"
            "Date: 11/28/2026\n"
            "Subtotal: $195.00\n"
            "Tax: $15.00\n"
            "Grand Total: $210.00\n"
        )
        encoded = base64.b64encode(receipt_txt.encode("utf-8")).decode("ascii")
        ocr_res = await client.post(
            "/api/v1/receipts/ocr",
            json={"image_base64": encoded, "auto_match": True},
        )
        assert ocr_res.status_code == 201
        data = ocr_res.json()
        assert data["currency"] == "USD"
        assert data["receipt"]["vendor"] == "GitHub Enterprise"
        assert data["receipt"]["receipt_date"] == "2026-11-28"
        assert data["receipt"]["tax_amount"] == 15.0
        assert data["receipt"]["total_amount"] == 210.0
        assert data["matched_to_ledger"] is True
