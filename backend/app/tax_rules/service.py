from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.categorization.models import ChartOfAccount, LedgerTransaction, TransactionSplit
from app.tax_rules.schemas import (
    Contractor1099Summary,
    DeductibilityItem,
    DeductibilityReport,
    TaxExceptionItem,
)


async def evaluate_deductibility(
    db: AsyncSession, period: str | None = None
) -> DeductibilityReport:
    """Calculate tax deductibility across expense transactions and split allocations."""
    coa_map = {
        row.code: row
        for row in (await db.execute(select(ChartOfAccount))).scalars().all()
    }
    stmt = select(LedgerTransaction).where(LedgerTransaction.tx_type == "expense")
    if period:
        stmt = stmt.where(LedgerTransaction.period == period)
    txs = list((await db.execute(stmt.order_by(LedgerTransaction.tx_date.desc()))).scalars().all())

    split_rows = list((await db.execute(select(TransactionSplit))).scalars().all())
    splits_by_tx: dict[str, list[TransactionSplit]] = defaultdict(list)
    for sp in split_rows:
        splits_by_tx[sp.transaction_id].append(sp)

    items: list[DeductibilityItem] = []
    total_gross = 0.0
    total_deductible = 0.0

    for tx in txs:
        total_gross += tx.amount
        if tx.is_split and splits_by_tx.get(tx.id):
            deductible_sum = 0.0
            for sp in splits_by_tx[tx.id]:
                coa = coa_map.get(sp.coa_code)
                pct = coa.deductibility_pct if coa else 0.0
                deductible_sum += sp.amount * (pct / 100.0)
            eff_pct = round((deductible_sum / tx.amount) * 100.0, 1) if tx.amount else 0.0
            deductible_amt = round(deductible_sum, 2)
            coa_name = "Split Allocation"
            tax_line = "Multiple Schedule C Lines"
        else:
            coa = coa_map.get(tx.coa_code or "")
            eff_pct = 0.0 if tx.is_personal else (coa.deductibility_pct if coa else 0.0)
            deductible_amt = round(tx.amount * (eff_pct / 100.0), 2)
            coa_name = coa.name if coa else "Unclassified"
            tax_line = coa.tax_line if coa else "Unmapped"

        total_deductible += deductible_amt
        items.append(
            DeductibilityItem(
                transaction_id=tx.id,
                tx_date=tx.tx_date,
                period=tx.period,
                vendor=tx.vendor,
                coa_code=tx.coa_code,
                coa_name=coa_name,
                tax_line=tax_line,
                gross_amount=round(tx.amount, 2),
                deductibility_pct=eff_pct,
                deductible_amount=deductible_amt,
            )
        )

    return DeductibilityReport(
        total_gross_expenses=round(total_gross, 2),
        total_deductible_expenses=round(total_deductible, 2),
        non_deductible_amount=round(max(total_gross - total_deductible, 0.0), 2),
        items=items,
    )


