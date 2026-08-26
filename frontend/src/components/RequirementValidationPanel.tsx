import type { RequirementValidationResult, CriteriaStatus } from "../api/types";

interface Props {
  result: RequirementValidationResult;
}

const STATUS_LABELS: Record<CriteriaStatus, string> = {
  fully_met: "Fully Met",
  partially_met: "Partially Met",
  not_met: "Not Met",
  cannot_determine: "Unknown",
};

const STATUS_CLASS: Record<CriteriaStatus, string> = {
  fully_met: "badge--pass",
  partially_met: "badge--warn",
  not_met: "badge--fail",
  cannot_determine: "badge--muted",
};

function severityClass(severity: string): string {
  switch (severity) {
    case "critical":
    case "error":
      return "badge--fail";
    case "warning":
      return "badge--warn";
    default:
      return "badge--muted";
  }
}

export function RequirementValidationPanel({ result }: Props) {
  const pct = Math.round(result.coverage_ratio * 100);

  return (
    <section className="panel">
      <h2>
        Requirement vs Code Validation{" "}
        <span className={`validation-badge ${result.aligned ? "validation-badge--pass" : "validation-badge--fail"}`}>
          {result.aligned ? "\u2713 Aligned" : "\u2717 Misaligned"}
        </span>
      </h2>

      <p>{result.summary}</p>

      <div className="score-row">
        <div className="score">
          <span className="muted">Criteria Coverage</span>
          <strong>{pct}%</strong>
        </div>
        <div className="score">
          <span className="muted">Discrepancies</span>
          <strong>{result.discrepancies.length}</strong>
        </div>
      </div>

      {result.criteria_assessment.length > 0 && (
        <>
          <h3>Acceptance Criteria Assessment</h3>
          <table>
            <thead>
              <tr>
                <th>Criterion</th>
                <th>Status</th>
                <th>Evidence / Gap</th>
              </tr>
            </thead>
            <tbody>
              {result.criteria_assessment.map((item, idx) => (
                <tr key={idx}>
                  <td>{item.criterion}</td>
                  <td>
                    <span className={`validation-badge ${STATUS_CLASS[item.status]}`}>
                      {STATUS_LABELS[item.status]}
                    </span>
                  </td>
                  <td>
                    {item.status === "fully_met"
                      ? <span className="muted">{item.evidence || "Addressed in diff"}</span>
                      : <span>{item.gap_description || item.evidence || "—"}</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}

      {result.discrepancies.length > 0 && (
        <>
          <h3>Discrepancies</h3>
          <ul className="discrepancy-list">
            {result.discrepancies.map((d, idx) => (
              <li key={idx} className="discrepancy-item">
                <span className={`validation-badge ${severityClass(d.severity)}`}>
                  {d.severity}
                </span>{" "}
                <span className="mono">{d.file_path}</span>
                <div>{d.description}</div>
                {d.related_requirement && (
                  <div className="muted">Related: {d.related_requirement}</div>
                )}
              </li>
            ))}
          </ul>
        </>
      )}

      {result.extra_changes_summary && (
        <>
          <h3>Extra Changes (not in requirements)</h3>
          <p>{result.extra_changes_summary}</p>
        </>
      )}

      {result.recommendations.length > 0 && (
        <>
          <h3>Recommendations</h3>
          <ul>
            {result.recommendations.map((rec, idx) => (
              <li key={idx}>{rec}</li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
