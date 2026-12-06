import csv
import io

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.categorization.bank_feeds import parse_ofx_qbo_feed, parse_plaid_sync_payload
from app.categorization.models import (
    ChartOfAccount,
    LedgerTransaction,
    TransactionSplit,
    VendorRule,
)
from app.categorization.schemas import (
    BankFeedImportRequest,
    BankFeedImportResponse,
    SplitLineIn,
    TransactionCreate,
    TransactionOut,
)
from app.core.audit import record_audit_event
from app.core.llm import LLMRequest, LLMRouter


def derive_period(tx_date: str) -> str:
    """Derive YYYY-MM accounting period from an ISO date string."""
    cleaned = tx_date.strip()
    if len(cleaned) >= 7 and cleaned[4] == "-":
        return cleaned[:7]
    return "2026-11"


async def hydrate_transactions(
    db: AsyncSession, rows: list[LedgerTransaction]
) -> list[TransactionOut]:
    """Attach split lines to serialized ledger transactions."""
    if not rows:
        return []
    tx_ids = [row.id for row in rows]
    split_rows = (
        (
            await db.execute(
                select(TransactionSplit).where(TransactionSplit.transaction_id.in_(tx_ids))
            )
        )
        .scalars()
        .all()
    )
    splits_by_tx: dict[str, list[TransactionSplit]] = {}
    for sp in split_rows:
        splits_by_tx.setdefault(sp.transaction_id, []).append(sp)

    output: list[TransactionOut] = []
    for row in rows:
        item = TransactionOut.model_validate(row)
        item.splits = [
            SplitLineOutModel.model_validate(sp) for sp in splits_by_tx.get(row.id, [])
        ]
        output.append(item)
    return output


from app.categorization.schemas import SplitLineOut as SplitLineOutModel  # noqa: E402


async def create_transaction(
    db: AsyncSession, payload: TransactionCreate, actor: str = "bookkeeper"
) -> TransactionOut:
    """Insert a new ledger transaction and record an audit event."""
    if payload.coa_code:
        coa = await db.get(ChartOfAccount, payload.coa_code)
        if coa is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Unknown COA code '{payload.coa_code}'.",
            )

    tx = LedgerTransaction(
        tx_date=payload.tx_date,
        period=derive_period(payload.tx_date),
        vendor=payload.vendor.strip(),
        description=payload.description.strip(),
        amount=round(payload.amount, 2),
        tx_type=payload.tx_type,
        coa_code=payload.coa_code,
        confidence=1.0 if payload.coa_code else 0.0,
        classification_source="manual" if payload.coa_code else "unclassified",
        classification_rationale="Entered with explicit COA code." if payload.coa_code else "",
        is_1099_contractor=payload.is_1099_contractor,
        contractor_tin_on_file=payload.contractor_tin_on_file,
        is_personal=payload.is_personal,
        status="categorized" if payload.coa_code else "pending",
    )
    db.add(tx)
    await db.flush()
    await record_audit_event(
        db,
        actor=actor,
        action="transaction_created",
        entity_type="ledger_transaction",
        entity_id=tx.id,
        summary=f"Created {tx.tx_type} transaction for {tx.vendor} (${tx.amount:.2f}).",
        metadata={"vendor": tx.vendor, "amount": tx.amount, "period": tx.period},
    )
    await db.commit()
    await db.refresh(tx)
    return (await hydrate_transactions(db, [tx]))[0]


async def ingest_csv_transactions(
    db: AsyncSession, csv_text: str, actor: str = "bookkeeper"
) -> list[str]:
    """Parse CSV ledger rows (tx_date,vendor,description,amount,tx_type) into transactions."""
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    created_ids: list[str] = []
    for raw in reader:
        vendor = (raw.get("vendor") or "").strip()
        tx_date = (raw.get("tx_date") or "").strip()
        amount_str = (raw.get("amount") or "").strip()
        if not vendor or not tx_date or not amount_str:
            continue
        try:
            amount_val = abs(float(amount_str))
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid CSV amount '{amount_str}' for vendor '{vendor}'.",
            ) from exc
        if amount_val <= 0:
            continue
        tx_type_raw = (raw.get("tx_type") or "expense").strip().lower()
        tx_type = "income" if tx_type_raw == "income" else "expense"
        tx = LedgerTransaction(
            tx_date=tx_date,
            period=derive_period(tx_date),
            vendor=vendor,
            description=(raw.get("description") or "").strip(),
            amount=round(amount_val, 2),
            tx_type=tx_type,
            is_1099_contractor=(raw.get("is_1099_contractor") or "").strip().lower() == "true",
            contractor_tin_on_file=(raw.get("contractor_tin_on_file") or "").strip().lower()
            == "true",
            status="pending",
        )
        db.add(tx)
        await db.flush()
        created_ids.append(tx.id)

    if not created_ids:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="No valid transaction rows found in CSV payload.",
        )

    await record_audit_event(
        db,
        actor=actor,
        action="csv_ingested",
        entity_type="ledger_batch",
        entity_id=created_ids[0],
        summary=f"Ingested {len(created_ids)} transactions from CSV ledger feed.",
        metadata={"count": len(created_ids)},
    )
    await db.commit()
    return created_ids


