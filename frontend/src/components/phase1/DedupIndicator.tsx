import type { DeduplicationResult } from "../../api/types";
import { ConfidenceBadge } from "../common/ConfidenceBadge";

interface DedupIndicatorProps {
  result: DeduplicationResult;
}

const STATUS_LABELS: Record<string, { label: string; cls: string }> = {
  new: { label: "New", cls: "dedup--new" },
  duplicate: { label: "Duplicate", cls: "dedup--duplicate" },
  extend: { label: "Extend", cls: "dedup--extend" },
  supersede: { label: "Supersede", cls: "dedup--supersede" },
};

export function DedupIndicator({ result }: DedupIndicatorProps) {
  const info = STATUS_LABELS[result.dedup_status] ?? STATUS_LABELS.new;

  return (
    <div className={`dedup-indicator ${info.cls}`}>
      <span className="dedup-status">{info.label}</span>
      <ConfidenceBadge value={result.confidence} />
      {result.matching_tests.length > 0 && (
        <div className="dedup-matches">
          <span className="muted">Matches: </span>
          {result.matching_tests.map((t, i) => (
            <code key={i} className="dedup-match">
              {t}
            </code>
          ))}
        </div>
      )}
      <p className="dedup-reasoning">{result.reasoning}</p>
    </div>
  );
}
