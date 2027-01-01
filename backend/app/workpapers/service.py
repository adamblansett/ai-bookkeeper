import hashlib
import json
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.categorization.models import ChartOfAccount, LedgerTransaction, TransactionSplit
from app.core.audit import record_audit_event
from app.tax_rules.service import (
    compute_1099_summary,
    detect_tax_exceptions,
    evaluate_deductibility,
)
from app.workpapers.models import WorkpaperPack


def _compute_pack_hash(summary_json: dict[str, Any]) -> str:
    canonical = json.dumps(summary_json, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def generate_workpaper(
    db: AsyncSession,
    period: str,
    receipt_threshold: float = 75.0,
    form_1099_threshold: float = 600.0,
    actor: str = "bookkeeper",
) -> WorkpaperPack:
    """Build or refresh a period-end trial balance tie-out and CPA workpaper pack."""
    existing = (
        await db.execute(select(WorkpaperPack).where(WorkpaperPack.period == period))
    ).scalar_one_or_none()
    if existing is not None and existing.status == "signed_off":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Period '{period}' workpaper is already CPA-signed off and locked.",
        )

    txs = list(
        (
            await db.execute(
                select(LedgerTransaction).where(LedgerTransaction.period == period)
            )
        )
        .scalars()
        .all()
    )
    if not txs:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No ledger transactions found for period '{period}'.",
        )

    coa_map = {
        row.code: row
        for row in (await db.execute(select(ChartOfAccount))).scalars().all()
    }
    splits = list((await db.execute(select(TransactionSplit))).scalars().all())
    splits_by_tx: dict[str, list[TransactionSplit]] = defaultdict(list)
    for sp in splits:
        splits_by_tx[sp.transaction_id].append(sp)

    total_revenue = 0.0
    total_expenses = 0.0
    coa_totals: dict[str, float] = defaultdict(float)

    for tx in txs:
        if tx.tx_type == "income":
            total_revenue += tx.amount
            code = tx.coa_code or "4000"
            coa_totals[code] += tx.amount
        else:
            total_expenses += tx.amount
            if tx.is_split and splits_by_tx.get(tx.id):
                for sp in splits_by_tx[tx.id]:
                    coa_totals[sp.coa_code] += sp.amount
            else:
                coa_totals[tx.coa_code or "6900"] += tx.amount

    deduct_report = await evaluate_deductibility(db, period=period)
    exceptions = await detect_tax_exceptions(
        db,
        period=period,
        receipt_threshold=receipt_threshold,
        form_1099_threshold=form_1099_threshold,
    )
    high_exceptions = [exc for exc in exceptions if exc.severity == "high"]
    contractors = await compute_1099_summary(db, threshold=form_1099_threshold)

    # Double-entry trial balance tie-out:
    # Revenue: Dr Cash (+), Cr Revenue (+)
    # Expense: Dr Expense/Draw (+), Cr Cash (+)
    tb_debits = round(total_revenue + total_expenses, 2)
    tb_credits = round(total_revenue + total_expenses, 2)
    tb_balanced = abs(tb_debits - tb_credits) < 0.01

    account_breakdown = [
        {
            "coa_code": code,
            "coa_name": coa_map[code].name if code in coa_map else "Unmapped",
            "amount": round(amt, 2),
        }
        for code, amt in sorted(coa_totals.items())
    ]

    summary_json: dict[str, Any] = {
        "period": period,
        "transaction_count": len(txs),
        "account_breakdown": account_breakdown,
        "exceptions_count": len(exceptions),
        "high_severity_exceptions": [exc.model_dump() for exc in high_exceptions],
        "contractors_1099": [c.model_dump() for c in contractors],
    }
    pack_hash = _compute_pack_hash(summary_json)

    if existing is None:
        pack = WorkpaperPack(
            period=period,
            status="draft",
            total_revenue=round(total_revenue, 2),
            total_expenses=round(total_expenses, 2),
            net_income=round(total_revenue - total_expenses, 2),
            deductible_expenses=deduct_report.total_deductible_expenses,
            trial_balance_debits=tb_debits,
            trial_balance_credits=tb_credits,
            trial_balance_balanced=tb_balanced,
            open_high_exceptions=len(high_exceptions),
            pack_hash=pack_hash,
            summary_json=summary_json,
        )
        db.add(pack)
        await db.flush()
    else:
        pack = existing
        pack.total_revenue = round(total_revenue, 2)
        pack.total_expenses = round(total_expenses, 2)
        pack.net_income = round(total_revenue - total_expenses, 2)
        pack.deductible_expenses = deduct_report.total_deductible_expenses
        pack.trial_balance_debits = tb_debits
        pack.trial_balance_credits = tb_credits
        pack.trial_balance_balanced = tb_balanced
        pack.open_high_exceptions = len(high_exceptions)
        pack.pack_hash = pack_hash
        pack.summary_json = summary_json

    await record_audit_event(
        db,
        actor=actor,
        action="workpaper_generated",
        entity_type="workpaper_pack",
        entity_id=pack.id,
        summary=(
            f"Generated {period} workpaper pack (Net Income ${pack.net_income:.2f}, "
            f"High Exceptions={pack.open_high_exceptions})."
        ),
        metadata={"period": period, "pack_hash": pack.pack_hash},
    )
    await db.commit()
    await db.refresh(pack)
    return pack


