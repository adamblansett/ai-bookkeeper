import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, Request, Response
from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.categorization.models import LedgerTransaction
from app.core.audit import verify_audit_chain
from app.core.config import Settings
from app.core.database import get_app_settings, get_db
from app.receipts.models import Receipt
from app.receipts.service import list_missing_receipts
from app.tax_rules.service import compute_1099_summary, detect_tax_exceptions

PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"

RATE_LIMIT_EXEMPT_PATHS: frozenset[str] = frozenset(
    {
        "/metrics",
        "/api/v1/health",
        "/api/v1/health/live",
        "/api/v1/health/ready",
    }
)


class BookkeeperMetrics:
    """Isolated Prometheus metrics registry for AI Bookkeeper telemetry."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry()

        self.http_requests_total = Counter(
            "ai_bookkeeper_http_requests_total",
            "Total HTTP requests served by the AI Bookkeeper API.",
            labelnames=("method", "path", "status_code"),
            registry=self.registry,
        )
        self.http_request_duration_seconds = Histogram(
            "ai_bookkeeper_http_request_duration_seconds",
            "HTTP request latency in seconds.",
            labelnames=("method", "path"),
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
            registry=self.registry,
        )

        self.reconciliation_pending_transactions = Gauge(
            "ai_bookkeeper_reconciliation_pending_transactions",
            "Current count of pending ledger transactions awaiting categorization.",
            registry=self.registry,
        )
        self.reconciliation_unmatched_receipts = Gauge(
            "ai_bookkeeper_reconciliation_unmatched_receipts",
            "Current count of unmatched receipts awaiting ledger reconciliation.",
            registry=self.registry,
        )
        self.reconciliation_missing_receipts = Gauge(
            "ai_bookkeeper_reconciliation_missing_receipts",
            "Current count of business expenses at or above the IRS threshold missing receipts.",
            registry=self.registry,
        )

        self.compliance_1099_contractors = Gauge(
            "ai_bookkeeper_compliance_1099_contractors",
            "Contractor counts grouped by IRS Form 1099-NEC filing status.",
            labelnames=("filing_status",),
            registry=self.registry,
        )
        self.compliance_1099_threshold_contractors = Gauge(
            "ai_bookkeeper_compliance_1099_threshold_contractors",
            "Count of contractors meeting or exceeding the IRS $600 1099-NEC threshold.",
            registry=self.registry,
        )
        self.compliance_open_exceptions = Gauge(
            "ai_bookkeeper_compliance_open_exceptions",
            "Open bookkeeping and tax compliance exceptions grouped by severity.",
            labelnames=("severity",),
            registry=self.registry,
        )

        self.workpaper_hitl_approvals_total = Counter(
            "ai_bookkeeper_workpaper_hitl_approvals_total",
            "Total HITL CPA workpaper sign-off outcomes (approved vs blocked_409).",
            labelnames=("outcome",),
            registry=self.registry,
        )
        self.worker_task_runs_total = Counter(
            "ai_bookkeeper_worker_task_runs_total",
            "Total scheduled or manual background worker executions.",
            labelnames=("task_key", "status"),
            registry=self.registry,
        )
        self.worker_task_duration_seconds = Histogram(
            "ai_bookkeeper_worker_task_duration_seconds",
            "Duration of background worker sweep executions in seconds.",
            labelnames=("task_key",),
            buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 60.0),
            registry=self.registry,
        )

        self.audit_chain_healthy = Gauge(
            "ai_bookkeeper_audit_chain_healthy",
            "Live SHA-256 hash-chain audit integrity health (1 = valid, 0 = broken/tampered).",
            registry=self.registry,
        )
        self.audit_chain_entries_total = Gauge(
            "ai_bookkeeper_audit_chain_entries_total",
            "Total immutable entries currently persisted in the SHA-256 audit chain.",
            registry=self.registry,
        )

        # Pre-initialize common counter label series so scrapes always expose schemas cleanly.
        self.workpaper_hitl_approvals_total.labels(outcome="approved")
        self.workpaper_hitl_approvals_total.labels(outcome="blocked_409")
        for filing_status in ("ready_for_1099", "missing_w9_tin", "below_threshold"):
            self.compliance_1099_contractors.labels(filing_status=filing_status).set(0.0)
        for severity in ("high", "medium"):
            self.compliance_open_exceptions.labels(severity=severity).set(0.0)
        self.audit_chain_healthy.set(1.0)

    def record_http_request(
        self,
        *,
        method: str,
        path: str,
        status_code: int,
        duration_seconds: float,
    ) -> None:
        """Record an HTTP request count and duration sample."""
        self.http_requests_total.labels(
            method=method.upper(),
            path=path,
            status_code=str(status_code),
        ).inc()
        self.http_request_duration_seconds.labels(
            method=method.upper(),
            path=path,
        ).observe(max(duration_seconds, 0.0))

    def record_hitl_approval(self, outcome: str) -> None:
        """Increment the CPA workpaper HITL sign-off outcome counter."""
        self.workpaper_hitl_approvals_total.labels(outcome=outcome).inc()

    def record_worker_run(
        self,
        *,
        task_key: str,
        status: str,
        duration_seconds: float,
    ) -> None:
        """Record a background worker run count and latency observation."""
        self.worker_task_runs_total.labels(task_key=task_key, status=status).inc()
        self.worker_task_duration_seconds.labels(task_key=task_key).observe(
            max(duration_seconds, 0.0)
        )

    async def refresh_live_gauges(self, db: AsyncSession, settings: Settings) -> None:
        """Refresh reconciliation, 1099-NEC, exception, and live SHA-256 audit-chain gauges."""
        pending_count = (
            await db.execute(
                select(func.count())
                .select_from(LedgerTransaction)
                .where(LedgerTransaction.status == "pending")
            )
        ).scalar_one()
        unmatched_count = (
            await db.execute(
                select(func.count())
                .select_from(Receipt)
                .where(Receipt.status == "unmatched")
            )
        ).scalar_one()
        missing_receipts = await list_missing_receipts(
            db, threshold=settings.irs_receipt_threshold
        )

        self.reconciliation_pending_transactions.set(float(pending_count))
        self.reconciliation_unmatched_receipts.set(float(unmatched_count))
        self.reconciliation_missing_receipts.set(float(len(missing_receipts)))

        contractors = await compute_1099_summary(db, threshold=settings.form_1099_threshold)
        status_counts: dict[str, int] = {
            "ready_for_1099": 0,
            "missing_w9_tin": 0,
            "below_threshold": 0,
        }
        for contractor in contractors:
            status_counts[contractor.filing_status] = (
                status_counts.get(contractor.filing_status, 0) + 1
            )
        for filing_status, count in status_counts.items():
            self.compliance_1099_contractors.labels(filing_status=filing_status).set(float(count))
        self.compliance_1099_threshold_contractors.set(
            float(sum(1 for c in contractors if c.requires_1099_nec))
        )

        exceptions = await detect_tax_exceptions(
            db,
            receipt_threshold=settings.irs_receipt_threshold,
            form_1099_threshold=settings.form_1099_threshold,
        )
        severity_counts: dict[str, int] = {"high": 0, "medium": 0}
        for exc in exceptions:
            severity_counts[exc.severity] = severity_counts.get(exc.severity, 0) + 1
        for severity, count in severity_counts.items():
            self.compliance_open_exceptions.labels(severity=severity).set(float(count))

        audit_status = await verify_audit_chain(db)
        self.audit_chain_healthy.set(1.0 if audit_status["valid"] else 0.0)
        self.audit_chain_entries_total.set(float(audit_status["total_entries"]))

    def render_prometheus(self) -> bytes:
        """Render all registered metrics in Prometheus 0.0.4 text exposition format."""
        return generate_latest(self.registry)


def get_app_metrics(request: Request) -> BookkeeperMetrics:
    """Retrieve the BookkeeperMetrics instance attached to FastAPI state."""
    metrics: BookkeeperMetrics = request.app.state.metrics
    return metrics


class MetricsMiddleware:
    """Pure ASGI middleware collecting HTTP request counts and latency histograms."""

    def __init__(self, app: ASGIApp, metrics: BookkeeperMetrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method", "GET")).upper()
        raw_path = str(scope.get("path", "/"))
        start = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed = time.perf_counter() - start
            route = scope.get("route")
            route_path = getattr(route, "path", None)
            label_path = str(route_path) if route_path else raw_path
            if label_path != "/metrics":
                self.metrics.record_http_request(
                    method=method,
                    path=label_path,
                    status_code=status_code,
                    duration_seconds=elapsed,
                )


class RateLimitMiddleware:
    """Pure ASGI sliding-window rate limiter exempting /metrics and health probes."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.settings = settings
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self.settings.rate_limit_enabled:
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path", "/"))
        if path in RATE_LIMIT_EXEMPT_PATHS:
            await self.app(scope, receive, send)
            return

        client = scope.get("client")
        client_id = client[0] if client and len(client) > 0 else "unknown"
        now = time.monotonic()
        window_start = now - 60.0

        bucket = self._hits[client_id]
        while bucket and bucket[0] < window_start:
            bucket.popleft()

        limit = max(self.settings.rate_limit_requests_per_minute, 1)
        if len(bucket) >= limit:
            retry_after = max(int(60.0 - (now - bucket[0])), 1)
            body = b'{"detail":"Rate limit exceeded. Retry later."}'
            await send(
                {
                    "type": "http.response.start",
                    "status": 429,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"retry-after", str(retry_after).encode("latin-1")),
                        (b"content-length", str(len(body)).encode("latin-1")),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        bucket.append(now)
        await self.app(scope, receive, send)


metrics_router = APIRouter(tags=["observability"])


@metrics_router.get("/metrics", include_in_schema=True)
async def prometheus_metrics(
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> Response:
    """Expose live Prometheus 0.0.4 metrics (rate-limit exempt)."""
    metrics = get_app_metrics(request)
    await metrics.refresh_live_gauges(db, settings)
    return Response(
        content=metrics.render_prometheus(),
        media_type=PROMETHEUS_CONTENT_TYPE,
    )
