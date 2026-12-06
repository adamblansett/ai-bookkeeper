from pydantic import BaseModel


class DeductibilityItem(BaseModel):
    transaction_id: str
    tx_date: str
    period: str
    vendor: str
    coa_code: str | None
    coa_name: str
    tax_line: str
    gross_amount: float
    deductibility_pct: float
    deductible_amount: float


class DeductibilityReport(BaseModel):
    total_gross_expenses: float
    total_deductible_expenses: float
    non_deductible_amount: float
    items: list[DeductibilityItem]


class Contractor1099Summary(BaseModel):
    vendor: str
    total_paid: float
    threshold: float
    requires_1099_nec: bool
    tin_on_file: bool
    filing_status: str


class TaxExceptionItem(BaseModel):
    exception_id: str
    category: str
    severity: str
    period: str
    transaction_id: str
    vendor: str
    amount: float
    message: str
