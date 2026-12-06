import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, Float, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class Receipt(Base):
    """Extracted receipt record matched against bank/card ledger transactions."""

    __tablename__ = "receipts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    vendor: Mapped[str] = mapped_column(String(160), index=True)
    receipt_date: Mapped[str] = mapped_column(String(16), index=True)
    subtotal: Mapped[float] = mapped_column(Float, default=0.0)
    tax_amount: Mapped[float] = mapped_column(Float, default=0.0)
    total_amount: Mapped[float] = mapped_column(Float)
    raw_ocr_text: Mapped[str] = mapped_column(Text, default="")
    matched_transaction_id: Mapped[str | None] = mapped_column(
        String(36), nullable=True, index=True
    )
    match_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    match_method: Mapped[str] = mapped_column(String(32), default="unmatched")
    status: Mapped[str] = mapped_column(String(24), default="unmatched", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
