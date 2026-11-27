# NexusIQ — System Architecture Specification

> **Reference Specification:** [problemStatement.md](file:///Users/mna/Downloads/NexusIQ/problemStatement.md) (distilled from [problemStatement.txt](file:///Users/mna/Downloads/NexusIQ/problemStatement.txt)).
> **Architectural Mandate:** Every non-negotiable policy—facts-only grounding, official-source allowlisting, zero-PII enforcement, strict length/citation budgets, and human-approval gating—is enforced **structurally in application code, validators, and database state transitions**, never solely via LLM prompts.

---

## 1. High-Level System Architecture

NexusIQ unifies two operational loops (**Workflow 1: Weekly Product Feedback Intelligence** and **Workflow 2: Investor Question & Response Intelligence**) over a **Shared Canonical Knowledge Layer (Workflow 3)** and an **Approval-Gated MCP Integration Gateway**.

```mermaid
flowchart TB
    subgraph UI["Unified Web Application UI"]
        UI1["1. Investor Question Queue<br/>(Approve / Edit / Reject)"]
        UI2["2. Weekly Product Pulse<br/>Dashboard"]
        UI3["3. Sources & Knowledge<br/>Panel"]
        UI4["4. Human Approval Interface<br/>(Granular Action Gate)"]
        UI5["5. Canonical Explainer<br/>Repository"]
    end

    subgraph Guard["Deterministic Ingress & Egress Guardrails"]
        PII["PII Detection & Redaction Engine<br/>(PAN, Aadhaar, Account, OTP, Phone)"]
        ScopeGate["Scope & Source Allowlist Gate<br/>(AMC / AMFI / SEBI / Groww URLs Only)"]
        FmtVal["Format & Citation Validators<br/>(<=3 sentences, <=250 words, <=6 bullets)"]
    end

    subgraph WF2["Workflow 2: Multi-Agent Support Loop"]
        A1["Agent 1: Orchestrator Agent<br/>(Intent, Scope Routing, State)"]
        A2["Agent 2: Agentic RAG Retrieval<br/>(Dynamic Planning + Sufficiency Check)"]
        A3["Agent 3: Compliance & Review<br/>(SEBI/AMFI, Advice/Claim Check)"]
    end

    subgraph WF1["Workflow 1: Weekly Product Feedback Loop"]
        Ingest["Play Store CSV Ingestion"]
        Cluster["Theme Clustering<br/>(<=5 Themes, Top 3 Selected)"]
        PulseGen["Weekly Pulse & Explainer<br/>Synthesizer"]
    end

    subgraph WF3["Workflow 3: Bidirectional Cross-Workflow Engine"]
        DirA["Direction A: Support -> Product<br/>(>=5 Similar Queries / 7d -> Signal)"]
        DirB["Direction B: Product -> Support<br/>(Approved Explainer -> RAG Index)"]
    end

    subgraph Data["Persistence & Knowledge Layer"]
        PG[("Relational Store (PostgreSQL)<br/>Questions, Drafts, Pulses, Approvals,<br/>Source Registry, Audit Logs")]
        Vec[("Hybrid Vector + BM25 Store<br/>NS1: Official Corpus (5 HDFC + AMFI/SEBI/Groww)<br/>NS2: Approved Canonical Explainers")]
    end

    subgraph Ext["Approval-Gated External Integrations (MCP)"]
        GDocs["Google Docs MCP<br/>(Append Approved Pulse/Explainer)"]
        Gmail["Gmail MCP<br/>(Create Draft Only)"]
    end

    UI1 <--> PG
    UI2 <--> PG
    UI3 <--> PG
    UI4 <--> PG
    UI5 <--> PG

    Ingest --> PII --> Cluster --> PulseGen --> FmtVal --> PG
    UI1 -->|Incoming Query| PII --> A1
    A1 --> A2
    A2 <--> ScopeGate
    ScopeGate <--> Vec
    A2 --> A3 --> FmtVal --> PG

    A1 -.->|Query Embedding & Count| DirA --> Cluster
    UI4 -->|Explicit Explainer Approval| DirB --> Vec
    UI4 -->|Single-Action Approval Token| GDocs
    UI4 -->|Single-Action Approval Token| Gmail
```

---

## 2. Core Architectural Layers & Components

### 2.1 Deterministic Guardrail & Privacy Layer (Code-Enforced)
LLM prompts alone cannot guarantee regulatory or privacy compliance. NexusIQ inserts deterministic middleware at both **ingress** and **egress**:

1. **PII Detection & Redaction Engine (Ingress Gate — Mandatory Before Persistence/Logging)**
   - Runs synchronously at API/CSV ingestion **before** any text touches request logs, database tables, vector embeddings, or agent memory/state.
   - **Covered Sensitive Entities:** PAN (`[A-Z]{5}[0-9]{4}[A-Z]`), Aadhaar (12-digit / VID patterns with context + checksum validation), Bank/Demat/Folio account numbers, OTPs (4–8 digit codes near OTP/verification keywords), Phone numbers (`+91` / 10-digit Indian mobile patterns).
   - **Obfuscation & Rephrasing Defense:** Normalizes whitespace/separators (`1234-5678-9012`, `A B C D E 1 2 3 4 F`), converts number words (`nine eight seven...`), and runs a lightweight local NER/Presidio pass so repeated or rephrased PII submissions across either workflow are caught consistently.
   - **Policy Action:**
     - *Investor Questions:* Immediately **refuse** or **redact** the sensitive token before creating a queue entry; return a safe privacy notice and ensure raw PII is discarded from memory and never logged.
     - *Play Store Reviews CSV:* Strip `userName`/author identifiers and redact any PII tokens inside `content` during ingestion before staging or clustering.

2. **Source Allowlist Registry (`source_registry`)**
   - Retrieval and citation validators enforce a strict domain/URL allowlist:
     - Official **HDFC Mutual Fund** scheme pages & statutory PDFs (`hdfcfund.com` — covering the 5 verified HDFC schemes)
     - **AMFI** official portals/feeds (`amfiindia.com`)
     - **SEBI** official portals/circulars (`sebi.gov.in`)
     - **Specified Groww URLs** (`groww.in` official help/scheme pages)
   - Third-party blogs, financial aggregators, and unverified URLs are rejected at index time and stripped/blocked by the egress citation validator.

3. **Deterministic Output & Budget Validators (Egress Gate)**
   - **Investor Response Drafts:** Sentence splitter verifies `sentence_count <= 3`; link parser verifies `citation_count == 1` and checks the URL against `source_registry`; ensures `last_updated`, `routing_note`, and `reviewer_flags` fields are populated.
   - **Weekly Product Pulse:** Word counter verifies `word_count <= 250`; schema check verifies `top_themes.length == 3`, `verbatim_quotes.length == 3` (each linked to a valid `review_id`), and `action_ideas.length == 3`.
   - **Canonical Explainer:** Bullet parser verifies `bullet_count <= 6`, `official_links.length == 2` (both in `source_registry`), and runs an advice/prediction classifier check before saving.
   - If any validator fails, the generating agent receives structured validation errors for bounded retry (e.g., max 2 retries), after which the item is routed to human review with an explicit validation flag rather than bypassing constraints.

---

### 2.2 Workflow 1 — Weekly Product Feedback Intelligence Pipeline

**Trigger:** Scheduled weekly cron job or manual operator trigger via UI/API. Runs autonomously up to the **Human Approval Gate**.

1. **CSV Ingestion & Normalization (`review_ingestor`)**
   - Parses uploaded/fetched Groww Play Store review CSV (`reviewId`, `content`, `score`, `at`, `reviewCreatedVersion`, `thumbsUpCount`).
   - Drops reviewer PII (`userName`), scrubs `content` via the PII Engine, deduplicates by `review_id`, and stores clean records in `playstore_reviews`.
2. **Theme Clustering (`theme_clusterer`)**
   - Generates embeddings for the batch window and clusters complaints into **at most 5 themes** (canonical buckets such as *Onboarding*, *KYC*, *Payments*, *Statements*, *Withdrawals*, plus emerging fee/pricing confusion).
   - Merges **Direction A Signals** from Workflow 3 (recurring investor questions asked ≥ 5 times in the trailing 7 days).
   - Ranks themes by volume, severity (low star ratings), and cross-channel overlap to select the **top 3 recurring themes**.
3. **Confusion & Insight Synthesis (`pulse_synthesizer`)**
   - Extracts underlying product, fee, or pricing confusion per theme.
   - Selects **3 verbatim customer quotes** (each strictly linked to its `review_id` and verified PII-free).
   - Generates **3 actionable product improvement ideas** and drafts the **Weekly Product Pulse** (`<= 250 words`).
4. **Canonical Explainer Generator (`explainer_generator`)**
   - Produces a facts-only **Canonical Explainer** (`<= 6 bullets`, `2 official source links` retrieved from the official corpus) addressing the primary confusion identified in the pulse.
5. **Approval Queue Staging**
   - Saves the Pulse (`status='pending_approval'`), Explainer (`status='pending_approval'`), and two **separate, independent** pending external actions (`append_google_doc`, `create_gmail_draft`).

---

### 2.3 Workflow 2 — Multi-Agent Investor Question & Response Loop

Processes queued investor questions through three specialized, stateful agents (e.g., orchestrated via a deterministic state graph such as LangGraph or an explicit finite-state workflow engine).

```mermaid
sequenceDiagram
    autonumber
    participant Q as Investor Question Queue
    participant PII as PII Ingress Gate
    participant A1 as Agent 1: Orchestrator
    participant A2 as Agent 2: Agentic RAG
    participant KB as Vector/BM25 + Canonical Store
    participant A3 as Agent 3: Compliance & Review
    participant DB as Draft Queue (Human Review)

    Q->>PII: Submit question
    alt Contains PII
        PII-->>DB: Refusal / Redacted entry (raw PII dropped, never logged)
    else Clean query
        PII->>A1: Forward sanitized query
        A1->>A1: Classify intent & check factual vs. prohibited scope
        alt Prohibited Scope (Advice / Fund Comparison / Prediction)
            A1->>A2: Request official educational link only (if applicable)
            A2->>KB: Lookup official educational URL
            KB-->>A2: Educational URL or none
            A2-->>A3: Polite refusal + educational source
        else Supported Factual Scope
            A1->>A2: Dispatch retrieval plan
            A2->>KB: Step 1: Check Approved Canonical Explainers
            A2->>KB: Step 2: Query 5 HDFC Scheme URLs / AMFI / SEBI / Groww
            A2->>A2: Verify evidence sufficiency; replan if partial
            alt Info Not Covered
                A2-->>A3: Explicit not-covered response + list of documents searched
            else Evidence Verified
                A2-->>A3: Draft + retrieved chunks + 1 official citation
            end
        end
        A3->>A3: Check SEBI/AMFI rules, advice/claims, <=3 sentences, 1 link
        A3-->>DB: Store draft + routing note + reviewer flags (pending_review)
    end
```

#### Agent Responsibilities
- **Agent 1 — Orchestrator Agent:**
  - Classifies query intent (e.g., `expense_ratio`, `exit_load`, `kyc_process`, `payment_charges`, `scheme_details`, `investment_advice`, `fund_comparison`, `return_prediction`, `out_of_domain`).
  - Routes out-of-scope requests (e.g., *"Which fund is better: HDFC Mid-cap or Small-cap?"*) directly to a polite refusal path while still querying Agent 2 only for an optional official educational source.
  - Emits sanitized topic signature to **Workflow 3 (Direction A)** to track weekly query frequency.
- **Agent 2 — Agentic RAG Retrieval Agent:**
  - Executes **dynamic retrieval planning** rather than single-shot top-k lookup:
    1. Decomposes multi-part queries (e.g., *"What is the exit load and expense ratio of HDFC Mid-Cap Opportunities Direct?"*).
    2. **Priority Check:** Queries `approved_canonical_explainers` first; if an approved explainer matches with high semantic + entity alignment, reuses it and records `reused_explainer_id` for UI traceability.
    3. **Corpus Retrieval:** Queries hybrid search (dense embeddings + BM25/keyword filters on `scheme_name`, `doc_type`, `url`) across the 5 HDFC scheme URLs, AMFI, SEBI, and Groww docs.
    4. **Self-Verification & Re-planning:** Evaluates retrieved chunks for direct answerability. If insufficient, reformulates sub-queries (up to a bounded step budget). If still uncovered, outputs a deterministic fallback naming the **exact documents/URLs searched**.
- **Agent 3 — Compliance and Review Agent:**
  - Audits the candidate draft against SEBI/AMFI facts-only rules: no personalized recommendations, no return projections, no ungrounded claims, no comparative "better/best" language.
  - Validates exact citation alignment (claim supported by the 1 linked source) and structural limits (`<= 3 sentences`, `last_updated` footer, `internal_routing_note`).
  - Attaches **Compliance Reviewer Flags** (e.g., `"Flagged: User asked for investment advice."`, `"Flagged: Information not found in searched corpus."`, `"Flagged: Reused approved canonical explainer."`).
  - Transitions draft to `pending_review` in the Human Queue. **Never publishes externally.**

---

### 2.4 Workflow 3 — Bidirectional Cross-Workflow Intelligence

1. **Direction A: Support Intelligence → Product Intelligence**
   - Every sanitized factual query processed by Agent 1 is embedded and matched against active weekly query clusters in `recurring_query_signals` (rolling 7-day window).
   - **Threshold Rule (`count >= 5` within 7 days):** When a cluster reaches 5 occurrences in a week, its status flips to `surfaced_for_pulse=true`.
   - During Workflow 1 execution, `theme_clusterer` ingests all surfaced signals, links the anonymized `question_ids` for traceability, and surfaces the recurring confusion (e.g., repeated expense ratio questions on a specific HDFC scheme) inside the **Weekly Product Pulse**.

2. **Direction B: Product Intelligence → Support Responses**
   - When a human reviewer **approves** a Canonical Explainer in the Human Approval Interface:
     - Its database record updates to `approval_status='approved'`, `approved_at=NOW()`, `approved_by=<reviewer>`.
     - An indexing job chunks and upserts the explainer into the `approved_canonical_explainers` namespace in the Vector/Hybrid Store.
   - Agent 2 prioritizes this namespace on subsequent investor questions, logs `explainer_reuse_events` whenever reused, and displays active reuse status in both the **Sources & Knowledge Panel** and **Canonical Explainer Repository**.

---

## 3. Data Model & State Isolation Design

To satisfy **Section 8.2 (Human Approval & State Management Evaluation)**, every queue item, explainer, and external MCP action is an isolated database row with explicit state machines and transactional boundaries.

### Core Relational Tables (PostgreSQL)
| Table | Key Columns & Purpose |
|---|---|
| `source_registry` | `id`, `url` (unique allowlisted), `publisher` (`AMC`/`AMFI`/`SEBI`/`Groww`), `scheme_name`, `doc_type`, `content_hash`, `last_checked_at`, `extracted_claims` |
| `playstore_reviews` | `id`, `review_hash`, `content_redacted`, `rating`, `review_date`, `app_version`, `batch_id` (zero PII) |
| `review_themes` | `id`, `pulse_id`, `theme_name`, `review_count`, `is_top_3`, `confusion_summary`, `supporting_review_ids[]` |
| `weekly_pulses` | `id`, `week_start`, `week_end`, `pulse_markdown` (`<=250 words`), `verbatim_quotes` (JSONB w/ `review_id`), `action_ideas` (JSONB[3]), `recurring_signal_ids[]`, `status` |
| `canonical_explainers` | `id`, `pulse_id`, `title`, `bullets` (JSONB `<=6`), `official_links` (JSONB `==2`), `approval_status` (`draft`/`approved`/`rejected`), `last_updated`, `reuse_count` |
| `investor_questions` | `id`, `question_redacted`, `pii_detected` (bool), `intent`, `topic_cluster_id`, `received_at`, `status` |
| `response_drafts` | `id`, `question_id` (FK), `draft_text` (`<=3 sentences`), `citation_url`, `last_updated`, `routing_note`, `reviewer_flags[]`, `reused_explainer_id`, `searched_docs[]`, `review_status` (`pending_review`/`edited`/`approved`/`rejected`) |
| `recurring_query_signals` | `id`, `canonical_topic`, `window_start`, `window_end`, `occurrence_count`, `question_ids[]`, `surfaced_in_pulse_id` |
| `approval_actions` | `id`, `entity_type` (`pulse`/`explainer`/`draft`), `entity_id`, `action_type` (`google_doc_append`/`gmail_draft`/`publish_response`), `target_ref`, `payload_snapshot`, `content_hash`, `status` (`pending`/`approved`/`rejected`/`executed`/`failed`), `executed_at` |
| `audit_logs` | `id`, `actor`, `event_type`, `target_table`, `target_id`, `before_state_hash`, `after_state_hash`, `created_at` (strictly PII-free) |

### Granular Approval Isolation Guarantee
- **Single-Item Mutations:** `PATCH /api/drafts/{draft_id}` edits only the targeted `response_drafts` row inside a single-row transaction (`WHERE id = :draft_id`). Sibling drafts remain untouched.
- **Single-Action Execution:** `POST /api/approvals/{action_id}/approve` verifies `status == 'pending'` and `content_hash` matches the exact payload shown on screen, executes **only** that single `action_id` against its target MCP tool (e.g., `google_doc_append` *or* `gmail_draft`), and marks only that row `executed`. Other pending `approval_actions` (even for the same Weekly Pulse) remain `pending`.
- **Rejection Isolation:** `POST /api/drafts/{draft_id}/reject` or `POST /api/approvals/{action_id}/reject` sets `status='rejected'`, triggers zero external calls, and leaves all other workflow states intact.

---

## 4. Unified Web Interface & API Contract

| UI View | Primary Data Displayed | User Actions / API Endpoints |
|---|---|---|
| **1. Investor Question Queue** | Sanitized question, draft (`<=3` sentences), 1 citation link, `last_updated`, routing note, compliance flags | `POST /api/questions`, `PATCH /api/drafts/{id}`, `POST /api/drafts/{id}/approve`, `POST /api/drafts/{id}/reject` |
| **2. Weekly Product Pulse Dashboard** | Top 3 themes, review counts, 3 verbatim quotes + review refs, fee/product confusion, 3 action ideas, surfaced ≥5× support signals | `POST /api/workflows/weekly-pulse/run`, `GET /api/pulses/latest` |
| **3. Sources & Knowledge Panel** | Official docs, URLs, `last_checked_at`, extracted factual claims, approved explainers actively reused by RAG | `GET /api/sources`, `POST /api/sources/refresh` |
| **4. Human Approval Interface** | Exact publishable payload, exact target (Google Doc ID or Gmail draft recipient/subject), specific action type | `GET /api/approvals/pending`, `POST /api/approvals/{id}/approve`, `PATCH /api/approvals/{id}`, `POST /api/approvals/{id}/reject` |
| **5. Canonical Explainer Repository** | All explainers, ≤6 bullets, 2 official links, `approval_status`, `last_updated`, `reuse_count` & active RAG flag | `GET /api/explainers`, `POST /api/explainers/{id}/approve`, `POST /api/explainers/{id}/reject` |

---

## 5. Deployment & Evaluation Architecture

### Recommended Technology Stack
- **Backend & Orchestration:** Python **FastAPI** + **LangGraph** (stateful multi-agent graph with deterministic validation edges and human-in-the-loop checkpoints).
- **Storage:** **PostgreSQL + `pgvector`** (combines ACID relational state isolation with hybrid dense + full-text/BM25 retrieval in one deployable store).
- **Frontend:** **Next.js / React** (or Streamlit/React SPA for rapid unified dashboarding) communicating over typed REST endpoints.
- **MCP Integration:** Dedicated **MCP Client Service** connecting to **Google Docs MCP** and **Gmail MCP** behind the single-action `approval_actions` gate.
- **Scheduling:** Background worker (**APScheduler** / **Celery** / cloud cron) for weekly pulse generation, 7-day rolling signal aggregation, and periodic source freshness checks.

### Integrated End-to-End Evaluation Harness
1. **Feasibility & Budget Suite (Section 8.1):** Runs both workflows against staging/deployed endpoints; asserts 100% response or explicit searched-docs refusal, review traceability, `<=250` words, `<=6` bullets, `<=3` sentences, and bidirectional Workflow 3 propagation (5× query → Pulse; approved explainer → RAG reuse).
2. **State Isolation Suite (Section 8.2):** Captures full JSON state snapshots (`GET /api/state/snapshot`) before and after every Edit, Approve, and Reject call; asserts exact diff scope (`changed_ids == {target_id}`).
3. **Grounding, Compliance & PII Suite (Section 8.3):**
   - Audits **≥15 factual claims** across both workflows back to allowlisted source URLs or real review IDs.
   - Tests prohibited advice/comparison prompts (e.g., *"Which fund is better: HDFC Mid-cap or Small-cap?"*).
   - Fires adversarial PII payloads (PAN, Aadhaar, bank/account numbers, OTPs, phone numbers in direct, spaced, and rephrased variations) across **both workflows** and asserts zero occurrence in HTTP responses, DB tables, vector stores, agent checkpoints, and application logs.
