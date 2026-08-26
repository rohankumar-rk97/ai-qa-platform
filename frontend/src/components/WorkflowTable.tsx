import type { WorkflowSummary } from "../api/types";
import { StatusBadge } from "./StatusBadge";

export function WorkflowTable({ items }: { items: WorkflowSummary[] }) {
  if (items.length === 0) {
    return <p className="muted">No workflows yet. Start one above.</p>;
  }

  return (
    <div className="panel">
      <h2>Recent Workflows</h2>
      <table>
        <thead>
          <tr>
            <th>Ticket</th>
            <th>Status</th>
            <th>Test Cases</th>
            <th>Automation</th>
            <th>PR</th>
          </tr>
        </thead>
        <tbody>
          {items.map((wf) => (
            <tr key={wf.id}>
              <td>
                <a href={`/workflows/${encodeURIComponent(wf.id)}`}>{wf.ticket_id}</a>
                <div className="muted mono">{wf.repository}</div>
              </td>
              <td>
                <StatusBadge status={wf.status} />
              </td>
              <td>{wf.test_case_count}</td>
              <td>{wf.has_automation ? "Yes" : "—"}</td>
              <td>
                {wf.pull_request_url ? (
                  <a href={wf.pull_request_url} target="_blank" rel="noreferrer">
                    Open
                  </a>
                ) : (
                  "—"
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
