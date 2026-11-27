"use client";

import { FormEvent, useId, useState } from "react";
import { ApiError, approveDraft, editDraft, rejectDraft, submitQuestion } from "@/lib/api";
import type { InvestorQuestion, ResponseDraft } from "@/types/nexusiq";

interface InvestorQuestionQueueProps {
  questions: InvestorQuestion[];
  statusFilter: string;
  onStatusFilterChange: (nextStatus: string) => void;
  onRefresh: () => Promise<void>;
  onAnnounce: (message: string, isError?: boolean) => void;
}

const FILTER_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: "all", label: "All" },
  { value: "pending_review", label: "Pending Review" },
  { value: "edited", label: "Edited" },
  { value: "approved", label: "Approved" },
  { value: "rejected", label: "Rejected" },
];

const EDITABLE_STATUSES = new Set(["pending_review", "edited"]);

function statusBadgeClass(reviewStatus: string): string {
  if (reviewStatus === "approved") return "status-badge ok";
  if (reviewStatus === "rejected") return "status-badge danger";
  return "status-badge pending";
}

function estimateSentences(text: string): number {
  const cleaned = text.replace(/https?:\/\/\S+/g, "URL").replace(/\d+\.\d+/g, "NUM").trim();
  if (!cleaned) return 0;
  return cleaned
    .split(/[.!?]+(?:\s+|$)/)
    .map((part) => part.trim())
    .filter(Boolean).length;
}

