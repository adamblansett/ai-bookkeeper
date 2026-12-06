from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ChartOfAccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    name: str
    account_type: str
    deductibility_pct: float
    tax_line: str


class VendorRuleCreate(BaseModel):
    vendor_pattern: str = Field(min_length=2, max_length=120)
    coa_code: str = Field(min_length=2, max_length=16)
    confidence: float = Field(default=0.96, ge=0.0, le=1.0)
    is_1099_eligible: bool = False


class VendorRuleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    vendor_pattern: str
    coa_code: str
    confidence: float
    is_1099_eligible: bool
    created_at: datetime


class TransactionCreate(BaseModel):
    tx_date: str = Field(min_length=8, max_length=16)
    vendor: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=500)
    amount: float = Field(gt=0.0)
    tx_type: Literal["expense", "income"] = "expense"
    coa_code: str | None = None
    is_1099_contractor: bool = False
    contractor_tin_on_file: bool = False
    is_personal: bool = False


class CsvIngestRequest(BaseModel):
    csv_text: str = Field(min_length=10)


class CsvIngestResponse(BaseModel):
    ingested_count: int
    transaction_ids: list[str]


class SplitLineIn(BaseModel):
    coa_code: str = Field(min_length=2, max_length=16)
    amount: float = Field(gt=0.0)
    memo: str = Field(default="", max_length=200)


class SplitRequest(BaseModel):
    lines: list[SplitLineIn] = Field(min_length=2)


class SplitLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    transaction_id: str
    coa_code: str
    amount: float
    memo: str


class ClassifyRequest(BaseModel):
    transaction_ids: list[str] | None = None
    confidence_threshold: float = Field(default=0.75, ge=0.0, le=1.0)


class TransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    tx_date: str
    period: str
    vendor: str
    description: str
    amount: float
    tx_type: str
    coa_code: str | None
    confidence: float
    classification_source: str
    classification_rationale: str
    is_split: bool
    is_1099_contractor: bool
    contractor_tin_on_file: bool
    is_personal: bool
    status: str
    receipt_id: str | None
    created_at: datetime
    splits: list[SplitLineOut] = Field(default_factory=list)


class ClassifyResponse(BaseModel):
    processed_count: int
    categorized_count: int
    flagged_count: int
    transactions: list[TransactionOut]


class PlaidTransactionIn(BaseModel):
    transaction_id: str | None = None
    date: str | None = None
    authorized_date: str | None = None
    amount: float
    name: str = ""
    merchant_name: str | None = None
    personal_finance_category: dict[str, object] | None = None


class BankFeedImportRequest(BaseModel):
    provider: Literal["ofx", "qbo", "plaid"]
    raw_ofx: str | None = Field(default=None, max_length=250_000)
    plaid_transactions: list[PlaidTransactionIn] | None = None
    auto_classify: bool = True
    confidence_threshold: float = Field(default=0.75, ge=0.0, le=1.0)


class BankFeedImportResponse(BaseModel):
    provider: Literal["ofx", "qbo", "plaid"]
    ingested_count: int
    deduplicated_count: int
    categorized_count: int
    flagged_count: int
    transaction_ids: list[str]
    transactions: list[TransactionOut]