async def classify_transactions(
    db: AsyncSession,
    llm_router: LLMRouter,
    transaction_ids: list[str] | None,
    confidence_threshold: float,
    actor: str = "ai-categorizer",
) -> tuple[int, int, list[TransactionOut]]:
    """Classify pending/unclassified transactions using vendor rules first, then LLM fallback."""
    stmt = select(LedgerTransaction)
    if transaction_ids:
        stmt = stmt.where(LedgerTransaction.id.in_(transaction_ids))
    else:
        stmt = stmt.where(LedgerTransaction.status == "pending")

    targets = list((await db.execute(stmt)).scalars().all())
    rules = list((await db.execute(select(VendorRule))).scalars().all())
    coa_codes = {
        row.code for row in (await db.execute(select(ChartOfAccount))).scalars().all()
    }

    categorized = 0
    flagged = 0
    for tx in targets:
        if tx.is_split:
            continue

        matched_rule = next(
            (r for r in rules if r.vendor_pattern.lower() in tx.vendor.lower()),
            None,
        )
        if matched_rule is not None:
            tx.coa_code = matched_rule.coa_code
            tx.confidence = matched_rule.confidence
            tx.classification_source = "vendor_rule"
            tx.classification_rationale = (
                f"Matched deterministic vendor rule '{matched_rule.vendor_pattern}'."
            )
            if matched_rule.is_1099_eligible:
                tx.is_1099_contractor = True
        else:
            llm_resp = await llm_router.generate(
                LLMRequest(
                    task="categorize_transaction",
                    system_prompt=(
                        "Classify this ledger transaction into a Chart of Accounts code."
                    ),
                    user_prompt=f"{tx.vendor}: {tx.description} (${tx.amount:.2f})",
                    context={"description": f"{tx.vendor} {tx.description}"},
                )
            )
            parts = llm_resp.content.split("|", 1)
            candidate_code = parts[0].strip()
            rationale = parts[1].strip() if len(parts) > 1 else "LLM classification."
            if candidate_code not in coa_codes:
                candidate_code = "4000" if tx.tx_type == "income" else "6900"
            tx.coa_code = candidate_code
            tx.confidence = 0.84 if candidate_code != "6900" else 0.62
            tx.classification_source = f"llm:{llm_resp.provider}"
            tx.classification_rationale = rationale

        if tx.is_personal:
            tx.coa_code = "3100"
            tx.status = "flagged"
            flagged += 1
        elif tx.confidence < confidence_threshold:
            tx.status = "flagged"
            flagged += 1
        else:
            tx.status = "categorized"
            categorized += 1

        await record_audit_event(
            db,
            actor=actor,
            action="transaction_classified",
            entity_type="ledger_transaction",
            entity_id=tx.id,
            summary=(
                f"Classified {tx.vendor} (${tx.amount:.2f}) -> COA {tx.coa_code} "
                f"[{tx.classification_source}, conf={tx.confidence:.2f}]."
            ),
            metadata={"coa_code": tx.coa_code, "confidence": tx.confidence, "status": tx.status},
        )

    await db.commit()
    hydrated = await hydrate_transactions(db, targets)
    return categorized, flagged, hydrated


