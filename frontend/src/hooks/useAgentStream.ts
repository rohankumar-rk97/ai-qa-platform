import { useCallback, useEffect, useRef, useState } from "react";

// ─── SSE Event Types (mirror backend/app/api/streaming.py) ──────────────────

export interface NodeStartEvent {
  type: "node_start";
  node: string;
}

export interface NodeCompleteEvent {
  type: "node_complete";
  node: string;
  duration_ms?: number;
  output?: Record<string, unknown>;
}

export interface ThoughtChunkEvent {
  type: "thought_chunk";
  node?: string;
  agent?: string;
  content: string;
}

export interface ToolCallEvent {
  type: "tool_call";
  tool: string;
  input: unknown;
}

export interface StatusChangeEvent {
  type: "status_change";
  status: string;
  node?: string;
}

export interface AttachmentContextEvent {
  type: "attachment_context";
  node?: string;
  figma_designs: Array<{
    file_name: string;
    file_key: string;
    url: string;
    frames_count: number;
    components_count: number;
    text_content_count: number;
    comments_count: number;
    frame_names: string[];
    component_names: string[];
  }>;
  parsed_documents: Array<{
    filename: string;
    content_type: string;
    page_count: number | null;
  }>;
  total_attachments_found: number;
  total_parsed: number;
  extraction_errors: string[];
}

export interface StreamEndEvent {
  type: "stream_end";
  status: string;
}

export type StreamEvent =
  | NodeStartEvent
  | NodeCompleteEvent
  | ThoughtChunkEvent
  | ToolCallEvent
  | AttachmentContextEvent
  | StatusChangeEvent
  | StreamEndEvent;

// ─── Hook State ──────────────────────────────────────────────────────────────

export interface AgentStreamState {
  /** The currently executing LangGraph node name, or null if idle/complete. */
  activeNode: string | null;
  /** Concatenated reasoning text from thought_chunk events. */
  reasoningLog: string;
  /** Accumulated tool execution events. */
  toolCalls: Array<{ tool: string; input: unknown }>;
  /** Ordered list of completed node names for pipeline visualization. */
  completedNodes: string[];
  /** Current workflow status as reported by the stream. */
  status: string | null;
  /** Attachment/Figma extraction context received from the stream. */
  attachmentContext: AttachmentContextEvent | null;
  /** Whether the stream is currently connected. */
  connected: boolean;
  /** Error message if the stream connection failed. */
  error: string | null;
  /** True when the SSE connection has permanently failed and the UI should fall back to polling. */
  fallbackToPolling: boolean;
}

const API_BASE = (import.meta.env.VITE_API_URL ?? "").replace(/\/$/, "");

/**
 * Custom React hook that connects to the workflow SSE stream and manages
 * real-time agent execution state.
 *
 * @param runId - The workflow run UUID to subscribe to.
 * @param workItemId - Optional work item ID passed as query param.
 * @param enabled - Whether the stream should be active (default: true).
 */
export function useAgentStream(
  runId: string | null,
  workItemId?: string,
  enabled = true,
): AgentStreamState {
  const [state, setState] = useState<AgentStreamState>({
    activeNode: null,
    reasoningLog: "",
    toolCalls: [],
    completedNodes: [],
    status: null,
    attachmentContext: null,
    connected: false,
    error: null,
    fallbackToPolling: false,
  });

  const eventSourceRef = useRef<EventSource | null>(null);
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const reconnectAttemptsRef = useRef(0);
  const MAX_RECONNECT_ATTEMPTS = 5;

  const cleanup = useCallback(() => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      eventSourceRef.current = null;
    }
    if (reconnectTimerRef.current) {
      clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
    }
  }, []);

  useEffect(() => {
    if (!runId || !enabled) {
      cleanup();
      return;
    }

    const connect = () => {
      cleanup();

      const params = new URLSearchParams();
      if (workItemId) params.set("work_item_id", workItemId);
      const query = params.toString();
      const url = `${API_BASE}/api/v1/runs/${runId}/stream${query ? `?${query}` : ""}`;

      const es = new EventSource(url);
      eventSourceRef.current = es;

      es.onopen = () => {
        reconnectAttemptsRef.current = 0;
        setState((s) => ({ ...s, connected: true, error: null }));
      };

      es.onerror = () => {
        setState((s) => ({ ...s, connected: false }));
        es.close();
        eventSourceRef.current = null;

        // Auto-reconnect with exponential backoff.
        if (reconnectAttemptsRef.current < MAX_RECONNECT_ATTEMPTS) {
          const delay = Math.min(1000 * 2 ** reconnectAttemptsRef.current, 30000);
          reconnectAttemptsRef.current += 1;
          reconnectTimerRef.current = setTimeout(connect, delay);
        } else {
          setState((s) => ({
            ...s,
            error: "Stream connection lost. Falling back to polling.",
            fallbackToPolling: true,
          }));
        }
      };

      // Named event listeners matching the SSE event types from the backend.
      es.addEventListener("node_start", (e: MessageEvent) => {
        const data = JSON.parse(e.data) as NodeStartEvent;
        setState((s) => ({ ...s, activeNode: data.node }));
      });

      es.addEventListener("node_complete", (e: MessageEvent) => {
        const data = JSON.parse(e.data) as NodeCompleteEvent;
        setState((s) => ({
          ...s,
          activeNode: null,
          completedNodes: s.completedNodes.includes(data.node)
            ? s.completedNodes
            : [...s.completedNodes, data.node],
        }));
      });

      es.addEventListener("thought_chunk", (e: MessageEvent) => {
        const data = JSON.parse(e.data) as ThoughtChunkEvent;
        setState((s) => ({
          ...s,
          reasoningLog: s.reasoningLog + data.content + "\n",
        }));
      });

      es.addEventListener("tool_call", (e: MessageEvent) => {
        const data = JSON.parse(e.data) as ToolCallEvent;
        setState((s) => ({
          ...s,
          toolCalls: [...s.toolCalls, { tool: data.tool, input: data.input }],
        }));
      });

      es.addEventListener("attachment_context", (e: MessageEvent) => {
        const data = JSON.parse(e.data) as AttachmentContextEvent;
        setState((s) => ({ ...s, attachmentContext: data }));
      });

      es.addEventListener("status_change", (e: MessageEvent) => {
        const data = JSON.parse(e.data) as StatusChangeEvent;
        setState((s) => ({ ...s, status: data.status }));
      });

      es.addEventListener("stream_end", (e: MessageEvent) => {
        const data = JSON.parse(e.data) as StreamEndEvent;
        setState((s) => ({
          ...s,
          status: data.status,
          activeNode: null,
          connected: false,
        }));
        es.close();
        eventSourceRef.current = null;
      });

      es.addEventListener("heartbeat", () => {
        // No-op; keeps the connection alive.
      });
    };

    connect();

    return cleanup;
  }, [runId, workItemId, enabled, cleanup]);

  return state;
}
