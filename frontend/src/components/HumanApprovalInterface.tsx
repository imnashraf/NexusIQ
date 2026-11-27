"use client";

import { FormEvent, useId, useRef, useState } from "react";
import {
  approveApprovalAction,
  editApprovalAction,
  rejectApprovalAction,
  retryApprovalAction,
} from "@/lib/api";
import type { ApprovalAction } from "@/types/nexusiq";

interface HumanApprovalInterfaceProps {
  actions: ApprovalAction[];
  statusFilter: string;
  onStatusFilterChange: (nextStatus: string) => void;
  onRefresh: () => Promise<void>;
  onAnnounce: (message: string, isError?: boolean) => void;
}

const APPROVAL_FILTERS: ReadonlyArray<{ value: string; label: string }> = [
  { value: "pending", label: "Pending" },
  { value: "all", label: "All" },
  { value: "executed", label: "Executed" },
  { value: "failed", label: "Failed" },
  { value: "rejected", label: "Rejected" },
];

function actionLabel(actionType: string): string {
  if (actionType === "google_doc_append") return "Google Docs Append";
  if (actionType === "gmail_draft") return "Gmail Draft (Draft-Only, Never Auto-Sent)";
  return actionType;
}

function actionBadgeClass(status: string): string {
  if (status === "executed") return "status-badge ok";
  if (status === "failed" || status === "rejected") return "status-badge danger";
  return "status-badge pending";
}

function payloadPreviewText(payload: Record<string, unknown>): string {
  const body = payload.markdown_body ?? payload.body_text;
  if (typeof body === "string" && body.trim()) {
    return body;
  }
  return JSON.stringify(payload, null, 2);
}

