"use client";

import { useCallback, useEffect, useState } from "react";
import { CanonicalExplainerRepository } from "@/components/CanonicalExplainerRepository";
import { HealthStatusPanel } from "@/components/HealthStatusPanel";
import { HumanApprovalInterface } from "@/components/HumanApprovalInterface";
import { InvestorQuestionQueue } from "@/components/InvestorQuestionQueue";
import { SourcesKnowledgePanel } from "@/components/SourcesKnowledgePanel";
import { WeeklyProductPulseDashboard } from "@/components/WeeklyProductPulseDashboard";
import {
  ApiError,
  fetchApprovals,
  fetchExplainers,
  fetchLatestPulse,
  fetchQuestions,
  fetchSources,
} from "@/lib/api";
import type {
  ApprovalAction,
  CanonicalExplainer,
  InvestorQuestion,
  SourceSummary,
  ViewId,
  WeeklyPulseDetail,
} from "@/types/nexusiq";

const VIEWS: ReadonlyArray<{
  id: ViewId;
  label: string;
  subtitle: string;
}> = [
  {
    id: "question-queue",
    label: "Investor Question Queue",
    subtitle:
      "Multi-agent support queue with ≤3-sentence drafts, 1 citation link, routing notes, and compliance flags.",
  },
  {
    id: "weekly-pulse",
    label: "Weekly Product Pulse",
    subtitle:
      "Top 3 Play Store review themes, 3 verbatim quotes with traceable review references, 3 action ideas, and ≥5×/week signals.",
  },
  {
    id: "sources-knowledge",
    label: "Sources & Knowledge",
    subtitle:
      "Allowlisted official corpus (5 HDFC schemes, AMFI, SEBI, Groww) and approved explainers active in Agentic RAG.",
  },
  {
    id: "human-approval",
    label: "Human Approval Gate",
    subtitle:
      "Single-action approval workspace isolating Google Docs append and Gmail draft creation with SHA-256 verification.",
  },
  {
    id: "canonical-explainers",
    label: "Canonical Explainers",
    subtitle:
      "Facts-only explainers (≤6 bullets, 2 official links) promoted into Agentic RAG only after explicit human approval.",
  },
];

