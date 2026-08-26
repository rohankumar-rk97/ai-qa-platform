import type { CodeValidationResult, ExecutionResult } from "../../api/types";

interface ValidationSummaryProps {
  codeValidation: CodeValidationResult | null;
  executionResult: ExecutionResult | null;
}

export function ValidationSummary({ codeValidation, executionResult }: ValidationSummaryProps) {
  return (
    <div className="validation-summary">
      {codeValidation && (
        <div className="validation-badges">
          <Badge pass={codeValidation.compile_passed} label="Compile" />
          <Badge pass={codeValidation.lint_passed} label="Lint" />
          <Badge pass={codeValidation.tests_passed} label="Tests" />
        </div>
      )}
      {executionResult && (
        <div className="execution-summary">
          <Badge pass={executionResult.exit_code === 0} label="Execution" />
          <span className="muted">
            {executionResult.duration_seconds.toFixed(1)}s |{" "}
            {executionResult.failed_tests.length === 0
              ? "All passed"
              : `${executionResult.failed_tests.length} failed`}
          </span>
        </div>
      )}
    </div>
  );
}

function Badge({ pass, label }: { pass: boolean; label: string }) {
  return (
    <span className={`validation-badge ${pass ? "validation-badge--pass" : "validation-badge--fail"}`}>
      {pass ? "\u2713" : "\u2717"} {label}
    </span>
  );
}
