from fastapi import APIRouter, Depends, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.database import get_app_settings, get_db
from app.receipts.models import Receipt
from app.receipts.schemas import (
    MissingReceiptReminder,
    ReceiptCreate,
    ReceiptMatchRequest,
    ReceiptMatchResult,
    ReceiptOcrRequest,
    ReceiptOcrResponse,
    ReceiptOut,
)
from app.receipts.service import (
    create_receipt,
    ingest_receipt_ocr,
    list_missing_receipts,
    match_receipts_to_ledger,
)

router = APIRouter(prefix="/receipts", tags=["receipts"])


@router.get("", response_model=list[ReceiptOut])
async def list_receipts(db: AsyncSession = Depends(get_db)) -> list[ReceiptOut]:
    """List ingested receipts."""
    rows = (await db.execute(select(Receipt).order_by(Receipt.receipt_date.desc()))).scalars().all()
    return [ReceiptOut.model_validate(row) for row in rows]


@router.post("", response_model=ReceiptOut, status_code=status.HTTP_201_CREATED)
async def upload_receipt(
    payload: ReceiptCreate, db: AsyncSession = Depends(get_db)
) -> ReceiptOut:
    """Ingest a receipt from structured metadata or OCR text."""
    rec = await create_receipt(db, payload)
    return ReceiptOut.model_validate(rec)


@router.post("/match", response_model=ReceiptMatchResult)
async def match_receipts(
    payload: ReceiptMatchRequest, db: AsyncSession = Depends(get_db)
) -> ReceiptMatchResult:
    """Run deterministic + fuzzy matching across unmatched receipts and ledger transactions."""
    matched, unmatched, receipts = await match_receipts_to_ledger(
        db,
        amount_tolerance=payload.amount_tolerance,
        date_window_days=payload.date_window_days,
    )
    return ReceiptMatchResult(
        matched_count=matched,
        unmatched_count=unmatched,
        receipts=[ReceiptOut.model_validate(r) for r in receipts],
    )


@router.get("/missing", response_model=list[MissingReceiptReminder])
async def missing_receipts(
    request: Request, db: AsyncSession = Depends(get_db)
) -> list[MissingReceiptReminder]:
    """Surface business expenses above the configured IRS receipt threshold without receipts."""
    settings: Settings = get_app_settings(request)
    return await list_missing_receipts(db, threshold=settings.irs_receipt_threshold)


@router.post("/ocr", response_model=ReceiptOcrResponse, status_code=status.HTTP_201_CREATED)
async def ocr_receipt(
    payload: ReceiptOcrRequest, db: AsyncSession = Depends(get_db)
) -> ReceiptOcrResponse:
    """Extract receipt fields from OCR text/base64 image payload and optionally match to ledger."""
    return await ingest_receipt_ocr(db, payload)
