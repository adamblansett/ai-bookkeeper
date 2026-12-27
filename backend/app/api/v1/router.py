from fastapi import APIRouter

from app.api.v1.audit import router as audit_router
from app.api.v1.dashboard import router as dashboard_router
from app.api.v1.health import router as health_router
from app.categorization.router import router as categorization_router
from app.receipts.router import router as receipts_router
from app.tax_rules.router import router as tax_router
from app.workers.router import router as workers_router
from app.workpapers.router import router as workpapers_router

api_v1_router = APIRouter()
api_v1_router.include_router(health_router)
api_v1_router.include_router(dashboard_router)
api_v1_router.include_router(categorization_router)
api_v1_router.include_router(receipts_router)
api_v1_router.include_router(tax_router)
api_v1_router.include_router(workpapers_router)
api_v1_router.include_router(audit_router)
api_v1_router.include_router(workers_router)
