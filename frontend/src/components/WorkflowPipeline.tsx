import type { WorkflowDetail, WorkflowStatus } from "../api/types";

const STEPS = [
  "Ticket",
  "Requirement",
  "Req. Validation",
  "Test Cases",
  "Validation",
  "Approval",
  "Automation",
  "Code Validation",
  "Execution",
  "PR",
] as const;

function activeIndex(status: WorkflowStatus, detail: WorkflowDetail): number {
  if (detail.pull_request) return 9;
  if (detail.execution_result) return 8;
  if (detail.code_validation) return 7;
  if (detail.automation_plans.length > 0 || detail.code_changes.length > 0) return 6;
  if (detail.approval_status) return 5;
  if (detail.test_validation) return 4;
  if (detail.test_cases.length > 0) return 3;
  if (detail.requirement_validation) return 2;
  if (detail.requirement) return 1;
  if (status === "completed") return 9;
  return 0;
}

export function WorkflowPipeline({ detail }: { detail: WorkflowDetail }) {
  const active = activeIndex(detail.status, detail);
  return (
    <ol className="pipeline">
      {STEPS.map((label, index) => {
        const className = index < active ? "done" : index === active ? "active" : "";
        return (
          <li key={label} className={className}>
            <span aria-hidden="true">{index < active ? "✓" : index === active ? "●" : "○"}</span>
            <div>
              <strong>{label}</strong>
              {index === active ? <div className="muted">Current focus</div> : null}
            </div>
          </li>
        );
      })}
    </ol>
  );
}
