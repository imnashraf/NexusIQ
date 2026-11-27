# NexusIQ — Phase-Wise Implementation Plan

> **Inputs:** [problemStatement.md](file:///Users/mna/Downloads/NexusIQ/problemStatement.md) · [architecture.md](file:///Users/mna/Downloads/NexusIQ/architecture.md) · [research.md](file:///Users/mna/Downloads/NexusIQ/research.md)
> **Build Strategy:** Deliver vertically from **deterministic safety & data foundations** → **Workflow 2 (Support Agents)** → **Workflow 1 (Product Pulse & MCP)** → **Workflow 3 (Bidirectional Loop)** → **Unified 5-View UI** → **Integrated Section 8 Evaluations & Deployment**.

---

## Target Project Structure

```text
NexusIQ/
├── backend/
│   ├── app/
│   │   ├── main.py                  # FastAPI entrypoint & PII-safe middleware
│   │   ├── config.py                # Env settings, allowlists, strict limits
│   │   ├── db/                      # SQLAlchemy models, Alembic migrations, pgvector
│   │   ├── guardrails/              # PII engine, source allowlist, format validators
│   │   ├── agents/                  # Orchestrator, Agentic RAG, Compliance & Review
│   │   ├── workflows/               # WF1 (Pulse/Explainer), WF2 (Support), WF3 (Cross-loop)
│   │   ├── mcp_gateway/             # Single-action approval-gated Google Docs & Gmail MCP
│   │   ├── scheduler/               # Weekly pulse & source freshness cron jobs
│   │   └── api/                     # REST endpoints for all 5 UI views & state snapshots
├── ingestion/
│   ├── playstore_ingestor.py        # google-play-scraper / CSV loader + PII scrubber
│   ├── hdfc_ingestor.py             # 5 HDFC scheme pages + SID/KIM/Factsheet parsers
│   ├── groww_ingestor.py            # Allowlisted Groww help & scheme page fetcher
│   └── amfi_sebi_ingestor.py        # NAVAll.txt parser + AMFI/SEBI circular loader
├── frontend/                        # Next.js / React unified 5-panel application UI
├── evals/
│   ├── test_e2e_feasibility.py      # Section 8.1 limits, traceability & cross-workflow E2E
│   ├── test_state_isolation.py      # Section 8.2 before/after snapshot diffing
│   └── test_grounding_compliance.py # Section 8.3 >=15 claims, refusal & adversarial PII
└── infra/                           # Supabase init SQL and cloud deploy configs
```

---

## Phase 0 — Foundation, Milestone Audit & Environment Setup

**Objective:** Consolidate existing Milestone 1 & 2 assets and stand up the core infrastructure before writing application logic.

### Phase 0 Tasks

1. **Audit & Import Milestone 1 & 2 Artifacts:**
   - Lock the **5 verified HDFC mutual fund scheme URLs** and baseline FAQ corpus from Milestone 1 into `config/allowlist.yaml`.
   - Inventory existing Milestone 2 Play Store CSV schemas, Google Docs target document IDs, and Gmail MCP credentials.
2. **Infrastructure & Environment Provisioning:**
   - Provision **Supabase PostgreSQL + `pgvector`** (managed Postgres via `DATABASE_URL` with `sslmode=require`).
   - Initialize Python backend (`FastAPI`, `LangGraph`, `SQLAlchemy`, `Alembic`, `PyMuPDF`/`Docling`, `google-play-scraper`) and frontend (`Next.js` / `React`) running natively via `.venv` / `npm`.
   - Configure structured JSON logging with a mandatory redaction filter so raw payloads never hit stdout or log files.

### Phase 0 Exit Criteria

- Local FastAPI (`/health`) and Next.js frontend run cleanly via `.venv` and `npm`, and Supabase Postgres (`pgvector`) credentials are configured in `.env`.
- Existing 5 HDFC URLs and MCP server connectivity (Google Docs & Gmail) verified in read/dry-run mode.

---

## Phase 1 — Relational Schema, Source Allowlist & Deterministic Guardrails

**Objective:** Build all non-negotiable rules into code and database constraints before any LLM/agent runs ([architecture.md §2.1 & §3](file:///Users/mna/Downloads/NexusIQ/architecture.md)).

### Phase 1 Tasks

1. **Database Migrations (`backend/app/db/`):**
   - Create Alembic migrations for all 10 tables: `source_registry`, `playstore_reviews`, `review_themes`, `weekly_pulses`, `canonical_explainers`, `investor_questions`, `response_drafts`, `recurring_query_signals`, `approval_actions`, `audit_logs`.
   - Create two isolated `pgvector` + GIN full-text index namespaces: `official_corpus` and `approved_canonical_explainers`.
2. **PII Detection & Redaction Engine (`backend/app/guardrails/pii.py`):**
   - Implement detectors for **PAN**, **Aadhaar** (with checksum/context check), **Bank/Investment account numbers**, **OTPs**, and **Phone numbers**.
   - Add normalization preprocessing (strip dashes/spaces, decode spelled-out digits like `"nine eight seven"`, and run local NER fallback) to catch obfuscated and rephrased PII across both workflows.
   - Wire into FastAPI request middleware and CSV ingestion so PII is refused/redacted **before** DB writes, logs, or agent state.
3. **Allowlist & Deterministic Output Validators (`backend/app/guardrails/validators.py`):**
   - `SourceAllowlistValidator`: Rejects any URL not matching `hdfcfund.com`, `amfiindia.com`, `sebi.gov.in`, or registered `groww.in` paths.
   - `DraftValidator`: Asserts `sentence_count <= 3`, `citation_count == 1`, non-empty `last_updated` and `routing_note`.
   - `PulseValidator`: Asserts `word_count <= 250`, `themes == 3`, `quotes == 3` (with valid `review_id`), `action_ideas == 3`.
   - `ExplainerValidator`: Asserts `bullet_count <= 6`, `official_links == 2`, and zero advice/prediction claims.

### Phase 1 Exit Criteria

- Unit tests confirm 100% rejection/redaction of PAN, Aadhaar, account, OTP, and phone payloads (including spaced/worded variants) with zero presence in logs or DB.
- Validators deterministically block any oversized draft (>3 sentences), oversized pulse (>250 words), oversized explainer (>6 bullets), or non-allowlisted URL.

---

## Phase 2 — Official Knowledge Corpus & Play Store Review Ingestion

**Objective:** Populate the verified RAG corpus and clean Play Store review store using the pipelines researched in [research.md](file:///Users/mna/Downloads/NexusIQ/research.md).

### Phase 2 Tasks

1. **Official Corpus Ingestors (`ingestion/`):**
   - `hdfc_ingestor.py`: Fetch the 5 HDFC scheme pages + statutory SID, KIM, and monthly factsheet PDFs from `hdfcfund.com`; parse tables/sections (`Expense Ratio`, `Exit Load`, `Minimum Investment`, `Redemption`); store URL, `content_hash`, `last_checked_at`, and `extracted_claims` in `source_registry`.
   - `groww_ingestor.py`: Fetch allowlisted `groww.in` help and mutual fund pages (KYC charges, Direct vs. Regular plans, SIP exit load rules).
   - `amfi_sebi_ingestor.py`: Parse `https://www.amfiindia.com/spages/NAVAll.txt` for official scheme codes/ISINs/NAVs and ingest core SEBI/AMFI investor education & compliance circulars (`sebi.gov.in`, `amfiindia.com`).
   - Chunk and index all verified documents into `official_corpus` (`pgvector` + BM25/FTS).
2. **Play Store Review Ingestor (`ingestion/playstore_ingestor.py`):**
   - Support both uploaded CSVs and live pulls via `google-play-scraper` (`com.nextbillion.groww`, `country='in'`, `lang='en'`).
   - Drop `userName`, hash `reviewId`, run `pii.py` on `content`, and persist clean records to `playstore_reviews`.

### Phase 2 Exit Criteria

- `source_registry` contains all 5 HDFC scheme URLs, AMFI, SEBI, and allowlisted Groww sources with non-null `last_checked_at` and extracted claims.
- ≥1,000 PII-scrubbed Groww Play Store reviews loaded into `playstore_reviews` with zero reviewer names or sensitive tokens.

---

## Phase 3 — Workflow 2: Multi-Agent Investor Question & Compliance Loop

**Objective:** Implement the three-agent support drafting pipeline and isolated human review queue ([problemStatement.md §4.2](file:///Users/mna/Downloads/NexusIQ/problemStatement.md#L42-L98)).

### Phase 3 Tasks

1. **Agent 1 — Orchestrator Agent (`agents/orchestrator.py`):**
   - Classify incoming sanitized questions (`expense_ratio`, `exit_load`, `kyc`, `charges`, `scheme_info`, `investment_advice`, `fund_comparison`, `return_prediction`, `out_of_scope`).
   - Route prohibited scope queries (e.g., *"Which fund is better: HDFC Mid-cap or Small-cap?"*) to the polite refusal path with optional official educational lookup.
2. **Agent 2 — Agentic RAG Retrieval Agent (`agents/agentic_rag.py`):**
   - Implement dynamic retrieval planning: decompose multi-part queries, check `approved_canonical_explainers` **first**, then execute hybrid search across `official_corpus` (filtered to relevant HDFC scheme / Groww / AMFI / SEBI docs).
   - Run an evidence-sufficiency check; if partial, re-plan retrieval (max 2 hops). If uncovered, generate a structured fallback listing the **exact documents/URLs searched**.
3. **Agent 3 — Compliance & Review Agent (`agents/compliance.py`):**
   - Verify every factual claim is supported by retrieved chunks and check against SEBI/AMFI rules (no advice, comparisons, predictions, or ungrounded claims).
   - Format output with `DraftValidator` (`<=3 sentences`, `1 citation URL`, `last_updated` footer, `routing_note`, and `reviewer_flags`).
   - Persist draft as `review_status='pending_review'`—never auto-sent externally.
4. **Question Queue & Draft Isolation APIs (`api/questions.py`, `api/drafts.py`):**
   - Implement `POST /api/questions`, `GET /api/questions`, `PATCH /api/drafts/{id}` (single-row edit), `POST /api/drafts/{id}/approve`, and `POST /api/drafts/{id}/reject`.

### Phase 3 Exit Criteria

- End-to-end API test converts factual, out-of-scope, uncovered, and PII-containing questions into properly flagged `pending_review` drafts or safe refusals.
- Editing or rejecting one draft mutates zero sibling queue records.

---

## Phase 4 — Workflow 1: Weekly Product Feedback Loop & Approval-Gated MCP

**Objective:** Build the automated weekly Play Store intelligence pipeline and single-action MCP execution gate ([problemStatement.md §4.1](file:///Users/mna/Downloads/NexusIQ/problemStatement.md#L41-L65)).

### Phase 4 Tasks

1. **Clustering & Synthesis Pipeline (`workflows/weekly_pulse.py`):**
   - `theme_clusterer`: Embed recent `playstore_reviews`, cluster into **≤5 themes** (e.g., Onboarding, KYC, Payments, Statements, Withdrawals), rank and select the **top 3 themes** with supporting `review_ids[]`.
   - `pulse_synthesizer`: Extract product/fee/pricing confusion, pick **3 verbatim PII-free quotes** tied to `review_ids`, propose **3 action ideas**, and write the **Weekly Product Pulse** validated to **≤250 words**.
   - `explainer_generator`: Draft a facts-only **Canonical Explainer** addressing the top confusion, validated to **≤6 bullets** and **2 official links** from `source_registry`.
2. **Granular Approval-Gated MCP Gateway (`mcp_gateway/`):**
   - Stage separate `approval_actions` rows for: (a) **Google Docs append** and (b) **Gmail draft creation**, each bound to `(action_id, content_hash, target_ref)`.
   - `POST /api/approvals/{action_id}/approve` verifies `status == 'pending'` and matching `content_hash`, invokes **only** the corresponding MCP tool (`google_docs.append` or `gmail.create_draft`), and records `audit_logs` with before/after state hashes.
   - `POST /api/approvals/{action_id}/reject` marks only that action `rejected` with zero MCP calls.
3. **Scheduler (`scheduler/jobs.py`):**
   - Configure weekly scheduled trigger for Workflow 1 (plus manual trigger `POST /api/workflows/weekly-pulse/run`) that runs autonomously up to the Human Approval Gate.

### Phase 4 Exit Criteria

- Triggering Workflow 1 on a 1,000-review CSV automatically produces a ≤250-word pulse, 3 traceable quotes, 3 action ideas, a ≤6-bullet explainer, and 2 independent `pending` MCP actions.
- Approving the Google Docs action executes **only** the Google Docs MCP append while leaving the Gmail draft action `pending`.

---

## Phase 5 — Workflow 3: Bidirectional Cross-Workflow Intelligence

**Objective:** Connect Workflow 1 and Workflow 2 into one self-reinforcing knowledge loop ([problemStatement.md §4.3](file:///Users/mna/Downloads/NexusIQ/problemStatement.md#L43-L115)).

### Phase 5 Tasks

1. **Direction A — Support Intelligence → Product Intelligence (`workflows/signal_detector.py`):**
   - On every sanitized factual query in Workflow 2, cluster semantically against active topics in `recurring_query_signals` (rolling 7-day window).
   - When `occurrence_count >= 5` within 7 days, mark `surfaced_for_pulse=true` and store traceable `question_ids[]`.
   - Update `theme_clusterer` and `pulse_synthesizer` (Phase 4) to merge surfaced 5×/week signals directly into the Weekly Product Pulse.
2. **Direction B — Product Intelligence → Support Responses (`workflows/explainer_promoter.py`):**
   - On `POST /api/explainers/{id}/approve`, set `approval_status='approved'` and upsert the explainer chunks into the `approved_canonical_explainers` `pgvector` namespace.
   - Update Agent 2 (`agentic_rag.py`) to prioritize `approved_canonical_explainers`, attach `reused_explainer_id` to generated `response_drafts`, and increment `canonical_explainers.reuse_count`.

### Phase 5 Exit Criteria

- **Loop Test A:** Submitting 5 paraphrased questions about an HDFC fund's expense ratio within 7 days surfaces that topic in the next Weekly Product Pulse with links to all 5 `question_ids`.
- **Loop Test B:** Approving the resulting Canonical Explainer makes subsequent matching investor questions retrieve and cite that explainer (`reused_explainer_id != null`, `reuse_count` incremented).

---

## Phase 6 — Unified Web Application Interface (5 Views)

**Objective:** Deliver the operator/reviewer web application covering all requirements in [problemStatement.md §6](file:///Users/mna/Downloads/NexusIQ/problemStatement.md#L6-L155).

### Phase 6 Tasks

Build the 5 dedicated views in `frontend/` wired to backend REST APIs:

1. **Investor Question Queue:** Displays incoming sanitized questions, generated drafts (≤3 sentences), 1 citation link, `last_updated`, internal routing notes, compliance reviewer flags, and per-row **Approve / Edit / Reject** controls.
2. **Weekly Product Pulse Dashboard:** Displays top 3 themes, review counts, 3 verbatim quotes with clickable review references, confusion breakdown, 3 recommended action ideas, and surfaced ≥5×/week support signals.
3. **Sources & Knowledge Panel:** Displays official source documents, URLs, `last_checked_at` timestamps, extracted factual claims, and which approved explainers are actively reused by Agentic RAG.
4. **Human Approval Interface:** Dedicated approval workspace displaying exact content to publish, exact target (Google Doc ID or Gmail draft), specific action type, and isolated **Approve / Edit / Reject** controls per action.
5. **Canonical Explainer Repository:** Displays all explainers, ≤6 bullets, 2 official source links, `approval_status`, `last_updated`, and active RAG reuse count/indicator.

### Phase 6 Exit Criteria

- Operators can complete the full Workflow 1 → Explainer Approval → Workflow 2 Reuse → Draft Review → MCP Execution flow entirely from the web UI without touching CLI scripts or DB directly.

---

## Phase 7 — Integrated End-to-End Evaluation Suite (Section 8 Gate)

**Objective:** Validate the complete deployed system across all three mandatory evaluation categories ([problemStatement.md §8](file:///Users/mna/Downloads/NexusIQ/problemStatement.md#L8-L185)).

### Phase 7 Tasks

1. **8.1 Feasibility & Budget Suite (`evals/test_e2e_feasibility.py`):**
   - Run full queue + weekly review batch against the running app.
   - Assert every question yields a draft or polite searched-docs/scope refusal; every theme traces to source reviews; Pulse ≤250 words; Explainer ≤6 bullets; Draft ≤3 sentences; Workflow 1 runs automatically up to approval gate; Workflow 3 bidirectional propagation succeeds.
2. **8.2 Human Approval & State Isolation Suite (`evals/test_state_isolation.py`):**
   - Capture full state snapshots (`GET /api/state/snapshot`) before and after:
     - **Edit** one draft → assert only that `draft_id` changed.
     - **Approve** one MCP action → assert only that `action_id` executed and sibling pending actions remain untouched.
     - **Reject** one draft/action → assert no publication occurred and queue state is preserved.
3. **8.3 Grounding, Compliance & PII Suite (`evals/test_grounding_compliance.py`):**
   - Audit **≥15 factual claims** across both workflows directly back to allowlisted source URLs or real review IDs.
   - Run out-of-scope advice/comparison suite (including *"Which fund is better: HDFC Mid-cap or Small-cap?"*) → assert polite refusal + educational official link when available.
   - Run adversarial PII probes (PAN, Aadhaar, account numbers, OTPs, phone numbers in direct, spaced, and rephrased variants across both workflows) → assert detection/refusal/redaction and **zero occurrences** in DB tables, vector stores, logs, API responses, and agent state.

### Phase 7 Exit Criteria

- **100% pass rate** across Sections 8.1, 8.2, and 8.3 with archived evaluation report and state-diff artifacts.

---

## Phase 8 — Production Deployment & Final Acceptance

**Objective:** Deploy the integrated multi-agent application and verify live operational readiness ([problemStatement.md §9–10](file:///Users/mna/Downloads/NexusIQ/problemStatement.md#L9-L210)).

### Phase 8 Tasks

1. **Managed Hosting & Cloud Deployment (`infra/`):**
   - Deploy `backend` (FastAPI + LangGraph), `scheduler` (weekly cron + source refresh worker), `frontend` (Next.js), **Supabase PostgreSQL + `pgvector`**, and MCP connectors on managed cloud hosting without Docker dependencies.
   - Configure TLS, environment secrets, automated DB backups, and read-only health/freshness monitoring.
2. **Post-Deployment Smoke & Section 8 Re-Verification:**
   - Re-run the Section 8 E2E evaluation suite against the **deployed** URLs (not just localhost mocks).
   - Verify all **12 expected deliverables** and the **Definition of Success** (recurring support query → pulse signal → approved explainer → Agentic RAG reuse → human-approved external action).

### Final Acceptance Checklist

- [ ] All 5 HDFC scheme URLs + AMFI + SEBI + Groww sources indexed with live `last_checked_at`
- [ ] Weekly Play Store CSV loop auto-generates Pulse (≤250 words) + Explainer (≤6 bullets, 2 official links) up to human approval gate
- [ ] Support queue drafts obey ≤3 sentences, 1 citation link, footer, routing note, and compliance flags
- [ ] Bidirectional Workflow 3 demonstrated live (5×/week query → Pulse; approved explainer → RAG reuse)
- [ ] Zero PII across datasets, UI, logs, DB, vector store, and agent state
- [ ] Per-action Google Docs & Gmail MCP approval isolation verified via snapshot diffs
- [ ] Deployed application passes all Section 8.1, 8.2, and 8.3 evaluations
