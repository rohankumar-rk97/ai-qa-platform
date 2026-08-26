import { useCallback, useEffect, useMemo, useRef } from "react";
import {
  ReactFlow,
  Background,
  type Node,
  type Edge,
  Position,
  MarkerType,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import Editor from "@monaco-editor/react";
import { Activity, GitPullRequest, Terminal, Workflow } from "lucide-react";
import { useAgentStream } from "../hooks/useAgentStream";
import { useWorkflowPolling } from "../hooks/useWorkflowPolling";
import { api } from "../api/client";
import type { WorkflowDetail } from "../api/types";
import { FigmaContextCard } from "./FigmaContextCard";
import type { AttachmentContextEvent } from "../hooks/useAgentStream";
import "./AgentRunDashboard.css";

// ─── Props ───────────────────────────────────────────────────────────────────

interface AgentRunDashboardProps {
  /** The workflow run ID to subscribe to. */
  runId: string;
  /** Full workflow detail (fetched by parent via polling or initial load). */
  detail: WorkflowDetail;
  /** Optional work item ID for SSE query param. */
  workItemId?: string;
}

// ─── Flow Graph Definition ───────────────────────────────────────────────────

const PIPELINE_NODES: Array<{ id: string; label: string }> = [
  { id: "fetch_ticket", label: "Requirements\nParsing" },
  { id: "generate_automation", label: "Test Code\nGeneration" },
  { id: "create_pull_request", label: "Azure Repos\nPR Creation" },
];

function buildFlowNodes(activeNode: string | null, completedNodes: string[]): Node[] {
  return PIPELINE_NODES.map((n, i) => {
    let nodeStatus: "active" | "completed" | "pending" = "pending";
    if (n.id === activeNode) nodeStatus = "active";
    else if (completedNodes.includes(n.id)) nodeStatus = "completed";

    return {
      id: n.id,
      position: { x: 50, y: 40 + i * 120 },
      data: { label: n.label },
      sourcePosition: Position.Bottom,
      targetPosition: Position.Top,
      className: `flow-node flow-node--${nodeStatus}`,
    };
  });
}

function buildFlowEdges(activeNode: string | null, completedNodes: string[]): Edge[] {
  const edges: Edge[] = [];
  for (let i = 0; i < PIPELINE_NODES.length - 1; i++) {
    const source = PIPELINE_NODES[i].id;
    const target = PIPELINE_NODES[i + 1].id;
    const isActive = source === activeNode || target === activeNode;
    const isCompleted =
      completedNodes.includes(source) && completedNodes.includes(target);

    edges.push({
      id: `${source}-${target}`,
      source,
      target,
      animated: isActive,
      style: {
        stroke: isCompleted ? "var(--ok)" : isActive ? "var(--accent)" : "var(--line)",
        strokeWidth: isActive ? 2.5 : 1.5,
      },
      markerEnd: { type: MarkerType.ArrowClosed },
    });
  }
  return edges;
}

// ─── Sub-components ──────────────────────────────────────────────────────────

function WorkItemCard({ detail }: { detail: WorkflowDetail }) {
  const req = detail.requirement;
  return (
    <div className="dashboard-card">
      <div className="card-header">
        <Activity size={16} />
        <span>Work Item</span>
      </div>
      <div className="card-body">
        <dl className="work-item-meta">
          <dt>ID</dt>
          <dd>{detail.ticket_id}</dd>
          <dt>Repository</dt>
          <dd>{detail.repository}</dd>
          {req && (
            <>
              <dt>Title</dt>
              <dd>{req.summary}</dd>
              <dt>Acceptance Criteria</dt>
              <dd>
                <ul className="criteria-list">
                  {req.acceptance_criteria.map((ac) => (
                    <li key={ac.id}>{ac.text}</li>
                  ))}
                </ul>
              </dd>
            </>
          )}
        </dl>
      </div>
    </div>
  );
}

function ReasoningPanel({ log }: { log: string }) {
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (containerRef.current) {
      containerRef.current.scrollTop = containerRef.current.scrollHeight;
    }
  }, [log]);

  return (
    <div className="dashboard-card reasoning-card">
      <div className="card-header">
        <Terminal size={16} />
        <span>Agent Reasoning</span>
      </div>
      <div className="reasoning-content" ref={containerRef}>
        <pre>{log || "Waiting for agent output..."}</pre>
      </div>
    </div>
  );
}

