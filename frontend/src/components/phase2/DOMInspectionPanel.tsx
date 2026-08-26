import type { DOMSnapshot } from "../../api/types";
import { ConfidenceBadge } from "../common/ConfidenceBadge";

interface DOMInspectionPanelProps {
  snapshots: DOMSnapshot[];
}

export function DOMInspectionPanel({ snapshots }: DOMInspectionPanelProps) {
  if (snapshots.length === 0) return null;

  return (
    <div className="dom-inspection">
      <h3>DOM Inspection Results</h3>
      {snapshots.map((snap, idx) => (
        <div key={idx} className="dom-snapshot">
          <p className="dom-url">
            Page: <code>{snap.url}</code> ({snap.elements.length} elements)
          </p>
          <table className="dom-table">
            <thead>
              <tr>
                <th>Element</th>
                <th>Selector</th>
                <th>Confidence</th>
              </tr>
            </thead>
            <tbody>
              {snap.elements.slice(0, 15).map((el, i) => (
                <tr key={i}>
                  <td>
                    {el.name} <span className="muted">({el.role})</span>
                  </td>
                  <td>
                    <code>{el.selector_primary}</code>
                  </td>
                  <td>
                    <ConfidenceBadge value={el.confidence} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {snap.elements.length > 15 && (
            <p className="muted">... {snap.elements.length - 15} more elements</p>
          )}
        </div>
      ))}
    </div>
  );
}
