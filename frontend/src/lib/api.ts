import type {
  ApprovalAction,
  CanonicalExplainer,
  CorpusRefreshResult,
  DraftEditPayload,
  HealthResponse,
  InvestorQuestion,
  PlayStoreReview,
  RecurringSignal,
  ResponseDraft,
  ReviewIngestResult,
  SourceSummary,
  WeeklyPulseDetail,
  WeeklyPulseRunResult,
} from "@/types/nexusiq";

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  status: number;
  code?: string;

  constructor(message: string, status: number, code?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

async function apiRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      ...(init?.body instanceof FormData
        ? {}
        : { "Content-Type": "application/json" }),
      ...(init?.headers ?? {}),
    },
    cache: "no-store",
  });

  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    let code: string | undefined;
    try {
      const errJson = (await response.json()) as {
        detail?: string;
        status?: string;
      };
      if (typeof errJson.detail === "string" && errJson.detail.trim()) {
        message = errJson.detail;
      }
      if (typeof errJson.status === "string") {
        code = errJson.status;
      }
    } catch {
      // Fall back to HTTP status text when response is not JSON.
    }
    throw new ApiError(message, response.status, code);
  }

  return (await response.json()) as T;
}

export function fetchHealth(): Promise<HealthResponse> {
  return apiRequest<HealthResponse>("/api/health");
}

export function fetchQuestions(reviewStatus?: string): Promise<InvestorQuestion[]> {
  const params = new URLSearchParams();
  if (reviewStatus && reviewStatus !== "all") {
    params.set("review_status", reviewStatus);
  }
  const suffix = params.toString() ? `?${params.toString()}` : "";
  return apiRequest<InvestorQuestion[]>(`/api/questions${suffix}`);
}

export function submitQuestion(question: string): Promise<InvestorQuestion> {
  return apiRequest<InvestorQuestion>("/api/questions", {
    method: "POST",
    body: JSON.stringify({ question }),
  });
}

export function editDraft(
  draftId: string,
  payload: DraftEditPayload
): Promise<ResponseDraft> {
  return apiRequest<ResponseDraft>(`/api/drafts/${draftId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function approveDraft(draftId: string): Promise<ResponseDraft> {
  return apiRequest<ResponseDraft>(`/api/drafts/${draftId}/approve`, {
    method: "POST",
  });
}

export function rejectDraft(draftId: string): Promise<ResponseDraft> {
  return apiRequest<ResponseDraft>(`/api/drafts/${draftId}/reject`, {
    method: "POST",
  });
}

export function ingestReviewsCsv(
  file: File,
  batchId?: string
): Promise<ReviewIngestResult> {
  const form = new FormData();
  form.append("file", file);
  if (batchId && batchId.trim()) {
    form.append("batch_id", batchId.trim());
  }
  return apiRequest<ReviewIngestResult>("/api/reviews/ingest-csv", {
    method: "POST",
    body: form,
  });
}

export function runWeeklyPulse(batchId?: string): Promise<WeeklyPulseRunResult> {
  return apiRequest<WeeklyPulseRunResult>("/api/workflows/weekly-pulse/run", {
    method: "POST",
    body: JSON.stringify(batchId && batchId.trim() ? { batch_id: batchId.trim() } : {}),
  });
}

export function fetchLatestPulse(): Promise<WeeklyPulseDetail> {
  return apiRequest<WeeklyPulseDetail>("/api/pulses/latest");
}

export function fetchReviewById(reviewId: string): Promise<PlayStoreReview> {
  return apiRequest<PlayStoreReview>(`/api/reviews/${reviewId}`);
}

export function fetchSignals(surfacedOnly = false): Promise<RecurringSignal[]> {
  const suffix = surfacedOnly ? "?surfaced_only=true" : "";
  return apiRequest<RecurringSignal[]>(`/api/workflows/signals${suffix}`);
}

export function fetchSources(): Promise<SourceSummary[]> {
  return apiRequest<SourceSummary[]>("/api/sources");
}

export function refreshSources(): Promise<CorpusRefreshResult> {
  return apiRequest<CorpusRefreshResult>("/api/sources/refresh", {
    method: "POST",
  });
}

export function fetchApprovals(statusFilter?: string): Promise<ApprovalAction[]> {
  if (statusFilter === "pending") {
    return apiRequest<ApprovalAction[]>("/api/approvals/pending");
  }
  const suffix =
    statusFilter && statusFilter !== "all"
      ? `?status=${encodeURIComponent(statusFilter)}`
      : "";
  return apiRequest<ApprovalAction[]>(`/api/approvals${suffix}`);
}

export function editApprovalAction(
  actionId: string,
  payload: {
    target_ref?: string;
    payload_snapshot?: Record<string, unknown>;
  }
): Promise<ApprovalAction> {
  return apiRequest<ApprovalAction>(`/api/approvals/${actionId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function approveApprovalAction(
  actionId: string,
  contentHash: string
): Promise<ApprovalAction> {
  return apiRequest<ApprovalAction>(`/api/approvals/${actionId}/approve`, {
    method: "POST",
    body: JSON.stringify({ content_hash: contentHash }),
  });
}

export function retryApprovalAction(
  actionId: string,
  contentHash: string
): Promise<ApprovalAction> {
  return apiRequest<ApprovalAction>(`/api/approvals/${actionId}/retry`, {
    method: "POST",
    body: JSON.stringify({ content_hash: contentHash }),
  });
}

export function rejectApprovalAction(actionId: string): Promise<ApprovalAction> {
  return apiRequest<ApprovalAction>(`/api/approvals/${actionId}/reject`, {
    method: "POST",
  });
}

export function fetchExplainers(approvalStatus?: string): Promise<CanonicalExplainer[]> {
  const suffix =
    approvalStatus && approvalStatus !== "all"
      ? `?approval_status=${encodeURIComponent(approvalStatus)}`
      : "";
  return apiRequest<CanonicalExplainer[]>(`/api/explainers${suffix}`);
}

export function approveExplainer(
  explainerId: string,
  actor = "human_reviewer"
): Promise<CanonicalExplainer> {
  return apiRequest<CanonicalExplainer>(`/api/explainers/${explainerId}/approve`, {
    method: "POST",
    body: JSON.stringify({ actor }),
  });
}

export function rejectExplainer(
  explainerId: string,
  actor = "human_reviewer"
): Promise<CanonicalExplainer> {
  return apiRequest<CanonicalExplainer>(`/api/explainers/${explainerId}/reject`, {
    method: "POST",
    body: JSON.stringify({ actor }),
  });
}
