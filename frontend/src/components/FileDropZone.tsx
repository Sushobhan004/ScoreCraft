import React, { useEffect, useId, useMemo, useRef, useState } from "react";
import { FileText, Image as ImageIcon, UploadCloud, X } from "lucide-react";

const ALLOWED_EXTS = [".pdf", ".jpg", ".jpeg", ".png"];
const MAX_SINGLE_MB = 25;

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb.toFixed(kb >= 100 ? 0 : 1)} KB`;
  return `${(kb / 1024).toFixed(2)} MB`;
}

interface FileDropZoneProps {
  label: string;
  hint?: string;
  multiple?: boolean;
  accept?: string;
  files: File[];
  onFilesChange: (next: File[]) => void;
  disabled?: boolean;
  progress?: number | null;
  progressLabel?: string;
  required?: boolean;
}

export const FileDropZone: React.FC<FileDropZoneProps> = ({
  label,
  hint = "Supported: PDF, JPG, PNG (max 25 MB per file)",
  multiple = false,
  accept = ".pdf,.jpg,.jpeg,.png",
  files,
  onFilesChange,
  disabled = false,
  progress = null,
  progressLabel,
  required = false,
}) => {
  const inputId = useId();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);
  const [validationError, setValidationError] = useState("");

  const previews = useMemo(
    () =>
      files.map((file) => ({
        key: `${file.name}-${file.size}-${file.lastModified}`,
        isImage: file.type.startsWith("image/") || /\.(jpe?g|png)$/i.test(file.name),
        url: file.type.startsWith("image/") || /\.(jpe?g|png)$/i.test(file.name) ? URL.createObjectURL(file) : "",
      })),
    [files]
  );

  useEffect(() => {
    return () => {
      previews.forEach((p) => {
        if (p.url) URL.revokeObjectURL(p.url);
      });
    };
  }, [previews]);

  const validateAndApply = (list: FileList | File[] | null) => {
    if (!list) return;
    const incoming = Array.from(list);
    if (incoming.length === 0) return;

    const accepted: File[] = [];
    const badMessages: string[] = [];

    for (const f of incoming) {
      const lower = f.name.toLowerCase();
      const hasValidExt = ALLOWED_EXTS.some((ext) => lower.endsWith(ext));
      if (!hasValidExt) {
        badMessages.push(`${f.name}: unsupported format`);
        continue;
      }
      if (f.size === 0) {
        badMessages.push(`${f.name}: file is empty`);
        continue;
      }
      if (f.size > MAX_SINGLE_MB * 1024 * 1024) {
        badMessages.push(`${f.name}: exceeds ${MAX_SINGLE_MB} MB limit`);
        continue;
      }
      accepted.push(f);
    }

    setValidationError(badMessages.join(" • "));
    if (accepted.length > 0) {
      onFilesChange(multiple ? accepted : [accepted[0]]);
    }
  };

  const removeAt = (idx: number) => {
    const next = files.filter((_, i) => i !== idx);
    onFilesChange(next);
    if (next.length === 0 && inputRef.current) {
      inputRef.current.value = "";
    }
  };

  return (
    <div className="field">
      <label htmlFor={inputId}>
        {label}
        {required ? " *" : ""}
      </label>

      <div
        className={`dropzone ${dragging ? "dropzone-active" : ""} ${disabled ? "dropzone-disabled" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          if (!disabled) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          if (!disabled) validateAndApply(e.dataTransfer.files);
        }}
        onClick={() => {
          if (!disabled) inputRef.current?.click();
        }}
        role="button"
        tabIndex={disabled ? -1 : 0}
        aria-label={label}
        onKeyDown={(e) => {
          if (!disabled && (e.key === "Enter" || e.key === " ")) {
            e.preventDefault();
            inputRef.current?.click();
          }
        }}
      >
        <input
          ref={inputRef}
          id={inputId}
          type="file"
          accept={accept}
          multiple={multiple}
          disabled={disabled}
          className="sr-only"
          onChange={(e) => validateAndApply(e.target.files)}
        />
        <UploadCloud size={26} className="dropzone-icon" aria-hidden="true" />
        <div className="dropzone-title">
          {dragging
            ? "Drop file(s) here"
            : multiple
              ? "Drag & drop files here or tap to browse"
              : "Drag & drop a file here or tap to choose"}
        </div>
        <div className="dropzone-hint">{hint}</div>
      </div>

      {validationError && (
        <div className="alert alert-error" style={{ marginTop: 8, marginBottom: 0 }}>
          {validationError}
        </div>
      )}

      {files.length > 0 && (
        <ul className="file-preview-list" aria-label="Selected files">
          {files.map((file, idx) => {
            const p = previews[idx];
            return (
              <li key={p?.key || `${file.name}-${idx}`} className="file-preview-item">
                {p?.isImage && p.url ? (
                  <img src={p.url} alt={`Preview of ${file.name}`} className="file-thumb" />
                ) : (
                  <div className="file-thumb-icon" aria-hidden="true">
                    {p?.isImage ? <ImageIcon size={18} /> : <FileText size={18} />}
                  </div>
                )}
                <div className="file-preview-meta">
                  <div className="file-preview-name" title={file.name}>
                    {file.name}
                  </div>
                  <div className="file-preview-size mono">
                    {formatBytes(file.size)} • {file.name.split(".").pop()?.toUpperCase() || "FILE"}
                  </div>
                </div>
                {!disabled && (
                  <button
                    type="button"
                    className="btn btn-sm btn-danger"
                    onClick={(e) => {
                      e.stopPropagation();
                      removeAt(idx);
                    }}
                    aria-label={`Remove ${file.name}`}
                  >
                    <X size={13} aria-hidden="true" />
                    <span className="hide-xs">Remove</span>
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {progress !== null && progress !== undefined && (
        <div className="progress-wrap" aria-live="polite">
          <div className="progress-header">
            <span>{progressLabel || (progress < 100 ? "Uploading document..." : "Processing document...")}</span>
            <span className="mono">{Math.round(progress)}%</span>
          </div>
          <div className="progress-track" role="progressbar" aria-valuenow={Math.round(progress)} aria-valuemin={0} aria-valuemax={100}>
            <div className="progress-fill" style={{ width: `${Math.min(100, Math.max(0, progress))}%` }} />
          </div>
        </div>
      )}
    </div>
  );
};
