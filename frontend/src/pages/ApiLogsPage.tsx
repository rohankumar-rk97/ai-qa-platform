import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, api } from "../api/client";
import type { LogEntry, LogFilters, WorkflowDebugBundle } from "../api/types";
import { navigate } from "../router";

type StatusFilter = "" | "success" | "error" | "interrupted" | "cancelled";

const STATUS_OPTIONS: Array<{ value: StatusFilter; label: string }> = [
  { value: "", label: "All statuses" },
  { value: "success", label: "Success" },
  { value: "error", label: "Error" },
  { value: "interrupted", label: "Interrupted" },
  { value: "cancelled", label: "Cancelled" },
];

// ─── Error categorization ────────────────────────────────────────────────────

type ErrorCategory = "llm" | "execution" | "validation" | "integration" | "workflow" | "unknown";

function categorizeEvent(entry: LogEntry): ErrorCategory | null {
  if (entry.status !== "error") return null;
  if (entry.event_type === "llm.completed") return "llm";
  if (entry.event_type.includes("execution") || entry.node === "execute_tests") return "execution";
  if (entry.event_type.includes("validation") || entry.node?.includes("validate")) return "validation";
  if (entry.error_type?.includes("Integration") || entry.error_type?.includes("Connection")) return "integration";
  if (entry.event_type.startsWith("workflow.")) return "workflow";
  return "unknown";
}

function categoryLabel(cat: ErrorCategory): string {
  switch (cat) {
    case "llm": return "LLM";
    case "execution": return "Exec";
    case "validation": return "Valid";
    case "integration": return "Integ";
    case "workflow": return "Flow";
    case "unknown": return "Err";
  }
}

function categoryClass(cat: ErrorCategory): string {
  switch (cat) {
    case "llm": return "logs-cat--llm";
    case "execution": return "logs-cat--exec";
    case "validation": return "logs-cat--valid";
    case "integration": return "logs-cat--integ";
    case "workflow": return "logs-cat--flow";
    case "unknown": return "logs-cat--unknown";
  }
}

// ─── Main Page ───────────────────────────────────────────────────────────────

