import asyncio
from collections.abc import Coroutine
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.categorization.models import LedgerTransaction
from app.categorization.service import classify_transactions
from app.core.audit import record_audit_event, verify_audit_chain
from app.core.config import Settings, get_settings
from app.core.database import create_engine_and_sessionmaker, init_db
from app.core.llm import LLMRouter
from app.receipts.models import Receipt
from app.receipts.ocr import extract_receipt_fields
from app.receipts.service import list_missing_receipts, match_receipts_to_ledger
from app.tax_rules.service import compute_1099_summary
from app.workers.celery_app import celery_app


def _parse_iso_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def _run_async[T](coro: Coroutine[Any, Any, T]) -> T:
    """Execute an async coroutine safely from sync Celery tasks (even inside an active loop)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


async def _execute_with_fresh_session(
    database_url: str | None,
    runner: Any,
) -> dict[str, Any]:
    """Create a short-lived async engine/session for standalone Celery worker invocations."""
    base_cfg = get_settings()
    cfg = (
        base_cfg.model_copy(update={"database_url": database_url})
        if database_url
        else base_cfg
    )
    engine, session_factory = create_engine_and_sessionmaker(cfg.database_url)
    await init_db(engine)
    try:
        async with session_factory() as db:
            result: dict[str, Any] = await runner(db, cfg)
            return result
    finally:
        await engine.dispose()


async def run_bank_feed_reconciliation_sweep(
    db: AsyncSession,
    settings: Settings,
    llm_router: LLMRouter | None = None,
    *,
    stale_days: int | None = None,
    auto_classify: bool = True,
    actor: str = "celery-beat",
) -> dict[str, Any]:
    """Sweep stale/pending bank-feed transactions and classify pending ledger entries."""
    resolved_stale_days = (
        stale_days if stale_days is not None else settings.stale_reconciliation_days
    )
    today = datetime.now(UTC).date()
    pending_rows = list(
        (
            await db.execute(
                select(LedgerTransaction).where(LedgerTransaction.status == "pending")
            )
        )
        .scalars()
        .all()
    )

    stale_ids: list[str] = []
    bank_feed_pending = 0
    for tx in pending_rows:
        desc_upper = tx.description.upper()
        if any(marker in desc_upper for marker in ("OFX", "QBO", "PLAID", "FITID", "BANK")):
            bank_feed_pending += 1
        parsed_date = _parse_iso_date(tx.tx_date)
        if parsed_date is not None and (today - parsed_date).days >= resolved_stale_days:
            stale_ids.append(tx.id)

    auto_categorized = 0
    auto_flagged = 0
    if auto_classify and pending_rows:
        router = llm_router or LLMRouter(settings)
        auto_categorized, auto_flagged, _ = await classify_transactions(
            db,
            llm_router=router,
            transaction_ids=[tx.id for tx in pending_rows],
            confidence_threshold=0.75,
            actor=f"{actor}:bank-feed-sweep",
        )

    remaining_pending = list(
        (
            await db.execute(
                select(LedgerTransaction).where(LedgerTransaction.status == "pending")
            )
        )
        .scalars()
        .all()
    )
    flagged_count = len(
        (
            await db.execute(
                select(LedgerTransaction).where(LedgerTransaction.status == "flagged")
            )
        )
        .scalars()
        .all()
    )

    await record_audit_event(
        db,
        actor=actor,
        action="worker_bank_feed_reconciliation_sweep",
        entity_type="worker_task",
        entity_id="bank_feed_reconciliation_sweep",
        summary=(
            f"Bank-feed reconciliation sweep processed {len(pending_rows)} pending "
            f"transactions ({len(stale_ids)} stale >= {resolved_stale_days}d; "
            f"categorized={auto_categorized}, flagged={auto_flagged})."
        ),
        metadata={
            "stale_days": resolved_stale_days,
            "pending_before": len(pending_rows),
            "stale_detected": len(stale_ids),
            "bank_feed_pending": bank_feed_pending,
            "auto_categorized": auto_categorized,
            "auto_flagged": auto_flagged,
            "pending_remaining": len(remaining_pending),
        },
    )
    await db.commit()

    return {
        "task_key": "bank_feed_reconciliation_sweep",
        "status": "completed",
        "stale_days": resolved_stale_days,
        "pending_before": len(pending_rows),
        "stale_detected": len(stale_ids),
        "bank_feed_pending": bank_feed_pending,
        "auto_categorized": auto_categorized,
        "auto_flagged": auto_flagged,
        "pending_remaining": len(remaining_pending),
        "flagged_total": flagged_count,
        "checked_at": datetime.now(UTC).isoformat(),
    }


async def run_unmatched_receipts_check(
    db: AsyncSession,
    settings: Settings,
    *,
    amount_tolerance: float = 2.0,
    date_window_days: int = 5,
    actor: str = "celery-beat",
) -> dict[str, Any]:
    """Re-parse incomplete unmatched receipt OCR text, match to ledger, and report missing ones."""
    unmatched_before_rows = list(
        (await db.execute(select(Receipt).where(Receipt.status == "unmatched"))).scalars().all()
    )
    ocr_refreshed = 0
    for rec in unmatched_before_rows:
        if rec.raw_ocr_text.strip() and (
            rec.vendor == "Unknown Receipt Vendor" or rec.total_amount <= 0
        ):
            parsed = extract_receipt_fields(raw_text=rec.raw_ocr_text)
            rec.vendor = str(parsed["vendor"])[:160]
            rec.receipt_date = str(parsed["receipt_date"])[:16]
            rec.total_amount = round(float(parsed["total_amount"]), 2)
            rec.tax_amount = round(float(parsed["tax_amount"]), 2)
            rec.subtotal = round(max(rec.total_amount - rec.tax_amount, 0.0), 2)
            ocr_refreshed += 1
    if ocr_refreshed:
        await db.flush()

    newly_matched, unmatched_remaining, all_receipts = await match_receipts_to_ledger(
        db,
        amount_tolerance=amount_tolerance,
        date_window_days=date_window_days,
        actor=f"{actor}:receipt-sweep",
    )

    matched_tx_ids = [
        r.matched_transaction_id for r in all_receipts if r.matched_transaction_id is not None
    ]
    linked_uncategorized = 0
    if matched_tx_ids:
        linked_txs = list(
            (
                await db.execute(
                    select(LedgerTransaction).where(LedgerTransaction.id.in_(matched_tx_ids))
                )
            )
            .scalars()
            .all()
        )
        linked_uncategorized = sum(
            1 for tx in linked_txs if tx.coa_code is None or tx.status == "pending"
        )

    missing_reminders = await list_missing_receipts(db, threshold=settings.irs_receipt_threshold)

    await record_audit_event(
        db,
        actor=actor,
        action="worker_unmatched_receipts_check",
        entity_type="worker_task",
        entity_id="unmatched_receipts_check",
        summary=(
            f"Receipt OCR & match sweep matched {newly_matched} receipts "
            f"({unmatched_remaining} unmatched remaining; "
            f"{len(missing_reminders)} missing receipts >= ${settings.irs_receipt_threshold:.2f})."
        ),
        metadata={
            "unmatched_before": len(unmatched_before_rows),
            "ocr_refreshed": ocr_refreshed,
            "newly_matched": newly_matched,
            "unmatched_remaining": unmatched_remaining,
            "linked_uncategorized": linked_uncategorized,
            "missing_receipt_reminders": len(missing_reminders),
        },
    )
    await db.commit()

    return {
        "task_key": "unmatched_receipts_check",
        "status": "completed",
        "unmatched_before": len(unmatched_before_rows),
        "ocr_refreshed": ocr_refreshed,
        "newly_matched": newly_matched,
        "unmatched_remaining": unmatched_remaining,
        "linked_uncategorized": linked_uncategorized,
        "missing_receipt_reminders": len(missing_reminders),
        "irs_threshold": settings.irs_receipt_threshold,
        "checked_at": datetime.now(UTC).isoformat(),
    }


async def run_compliance_1099_sweep(
    db: AsyncSession,
    settings: Settings,
    *,
    actor: str = "celery-beat",
) -> dict[str, Any]:
    """Evaluate contractor disbursements against the $600 1099-NEC threshold and W-9 coverage."""
    summaries = await compute_1099_summary(db, threshold=settings.form_1099_threshold)
    requiring = [c for c in summaries if c.requires_1099_nec]
    ready = [c for c in requiring if c.filing_status == "ready_for_1099"]
    missing_w9 = [c for c in requiring if c.filing_status == "missing_w9_tin"]

    await record_audit_event(
        db,
        actor=actor,
        action="worker_compliance_1099_sweep",
        entity_type="worker_task",
        entity_id="compliance_1099_sweep",
        summary=(
            f"1099-NEC (${settings.form_1099_threshold:.2f}) sweep evaluated "
            f"{len(summaries)} contractors: {len(requiring)} above threshold, "
            f"{len(missing_w9)} missing W-9/TIN."
        ),
        metadata={
            "threshold": settings.form_1099_threshold,
            "contractors_evaluated": len(summaries),
            "contractors_requiring_1099": len(requiring),
            "ready_for_1099": len(ready),
            "missing_w9_tin": len(missing_w9),
            "missing_w9_vendors": [c.vendor for c in missing_w9],
        },
    )
    await db.commit()

    return {
        "task_key": "compliance_1099_sweep",
        "status": "completed",
        "threshold": settings.form_1099_threshold,
        "contractors_evaluated": len(summaries),
        "contractors_requiring_1099": len(requiring),
        "ready_for_1099": len(ready),
        "missing_w9_tin": len(missing_w9),
        "missing_w9_vendors": [c.vendor for c in missing_w9],
        "checked_at": datetime.now(UTC).isoformat(),
    }


async def run_audit_chain_integrity_sweep(
    db: AsyncSession,
    settings: Settings,
    *,
    actor: str = "celery-beat",
) -> dict[str, Any]:
    """Verify SHA-256 hash-chain integrity across all persisted audit log entries."""
    del settings
    verification = await verify_audit_chain(db)
    is_valid = bool(verification["valid"])
    total_entries = int(verification["total_entries"])
    latest_hash = verification["latest_hash"]
    broken_at = verification["broken_at_sequence"]

    if is_valid:
        entry = await record_audit_event(
            db,
            actor=actor,
            action="worker_audit_chain_verified",
            entity_type="audit_chain",
            entity_id="sha256-ledger",
            summary=(
                f"SHA-256 audit chain integrity verified across {total_entries} entries."
            ),
            metadata={"verified_entries": total_entries, "previous_latest_hash": latest_hash},
        )
        await db.commit()
        total_entries += 1
        latest_hash = entry.entry_hash

    return {
        "task_key": "audit_chain_integrity_sweep",
        "status": "completed" if is_valid else "alert",
        "valid": is_valid,
        "total_entries": total_entries,
        "latest_hash": latest_hash,
        "broken_at_sequence": broken_at,
        "checked_at": datetime.now(UTC).isoformat(),
    }


@celery_app.task(name="app.workers.tasks.bank_feed_reconciliation_sweep")
def bank_feed_reconciliation_sweep(
    database_url: str | None = None,
    stale_days: int | None = None,
    auto_classify: bool = True,
    actor: str = "celery-beat",
) -> dict[str, Any]:
    """Celery task wrapper for periodic bank-feed stale reconciliation sweep."""

    async def _runner(db: AsyncSession, cfg: Settings) -> dict[str, Any]:
        return await run_bank_feed_reconciliation_sweep(
            db,
            cfg,
            stale_days=stale_days,
            auto_classify=auto_classify,
            actor=actor,
        )

    return _run_async(_execute_with_fresh_session(database_url, _runner))


@celery_app.task(name="app.workers.tasks.unmatched_receipts_check")
def unmatched_receipts_check(
    database_url: str | None = None,
    amount_tolerance: float = 2.0,
    date_window_days: int = 5,
    actor: str = "celery-beat",
) -> dict[str, Any]:
    """Celery task wrapper for periodic unmatched receipt OCR & categorization check."""

    async def _runner(db: AsyncSession, cfg: Settings) -> dict[str, Any]:
        return await run_unmatched_receipts_check(
            db,
            cfg,
            amount_tolerance=amount_tolerance,
            date_window_days=date_window_days,
            actor=actor,
        )

    return _run_async(_execute_with_fresh_session(database_url, _runner))


@celery_app.task(name="app.workers.tasks.compliance_1099_sweep")
def compliance_1099_sweep(
    database_url: str | None = None,
    actor: str = "celery-beat",
) -> dict[str, Any]:
    """Celery task wrapper for periodic 1099-NEC $600 threshold compliance sweep."""

    async def _runner(db: AsyncSession, cfg: Settings) -> dict[str, Any]:
        return await run_compliance_1099_sweep(db, cfg, actor=actor)

    return _run_async(_execute_with_fresh_session(database_url, _runner))


@celery_app.task(name="app.workers.tasks.audit_chain_integrity_sweep")
def audit_chain_integrity_sweep(
    database_url: str | None = None,
    actor: str = "celery-beat",
) -> dict[str, Any]:
    """Celery task wrapper for periodic SHA-256 audit-chain integrity verification."""

    async def _runner(db: AsyncSession, cfg: Settings) -> dict[str, Any]:
        return await run_audit_chain_integrity_sweep(db, cfg, actor=actor)

    return _run_async(_execute_with_fresh_session(database_url, _runner))


CELERY_TASKS_BY_KEY: dict[str, Any] = {
    "bank_feed_reconciliation_sweep": bank_feed_reconciliation_sweep,
    "unmatched_receipts_check": unmatched_receipts_check,
    "compliance_1099_sweep": compliance_1099_sweep,
    "audit_chain_integrity_sweep": audit_chain_integrity_sweep,
}


async def execute_worker_task_inline(
    task_key: str,
    db: AsyncSession,
    settings: Settings,
    llm_router: LLMRouter | None = None,
    *,
    actor: str = "manual-worker-trigger",
) -> dict[str, Any]:
    """Execute one of the four registered worker sweeps inline against an active AsyncSession."""
    if task_key == "bank_feed_reconciliation_sweep":
        return await run_bank_feed_reconciliation_sweep(
            db, settings, llm_router=llm_router, actor=actor
        )
    if task_key == "unmatched_receipts_check":
        return await run_unmatched_receipts_check(db, settings, actor=actor)
    if task_key == "compliance_1099_sweep":
        return await run_compliance_1099_sweep(db, settings, actor=actor)
    if task_key == "audit_chain_integrity_sweep":
        return await run_audit_chain_integrity_sweep(db, settings, actor=actor)
    raise KeyError(f"Unknown worker task key '{task_key}'.")
