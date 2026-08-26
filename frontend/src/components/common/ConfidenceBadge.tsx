interface ConfidenceBadgeProps {
  value: number;
  label?: string;
}

export function ConfidenceBadge({ value, label }: ConfidenceBadgeProps) {
  const pct = Math.round(value * 100);
  const level = pct >= 70 ? "high" : pct >= 40 ? "medium" : "low";

  return (
    <span className={`confidence-badge confidence-badge--${level}`} title={label}>
      {pct}%
    </span>
  );
}
