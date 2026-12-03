# AI Bookkeeper & Tax Prep Assistant

> Open-source, self-hosted AI bookkeeping and tax preparation platform for transaction categorization, receipt matching, deductible expense flagging, and CPA-ready period-end workpapers.

**Roadmap Stage:** Phase 3 — Engineering, Security, Customer & Operational Specialists · **Status:** Initialized Starter Scaffold

## Planned Core Capabilities

- **Transaction Categorization:** Chart-of-accounts rule engine plus local LLM classification with confidence thresholds and split support.
- **Receipt & Bank Matching:** OCR receipt extraction matched deterministically to bank and card ledger lines with missing-receipt reminders.
- **Deductible & Tax Flagging:** Business deduction classification, 1099 vendor threshold tracking, and exception flagging.
- **Period-End & Tax Workpapers:** Trial balance tie-outs, reconciliations, and immutable SHA-256 audit packs behind human sign-off.

## Architecture & Engineering Standards

- **Backend (`backend/`):** Python 3.12+, FastAPI, Pydantic v2, typed settings with production fail-fast validation, pure ASGI security-header middleware, and versioned `/api/v1/health` probes.
- **Frontend (`frontend/`):** React 18, TypeScript, Vite, Tailwind CSS, and Vitest + Testing Library unit tests served behind unprivileged Nginx in production.
- **Privacy & AI Guardrails:** Offline deterministic `mock` mode for CI/dev, local-first open-weights Ollama support, and cloud PII-redaction switches enabled by default.
- **Containers & CI (`.github/workflows/ci.yml`):** Multi-stage Dockerfiles, PostgreSQL (`pgvector`) + Redis Compose topology, Ruff + Mypy + Pytest checks, TypeScript + Vitest + Vite build, `npm audit`, and Trivy filesystem scanning.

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

Verify typecheck, unit tests, and production bundle:

```bash
npx tsc --noEmit
npm run test
npm run build
```

### Docker Compose

```bash
docker compose up --build
```

- Frontend UI: `http://localhost:3000`
- Backend API & OpenAPI Docs: `http://localhost:8000/docs`

---

## License

Licensed under the [MIT License](LICENSE).
