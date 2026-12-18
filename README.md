# NexusIQ — Multi-Agent Agentic RAG for Customer Support & Product Intelligence

> **Objective:** Unify retail investor support (Workflow 2) and weekly Google Play Store product intelligence (Workflow 1) over a shared canonical knowledge layer (Workflow 3), enforced by deterministic zero-PII guardrails, official-source allowlisting, and single-action human approval gates for Google Docs & Gmail MCP.

### Live Deployment & Evaluation Deliverables
- **Deployed Web UI (Railway Next.js):** https://nexusiq-frontend-production.up.railway.app
- **Deployed Backend API (Railway FastAPI + Supabase pgvector):** https://nexusiq-backend-production-e915994d.up.railway.app/api/health
- **Evaluations Report (Golden Dataset, Adversarial Tests & Scores):** [EVALS_REPORT.md](EVALS_REPORT.md)
- **Official Source Manifest (32 URLs):** [Verified Official Source Manifest](#verified-official-source-manifest-32-official-urls)

---

## Architecture Overview

- **Workflow 1 (`backend/app/workflows/weekly_pulse.py`):** Ingests PII-scrubbed Groww Play Store reviews, clusters into `<=5` themes (top 3 surfaced), generates a `<=250`-word Weekly Product Pulse with 3 verbatim quotes and 3 action ideas, drafts a `<=6`-bullet Canonical Explainer (`2` official links), and stages 2 independent `pending` MCP actions (`google_doc_append`, `gmail_draft`).
- **Workflow 2 (`backend/app/workflows/support_loop.py`):** 3-agent LangGraph pipeline (`Orchestrator` → `Agentic RAG` → `Compliance & Review`) producing `<=3`-sentence drafts with 1 official citation, `last_updated` footer, `routing_note`, and `reviewer_flags` in `pending_review` (never auto-sent).
- **Workflow 3 (`signal_detector.py` & `explainer_promoter.py`):**
  - *Direction A:* `>=5` similar factual queries within a rolling 7-day window automatically surface in the next Weekly Product Pulse with linked `question_ids[]`.
  - *Direction B:* Human-approved Canonical Explainers enter the `approved_canonical_explainer_chunks` (`Namespace 2`) vector store and are reused first by Agentic RAG.
- **Unified 5-Panel Web UI (`frontend/`):** Investor Question Queue, Weekly Product Pulse Dashboard, Sources & Knowledge Panel, Human Approval Gate, and Canonical Explainer Repository.

---

## Verified Official Source Manifest (**32 Official URLs**)

All corpus ingestion and citation validators enforce strict domain/URL membership against [config/allowlist.yaml](config/allowlist.yaml). Third-party blogs and financial aggregators are strictly excluded.

| # | Publisher | Category / Scheme | Official Verified URL |
|---|---|---|---|
| 1 | HDFC AMC | HDFC Flexi Cap Fund (Direct Plan) | `https://www.hdfcfund.com/explore/mutual-funds/hdfc-flexi-cap-fund/direct` |
| 2 | HDFC AMC | HDFC Mid-Cap Opportunities Fund (Direct Plan) | `https://www.hdfcfund.com/explore/mutual-funds/hdfc-mid-cap-fund/direct` |
| 3 | HDFC AMC | HDFC Small Cap Fund (Direct Plan) | `https://www.hdfcfund.com/explore/mutual-funds/hdfc-small-cap-fund/direct` |
| 4 | HDFC AMC | HDFC Nifty 50 Index Fund (Direct Plan) | `https://www.hdfcfund.com/explore/mutual-funds/hdfc-nifty-50-index-fund/direct` |
| 5 | HDFC AMC | HDFC NIFTY Next 50 Index Fund (Direct Plan) | `https://www.hdfcfund.com/explore/mutual-funds/hdfc-nifty-next-50-index-fund/direct` |
| 6 | HDFC AMC | HDFC Flexi Cap Fund (Regular Plan) | `https://www.hdfcfund.com/explore/mutual-funds/hdfc-flexi-cap-fund/regular` |
| 7 | HDFC AMC | HDFC Mid-Cap Opportunities Fund (Regular Plan) | `https://www.hdfcfund.com/explore/mutual-funds/hdfc-mid-cap-fund/regular` |
| 8 | HDFC AMC | HDFC Small Cap Fund (Regular Plan) | `https://www.hdfcfund.com/explore/mutual-funds/hdfc-small-cap-fund/regular` |
| 9 | HDFC AMC | HDFC Nifty 50 Index Fund (Regular Plan) | `https://www.hdfcfund.com/explore/mutual-funds/hdfc-nifty-50-index-fund/regular` |
| 10 | HDFC AMC | HDFC NIFTY Next 50 Index Fund (Regular Plan) | `https://www.hdfcfund.com/explore/mutual-funds/hdfc-nifty-next-50-index-fund/regular` |
| 11 | HDFC AMC | Scheme Information Documents (SID) Portal | `https://www.hdfcfund.com/mutual-funds/fund-documents/sid` |
| 12 | HDFC AMC | Key Information Memorandums (KIM) Portal | `https://www.hdfcfund.com/mutual-funds/fund-documents/kim` |
| 13 | HDFC AMC | Monthly Fund Factsheets Portal | `https://www.hdfcfund.com/mutual-funds/factsheets` |
| 14 | HDFC AMC | KYC Process Changes & FAQs | `https://www.hdfcfund.com/services/faqs/faqs-kyc-process-changes-effective-april-01-2024` |
| 15 | AMFI | Official Daily NAV Feed (`NAVAll.txt`) | `https://www.amfiindia.com/spages/NAVAll.txt` |
| 16 | AMFI | Official NAV Download Portal | `https://www.amfiindia.com/net-asset-value/nav-download` |
| 17 | AMFI | Mutual Fund Knowledge Portal | `https://www.amfiindia.com/mutual-fund` |
| 18 | AMFI | Indian Mutual Fund Industry Guide | `https://www.amfiindia.com/articles/indian-mutual` |
| 19 | SEBI | Mutual Funds Circulars Listing | `https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=1&ssid=7&smid=0` |
| 20 | SEBI | Master Circular for Mutual Funds | `https://www.sebi.gov.in/legal/master-circulars/jun-2024/master-circular-for-mutual-funds_84441.html` |
| 21 | SEBI | SEBI Investor Education Portal | `https://investor.sebi.gov.in/` |
| 22 | Groww | Mutual Funds Help Center | `https://groww.in/help/mutual-funds` |
| 23 | Groww | Mutual Fund KYC Help | `https://groww.in/help/mutual-funds/mf-kyc` |
| 24 | Groww | Mutual Fund SIP Help | `https://groww.in/help/mutual-funds/mf-sip` |
| 25 | Groww | Mutual Fund Orders Help | `https://groww.in/help/mutual-funds/mf-orders` |
| 26 | Groww | Mutual Fund Redemption & Exit Load Help | `https://groww.in/help/mutual-funds/mf-redemption` |
| 27 | Groww | Mutual Fund Charges & Zero-Commission Help | `https://groww.in/help/mutual-funds/mf-charges` |
| 28 | Groww | HDFC Flexi Cap Fund Direct Growth | `https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth` |
| 29 | Groww | HDFC Mid-Cap Opportunities Fund Direct Growth | `https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth` |
| 30 | Groww | HDFC Small Cap Fund Direct Growth | `https://groww.in/mutual-funds/hdfc-small-cap-fund-direct-growth` |
| 31 | Groww | HDFC Nifty 50 Index Fund Direct Growth | `https://groww.in/mutual-funds/hdfc-nifty-50-index-fund-direct-growth` |
| 32 | Groww | HDFC NIFTY Next 50 Index Fund Direct Growth | `https://groww.in/mutual-funds/hdfc-nifty-next-50-index-fund-direct-growth` |

---

## Quick Start (Local Development — No Docker)

```bash
# 1. Configure environment
cp .env.example .env

# 2. Apply database migrations & start FastAPI backend
.venv/bin/alembic -c backend/alembic.ini upgrade head
.venv/bin/uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000

# 3. Start Next.js 5-view UI
cd frontend && npm install && npm run dev
```

## Quality & Section 8 Evaluation Gate

```bash
# Unit & integration tests (Phases 0–8)
.venv/bin/pytest -c backend/pyproject.toml tests/unit -v

# Section 8 E2E evaluation suite (Feasibility, State Isolation, Grounding & PII)
.venv/bin/pytest -c backend/pyproject.toml evals/ -v --junitxml=evals/report.xml

# Post-deployment smoke + remote Section 8 verification
PYTHONPATH=backend:. .venv/bin/python infra/scripts/post_deploy_smoke.py --base-url "https://<deployed-host>" --run-evals
```

See [infra/DEPLOYMENT.md](infra/DEPLOYMENT.md) for managed cloud deployment instructions (Supabase + Render / Railway / Vercel).
