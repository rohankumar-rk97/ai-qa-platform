import type {
  PullRequest,
  RequirementValidationResult,
  Requirement,
  CriteriaStatus,
} from "../api/types";

interface Props {
  pullRequest: PullRequest;
  requirement: Requirement | null;
  validation: RequirementValidationResult | null;
}

const STATUS_ICON: Record<CriteriaStatus, string> = {
  fully_met: "\u2705",
  partially_met: "\u26A0\uFE0F",
  not_met: "\u274C",
  cannot_determine: "\u2753",
};

const STATUS_LABEL: Record<CriteriaStatus, string> = {
  fully_met: "Implemented",
  partially_met: "Partial",
  not_met: "Missing",
  cannot_determine: "Unclear",
};

export function PRAnalysisPanel({ pullRequest, requirement, validation }: Props) {
  const aligned = validation?.aligned ?? null;

  return (
    <section className="panel pr-analysis-panel">
      <h2>PR Analysis &amp; Development Confirmation</h2>

      <div className="pr-analysis-header">
        <div>
          <strong>Pull Request:</strong>{" "}
          <a href={pullRequest.url} target="_blank" rel="noreferrer">
            {pullRequest.title}
          </a>
        </div>
        <div className="muted">
          {pullRequest.source_branch} → {pullRequest.target_branch} · Status: {pullRequest.status}
        </div>
      </div>

      {/* Overall verdict */}
      <div className="pr-analysis-verdict">
        {aligned === true && (
          <div className="verdict verdict--pass">
            <span className="verdict-icon">{"\u2705"}</span>
            <div>
              <strong>Development matches the ticket</strong>
              <p className="muted">
                The code changes in this PR are aligned with the requirements and acceptance criteria
                defined in the ticket.
              </p>
            </div>
          </div>
        )}
        {aligned === false && (
          <div className="verdict verdict--fail">
            <span className="verdict-icon">{"\u274C"}</span>
            <div>
              <strong>Development does NOT fully match the ticket</strong>
              <p className="muted">
                Discrepancies were found between the PR changes and the ticket requirements.
                Review the details below.
              </p>
            </div>
          </div>
        )}
        {aligned === null && (
          <div className="verdict verdict--pending">
            <span className="verdict-icon">{"\u23F3"}</span>
            <div>
              <strong>Validation pending</strong>
              <p className="muted">
                No linked commits were found on the ticket, or the validation has not run yet.
              </p>
            </div>
          </div>
        )}
      </div>

      {/* Acceptance Criteria Checklist */}
      {requirement && requirement.acceptance_criteria.length > 0 && (
        <div className="pr-analysis-criteria">
          <h3>Acceptance Criteria Checklist</h3>
          <table>
            <thead>
              <tr>
                <th>Status</th>
                <th>Criterion</th>
                <th>Details</th>
              </tr>
            </thead>
            <tbody>
              {requirement.acceptance_criteria.map((ac) => {
                const assessment = validation?.criteria_assessment.find(
                  (ca) => ca.criterion === ac.text || ca.criterion.includes(ac.text.slice(0, 40))
                );
                const status = assessment?.status ?? "cannot_determine";
                return (
                  <tr key={ac.id}>
                    <td>
                      <span title={STATUS_LABEL[status]}>
                        {STATUS_ICON[status]} {STATUS_LABEL[status]}
                      </span>
                    </td>
                    <td>{ac.text}</td>
                    <td className="muted">
                      {assessment
                        ? assessment.status === "fully_met"
                          ? assessment.evidence || "Covered"
                          : assessment.gap_description || assessment.evidence || "—"
                        : "Not analysed"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Discrepancies / Extra changes */}
      {validation && validation.discrepancies.length > 0 && (
        <div className="pr-analysis-discrepancies">
          <h3>Issues Found</h3>
          <ul>
            {validation.discrepancies.map((d, idx) => (
              <li key={idx}>
                <strong className={`severity severity--${d.severity}`}>{d.severity}</strong>{" "}
                <span className="mono">{d.file_path}</span> — {d.description}
                {d.related_requirement && (
                  <span className="muted"> (re: {d.related_requirement})</span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {validation && validation.extra_changes_summary && (
        <div className="pr-analysis-extra">
          <h3>Extra Changes (not in ticket scope)</h3>
          <p>{validation.extra_changes_summary}</p>
        </div>
      )}

      {/* Coverage summary */}
      {validation && (
        <div className="pr-analysis-coverage">
          <div className="score-row">
            <div className="score">
              <span className="muted">Criteria Coverage</span>
              <strong>{Math.round(validation.coverage_ratio * 100)}%</strong>
            </div>
            <div className="score">
              <span className="muted">Discrepancies</span>
              <strong>{validation.discrepancies.length}</strong>
            </div>
            <div className="score">
              <span className="muted">Verdict</span>
              <strong>{validation.aligned ? "Aligned" : "Misaligned"}</strong>
            </div>
          </div>
        </div>
      )}

      {/* Recommendations */}
      {validation && validation.recommendations.length > 0 && (
        <div className="pr-analysis-recommendations">
          <h3>Recommendations</h3>
          <ul>
            {validation.recommendations.map((rec, idx) => (
              <li key={idx}>{rec}</li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
