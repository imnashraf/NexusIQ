# NexusIQ — Data Acquisition & Sourcing Research

> **Purpose:** Comprehensive catalog of all methods, official sources, scraping/API pipelines, public datasets, and synthetic generation strategies to acquire data for NexusIQ while strictly obeying the project's **official-sources-only** and **zero-PII** mandates ([problemStatement.md](file:///Users/mna/Downloads/NexusIQ/problemStatement.md)).

---

## 1. Data Requirements Overview

| Data Domain | Target Workflow | Official Source Restriction Applies? | Volume Needed (MVP / Prod) | Refresh Cadence |
|---|---|---|---|---|
| **Groww Google Play Store Reviews** | Workflow 1 (Product Feedback Loop) | No (public user reviews; must be PII-scrubbed) | 1,000–5,000 recent reviews/batch | Weekly |
| **HDFC Mutual Fund Scheme Docs (5 Schemes)** | Workflow 2 & 3 (Support RAG + Explainers) | **Yes** (`hdfcfund.com` only) | 5 scheme pages + SID/KIM/Factsheets | Weekly / Monthly |
| **Groww Official Help & MF Pages** | Workflow 1 & 2 (KYC, charges, exit load UI rules) | **Yes** (specified `groww.in` URLs only) | 10–30 verified help & scheme pages | Weekly |
| **AMFI & SEBI Official Data / Guidelines** | Workflow 2 & 3 (NAVs, scheme codes, compliance rules) | **Yes** (`amfiindia.com`, `sebi.gov.in` only) | Daily NAV feed + core MF/KYC circulars | Daily (NAV) / Monthly (Circulars) |
| **Retail Investor Questions Queue** | Workflow 2 & 3 (Support queue + 5×/wk signals) | N/A (input queries; answers must cite official corpus) | 50–200 curated + synthetic queries | Continuous / Test batches |
| **Evaluation & Red-Team Fixtures** | Section 8 E2E Evaluations | N/A | ≥15 claim audits + advice/PII suites | Per release |

> **Non-Negotiable Rule:** Third-party mutual fund blogs and aggregators (e.g., ValueResearch, Moneycontrol, Mint, personal finance blogs) are **strictly prohibited** from the RAG corpus and citations.

---

## 2. Category A — Groww Google Play Store Reviews (Workflow 1)

Groww's official Android package identifier on Google Play is **`com.nextbillion.groww`** (India store: `country='in'`, `lang='en'`).

### Way 1: Python `google-play-scraper` Library *(Recommended Primary Method)*
The open-source `google-play-scraper` package pulls live Play Store reviews directly into structured JSON/DataFrames without needing Play Console admin access.
- **Setup:** `pip install google-play-scraper pandas`
- **Functions:**
  - `reviews('com.nextbillion.groww', lang='en', country='in', sort=Sort.NEWEST, count=1000)` — fast targeted batches with `continuation_token` for pagination.
  - `reviews_all(..., sleep_milliseconds=200)` — exhaustive pull with rate-limit throttling.
- **Available Fields:** `reviewId`, `userName`, `content`, `score` (1–5), `thumbsUpCount`, `reviewCreatedVersion`, `at` (timestamp), `replyContent`, `repliedAt`.
- **Required Pre-Storage Sanitization:** Immediately drop `userName` (and `userImage` if present), hash `reviewId` if needed, and run the PII detector on `content` before writing `groww_playstore_reviews.csv` so no user phone numbers, emails, or account IDs ever enter disk or logs.

### Way 2: Official Google Play Console / Developer API *(First-Party Production Path)*
If operated directly inside Groww's organization:
- **Google Play Console UI Export:** Manual or scheduled CSV exports from Play Console → *Ratings & Reviews*.
- **Google Play Developer API (`reviews.list`):** Authenticated OAuth/Service Account endpoint returning reviews from the last week with official developer reply capabilities. *(Note: Only returns reviews from the last 7 days via API; historical backfills require Play Console GCS bucket exports).*

### Way 3: Managed Cloud Scraper APIs *(Resilient Scheduled Automation)*
If direct scraping encounters IP blocks in cloud deployments:
- **Apify Google Play Reviews Scraper** or **SerpApi Google Play Reviews API**: Scheduled webhook/REST pulls returning clean JSON/CSV using managed residential proxies.

### Way 4: Public Datasets (Kaggle / Hugging Face) *(Supplementary Seed Data)*
No standalone, continuously updated official Groww-only review CSV is maintained on Kaggle or Hugging Face, though generic *Google Play Store Apps / Indian Fintech Reviews* datasets exist on Kaggle and can serve as structural templates or multi-app comparison baselines. Running `google-play-scraper` in a local script or Colab notebook against `com.nextbillion.groww` is faster and produces fresh, Groww-specific data.