export function ApiLogsPage() {
  // Filter state
  const [eventTypes, setEventTypes] = useState<string[]>([]);
  const [selectedEventType, setSelectedEventType] = useState("");
  const [selectedStatus, setSelectedStatus] = useState<StatusFilter>("");
  const [workflowIdFilter, setWorkflowIdFilter] = useState("");
  const [nodeFilter, setNodeFilter] = useState("");
  const [searchText, setSearchText] = useState("");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");

  // Data state
  const [items, setItems] = useState<LogEntry[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize] = useState(50);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Detail / Debug panel
  const [selectedEntry, setSelectedEntry] = useState<LogEntry | null>(null);
  const [debugBundle, setDebugBundle] = useState<WorkflowDebugBundle | null>(null);
  const [debugLoading, setDebugLoading] = useState(false);
  const [debugError, setDebugError] = useState<string | null>(null);

  // Load event types for dropdown
  useEffect(() => {
    void api.getLogEventTypes().then(setEventTypes).catch(() => {});
  }, []);

  const filters: LogFilters = useMemo(
    () => ({
      page,
      page_size: pageSize,
      event_type: selectedEventType || undefined,
      status: selectedStatus || undefined,
      workflow_id: workflowIdFilter.trim() || undefined,
      node: nodeFilter.trim() || undefined,
      search: searchText.trim() || undefined,
      from: fromDate || undefined,
      to: toDate || undefined,
    }),
    [page, pageSize, selectedEventType, selectedStatus, workflowIdFilter, nodeFilter, searchText, fromDate, toDate],
  );

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const result = await api.getLogs(filters);
      setItems(result.items);
      setTotal(result.total);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load logs");
    } finally {
      setLoading(false);
    }
  }, [filters]);

  useEffect(() => {
    void load();
  }, [load]);

  // Load debug bundle when selecting an error entry
  const loadDebug = useCallback(async (workflowId: string) => {
    setDebugLoading(true);
    setDebugError(null);
    try {
      const bundle = await api.getWorkflowDebug(workflowId);
      setDebugBundle(bundle);
    } catch (err) {
      setDebugError(err instanceof ApiError ? err.message : "Failed to load debug info");
      setDebugBundle(null);
    } finally {
      setDebugLoading(false);
    }
  }, []);

  function handleRowClick(entry: LogEntry) {
    setSelectedEntry(entry);
    // Auto-load debug bundle for error entries or any entry click
    void loadDebug(entry.workflow_id);
  }

  function closePanel() {
    setSelectedEntry(null);
    setDebugBundle(null);
    setDebugError(null);
  }

  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  function resetFilters() {
    setSelectedEventType("");
    setSelectedStatus("");
    setWorkflowIdFilter("");
    setNodeFilter("");
    setSearchText("");
    setFromDate("");
    setToDate("");
    setPage(1);
  }

  const hasActiveFilters =
    selectedEventType || selectedStatus || workflowIdFilter || nodeFilter || searchText || fromDate || toDate;

  return (
    <div className="stack">
      <div className="logs-page-header">
        <h1>API Logs</h1>
        <p className="muted">Debug workflow failures and inspect event history across all workflows.</p>
      </div>

      {error && <div className="error-banner">{error}</div>}

      {/* Filters */}
      <div className="panel logs-filters">
        <div className="logs-filters-grid">
          <label>
            <span>Event type</span>
            <select
              value={selectedEventType}
              onChange={(e) => { setSelectedEventType(e.target.value); setPage(1); }}
            >
              <option value="">All types</option>
              {eventTypes.map((t) => (
                <option key={t} value={t}>{t}</option>
              ))}
            </select>
          </label>

          <label>
            <span>Status</span>
            <select
              value={selectedStatus}
              onChange={(e) => { setSelectedStatus(e.target.value as StatusFilter); setPage(1); }}
            >
              {STATUS_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>{o.label}</option>
              ))}
            </select>
          </label>

          <label>
            <span>Workflow ID</span>
            <input
              type="text"
              placeholder="Filter by workflow..."
              value={workflowIdFilter}
              onChange={(e) => { setWorkflowIdFilter(e.target.value); setPage(1); }}
            />
          </label>

          <label>
            <span>Node</span>
            <input
              type="text"
              placeholder="e.g. generate_test_cases"
              value={nodeFilter}
              onChange={(e) => { setNodeFilter(e.target.value); setPage(1); }}
            />
          </label>

          <label>
            <span>From</span>
            <input
              type="datetime-local"
              value={fromDate}
              onChange={(e) => { setFromDate(e.target.value); setPage(1); }}
            />
          </label>

          <label>
            <span>To</span>
            <input
              type="datetime-local"
              value={toDate}
              onChange={(e) => { setToDate(e.target.value); setPage(1); }}
            />
          </label>

          <label className="logs-search-field">
            <span>Search</span>
            <input
              type="text"
              placeholder="Search in payload..."
              value={searchText}
              onChange={(e) => { setSearchText(e.target.value); setPage(1); }}
            />
          </label>
        </div>

        <div className="logs-filter-actions">
          <button type="button" onClick={() => void load()} className="secondary">
            Refresh
          </button>
          {hasActiveFilters && (
            <button type="button" onClick={resetFilters} className="secondary">
              Clear filters
            </button>
          )}
          <span className="muted logs-result-count">
            {loading ? "Loading..." : `${total} event${total !== 1 ? "s" : ""} found`}
          </span>
        </div>
      </div>

      {/* Log table + debug split view */}
      <div className={`logs-content ${selectedEntry ? "logs-content--split" : ""}`}>
        <div className="panel logs-table-panel">
          <table className="logs-table" aria-label="API event logs">
            <thead>
              <tr>
                <th>Time</th>
                <th>Severity</th>
                <th>Event</th>
                <th>Node</th>
                <th>Status</th>
                <th>Ticket</th>
                <th>Duration</th>
              </tr>
            </thead>
            <tbody>
              {items.map((entry) => {
                const category = categorizeEvent(entry);
                return (
                  <tr
                    key={entry.id}
                    className={`logs-row ${entry.status === "error" ? "logs-row--error" : ""} ${selectedEntry?.id === entry.id ? "logs-row--selected" : ""}`}
                    onClick={() => handleRowClick(entry)}
                  >
                    <td className="logs-time">{formatTimestamp(entry.created_at)}</td>
                    <td>
                      {category ? (
                        <span className={`logs-category-badge ${categoryClass(category)}`}>
                          {categoryLabel(category)}
                        </span>
                      ) : (
                        <span className="muted">&mdash;</span>
                      )}
                    </td>
                    <td>
                      <span className="logs-event-type">{entry.event_type}</span>
                    </td>
                    <td className="logs-node">{entry.node ?? <span className="muted">&mdash;</span>}</td>
                    <td>
                      {entry.status ? (
                        <span className={`status ${statusClass(entry.status)}`}>
                          {statusIcon(entry.status)} {entry.status}
                        </span>
                      ) : (
                        <span className="muted">&mdash;</span>
                      )}
                    </td>
                    <td>
                      <button
                        type="button"
                        className="logs-ticket-link"
                        onClick={(e) => {
                          e.stopPropagation();
                          navigate(`/generate/${encodeURIComponent(entry.workflow_id)}`);
                        }}
                        title={`Open workflow ${entry.workflow_id}`}
                      >
                        {entry.ticket_id || entry.workflow_id.slice(0, 8)}
                      </button>
                    </td>
                    <td className="logs-duration">
                      {entry.duration_ms != null
                        ? entry.duration_ms >= 1000
                          ? `${(entry.duration_ms / 1000).toFixed(1)}s`
                          : `${Math.round(entry.duration_ms)}ms`
                        : <span className="muted">&mdash;</span>}
                    </td>
                  </tr>
                );
              })}
              {items.length === 0 && !loading && (
                <tr>
                  <td colSpan={7} className="muted logs-empty">
                    No log entries match your filters.
                  </td>
                </tr>
              )}
            </tbody>
          </table>

          {/* Pagination */}
          {totalPages > 1 && (
            <div className="logs-pagination">
              <button
                type="button"
                className="secondary"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                Previous
              </button>
              <span className="muted">
                Page {page} of {totalPages}
              </span>
              <button
                type="button"
                className="secondary"
                disabled={page >= totalPages}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              >
                Next
              </button>
            </div>
          )}
        </div>

        {/* Debug panel */}
        {selectedEntry && (
          <DebugPanel
            entry={selectedEntry}
            bundle={debugBundle}
            loading={debugLoading}
            error={debugError}
            onClose={closePanel}
          />
        )}
      </div>
    </div>
  );
}

