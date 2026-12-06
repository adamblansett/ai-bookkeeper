import uuid
from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class ChartOfAccount(Base):
    """Canonical Chart of Accounts entry with tax deductibility percentage."""

    __tablename__ = "chart_of_accounts"

    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    account_type: Mapped[str] = mapped_column(String(32), index=True)
    deductibility_pct: Mapped[float] = mapped_column(Float, default=100.0)
    tax_line: Mapped[str] = mapped_column(String(80), default="Schedule C - Other")


class VendorRule(Base):
    """Deterministic vendor-to-COA rule used before LLM classification."""

    __tablename__ = "vendor_rules"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    vendor_pattern: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    coa_code: Mapped[str] = mapped_column(String(16), ForeignKey("chart_of_accounts.code"))
    confidence: Mapped[float] = mapped_column(Float, default=0.96)
    is_1099_eligible: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class LedgerTransaction(Base):
    """Bank or credit-card ledger line subject to COA classification and matching."""

    __tablename__ = "ledger_transactions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tx_date: Mapped[str] = mapped_column(String(16), index=True)
    period: Mapped[str] = mapped_column(String(16), index=True)
    vendor: Mapped[str] = mapped_column(String(160), index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    amount: Mapped[float] = mapped_column(Float)
    tx_type: Mapped[str] = mapped_column(String(16), default="expense")
    coa_code: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    classification_source: Mapped[str] = mapped_column(String(32), default="unclassified")
    classification_rationale: Mapped[str] = mapped_column(Text, default="")
    is_split: Mapped[bool] = mapped_column(Boolean, default=False)
    is_1099_contractor: Mapped[bool] = mapped_column(Boolean, default=False)
    contractor_tin_on_file: Mapped[bool] = mapped_column(Boolean, default=False)
    is_personal: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    receipt_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class TransactionSplit(Base):
    """Line-item COA allocation for split ledger transactions."""

    __tablename__ = "transaction_splits"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    transaction_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ledger_transactions.id", ondelete="CASCADE"), index=True
    )
    coa_code: Mapped[str] = mapped_column(String(16), ForeignKey("chart_of_accounts.code"))
    amount: Mapped[float] = mapped_column(Float)
    memo: Mapped[str] = mapped_column(String(200), default="")
