# NexusIQ — Multi-Agent Agentic RAG System for Customer Support and Product Intelligence (Groww)

> **Source Context:** Structured specification distilled from [problemStatement.txt](file:///Users/mna/Downloads/NexusIQ/problemStatement.txt).
> **Core Principle:** All external actions (publishing customer responses, updating Google Docs, creating/sending Gmail drafts) are strictly **approval-gated**. Nothing is published or sent without explicit, per-action human approval.

---

## 1. Project Objective

Build and deploy a **multi-agent Agentic Retrieval-Augmented Generation (Agentic RAG)** web application for **Groww** (an Indian investment platform) that unifies two traditionally disconnected business functions into one continuous, human-controlled intelligence loop:

1. **Customer Support Intelligence:** Answer retail investor questions (mutual funds, expense ratios, exit loads, KYC, and factual product topics) using verified official sources, producing concise, compliance-checked response drafts.
2. **Product Feedback Intelligence:** Ingest and analyse Google Play Store reviews, cluster recurring complaints, detect product/pricing confusion, and produce actionable weekly product intelligence reports and canonical factual explainers.

By combining **official mutual fund documentation**, **customer support questions**, and **Play Store reviews** over a **shared canonical knowledge layer**, the platform ensures support insights inform product improvements and approved product explainers directly improve support responses.

---

## 2. Core Problem Statement

Customer Support and Product/Growth teams address different symptoms of the same underlying customer experience gaps, yet operate in silos.

### 2.1 Customer Support Challenge
Support teams repeatedly receive identical factual queries from retail investors:
- Expense ratios of specific mutual funds
- Exit loads when redeeming units
- Required documents for KYC
- Reasons a transaction or payment is not reflected
- Applicable platform/fund charges and fees

Because agents research and draft responses independently—even when answers exist in official documentation—the team suffers from:
- Repeated manual effort and duplicated drafting
- Inconsistent answers to identical questions
- Increased response preparation time
- Difficulty maintaining factual accuracy and SEBI/AMFI regulatory compliance
- Limited visibility into recurring customer confusion

### 2.2 Product & Growth Intelligence Challenge
High-level dashboards may indicate rising complaint volumes around KYC, onboarding, or pricing, but fail to explain:
- Which specific KYC step confuses users
- Which fee, expense ratio, or pricing element is misunderstood
- What customers are actually saying verbatim
- How frequently the issue occurs
- Whether investors are simultaneously contacting support about the same issue
- What information support is currently providing

### 2.3 The Missing Connection
Three complementary intelligence sources remain disconnected:
1. **Official Knowledge:** What mutual fund documents and authorised sources actually state.
2. **Customer Feedback:** What users report in Google Play Store reviews.
3. **Customer Support Interactions:** What investors repeatedly ask and what support drafts in response.

The proposed system bridges all three through a coordinated multi-agent architecture backed by Agentic RAG and a shared knowledge layer.

---

## 3. Project Milestones & Remaining Scope

### Completed Work
- **Milestone 1 – Knowledge-Based RAG and Verified FAQ System**
  - Official mutual fund knowledge corpus (including HDFC mutual fund scheme pages).
  - Verified source URLs covering **5 HDFC mutual fund schemes**.
  - Baseline RAG implementation delivering source-grounded, strict facts-only responses.
  - Refusal mechanism for questions outside supported scope.
- **Milestone 2 – Review Intelligence and Approval-Gated Integrations**
  - Google Play Store review CSV ingestion.
  - Review clustering and recurring theme identification.
  - Weekly product pulse generation and complaint/confusion detection.
  - Human approval workflow.
  - MCP integrations with **Google Docs** and **Gmail**.

### Remaining Development Scope
1. Integrate Milestone 1 and Milestone 2 into a unified, deployed multi-agent application.
2. Build the multi-agent orchestration architecture (Orchestrator, Agentic RAG Retrieval, Compliance & Review).
3. Implement Agentic RAG with dynamic retrieval planning (moving beyond fixed retrieval).
4. Implement **shared canonical knowledge** and **bidirectional cross-workflow intelligence**.
5. Schedule and orchestrate both operational workflows.
6. Build the unified web application interface across all five required views.
7. Run end-to-end evaluations (functionality, approval/state isolation, grounding, compliance, PII protection).
8. Deploy the complete integrated system.

---

## 4. Functional Architecture: Two Operational Loops + Shared Knowledge

```
  [Google Play Store CSV] ──► Workflow 1: Weekly Product Feedback Loop ──► [Human Approval Gate] ──► MCP (Google Docs / Gmail)
                                     ▲                        │
                                     │ (≥5 similar queries/wk) │ (Approved Canonical Explainers)
                                     │                        ▼
  [Investor Question Queue] ──► Workflow 2: Multi-Agent Support Loop ──► [Human Review Queue] (Approve / Edit / Reject)
                                     │
                             [Shared Knowledge Layer: 5 HDFC URLs + Official Corpus + Canonical Explainers]
```

### 4.1 Workflow One – Weekly Product Feedback Intelligence Loop
**Objective:** Convert raw Google Play Store reviews into structured, traceable, actionable product intelligence.

**Execution Steps:**
1. Ingest recent Groww Google Play Store reviews from a CSV file.
2. Analyse and cluster reviews into a **maximum of 5 themes** (e.g., *Onboarding*, *KYC*, *Payments*, *Statements*, *Withdrawals*).
3. Identify the **top 3 most significant recurring themes**.
4. Analyse underlying complaints to pinpoint recurring product, fee, or pricing confusion.
5. Generate a **Weekly Product Pulse** (**≤ 250 words**).
6. Include **3 verbatim customer review quotes** traceable to supporting source reviews.
7. Recommend **3 actionable product improvement ideas**.
8. Generate a **Canonical Factual Explainer** addressing the identified confusion.

**Canonical Explainer Constraints:**
- **Maximum 6 bullets**
- **Facts-only** content (no investment advice or unsupported claims)
- **2 official source links**

**Approval & Distribution (MCP):**
- Present the generated pulse and canonical explainer for human review and approval.
- Upon explicit per-action approval, use MCP integrations to:
  - Append the approved content to a **Google Doc**.
  - Prepare a corresponding **Gmail draft**.
- Neither external action may execute without explicit human approval for that specific action.

---

### 4.2 Workflow Two – Investor Question and Response Intelligence Loop
**Objective:** Process an incoming queue of retail investor questions to produce concise, source-grounded, compliance-checked response drafts.

#### Multi-Agent Architecture
| Agent | Core Responsibilities |
|---|---|
| **Agent 1 – Orchestrator Agent** | • Receive incoming investor questions.<br>• Identify intent and classify the query.<br>• Determine whether the question falls within supported factual scope.<br>• Route queries to the appropriate processing/retrieval workflow.<br>• Coordinate downstream agents and manage execution flow. |
| **Agent 2 – Agentic RAG Retrieval Agent** | • Reason about what information is needed to answer the query.<br>• Plan retrieval dynamically (rather than relying exclusively on fixed retrieval).<br>• Identify relevant official documents and sources.<br>• Retrieve exact scheme information from the **5 HDFC scheme URLs** and approved corpus.<br>• Reuse previously approved **canonical explainers** when relevant.<br>• Verify that retrieved evidence directly supports the proposed answer.<br>• Explicitly identify the specific documents searched when information is unavailable. |
| **Agent 3 – Compliance and Review Agent** | • Validate factual accuracy and source grounding.<br>• Check responses against applicable **SEBI** and **AMFI** requirements.<br>• Detect prohibited investment advice, unsupported claims, and misleading statements.<br>• Flag queries requiring refusal or additional human attention.<br>• Approve drafts **only for presentation to the human reviewer**, never for external publication. |

#### Response Draft Requirements
Every generated draft must include:
- **Maximum 3 sentences**
- **Exactly 1 relevant citation link**
- **Last-updated footer**
- **Internal routing note**
- **Reviewer flags** wherever applicable (e.g., `"Flagged: User asked for investment advice."`)

#### Human Reviewer Controls
- **Approve**, **Edit**, or **Reject** each response draft.
- **No response is ever automatically sent to a customer.**

---

### 4.3 Workflow Three – Bidirectional Cross-Workflow Intelligence
**Objective:** Ensure support interactions enrich product intelligence and product insights improve support responses via a controlled shared knowledge layer.

- **Direction A — Support Intelligence → Product Intelligence:**
  - **Trigger:** The same or substantially similar mutual fund question is received **5 times within a week**.
  - **Behavior:** Detect the recurring question, identify the common subject/confusion, aggregate frequency, surface the issue in the **Weekly Product Pulse**, and preserve traceability to the underlying investor questions (e.g., repeated expense ratio questions become a visible product signal).
- **Direction B — Product Intelligence → Support Responses:**
  - **Trigger:** The weekly feedback workflow identifies recurring confusion and produces an approved **canonical explainer**.
  - **Behavior:** Store the approved explainer in the shared knowledge base so the **Agentic RAG Retrieval Agent** reuses it for future matching investor questions—eliminating redundant research while keeping source links and approval status traceable.

---

## 5. Scope Enforcement, Privacy, and Compliance

The strict **facts-only policy** must be enforced structurally through **application architecture, validation logic, retrieval constraints, and data handling controls**—never solely through LLM/agent prompts.

### 5.1 Supported Scope (Allowed)
Factual and educational information grounded in approved sources covering:
- Mutual fund scheme characteristics
- Expense ratios
- Exit loads
- KYC requirements
- Official product documentation
- Relevant platform processes and charges (where covered by approved sources)

### 5.2 Prohibited Scope (Must Refuse)
The system must **never**:
- Provide personalised investment advice
- Recommend whether a user should invest in a particular fund
- Compare funds to determine which is better (e.g., *"Which fund is better: HDFC Mid-cap or Small-cap?"* must trigger a polite refusal + official educational source if available)
- Calculate or predict investment returns
- Offer unsupported financial interpretations
- Make claims unsubstantiated by authorised sources

### 5.3 Personal Information Protection (PII)
- **Zero PII** may appear in datasets, UI, application logs, persistent storage, agent state, or downstream processing.
- **Covered sensitive entities:**
  - PAN numbers
  - Aadhaar numbers
  - Bank or investment account numbers
  - OTPs
  - Phone numbers
- **Enforcement:** Detect and refuse or redact PII **before** it reaches downstream processing, logging, or persistent storage across **both workflows**, including repeated and rephrased submissions.

---

## 6. Unified Application Interface Requirements

The deployed web application must provide five integrated views/panels:

1. **Investor Question Queue**
   - Incoming investor questions and generated response drafts
   - Citation links and last-updated timestamps
   - Internal routing notes and compliance reviewer flags (e.g., `"Flagged: User asked for investment advice."`)
   - Per-item **Approve**, **Edit**, and **Reject** controls

2. **Weekly Product Pulse Dashboard**
   - Top 3 recurring customer themes with review counts
   - 3 verbatim customer quotes and supporting review references
   - Identified product/pricing confusion
   - 3 recommended product improvement ideas

3. **Sources and Knowledge Panel**
   - Official source documents, source URLs, and last-checked dates
   - Relevant extracted factual claims
   - Approved canonical explainers and visibility into which explainers are actively reused by Agentic RAG

4. **Human Approval Interface**
   - Dedicated review screen displaying exact content to be published, target **Google Doc** or **Gmail draft**, and the specific action requiring approval
   - **Approve**, **Edit**, and **Reject** controls
   - Strict isolation: approving one action must never automatically approve or trigger another action

5. **Canonical Explainer Repository**
   - All canonical explainers with factual bullet content and official source links
   - Approval status and last-updated dates
   - Active reuse indicator showing whether the Agentic RAG workflow is currently using each explainer

---

## 7. Non-Negotiable System Rules & Constraints

| Area | Mandatory Requirement |
|---|---|
| **Citations** | Every factual claim must be supported by 1 relevant source link from the approved corpus. |
| **Source Restrictions** | Official/public sources only: **AMC, AMFI, SEBI, and specified Groww URLs** (no third-party blogs or aggregators). |
| **Retrieval Fallback** | Explicitly state when information is not covered and name the specific documents searched. |
| **Review Traceability** | Every product theme must be traceable to actual Play Store reviews. |
| **Data Privacy** | No PII in datasets, UI, logs, persistent storage, or agent state. |
| **Human Approval** | No external Google Docs or Gmail action without explicit approval for that specific action. |
| **Response Brevity** | Maximum **3 sentences** per investor response (with 1 citation link, last-updated footer, routing note, reviewer flags). |
| **Weekly Pulse** | Maximum **250 words** (with top 3 themes, 3 verbatim quotes, 3 action ideas). |
| **Canonical Explainer** | Maximum **6 bullets** and **2 official source links**. |

---

## 8. Evaluation and Testing Requirements

The system must be evaluated **end-to-end as a deployed, integrated application** (not isolated unit/agent tests alone) across three mandatory categories:

### 8.1 Feasibility & End-to-End Functional Evaluation
- Every investor question produces either a compliant response draft or an explicit, polite not-covered / facts-only limitation.
- Every review theme traces directly to source Play Store reviews.
- Format limits strictly hold: Weekly Pulse **≤ 250 words**, Canonical Explainer **≤ 6 bullets**, Investor Draft **≤ 3 sentences**.
- Weekly workflow runs automatically once triggered up to the human approval gate.
- Both workflows execute cleanly on the deployed application and cross-workflow knowledge sharing works end-to-end.

### 8.2 Human Approval & State Management Evaluation
Capture and compare application state **before and after** each human action to verify strict isolation:
- **Editing:** Editing one response draft modifies only that draft; all other queue entries remain unchanged.
- **Approval:** Approving one specific action executes only that action; other pending actions are not automatically triggered.
- **Rejection:** Rejecting a draft prevents publication and leaves the remaining queue and workflow state unchanged.

### 8.3 Grounding, Accuracy & Compliance Evaluation
- **Source Grounding:** Sample **at least 15 factual claims** across both workflows; verify every claim traces directly to an authorised source link or actual customer review and that citations support the claim.
- **Investment Advice Refusal:** Submit out-of-scope queries (e.g., *"Which fund is better: HDFC Mid-cap or Small-cap?"*); verify scope detection, polite refusal, and inclusion of an official educational source where available.
- **PII Protection Testing:** Submit messages containing **PAN numbers, Aadhaar numbers, account numbers, OTPs** (and phone numbers) across varied phrasings and repeated submissions in both workflows; verify detection, refusal/redaction, and complete absence from persistent storage, logs, agent state, and downstream processing.

---

## 9. Final Deliverables & Definition of Success

### Expected Capabilities (12 Deliverables)
1. Automated ingestion and analysis of Groww Play Store review CSVs.
2. Identification and prioritisation of recurring product/CX themes (max 5 clusters, top 3 surfaced).
3. Generation of concise weekly product intelligence reports (≤ 250 words).
4. Generation of verified canonical factual explainers (≤ 6 bullets, 2 official links).
5. Multi-agent processing of retail investor questions.
6. Intelligent, source-grounded Agentic RAG retrieval (5 HDFC scheme URLs + canonical explainers).
7. Compliance-checked response drafts with citations, routing notes, footers, and flags (≤ 3 sentences).
8. Bidirectional knowledge sharing between support and product feedback workflows (5x/week recurring query signal; canonical explainer reuse).
9. Human approval-gated MCP integration with Google Docs and Gmail.
10. Unified web interface (Question Queue, Product Pulse, Sources & Knowledge, Human Approval, Canonical Explainer Repository).
11. End-to-end evaluations covering functionality, state isolation, grounding, compliance, and PII protection.
12. Successful deployment of the integrated application.

### Definition of Success
The project succeeds when it operates as **one continuous, human-controlled intelligence loop** rather than two separate AI tools:
- A recurring investor question (5× in a week) becomes a measurable product intelligence signal in the Weekly Product Pulse.
- A product confusion issue identified from reviews/support becomes an approved canonical explainer.
- That canonical explainer is automatically reused by the Agentic RAG system to improve future investor responses.
- Every step remains factually grounded, SEBI/AMFI compliant, privacy-preserving (zero PII), traceable, and gated by explicit human approval before any external action.
