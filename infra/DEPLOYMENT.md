# NexusIQ — Managed Cloud Deployment & Operations Runbook

> **No-Docker Policy:** All components run natively on managed PaaS/cloud services (**Supabase PostgreSQL + `pgvector`**, **Render / Railway** for FastAPI & Cron Scheduler, and **Vercel / Render** for Next.js).

## 1. Supabase PostgreSQL + `pgvector` & Automated Backups
1. Provision a managed Supabase project with `sslmode=require` in `DATABASE_URL`.
2. Run [init.sql](file:///Users/mna/Downloads/NexusIQ/infra/postgres/init.sql) once in the Supabase SQL Editor to enable `vector` and `pgcrypto`.
3. Enable **Supabase Daily Automated Backups** (and Point-in-Time Recovery on Pro plans). Optional scheduled logical backup command:
   ```bash
   pg_dump "$DATABASE_URL" --format=custom --no-owner --file="nexusiq_$(date +%F).dump"
   ```
4. Apply relational + `pgvector` schema migrations:
   ```bash
   .venv/bin/alembic -c backend/alembic.ini upgrade head
   ```

## 2. Environment Secrets & TLS
Configure secrets in your hosting provider's secret manager (never commit `.env`):
- `DATABASE_URL` (Supabase pooler/direct Postgres URI with `?sslmode=require`)
- `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`
- `LLM_PROVIDER`, `LLM_MODEL`, and the matching provider key (`GROQ_API_KEY` by default, or `ANTHROPIC_API_KEY` / `OPENAI_API_KEY`)
- `GOOGLE_DOCS_MCP_URL`, `GMAIL_MCP_URL`, `GOOGLE_DOC_TARGET_ID`, `GMAIL_DRAFT_RECIPIENT`
- `CORS_ORIGINS` (exact HTTPS origin of deployed Next.js frontend)
- `NEXT_PUBLIC_API_BASE_URL` (exact HTTPS origin of deployed FastAPI backend)

TLS termination and HTTPS redirects are enforced at the managed ingress layer (Render / Railway / Vercel).

## 3. Managed Services Topology
- **Backend API (`nexusiq-backend`):** `uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port $PORT` ([render.yaml](file:///Users/mna/Downloads/NexusIQ/infra/render/render.yaml), [Procfile](file:///Users/mna/Downloads/NexusIQ/infra/railway/Procfile))
- **Weekly Cron & Source Refresh (`nexusiq-weekly-scheduler`):** `PYTHONPATH=backend:. python -m app.scheduler.jobs --mode all`
- **Frontend (`nexusiq-frontend`):** Next.js production server (`npm ci && npm run build && npm run start`) ([vercel.json](file:///Users/mna/Downloads/NexusIQ/infra/vercel/vercel.json))

## 4. Read-Only Health & Freshness Monitoring
- `GET /api/health`: Readiness, guardrail budget limits, allowlist summary, and integration flags.
- `GET /api/health/freshness`: Read-only DB check, `source_registry` freshness counts (`ok`, `refresh_failed`, `stale_over_7d`), pending human review/MCP queue depths, and active RAG explainer count.

## 5. Post-Deployment Smoke & Section 8 Gate Verification
Run the smoke script and re-verify the full Section 8 suite against the deployed URL:
```bash
PYTHONPATH=backend:. .venv/bin/python infra/scripts/post_deploy_smoke.py \
  --base-url "https://<deployed-backend-host>" \
  --run-evals
```