// ─── Debug Panel ─────────────────────────────────────────────────────────────

interface DebugPanelProps {
  entry: LogEntry;
  bundle: WorkflowDebugBundle | null;
  loading: boolean;
  error: string | null;
  onClose: () => void;
}

function DebugPanel({ entry, bundle, loading, error, onClose }: DebugPanelProps) {
  const [activeTab, setActiveTab] = useState<"overview" | "timeline" | "execution" | "errors" | "state">("overview");

  return (
    <aside className="panel logs-debug-panel" aria-label="Debug details">
      <div className="logs-detail-header">
        <h3>Debug Inspector</h3>
        <button type="button" className="secondary" onClick={onClose} aria-label="Close">
          &times;
        </button>
      </div>

      {/* Tab navigation */}
      <nav className="logs-debug-tabs" role="tablist">
        {(["overview", "timeline", "execution", "errors", "state"] as const).map((tab) => (
          <button
            key={tab}
            type="button"
            role="tab"
            aria-selected={activeTab === tab}
            className={`logs-debug-tab ${activeTab === tab ? "logs-debug-tab--active" : ""}`}
            onClick={() => setActiveTab(tab)}
          >
            {tab === "overview" && "Overview"}
            {tab === "timeline" && "Timeline"}
            {tab === "execution" && "Execution"}
            {tab === "errors" && `Errors${bundle ? ` (${bundle.error_count})` : ""}`}
            {tab === "state" && "State"}
          </button>
        ))}
      </nav>

      {loading && <p className="muted logs-debug-loading">Loading debug info...</p>}
      {error && <div className="error-banner">{error}</div>}

      {/* Tab content */}
      <div className="logs-debug-content">
        {activeTab === "overview" && (
          <OverviewTab entry={entry} bundle={bundle} />
        )}
        {activeTab === "timeline" && bundle && (
          <TimelineTab bundle={bundle} highlightId={entry.id} />
        )}
        {activeTab === "execution" && bundle && (
          <ExecutionTab bundle={bundle} />
        )}
        {activeTab === "errors" && bundle && (
          <ErrorsTab bundle={bundle} />
        )}
        {activeTab === "state" && bundle && (
          <StateTab bundle={bundle} />
        )}
      </div>
    </aside>
  );
}

