import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.database import get_app_settings, get_db
from app.core.llm import LLMRouter
from app.core.rbac import WORKER_TRIGGER_ROLES, ActorContext, require_roles
from app.core.telemetry import BookkeeperMetrics, get_app_metrics
from app.workers.celery_app import SCHEDULE_BY_KEY, SCHEDULE_CATALOG
from app.workers.tasks import CELERY_TASKS_BY_KEY, execute_worker_task_inline

router = APIRouter(prefix="/workers", tags=["workers"])

require_worker_admin = require_roles(WORKER_TRIGGER_ROLES)


class WorkerScheduleOut(BaseModel):
    task_key: str
    task_name: str
    cron: str
    description: str
    enabled: bool


class WorkerSchedulesResponse(BaseModel):
    execution_mode: str
    task_always_eager: bool
    schedules: list[WorkerScheduleOut]


class WorkerRunRequest(BaseModel):
    force_inline: bool = Field(
        default=False,
        description="Execute inline inside the API session instead of queuing to a remote broker.",
    )


class WorkerRunResponse(BaseModel):
    task_key: str
    task_name: str
    task_id: str
    execution_mode: str
    status: str
    triggered_by: str
    role: str
    result: dict[str, Any] | None = None


@router.get("/schedules", response_model=WorkerSchedulesResponse)
async def list_worker_schedules(
    settings: Settings = Depends(get_app_settings),
) -> WorkerSchedulesResponse:
    """List configured Celery Beat periodic maintenance schedules."""
    return WorkerSchedulesResponse(
        execution_mode=settings.task_execution_mode,
        task_always_eager=settings.celery_task_always_eager,
        schedules=[
            WorkerScheduleOut(
                task_key=spec.task_key,
                task_name=spec.task_name,
                cron=spec.cron,
                description=spec.description,
                enabled=spec.enabled,
            )
            for spec in SCHEDULE_CATALOG
        ],
    )


@router.post("/tasks/{task_key}/run", response_model=WorkerRunResponse)
async def trigger_worker_task(
    task_key: str,
    request: Request,
    payload: WorkerRunRequest | None = None,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
    actor_ctx: ActorContext = Depends(require_worker_admin),
) -> WorkerRunResponse:
    """Trigger a scheduled worker sweep on demand (RBAC: cpa or admin)."""
    spec = SCHEDULE_BY_KEY.get(task_key)
    if spec is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"Unknown worker task '{task_key}'. "
                f"Available tasks: {', '.join(sorted(SCHEDULE_BY_KEY))}."
            ),
        )

    metrics: BookkeeperMetrics = get_app_metrics(request)
    llm_router: LLMRouter = request.app.state.llm_router
    run_inline = (
        (payload is not None and payload.force_inline)
        or settings.task_execution_mode == "inline"
        or settings.celery_task_always_eager
    )

    started = time.perf_counter()
    if run_inline:
        try:
            result = await execute_worker_task_inline(
                task_key,
                db,
                settings,
                llm_router=llm_router,
                actor=actor_ctx.actor,
            )
        except Exception:
            metrics.record_worker_run(
                task_key=task_key,
                status="error",
                duration_seconds=time.perf_counter() - started,
            )
            raise

        outcome_status = "alert" if result.get("status") == "alert" else "success"
        metrics.record_worker_run(
            task_key=task_key,
            status=outcome_status,
            duration_seconds=time.perf_counter() - started,
        )
        return WorkerRunResponse(
            task_key=spec.task_key,
            task_name=spec.task_name,
            task_id=f"inline-{uuid.uuid4()}",
            execution_mode="inline",
            status=str(result.get("status", "completed")),
            triggered_by=actor_ctx.actor,
            role=actor_ctx.role,
            result=result,
        )

    celery_task = CELERY_TASKS_BY_KEY[task_key]
    async_result = celery_task.delay(
        database_url=settings.database_url,
        actor=actor_ctx.actor,
    )
    metrics.record_worker_run(
        task_key=task_key,
        status="queued",
        duration_seconds=time.perf_counter() - started,
    )
    return WorkerRunResponse(
        task_key=spec.task_key,
        task_name=spec.task_name,
        task_id=str(async_result.id),
        execution_mode="celery",
        status="queued",
        triggered_by=actor_ctx.actor,
        role=actor_ctx.role,
        result=None,
    )
