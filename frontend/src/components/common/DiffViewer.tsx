interface DiffViewerProps {
  diff: string;
  filename?: string;
}

export function DiffViewer({ diff, filename }: DiffViewerProps) {
  const lines = diff.split("\n");

  return (
    <div className="diff-viewer">
      {filename && <div className="diff-filename">{filename}</div>}
      <pre className="diff-content">
        {lines.map((line, i) => {
          let cls = "diff-line";
          if (line.startsWith("+") && !line.startsWith("+++")) cls += " diff-line--added";
          else if (line.startsWith("-") && !line.startsWith("---")) cls += " diff-line--removed";
          else if (line.startsWith("@@")) cls += " diff-line--hunk";
          return (
            <div key={i} className={cls}>
              <span className="diff-line-num">{i + 1}</span>
              <span className="diff-line-text">{line}</span>
            </div>
          );
        })}
      </pre>
    </div>
  );
}
