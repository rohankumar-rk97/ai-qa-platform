import { useState } from "react";
import type { ApprovalDecision } from "../../api/types";

interface ApprovalPanelProps {
  busy: boolean;
  excelUrl?: string;
  onDecision: (decision: ApprovalDecision, feedback?: string) => void;
}

export function ApprovalPanel({ busy, excelUrl, onDecision }: ApprovalPanelProps) {
  const [feedback, setFeedback] = useState("");

  return (
    <div className="approval-panel">
      <label className="field">
        <span className="field-label">Feedback (optional)</span>
        <textarea
          value={feedback}
          onChange={(e) => setFeedback(e.target.value)}
          placeholder="Add more edge cases for RTL language handling"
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
          Approve &amp; Download Excel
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

      {excelUrl && (
        <a href={excelUrl} className="btn btn-outline" download>
          Download Excel
        </a>
      )}
    </div>
  );
}
