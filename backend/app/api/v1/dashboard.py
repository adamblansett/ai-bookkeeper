from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.categorization.models import LedgerTransaction
from app.core.config import Settings
from app.core.database import get_app_settings, get_db
from app.receipts.models import Receipt
from app.tax_rules.service import (
    compute_1099_summary,
    detect_tax_exceptions,
    evaluate_deductibility,
)
from app.workpapers.models import WorkpaperPack

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


class DashboardSummary(BaseModel):
    total_transactions: int
    pending_transactions: int
    unmatched_receipts: int
    total_revenue: float
    total_expenses: float
    deductible_expenses: float
    contractors_requiring_1099: int
    open_exceptions: int
    signed_off_workpapers: int


@router.get("/summary", response_model=DashboardSummary)
async def get_dashboard_summary(
    request: Request, db: AsyncSession = Depends(get_db)
) -> DashboardSummary:
    """Return high-level KPI metrics for the AI Bookkeeper workbench."""
    settings: Settings = get_app_settings(request)
    txs = list((await db.execute(select(LedgerTransaction))).scalars().all())
    unmatched = (
        await db.execute(
            select(func.count()).select_from(Receipt).where(Receipt.status == "unmatched")
        )
    ).scalar_one()
    signed_off = (
        await db.execute(
            select(func.count())
            .select_from(WorkpaperPack)
            .where(WorkpaperPack.status == "signed_off")
        )
    ).scalar_one()

    total_rev = round(sum(t.amount for t in txs if t.tx_type == "income"), 2)
    total_exp = round(sum(t.amount for t in txs if t.tx_type == "expense"), 2)
    pending = sum(1 for t in txs if t.status == "pending")

    deduct = await evaluate_deductibility(db)
    contractors = await compute_1099_summary(db, threshold=settings.form_1099_threshold)
    exceptions = await detect_tax_exceptions(
        db,
        receipt_threshold=settings.irs_receipt_threshold,
        form_1099_threshold=settings.form_1099_threshold,
    )

    return DashboardSummary(
        total_transactions=len(txs),
        pending_transactions=pending,
        unmatched_receipts=unmatched,
        total_revenue=total_rev,
        total_expenses=total_exp,
        deductible_expenses=deduct.total_deductible_expenses,
        contractors_requiring_1099=sum(1 for c in contractors if c.requires_1099_nec),
        open_exceptions=len(exceptions),
        signed_off_workpapers=signed_off,
    )
