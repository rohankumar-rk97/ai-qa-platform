import { useState } from "react";
import type { CodeChange } from "../../api/types";
import { DiffViewer } from "../common/DiffViewer";

interface GeneratedFilesTreeProps {
  changes: CodeChange[];
}

export function GeneratedFilesTree({ changes }: GeneratedFilesTreeProps) {
  const [expanded, setExpanded] = useState<string | null>(null);

  return (
    <div className="files-tree">
      <h3>Generated Files</h3>
      <ul className="file-list">
        {changes.map((change) => (
          <li key={change.path} className="file-item">
            <button
              className="file-toggle"
              onClick={() => setExpanded(expanded === change.path ? null : change.path)}
            >
              <span className={`file-icon file-icon--${change.change_type}`}>
                {change.change_type === "create" ? "+" : change.change_type === "delete" ? "-" : "~"}
              </span>
              <span className="file-path">{change.path}</span>
              <span className="file-stats muted">
                +{change.lines_added} -{change.lines_removed}
              </span>
            </button>
            {expanded === change.path && (
              <DiffViewer diff={change.unified_diff} filename={change.path} />
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
