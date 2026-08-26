import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import type { AutomationExecutionDetail, WorkflowEvent, WorkflowStatus } from "../../api/types";
import { ProgressBar } from "../common/ProgressBar";
import { DOMInspectionPanel } from "./DOMInspectionPanel";

interface AutomateProgressProps {
  detail: AutomationExecutionDetail;
  workflowId: string;
}

interface NodeStatus {
  id: string;
  label: string;
  status: "pending" | "active" | "done" | "retrying";
  duration?: number;
  attempt?: number;
}

const NODE_DEFS = [
  { id: "parse_excel", label: "Parse Excel" },
  { id: "filter_candidates", label: "Filter candidates" },
  { id: "plan_automation", label: "Plan automation" },
  { id: "analyze_repository", label: "Analyze repository" },
  { id: "inspect_dom", label: "Inspect DOM" },
  { id: "generate_automation", label: "Generate test code" },
  { id: "validate_automation", label: "Validate code" },
  { id: "execute_tests", label: "Run tests" },
  { id: "analyze_execution", label: "Analyze results" },
  { id: "create_git_branch", label: "Create branch" },
  { id: "commit_changes", label: "Commit changes" },
  { id: "push_branch", label: "Push branch" },
  { id: "final_approval", label: "Awaiting approval" },
  { id: "create_pull_request", label: "Create PR" },
];

function buildNodeStatuses(events: WorkflowEvent[], currentNode: string | null): NodeStatus[] {
  // Count completions per node to detect retries
  const completions = new Map<string, { count: number; lastDuration: number }>();
  for (const ev of events) {
    if (ev.event_type === "workflow.node.completed" && ev.payload.node) {
      const node = ev.payload.node as string;
      const prev = completions.get(node) || { count: 0, lastDuration: 0 };
      completions.set(node, {
        count: prev.count + 1,
        lastDuration: (ev.payload.duration_ms as number) || 0,
      });
    }
  }

  return NODE_DEFS.map((def) => {
    const completed = completions.get(def.id);
    const isCurrentNode = currentNode === def.id;

    if (isCurrentNode && !completed) {
      return { ...def, status: "active" as const };
    }
    if (isCurrentNode && completed) {
      // Node completed before but we're back on it = retry
      return {
        ...def,
        status: "retrying" as const,
        attempt: completed.count + 1,
        duration: completed.lastDuration,
      };
    }
    if (completed) {
      // Special: generate_automation/validate_automation may have multiple completions
      const attempt = (def.id === "generate_automation" || def.id === "validate_automation")
        ? completed.count
        : undefined;
      return {
        ...def,
        status: "done" as const,
        duration: completed.lastDuration,
        attempt,
      };
    }
    return { ...def, status: "pending" as const };
  });
}

function formatDuration(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)}ms`;
  const secs = ms / 1000;
  if (secs < 60) return `${secs.toFixed(1)}s`;
  const mins = Math.floor(secs / 60);
  const remainingSecs = Math.round(secs % 60);
  return `${mins}m ${remainingSecs}s`;
}

function formatElapsed(startTime: string): string {
  const start = new Date(startTime).getTime();
  const elapsed = Date.now() - start;
  const mins = Math.floor(elapsed / 60000);
  const secs = Math.floor((elapsed % 60000) / 1000);
  if (mins === 0) return `${secs}s`;
  return `${mins}m ${secs}s`;
}

export function AutomateProgress({ detail, workflowId }: AutomateProgressProps) {
  const [events, setEvents] = useState<WorkflowEvent[]>([]);
  const [currentNode, setCurrentNode] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [workflowStatus, setWorkflowStatus] = useState<WorkflowStatus>("running");
  const [startedAt, setStartedAt] = useState<string | null>(null);
  const [elapsed, setElapsed] = useState("");

  // Poll events for real-time node progress
  const fetchEvents = useCallback(async () => {
    try {
      const [evs, status] = await Promise.all([
        api.getEvents(workflowId, 50),
        api.getStatus(workflowId),
      ]);
      setEvents(evs);
      setCurrentNode(status.node);
      setStatusMessage(status.message);
      setWorkflowStatus(status.status as WorkflowStatus);
      if (evs.length > 0 && !startedAt) {
        setStartedAt(evs[0].created_at);
      }
    } catch {
      // Silently ignore polling errors
    }
  }, [workflowId, startedAt]);

  useEffect(() => {
    fetchEvents();
    const interval = setInterval(fetchEvents, 3000);
    return () => clearInterval(interval);
  }, [fetchEvents]);

  // Update elapsed timer every second
  useEffect(() => {
    if (!startedAt) return;
    const tick = () => setElapsed(formatElapsed(startedAt));
    tick();
    const interval = setInterval(tick, 1000);
    return () => clearInterval(interval);
  }, [startedAt]);

  const nodeStatuses = buildNodeStatuses(events, currentNode);
  const doneCount = nodeStatuses.filter((n) => n.status === "done").length;
  const pct = Math.round((doneCount / NODE_DEFS.length) * 100);

  // Detect retry loop
  const genAttempts = nodeStatuses.find((n) => n.id === "generate_automation");
  const retryInfo = genAttempts?.attempt && genAttempts.attempt > 1
    ? `Attempt ${genAttempts.attempt}/3`
    : null;

  return (
    <div className="automate-progress">
      <div className="progress-header">
        <h2>
          Automating {detail.automation_candidates.length || detail.test_cases.length} Test Cases
        </h2>
        {elapsed && <span className="elapsed-timer">{elapsed}</span>}
      </div>

      <div className="current-status">
        <span className={`status-indicator status-indicator--${workflowStatus}`} />
        <span className="status-text">
          {statusMessage || `Status: ${workflowStatus}`}
        </span>
      </div>

      <ProgressBar percent={pct} />

      {retryInfo && (
        <div className="retry-banner">
          Code validation failed — regenerating ({retryInfo})
        </div>
      )}

      <ul className="progress-steps">
        {nodeStatuses.map((node) => {
          let icon = "\u25CB"; // empty circle
          let cls = "step-pending";
          if (node.status === "done") {
            icon = "\u2713";
            cls = "step-done";
          } else if (node.status === "active") {
            icon = "\u25CF";
            cls = "step-active";
          } else if (node.status === "retrying") {
            icon = "\u21BB"; // retry arrow
            cls = "step-retrying";
          }

          return (
            <li key={node.id} className={`progress-step ${cls}`}>
              <span className="step-icon">{icon}</span>
              <span className="step-label">{node.label}</span>
              {node.duration !== undefined && node.duration > 0 && (
                <span className="step-duration">{formatDuration(node.duration)}</span>
              )}
              {node.status === "retrying" && node.attempt && (
                <span className="step-attempt">attempt {node.attempt}/3</span>
              )}
              {node.status === "active" && (
                <span className="step-spinner" />
              )}
            </li>
          );
        })}
      </ul>

      {detail.dom_snapshots.length > 0 && (
        <DOMInspectionPanel snapshots={detail.dom_snapshots} />
      )}
    </div>
  );
}
