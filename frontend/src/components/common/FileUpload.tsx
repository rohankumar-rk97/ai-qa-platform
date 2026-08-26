import { useRef } from "react";
import { useFileUpload } from "../../hooks/useFileUpload";

interface FileUploadProps {
  onFileSelected: (file: File) => void;
  accept?: string[];
  maxSizeMB?: number;
}

export function FileUpload({ onFileSelected, accept = [".xlsx"], maxSizeMB = 10 }: FileUploadProps) {
  const { file, error, isDragging, dragHandlers, onInputChange, clear } = useFileUpload({
    accept,
    maxSizeMB,
  });
  const inputRef = useRef<HTMLInputElement>(null);

  const handleChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    onInputChange(e);
    const f = e.target.files?.[0];
    if (f) onFileSelected(f);
  };

  return (
    <div
      className={`file-upload ${isDragging ? "file-upload--dragging" : ""}`}
      {...dragHandlers}
      onDrop={(e) => {
        dragHandlers.onDrop(e);
        const f = e.dataTransfer.files[0];
        if (f) onFileSelected(f);
      }}
    >
      <input
        ref={inputRef}
        type="file"
        accept={accept.join(",")}
        onChange={handleChange}
        className="file-upload-input"
      />
      {file ? (
        <div className="file-upload-selected">
          <span className="file-upload-name">{file.name}</span>
          <span className="file-upload-size">({(file.size / 1024).toFixed(0)} KB)</span>
          <button className="file-upload-clear" onClick={clear} type="button">
            &times;
          </button>
        </div>
      ) : (
        <div className="file-upload-prompt" onClick={() => inputRef.current?.click()}>
          <p>Drop Excel file here or click to browse</p>
          <p className="muted">Supports .xlsx from Phase 1 or manual creation</p>
        </div>
      )}
      {error && <p className="file-upload-error">{error}</p>}
    </div>
  );
}