export function HumanApprovalInterface({
  actions,
  statusFilter,
  onStatusFilterChange,
  onRefresh,
  onAnnounce,
}: HumanApprovalInterfaceProps) {
  const confirmTitleId = useId();
  const confirmDialogRef = useRef<HTMLDialogElement | null>(null);

  const [pendingConfirmAction, setPendingConfirmAction] = useState<ApprovalAction | null>(
    null
  );
  const [editingActionId, setEditingActionId] = useState<string | null>(null);
  const [editTargetRef, setEditTargetRef] = useState("");
  const [editBodyText, setEditBodyText] = useState("");
  const [busyActionId, setBusyActionId] = useState<string | null>(null);

  function openApproveConfirmation(action: ApprovalAction) {
    setPendingConfirmAction(action);
    confirmDialogRef.current?.showModal();
  }

  function handleDialogClose() {
    if (confirmDialogRef.current) {
      confirmDialogRef.current.returnValue = "";
    }
    setPendingConfirmAction(null);
  }

  async function handleConfirmApprove() {
    if (!pendingConfirmAction) return;
    const target = pendingConfirmAction;
    confirmDialogRef.current?.close("confirmed");
    setBusyActionId(target.id);
    try {
      const updated = await approveApprovalAction(target.id, target.content_hash);
      await onRefresh();
      if (updated.status === "failed") {
        onAnnounce(
          `MCP execution failed for ${actionLabel(target.action_type)}: ${updated.error_message ?? "Unknown error"}`,
          true
        );
      } else {
        onAnnounce(
          `Executed ONLY ${actionLabel(target.action_type)} (${target.id.slice(0, 8)}). Sibling actions remain untouched.`
        );
      }
    } catch (err: unknown) {
      onAnnounce(
        err instanceof Error ? err.message : "Failed to approve MCP action.",
        true
      );
      await onRefresh();
    } finally {
      setBusyActionId(null);
    }
  }

  async function handleRetry(action: ApprovalAction) {
    setBusyActionId(action.id);
    try {
      const updated = await retryApprovalAction(action.id, action.content_hash);
      await onRefresh();
      onAnnounce(
        updated.status === "executed"
          ? `Retry succeeded for ${actionLabel(action.action_type)}.`
          : `Retry failed: ${updated.error_message ?? "MCP error"}`,
        updated.status !== "executed"
      );
    } catch (err: unknown) {
      onAnnounce(err instanceof Error ? err.message : "Retry failed.", true);
    } finally {
      setBusyActionId(null);
    }
  }

  async function handleReject(action: ApprovalAction) {
    setBusyActionId(action.id);
    try {
      await rejectApprovalAction(action.id);
      if (editingActionId === action.id) {
        setEditingActionId(null);
      }
      await onRefresh();
      onAnnounce(
        `Rejected ${actionLabel(action.action_type)} (${action.id.slice(0, 8)}) with zero external MCP calls.`
      );
    } catch (err: unknown) {
      onAnnounce(err instanceof Error ? err.message : "Failed to reject action.", true);
    } finally {
      setBusyActionId(null);
    }
  }

  function startEditing(action: ApprovalAction) {
    setEditingActionId(action.id);
    setEditTargetRef(action.target_ref);
    setEditBodyText(payloadPreviewText(action.payload_snapshot));
  }

  async function handleSaveEdit(
    event: FormEvent<HTMLFormElement>,
    action: ApprovalAction
  ) {
    event.preventDefault();
    setBusyActionId(action.id);
    try {
      const nextPayload = { ...action.payload_snapshot };
      if ("markdown_body" in nextPayload) {
        nextPayload.markdown_body = editBodyText;
      } else if ("body_text" in nextPayload) {
        nextPayload.body_text = editBodyText;
      }
      await editApprovalAction(action.id, {
        target_ref: editTargetRef.trim(),
        payload_snapshot: nextPayload,
      });
      setEditingActionId(null);
      await onRefresh();
      onAnnounce(
        `Updated target/payload and recomputed content_hash for ${actionLabel(action.action_type)}.`
      );
    } catch (err: unknown) {
      onAnnounce(
        err instanceof Error ? err.message : "Failed to edit approval payload.",
        true
      );
    } finally {
      setBusyActionId(null);
    }
  }

  return (
    <div className="view-stack">
      <section className="panel-card" aria-labelledby="approval-gate-heading">
        <div className="section-header-row">
          <div>
            <h2 id="approval-gate-heading">
              Granular Human Approval Gate ({actions.length})
            </h2>
            <p className="muted-copy">
              Each external MCP action is isolated and verified against its SHA-256{" "}
              <code>content_hash</code>. Approving Google Docs append never triggers Gmail
              draft creation, and vice versa.
            </p>
          </div>
          <button type="button" className="btn-secondary" onClick={() => void onRefresh()}>
            Refresh Actions
          </button>
        </div>

        <fieldset className="filter-fieldset">
          <legend>Filter by approval status</legend>
          <div className="radio-row">
            {APPROVAL_FILTERS.map((opt) => (
              <label key={opt.value} className="radio-option">
                <input
                  type="radio"
                  name="approval-status-filter"
                  value={opt.value}
                  checked={statusFilter === opt.value}
                  onChange={() => onStatusFilterChange(opt.value)}
                />
                <span>{opt.label}</span>
              </label>
            ))}
          </div>
        </fieldset>

        {actions.length === 0 ? (
          <p className="muted-copy">
            No MCP approval actions match the current filter. Run Workflow 1 in the Weekly
            Product Pulse view to stage Google Docs and Gmail actions.
          </p>
        ) : (
          <ul className="card-list">
            {actions.map((action) => {
              const isPending = action.status === "pending";
              const isFailed = action.status === "failed";
              const isEditing = editingActionId === action.id;
              const isBusy = busyActionId === action.id;
              const subjectOrTitle =
                (typeof action.payload_snapshot.subject === "string" &&
                  action.payload_snapshot.subject) ||
                (typeof action.payload_snapshot.title === "string" &&
                  action.payload_snapshot.title) ||
                "Weekly Pulse Payload";

              return (
                <li key={action.id} className="entity-card">
                  <div className="entity-header">
                    <div>
                      <h3>{actionLabel(action.action_type)}</h3>
                      <p className="muted-copy">
                        <strong>Destination Target:</strong> <code>{action.target_ref}</code> ·{" "}
                        <strong>Subject/Title:</strong> {subjectOrTitle}
                      </p>
                    </div>
                    <span className={actionBadgeClass(action.status)}>{action.status}</span>
                  </div>

                  <p className="muted-copy">
                    <strong>Action ID:</strong> <code>{action.id}</code> ·{" "}
                    <strong>Content Hash:</strong>{" "}
                    <code>{action.content_hash.slice(0, 16)}…</code>
                  </p>

                  {action.error_message ? (
                    <p className="field-error" role="alert">
                      Sanitized MCP Error: {action.error_message}
                    </p>
                  ) : null}

                  {isEditing ? (
                    <form
                      onSubmit={(e) => void handleSaveEdit(e, action)}
                      className="stacked-form"
                    >
                      <div className="field-group">
                        <label htmlFor={`target-${action.id}`}>Destination Target</label>
                        <input
                          id={`target-${action.id}`}
                          type="text"
                          required
                          value={editTargetRef}
                          onChange={(e) => setEditTargetRef(e.target.value)}
                        />
                      </div>
                      <div className="field-group">
                        <label htmlFor={`body-${action.id}`}>Exact Publishable Content</label>
                        <textarea
                          id={`body-${action.id}`}
                          rows={8}
                          required
                          value={editBodyText}
                          onChange={(e) => setEditBodyText(e.target.value)}
                        />
                      </div>
                      <div className="button-row">
                        <button type="submit" className="btn-primary" disabled={isBusy}>
                          Save &amp; Recompute Hash
                        </button>
                        <button
                          type="button"
                          className="btn-secondary"
                          onClick={() => setEditingActionId(null)}
                        >
                          Cancel
                        </button>
                      </div>
                    </form>
                  ) : (
                    <>
                      <pre className="markdown-preview">
                        {payloadPreviewText(action.payload_snapshot)}
                      </pre>
                      <div className="button-row">
                        {isPending ? (
                          <button
                            type="button"
                            className="btn-primary"
                            disabled={isBusy}
                            aria-label={`Approve ${actionLabel(action.action_type)} ${action.id.slice(0, 8)}`}
                            onClick={() => openApproveConfirmation(action)}
                          >
                            Approve &amp; Execute
                          </button>
                        ) : null}
                        {isFailed ? (
                          <button
                            type="button"
                            className="btn-primary"
                            disabled={isBusy}
                            aria-label={`Retry ${actionLabel(action.action_type)} ${action.id.slice(0, 8)}`}
                            onClick={() => void handleRetry(action)}
                          >
                            Retry Failed Action
                          </button>
                        ) : null}
                        <button
                          type="button"
                          className="btn-secondary"
                          disabled={!isPending || isBusy}
                          aria-label={`Edit ${actionLabel(action.action_type)} ${action.id.slice(0, 8)}`}
                          onClick={() => startEditing(action)}
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          className="btn-danger"
                          disabled={(!isPending && !isFailed) || isBusy}
                          aria-label={`Reject ${actionLabel(action.action_type)} ${action.id.slice(0, 8)}`}
                          onClick={() => void handleReject(action)}
                        >
                          Reject
                        </button>
                      </div>
                    </>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <dialog
        ref={confirmDialogRef}
        aria-labelledby={confirmTitleId}
        onClose={handleDialogClose}
        className="native-dialog"
      >
        {pendingConfirmAction ? (
          <div className="dialog-body">
            <h1 id={confirmTitleId} className="dialog-heading">
              Confirm Single-Action MCP Execution
            </h1>
            <p>
              You are approving <strong>only</strong> this single external action:
            </p>
            <ul className="compact-list">
              <li>
                <strong>Action:</strong> {actionLabel(pendingConfirmAction.action_type)}
              </li>
              <li>
                <strong>Destination:</strong> <code>{pendingConfirmAction.target_ref}</code>
              </li>
              <li>
                <strong>Verified Hash:</strong>{" "}
                <code>{pendingConfirmAction.content_hash.slice(0, 20)}…</code>
              </li>
            </ul>
            <p className="muted-copy">
              Other pending approval actions will remain untouched in the queue.
            </p>
            <div className="button-row">
              <form method="dialog">
                <button type="submit" className="btn-secondary" autoFocus>
                  Cancel
                </button>
              </form>
              <button
                type="button"
                className="btn-primary"
                onClick={() => void handleConfirmApprove()}
              >
                Confirm &amp; Execute Action
              </button>
            </div>
          </div>
        ) : null}
      </dialog>
    </div>
  );
}
