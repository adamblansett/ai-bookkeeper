from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.database import get_app_settings, get_db
from app.tax_rules.schemas import Contractor1099Summary, DeductibilityReport, TaxExceptionItem
from app.tax_rules.service import (
    compute_1099_summary,
    detect_tax_exceptions,
    evaluate_deductibility,
)

router = APIRouter(prefix="/tax", tags=["tax_rules"])


@router.get("/deductibility", response_model=DeductibilityReport)
async def get_deductibility(
    period: str | None = None, db: AsyncSession = Depends(get_db)
) -> DeductibilityReport:
    """Evaluate business deductibility across categorized expenses and split allocations."""
    return await evaluate_deductibility(db, period=period)


@router.get("/1099-summary", response_model=list[Contractor1099Summary])
async def get_1099_summary(
    request: Request, db: AsyncSession = Depends(get_db)
) -> list[Contractor1099Summary]:
    """Track cumulative 1099 contractor spend against the IRS reporting threshold."""
    settings: Settings = get_app_settings(request)
    return await compute_1099_summary(db, threshold=settings.form_1099_threshold)


@router.get("/exceptions", response_model=list[TaxExceptionItem])
async def get_exceptions(
    request: Request,
    period: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> list[TaxExceptionItem]:
    """List tax and bookkeeping exceptions requiring review before period close."""
    settings: Settings = get_app_settings(request)
    return await detect_tax_exceptions(
        db,
        period=period,
        receipt_threshold=settings.irs_receipt_threshold,
        form_1099_threshold=settings.form_1099_threshold,
    )
