from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class WorkpaperGenerateRequest(BaseModel):
    period: str = Field(min_length=7, max_length=16, examples=["2026-11"])


class WorkpaperSignoffRequest(BaseModel):
    reviewer: str = Field(min_length=2, max_length=120)
    notes: str = Field(default="", max_length=500)
    acknowledge_exceptions: bool = False


class WorkpaperOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    period: str
    status: str
    total_revenue: float
    total_expenses: float
    net_income: float
    deductible_expenses: float
    trial_balance_debits: float
    trial_balance_credits: float
    trial_balance_balanced: bool
    open_high_exceptions: int
    signed_off_by: str | None
    signoff_notes: str
    signed_off_at: datetime | None
    pack_hash: str
    summary_json: dict[str, Any]
    created_at: datetime


class WorkpaperExportOut(BaseModel):
    workpaper: WorkpaperOut
    markdown_report: str
