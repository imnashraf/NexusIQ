"use client";

import { useId, useState } from "react";
import { refreshSources } from "@/lib/api";
import type { CanonicalExplainer, SourceSummary } from "@/types/nexusiq";

interface SourcesKnowledgePanelProps {
  sources: SourceSummary[];
  approvedExplainers: CanonicalExplainer[];
  onRefresh: () => Promise<void>;
  onAnnounce: (message: string, isError?: boolean) => void;
}

export function SourcesKnowledgePanel({
  sources,
  approvedExplainers,
  onRefresh,
  onAnnounce,
}: SourcesKnowledgePanelProps) {
  const tableCaptionId = useId();
  const [isRefreshing, setIsRefreshing] = useState(false);

  async function handleRefreshCorpus() {
    setIsRefreshing(true);
    try {
      const summary = await refreshSources();
      await onRefresh();
      onAnnounce(
        `Refreshed ${summary.total_sources} allowlisted sources (${summary.succeeded} succeeded, ${summary.failed} failed).`
      );
    } catch (err: unknown) {
      onAnnounce(
        err instanceof Error ? err.message : "Failed to refresh official sources.",
        true
      );
    } finally {
      setIsRefreshing(false);
    }
  }

  return (
    <div className="view-stack">
      <section className="panel-card" aria-labelledby="sources-heading">
        <div className="section-header-row">
          <div>
            <h2 id="sources-heading">
              Official Allowlisted Knowledge Corpus ({sources.length})
            </h2>
            <p className="muted-copy">
              Restricted strictly to HDFC AMC (5 schemes), AMFI, SEBI, and registered Groww
              URLs. Third-party blogs are blocked at ingress and validator gates.
            </p>
          </div>
          <button
            type="button"
            className="btn-primary"
            disabled={isRefreshing}
            onClick={() => void handleRefreshCorpus()}
          >
            {isRefreshing ? "Refreshing Sources…" : "Refresh Official Sources"}
          </button>
        </div>

        <div
          tabIndex={0}
          role="region"
          aria-labelledby={tableCaptionId}
          className="table-wrapper"
        >
          <table className="sources-table">
            <caption id={tableCaptionId}>
              Allowlisted Official Mutual Fund &amp; Regulatory Sources
            </caption>
            <thead>
              <tr>
                <th scope="col">Source / Scheme</th>
                <th scope="col">Publisher</th>
                <th scope="col">Status</th>
                <th scope="col">Last Checked</th>
                <th scope="col">Chunks</th>
                <th scope="col">Extracted Factual Claims</th>
              </tr>
            </thead>
            <tbody>
              {sources.map((src) => (
                <tr key={src.id}>
                  <th scope="row">
                    <div>{src.scheme_name ?? src.doc_type}</div>
                    <a href={src.url} target="_blank" rel="noreferrer" className="url-cell">
                      {src.url}
                    </a>
                  </th>
                  <td data-label="Publisher">{src.publisher}</td>
                  <td data-label="Status">
                    <span
                      className={
                        src.fetch_status === "ok"
                          ? "status-badge ok"
                          : "status-badge pending"
                      }
                    >
                      {src.fetch_status}
                    </span>
                  </td>
                  <td data-label="Last Checked">
                    {src.last_checked_at
                      ? new Date(src.last_checked_at).toLocaleString()
                      : "Pending"}
                  </td>
                  <td data-label="Chunks">{src.chunk_count}</td>
                  <td data-label="Extracted Factual Claims">
                    {src.extracted_claims.length === 0 ? (
                      <span className="muted-copy">None extracted yet</span>
                    ) : (
                      <ul className="compact-list">
                        {src.extracted_claims.slice(0, 3).map((claim) => (
                          <li key={claim}>{claim}</li>
                        ))}
                      </ul>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel-card" aria-labelledby="rag-reuse-heading">
        <h2 id="rag-reuse-heading">
          Approved Canonical Explainers Active in Agentic RAG ({approvedExplainers.length})
        </h2>
        {approvedExplainers.length === 0 ? (
          <p className="muted-copy">
            No Canonical Explainers have been approved for Namespace 2 RAG reuse yet. Approve an
            explainer in the Canonical Explainer Repository to enable reuse.
          </p>
        ) : (
          <ul className="card-list">
            {approvedExplainers.map((exp) => (
              <li key={exp.id} className="entity-card">
                <div className="entity-header">
                  <h3>{exp.title}</h3>
                  <div className="badge-group">
                    <span className="status-badge ok">
                      Active in RAG · {exp.reuse_count} reuse(s)
                    </span>
                    {exp.needs_reverification ? (
                      <span className="status-badge danger">Needs Reverification</span>
                    ) : null}
                  </div>
                </div>
                <ul className="compact-list">
                  {exp.bullets.map((b) => (
                    <li key={b}>{b}</li>
                  ))}
                </ul>
                <p className="muted-copy">
                  Official Links:{" "}
                  {exp.official_links.map((link, idx) => (
                    <span key={link}>
                      {idx > 0 ? " · " : ""}
                      <a href={link} target="_blank" rel="noreferrer">
                        {link}
                      </a>
                    </span>
                  ))}
                </p>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
