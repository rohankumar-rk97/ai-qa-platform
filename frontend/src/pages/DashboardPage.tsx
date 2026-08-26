import { useCallback, useEffect, useState } from "react";
import { ApiError, api } from "../api/client";
import type { WorkflowSummary } from "../api/types";
import { navigate } from "../router";

export function DashboardPage() {
  const [items, setItems] = useState<WorkflowSummary[]>([]);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await api.listWorkflows();
      setItems(data);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load workflows");
    }
  }, []);

  useEffect(() => {
    void load();
    const interval = setInterval(() => void load(), 10000);
    return () => clearInterval(interval);
  }, [load]);

  const completedCount = items.filter((i) => i.status === "completed").length;
  const automatedCount = items.filter((i) => i.has_automation).length;
  const prCount = items.filter((i) => i.pull_request_url).length;

  return (
    <div className="stack">
      {error && <div className="error-banner">{error}</div>}

      {/* Dual CTA Cards */}
      <div className="dashboard-cards">
        <div className="cta-card" onClick={() => navigate("/generate")}>
          <h3>Generate Test Cases</h3>
          <p className="muted">
            Enter a ticket ID and get structured test cases in minutes.
          </p>
          <span className="cta-link">Start Phase 1 &rarr;</span>
        </div>
        <div className="cta-card" onClick={() => navigate("/automate")}>
          <h3>Automate from Excel</h3>
          <p className="muted">
            Upload an Excel file with test cases to generate code and create a PR.
          </p>
          <span className="cta-link">Start Phase 2 &rarr;</span>
        </div>
      </div>

      {/* Quick Stats */}
      <div className="quick-stats">
        <div className="stat">
          <span className="stat-value">{completedCount}</span>
          <span className="stat-label">Generated</span>
        </div>
        <div className="stat">
          <span className="stat-value">{automatedCount}</span>
          <span className="stat-label">Automated</span>
        </div>
        <div className="stat">
          <span className="stat-value">{prCount}</span>
          <span className="stat-label">PRs Created</span>
        </div>
      </div>

      {/* Recent Activity */}
      <div className="activity-section">
        <h3>Recent Activity</h3>
        <table className="activity-table">
          <thead>
            <tr>
              <th>Type</th>
              <th>Ticket</th>
              <th>Status</th>
              <th>Output</th>
              <th>Time</th>
            </tr>
          </thead>
          <tbody>
            {items.slice(0, 10).map((item) => (
              <tr
                key={item.id}
                className="activity-row"
                onClick={() => {
                  const path = item.workflow_type === "automation"
                    ? `/automate/${encodeURIComponent(item.id)}`
                    : `/generate/${encodeURIComponent(item.id)}`;
                  navigate(path);
                }}
              >
                <td>
                  <span className={`type-badge type-badge--${item.workflow_type === "automation" ? "auto" : "gen"}`}>
                    {item.workflow_type === "automation" ? "Auto" : "Gen"}
                  </span>
                </td>
                <td>{item.ticket_id}</td>
                <td>
                  <StatusDot status={item.status} /> {item.status}
                </td>
                <td>
                  {item.pull_request_url ? (
                    <a
                      href={item.pull_request_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      onClick={(e) => e.stopPropagation()}
                    >
                      View PR
                    </a>
                  ) : item.status === "completed" && !item.has_automation ? (
                    <a
                      href={api.downloadExcel(item.id)}
                      onClick={(e) => e.stopPropagation()}
                      download
                    >
                      Excel
                    </a>
                  ) : (
                    <span className="muted">&mdash;</span>
                  )}
                </td>
                <td className="muted">{formatTime(item.updated_at)}</td>
              </tr>
            ))}
            {items.length === 0 && (
              <tr>
                <td colSpan={5} className="muted">
                  No workflows yet. Start by generating test cases!
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function StatusDot({ status }: { status: string }) {
  const color =
    status === "completed"
      ? "var(--ok)"
      : status === "running"
        ? "var(--accent)"
        : status === "failed"
          ? "var(--danger)"
          : "var(--ink-muted)";
  return (
    <span
      className="status-dot"
      style={{ background: color, width: 8, height: 8, borderRadius: "50%", display: "inline-block" }}
    />
  );
}

function formatTime(iso: string): string {
  const date = new Date(iso);
  const now = new Date();
  const diff = now.getTime() - date.getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  return date.toLocaleDateString();
}