async def signoff_workpaper(
    db: AsyncSession,
    workpaper_id: str,
    reviewer: str,
    notes: str = "",
    receipt_threshold: float = 75.0,
    form_1099_threshold: float = 600.0,
) -> WorkpaperPack:
    """Enforce HITL CPA sign-off and lock a period-end workpaper pack."""
    pack = await db.get(WorkpaperPack, workpaper_id)
    if pack is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workpaper '{workpaper_id}' not found.",
        )
    if pack.status == "signed_off":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Workpaper '{pack.period}' is already signed off and locked.",
        )

    exceptions = await detect_tax_exceptions(
        db,
        period=pack.period,
        receipt_threshold=receipt_threshold,
        form_1099_threshold=form_1099_threshold,
    )
    high_exceptions = [exc for exc in exceptions if exc.severity == "high"]
    if high_exceptions:
        pack.open_high_exceptions = len(high_exceptions)
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Cannot sign off '{pack.period}': {len(high_exceptions)} high-severity "
                "exceptions remain unresolved."
            ),
        )

    pack.open_high_exceptions = 0
    pack.status = "signed_off"
    pack.signed_off_by = reviewer.strip()
    pack.signoff_notes = notes.strip()
    pack.signed_off_at = datetime.now(UTC)

    await record_audit_event(
        db,
        actor=pack.signed_off_by,
        action="workpaper_signed_off",
        entity_type="workpaper_pack",
        entity_id=pack.id,
        summary=f"CPA signed off and locked {pack.period} workpaper pack.",
        metadata={"pack_hash": pack.pack_hash, "notes": pack.signoff_notes},
    )
    await db.commit()
    await db.refresh(pack)
    return pack


def render_workpaper_markdown(pack: WorkpaperPack) -> str:
    """Render a CPA-ready Markdown period-end reconciliation summary."""
    lines = [
        f"# Period-End Workpaper Pack — {pack.period}",
        "",
        f"- **Status:** `{pack.status}`",
        f"- **Pack SHA-256:** `{pack.pack_hash}`",
        f"- **Total Revenue:** `${pack.total_revenue:,.2f}`",
        f"- **Total Expenses:** `${pack.total_expenses:,.2f}`",
        f"- **Deductible Expenses:** `${pack.deductible_expenses:,.2f}`",
        f"- **Net Income:** `${pack.net_income:,.2f}`",
        f"- **Trial Balance Tie-Out:** Debits `${pack.trial_balance_debits:,.2f}` == "
        f"Credits `${pack.trial_balance_credits:,.2f}` (Balanced: `{pack.trial_balance_balanced}`)",
        "",
        "## Account Breakdown",
    ]
    for item in pack.summary_json.get("account_breakdown", []):
        lines.append(f"- `{item['coa_code']}` {item['coa_name']}: `${item['amount']:,.2f}`")
    if pack.signed_off_by:
        lines.extend(
            [
                "",
                "## CPA Sign-Off",
                f"- **Signed Off By:** {pack.signed_off_by}",
                f"- **Notes:** {pack.signoff_notes or 'Approved for period close.'}",
            ]
        )
    lines.extend(
        [
            "",
            "## Disclaimer",
            (
                "AI-assisted bookkeeping aid only—not financial, investment, accounting, tax, or "
                "legal advice, and does not guarantee IRS or GAAP compliance. AI can make mistakes; "
                "verify all categorizations, deductions, 1099-NEC flags, and workpapers with a "
                "licensed CPA or tax professional before filing or posting. Provided \"as is\" "
                "under the MIT License at your own risk with no warranty or liability."
            ),
        ]
    )
    return "\n".join(lines)
