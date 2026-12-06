from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.categorization.models import ChartOfAccount, LedgerTransaction, VendorRule
from app.categorization.schemas import (
    BankFeedImportRequest,
    BankFeedImportResponse,
    ChartOfAccountOut,
    ClassifyRequest,
    ClassifyResponse,
    CsvIngestRequest,
    CsvIngestResponse,
    SplitRequest,
    TransactionCreate,
    TransactionOut,
    VendorRuleCreate,
    VendorRuleOut,
)
from app.categorization.service import (
    classify_transactions,
    create_transaction,
    hydrate_transactions,
    import_bank_feed,
    ingest_csv_transactions,
    split_transaction,
)
from app.core.audit import record_audit_event
from app.core.database import get_db
from app.core.llm import LLMRouter

router = APIRouter(prefix="/categorization", tags=["categorization"])


@router.get("/coa", response_model=list[ChartOfAccountOut])
async def list_coa(db: AsyncSession = Depends(get_db)) -> list[ChartOfAccountOut]:
    """List the configured Chart of Accounts."""
    rows = (await db.execute(select(ChartOfAccount).order_by(ChartOfAccount.code.asc()))).scalars()
    return [ChartOfAccountOut.model_validate(row) for row in rows.all()]


@router.get("/rules", response_model=list[VendorRuleOut])
async def list_rules(db: AsyncSession = Depends(get_db)) -> list[VendorRuleOut]:
    """List deterministic vendor-to-COA categorization rules."""
    rows = (
        await db.execute(select(VendorRule).order_by(VendorRule.vendor_pattern.asc()))
    ).scalars()
    return [VendorRuleOut.model_validate(row) for row in rows.all()]


@router.post("/rules", response_model=VendorRuleOut, status_code=status.HTTP_201_CREATED)
async def create_rule(
    payload: VendorRuleCreate, db: AsyncSession = Depends(get_db)
) -> VendorRuleOut:
    """Register a deterministic vendor categorization rule."""
    coa = await db.get(ChartOfAccount, payload.coa_code)
    if coa is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown COA code '{payload.coa_code}'.",
        )
    existing = (
        await db.execute(
            select(VendorRule).where(VendorRule.vendor_pattern == payload.vendor_pattern.strip())
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Vendor rule for '{payload.vendor_pattern}' already exists.",
        )
    rule = VendorRule(
        vendor_pattern=payload.vendor_pattern.strip(),
        coa_code=payload.coa_code,
        confidence=payload.confidence,
        is_1099_eligible=payload.is_1099_eligible,
    )
    db.add(rule)
    await db.flush()
    await record_audit_event(
        db,
        actor="bookkeeper",
        action="vendor_rule_created",
        entity_type="vendor_rule",
        entity_id=rule.id,
        summary=f"Created vendor rule '{rule.vendor_pattern}' -> COA {rule.coa_code}.",
    )
    await db.commit()
    await db.refresh(rule)
    return VendorRuleOut.model_validate(rule)


@router.get("/transactions", response_model=list[TransactionOut])
async def list_transactions(
    period: str | None = None,
    status_filter: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> list[TransactionOut]:
    """List ledger transactions optionally filtered by accounting period or review status."""
    stmt = select(LedgerTransaction).order_by(LedgerTransaction.tx_date.desc())
    if period:
        stmt = stmt.where(LedgerTransaction.period == period)
    if status_filter:
        stmt = stmt.where(LedgerTransaction.status == status_filter)
    rows = list((await db.execute(stmt)).scalars().all())
    return await hydrate_transactions(db, rows)


@router.post("/transactions", response_model=TransactionOut, status_code=status.HTTP_201_CREATED)
async def add_transaction(
    payload: TransactionCreate, db: AsyncSession = Depends(get_db)
) -> TransactionOut:
    """Create a single ledger transaction."""
    return await create_transaction(db, payload)


@router.post("/ingest-csv", response_model=CsvIngestResponse, status_code=status.HTTP_201_CREATED)
async def ingest_csv(
    payload: CsvIngestRequest, db: AsyncSession = Depends(get_db)
) -> CsvIngestResponse:
    """Bulk-ingest transactions from a CSV ledger export."""
    ids = await ingest_csv_transactions(db, payload.csv_text)
    return CsvIngestResponse(ingested_count=len(ids), transaction_ids=ids)


@router.post("/classify", response_model=ClassifyResponse)
async def classify(
    payload: ClassifyRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> ClassifyResponse:
    """Classify pending ledger transactions via vendor rules and local-first LLM fallback."""
    llm_router: LLMRouter = request.app.state.llm_router
    categorized, flagged, txs = await classify_transactions(
        db,
        llm_router=llm_router,
        transaction_ids=payload.transaction_ids,
        confidence_threshold=payload.confidence_threshold,
    )
    return ClassifyResponse(
        processed_count=len(txs),
        categorized_count=categorized,
        flagged_count=flagged,
        transactions=txs,
    )


@router.post("/transactions/{transaction_id}/split", response_model=TransactionOut)
async def split_tx(
    transaction_id: str,
    payload: SplitRequest,
    db: AsyncSession = Depends(get_db),
) -> TransactionOut:
    """Split a transaction across multiple Chart of Accounts allocations."""
    return await split_transaction(db, transaction_id, payload.lines)


@router.post(
    "/import-feed",
    response_model=BankFeedImportResponse,
    status_code=status.HTTP_201_CREATED,
)
async def import_feed(
    payload: BankFeedImportRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> BankFeedImportResponse:
    """Import OFX, QBO, or Plaid bank-feed transactions with deduplication & classification."""
    llm_router: LLMRouter = request.app.state.llm_router
    return await import_bank_feed(db, payload, llm_router=llm_router)
