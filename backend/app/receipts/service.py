import re
from datetime import date

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.categorization.models import LedgerTransaction
from app.core.audit import record_audit_event
from app.receipts.models import Receipt
from app.receipts.ocr import extract_receipt_fields
from app.receipts.schemas import (
    MissingReceiptReminder,
    ReceiptCreate,
    ReceiptOcrRequest,
    ReceiptOcrResponse,
    ReceiptOut,
)


def _parse_ocr_fields(payload: ReceiptCreate) -> tuple[str, str, float, float]:
    """Extract vendor, date, total_amount, and tax_amount from structured or raw OCR text."""
    text = payload.raw_ocr_text or ""
    vendor = (payload.vendor or "").strip()
    if not vendor:
        m_vendor = re.search(r"Vendor\s*:\s*(.+)", text, re.IGNORECASE)
        vendor = m_vendor.group(1).strip() if m_vendor else "Unknown Receipt Vendor"

    receipt_date = (payload.receipt_date or "").strip()
    if not receipt_date:
        m_date = re.search(r"(\d{4}-\d{2}-\d{2})", text)
        receipt_date = m_date.group(1) if m_date else "2026-11-15"

    total_amount = payload.total_amount
    if total_amount is None:
        m_tot = re.search(r"(?:Total|Amount)\s*:\s*\$?(\d+(?:\.\d{1,2})?)", text, re.IGNORECASE)
        if not m_tot:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Receipt total_amount is required or must appear in raw_ocr_text.",
            )
        total_amount = float(m_tot.group(1))

    tax_amount = payload.tax_amount
    if tax_amount == 0.0 and text:
        m_tax = re.search(r"Tax\s*:\s*\$?(\d+(?:\.\d{1,2})?)", text, re.IGNORECASE)
        if m_tax:
            tax_amount = float(m_tax.group(1))

    return vendor[:160], receipt_date[:16], round(total_amount, 2), round(tax_amount, 2)


def _token_similarity(a: str, b: str) -> float:
    tokens_a = {t for t in re.findall(r"[a-z0-9]+", a.lower()) if len(t) > 1}
    tokens_b = {t for t in re.findall(r"[a-z0-9]+", b.lower()) if len(t) > 1}
    if not tokens_a or not tokens_b:
        return 0.0
    return len(tokens_a & tokens_b) / len(tokens_a | tokens_b)


def _parse_iso_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


async def create_receipt(
    db: AsyncSession, payload: ReceiptCreate, actor: str = "bookkeeper"
) -> Receipt:
    """Persist a new extracted receipt record."""
    vendor, receipt_date, total_amount, tax_amount = _parse_ocr_fields(payload)
    subtotal = round(max(total_amount - tax_amount, 0.0), 2)
    receipt = Receipt(
        vendor=vendor,
        receipt_date=receipt_date,
        subtotal=subtotal,
        tax_amount=tax_amount,
        total_amount=total_amount,
        raw_ocr_text=payload.raw_ocr_text.strip(),
        status="unmatched",
    )
    db.add(receipt)
    await db.flush()
    await record_audit_event(
        db,
        actor=actor,
        action="receipt_ingested",
        entity_type="receipt",
        entity_id=receipt.id,
        summary=f"Ingested receipt from {receipt.vendor} (${receipt.total_amount:.2f}).",
    )
    await db.commit()
    await db.refresh(receipt)
    return receipt


