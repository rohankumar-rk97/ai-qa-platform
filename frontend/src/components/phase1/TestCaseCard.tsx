import type { AutomationCandidacyResult, DeduplicationResult, TestCase } from "../../api/types";
import { Card } from "../common/Card";
import { CandidacyScore } from "./CandidacyScore";
import { DedupIndicator } from "./DedupIndicator";

interface TestCaseCardProps {
  testCase: TestCase;
  dedupResult?: DeduplicationResult;
  candidacyResult?: AutomationCandidacyResult;
}

export function TestCaseCard({ testCase, dedupResult, candidacyResult }: TestCaseCardProps) {
  const isDuplicate = dedupResult?.dedup_status === "duplicate";
  const subtitle = `Priority: ${testCase.priority} | Type: ${testCase.test_type}${
    candidacyResult ? ` | Surface: ${candidacyResult.surface.toUpperCase()}` : ""
  }`;

  const badge = isDuplicate ? (
    <span className="badge badge--warning">DUPLICATE</span>
  ) : candidacyResult?.candidate ? (
    <span className="badge badge--ok">Automate</span>
  ) : null;

  return (
    <Card title={`${testCase.id} ${testCase.title}`} subtitle={subtitle} badge={badge}>
      {candidacyResult && <CandidacyScore result={candidacyResult} />}
      {dedupResult && dedupResult.dedup_status !== "new" && (
        <DedupIndicator result={dedupResult} />
      )}

      <div className="tc-steps">
        <h4>Steps</h4>
        <ol>
          {testCase.steps.map((step) => (
            <li key={step.order} className="tc-step">
              <span className="tc-step-action">{step.action}</span>
              <span className="tc-step-expected">Expected: {step.expected_result}</span>
            </li>
          ))}
        </ol>
      </div>

      {testCase.preconditions.length > 0 && (
        <div className="tc-preconditions">
          <h4>Preconditions</h4>
          <ul>
            {testCase.preconditions.map((p, i) => (
              <li key={i}>{p}</li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  );
}
