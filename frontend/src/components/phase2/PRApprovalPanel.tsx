import { useState } from "react";
import type { ApprovalDecision, AutomationExecutionDetail } from "../../api/types";
import { GeneratedFilesTree } from "./GeneratedFilesTree";
import { ValidationSummary } from "./ValidationSummary";

interface PRApprovalPanelProps {
  detail: AutomationExecutionDetail;
  busy: boolean;
  onDecision: (decision: ApprovalDecision, feedback?: string) => void;
}

export function PRApprovalPanel({ detail, busy, onDecision }: PRApprovalPanelProps) {
  const [feedback, setFeedback] = useState("");

  const totalAdded = detail.code_changes.reduce((sum, c) => sum + c.lines_added, 0);
  const totalRemoved = detail.code_changes.reduce((sum, c) => sum + c.lines_removed, 0);

  return (
    <div className="pr-approval">
      <div className="pr-summary-card">
        <p>
          Files created: {detail.code_changes.length} | Lines added: {totalAdded} | Lines removed:{" "}
          {totalRemoved}
        </p>
      </div>

      <ValidationSummary
        codeValidation={detail.code_validation}
        executionResult={detail.execution_result}
      />

      <GeneratedFilesTree changes={detail.code_changes} />

      <label className="field">
        <span className="field-label">Feedback (optional)</span>
        <textarea
          value={feedback}
          onChange={(e) => setFeedback(e.target.value)}
          rows={3}
          disabled={busy}
        />
      </label>

      <div className="approval-actions">
        <button
          className="btn btn-primary"
          disabled={busy}
          onClick={() => onDecision("approve", feedback || undefined)}
        >
          Approve &amp; Create PR
        </button>
        <button
          className="btn btn-secondary"
          disabled={busy}
          onClick={() => onDecision("request_changes", feedback || undefined)}
        >
          Request Changes
        </button>
        <button
          className="btn btn-danger"
          disabled={busy}
          onClick={() => onDecision("reject", feedback || undefined)}
        >
          Reject
        </button>
      </div>

      {detail.pull_request && (
        <div className="pr-link">
          <a href={detail.pull_request.url} target="_blank" rel="noopener noreferrer">
            View PR: {detail.pull_request.title}
          </a>
        </div>
      )}
    </div>
  );
}