async def match_receipts_to_ledger(
    db: AsyncSession,
    amount_tolerance: float = 2.0,
    date_window_days: int = 5,
    actor: str = "receipt-matcher",
) -> tuple[int, int, list[Receipt]]:
    """Deterministically and fuzzily match unmatched receipts to unlinked expense transactions."""
    unmatched_receipts = list(
        (await db.execute(select(Receipt).where(Receipt.status == "unmatched"))).scalars().all()
    )
    candidate_txs = list(
        (
            await db.execute(
                select(LedgerTransaction).where(
                    LedgerTransaction.tx_type == "expense",
                    LedgerTransaction.receipt_id.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )

    matched = 0
    for rec in unmatched_receipts:
        rec_date = _parse_iso_date(rec.receipt_date)
        best_tx: LedgerTransaction | None = None
        best_score = 0.0
        best_method = "unmatched"

        for tx in candidate_txs:
            if tx.receipt_id is not None:
                continue
            diff_amt = abs(tx.amount - rec.total_amount)
            if diff_amt > amount_tolerance:
                continue
            tx_date = _parse_iso_date(tx.tx_date)
            days_apart = abs((tx_date - rec_date).days) if tx_date and rec_date else 0
            if days_apart > date_window_days:
                continue

            sim = _token_similarity(rec.vendor, tx.vendor)
            if sim == 0.0 and diff_amt > 0.01:
                continue

            exact_amt = diff_amt <= 0.01
            amt_score = 1.0 if exact_amt else max(0.0, 1.0 - diff_amt / max(amount_tolerance, 1.0))
            score = 0.50 * amt_score
            score += 0.35 * sim
            score += 0.15 * max(0.0, 1.0 - days_apart / max(date_window_days, 1))
            if score > best_score:
                best_score = round(min(score, 0.99), 2)
                best_tx = tx
                best_method = "deterministic" if (exact_amt and sim >= 0.5) else "fuzzy"

        if best_tx is not None and best_score >= 0.55:
            rec.matched_transaction_id = best_tx.id
            rec.match_confidence = best_score
            rec.match_method = best_method
            rec.status = "matched"
            best_tx.receipt_id = rec.id
            matched += 1
            await record_audit_event(
                db,
                actor=actor,
                action="receipt_matched",
                entity_type="receipt",
                entity_id=rec.id,
                summary=(
                    f"Matched receipt ({rec.vendor} ${rec.total_amount:.2f}) to "
                    f"transaction {best_tx.id} ({best_method}, conf={best_score:.2f})."
                ),
                metadata={"transaction_id": best_tx.id, "method": best_method},
            )

    await db.commit()
    all_receipts = list(
        (await db.execute(select(Receipt).order_by(Receipt.receipt_date.desc()))).scalars().all()
    )
    unmatched_count = sum(1 for r in all_receipts if r.status == "unmatched")
    return matched, unmatched_count, all_receipts


async def list_missing_receipts(
    db: AsyncSession, threshold: float = 75.0
) -> list[MissingReceiptReminder]:
    """Return unreceipted business expense transactions at or above the IRS receipt threshold."""
    rows = (
        (
            await db.execute(
                select(LedgerTransaction)
                .where(
                    LedgerTransaction.tx_type == "expense",
                    LedgerTransaction.is_personal.is_(False),
                    LedgerTransaction.receipt_id.is_(None),
                    LedgerTransaction.amount >= threshold,
                )
                .order_by(LedgerTransaction.amount.desc())
            )
        )
        .scalars()
        .all()
    )
    return [
        MissingReceiptReminder(
            transaction_id=row.id,
            tx_date=row.tx_date,
            vendor=row.vendor,
            amount=row.amount,
            period=row.period,
            threshold=threshold,
            reason=f"Expense >= ${threshold:.2f} without an attached receipt.",
        )
        for row in rows
    ]


async def ingest_receipt_ocr(
    db: AsyncSession, payload: ReceiptOcrRequest, actor: str = "receipt-ocr"
) -> ReceiptOcrResponse:
    """Extract fields via OCR, store receipt, and optionally auto-match to ledger."""
    parsed = extract_receipt_fields(
        raw_text=payload.raw_text,
        image_base64=payload.image_base64,
        vendor_hint=payload.vendor_hint,
    )
    receipt = await create_receipt(
        db,
        ReceiptCreate(
            vendor=str(parsed["vendor"]),
            receipt_date=str(parsed["receipt_date"]),
            total_amount=float(parsed["total_amount"]),
            tax_amount=float(parsed["tax_amount"]),
            raw_ocr_text=str(parsed["raw_ocr_text"]),
        ),
        actor=actor,
    )
    if payload.auto_match:
        await match_receipts_to_ledger(
            db,
            amount_tolerance=payload.amount_tolerance,
            date_window_days=payload.date_window_days,
        )
        await db.refresh(receipt)

    return ReceiptOcrResponse(
        ocr_engine=str(parsed["ocr_engine"]),
        currency=str(parsed["currency"]),
        receipt=ReceiptOut.model_validate(receipt),
        matched_to_ledger=receipt.status == "matched",
    )