async def compute_1099_summary(
    db: AsyncSession, threshold: float = 600.0
) -> list[Contractor1099Summary]:
    """Aggregate contractor payments and identify 1099-NEC filing obligations."""
    txs = (
        (
            await db.execute(
                select(LedgerTransaction).where(
                    LedgerTransaction.tx_type == "expense",
                    LedgerTransaction.is_1099_contractor.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    totals: dict[str, float] = defaultdict(float)
    tins: dict[str, bool] = {}
    for tx in txs:
        totals[tx.vendor] += tx.amount
        tins[tx.vendor] = tins.get(tx.vendor, True) and tx.contractor_tin_on_file

    summaries: list[Contractor1099Summary] = []
    for vendor, total in sorted(totals.items(), key=lambda kv: kv[1], reverse=True):
        requires = total >= threshold
        tin_ok = tins.get(vendor, False)
        if not requires:
            filing_status = "below_threshold"
        elif tin_ok:
            filing_status = "ready_for_1099"
        else:
            filing_status = "missing_w9_tin"
        summaries.append(
            Contractor1099Summary(
                vendor=vendor,
                total_paid=round(total, 2),
                threshold=threshold,
                requires_1099_nec=requires,
                tin_on_file=tin_ok,
                filing_status=filing_status,
            )
        )
    return summaries


async def detect_tax_exceptions(
    db: AsyncSession,
    period: str | None = None,
    receipt_threshold: float = 75.0,
    form_1099_threshold: float = 600.0,
) -> list[TaxExceptionItem]:
    """Flag bookkeeping anomalies: duplicates, commingling, missing W-9s, and missing receipts."""
    stmt = select(LedgerTransaction)
    if period:
        stmt = stmt.where(LedgerTransaction.period == period)
    txs = list((await db.execute(stmt.order_by(LedgerTransaction.tx_date.desc()))).scalars().all())

    exceptions: list[TaxExceptionItem] = []
    seen_charges: dict[tuple[str, str, float], str] = {}

    for tx in txs:
        charge_key = (tx.tx_date, tx.vendor.lower(), round(tx.amount, 2))
        if charge_key in seen_charges:
            exceptions.append(
                TaxExceptionItem(
                    exception_id=f"dup-{tx.id[:8]}",
                    category="duplicate_charge",
                    severity="high",
                    period=tx.period,
                    transaction_id=tx.id,
                    vendor=tx.vendor,
                    amount=tx.amount,
                    message=(
                        f"Potential duplicate charge on {tx.tx_date} matching transaction "
                        f"{seen_charges[charge_key][:8]}."
                    ),
                )
            )
        else:
            seen_charges[charge_key] = tx.id

        if tx.is_personal or tx.coa_code == "3100":
            exceptions.append(
                TaxExceptionItem(
                    exception_id=f"pers-{tx.id[:8]}",
                    category="personal_commingling",
                    severity="high",
                    period=tx.period,
                    transaction_id=tx.id,
                    vendor=tx.vendor,
                    amount=tx.amount,
                    message=(
                        "Personal expense commingled in business ledger "
                        "(reclassify to Owner Draw)."
                    ),
                )
            )

        if tx.coa_code is None or tx.status == "pending":
            exceptions.append(
                TaxExceptionItem(
                    exception_id=f"uncls-{tx.id[:8]}",
                    category="unclassified_transaction",
                    severity="high",
                    period=tx.period,
                    transaction_id=tx.id,
                    vendor=tx.vendor,
                    amount=tx.amount,
                    message="Transaction requires Chart of Accounts classification before close.",
                )
            )

        if (
            tx.tx_type == "expense"
            and not tx.is_personal
            and tx.receipt_id is None
            and tx.amount >= receipt_threshold
        ):
            exceptions.append(
                TaxExceptionItem(
                    exception_id=f"rcpt-{tx.id[:8]}",
                    category="missing_receipt",
                    severity="medium",
                    period=tx.period,
                    transaction_id=tx.id,
                    vendor=tx.vendor,
                    amount=tx.amount,
                    message=f"Expense >= ${receipt_threshold:.2f} is missing supporting receipt.",
                )
            )
        elif (
            tx.tx_type == "expense"
            and tx.receipt_id is None
            and tx.amount >= 100.0
            and tx.amount == float(int(tx.amount))
        ):
            exceptions.append(
                TaxExceptionItem(
                    exception_id=f"rnd-{tx.id[:8]}",
                    category="round_dollar_unreceipted",
                    severity="medium",
                    period=tx.period,
                    transaction_id=tx.id,
                    vendor=tx.vendor,
                    amount=tx.amount,
                    message="Round-dollar expense without receipt documentation.",
                )
            )

    contractor_summaries = await compute_1099_summary(db, threshold=form_1099_threshold)
    for item in contractor_summaries:
        if item.filing_status == "missing_w9_tin":
            matching_tx = next((t for t in txs if t.vendor == item.vendor), None)
            if matching_tx is not None:
                exceptions.append(
                    TaxExceptionItem(
                        exception_id=f"w9-{matching_tx.id[:8]}",
                        category="missing_w9_tin",
                        severity="high",
                        period=matching_tx.period,
                        transaction_id=matching_tx.id,
                        vendor=item.vendor,
                        amount=item.total_paid,
                        message=(
                            f"1099 contractor total ${item.total_paid:.2f} exceeds "
                            f"${form_1099_threshold:.2f} with no W-9/TIN on file."
                        ),
                    )
                )

    return exceptions
