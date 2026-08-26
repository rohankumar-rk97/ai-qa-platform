import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import type { WorkflowEvent } from "../api/types";

interface SessionLogProps {
  workflowId: string;
  /** Poll while the workflow can still produce events. */
  live: boolean;
}

type Filter = "all" | "nodes" | "llm" | "errors";

const FILTERS: Array<{ value: Filter; label: string }> = [
  { value: "nodes", label: "Workflow steps" },
  { value: "llm", label: "Model calls" },
  { value: "errors", label: "Problems only" },
  { value: "all", label: "Everything" },
];

/** Human-friendly labels for workflow nodes */
const NODE_LABELS: Record<string, string> = {
  // Phase 1: Test Generation
  fetch_ticket: "Fetch ticket from ADO",
  retrieve_knowledge: "Load product knowledge",
  analyze_requirement: "Analyze requirement",
  validate_requirement_alignment: "Validate code vs requirement",
  generate_scenarios: "Generate test scenarios",
  generate_test_cases: "Generate test cases",
  review_test_cases: "Review & validate test cases",
  dedup_check: "Check for duplicates",
  automation_candidacy: "Assess automation fit",
  approval_gate: "Awaiting approval",
  test_approval: "Test case approval",
  export_excel: "Export to Excel",

  // Phase 2: Automation Execution
  parse_excel: "Parse Excel input",
  filter_candidates: "Filter automation candidates",
  plan_automation: "Plan automation strategy",
  automation_planning: "Plan automation",
  analyze_repository: "Analyze repository structure",
  repository_analysis: "Analyze repository",
  inspect_dom: "Inspect DOM (Playwright)",
  generate_automation: "Generate automation code",
  validate_automation: "Validate automation code",
  execute_tests: "Execute tests",
  analyze_execution: "Analyze execution results",
  create_git_branch: "Create git branch",
  apply_changes: "Apply code changes",
  commit_changes: "Commit changes",
  push_branch: "Push branch",
  final_approval: "Final approval",
  create_pull_request: "Create pull request",
};

/** Icon for each status */
function statusIcon(status: string | undefined): string {
  switch (status) {
    case "success":
      return "\u2705";
    case "error":
      return "\u274C";
    case "interrupted":
      return "\u23F8\uFE0F";
    case "cancelled":
      return "\u26D4";
    default:
      return "\u2022";
  }
}

/** Phase grouping for visual sections */
function nodePhase(node: string): string {
  if (["fetch_ticket", "retrieve_knowledge"].includes(node)) return "setup";
  if (["analyze_requirement", "validate_requirement_alignment"].includes(node)) return "analysis";
  if (["generate_scenarios", "generate_test_cases", "review_test_cases"].includes(node))
    return "test_design";
  if (["dedup_check", "automation_candidacy"].includes(node)) return "assessment";
  if (["approval_gate", "test_approval", "final_approval"].includes(node)) return "approval";
  if (["parse_excel", "filter_candidates"].includes(node)) return "input";
  if (
    [
      "plan_automation",
      "automation_planning",
      "analyze_repository",
      "repository_analysis",
      "inspect_dom",
      "generate_automation",
      "validate_automation",
    ].includes(node)
  )
    return "automation";
  if (["execute_tests", "analyze_execution"].includes(node)) return "execution";
  if (["create_git_branch", "apply_changes", "commit_changes", "push_branch"].includes(node))
    return "git";
  if (["create_pull_request", "export_excel"].includes(node)) return "delivery";
  return "other";
}

const PHASE_LABELS: Record<string, string> = {
  setup: "Setup",
  input: "Input Processing",
  analysis: "Requirement Analysis",
  test_design: "Test Design",
  assessment: "Assessment",
  approval: "Approval",
  automation: "Automation",
  execution: "Execution",
  git: "Version Control",
  delivery: "Delivery",
  other: "Other",
};

function isProblem(event: WorkflowEvent): boolean {
  const status = event.payload.status;
  return (
    status === "error" ||
    status === "cancelled" ||
    event.event_type === "workflow.failed" ||
    event.event_type === "workflow.cancelled"
  );
}

function matches(event: WorkflowEvent, filter: Filter): boolean {
  switch (filter) {
    case "nodes":
      return event.event_type === "workflow.node.completed";
    case "llm":
      return event.event_type === "llm.completed" || event.event_type === "agent.completed";
    case "errors":
      return isProblem(event);
    default:
      return true;
  }
}

function nodeLabel(event: WorkflowEvent): string {
  const raw = event.payload.node ?? event.payload.agent ?? "";
  return NODE_LABELS[raw] ?? raw;
}

