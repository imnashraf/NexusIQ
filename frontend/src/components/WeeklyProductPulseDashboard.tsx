"use client";

import { FormEvent, useId, useRef, useState } from "react";
import { fetchReviewById, ingestReviewsCsv, runWeeklyPulse } from "@/lib/api";
import type { PlayStoreReview, WeeklyPulseDetail } from "@/types/nexusiq";

interface WeeklyProductPulseDashboardProps {
  pulse: WeeklyPulseDetail | null;
  onRefresh: () => Promise<void>;
  onAnnounce: (message: string, isError?: boolean) => void;
}

export function WeeklyProductPulseDashboard({
  pulse,
  onRefresh,
  onAnnounce,
}: WeeklyProductPulseDashboardProps) {
  const fileInputId = useId();
  const batchInputId = useId();
  const dialogTitleId = useId();
  const dialogRef = useRef<HTMLDialogElement | null>(null);

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [batchId, setBatchId] = useState("");
  const [isBusy, setIsBusy] = useState(false);

  const [inspectedReview, setInspectedReview] = useState<PlayStoreReview | null>(null);
  const [reviewError, setReviewError] = useState<string | null>(null);

  async function handleIngestCsv(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedFile) {
      onAnnounce("Please choose a Play Store CSV file before uploading.", true);
      return;
    }
    setIsBusy(true);
    try {
      const summary = await ingestReviewsCsv(selectedFile, batchId);
      setBatchId(summary.batch_id);
      onAnnounce(
        `Ingested ${summary.ingested_count} clean reviews (batch ${summary.batch_id}; ${summary.pii_redacted_count} PII scrubbed, ${summary.duplicates_skipped} duplicates skipped).`
      );
      await onRefresh();
    } catch (err: unknown) {
      onAnnounce(
        err instanceof Error ? err.message : "Failed to ingest Play Store CSV.",
        true
      );
    } finally {
      setIsBusy(false);
    }
  }

  async function handleRunPulse() {
    setIsBusy(true);
    try {
      const result = await runWeeklyPulse(batchId);
      await onRefresh();
      onAnnounce(
        `Generated Weekly Product Pulse (${result.unique_review_count} unique reviews) and staged ${result.approval_actions.length} pending MCP actions.`
      );
    } catch (err: unknown) {
      onAnnounce(
        err instanceof Error ? err.message : "Failed to generate Weekly Product Pulse.",
        true
      );
    } finally {
      setIsBusy(false);
    }
  }

  async function handleInspectReview(reviewId: string) {
    setReviewError(null);
    setInspectedReview(null);
    dialogRef.current?.showModal();
    try {
      const review = await fetchReviewById(reviewId);
      setInspectedReview(review);
    } catch (err: unknown) {
      setReviewError(
        err instanceof Error ? err.message : "Unable to load source review."
      );
    }
  }

  function handleDialogClose() {
    if (dialogRef.current) {
      dialogRef.current.returnValue = "";
    }
  }

  const wordCount = pulse ? pulse.pulse_markdown.trim().split(/\s+/).filter(Boolean).length : 0;
  const topThemes = pulse ? pulse.themes.filter((t) => t.is_top_3) : [];
  const secondaryThemes = pulse ? pulse.themes.filter((t) => !t.is_top_3) : [];

  return (
    <div className="view-stack">
      <section className="panel-card" aria-labelledby="pulse-controls-heading">
        <h2 id="pulse-controls-heading">Play Store Review Ingestion &amp; Pulse Trigger (Workflow 1)</h2>
        <form onSubmit={handleIngestCsv} className="inline-controls-form">
          <div className="field-group">
            <label htmlFor={fileInputId}>Play Store Reviews CSV</label>
            <input
              id={fileInputId}
              name="file"
              type="file"
              accept=".csv,text/csv"
              onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
            />
          </div>
          <div className="field-group">
            <label htmlFor={batchInputId}>Batch ID (optional)</label>
            <input
              id={batchInputId}
              name="batch_id"
              type="text"
              value={batchId}
              onChange={(e) => setBatchId(e.target.value)}
              placeholder="e.g., wk-2026-47"
            />
          </div>
          <div className="button-row">
            <button type="submit" className="btn-secondary" disabled={isBusy}>
              Upload &amp; Scrub CSV
            </button>
            <button
              type="button"
              className="btn-primary"
              disabled={isBusy}
              onClick={() => void handleRunPulse()}
            >
              {isBusy ? "Running Workflow 1…" : "Run Weekly Product Pulse"}
            </button>
          </div>
        </form>
      </section>

      {!pulse ? (
        <section className="panel-card">
          <h2>No Weekly Product Pulse Yet</h2>
          <p className="muted-copy">
            Upload a Groww Play Store CSV above and click &ldquo;Run Weekly Product Pulse&rdquo; to
            cluster themes, extract verbatim quotes, and stage MCP actions.
          </p>
        </section>
      ) : (
        <>
          <section className="panel-card" aria-labelledby="pulse-summary-heading">
            <div className="section-header-row">
              <h2 id="pulse-summary-heading">
                Weekly Product Pulse ({new Date(pulse.week_start).toLocaleDateString()} –{" "}
                {new Date(pulse.week_end).toLocaleDateString()})
              </h2>
              <div className="badge-group">
                <span className="meta-pill">{wordCount} / 250 words</span>
                <span className="status-badge pending">{pulse.status}</span>
              </div>
            </div>
            <pre className="markdown-preview">{pulse.pulse_markdown}</pre>
          </section>

          <section className="panel-card" aria-labelledby="top-themes-heading">
            <h2 id="top-themes-heading">Top 3 Recurring Themes &amp; Confusion Breakdown</h2>
            <div className="card-grid">
              {topThemes.map((theme) => (
                <article key={theme.id} className="entity-card">
                  <div className="entity-header">
                    <h3>{theme.theme_name}</h3>
                    <span className="status-badge ok">{theme.review_count} reviews</span>
                  </div>
                  <p>{theme.confusion_summary}</p>
                  <p className="muted-copy">
                    Traceable to {theme.supporting_review_ids.length} scrubbed review ID(s)
                  </p>
                </article>
              ))}
            </div>
            {secondaryThemes.length > 0 ? (
              <details>
                <summary>Additional clustered themes ({secondaryThemes.length})</summary>
                <ul>
                  {secondaryThemes.map((theme) => (
                    <li key={theme.id}>
                      <strong>{theme.theme_name}</strong> ({theme.review_count} reviews):{" "}
                      {theme.confusion_summary}
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
          </section>

          <div className="two-col-grid">
            <section className="panel-card" aria-labelledby="quotes-heading">
              <h2 id="quotes-heading">Verbatim Customer Quotes (PII-Free)</h2>
              <ul className="card-list">
                {pulse.verbatim_quotes.map((q) => (
                  <li key={q.review_id} className="entity-card">
                    <blockquote className="quote-text">&ldquo;{q.quote}&rdquo;</blockquote>
                    <div className="entity-header">
                      <span className="meta-pill">{q.theme ?? "Theme"}</span>
                      <button
                        type="button"
                        className="btn-link"
                        onClick={() => void handleInspectReview(q.review_id)}
                      >
                        Inspect review {q.review_id.slice(0, 8)}
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            </section>

            <section className="panel-card" aria-labelledby="actions-signals-heading">
              <h2 id="actions-signals-heading">
                Recommended Action Ideas &amp; Workflow 3 Signals
              </h2>
              <ol className="numbered-list">
                {pulse.action_ideas.map((idea) => (
                  <li key={idea}>{idea}</li>
                ))}
              </ol>

              <h3>Surfaced ≥5×/Week Support Signals</h3>
              {pulse.surfaced_signals.length === 0 ? (
                <p className="muted-copy">
                  No recurring support signals crossed the 5×/week threshold in this pulse.
                </p>
              ) : (
                <ul className="card-list">
                  {pulse.surfaced_signals.map((sig) => (
                    <li key={sig.id} className="entity-card">
                      <div className="entity-header">
                        <strong>{sig.canonical_topic}</strong>
                        <span className="status-badge pending">
                          {sig.occurrence_count}× / 7d
                        </span>
                      </div>
                      <p className="muted-copy">
                        Linked question IDs:{" "}
                        {sig.question_ids.map((qid) => qid.slice(0, 8)).join(", ")}
                      </p>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        </>
      )}

      <dialog
        ref={dialogRef}
        aria-labelledby={dialogTitleId}
        onClose={handleDialogClose}
        className="native-dialog"
      >
        <div className="dialog-body">
          <div className="section-header-row">
            <h1 id={dialogTitleId} className="dialog-heading">
              Source Play Store Review (PII-Scrubbed)
            </h1>
            <form method="dialog">
              <button type="submit" className="btn-secondary" autoFocus>
                Close
              </button>
            </form>
          </div>
          {reviewError ? (
            <p className="field-error" role="alert">
              {reviewError}
            </p>
          ) : inspectedReview ? (
            <div className="view-stack">
              <p>
                <strong>Review ID:</strong> <code>{inspectedReview.id}</code>
              </p>
              <p>
                <strong>Rating:</strong> {inspectedReview.rating} / 5 ·{" "}
                <strong>Batch:</strong> {inspectedReview.batch_id} ·{" "}
                <strong>Date:</strong>{" "}
                {new Date(inspectedReview.review_date).toLocaleDateString()}
              </p>
              <blockquote className="quote-text">
                {inspectedReview.content_redacted}
              </blockquote>
            </div>
          ) : (
            <p>Loading scrubbed review record…</p>
          )}
        </div>
      </dialog>
    </div>
  );
}