async def split_transaction(
    db: AsyncSession,
    transaction_id: str,
    lines: list[SplitLineIn],
    actor: str = "bookkeeper",
) -> TransactionOut:
    """Split a ledger transaction across multiple COA codes while enforcing exact sum tie-out."""
    tx = await db.get(LedgerTransaction, transaction_id)
    if tx is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Transaction '{transaction_id}' not found.",
        )

    total_split = round(sum(line.amount for line in lines), 2)
    if abs(total_split - round(tx.amount, 2)) > 0.01:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Split line amounts ({total_split:.2f}) must equal transaction total "
                f"({tx.amount:.2f})."
            ),
        )

    for line in lines:
        coa = await db.get(ChartOfAccount, line.coa_code)
        if coa is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Unknown COA code '{line.coa_code}'.",
            )

    existing_splits = (
        (
            await db.execute(
                select(TransactionSplit).where(TransactionSplit.transaction_id == tx.id)
            )
        )
        .scalars()
        .all()
    )
    for old in existing_splits:
        await db.delete(old)

    for line in lines:
        db.add(
            TransactionSplit(
                transaction_id=tx.id,
                coa_code=line.coa_code,
                amount=round(line.amount, 2),
                memo=line.memo.strip(),
            )
        )

    tx.is_split = True
    tx.coa_code = lines[0].coa_code
    tx.confidence = 1.0
    tx.classification_source = "split"
    tx.classification_rationale = f"Split across {len(lines)} COA allocations."
    tx.status = "categorized"

    await record_audit_event(
        db,
        actor=actor,
        action="transaction_split",
        entity_type="ledger_transaction",
        entity_id=tx.id,
        summary=f"Split {tx.vendor} (${tx.amount:.2f}) across {len(lines)} COA lines.",
        metadata={"lines": [{"coa_code": ln.coa_code, "amount": ln.amount} for ln in lines]},
    )
    await db.commit()
    await db.refresh(tx)
    return (await hydrate_transactions(db, [tx]))[0]


async def import_bank_feed(
    db: AsyncSession,
    payload: BankFeedImportRequest,
    llm_router: LLMRouter,
    actor: str = "bank-feed-sync",
) -> BankFeedImportResponse:
    """Import OFX, QBO, or Plaid transactions with deduplication and optional auto-classify."""
    if payload.provider in {"ofx", "qbo"}:
        if not payload.raw_ofx or not payload.raw_ofx.strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"raw_ofx payload is required for provider '{payload.provider}'.",
            )
        parsed = parse_ofx_qbo_feed(payload.raw_ofx)
    else:
        if not payload.plaid_transactions:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="plaid_transactions list is required for provider 'plaid'.",
            )
        parsed = parse_plaid_sync_payload(
            [item.model_dump() for item in payload.plaid_transactions]
        )

    if not parsed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"No valid transactions found in {payload.provider.upper()} feed.",
        )

    existing_rows = list((await db.execute(select(LedgerTransaction))).scalars().all())
    existing_keys = {
        (r.tx_date, r.vendor.lower(), round(r.amount, 2), r.tx_type) for r in existing_rows
    }
    existing_descriptions = [r.description for r in existing_rows]

    created_ids: list[str] = []
    deduped = 0
    for item in parsed:
        ext_id = item.get("external_id")
        if ext_id and any(str(ext_id) in d for d in existing_descriptions):
            deduped += 1
            continue
        sig = (
            item["tx_date"],
            str(item["vendor"]).lower(),
            round(float(item["amount"]), 2),
            str(item["tx_type"]),
        )
        if sig in existing_keys:
            deduped += 1
            continue

        tx = LedgerTransaction(
            tx_date=str(item["tx_date"]),
            period=derive_period(str(item["tx_date"])),
            vendor=str(item["vendor"]),
            description=str(item["description"]),
            amount=round(float(item["amount"]), 2),
            tx_type=str(item["tx_type"]),
            status="pending",
        )
        db.add(tx)
        await db.flush()
        created_ids.append(tx.id)
        existing_keys.add(sig)
        existing_descriptions.append(tx.description)

    if created_ids:
        await record_audit_event(
            db,
            actor=actor,
            action="bank_feed_imported",
            entity_type="ledger_batch",
            entity_id=created_ids[0],
            summary=(
                f"Imported {len(created_ids)} {payload.provider.upper()} bank-feed "
                f"transactions ({deduped} deduplicated)."
            ),
            metadata={
                "provider": payload.provider,
                "ingested_count": len(created_ids),
                "deduplicated_count": deduped,
            },
        )
    await db.commit()

    categorized = 0
    flagged = 0
    hydrated: list[TransactionOut] = []
    if created_ids:
        if payload.auto_classify:
            categorized, flagged, hydrated = await classify_transactions(
                db,
                llm_router=llm_router,
                transaction_ids=created_ids,
                confidence_threshold=payload.confidence_threshold,
            )
        else:
            rows = list(
                (
                    await db.execute(
                        select(LedgerTransaction).where(LedgerTransaction.id.in_(created_ids))
                    )
                )
                .scalars()
                .all()
            )
            hydrated = await hydrate_transactions(db, rows)

    return BankFeedImportResponse(
        provider=payload.provider,
        ingested_count=len(created_ids),
        deduplicated_count=deduped,
        categorized_count=categorized,
        flagged_count=flagged,
        transaction_ids=created_ids,
        transactions=hydrated,
    )