// ─── Tab: Overview ───────────────────────────────────────────────────────────

function OverviewTab({ entry, bundle }: { entry: LogEntry; bundle: WorkflowDebugBundle | null }) {
  return (
    <div className="logs-debug-overview">
      {/* Selected event info */}
      <dl className="logs-detail-fields">
        <dt>Event type</dt>
        <dd><code>{entry.event_type}</code></dd>

        <dt>Timestamp</dt>
        <dd>{new Date(entry.created_at).toLocaleString()}</dd>

        <dt>Workflow</dt>
        <dd>
          <button
            type="button"
            className="logs-ticket-link"
            onClick={() => navigate(`/generate/${encodeURIComponent(entry.workflow_id)}`)}
          >
            {entry.ticket_id || entry.workflow_id}
          </button>
        </dd>

        {entry.node && (
          <>
            <dt>Node</dt>
            <dd><code>{entry.node}</code></dd>
          </>
        )}

        {entry.status && (
          <>
            <dt>Status</dt>
            <dd>
              <span className={`status ${statusClass(entry.status)}`}>
                {statusIcon(entry.status)} {entry.status}
              </span>
            </dd>
          </>
        )}

        {entry.duration_ms != null && (
          <>
            <dt>Duration</dt>
            <dd>{formatDuration(entry.duration_ms)}</dd>
          </>
        )}

        {entry.agent && (
          <>
            <dt>Agent</dt>
            <dd><code>{entry.agent}</code></dd>
          </>
        )}

        {entry.model && (
          <>
            <dt>Model</dt>
            <dd><code>{entry.model}</code></dd>
          </>
        )}
      </dl>

      {/* Error block */}
      {entry.error_message && (
        <div className="logs-error-block">
          <h4>Error</h4>
          {entry.error_type && <p className="logs-error-type">{entry.error_type}</p>}
          <pre className="logs-error-message">{entry.error_message}</pre>
        </div>
      )}

      {/* Workflow summary stats */}
      {bundle && (
        <div className="logs-debug-stats">
          <div className="logs-debug-stat">
            <span className="logs-debug-stat-value">{bundle.total_events}</span>
            <span className="logs-debug-stat-label">Events</span>
          </div>
          <div className="logs-debug-stat">
            <span className="logs-debug-stat-value">{bundle.llm_call_count}</span>
            <span className="logs-debug-stat-label">LLM Calls</span>
          </div>
          <div className="logs-debug-stat">
            <span className="logs-debug-stat-value">
              {bundle.total_tokens > 0 ? formatTokens(bundle.total_tokens) : "—"}
            </span>
            <span className="logs-debug-stat-label">Tokens</span>
          </div>
          <div className="logs-debug-stat">
            <span className="logs-debug-stat-value">{formatDuration(bundle.total_duration_ms)}</span>
            <span className="logs-debug-stat-label">Total Time</span>
          </div>
          <div className="logs-debug-stat logs-debug-stat--error">
            <span className="logs-debug-stat-value">{bundle.error_count}</span>
            <span className="logs-debug-stat-label">Errors</span>
          </div>
        </div>
      )}

      {/* Raw payload */}
      <details className="logs-payload-section">
        <summary>Raw payload</summary>
        <pre className="logs-payload-json">{JSON.stringify(entry.payload, null, 2)}</pre>
      </details>
    </div>
  );
}

