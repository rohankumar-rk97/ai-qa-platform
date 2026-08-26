import { useCallback, useState } from "react";

interface FileUploadState {
  file: File | null;
  error: string | null;
  isDragging: boolean;
}

interface UseFileUploadOptions {
  accept?: string[];
  maxSizeMB?: number;
}

export function useFileUpload({ accept = [".xlsx"], maxSizeMB = 10 }: UseFileUploadOptions = {}) {
  const [state, setState] = useState<FileUploadState>({
    file: null,
    error: null,
    isDragging: false,
  });

  const validate = useCallback(
    (file: File): string | null => {
      const ext = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
      if (accept.length > 0 && !accept.includes(ext)) {
        return `Invalid file type: ${ext}. Expected: ${accept.join(", ")}`;
      }
      if (file.size > maxSizeMB * 1024 * 1024) {
        return `File too large: ${(file.size / 1024 / 1024).toFixed(1)}MB (max ${maxSizeMB}MB)`;
      }
      return null;
    },
    [accept, maxSizeMB],
  );

  const setFile = useCallback(
    (file: File | null) => {
      if (!file) {
        setState({ file: null, error: null, isDragging: false });
        return;
      }
      const error = validate(file);
      setState({ file: error ? null : file, error, isDragging: false });
    },
    [validate],
  );

  const onDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    setState((s) => ({ ...s, isDragging: true }));
  }, []);

  const onDragLeave = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    setState((s) => ({ ...s, isDragging: false }));
  }, []);

  const onDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault();
      const file = e.dataTransfer.files[0] ?? null;
      setFile(file);
    },
    [setFile],
  );

  const onInputChange = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      const file = e.target.files?.[0] ?? null;
      setFile(file);
    },
    [setFile],
  );

  const clear = useCallback(() => {
    setState({ file: null, error: null, isDragging: false });
  }, []);

  return {
    file: state.file,
    error: state.error,
    isDragging: state.isDragging,
    setFile,
    clear,
    dragHandlers: { onDragOver, onDragLeave, onDrop },
    onInputChange,
  };
}
