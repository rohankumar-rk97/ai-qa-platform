import { useCallback, useEffect, useState } from "react";
import { ApiError, api } from "../api/client";
import type { WorkflowDebugBundle } from "../api/types";

interface FailureDiagnosisProps {
  workflowId: string;
}

/**
 * Shows a detailed failure diagnosis panel for failed/blocked workflows.
 * Loads the debug bundle and surfaces: root cause error, execution output,
 * code validation failures, LLM errors, and the event timeline.
 */
export function FailureDiagnosis({ workflowId }: FailureDiagnosisProps) {
  const [bundle, setBundle] = useState<WorkflowDebugBundle | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await api.getWorkflowDebug(workflowId);
      setBundle(data);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load debug info");
    } finally {
      setLoading(false);
    }
  }, [workflowId]);

  useEffect(() => {
    void load();
  }, [load]);

  if (loading) {
    return (
      <section className="panel diagnosis-panel">
        <h2>Failure Diagnosis</h2>
        <p className="muted">Loading debug information...</p>
      </section>
    );
  }

  if (error) {
    return (
      <section className="panel diagnosis-panel">
        <h2>Failure Diagnosis</h2>
        <div className="error-banner">{error}</div>
      </section>
    );
  }

  if (!bundle) return null;

  const exec = bundle.execution_result?.content as Record<string, unknown> | undefined;
  const validation = bundle.code_validation?.content as Record<string, unknown> | undefined;
  const failedEvents = bundle.events.filter((e) => e.status === "error");
  const lastFailedEvent = failedEvents[failedEvents.length - 1];

  return (
    <section className="panel diagnosis-panel">
      <h2>Failure Diagnosis</h2>

      {/* Root cause summary */}
      <div className="diagnosis-root-cause">
        <h3>Root Cause</h3>
        {lastFailedEvent ? (
          <div className="diagnosis-cause-card">
            <div className="diagnosis-cause-header">
              <code className="diagnosis-event-type">{lastFailedEvent.event_type}</code>
              {lastFailedEvent.node && (
                <span className="diagnosis-node">at {lastFailedEvent.node}</span>
              )}
              {lastFailedEvent.model && (
                <span className="diagnosis-model">{lastFailedEvent.model}</span>
              )}
            </div>
            {lastFailedEvent.error && (
              <div className="diagnosis-error-detail">
                <strong>{lastFailedEvent.error.type}</strong>
                <pre className="diagnosis-error-msg">{lastFailedEvent.error.message}</pre>
              </div>
            )}
          </div>
        ) : bundle.workflow_errors.length > 0 ? (
          <div className="diagnosis-cause-card">
            <div className="diagnosis-cause-header">
              <code className="diagnosis-event-type">{bundle.workflow_errors[0].code}</code>
              {bundle.workflow_errors[0].node && (
                <span className="diagnosis-node">at {bundle.workflow_errors[0].node}</span>
              )}
            </div>
            <pre className="diagnosis-error-msg">{bundle.workflow_errors[0].message}</pre>
          </div>
        ) : (
          <p className="muted">No specific error captured. Check the event timeline below.</p>
        )}
      </div>

      {/* Summary stats */}
      <div className="diagnosis-stats">
        <div className="diagnosis-stat">
          <span className="diagnosis-stat-val">{bundle.total_events}</span>
          <span className="diagnosis-stat-lbl">Events</span>
        </div>
        <div className="diagnosis-stat">
          <span className="diagnosis-stat-val">{bundle.error_count}</span>
          <span className="diagnosis-stat-lbl">Errors</span>
        </div>
        <div className="diagnosis-stat">
          <span className="diagnosis-stat-val">{bundle.llm_call_count}</span>
          <span className="diagnosis-stat-lbl">LLM Calls</span>
        </div>
        <div className="diagnosis-stat">
          <span className="diagnosis-stat-val">{formatDuration(bundle.total_duration_ms)}</span>
          <span className="diagnosis-stat-lbl">Duration</span>
        </div>
        {bundle.total_tokens > 0 && (
          <div className="diagnosis-stat">
            <span className="diagnosis-stat-val">{formatTokens(bundle.total_tokens)}</span>
            <span className="diagnosis-stat-lbl">Tokens</span>
          </div>
        )}
        {bundle.state_context.code_fix_attempt != null && bundle.state_context.code_fix_attempt > 1 && (
          <div className="diagnosis-stat">
            <span className="diagnosis-stat-val">{bundle.state_context.code_fix_attempt}</span>
            <span className="diagnosis-stat-lbl">Fix Attempts</span>
          </div>
        )}
      </div>

      {/* Code Validation Failures */}
      {validation && !(validation.passed) && (
        <div className="diagnosis-section">
          <h3>Code Validation Failed</h3>
          <div className="diagnosis-validation-grid">
            <span className={validation.compile_passed ? "diagnosis-check-ok" : "diagnosis-check-fail"}>
              {validation.compile_passed ? "\u2705" : "\u274C"} Compile
            </span>
            <span className={validation.lint_passed ? "diagnosis-check-ok" : "diagnosis-check-fail"}>
              {validation.lint_passed ? "\u2705" : "\u274C"} Lint
            </span>
            <span className={validation.tests_passed ? "diagnosis-check-ok" : "diagnosis-check-fail"}>
              {validation.tests_passed ? "\u2705" : "\u274C"} Tests
            </span>
          </div>
          {Array.isArray(validation.errors) && (validation.errors as string[]).length > 0 && (
            <details open className="diagnosis-details">
              <summary>Validation errors ({(validation.errors as string[]).length})</summary>
              <pre className="diagnosis-output">{(validation.errors as string[]).join("\n")}</pre>
            </details>
          )}
        </div>
      )}

      {/* Execution Result */}
      {exec && (
        <div className="diagnosis-section">
          <h3>Test Execution</h3>
          <div className="diagnosis-exec-meta">
            <span>
              Exit code: <strong className={exec.exit_code === 0 ? "diagnosis-check-ok" : "diagnosis-check-fail"}>
                {String(exec.exit_code)}
              </strong>
            </span>
            <span>Command: <code>{String(exec.command_type ?? "unknown")}</code></span>
            {typeof exec.duration_seconds === "number" && (
              <span>Duration: {exec.duration_seconds.toFixed(1)}s</span>
            )}
            {exec.timed_out ? <span className="diagnosis-check-fail">TIMED OUT</span> : null}
          </div>

          {/* Test results breakdown */}
          {exec.test_results != null && typeof exec.test_results === "object" ? (
            <div className="diagnosis-test-results">
              {Object.entries(exec.test_results as Record<string, number>).map(([key, val]) => (
                <span key={key} className="diagnosis-test-stat">
                  <strong>{String(val)}</strong> {key}
                </span>
              ))}
            </div>
          ) : null}

          {/* Failed test names */}
          {Array.isArray(exec.failed_tests) && (exec.failed_tests as string[]).length > 0 ? (
            <details open className="diagnosis-details">
              <summary>Failed tests ({(exec.failed_tests as string[]).length})</summary>
              <pre className="diagnosis-output diagnosis-output--fail">
                {(exec.failed_tests as string[]).join("\n")}
              </pre>
            </details>
          ) : null}

          {/* stderr */}
          {exec.stderr ? (
            <details open className="diagnosis-details">
              <summary>stderr</summary>
              <pre className="diagnosis-output diagnosis-output--stderr">{String(exec.stderr)}</pre>
            </details>
          ) : null}

          {/* stdout */}
          {exec.stdout ? (
            <details className="diagnosis-details">
              <summary>stdout</summary>
              <pre className="diagnosis-output">{String(exec.stdout)}</pre>
            </details>
          ) : null}
        </div>
      )}

      {/* All errors timeline */}
      {failedEvents.length > 1 && (
        <div className="diagnosis-section">
          <h3>Error Timeline ({failedEvents.length})</h3>
          <ol className="diagnosis-error-timeline">
            {failedEvents.map((ev) => (
              <li key={ev.id} className="diagnosis-error-item">
                <div className="diagnosis-error-row">
                  <span className="diagnosis-error-time">
                    {new Date(ev.created_at).toLocaleTimeString()}
                  </span>
                  <code>{ev.event_type}</code>
                  {ev.node && <span className="diagnosis-node">{ev.node}</span>}
                  {ev.model && <span className="diagnosis-model">{ev.model}</span>}
                </div>
                {ev.error && (
                  <p className="diagnosis-error-inline">
                    <strong>{ev.error.type}</strong>: {ev.error.message}
                  </p>
                )}
              </li>
            ))}
          </ol>
        </div>
      )}

      {/* Workflow state errors */}
      {bundle.workflow_errors.length > 0 && (
        <div className="diagnosis-section">
          <h3>Workflow Errors ({bundle.workflow_errors.length})</h3>
          <ol className="diagnosis-error-timeline">
            {bundle.workflow_errors.map((err, i) => (
              <li key={i} className="diagnosis-error-item">
                <div className="diagnosis-error-row">
                  <code className="diagnosis-check-fail">{err.code}</code>
                  {err.node && <span className="diagnosis-node">{err.node}</span>}
                  <span className={`diagnosis-severity diagnosis-severity--${err.severity}`}>
                    {err.severity}
                  </span>
                  {err.retryable && <span className="diagnosis-retryable">retryable</span>}
                </div>
                <p className="diagnosis-error-inline">{err.message}</p>
              </li>
            ))}
          </ol>
        </div>
      )}

      {/* State context */}
      {bundle.state_context.last_error && (
        <div className="diagnosis-section">
          <h3>Last Recorded Error</h3>
          <pre className="diagnosis-output diagnosis-output--fail">{bundle.state_context.last_error}</pre>
        </div>
      )}
    </section>
  );
}

// ─── Helpers ─────────────────────────────────────────────────────────────────

function formatDuration(ms: number): string {
  if (ms >= 60000) return `${(ms / 60000).toFixed(1)}m`;
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)}s`;
  return `${Math.round(ms)}ms`;
}

function formatTokens(count: number): string {
  if (count >= 1000000) return `${(count / 1000000).toFixed(1)}M`;
  if (count >= 1000) return `${(count / 1000).toFixed(1)}k`;
  return String(count);
}