export default function HomePage() {
  const [activeView, setActiveView] = useState<ViewId>("question-queue");

  const [questions, setQuestions] = useState<InvestorQuestion[]>([]);
  const [questionStatusFilter, setQuestionStatusFilter] = useState<string>("all");

  const [latestPulse, setLatestPulse] = useState<WeeklyPulseDetail | null>(null);

  const [sources, setSources] = useState<SourceSummary[]>([]);
  const [explainers, setExplainers] = useState<CanonicalExplainer[]>([]);
  const [explainerFilter, setExplainerFilter] = useState<string>("all");

  const [approvals, setApprovals] = useState<ApprovalAction[]>([]);
  const [approvalFilter, setApprovalFilter] = useState<string>("pending");

  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const announce = useCallback((message: string, isError = false) => {
    if (isError) {
      setErrorMessage(message);
      setStatusMessage(null);
    } else {
      setStatusMessage(message);
      setErrorMessage(null);
    }
  }, []);

  const refreshQuestions = useCallback(async (filter = questionStatusFilter) => {
    const rows = await fetchQuestions(filter);
    setQuestions(rows);
  }, [questionStatusFilter]);

  const refreshPulse = useCallback(async () => {
    try {
      const pulse = await fetchLatestPulse();
      setLatestPulse(pulse);
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 404) {
        setLatestPulse(null);
        return;
      }
      throw err;
    }
  }, []);

  const refreshSourcesData = useCallback(async () => {
    const rows = await fetchSources();
    setSources(rows);
  }, []);

  const refreshExplainersData = useCallback(async (filter = explainerFilter) => {
    const rows = await fetchExplainers(filter);
    setExplainers(rows);
  }, [explainerFilter]);

  const refreshApprovalsData = useCallback(async (filter = approvalFilter) => {
    const rows = await fetchApprovals(filter);
    setApprovals(rows);
  }, [approvalFilter]);

  const refreshAll = useCallback(async () => {
    await Promise.allSettled([
      refreshQuestions(questionStatusFilter),
      refreshPulse(),
      refreshSourcesData(),
      refreshExplainersData(explainerFilter),
      refreshApprovalsData(approvalFilter),
    ]);
  }, [
    approvalFilter,
    explainerFilter,
    questionStatusFilter,
    refreshApprovalsData,
    refreshExplainersData,
    refreshPulse,
    refreshQuestions,
    refreshSourcesData,
  ]);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  const current = VIEWS.find((v) => v.id === activeView) ?? VIEWS[0];

  useEffect(() => {
    document.title = `${current.label} | NexusIQ`;
  }, [current.label]);

  const pendingDraftCount = questions.filter(
    (q) => q.draft?.review_status === "pending_review"
  ).length;
  const pendingApprovalCount = approvals.filter((a) => a.status === "pending").length;
  const approvedExplainers = explainers.filter((e) => e.approval_status === "approved");

  function navBadgeCount(viewId: ViewId): number | null {
    if (viewId === "question-queue" && pendingDraftCount > 0) return pendingDraftCount;
    if (viewId === "human-approval" && pendingApprovalCount > 0) return pendingApprovalCount;
    if (viewId === "canonical-explainers" && approvedExplainers.length > 0) {
      return approvedExplainers.length;
    }
    return null;
  }

  return (
    <div className="app-shell">
      <a href="#main-heading" className="skip-link visually-hidden">
        Skip to main content
      </a>

      <header className="site-header">
        <div className="brand-group">
          <span className="brand-title">NexusIQ</span>
          <span className="brand-subtitle">
            Approval-Gated Multi-Agent Customer &amp; Product Intelligence
          </span>
        </div>

        <nav className="primary-nav" aria-label="Primary">
          <ul>
            {VIEWS.map((view) => {
              const count = navBadgeCount(view.id);
              return (
                <li key={view.id}>
                  <button
                    type="button"
                    className="nav-button"
                    aria-current={activeView === view.id ? "page" : undefined}
                    onClick={() => setActiveView(view.id)}
                  >
                    <span>{view.label}</span>
                    {count !== null ? <span className="nav-count">{count}</span> : null}
                  </button>
                </li>
              );
            })}
          </ul>
        </nav>
      </header>

      <main className="main-content">
        <div className="page-intro">
          <h1 id="main-heading" tabIndex={-1}>
            {current.label}
          </h1>
          <p className="muted-copy">{current.subtitle}</p>
        </div>

        {statusMessage ? (
          <div className="banner ok" role="status" aria-live="polite">
            {statusMessage}
          </div>
        ) : null}

        {errorMessage ? (
          <div className="banner danger" role="alert">
            {errorMessage}
          </div>
        ) : null}

        {activeView === "question-queue" ? (
          <InvestorQuestionQueue
            questions={questions}
            statusFilter={questionStatusFilter}
            onStatusFilterChange={(next) => {
              setQuestionStatusFilter(next);
              void refreshQuestions(next);
            }}
            onRefresh={refreshAll}
            onAnnounce={announce}
          />
        ) : null}

        {activeView === "weekly-pulse" ? (
          <WeeklyProductPulseDashboard
            pulse={latestPulse}
            onRefresh={refreshAll}
            onAnnounce={announce}
          />
        ) : null}

        {activeView === "sources-knowledge" ? (
          <div className="view-stack">
            <SourcesKnowledgePanel
              sources={sources}
              approvedExplainers={approvedExplainers}
              onRefresh={refreshAll}
              onAnnounce={announce}
            />
            <HealthStatusPanel />
          </div>
        ) : null}

        {activeView === "human-approval" ? (
          <HumanApprovalInterface
            actions={approvals}
            statusFilter={approvalFilter}
            onStatusFilterChange={(next) => {
              setApprovalFilter(next);
              void refreshApprovalsData(next);
            }}
            onRefresh={refreshAll}
            onAnnounce={announce}
          />
        ) : null}

        {activeView === "canonical-explainers" ? (
          <CanonicalExplainerRepository
            explainers={explainers}
            statusFilter={explainerFilter}
            onStatusFilterChange={(next) => {
              setExplainerFilter(next);
              void refreshExplainersData(next);
            }}
            onRefresh={refreshAll}
            onAnnounce={announce}
          />
        ) : null}
      </main>

      <footer className="site-footer">
        NexusIQ · Strict Facts-Only · Zero PII · Single-Action Human-Approval Gated
      </footer>
    </div>
  );
}
