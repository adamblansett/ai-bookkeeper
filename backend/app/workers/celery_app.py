from dataclasses import dataclass
from typing import Any

from celery import Celery
from celery.schedules import crontab

from app.core.config import Settings, get_settings


@dataclass(frozen=True, slots=True)
class ScheduledTaskSpec:
    """Metadata describing a periodic Celery Beat maintenance task."""

    task_key: str
    task_name: str
    cron: str
    schedule: Any
    description: str
    enabled: bool = True


SCHEDULE_CATALOG: tuple[ScheduledTaskSpec, ...] = (
    ScheduledTaskSpec(
        task_key="bank_feed_reconciliation_sweep",
        task_name="app.workers.tasks.bank_feed_reconciliation_sweep",
        cron="0 */4 * * *",
        schedule=crontab(minute=0, hour="*/4"),
        description=(
            "Sweep stale/pending OFX, QBO, and Plaid bank-feed transactions, "
            "auto-classify pending lines, and flag stale unreconciled entries."
        ),
    ),
    ScheduledTaskSpec(
        task_key="unmatched_receipts_check",
        task_name="app.workers.tasks.unmatched_receipts_check",
        cron="30 */2 * * *",
        schedule=crontab(minute=30, hour="*/2"),
        description=(
            "Re-check unmatched receipt OCR payloads, auto-match receipts to ledger lines, "
            "check linked categorization status, and report IRS >= $75 missing receipts."
        ),
    ),
    ScheduledTaskSpec(
        task_key="compliance_1099_sweep",
        task_name="app.workers.tasks.compliance_1099_sweep",
        cron="0 6 * * *",
        schedule=crontab(minute=0, hour=6),
        description=(
            "Audit cumulative contractor disbursements against the IRS $600 Form 1099-NEC "
            "threshold and flag vendors missing W-9/TIN documentation."
        ),
    ),
    ScheduledTaskSpec(
        task_key="audit_chain_integrity_sweep",
        task_name="app.workers.tasks.audit_chain_integrity_sweep",
        cron="*/30 * * * *",
        schedule=crontab(minute="*/30"),
        description=(
            "Verify end-to-end SHA-256 hash-chain integrity across all persisted audit trail "
            "records and raise alerts on tampering."
        ),
    ),
)

SCHEDULE_BY_KEY: dict[str, ScheduledTaskSpec] = {
    spec.task_key: spec for spec in SCHEDULE_CATALOG
}


def build_beat_schedule() -> dict[str, dict[str, Any]]:
    """Construct the Celery Beat schedule dictionary from the task catalog."""
    return {
        spec.task_key: {
            "task": spec.task_name,
            "schedule": spec.schedule,
            "options": {"queue": "bookkeeper"},
        }
        for spec in SCHEDULE_CATALOG
        if spec.enabled
    }


def configure_celery_app(app_instance: Celery, settings: Settings) -> Celery:
    """Apply runtime Settings to a Celery instance, supporting offline eager execution."""
    eager = settings.celery_task_always_eager or settings.task_execution_mode == "inline"
    broker_url = "memory://" if eager else settings.celery_broker_url
    result_backend = "cache+memory://" if eager else settings.celery_result_backend

    app_instance.conf.update(
        broker_url=broker_url,
        result_backend=result_backend,
        timezone="UTC",
        enable_utc=True,
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        task_acks_late=True,
        worker_prefetch_multiplier=1,
        task_always_eager=eager,
        task_eager_propagates=True,
        task_default_queue="bookkeeper",
        beat_schedule=build_beat_schedule(),
    )
    return app_instance


def create_celery_app(settings_override: Settings | None = None) -> Celery:
    """Instantiate and configure the Celery application for workers and Beat."""
    cfg = settings_override or get_settings()
    instance = Celery("ai_bookkeeper", include=["app.workers.tasks"])
    return configure_celery_app(instance, cfg)


celery_app = create_celery_app()