export function InvestorQuestionQueue({
  questions,
  statusFilter,
  onStatusFilterChange,
  onRefresh,
  onAnnounce,
}: InvestorQuestionQueueProps) {
  const questionInputId = useId();
  const questionHintId = useId();
  const questionErrorId = useId();

  const [questionText, setQuestionText] = useState("");
  const [questionError, setQuestionError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const [editingDraftId, setEditingDraftId] = useState<string | null>(null);
  const [editDraftText, setEditDraftText] = useState("");
  const [editCitationUrl, setEditCitationUrl] = useState("");
  const [editRoutingNote, setEditRoutingNote] = useState("");
  const [editError, setEditError] = useState<string | null>(null);
  const [busyDraftId, setBusyDraftId] = useState<string | null>(null);

  async function handleSubmitQuestion(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = questionText.trim();
    if (trimmed.length < 3) {
      setQuestionError("Please enter at least 3 characters for the investor question.");
      return;
    }

    setQuestionError(null);
    setIsSubmitting(true);
    try {
      const created = await submitQuestion(trimmed);
      setQuestionText("");
      await onRefresh();
      onAnnounce(
        `Processed question (${created.intent ?? "general"}) and staged draft for human review.`
      );
    } catch (err: unknown) {
      const msg =
        err instanceof ApiError
          ? err.message
          : "Failed to process investor question.";
      setQuestionError(msg);
      onAnnounce(msg, true);
    } finally {
      setIsSubmitting(false);
    }
  }

  function startEditing(draft: ResponseDraft) {
    setEditingDraftId(draft.id);
    setEditDraftText(draft.draft_text);
    setEditCitationUrl(draft.citation_url ?? "");
    setEditRoutingNote(draft.routing_note);
    setEditError(null);
  }

  async function handleSaveEdit(event: FormEvent<HTMLFormElement>, draftId: string) {
    event.preventDefault();
    setEditError(null);
    setBusyDraftId(draftId);
    try {
      await editDraft(draftId, {
        draft_text: editDraftText.trim(),
        citation_url: editCitationUrl.trim() ? editCitationUrl.trim() : null,
        routing_note: editRoutingNote.trim() ? editRoutingNote.trim() : null,
      });
      setEditingDraftId(null);
      await onRefresh();
      onAnnounce("Saved isolated edit to response draft.");
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "Failed to save draft edit.";
      setEditError(msg);
      onAnnounce(msg, true);
    } finally {
      setBusyDraftId(null);
    }
  }

  async function handleDraftDecision(draftId: string, action: "approve" | "reject") {
    setBusyDraftId(draftId);
    try {
      if (action === "approve") {
        await approveDraft(draftId);
        onAnnounce("Approved response draft (human-reviewed, never auto-sent).");
      } else {
        await rejectDraft(draftId);
        onAnnounce("Rejected response draft without modifying sibling items.");
      }
      if (editingDraftId === draftId) {
        setEditingDraftId(null);
      }
      await onRefresh();
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : `Failed to ${action} draft.`;
      onAnnounce(msg, true);
    } finally {
      setBusyDraftId(null);
    }
  }

  return (
    <div className="view-stack">
      <section className="panel-card" aria-labelledby="submit-question-heading">
        <h2 id="submit-question-heading">Submit Retail Investor Question (Workflow 2)</h2>
        <form onSubmit={handleSubmitQuestion} className="stacked-form" noValidate>
          <div className="field-group">
            <label htmlFor={questionInputId}>
              Investor Question <span aria-hidden="true">*</span>
            </label>
            <span id={questionHintId} className="field-hint">
              Facts-only mutual fund, KYC, expense ratio, or exit load queries. Never enter
              PAN, Aadhaar, bank account numbers, OTPs, or phone numbers.
            </span>
            <textarea
              id={questionInputId}
              name="question"
              rows={3}
              required
              minLength={3}
              maxLength={2000}
              value={questionText}
              onChange={(e) => {
                setQuestionText(e.target.value);
                if (questionError) setQuestionError(null);
              }}
              aria-invalid={questionError ? "true" : undefined}
              aria-describedby={
                questionError ? `${questionHintId} ${questionErrorId}` : questionHintId
              }
              placeholder="e.g., What is the expense ratio and exit load of HDFC Mid-Cap Opportunities Direct Plan?"
            />
            {questionError ? (
              <p id={questionErrorId} className="field-error" role="alert">
                {questionError}
              </p>
            ) : null}
          </div>
          <div className="form-actions">
            <button type="submit" className="btn-primary" disabled={isSubmitting}>
              {isSubmitting ? "Running Agents 1–3…" : "Generate Compliance Draft"}
            </button>
          </div>
        </form>
      </section>

      <section className="panel-card" aria-labelledby="queue-list-heading">
        <div className="section-header-row">
          <h2 id="queue-list-heading">
            Human Review Queue ({questions.length})
          </h2>
          <button type="button" className="btn-secondary" onClick={() => void onRefresh()}>
            Refresh Queue
          </button>
        </div>

        <fieldset className="filter-fieldset">
          <legend>Filter by draft status</legend>
          <div className="radio-row">
            {FILTER_OPTIONS.map((opt) => (
              <label key={opt.value} className="radio-option">
                <input
                  type="radio"
                  name="draft-status-filter"
                  value={opt.value}
                  checked={statusFilter === opt.value}
                  onChange={() => onStatusFilterChange(opt.value)}
                />
                <span>{opt.label}</span>
              </label>
            ))}
          </div>
        </fieldset>

        {questions.length === 0 ? (
          <p className="muted-copy">
            No investor questions match the current filter. Submit a question above to run
            the 3-agent support workflow.
          </p>
        ) : (
          <ul className="card-list">
            {questions.map((item) => {
              const draft = item.draft;
              const isEditing = draft !== null && editingDraftId === draft.id;
              const isEditable =
                draft !== null && EDITABLE_STATUSES.has(draft.review_status);
              const isBusy = draft !== null && busyDraftId === draft.id;

              return (
                <li key={item.id} className="entity-card">
                  <div className="entity-header">
                    <div>
                      <span className="meta-pill">Intent: {item.intent ?? "unclassified"}</span>{" "}
                      <span className="meta-pill">
                        Received: {new Date(item.received_at).toLocaleString()}
                      </span>
                    </div>
                    {draft ? (
                      <span className={statusBadgeClass(draft.review_status)}>
                        {draft.review_status}
                      </span>
                    ) : null}
                  </div>

                  <p className="question-text">
                    <strong>Sanitized Question:</strong> {item.question_redacted}
                  </p>

                  {draft ? (
                    <div className="draft-box">
                      {isEditing ? (
                        <form
                          onSubmit={(e) => void handleSaveEdit(e, draft.id)}
                          className="stacked-form"
                        >
                          <div className="field-group">
                            <label htmlFor={`edit-text-${draft.id}`}>
                              Draft Response (max 3 sentences)
                            </label>
                            <textarea
                              id={`edit-text-${draft.id}`}
                              rows={3}
                              required
                              value={editDraftText}
                              onChange={(e) => setEditDraftText(e.target.value)}
                            />
                          </div>
                          <div className="field-group">
                            <label htmlFor={`edit-url-${draft.id}`}>
                              Official Citation URL (1 allowlisted URL)
                            </label>
                            <input
                              id={`edit-url-${draft.id}`}
                              type="url"
                              value={editCitationUrl}
                              onChange={(e) => setEditCitationUrl(e.target.value)}
                            />
                          </div>
                          <div className="field-group">
                            <label htmlFor={`edit-note-${draft.id}`}>
                              Internal Routing Note
                            </label>
                            <input
                              id={`edit-note-${draft.id}`}
                              type="text"
                              required
                              value={editRoutingNote}
                              onChange={(e) => setEditRoutingNote(e.target.value)}
                            />
                          </div>
                          {editError ? (
                            <p className="field-error" role="alert">
                              {editError}
                            </p>
                          ) : null}
                          <div className="button-row">
                            <button
                              type="submit"
                              className="btn-primary"
                              disabled={isBusy}
                            >
                              Save Draft Changes
                            </button>
                            <button
                              type="button"
                              className="btn-secondary"
                              onClick={() => setEditingDraftId(null)}
                            >
                              Cancel
                            </button>
                          </div>
                        </form>
                      ) : (
                        <>
                          <p className="draft-text">{draft.draft_text}</p>
                          <div className="meta-grid">
                            <p>
                              <strong>Budget:</strong> {estimateSentences(draft.draft_text)} / 3
                              sentences
                            </p>
                            <p>
                              <strong>Citation:</strong>{" "}
                              {draft.citation_url ? (
                                <a
                                  href={draft.citation_url}
                                  target="_blank"
                                  rel="noreferrer"
                                >
                                  {draft.citation_url}
                                </a>
                              ) : (
                                <span>None (uncovered fallback)</span>
                              )}
                            </p>
                            <p>
                              <strong>Footer:</strong> {draft.last_updated}
                            </p>
                            <p>
                              <strong>Internal Routing Note:</strong> {draft.routing_note}
                            </p>
                          </div>

                          {draft.reused_explainer_id ? (
                            <p className="reuse-banner">
                              <strong>Workflow 3 Reuse:</strong> Answered using approved
                              Canonical Explainer <code>{draft.reused_explainer_id.slice(0, 8)}</code>
                            </p>
                          ) : null}

                          {draft.reviewer_flags.length > 0 ? (
                            <div className="flag-row" aria-label="Compliance reviewer flags">
                              {draft.reviewer_flags.map((flag) => (
                                <span key={flag} className="flag-pill">
                                  {flag}
                                </span>
                              ))}
                            </div>
                          ) : null}

                          {draft.searched_docs.length > 0 ? (
                            <details className="searched-docs">
                              <summary>
                                Documents searched ({draft.searched_docs.length})
                              </summary>
                              <ul>
                                {draft.searched_docs.map((docUrl) => (
                                  <li key={docUrl}>
                                    <a href={docUrl} target="_blank" rel="noreferrer">
                                      {docUrl}
                                    </a>
                                  </li>
                                ))}
                              </ul>
                            </details>
                          ) : null}

                          <div className="button-row">
                            <button
                              type="button"
                              className="btn-primary"
                              disabled={!isEditable || isBusy}
                              aria-label={`Approve draft for question ${item.id.slice(0, 8)}`}
                              onClick={() => void handleDraftDecision(draft.id, "approve")}
                            >
                              Approve
                            </button>
                            <button
                              type="button"
                              className="btn-secondary"
                              disabled={!isEditable || isBusy}
                              aria-label={`Edit draft for question ${item.id.slice(0, 8)}`}
                              onClick={() => startEditing(draft)}
                            >
                              Edit
                            </button>
                            <button
                              type="button"
                              className="btn-danger"
                              disabled={!isEditable || isBusy}
                              aria-label={`Reject draft for question ${item.id.slice(0, 8)}`}
                              onClick={() => void handleDraftDecision(draft.id, "reject")}
                            >
                              Reject
                            </button>
                          </div>
                        </>
                      )}
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
