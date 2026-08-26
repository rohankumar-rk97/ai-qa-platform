import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import type { TestGenerationDetail, WorkflowEvent, WorkflowStatus } from "../../api/types";
import { ProgressBar } from "../common/ProgressBar";

interface GenerateProgressProps {
  detail: TestGenerationDetail;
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
  { id: "fetch_ticket", label: "Fetch ticket" },
  { id: "extract_attachments", label: "Extract attachments & designs" },
  { id: "retrieve_knowledge", label: "Load knowledge" },
  { id: "analyze_requirement", label: "Analyze requirement" },
  { id: "validate_requirement_alignment", label: "Validate code vs requirement" },
  { id: "generate_scenarios", label: "Generate scenarios" },
  { id: "generate_test_cases", label: "Generate test cases" },
  { id: "review_test_cases", label: "Review & validate" },
  { id: "dedup_check", label: "Check for duplicates" },
  { id: "automation_candidacy", label: "Assess automation fit" },
  { id: "approval_gate", label: "Awaiting approval" },
  { id: "export_excel", label: "Export Excel" },
];

function buildNodeStatuses(events: WorkflowEvent[], currentNode: string | null): NodeStatus[] {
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

    if (isCurrentNode && !completed) return { ...def, status: "active" as const };
    if (isCurrentNode && completed) {
      return { ...def, status: "retrying" as const, attempt: completed.count + 1, duration: completed.lastDuration };
    }
    if (completed) {
      const attempt = def.id === "generate_test_cases" ? completed.count : undefined;
      return { ...def, status: "done" as const, duration: completed.lastDuration, attempt };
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

export function GenerateProgress({ detail, workflowId }: GenerateProgressProps) {
  const [events, setEvents] = useState<WorkflowEvent[]>([]);
  const [currentNode, setCurrentNode] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [workflowStatus, setWorkflowStatus] = useState<WorkflowStatus>("running");
  const [startedAt, setStartedAt] = useState<string | null>(null);
  const [elapsed, setElapsed] = useState("");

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
      // Silently ignore
    }
  }, [workflowId, startedAt]);

  useEffect(() => {
    fetchEvents();
    const interval = setInterval(fetchEvents, 3000);
    return () => clearInterval(interval);
  }, [fetchEvents]);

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

  return (
    <div className="generate-progress">
      <div className="progress-header">
        <h2>Generating Test Cases for {detail.ticket_id}</h2>
        {elapsed && <span className="elapsed-timer">{elapsed}</span>}
      </div>

      <div className="current-status">
        <span className={`status-indicator status-indicator--${workflowStatus}`} />
        <span className="status-text">
          {statusMessage || `Status: ${workflowStatus}`}
        </span>
      </div>

      <ProgressBar percent={pct} />

      <ul className="progress-steps">
        {nodeStatuses.map((node) => {
          let icon = "\u25CB";
          let cls = "step-pending";
          if (node.status === "done") {
            icon = "\u2713";
            cls = "step-done";
          } else if (node.status === "active") {
            icon = "\u25CF";
            cls = "step-active";
          } else if (node.status === "retrying") {
            icon = "\u21BB";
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
              {node.status === "active" && <span className="step-spinner" />}
            </li>
          );
        })}
      </ul>

      {/* Live preview of intermediate results */}
      {detail.test_cases.length > 0 && (
        <div className="live-preview">
          <h4>Test cases generated so far: {detail.test_cases.length}</h4>
        </div>
      )}
    </div>
  );
}
