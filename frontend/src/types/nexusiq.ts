export type ViewId =
  | "question-queue"
  | "weekly-pulse"
  | "sources-knowledge"
  | "human-approval"
  | "canonical-explainers";

export interface HealthResponse {
  status: string;
  service: string;
  environment: string;
  constraints: {
    max_draft_sentences: number;
    draft_citation_count: number;
    max_pulse_words: number;
    max_explainer_bullets: number;
    explainer_link_count: number;
    recurring_query_threshold: number;
    recurring_window_days: number;
  };
  allowlist_summary: {
    allowed_domains_count: number;
    hdfc_schemes_count: number;
    amfi_sources_count: number;
    sebi_sources_count: number;
    groww_sources_count: number;
  };
}

export interface ResponseDraft {
  id: string;
  question_id: string;
  draft_text: string;
  citation_url: string | null;
  last_updated: string;
  routing_note: string;
  reviewer_flags: string[];
  reused_explainer_id: string | null;
  searched_docs: string[];
  review_status: string;
  updated_at: string;
}

export interface InvestorQuestion {
  id: string;
  question_redacted: string;
  pii_detected: boolean;
  intent: string | null;
  received_at: string;
  status: string;
  draft: ResponseDraft | null;
}

export interface DraftEditPayload {
  draft_text: string;
  citation_url?: string | null;
  routing_note?: string | null;
}

export interface PlayStoreReview {
  id: string;
  content_redacted: string;
  rating: number;
  review_date: string;
  app_version: string | null;
  thumbs_up_count: number;
  batch_id: string;
}

export interface ReviewIngestResult {
  batch_id: string;
  ingested_count: number;
  pii_redacted_count: number;
  duplicates_skipped: number;
}

export interface ReviewTheme {
  id: string;
  pulse_id: string;
  theme_name: string;
  review_count: number;
  is_top_3: boolean;
  confusion_summary: string;
  supporting_review_ids: string[];
}

export interface VerbatimQuote {
  review_id: string;
  quote: string;
  theme?: string;
}

export interface RecurringSignal {
  id: string;
  canonical_topic: string;
  scheme_name: string | null;
  intent: string | null;
  window_start: string;
  window_end: string;
  occurrence_count: number;
  question_ids: string[];
  surfaced_for_pulse: boolean;
  surfaced_in_pulse_id: string | null;
}

export interface CanonicalExplainerSummary {
  id: string;
  pulse_id: string | null;
  title: string;
  bullets: string[];
  official_links: string[];
  approval_status: string;
  last_updated: string;
  reuse_count: number;
}

export interface ApprovalAction {
  id: string;
  entity_type: string;
  entity_id: string;
  action_type: "google_doc_append" | "gmail_draft" | string;
  target_ref: string;
  payload_snapshot: Record<string, unknown>;
  content_hash: string;
  status: "pending" | "executing" | "executed" | "failed" | "rejected" | string;
  error_message: string | null;
  created_at: string;
  executed_at: string | null;
}

export interface WeeklyPulseDetail {
  id: string;
  week_start: string;
  week_end: string;
  pulse_markdown: string;
  verbatim_quotes: VerbatimQuote[];
  action_ideas: string[];
  recurring_signal_ids: string[];
  surfaced_signals: RecurringSignal[];
  status: string;
  created_at: string;
  themes: ReviewTheme[];
  explainer: CanonicalExplainerSummary | null;
  approval_actions: ApprovalAction[];
}

export interface WeeklyPulseRunResult extends WeeklyPulseDetail {
  raw_review_count: number;
  unique_review_count: number;
  is_sparse: boolean;
}

export interface SourceSummary {
  id: string;
  url: string;
  publisher: string;
  scheme_name: string | null;
  doc_type: string;
  fetch_status: string;
  last_checked_at: string | null;
  extracted_claims: string[];
  chunk_count: number;
}

export interface CorpusRefreshResult {
  total_sources: number;
  succeeded: number;
  failed: number;
}

export interface CanonicalExplainer {
  id: string;
  pulse_id: string | null;
  title: string;
  bullets: string[];
  official_links: string[];
  approval_status: string;
  needs_reverification: boolean;
  last_updated: string;
  reuse_count: number;
  approved_at: string | null;
  approved_by: string | null;
  is_active_in_rag: boolean;
}
