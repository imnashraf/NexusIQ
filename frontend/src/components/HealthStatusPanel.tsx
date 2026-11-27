"use client";

import { useEffect, useState } from "react";

interface HealthResponse {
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

const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export function HealthStatusPanel() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    fetch(`${API_BASE}/api/health`)
      .then((res) => {
        if (!res.ok) {
          throw new Error(`HTTP ${res.status}`);
        }
        return res.json() as Promise<HealthResponse>;
      })
      .then((data) => {
        if (active) {
          setHealth(data);
        }
      })
      .catch((err: unknown) => {
        if (active) {
          setError(err instanceof Error ? err.message : "Backend offline");
        }
      });
    return () => {
      active = false;
    };
  }, []);

  if (error) {
    return (
      <section className="panel-card" aria-label="Backend Connectivity">
        <h2>Backend Connectivity</h2>
        <p>
          <span className="status-badge pending">Standby ({error})</span>
        </p>
        <p>
          Start the FastAPI backend on <code>{API_BASE}</code> to inspect live
          constraints and allowlist status.
        </p>
      </section>
    );
  }

  if (!health) {
    return (
      <section className="panel-card" aria-label="Backend Connectivity">
        <h2>Backend Connectivity</h2>
        <p>Checking backend health endpoint…</p>
      </section>
    );
  }

  return (
    <section className="panel-card" aria-label="Backend Connectivity">
      <h2>Backend Connectivity &amp; Guardrail Budget</h2>
      <p>
        <span className="status-badge ok">Connected ({health.environment})</span>
      </p>
      <table>
        <caption>Active Phase 0 Constraints &amp; Official Corpus</caption>
        <thead>
          <tr>
            <th scope="col">Control</th>
            <th scope="col">Configured Limit / Count</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>Investor Draft Sentence Limit</td>
            <td>{health.constraints.max_draft_sentences} sentences max</td>
          </tr>
          <tr>
            <td>Weekly Product Pulse Limit</td>
            <td>{health.constraints.max_pulse_words} words max</td>
          </tr>
          <tr>
            <td>Canonical Explainer Limit</td>
            <td>
              {health.constraints.max_explainer_bullets} bullets max,{" "}
              {health.constraints.explainer_link_count} official links
            </td>
          </tr>
          <tr>
            <td>Cross-Workflow Signal Trigger</td>
            <td>
              {health.constraints.recurring_query_threshold} queries /{" "}
              {health.constraints.recurring_window_days} days
            </td>
          </tr>
          <tr>
            <td>Verified HDFC Schemes</td>
            <td>{health.allowlist_summary.hdfc_schemes_count} schemes</td>
          </tr>
        </tbody>
      </table>
    </section>
  );
}
