import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class WorkpaperPack(Base):
    """Period-end trial balance tie-out and CPA-signoff workpaper package."""

    __tablename__ = "workpaper_packs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    period: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(24), default="draft", index=True)
    total_revenue: Mapped[float] = mapped_column(Float, default=0.0)
    total_expenses: Mapped[float] = mapped_column(Float, default=0.0)
    net_income: Mapped[float] = mapped_column(Float, default=0.0)
    deductible_expenses: Mapped[float] = mapped_column(Float, default=0.0)
    trial_balance_debits: Mapped[float] = mapped_column(Float, default=0.0)
    trial_balance_credits: Mapped[float] = mapped_column(Float, default=0.0)
    trial_balance_balanced: Mapped[bool] = mapped_column(Boolean, default=True)
    open_high_exceptions: Mapped[int] = mapped_column(Integer, default=0)
    signed_off_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    signoff_notes: Mapped[str] = mapped_column(Text, default="")
    signed_off_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pack_hash: Mapped[str] = mapped_column(String(64))
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
