import { useCallback, useEffect, useState } from "react";
import { ApiError, api } from "../api/client";
import type {
  DiffResponse,
  WorkflowDetail,
  WorkflowStatus,
  WorkflowStatusResponse,
} from "../api/types";
import { SessionLog } from "../components/SessionLog";
import { StatusBadge } from "../components/StatusBadge";
import { RequirementValidationPanel } from "../components/RequirementValidationPanel";
import { PRAnalysisPanel } from "../components/PRAnalysisPanel";
import { WorkflowPipeline } from "../components/WorkflowPipeline";

interface WorkflowDetailPageProps {
  workflowId: string;
}

/** Statuses that can no longer produce new activity, so polling can stop. */
const TERMINAL_STATUSES = new Set<WorkflowStatus>([
  "completed",
  "failed",
  "blocked",
  "rejected",
  "cancelled",
]);

export function WorkflowDetailPage({ workflowId: id }: WorkflowDetailPageProps) {
  const [detail, setDetail] = useState<WorkflowDetail | null>(null);
  const [status, setStatus] = useState<WorkflowStatusResponse | null>(null);
  const [diff, setDiff] = useState<DiffResponse | null>(null);
  const [feedback, setFeedback] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    if (!id) return;
    try {
      const [wf, maybeDiff, maybeStatus] = await Promise.all([
        api.getWorkflow(id),
        api.getDiff(id).catch(() => null),
        api.getStatus(id).catch(() => null),
      ]);
      setDetail(wf);
      setDiff(maybeDiff);
      setStatus(maybeStatus);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load workflow");
    }
  }, [id]);

  useEffect(() => {
    const initialLoad = window.setTimeout(() => {
      void load();
    }, 0);
    const timer = window.setInterval(() => {
      void load();
    }, 5000);
    return () => {
      window.clearTimeout(initialLoad);
      window.clearInterval(timer);
    };
  }, [load]);

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Action failed");
    } finally {
      setBusy(false);
    }
  }

  async function onApprove() {
    await run(() => api.approve(id, { decision: "approve", feedback: feedback || undefined }));
  }

  async function onReject() {
    await run(() =>
      api.reject(id, { decision: "reject", feedback: feedback || "Rejected from UI" }),
    );
  }

  async function onRequestChanges() {
    await run(() =>
      api.approve(id, {
        decision: "request_changes",
        feedback: feedback || "Please revise test cases",
      }),
    );
  }

  async function onCancel() {
    const confirmed = window.confirm(
      "Stop this workflow now? In-progress work will halt after the current step.",
    );
    if (!confirmed) return;
    await run(() => api.cancel(id, feedback || undefined));
  }

  async function onRetry() {
    const confirmed = window.confirm(
      "Retry this workflow from the last successful step? Prior LLM calls will not be repeated.",
    );
    if (!confirmed) return;
    await run(() => api.retry(id));
  }

  if (!detail && !error) {
    return <p className="muted">Loading workflow…</p>;
  }

  if (!detail) {
    return (
      <div>
        <div className="error-banner">{error}</div>
        <a href="/">← Back</a>
      </div>
    );
  }

  const waiting = detail.status === "waiting_approval";
  const canCancel =
    detail.status === "queued" ||
    detail.status === "running" ||
    detail.status === "waiting_approval" ||
    detail.status === "approved";
  const canRetry = detail.status === "failed" || detail.status === "blocked";

  return (
    <div className="stack">
      <p>
        <a href="/">← Dashboard</a>
      </p>
      {error ? <div className="error-banner">{error}</div> : null}

      <section className="panel">
        <h2>
          Ticket {detail.ticket_id} <StatusBadge status={detail.status} />
        </h2>
        <p className="muted mono">
          {detail.repository} · profile {detail.automation_profile} · id {detail.id}
        </p>
        {status?.node ? (
          <p>
            Current node: <span className="mono">{status.node}</span>
            {status.message ? <span className="muted"> — {status.message}</span> : null}
          </p>
        ) : null}
        <WorkflowPipeline detail={detail} />
        {canCancel ? (
          <div className="actions">
            <button type="button" className="danger" disabled={busy} onClick={() => void onCancel()}>
              Stop workflow
            </button>
          </div>
        ) : null}
        {canRetry ? (
          <div className="actions">
            <button type="button" disabled={busy} onClick={() => void onRetry()}>
              ↻ Retry from last step
            </button>
          </div>
        ) : null}
      </section>

      <SessionLog workflowId={id} live={!TERMINAL_STATUSES.has(detail.status)} />

      {detail.errors.length > 0 ? (
        <section className="panel error-panel">
          <h2>Errors ({detail.errors.length})</h2>
          <ul>
            {detail.errors.map((err, idx) => (
              <li key={`${err.code}-${idx}`} className="error-item">
                <strong className="mono">{err.code}</strong>
                {err.node ? <span className="muted"> at {err.node}</span> : null}
                <div className="error-detail">{err.message}</div>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {detail.requirement ? (
        <section className="panel">
          <h2>Requirement</h2>
          <p>
            <strong>{detail.requirement.summary}</strong>
          </p>
          <p>{detail.requirement.description}</p>
          <h3>Acceptance criteria</h3>
          <ul>
            {detail.requirement.acceptance_criteria.map((ac) => (
              <li key={ac.id}>{ac.text}</li>
            ))}
          </ul>
          {detail.requirement.unknowns.length > 0 ? (
            <>
              <h3>Unknowns</h3>
              <ul>
                {detail.requirement.unknowns.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </>
          ) : null}
        </section>
      ) : null}

      {detail.requirement_validation ? (
        <RequirementValidationPanel result={detail.requirement_validation} />
      ) : null}

      <section className="panel">
        <h2>Test Cases ({detail.test_cases.length})</h2>
        {detail.test_cases.length === 0 ? (
          <p className="muted">Not generated yet.</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>ID</th>
                <th>Title</th>
                <th>Priority</th>
                <th>Type</th>
              </tr>
            </thead>
            <tbody>
              {detail.test_cases.map((tc) => (
                <tr key={tc.id}>
                  <td className="mono">{tc.id}</td>
                  <td>{tc.title}</td>
                  <td>{tc.priority}</td>
                  <td>{tc.test_type}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      {detail.test_validation ? (
        <section className="panel">
          <h2>Validation</h2>
          <div className="score-row">
            <div className="score">
              <span className="muted">Coverage</span>
              <strong>{detail.test_validation.coverage_score.toFixed(2)}</strong>
            </div>
            <div className="score">
              <span className="muted">Quality</span>
              <strong>{detail.test_validation.quality_score.toFixed(2)}</strong>
            </div>
            <div className="score">
              <span className="muted">Passed</span>
              <strong>{detail.test_validation.passed ? "Yes" : "No"}</strong>
            </div>
          </div>
          {detail.test_validation.missing_scenarios.length > 0 ? (
            <p>Missing: {detail.test_validation.missing_scenarios.join(", ")}</p>
          ) : null}
          {detail.test_validation.recommendations.length > 0 ? (
            <ul>
              {detail.test_validation.recommendations.map((rec) => (
                <li key={rec}>{rec}</li>
              ))}
            </ul>
          ) : null}
        </section>
      ) : null}

      {waiting ? (
        <section className="panel">
          <h2>Approval</h2>
          <form>
            <label>
              Feedback
              <textarea
                rows={3}
                value={feedback}
                onChange={(e) => setFeedback(e.target.value)}
                placeholder="Optional notes for approve / reject / request changes"
              />
            </label>
            <div className="actions">
              <button type="button" disabled={busy} onClick={() => void onApprove()}>
                Approve
              </button>
              <button type="button" className="secondary" disabled={busy} onClick={() => void onRequestChanges()}>
                Request changes
              </button>
              <button type="button" className="danger" disabled={busy} onClick={() => void onReject()}>
                Reject
              </button>
            </div>
          </form>
        </section>
      ) : null}

      {(detail.automation_plans.length > 0 || detail.code_changes.length > 0) && (
        <section className="panel">
          <h2>Automation</h2>
          {detail.automation_plans.map((plan) => (
            <div key={plan.test_case_id}>
              <p>
                <strong>{plan.test_case_id}</strong> · {plan.framework}
              </p>
              <p className="muted">Reuse: {plan.reusable_components.join(", ") || "—"}</p>
            </div>
          ))}
          {detail.code_changes.length > 0 ? (
            <ul>
              {detail.code_changes.map((change) => (
                <li key={`${change.path}-${change.change_type}`}>
                  <span className="mono">
                    {change.change_type} {change.path}
                  </span>{" "}
                  (+{change.lines_added}/−{change.lines_removed})
                </li>
              ))}
            </ul>
          ) : null}
        </section>
      )}

      {detail.code_validation ? (
        <section className="panel">
          <h2>Code Validation</h2>
          <p>
            Attempt {detail.code_validation.attempt}:{" "}
            {detail.code_validation.passed ? "passed" : "failed"}
          </p>
          {detail.code_validation.errors.length > 0 ? (
            <ul>
              {detail.code_validation.errors.map((err) => (
                <li key={err}>{err}</li>
              ))}
            </ul>
          ) : null}
        </section>
      ) : null}

      {detail.execution_result ? (
        <section className="panel">
          <h2>Execution</h2>
          <p className="mono">
            {detail.execution_result.command_type} exit={detail.execution_result.exit_code} (
            {detail.execution_result.duration_seconds.toFixed(1)}s)
          </p>
          {detail.execution_result.failed_tests.length > 0 ? (
            <p>Failed: {detail.execution_result.failed_tests.join(", ")}</p>
          ) : null}
        </section>
      ) : null}

      {diff ? (
        <section className="panel">
          <h2>Diff</h2>
          <p className="muted">
            {diff.files_changed.length} files · +{diff.lines_added}/−{diff.lines_removed}
            {diff.branch ? ` · ${diff.branch}` : ""}
          </p>
          <pre className="diff mono">{diff.unified_diff || "No diff available."}</pre>
        </section>
      ) : null}

      <section className="panel">
        <h2>Pull Request</h2>
        {detail.pull_request ? (
          <p>
            <a href={detail.pull_request.url} target="_blank" rel="noreferrer">
              {detail.pull_request.title}
            </a>
          </p>
        ) : (
          <div className="actions">
            <button
              type="button"
              disabled={
                busy ||
                detail.status === "blocked" ||
                detail.status === "failed" ||
                detail.status === "cancelled"
              }
              onClick={() => void run(() => api.createPullRequest(id))}
            >
              Create PR
            </button>
          </div>
        )}
      </section>

      {detail.pull_request && (
        <PRAnalysisPanel
          pullRequest={detail.pull_request}
          requirement={detail.requirement}
          validation={detail.requirement_validation}
        />
      )}
    </div>
  );
}
