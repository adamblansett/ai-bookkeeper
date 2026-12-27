from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.database import get_app_settings, get_db
from app.core.telemetry import get_app_metrics
from app.workpapers.models import WorkpaperPack
from app.workpapers.schemas import (
    WorkpaperExportOut,
    WorkpaperGenerateRequest,
    WorkpaperOut,
    WorkpaperSignoffRequest,
)
from app.workpapers.service import (
    generate_workpaper,
    render_workpaper_markdown,
    signoff_workpaper,
)

router = APIRouter(prefix="/workpapers", tags=["workpapers"])


@router.get("", response_model=list[WorkpaperOut])
async def list_workpapers(db: AsyncSession = Depends(get_db)) -> list[WorkpaperOut]:
    """List period-end workpaper packs ordered newest first."""
    rows = (
        (await db.execute(select(WorkpaperPack).order_by(WorkpaperPack.period.desc())))
        .scalars()
        .all()
    )
    return [WorkpaperOut.model_validate(row) for row in rows]


@router.post("/generate", response_model=WorkpaperOut, status_code=status.HTTP_201_CREATED)
async def create_or_refresh_workpaper(
    payload: WorkpaperGenerateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> WorkpaperOut:
    """Generate a trial balance tie-out and period-end workpaper package."""
    settings: Settings = get_app_settings(request)
    pack = await generate_workpaper(
        db,
        period=payload.period.strip(),
        receipt_threshold=settings.irs_receipt_threshold,
        form_1099_threshold=settings.form_1099_threshold,
    )
    return WorkpaperOut.model_validate(pack)


@router.post("/{workpaper_id}/signoff", response_model=WorkpaperOut)
async def signoff(
    workpaper_id: str,
    payload: WorkpaperSignoffRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> WorkpaperOut:
    """Execute HITL CPA sign-off to lock a period-end workpaper."""
    settings: Settings = get_app_settings(request)
    metrics = get_app_metrics(request)
    try:
        pack = await signoff_workpaper(
            db,
            workpaper_id=workpaper_id,
            reviewer=payload.reviewer,
            notes=payload.notes,
            receipt_threshold=settings.irs_receipt_threshold,
            form_1099_threshold=settings.form_1099_threshold,
        )
    except HTTPException as exc:
        if exc.status_code == status.HTTP_409_CONFLICT:
            metrics.record_hitl_approval("blocked_409")
        raise
    metrics.record_hitl_approval("approved")
    return WorkpaperOut.model_validate(pack)


@router.get("/{workpaper_id}/export", response_model=WorkpaperExportOut)
async def export_workpaper(
    workpaper_id: str, db: AsyncSession = Depends(get_db)
) -> WorkpaperExportOut:
    """Export CPA-ready structured JSON + Markdown workpaper bundle."""
    pack = await db.get(WorkpaperPack, workpaper_id)
    if pack is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workpaper '{workpaper_id}' not found.",
        )
    return WorkpaperExportOut(
        workpaper=WorkpaperOut.model_validate(pack),
        markdown_report=render_workpaper_markdown(pack),
    )
