import type { AutomationCandidacyResult } from "../../api/types";

interface CandidacyScoreProps {
  result: AutomationCandidacyResult;
}

export function CandidacyScore({ result }: CandidacyScoreProps) {
  const level =
    result.automation_score >= 60 ? "high" : result.automation_score >= 35 ? "medium" : "low";

  return (
    <div className={`candidacy-score candidacy-score--${level}`}>
      <div className="candidacy-header">
        <span className="candidacy-value">{result.automation_score}/100</span>
        <span className={`candidacy-badge candidacy-badge--${result.candidate ? "yes" : "no"}`}>
          {result.recommendation.replace(/_/g, " ")}
        </span>
        <span className="candidacy-surface">{result.surface.toUpperCase()}</span>
      </div>
      {result.factors_for.length > 0 && (
        <div className="candidacy-factors">
          {result.factors_for.map((f, i) => (
            <span key={i} className="factor factor--positive">
              +{f}
            </span>
          ))}
        </div>
      )}
      {result.factors_against.length > 0 && (
        <div className="candidacy-factors">
          {result.factors_against.map((f, i) => (
            <span key={i} className="factor factor--negative">
              -{f}
            </span>
          ))}
        </div>
      )}
      {result.reusable_page_objects.length > 0 && (
        <p className="candidacy-reuse muted">
          Reuse: {result.reusable_page_objects.join(", ")}
        </p>
      )}
    </div>
  );
}
