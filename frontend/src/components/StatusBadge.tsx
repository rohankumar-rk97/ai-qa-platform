import type { WorkflowStatus } from "../api/types";

function tone(status: WorkflowStatus): "ok" | "warn" | "bad" | "" {
  if (status === "completed" || status === "approved") return "ok";
  if (status === "waiting_approval" || status === "running" || status === "queued") return "warn";
  if (
    status === "failed" ||
    status === "blocked" ||
    status === "rejected" ||
    status === "cancelled"
  ) {
    return "bad";
  }
  return "";
}

export function StatusBadge({ status }: { status: WorkflowStatus }) {
  return <span className={`status ${tone(status)}`}>{status}</span>;
}
