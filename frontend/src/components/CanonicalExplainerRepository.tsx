"use client";

import { useState } from "react";
import { approveExplainer, rejectExplainer } from "@/lib/api";
import type { CanonicalExplainer } from "@/types/nexusiq";

interface CanonicalExplainerRepositoryProps {
  explainers: CanonicalExplainer[];
  statusFilter: string;
  onStatusFilterChange: (nextStatus: string) => void;
  onRefresh: () => Promise<void>;
  onAnnounce: (message: string, isError?: boolean) => void;
}

const EXPLAINER_FILTERS: ReadonlyArray<{ value: string; label: string }> = [
  { value: "all", label: "All" },
  { value: "draft", label: "Draft" },
  { value: "approved", label: "Approved (Active in RAG)" },
  { value: "rejected", label: "Rejected" },
  { value: "not_applicable", label: "Not Applicable" },
];

function explainerBadgeClass(status: string): string {
  if (status === "approved") return "status-badge ok";
  if (status === "rejected") return "status-badge danger";
  return "status-badge pending";
}

export function CanonicalExplainerRepository({
  explainers,
  statusFilter,
  onStatusFilterChange,
  onRefresh,
  onAnnounce,
}: CanonicalExplainerRepositoryProps) {
  const [busyId, setBusyId] = useState<string | null>(null);

  async function handleDecision(explainerId: string, action: "approve" | "reject") {
    setBusyId(explainerId);
    try {
      if (action === "approve") {
        const res = await approveExplainer(explainerId);
        onAnnounce(
          `Approved Canonical Explainer "${res.title}" and indexed it into Namespace 2 for Agentic RAG reuse.`
        );
      } else {
        const res = await rejectExplainer(explainerId);
        onAnnounce(
          `Rejected Canonical Explainer "${res.title}" and excluded it from Agentic RAG.`
        );
      }
      await onRefresh();
    } catch (err: unknown) {
      onAnnounce(
        err instanceof Error ? err.message : `Failed to ${action} explainer.`,
        true
      );
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="view-stack">
      <section className="panel-card" aria-labelledby="explainer-repo-heading">
        <div className="section-header-row">
          <div>
            <h2 id="explainer-repo-heading">
              Canonical Explainer Repository ({explainers.length})
            </h2>
            <p className="muted-copy">
              Facts-only explainers (≤6 bullets, 2 official links). Only human-approved
              explainers enter the shared Agentic RAG index (Workflow 3 Direction B).
            </p>
          </div>
          <button type="button" className="btn-secondary" onClick={() => void onRefresh()}>
            Refresh Explainers
          </button>
        </div>

        <fieldset className="filter-fieldset">
          <legend>Filter by approval status</legend>
          <div className="radio-row">
            {EXPLAINER_FILTERS.map((opt) => (
              <label key={opt.value} className="radio-option">
                <input
                  type="radio"
                  name="explainer-status-filter"
                  value={opt.value}
                  checked={statusFilter === opt.value}
                  onChange={() => onStatusFilterChange(opt.value)}
                />
                <span>{opt.label}</span>
              </label>
            ))}
          </div>
        </fieldset>

        {explainers.length === 0 ? (
          <p className="muted-copy">
            No Canonical Explainers match the selected status. Run Workflow 1 to generate a
            new draft explainer from Play Store reviews or ≥5×/week support signals.
          </p>
        ) : (
          <ul className="card-list">
            {explainers.map((exp) => {
              const canApprove =
                exp.approval_status === "draft" || exp.approval_status === "rejected";
              const canReject =
                exp.approval_status === "draft" || exp.approval_status === "approved";
              const isBusy = busyId === exp.id;

              return (
                <li key={exp.id} className="entity-card">
                  <div className="entity-header">
                    <h3>{exp.title}</h3>
                    <div className="badge-group">
                      <span className={explainerBadgeClass(exp.approval_status)}>
                        {exp.approval_status}
                      </span>
                      {exp.is_active_in_rag ? (
                        <span className="status-badge ok">
                          Active in RAG · Reuse count: {exp.reuse_count}
                        </span>
                      ) : (
                        <span className="meta-pill">Not in RAG Index</span>
                      )}
                      {exp.needs_reverification ? (
                        <span className="status-badge danger">
                          Source Changed — Needs Reverification
                        </span>
                      ) : null}
                    </div>
                  </div>

                  <p className="muted-copy">
                    <strong>Bullets:</strong> {exp.bullets.length} / 6 ·{" "}
                    <strong>Official Links:</strong> {exp.official_links.length} / 2 ·{" "}
                    <strong>Last Updated:</strong>{" "}
                    {new Date(exp.last_updated).toLocaleString()}
                    {exp.approved_by ? ` · Approved by: ${exp.approved_by}` : ""}
                  </p>

                  <ul className="compact-list">
                    {exp.bullets.map((bullet) => (
                      <li key={bullet}>{bullet}</li>
                    ))}
                  </ul>

                  {exp.official_links.length > 0 ? (
                    <p className="muted-copy">
                      <strong>Official Links:</strong>{" "}
                      {exp.official_links.map((url, idx) => (
                        <span key={url}>
                          {idx > 0 ? " · " : ""}
                          <a href={url} target="_blank" rel="noreferrer">
                            {url}
                          </a>
                        </span>
                      ))}
                    </p>
                  ) : null}

                  <div className="button-row">
                    <button
                      type="button"
                      className="btn-primary"
                      disabled={!canApprove || isBusy}
                      aria-label={`Approve explainer ${exp.title}`}
                      onClick={() => void handleDecision(exp.id, "approve")}
                    >
                      Approve &amp; Index in RAG
                    </button>
                    <button
                      type="button"
                      className="btn-danger"
                      disabled={!canReject || isBusy}
                      aria-label={`Reject explainer ${exp.title}`}
                      onClick={() => void handleDecision(exp.id, "reject")}
                    >
                      Reject / Remove from RAG
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
