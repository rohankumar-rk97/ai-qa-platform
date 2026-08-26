import type { TestCase } from "../../api/types";

interface ExcelPreviewProps {
  cases: TestCase[];
}

export function ExcelPreview({ cases }: ExcelPreviewProps) {
  const candidates = cases.filter((tc) => tc.automation_candidate);
  const skipped = cases.length - candidates.length;

  return (
    <div className="excel-preview">
      <table className="preview-table">
        <thead>
          <tr>
            <th>ID</th>
            <th>Title</th>
            <th>Auto</th>
            <th>Priority</th>
          </tr>
        </thead>
        <tbody>
          {candidates.slice(0, 10).map((tc) => (
            <tr key={tc.id}>
              <td>{tc.id}</td>
              <td>{tc.title}</td>
              <td className="badge badge--ok">Y</td>
              <td>{tc.priority}</td>
            </tr>
          ))}
          {candidates.length > 10 && (
            <tr>
              <td colSpan={4} className="muted">
                ... {candidates.length - 10} more candidates
              </td>
            </tr>
          )}
        </tbody>
      </table>
      {skipped > 0 && (
        <p className="muted">
          Skipping: {skipped} manual-only / duplicate test case{skipped > 1 ? "s" : ""}
        </p>
      )}
    </div>
  );
}