function ToolCallsPanel({ toolCalls }: { toolCalls: Array<{ tool: string; input: unknown }> }) {
  return (
    <div className="dashboard-card tool-calls-card">
      <div className="card-header">
        <Workflow size={16} />
        <span>Tool Executions ({toolCalls.length})</span>
      </div>
      <div className="tool-calls-content">
        {toolCalls.length === 0 ? (
          <p className="muted">No tool calls yet</p>
        ) : (
          <ul className="tool-calls-list">
            {toolCalls.map((tc, i) => (
              <li key={i} className="tool-call-item">
                <code className="tool-name">{tc.tool}</code>
                <pre className="tool-input">
                  {JSON.stringify(tc.input, null, 2)}
                </pre>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

function CodePreviewPanel({ detail }: { detail: WorkflowDetail }) {
  const codeContent = useMemo(() => {
    if (detail.code_changes.length === 0) return "// No generated code yet...";
    return detail.code_changes
      .map((change) => `// ${change.path}\n${change.unified_diff}`)
      .join("\n\n");
  }, [detail.code_changes]);

  return (
    <div className="dashboard-card code-card">
      <div className="card-header">
        <GitPullRequest size={16} />
        <span>Generated Code</span>
      </div>
      <div className="code-editor-wrapper">
        <Editor
          height="100%"
          language="typescript"
          theme="vs-dark"
          value={codeContent}
          options={{
            readOnly: true,
            minimap: { enabled: false },
            fontSize: 12,
            lineNumbers: "on",
            scrollBeyondLastLine: false,
            wordWrap: "on",
            automaticLayout: true,
          }}
        />
      </div>
      {detail.pull_request && (
        <div className="pr-action-bar">
          <a
            href={detail.pull_request.url}
            target="_blank"
            rel="noopener noreferrer"
            className="pr-link-button"
          >
            <GitPullRequest size={14} />
            View Pull Request
          </a>
        </div>
      )}
    </div>
  );
}

// ─── Main Dashboard ──────────────────────────────────────────────────────────

export function AgentRunDashboard({ runId, detail, workItemId }: AgentRunDashboardProps) {
  const stream = useAgentStream(runId, workItemId);

  // Graceful fallback: poll GET /api/v1/workflows/{id} when SSE stream drops.
  const { data: polledDetail } = useWorkflowPolling({
    fetcher: () => api.getWorkflow(runId),
    intervalMs: 3000,
    enabled: stream.fallbackToPolling,
    shouldStop: (d) =>
      ["completed", "failed", "rejected", "blocked", "cancelled"].includes(d.status),
  });

  // Use polled data when streaming is unavailable, otherwise use the passed-in detail.
  const activeDetail = polledDetail ?? detail;

  const nodes = useMemo(
    () => buildFlowNodes(stream.activeNode, stream.completedNodes),
    [stream.activeNode, stream.completedNodes],
  );
  const edges = useMemo(
    () => buildFlowEdges(stream.activeNode, stream.completedNodes),
    [stream.activeNode, stream.completedNodes],
  );

  const onInit = useCallback(() => {
    // ReactFlow initialized — no additional setup needed.
  }, []);

  return (
    <div className="agent-dashboard" role="region" aria-label="Agent Run Dashboard">
      {/* Connection status indicator */}
      <div className="stream-status">
        <span
          className={`status-dot ${stream.connected ? "status-dot--connected" : ""}`}
          aria-label={stream.connected ? "Stream connected" : "Stream disconnected"}
        />
        <span className="status-text">
          {stream.connected
            ? `Live — ${stream.activeNode ?? "idle"}`
            : stream.fallbackToPolling
              ? "Polling mode (stream unavailable)"
              : stream.error ?? "Connecting..."}
        </span>
      </div>

      <div className="dashboard-grid">
        {/* Column 1: Work Item & LangGraph Flow */}
        <div className="dashboard-col dashboard-col--left">
          <WorkItemCard detail={activeDetail} />
          {stream.attachmentContext && (
            <FigmaContextCard data={stream.attachmentContext as AttachmentContextEvent} />
          )}
          <div className="dashboard-card flow-card">
            <div className="card-header">
              <Workflow size={16} />
              <span>Pipeline</span>
            </div>
            <div className="flow-container">
              <ReactFlow
                nodes={nodes}
                edges={edges}
                onInit={onInit}
                fitView
                panOnDrag={false}
                zoomOnScroll={false}
                zoomOnPinch={false}
                zoomOnDoubleClick={false}
                nodesDraggable={false}
                nodesConnectable={false}
                elementsSelectable={false}
                proOptions={{ hideAttribution: true }}
              >
                <Background gap={16} size={1} />
              </ReactFlow>
            </div>
          </div>
        </div>

        {/* Column 2: Agent Brain & Logs */}
        <div className="dashboard-col dashboard-col--middle">
          <ReasoningPanel log={stream.reasoningLog} />
          <ToolCallsPanel toolCalls={stream.toolCalls} />
        </div>

        {/* Column 3: Test Code & PR Preview */}
        <div className="dashboard-col dashboard-col--right">
          <CodePreviewPanel detail={activeDetail} />
        </div>
      </div>
    </div>
  );
}