function rawLabel(event: WorkflowEvent): string {
  return event.payload.node ?? event.payload.agent ?? "";
}

function statusTone(event: WorkflowEvent): string {
  const status = event.payload.status;
  if (status === "success") return "ok";
  if (status === "error") return "bad";
  if (status === "interrupted" || status === "cancelled") return "warn";
  return "";
}

function formatDuration(ms: number): string {
  if (ms >= 60000) return `${(ms / 60000).toFixed(1)}m`;
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)}s`;
  return `${Math.round(ms)}ms`;
}

function formatTokenCount(count: number): string {
  if (count >= 1000000) return `${(count / 1000000).toFixed(1)}M`;
  if (count >= 1000) return `${(count / 1000).toFixed(1)}k`;
  return String(count);
}

function duration(event: WorkflowEvent): string | null {
  const ms = event.payload.duration_ms;
  if (typeof ms !== "number" || ms < 1) return null;
  return formatDuration(ms);
}

function clockTime(iso: string): string {
  const parsed = new Date(iso);
  return Number.isNaN(parsed.getTime()) ? iso : parsed.toLocaleTimeString();
}

/** Extract token usage from event payload */
function tokenInfo(event: WorkflowEvent): { total: number; prompt: number; completion: number } | null {
  const usage = event.payload.token_usage;
  if (!usage || typeof usage !== "object") return null;
  const u = usage as Record<string, unknown>;
  const total = typeof u.total_tokens === "number" ? u.total_tokens : 0;
  if (total === 0) return null;
  return {
    total,
    prompt: typeof u.prompt_tokens === "number" ? u.prompt_tokens : 0,
    completion: typeof u.completion_tokens === "number" ? u.completion_tokens : 0,
  };
}

/** Detect retry attempts from event context */
function isRetryEvent(event: WorkflowEvent, allEvents: WorkflowEvent[]): number | null {
  const node = event.payload.node;
  if (!node) return null;
  // Count how many times this node has appeared before this event
  let count = 0;
  for (const e of allEvents) {
    if (e.id === event.id) break;
    if (e.payload.node === node && e.event_type === event.event_type) count++;
  }
  return count > 0 ? count + 1 : null;
}

/**
 * Deduplicate node events: keep only the latest execution per node.
 * This gives a clean "current pipeline state" view without showing reruns.
 */
function deduplicateByNode(events: WorkflowEvent[]): WorkflowEvent[] {
  const latestByNode = new Map<string, WorkflowEvent>();
  for (const event of events) {
    const node = event.payload.node;
    if (!node) continue;
    // Always keep the latest (events are in chronological order)
    latestByNode.set(node, event);
  }
  // Return in chronological order of first appearance
  const seen = new Set<string>();
  const result: WorkflowEvent[] = [];
  for (const event of events) {
    const node = event.payload.node;
    if (!node) {
      result.push(event);
      continue;
    }
    if (seen.has(node)) continue;
    const latest = latestByNode.get(node);
    if (latest) {
      result.push(latest);
      seen.add(node);
    }
  }
  return result;
}

interface GroupedEvents {
  phase: string;
  phaseLabel: string;
  events: WorkflowEvent[];
}

function groupByPhase(events: WorkflowEvent[], filter: Filter): GroupedEvents[] {
  if (filter !== "nodes") {
    return events.length > 0 ? [{ phase: "all", phaseLabel: "All Events", events }] : [];
  }
  const groups: GroupedEvents[] = [];
  let currentPhase = "";
  for (const event of events) {
    const node = event.payload.node ?? "";
    const phase = nodePhase(node);
    if (phase !== currentPhase) {
      currentPhase = phase;
      groups.push({ phase, phaseLabel: PHASE_LABELS[phase] ?? phase, events: [] });
    }
    groups[groups.length - 1].events.push(event);
  }
  return groups;
}

export function SessionLog({ workflowId, live }: SessionLogProps) {
  const [events, setEvents] = useState<WorkflowEvent[]>([]);
  const [filter, setFilter] = useState<Filter>("nodes");
  const [expanded, setExpanded] = useState(true);
  const [expandedEventId, setExpandedEventId] = useState<string | null>(null);
  const [showAllRuns, setShowAllRuns] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const shouldAutoScroll = useRef(true);

  const load = useCallback(async () => {
    try {
      setEvents(await api.getEvents(workflowId));
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load session log");
    }
  }, [workflowId]);

  useEffect(() => {
    void load();
    if (!live) return;
    const timer = window.setInterval(() => void load(), 5000);
    return () => window.clearInterval(timer);
  }, [load, live]);

  // Auto-scroll to bottom when live and new events arrive
  useEffect(() => {
    if (live && shouldAutoScroll.current && scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [events, live]);

  const handleScroll = () => {
    if (!scrollRef.current) return;
    const { scrollTop, scrollHeight, clientHeight } = scrollRef.current;
    // If user is within 50px of bottom, keep auto-scrolling
    shouldAutoScroll.current = scrollHeight - scrollTop - clientHeight < 50;
  };

  const visible = useMemo(() => {
    const filtered = events.filter((event) => matches(event, filter));
    // In "nodes" mode, deduplicate to show only the latest run of each step
    if (filter === "nodes" && !showAllRuns) {
      return deduplicateByNode(filtered);
    }
    return filtered;
  }, [events, filter, showAllRuns]);

  const grouped = useMemo(() => groupByPhase(visible, filter), [visible, filter]);

  // Detect if there are repeated node executions (retries)
  const hasRetries = useMemo(() => {
    const nodeEvents = events.filter((e) => e.event_type === "workflow.node.completed" && e.payload.node);
    const nodeNames = nodeEvents.map((e) => e.payload.node);
    return new Set(nodeNames).size < nodeNames.length;
  }, [events]);

  // Summary stats
  const successCount = visible.filter((e) => e.payload.status === "success").length;
  const errorCount = visible.filter((e) => e.payload.status === "error").length;
  const totalDuration = visible.reduce((sum, e) => {
    const ms = e.payload.duration_ms;
    return sum + (typeof ms === "number" ? ms : 0);
  }, 0);
  const totalTokens = events.reduce((sum, e) => {
    const info = tokenInfo(e);
    return sum + (info?.total ?? 0);
  }, 0);
  const totalInputTokens = events.reduce((sum, e) => {
    const info = tokenInfo(e);
    return sum + (info?.prompt ?? 0);
  }, 0);
  const totalOutputTokens = events.reduce((sum, e) => {
    const info = tokenInfo(e);
    return sum + (info?.completion ?? 0);
  }, 0);

  return (
    <section className="panel session-log-panel">
      <div className="log-header">
        <h2>
          Session log{" "}
          <span className="muted">
            ({visible.length === events.length
              ? events.length
              : `${visible.length} of ${events.length}`}
            )
          </span>
        </h2>
        <div className="log-controls">
          <label className="log-filter">
            <span className="muted">Show</span>
            <select value={filter} onChange={(e) => setFilter(e.target.value as Filter)}>
              {FILTERS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <button type="button" className="secondary" onClick={() => void load()}>
            Refresh
          </button>
          {filter === "nodes" && hasRetries && (
            <button
              type="button"
              className={`secondary ${showAllRuns ? "log-toggle--active" : ""}`}
              onClick={() => setShowAllRuns((v) => !v)}
              title={showAllRuns ? "Show only latest run per step" : "Show all retry runs"}
            >
              {showAllRuns ? "Latest only" : "All runs"}
            </button>
          )}
          <button type="button" className="secondary" onClick={() => setExpanded((open) => !open)}>
            {expanded ? "Collapse" : "Expand"}
          </button>
        </div>
      </div>

      {/* Summary bar */}
      {visible.length > 0 && (
        <div className="log-summary">
          <span className="log-summary-item">
            <span className="log-summary-icon">{"\u2705"}</span> {successCount} passed
          </span>
          {errorCount > 0 && (
            <span className="log-summary-item log-summary-item--error">
              <span className="log-summary-icon">{"\u274C"}</span> {errorCount} failed
            </span>
          )}
          <span className="log-summary-item">
            <span className="log-summary-icon">{"\u23F1\uFE0F"}</span>{" "}
            {formatDuration(totalDuration)} total
          </span>
          {totalTokens > 0 && (
            <span className="log-summary-item" title={`${totalInputTokens} input + ${totalOutputTokens} output`}>
              <span className="log-summary-icon">{"\uD83D\uDCCA"}</span>{" "}
              {formatTokenCount(totalInputTokens)} in &middot; {formatTokenCount(totalOutputTokens)} out
            </span>
          )}
          {live && (
            <span className="log-summary-item log-summary-item--live">
              <span className="log-live-dot" /> Live
            </span>
          )}
        </div>
      )}

      {error ? <div className="error-banner">{error}</div> : null}

      {expanded ? (
        visible.length === 0 ? (
          <p className="muted">
            {events.length === 0
              ? "No activity recorded yet."
              : "No events match this filter."}
          </p>
        ) : (
          <div className="log-grouped" ref={scrollRef} onScroll={handleScroll}>
            {grouped.map((group) => (
              <div key={group.phase} className="log-group">
                {filter === "nodes" && (
                  <div className="log-group-header">
                    <span className="log-group-label">{group.phaseLabel}</span>
                    <span className="log-group-line" />
                  </div>
                )}
                <ol className="log">
                  {group.events.map((event) => {
                    const elapsed = duration(event);
                    const name = nodeLabel(event);
                    const raw = rawLabel(event);
                    const tokens = tokenInfo(event);
                    const attempt = isRetryEvent(event, events);
                    const isExpanded = expandedEventId === event.id;
                    const hasDetails = !!(
                      event.payload.error?.message ||
                      event.payload.model ||
                      tokens
                    );

                    return (
                      <li
                        key={event.id}
                        className={`log-row log-row--${statusTone(event)} ${isExpanded ? "log-row--expanded" : ""} ${hasDetails ? "log-row--clickable" : ""}`}
                        onClick={hasDetails ? () => setExpandedEventId(isExpanded ? null : event.id) : undefined}
                        role={hasDetails ? "button" : undefined}
                        tabIndex={hasDetails ? 0 : undefined}
                        aria-expanded={hasDetails ? isExpanded : undefined}
                      >
                        <span className="log-icon" aria-hidden="true">
                          {statusIcon(event.payload.status)}
                        </span>
                        <div className="log-main">
                          <span className="log-label">
                            {name || <span className="muted">&mdash;</span>}
                            {attempt != null && (
                              <span className="log-attempt-badge">attempt {attempt}</span>
                            )}
                          </span>
                          {raw && !NODE_LABELS[raw] && raw !== name && (
                            <span className="log-raw mono">{raw}</span>
                          )}
                        </div>
                        <div className="log-meta">
                          {/* Model tag for LLM events */}
                          {event.payload.model && (
                            <span className="log-model-tag">{String(event.payload.model)}</span>
                          )}
                          {/* Token count */}
                          {tokens && (
                            <span className="log-token-tag" title={`${tokens.prompt} in / ${tokens.completion} out`}>
                              {tokens.prompt} in &middot; {tokens.completion} out
                            </span>
                          )}
                          {event.payload.status ? (
                            <span className={`status ${statusTone(event)}`}>
                              {event.payload.status}
                            </span>
                          ) : null}
                          {elapsed ? <span className="log-duration">{elapsed}</span> : null}
                        </div>
                        <span className="log-time mono">{clockTime(event.created_at)}</span>

                        {/* Inline error preview (always visible for errors) */}
                        {!isExpanded && event.payload.error?.message ? (
                          <div className="log-error-preview">
                            {String(event.payload.error.message).slice(0, 120)}
                            {String(event.payload.error.message).length > 120 && "..."}
                          </div>
                        ) : null}

                        {/* Expanded detail panel */}
                        {isExpanded && (
                          <div className="log-expanded-detail" onClick={(e) => e.stopPropagation()}>
                            {event.payload.error && (
                              <div className="log-detail-error">
                                <div className="log-detail-error-header">
                                  {event.payload.error.type && (
                                    <code className="log-detail-error-type">
                                      {String(event.payload.error.type)}
                                    </code>
                                  )}
                                </div>
                                <pre className="log-detail-error-msg">
                                  {String(event.payload.error.message ?? "")}
                                </pre>
                              </div>
                            )}
                            <dl className="log-detail-fields">
                              {event.payload.model && (
                                <>
                                  <dt>Model</dt>
                                  <dd><code>{String(event.payload.model)}</code></dd>
                                </>
                              )}
                              {event.payload.agent && (
                                <>
                                  <dt>Agent</dt>
                                  <dd><code>{String(event.payload.agent)}</code></dd>
                                </>
                              )}
                              {tokens && (
                                <>
                                  <dt>Tokens</dt>
                                  <dd>
                                    {tokens.prompt} prompt + {tokens.completion} completion = {tokens.total} total
                                  </dd>
                                </>
                              )}
                              {typeof event.payload.duration_ms === "number" && (
                                <>
                                  <dt>Duration</dt>
                                  <dd>{formatDuration(event.payload.duration_ms)}</dd>
                                </>
                              )}
                              <dt>Event type</dt>
                              <dd><code>{event.event_type}</code></dd>
                              <dt>Time</dt>
                              <dd>{new Date(event.created_at).toLocaleString()}</dd>
                            </dl>
                          </div>
                        )}
                      </li>
                    );
                  })}
                </ol>
              </div>
            ))}
          </div>
        )
      ) : null}
    </section>
  );
}