// ─── Tab: Timeline ───────────────────────────────────────────────────────────

function TimelineTab({ bundle, highlightId }: { bundle: WorkflowDebugBundle; highlightId: string }) {
  return (
    <div className="logs-debug-timeline">
      <p className="muted" style={{ fontSize: "0.82rem", margin: "0 0 0.75rem" }}>
        Full event history for workflow <code>{bundle.ticket_id}</code>
      </p>
      <ol className="logs-timeline-list">
        {bundle.events.map((ev) => (
          <li
            key={ev.id}
            className={`logs-timeline-item ${ev.status === "error" ? "logs-timeline-item--error" : ""} ${ev.id === highlightId ? "logs-timeline-item--highlight" : ""}`}
          >
            <div className="logs-timeline-meta">
              <span className="logs-timeline-time">
                {new Date(ev.created_at).toLocaleTimeString()}
              </span>
              {ev.duration_ms != null && (
                <span className="logs-timeline-duration">{formatDuration(ev.duration_ms)}</span>
              )}
            </div>
            <div className="logs-timeline-body">
              <span className="logs-timeline-event">{ev.event_type}</span>
              {ev.node && <span className="logs-timeline-node">{ev.node}</span>}
              {ev.model && <span className="logs-timeline-model">{ev.model}</span>}
              {ev.token_usage && (
                <span className="logs-timeline-tokens">
                  {ev.token_usage.total_tokens ?? 0} tok
                </span>
              )}
            </div>
            {ev.error && (
              <div className="logs-timeline-error">
                <strong>{ev.error.type}</strong>: {ev.error.message}
              </div>
            )}
          </li>
        ))}
      </ol>
    </div>
  );
}

// ─── Tab: Execution ──────────────────────────────────────────────────────────