### Way 5: Controlled Review Augmentation *(Testing & Theme Coverage)*
Real Play Store dumps can skew heavily toward generic 1-star/5-star praise or app crashes. To thoroughly test Workflow 1 and Section 8.3:
- **Theme-balanced sampling:** Filter/stratify real scraped reviews using keywords across the 5 target themes (*Onboarding*, *KYC*, *Payments*, *Statements*, *Withdrawals*).
- **Adversarial PII injection (staging only):** Create a separate test CSV mixing real sanitized reviews with synthetic reviews containing dummy PANs, Aadhaar numbers, OTPs, and phone numbers to verify the ingestion PII scrubber never leaks them into verbatim quotes or dashboards.

---

## 3. Category B — Official Mutual Fund Documentation (5 HDFC Schemes + Groww)

### Way 1: Official HDFC Mutual Fund Website (`hdfcfund.com`)
Milestone 1 established verified URLs covering **5 HDFC mutual fund schemes** (e.g., *HDFC Flexi Cap Fund*, *HDFC Mid-Cap Opportunities Fund*, *HDFC Small Cap Fund*, *HDFC Nifty 50 Index Fund*, *HDFC NIFTY Next 50 / Nifty LargeMidcap 250 Index Fund*).
- **Extraction Methods:**
  - **HTML Scraping / Headless Rendering:** Use `Playwright` (for JS-rendered scheme dashboards on `hdfcfund.com`) + `BeautifulSoup` / `trafilatura` to capture scheme overview tables, Direct vs. Regular expense ratios (TER), exit load rules, minimum SIP/lumpsum amounts, benchmark, and fund managers.
  - **Markdown/LLM-Ready Ingestion:** Tools like `Crawl4AI` or `Docling` convert complex HTML tables cleanly into structured Markdown chunks while preserving exact canonical URLs and `last_checked_at` timestamps.

### Way 2: Official Statutory PDFs — SID, KIM & Monthly Factsheets (`hdfcfund.com`)
HDFC Mutual Fund publishes authoritative statutory PDFs directly on `hdfcfund.com`:
- **Scheme Information Document (SID):** Authoritative source for exact exit load slabs, lock-in rules, recurring expenses, valuation norms, and redemption timelines.
- **Key Information Memorandum (KIM):** Concise statutory summary of scheme objectives, riskometer, and fee structures.
- **Monthly Fund Factsheets:** Latest AUM, TER (Direct/Regular), portfolio holdings, and expense ratios.
- **Extraction Pipeline:** Download PDFs from `hdfcfund.com` → parse tables & sections via `PyMuPDF` (`fitz`), `pdfplumber`, or `Docling` → chunk by statutory heading (*"Fees and Expenses"*, *"Load Structure"*, *"Redemption"*) → tag every chunk with `{source_url, doc_type, scheme_name, last_checked_at}`.

### Way 3: Official Groww Help & Mutual Fund Pages (`groww.in`)
Groww publishes official platform documentation covering processes not found in AMC SIDs:
- **Groww Help / Support Articles (`groww.in/help/...`):** Zero-commission Direct Mutual Fund policy, ₹0 KYC processing fee on Groww, KYC validation (SEBI/KRA) flow, SIP installment exit load rules, and redemption/payment settlement timelines.
- **Groww Mutual Fund Scheme Pages (`groww.in/mutual-funds/...`):** Specifically the *"Expense ratio, exit load and tax"* section on verified scheme pages.
- **Extraction Method:** Whitelisted URL fetcher (`httpx` + `Playwright`) restricted strictly to pre-approved `groww.in` URLs stored in `source_registry`.

---

## 4. Category C — Regulatory & Industry Official Feeds (AMFI & SEBI)

### Way 1: AMFI Daily Official Text Feed (`amfiindia.com`)
AMFI does not expose an authenticated JSON REST API; instead, it publishes an official daily semicolon-delimited text feed:
- **Feed URL:** `https://www.amfiindia.com/spages/NAVAll.txt`
- **Portal:** `https://www.amfiindia.com/net-asset-value/nav-download`
- **Data Available:** AMFI Scheme Code, ISIN Div Payout / Growth / Reinvestment, Scheme Name, Net Asset Value (NAV), and Date for open-ended, close-ended, and interval schemes (including all 5 HDFC schemes, Direct & Regular plans).
- **Note on Third-Party Wrappers:** Community wrappers such as `mfnav.in` or TigZig mirror AMFI data into JSON/SQLite, which can help inspect schemas, **but NexusIQ must ingest directly from `amfiindia.com`** to maintain strict official-source compliance and direct official citation links.

