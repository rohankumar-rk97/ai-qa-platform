import { useCallback, useEffect, useState } from "react";
import { ApiError, api } from "../api/client";
import type {
  ApprovalDecision,
  CreateTestGenerationRequest,
  TestGenerationDetail,
} from "../api/types";
import { GenerateForm } from "../components/phase1/GenerateForm";
import { GenerateProgress } from "../components/phase1/GenerateProgress";
import { TestCaseList } from "../components/phase1/TestCaseList";
import { ApprovalPanel } from "../components/phase1/ApprovalPanel";
import { FailureDiagnosis } from "../components/FailureDiagnosis";
import { SessionLog } from "../components/SessionLog";
import { StatusBadge } from "../components/StatusBadge";
import { useWorkflowPolling } from "../hooks/useWorkflowPolling";
import { navigate } from "../router";

type Phase = "form" | "progress" | "review" | "done" | "terminal";

interface GeneratePageProps {
  workflowId?: string;
}

function getPhase(detail: TestGenerationDetail | null): Phase {
  if (!detail) return "form";
  if (detail.status === "completed") return "done";
  if (detail.status === "rejected" || detail.status === "cancelled") return "terminal";
  if (detail.status === "waiting_approval") return "review";
  if (detail.status === "running" || detail.status === "queued" || detail.status === "approved")
    return "progress";
  if (detail.status === "blocked" || detail.status === "failed") return "terminal";
  return "review";
}

export function GeneratePage({ workflowId }: GeneratePageProps) {
  const [activeId, setActiveId] = useState<string | null>(workflowId ?? null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Sync activeId when the route prop changes (e.g. navigating from dashboard)
  useEffect(() => {
    setActiveId(workflowId ?? null);
  }, [workflowId]);

  const fetcher = useCallback(
    () => api.getTestGeneration(activeId!),
    [activeId],
  );

  const shouldStop = useCallback(
    (d: TestGenerationDetail) =>
      d.status === "completed" ||
      d.status === "waiting_approval" ||
      d.status === "failed" ||
      d.status === "blocked" ||
      d.status === "rejected" ||
      d.status === "cancelled",
    [],
  );

  const { data: detail, error: pollError, refresh } = useWorkflowPolling<TestGenerationDetail>({
    fetcher,
    enabled: !!activeId,
    intervalMs: 3000,
    shouldStop,
  });

  // Surface polling errors (e.g. 404, 401) so the user sees them instead of a blank form
  useEffect(() => {
    if (pollError && activeId) {
      setError(pollError);
    }
  }, [pollError, activeId]);

  const phase = activeId ? getPhase(detail) : "form";

  async function handleCreate(payload: CreateTestGenerationRequest) {
    setBusy(true);
    setError(null);
    try {
      const result = await api.createTestGeneration(payload);
      setActiveId(result.id);
      navigate(`/generate/${encodeURIComponent(result.id)}`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to start generation");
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
      await api.approve(activeId, { decision, feedback, gate: "test_cases" });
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
          <a href="/generate" onClick={(e) => { e.preventDefault(); navigate("/generate"); }}>Generate</a>
          {detail && <span className="muted"> / {detail.ticket_id}</span>}
        </p>
      )}

      {error && <div className="error-banner">{error}</div>}

      {/* Metadata bar */}
      {detail && (
        <div className="workflow-meta">
          <StatusBadge status={detail.status} />
          <span className="meta-item">{detail.ticket_id}</span>
          <span className="meta-item muted">{detail.repository}</span>
          <span className="meta-item muted">{detail.automation_profile}</span>
        </div>
      )}

      {phase === "form" && activeId && pollError && (
        <div className="workflow-failed">
          <h2>Workflow Not Found</h2>
          <p className="muted">
            Could not load workflow details. The workflow may have been deleted or the ID is invalid.
          </p>
          <div className="failed-actions">
            <button className="btn btn-primary" onClick={() => navigate("/generate")}>
              Start New Generation
            </button>
          </div>
        </div>
      )}

      {phase === "form" && !activeId && <GenerateForm busy={busy} onSubmit={handleCreate} />}

      {phase === "progress" && detail && (
        <>
          <GenerateProgress detail={detail} workflowId={activeId!} />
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

      {(phase === "review" || phase === "done") && detail && (
        <div className="generate-review">
          <div className="review-summary">
            <h2>Review Test Cases — {detail.ticket_id}</h2>
            <p className="muted">
              {detail.test_cases.length} test cases |{" "}
              {detail.candidacy_results.filter((r) => r.candidate).length} for automation |{" "}
              {detail.dedup_results.filter((r) => r.dedup_status === "duplicate").length} duplicates
            </p>
          </div>

          <TestCaseList
            testCases={detail.test_cases}
            dedupResults={detail.dedup_results}
            candidacyResults={detail.candidacy_results}
          />

          {phase === "review" && (
            <ApprovalPanel
              busy={busy}
              excelUrl={detail.excel_path ? api.downloadExcel(activeId!) : undefined}
              onDecision={handleApproval}
            />
          )}

          {phase === "done" && detail.excel_path && (
            <div className="generate-done">
              <p className="success-message">Test cases approved and exported!</p>
              <a href={api.downloadExcel(activeId!)} className="btn btn-primary" download>
                Download Excel
              </a>
            </div>
          )}
        </div>
      )}

      {phase === "terminal" && detail && (
        <div className="workflow-failed">
          <h2>Workflow {detail.status}</h2>
          <p className="muted">
            {detail.status === "rejected" && "Test cases were rejected."}
            {detail.status === "blocked" && "Workflow was blocked after exceeding retry limits."}
            {detail.status === "failed" && "Workflow encountered an error."}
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
            <button className="btn btn-primary" onClick={() => navigate("/generate")}>
              Start New Generation
            </button>
          </div>
        </div>
      )}

      {/* Detailed failure diagnosis */}
      {phase === "terminal" && activeId && detail && (detail.status === "failed" || detail.status === "blocked") && (
        <FailureDiagnosis workflowId={activeId} />
      )}

      {/* Session Log — shown for all active workflows */}
      {activeId && phase !== "form" && (
        <SessionLog
          workflowId={activeId}
          live={phase === "progress"}
        />
      )}
    </div>
  );
}
