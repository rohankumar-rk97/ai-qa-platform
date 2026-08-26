import { useCallback, useEffect, useState } from "react";
import { ApiError, api } from "../api/client";
import type {
  ApprovalDecision,
  AutomationExecutionDetail,
  CreateAutomationExecutionRequest,
} from "../api/types";
import { AutomateForm } from "../components/phase2/AutomateForm";
import { AutomateProgress } from "../components/phase2/AutomateProgress";
import { PRApprovalPanel } from "../components/phase2/PRApprovalPanel";
import { FailureDiagnosis } from "../components/FailureDiagnosis";
import { SessionLog } from "../components/SessionLog";
import { StatusBadge } from "../components/StatusBadge";
import { useWorkflowPolling } from "../hooks/useWorkflowPolling";
import { navigate } from "../router";

type Phase = "form" | "progress" | "review" | "done" | "terminal";

interface AutomatePageProps {
  workflowId?: string;
}

function getPhase(detail: AutomationExecutionDetail | null): Phase {
  if (!detail) return "form";
  if (detail.status === "completed") return "done";
  if (detail.status === "waiting_approval") return "review";
  if (detail.status === "failed" || detail.status === "blocked" || detail.status === "rejected" || detail.status === "cancelled") return "terminal";
  if (detail.status === "running" || detail.status === "queued") return "progress";
  return "review";
}

export function AutomatePage({ workflowId }: AutomatePageProps) {
  const [activeId, setActiveId] = useState<string | null>(workflowId ?? null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Sync activeId when the route prop changes (e.g. navigating from dashboard)
  useEffect(() => {
    setActiveId(workflowId ?? null);
  }, [workflowId]);

  const fetcher = useCallback(
    () => api.getAutomationExecution(activeId!),
    [activeId],
  );

  const shouldStop = useCallback(
    (d: AutomationExecutionDetail) =>
      d.status === "completed" ||
      d.status === "waiting_approval" ||
      d.status === "failed" ||
      d.status === "blocked" ||
      d.status === "rejected" ||
      d.status === "cancelled",
    [],
  );

  const { data: detail, refresh } = useWorkflowPolling<AutomationExecutionDetail>({
    fetcher,
    enabled: !!activeId,
    intervalMs: 3000,
    shouldStop,
  });

  const phase = activeId ? getPhase(detail) : "form";

  async function handleCreate(file: File, payload: CreateAutomationExecutionRequest) {
    setBusy(true);
    setError(null);
    try {
      const result = await api.createAutomationExecution(file, payload);
      setActiveId(result.id);
      navigate(`/automate/${encodeURIComponent(result.id)}`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to start automation");
    } finally {
      setBusy(false);
    }
  }

  async function handleCancel() {
    if (!activeId) return;
    setBusy(true);
    try {
      await api.cancel(activeId, "Stopped by user");
      refresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to stop workflow");
    } finally {
      setBusy(false);
    }
  }

  async function handleRetry() {
    if (!activeId) return;
    setBusy(true);
    setError(null);
    try {
      await api.retry(activeId);
      // Give the worker a moment to pick up the job and update status
      // before re-polling, otherwise shouldStop may trigger on stale "failed" status
      setTimeout(() => {
        refresh();
        setBusy(false);
      }, 1500);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Retry failed");
      setBusy(false);
    }
  }

  async function handleApproval(decision: ApprovalDecision, feedback?: string) {
    if (!activeId) return;
    setBusy(true);
    setError(null);
    try {
      await api.approve(activeId, { decision, feedback, gate: "pull_request" });
      refresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Approval failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack">
      {/* Breadcrumb */}
      {activeId && (
        <p className="breadcrumb">
          <a href="/" onClick={(e) => { e.preventDefault(); navigate("/"); }}>Dashboard</a>
          {" / "}
          <a href="/automate" onClick={(e) => { e.preventDefault(); navigate("/automate"); }}>Automate</a>
          {detail && <span className="muted"> / {detail.repository}</span>}
        </p>
      )}

      {error && <div className="error-banner">{error}</div>}

      {/* Metadata bar */}
      {detail && (
        <div className="workflow-meta">
          <StatusBadge status={detail.status} />
          <span className="meta-item">{detail.repository}</span>
          <span className="meta-item muted">{detail.automation_profile}</span>
        </div>
      )}

      {phase === "form" && <AutomateForm busy={busy} onSubmit={handleCreate} />}

      {phase === "progress" && detail && (
        <>
          <AutomateProgress detail={detail} workflowId={activeId!} />
          <div className="stop-bar">
            <button
              className="btn btn-danger"
              disabled={busy || detail.status === "cancelled"}
              onClick={handleCancel}
            >
              {busy ? "Stopping..." : "Stop"}
            </button>
          </div>
        </>
      )}

      {phase === "review" && detail && (
        <PRApprovalPanel detail={detail} busy={busy} onDecision={handleApproval} />
      )}

      {phase === "done" && detail && (
        <div className="automate-done">
          <p className="success-message">Pull request created!</p>
          {detail.pull_request && (
            <a
              href={detail.pull_request.url}
              className="btn btn-primary"
              target="_blank"
              rel="noopener noreferrer"
            >
              View PR: {detail.pull_request.title}
            </a>
          )}
        </div>
      )}

      {phase === "terminal" && detail && (
        <div className="workflow-failed">
          <h2>Workflow {detail.status}</h2>
          <p className="muted">
            {detail.status === "failed" && "Code generation could not produce valid automation after multiple attempts."}
            {detail.status === "blocked" && "Workflow was blocked after exceeding retry limits."}
            {detail.status === "rejected" && "Pull request was rejected."}
            {detail.status === "cancelled" && "Workflow was cancelled."}
          </p>
          {detail.errors.length > 0 && (
            <div className="error-list">
              {detail.errors.map((err, i) => (
                <p key={i} className="error-item">
                  <strong>{err.code}</strong>{err.node ? ` at ${err.node}` : ""}: {err.message}
                </p>
              ))}
            </div>
          )}
          <div className="failed-actions">
            {(detail.status === "failed" || detail.status === "blocked") && (
              <button className="btn btn-secondary" onClick={handleRetry} disabled={busy}>
                Retry from Last Step
              </button>
            )}
            <button className="btn btn-primary" onClick={() => navigate("/automate")}>
              Try Again with New File
            </button>
          </div>
        </div>
      )}

      {/* Detailed failure diagnosis */}
      {phase === "terminal" && activeId && detail && (detail.status === "failed" || detail.status === "blocked") && (
        <FailureDiagnosis workflowId={activeId} />
      )}

      {/* Session Log */}
      {activeId && phase !== "form" && (
        <SessionLog
          workflowId={activeId}
          live={phase === "progress"}
        />
      )}
    </div>
  );
}