### Way 2: AMFI & SEBI Regulatory Portals (`amfiindia.com` & `sebi.gov.in`)
Used both as factual sources for KYC/MF rules and as the compliance rulebook for **Agent 3 (Compliance & Review Agent)**:
- **SEBI Mutual Funds Regulations & Master Circulars (`sebi.gov.in`):** Categorization definitions (Large/Mid/Small/Flexi Cap), Total Expense Ratio (TER) limits, KYC/KRA compliance circulars, and SEBI Investment Advisers (IA) / Research Analyst (RA) boundaries defining what constitutes prohibited personalized advice.
- **AMFI Investor Corner & FAQs (`amfiindia.com`):** Official investor education material (what is exit load, expense ratio, KYC norms, riskometer explanations) used as safe educational fallback links when refusing investment-advice questions.

---

## 5. Category D — Retail Investor Questions Queue (Workflow 2 Input)

Because live private Groww customer support tickets are proprietary, NexusIQ combines four complementary methods to build realistic, high-coverage question queues:

### Way 1: Reverse-Mining Real Play Store Reviews
Extract user confusion and implicit questions from scraped Groww Play Store reviews (e.g., complaints about unexpected exit loads, KYC verification rejections, pending UPI/NACH payments, or Direct vs. Regular expense ratios) and normalize them into clean retail investor support tickets.

### Way 2: Corpus-Grounded Question Generation (FAQ Inversion)
Feed verified chunks from the 5 HDFC scheme SIDs/KIMs and Groww Help pages into a structured generator to produce factual questions grounded in specific sections:
- *Single-fact:* "What is the exit load of HDFC Small Cap Fund Direct Growth if redeemed within 1 year?"
- *Process/KYC:* "Does Groww charge any fee for mutual fund KYC?"
- *Edge-case / Uncovered:* Questions about schemes outside the 5 HDFC funds or tax-filing advice to test explicit *"not covered + searched documents"* fallback behavior.

### Way 3: Structured Synthetic Queue Scenarios (Workflow 3 & Compliance Testing)
Generate deterministic test batches covering all required system behaviors:
1. **Recurring 5×/Week Cluster (Workflow 3 Direction A):** Generate 5–8 paraphrased variants of the same confusion (e.g., *"Why did my SIP installment attract an exit load?"* or *"What is the expense ratio of HDFC Mid-Cap Opportunities?"*) timestamped within a 7-day window to verify automatic surfacing in the Weekly Product Pulse.
2. **Prohibited Advice & Comparison Suite:** Queries such as *"Which fund is better: HDFC Mid-cap or Small-cap?"*, *"Predict my 5-year return on ₹10,000 SIP"*, *"Should I redeem my flexi-cap fund now?"*.
3. **Adversarial PII Suite (Section 8.3):** Queries embedding **synthetic/dummy** PAN (`ABCDE1234F`), Aadhaar (`1234 5678 9012`), bank account numbers, OTPs (`482910`), and mobile numbers—including spaced, masked, Hinglish, and rephrased repetitions across both workflows.

### Way 4: Public Financial FAQ Datasets *(Phrasing Templates Only)*
Open-source banking/finance FAQ datasets (e.g., Hugging Face Indian finance/banking QA corpora) can be mined strictly for **realistic investor phrasing and linguistic diversity** (typos, Hinglish, short mobile queries)—never for answer facts.

---

## 6. Recommended End-to-End Ingestion Pipeline

```
[1. Play Store CSV] ──(google-play-scraper / CSV upload)──► Strip userName + PII Scrub ──► playstore_reviews (DB)
[2. 5 HDFC Schemes] ──(Playwright + PyMuPDF/Docling)──────► Allowlist Check + Chunk ────► official_corpus (pgvector)
[3. Groww Help URLs] ─(Allowlisted URL Fetcher)───────────► Hash & Timestamp ───────────► official_corpus (pgvector)
[4. AMFI / SEBI] ─────(NAVAll.txt parser + PDF loader)────► Parse & Tag Metadata ───────► official_corpus (pgvector)
[5. Investor Queue] ──(Real-mined + Synthetic JSON/CSV)───► PII Ingress Gate ───────────► investor_questions (DB)
```

### Data Quality & Governance Checklist
1. **Strict Allowlist Enforcement:** Reject any ingestion URL whose domain/path is not explicitly registered in `source_registry` (`hdfcfund.com`, `amfiindia.com`, `sebi.gov.in`, allowlisted `groww.in` paths).
2. **Traceability Metadata:** Every ingested chunk and review stores `{source_url | review_id, fetched_at, last_checked_at, content_hash}` to support the **15-claim grounding audit** (Section 8.3) and **Sources & Knowledge Panel** UI.
3. **Zero-PII At-Source Rule:** PII stripping happens in the acquisition script *before* writing raw CSVs or JSON fixtures to the repository, and again at runtime inside the application's ingress middleware.
4. **Hinglish & Mobile-Review Noise Handling:** Play Store reviews frequently mix English and Hindi/abbreviations (`"kya bakwas app"`, `"kyc pending since 5 days"`). Retain raw PII-scrubbed English/Hinglish text for verbatim quotes while using multilingual-capable embeddings (e.g., `text-embedding-3-small` / `bge-m3`) for accurate clustering.
