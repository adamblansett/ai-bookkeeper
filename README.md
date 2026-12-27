# AI Bookkeeper & Tax Prep Assistant

> Open-source, self-hosted AI bookkeeping and tax preparation platform for transaction categorization, receipt matching, deductible expense flagging, and CPA-ready period-end workpapers.

**Roadmap Stage:** Phase 3 — Engineering, Security, Customer & Operational Specialists · **Status:** v1.2.0 Released

## Implemented Core Capabilities

- **Transaction Categorization & Bank Feeds (`/api/v1/categorization/*`):** Chart-of-accounts rule engine plus local-first LLM classification with confidence thresholds, CSV/OFX/QBO/Plaid bank-feed import with deduplication, and validated multi-line split allocations.
- **Receipt OCR & Bank Matching (`/api/v1/receipts/*`):** Receipt image/OCR extraction (`POST /api/v1/receipts/ocr`) and deterministic/fuzzy matching to bank and card ledger lines with IRS threshold missing-receipt reminders (`>= $75`).
- **Deductible & Tax Flagging (`/api/v1/tax/*`):** Business deduction calculation, cumulative contractor `1099-NEC` (`>= $600`) W-9 tracking, and duplicate/commingling exception flagging.
- **Period-End & Tax Workpapers (`/api/v1/workpapers/*` & `/api/v1/audit/*`):** Double-entry trial balance tie-outs, Markdown/JSON export packs, and immutable SHA-256 hash-chained audit logs behind `409`-guarded CPA human sign-off.
- **Scheduled Celery Beat Workers (`/api/v1/workers/*`):** Periodic background sweeps for stale bank-feed reconciliation, unmatched receipt OCR/matching, `$600` 1099-NEC compliance, and SHA-256 audit-chain integrity verification, with RBAC-protected manual triggers (`POST /api/v1/workers/tasks/{task_key}/run`) and offline `task_always_eager` / inline test mode.
- **Prometheus Observability (`GET /metrics`):** Rate-limit-exempt Prometheus `0.0.4` exposition endpoint surfacing HTTP request counts/latency, reconciliation & 1099 gauges, CPA HITL approval counters, worker execution metrics, and a live SHA-256 audit-chain health gauge.

## Architecture & Engineering Standards

- **Backend (`backend/`):** Python 3.12+, FastAPI, Pydantic v2, Celery + Redis Beat workers, Prometheus client telemetry, RBAC role guards, typed settings with production fail-fast validation, pure ASGI security-header & rate-limit middleware, and versioned `/api/v1/health` probes.
- **Frontend (`frontend/`):** React 18, TypeScript, Vite, Tailwind CSS, Vitest + Testing Library unit tests, and Chromium Playwright E2E tests served behind unprivileged Nginx in production.
- **Privacy & AI Guardrails:** Offline deterministic `mock` mode for CI/dev, local-first open-weights Ollama support, and cloud PII-redaction switches enabled by default.
- **Containers & CI (`.github/workflows/ci.yml`):** Multi-stage Dockerfiles, PostgreSQL (`pgvector`) + Redis + `celery-worker` + `celery-beat` Compose topology, Ruff + Mypy + Pytest checks, TypeScript + Vitest + Vite build, Playwright Chromium E2E (`frontend-e2e-playwright`), `npm audit`, and Trivy filesystem scanning.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the domain module plan.

## Quickstart

### Backend (Local Dev & Tests)

```bash
cd backend
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
uvicorn app.main:app --reload --port 8000
```

Verify lint, types, and tests:

```bash
ruff check app tests
mypy app
pytest -v
```

### Frontend (Local Dev & Tests)

```bash
cd frontend
npm ci
npm run dev
```

Verify typecheck, unit tests, production bundle, and Playwright E2E tests:

```bash
npx tsc --noEmit
npm run test
npm run build
npm run test:e2e
```

### Docker Compose

```bash
docker compose up --build
```

- Frontend UI: `http://localhost:3000`
- Backend API & OpenAPI Docs: `http://localhost:8000/docs`
- Prometheus Metrics: `http://localhost:8000/metrics`

---

## License

Licensed under the [MIT License](LICENSE).
