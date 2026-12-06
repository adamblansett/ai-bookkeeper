from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ReceiptCreate(BaseModel):
    vendor: str | None = Field(default=None, max_length=160)
    receipt_date: str | None = Field(default=None, max_length=16)
    total_amount: float | None = Field(default=None, gt=0.0)
    tax_amount: float = Field(default=0.0, ge=0.0)
    raw_ocr_text: str = Field(default="", max_length=4000)


class ReceiptOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    vendor: str
    receipt_date: str
    subtotal: float
    tax_amount: float
    total_amount: float
    raw_ocr_text: str
    matched_transaction_id: str | None
    match_confidence: float
    match_method: str
    status: str
    created_at: datetime


class ReceiptMatchRequest(BaseModel):
    amount_tolerance: float = Field(default=2.0, ge=0.0)
    date_window_days: int = Field(default=5, ge=0, le=30)


class ReceiptMatchResult(BaseModel):
    matched_count: int
    unmatched_count: int
    receipts: list[ReceiptOut]


class MissingReceiptReminder(BaseModel):
    transaction_id: str
    tx_date: str
    vendor: str
    amount: float
    period: str
    threshold: float
    reason: str


class ReceiptOcrRequest(BaseModel):
    raw_text: str | None = Field(default=None, max_length=20_000)
    image_base64: str | None = Field(default=None, max_length=5_000_000)
    vendor_hint: str | None = Field(default=None, max_length=160)
    auto_match: bool = True
    amount_tolerance: float = Field(default=2.0, ge=0.0)
    date_window_days: int = Field(default=5, ge=0, le=30)


class ReceiptOcrResponse(BaseModel):
    ocr_engine: str
    currency: str
    receipt: ReceiptOut
    matched_to_ledger: bool
