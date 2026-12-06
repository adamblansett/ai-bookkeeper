from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import list_audit_logs, verify_audit_chain
from app.core.database import get_db

router = APIRouter(prefix="/audit", tags=["audit"])


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    sequence_num: int
    actor: str
    action: str
    entity_type: str
    entity_id: str
    summary: str
    metadata_json: dict[str, Any]
    prev_hash: str
    entry_hash: str
    created_at: datetime


class AuditVerifyOut(BaseModel):
    valid: bool
    total_entries: int
    latest_hash: str | None
    broken_at_sequence: int | None


@router.get("", response_model=list[AuditLogOut])
async def get_audit_trail(
    limit: int = 100, db: AsyncSession = Depends(get_db)
) -> list[AuditLogOut]:
    """List immutable SHA-256 hash-chained audit events newest first."""
    rows = await list_audit_logs(db, limit=limit)
    return [AuditLogOut.model_validate(row) for row in rows]


@router.get("/verify", response_model=AuditVerifyOut)
async def verify_audit(db: AsyncSession = Depends(get_db)) -> AuditVerifyOut:
    """Verify end-to-end SHA-256 hash chain integrity across all audit events."""
    result = await verify_audit_chain(db)
    return AuditVerifyOut(**result)