function ExecutionTab({ bundle }: { bundle: WorkflowDebugBundle }) {
  const exec = bundle.execution_result?.content as Record<string, unknown> | undefined;
  const validation = bundle.code_validation?.content as Record<string, unknown> | undefined;

  return (
    <div className="logs-debug-execution">
      {/* Code Validation */}
      {validation && (
        <section className="logs-exec-section">
          <h4>Code Validation</h4>
          <dl className="logs-detail-fields">
            <dt>Passed</dt>
            <dd>
              <span className={`status ${validation.passed ? "ok" : "bad"}`}>
                {validation.passed ? "\u2705 Yes" : "\u274C No"}
              </span>
            </dd>
            <dt>Compile</dt>
            <dd>{validation.compile_passed ? "\u2705" : "\u274C"}</dd>
            <dt>Lint</dt>
            <dd>{validation.lint_passed ? "\u2705" : "\u274C"}</dd>
            <dt>Tests</dt>
            <dd>{validation.tests_passed ? "\u2705" : "\u274C"}</dd>
            {validation.attempt != null && (
              <>
                <dt>Attempt</dt>
                <dd>{String(validation.attempt)}</dd>
              </>
            )}
          </dl>
          {Array.isArray(validation.errors) && validation.errors.length > 0 && (
            <div className="logs-error-block">
              <h4>Validation Errors</h4>
              <pre className="logs-error-message">
                {(validation.errors as string[]).join("\n")}
              </pre>
            </div>
          )}
        </section>
      )}

      {/* Execution Result */}
      {exec && (
        <section className="logs-exec-section">
          <h4>Test Execution</h4>
          <dl className="logs-detail-fields">
            <dt>Command</dt>
            <dd><code>{String(exec.command_type ?? "—")}</code></dd>
            <dt>Exit Code</dt>
            <dd>
              <span className={`status ${exec.exit_code === 0 ? "ok" : "bad"}`}>
                {String(exec.exit_code)}
              </span>
            </dd>
            <dt>Duration</dt>
            <dd>{typeof exec.duration_seconds === "number" ? `${exec.duration_seconds.toFixed(1)}s` : "—"}</dd>
            <dt>Timed Out</dt>
            <dd>{exec.timed_out ? "\u274C Yes" : "No"}</dd>
          </dl>

          {/* Test results summary */}
          {exec.test_results != null && typeof exec.test_results === "object" ? (
            <div className="logs-exec-test-summary">
              {Object.entries(exec.test_results as Record<string, number>).map(([key, val]) => (
                <span key={key} className="logs-exec-test-stat">
                  <strong>{String(val)}</strong> {key}
                </span>
              ))}
            </div>
          ) : null}

          {/* Failed tests */}
          {Array.isArray(exec.failed_tests) && (exec.failed_tests as string[]).length > 0 ? (
            <div className="logs-error-block">
              <h4>Failed Tests ({(exec.failed_tests as string[]).length})</h4>
              <pre className="logs-error-message">
                {(exec.failed_tests as string[]).join("\n")}
              </pre>
            </div>
          ) : null}

          {/* stdout/stderr */}
          {exec.stderr ? (
            <details className="logs-payload-section" open>
              <summary>stderr</summary>
              <pre className="logs-payload-json logs-stderr">{String(exec.stderr)}</pre>
            </details>
          ) : null}
          {exec.stdout ? (
            <details className="logs-payload-section">
              <summary>stdout</summary>
              <pre className="logs-payload-json">{String(exec.stdout)}</pre>
            </details>
          ) : null}
        </section>
      )}

      {!exec && !validation && (
        <p className="muted">No execution or validation artifacts found for this workflow.</p>
      )}
    </div>
  );
}

// ─── Tab: Errors ─────────────────────────────────────────────────────────────

function ErrorsTab({ bundle }: { bundle: WorkflowDebugBundle }) {
  const eventErrors = bundle.events.filter((e) => e.status === "error");
  const stateErrors = bundle.workflow_errors;
  const artifactErrors = bundle.errors_artifact?.content;

  return (
    <div className="logs-debug-errors">
      {/* Workflow state errors */}
      {stateErrors.length > 0 && (
        <section className="logs-exec-section">
          <h4>Workflow Errors ({stateErrors.length})</h4>
          <ol className="logs-error-list">
            {stateErrors.map((err, i) => (
              <li key={i} className="logs-error-list-item">
                <div className="logs-error-list-header">
                  <code className="logs-error-code">{err.code}</code>
                  {err.node && <span className="logs-timeline-node">{err.node}</span>}
                  <span className={`logs-severity-badge logs-severity-badge--${err.severity}`}>
                    {err.severity}
                  </span>
                  {err.retryable && <span className="logs-retryable-badge">retryable</span>}
                </div>
                <p className="logs-error-list-msg">{err.message}</p>
                {err.occurred_at && (
                  <span className="muted" style={{ fontSize: "0.75rem" }}>
                    {new Date(err.occurred_at).toLocaleString()}
                  </span>
                )}
              </li>
            ))}
          </ol>
        </section>
      )}

      {/* Event-level errors */}
      {eventErrors.length > 0 && (
        <section className="logs-exec-section">
          <h4>Event Errors ({eventErrors.length})</h4>
          <ol className="logs-error-list">
            {eventErrors.map((ev) => (
              <li key={ev.id} className="logs-error-list-item">
                <div className="logs-error-list-header">
                  <code className="logs-error-code">{ev.event_type}</code>
                  {ev.node && <span className="logs-timeline-node">{ev.node}</span>}
                  {ev.model && <span className="logs-timeline-model">{ev.model}</span>}
                </div>
                {ev.error && (
                  <p className="logs-error-list-msg">
                    <strong>{ev.error.type}</strong>: {ev.error.message}
                  </p>
                )}
                <span className="muted" style={{ fontSize: "0.75rem" }}>
                  {new Date(ev.created_at).toLocaleString()}
                </span>
              </li>
            ))}
          </ol>
        </section>
      )}

      {/* Artifact errors */}
      {artifactErrors && (
        <details className="logs-payload-section">
          <summary>Error artifact data</summary>
          <pre className="logs-payload-json">{JSON.stringify(artifactErrors, null, 2)}</pre>
        </details>
      )}

      {stateErrors.length === 0 && eventErrors.length === 0 && !artifactErrors && (
        <p className="muted">No errors recorded for this workflow.</p>
      )}
    </div>
  );
}

