# NexusIQ — Engineering & Coding Conventions

> **Scope:** Authoritative coding, security, orchestration, API, UI, and testing standards for executing [implementation-plan.md](file:///Users/mna/Downloads/NexusIQ/implementation-plan.md) in alignment with [architecture.md](file:///Users/mna/Downloads/NexusIQ/architecture.md) and [problemStatement.md](file:///Users/mna/Downloads/NexusIQ/problemStatement.md).

---

## 1. Repository Layout & Naming Standards

Follow the target layout defined in [implementation-plan.md](file:///Users/mna/Downloads/NexusIQ/implementation-plan.md):

| Artifact Type | Convention | Examples |
|---|---|---|
| **Python modules & packages** | `snake_case` | `agentic_rag.py`, `playstore_ingestor.py`, `mcp_gateway/` |
| **Python classes & Pydantic models** | `PascalCase` | `DraftValidator`, `InvestorQuestionCreate`, `ApprovalAction` |
| **Python functions & variables** | `snake_case` | `redact_pii()`, `reused_explainer_id` |
| **Constants & env vars** | `UPPER_SNAKE_CASE` | `MAX_DRAFT_SENTENCES = 3`, `ALLOWED_DOMAINS` |
| **SQL tables & columns** | `snake_case` (plural tables) | `response_drafts.review_status`, `canonical_explainers.reuse_count` |
| **REST endpoints** | `/api/<plural-resource>/<id>/<action>` | `/api/drafts/{id}/approve`, `/api/workflows/weekly-pulse/run` |
| **Frontend components** | `PascalCase.tsx` | `InvestorQuestionQueue.tsx`, `HumanApprovalInterface.tsx` |
| **Eval & test modules** | `test_<area>.py` | `test_state_isolation.py`, `test_grounding_compliance.py` |

---

## 2. Configuration, Allowlists & Secrets

1. **Single Config Source (`backend/app/config.py`):** Load all runtime settings through typed Pydantic `BaseSettings`. Never read `os.environ` ad hoc inside agents, ingestors, or routers.
2. **Central Source Allowlist (`config/allowlist.yaml`):** All permitted URLs/domains (`hdfcfund.com` for the 5 verified HDFC schemes, `amfiindia.com`, `sebi.gov.in`, and specified `groww.in` URLs) live in version-controlled config and sync to `source_registry`. Never hardcode third-party blog or aggregator URLs anywhere in code or tests.
3. **Secrets Hygiene:** Store API keys, DB URIs, and Google Docs/Gmail MCP OAuth tokens in `.env` (gitignored) and document keys in `.env.example` with empty/placeholder values only.

---

## 3. Zero-PII & Privacy-First Coding Rules (Mandatory)

PII protection is a **code-level invariant**, not an optional check:

1. **Ingress-First Scrubbing:** Every external input (`POST /api/questions`, Play Store CSV rows, `google-play-scraper` results) **must** pass through `backend/app/guardrails/pii.py` **before** any DB write, vector embedding, log statement, or LangGraph state serialization.
2. **Covered Entities & Normalization:** Always run the normalizer (whitespace/hyphen stripping + spelled-out digit expansion + local NER) covering **PAN, Aadhaar, bank/investment account numbers, OTPs, and phone numbers**.
3. **PII-Safe Logging:**
   - Configure a global structured JSON log filter that masks PII patterns and **forbids** logging raw request bodies, raw review `content`, `userName`, or exception dumps containing unredacted inputs.
   - Never print user queries or review text with `print()`; use the configured logger only.
4. **Play Store Ingestion Hygiene:** Drop `userName` (and any profile/image fields) at parse time before writing sanitized CSVs or inserting into `playstore_reviews`.
5. **Test Fixtures:** Evaluation and unit tests may only use clearly synthetic dummy identifiers (e.g., `ABCDE1234F`, `1234 5678 9012`, `9999900000`).

---

## 4. Guardrails, Prompting & Output Constraint Rules

1. **Code Over Prompts:** Never rely solely on system prompts to enforce length limits, citation counts, SEBI/AMFI compliance, or source restrictions.
2. **Mandatory Egress Validators (`backend/app/guardrails/validators.py`):** Every generated artifact must pass its deterministic validator before being saved:
   - `DraftValidator`: `sentence_count <= 3`, `citation_count == 1` (URL verified in `source_registry`), non-empty `last_updated` footer and `routing_note`.
   - `PulseValidator`: `word_count <= 250`, `top_themes == 3`, `verbatim_quotes == 3` (each linked to an existing `review_id`), `action_ideas == 3`.
   - `ExplainerValidator`: `bullet_count <= 6`, `official_links == 2` (both in `source_registry`), zero investment-advice or return-prediction language.
3. **Bounded Retry + Flag Fallback:** On validator failure, return structured errors to the agent for **at most 2 retries**. If still failing, persist with explicit `reviewer_flags` and block publication—never silently truncate or drop required fields.
4. **Explicit Uncovered Fallback:** When `Agent 2` finds insufficient evidence in the official corpus, it must populate `searched_docs[]` with the exact document titles/URLs queried and state the coverage gap explicitly. Never fabricate citations.

---

## 5. Multi-Agent & Workflow Orchestration Conventions

1. **Explicit Typed State:** Define strict Pydantic/`TypedDict` state models per LangGraph workflow (`SupportGraphState`, `PulseGraphState`). Store IDs and sanitized text only—never raw PII or unvalidated URLs.
2. **Strict Separation of Agent Roles (`backend/app/agents/`):**
   - `orchestrator.py` (**Agent 1**): Intent classification, supported vs. prohibited scope check, and routing only. Must not synthesize final answers.
   - `agentic_rag.py` (**Agent 2**): Dynamic retrieval planning—must check `approved_canonical_explainers` **before** `official_corpus`, verify chunk sufficiency, and track `reused_explainer_id` or `searched_docs[]`.
   - `compliance.py` (**Agent 3**): SEBI/AMFI regulatory check, claim-to-citation alignment, formatting enforcement, and flag attachment. Approves drafts **only** to `pending_review`, never for external delivery.
3. **Cross-Workflow Coupling (`backend/app/workflows/`):**
   - **Direction A (`signal_detector.py`):** Emit sanitized query topic signatures to `recurring_query_signals` over a rolling 7-day window; trigger `surfaced_for_pulse=true` strictly when `occurrence_count >= 5`, preserving `question_ids[]` traceability.
   - **Direction B (`explainer_promoter.py`):** Index a Canonical Explainer into `approved_canonical_explainers` **only** upon explicit human approval (`approval_status='approved'`). Draft or rejected explainers must never enter the retrieval index.

---

## 6. Database, State Isolation & Audit Conventions

1. **Single-Record Transaction Scope:**
   - `PATCH /api/drafts/{id}`, `POST /api/drafts/{id}/approve|reject`, and `POST /api/approvals/{id}/approve|reject` must execute inside an explicit SQLAlchemy transaction scoped strictly to `WHERE id = :target_id`.
   - Use row-level locking (`SELECT ... FOR UPDATE`) or optimistic status checks (`status == 'pending'` / `review_status IN ('pending_review', 'edited')`), returning `409 Conflict` on invalid transitions.
2. **State Snapshot Diffing Support:** Expose `GET /api/state/snapshot` (for staging/eval harnesses) returning deterministic, PII-free JSON hashes/states of queues and `approval_actions` so Section 8.2 isolation tests can assert `changed_ids == {target_id}`.
3. **Mandatory Audit Logging:** Every human edit, approval, rejection, or MCP execution must append an immutable row to `audit_logs` containing `actor`, `event_type`, `target_table`, `target_id`, `before_state_hash`, and `after_state_hash`.
4. **Vector Namespace Isolation:** Keep `official_corpus` and `approved_canonical_explainers` in distinct namespaces/tables with metadata (`url`, `scheme_name`, `last_checked_at`, `approval_status`) so stale or unapproved records can be filtered deterministically.

---

## 7. Approval-Gated MCP Integration Conventions

1. **Single-Action Approval Token Rule (`backend/app/mcp_gateway/`):**
   - Every external side effect (`google_docs.append`, `gmail.create_draft`) is staged as its own row in `approval_actions` with a `content_hash` and `target_ref`.
   - An approval call (`POST /api/approvals/{action_id}/approve`) must verify `status == 'pending'` and `sha256(payload) == content_hash`, execute **only** that single `action_id`, and transition it to `executed` (or `failed` with sanitized error metadata).
   - Approving a Google Doc append must **never** trigger a Gmail draft creation, and vice versa.
2. **Draft-Only Gmail Policy:** Gmail MCP calls may only create drafts (`gmail.create_draft`)—never auto-send emails.

---

## 8. API & Unified Frontend Conventions

1. **Typed Contracts:** All FastAPI endpoints define explicit Pydantic `request_model` and `response_model` schemas; frontend TypeScript types (`frontend/src/types/`) must mirror them without `any`.
2. **Five-Panel UI Integrity (`frontend/`):**
   - **Investor Question Queue:** Always display draft text, single citation link, `last_updated`, `routing_note`, and `reviewer_flags` together with per-row Approve/Edit/Reject actions.
   - **Weekly Product Pulse Dashboard:** Display top 3 themes + review counts, 3 verbatim quotes + `review_id` refs, confusion summary, 3 action ideas, and surfaced ≥5×/week support signals.
   - **Sources & Knowledge Panel:** Display `source_registry` URLs, `last_checked_at`, extracted claims, and live RAG reuse status.
   - **Human Approval Interface:** Render exact payload diff/preview, explicit destination (`Google Doc` or `Gmail Draft`), and require per-action confirmation—never provide a "Approve All" button that bypasses single-action isolation.
   - **Canonical Explainer Repository:** Display ≤6 bullets, 2 official links, `approval_status`, `last_updated`, and `reuse_count`.

---

## 9. Testing, Quality Gates & Git Workflow

1. **Code Quality Checks (Before Every Commit/Merge):**
   - **Python (`backend/`, `ingestion/`, `evals/`):** `ruff check`, `ruff format --check`, `mypy`, and `pytest`.
   - **TypeScript (`frontend/`):** `eslint`, `tsc --noEmit`, and component/integration tests.
2. **Three-Tier Verification Requirement:**
   - **Unit Tests:** All guardrails (`pii.py`, `validators.py`), clustering/signal math, and MCP gate rejections.
   - **Integration Tests:** DB transaction isolation, LangGraph routing with mocked/recorded LLM responses, and state-snapshot diffs.
   - **Mandatory Section 8 E2E Suite (`evals/`):** Must pass against the deployed environment (`test_e2e_feasibility.py`, `test_state_isolation.py`, `test_grounding_compliance.py` including ≥15 claim audits, out-of-scope refusal, and adversarial PII probes across both workflows).
3. **Branching & Commit Style:**
   - Branch per phase/feature: `phase-<N>/<short-topic>` (e.g., `phase-1/pii-guardrails`, `phase-3/wf2-agents`).
   - Conventional commits: `feat:`, `fix:`, `guardrail:`, `eval:`, `infra:`, `docs:`.
   - A phase in [implementation-plan.md](file:///Users/mna/Downloads/NexusIQ/implementation-plan.md) is **Done** only when its explicit Exit Criteria and quality checks pass with zero PII leaks.