// ─── Tab: State ──────────────────────────────────────────────────────────────

function StateTab({ bundle }: { bundle: WorkflowDebugBundle }) {
  const ctx = bundle.state_context;

  return (
    <div className="logs-debug-state">
      <section className="logs-exec-section">
        <h4>Workflow Context</h4>
        <dl className="logs-detail-fields">
          <dt>Workflow ID</dt>
          <dd><code>{bundle.workflow_id}</code></dd>
          <dt>Ticket</dt>
          <dd>{bundle.ticket_id}</dd>
          <dt>Repository</dt>
          <dd><code>{bundle.repository}</code></dd>
          <dt>Profile</dt>
          <dd><code>{bundle.automation_profile}</code></dd>
          <dt>Status</dt>
          <dd>
            <span className={`status ${bundle.status === "completed" ? "ok" : bundle.status === "failed" ? "bad" : "warn"}`}>
              {bundle.status}
            </span>
          </dd>
          <dt>Created</dt>
          <dd>{new Date(bundle.created_at).toLocaleString()}</dd>
          <dt>Updated</dt>
          <dd>{new Date(bundle.updated_at).toLocaleString()}</dd>
        </dl>
      </section>

      <section className="logs-exec-section">
        <h4>State Snapshot</h4>
        <dl className="logs-detail-fields">
          {ctx.current_node && (
            <>
              <dt>Current Node</dt>
              <dd><code>{ctx.current_node}</code></dd>
            </>
          )}
          {ctx.pending_gate && (
            <>
              <dt>Pending Gate</dt>
              <dd><code>{ctx.pending_gate}</code></dd>
            </>
          )}
          {ctx.code_fix_attempt != null && (
            <>
              <dt>Code Fix Attempt</dt>
              <dd>{ctx.code_fix_attempt}</dd>
            </>
          )}
          {ctx.last_error && (
            <>
              <dt>Last Error</dt>
              <dd><code>{ctx.last_error}</code></dd>
            </>
          )}
          {ctx.approval_status && (
            <>
              <dt>Approval Status</dt>
              <dd>{ctx.approval_status}</dd>
            </>
          )}
        </dl>
      </section>
    </div>
  );
}

// ─── Helpers ─────────────────────────────────────────────────────────────────

function formatTimestamp(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  const diffMins = Math.floor(diffMs / 60000);

  if (diffMins < 1) return "just now";
  if (diffMins < 60) return `${diffMins}m ago`;
  if (diffMins < 1440) return `${Math.floor(diffMins / 60)}h ago`;

  return date.toLocaleDateString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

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

function statusIcon(status: string): string {
  switch (status) {
    case "success": return "\u2705";
    case "error": return "\u274C";
    case "interrupted": return "\u23F8\uFE0F";
    case "cancelled": return "\u26D4";
    default: return "\u2022";
  }
}

function statusClass(status: string): string {
  switch (status) {
    case "success": return "ok";
    case "error": return "bad";
    case "interrupted":
    case "cancelled": return "warn";
    default: return "";
  }
}
