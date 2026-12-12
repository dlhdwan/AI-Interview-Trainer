import { Upload } from "lucide-react";
import { useState, type DragEvent, type RefObject } from "react";
import { CV_MAX_BYTES } from "../../config/limits";
import { CV_ACCEPTED_EXTENSIONS } from "../../validation/sessionForm";
import { ErrorText } from "../ui/ErrorText";

interface CvDropZoneProps {
  file: File | null;
  error?: string;
  inputRef: RefObject<HTMLInputElement>;
  onSelect: (file: File) => void;
  onClear: () => void;
}

/** Vùng kéo thả hoặc bấm để chọn CV. */
export function CvDropZone({ file, error, inputRef, onSelect, onClear }: CvDropZoneProps) {
  const [dragging, setDragging] = useState(false);

  function handleDrag(event: DragEvent<HTMLLabelElement>) {
    event.preventDefault();
    setDragging(true);
  }

  function handleDrop(event: DragEvent<HTMLLabelElement>) {
    event.preventDefault();
    setDragging(false);
    const dropped = event.dataTransfer.files[0];
    if (dropped) {
      onSelect(dropped);
    }
  }

  return (
    <div className="space-y-4">
      <div>
        <input
          ref={inputRef}
          id="cv-input"
          name="cv"
          type="file"
          accept={CV_ACCEPTED_EXTENSIONS.join(",")}
          aria-label="CV của bạn, kéo vào đây hoặc chọn tệp trên máy"
          aria-invalid={Boolean(error)}
          aria-describedby={error ? "cv-hint cv-error" : "cv-hint"}
          onChange={(event) => {
            const selected = event.target.files?.[0];
            // Xóa giá trị để chọn lại đúng tệp vừa bỏ vẫn kích hoạt onChange.
            event.target.value = "";
            if (selected) {
              onSelect(selected);
            }
          }}
          className="peer sr-only"
        />
        <label
          htmlFor="cv-input"
          onDragEnter={handleDrag}
          onDragOver={handleDrag}
          onDragLeave={() => setDragging(false)}
          onDrop={handleDrop}
          className={`flex min-h-[260px] cursor-pointer flex-col items-center justify-center gap-3 rounded-2xl border-2 border-dashed p-7 text-center transition-colors duration-150 peer-focus-visible:outline peer-focus-visible:outline-[3px] peer-focus-visible:outline-offset-[3px] peer-focus-visible:outline-primary ${
            dragging
              ? "border-primary bg-primary-line/25"
              : "border-primary-line bg-primary-soft hover:border-primary"
          }`}
        >
          <Upload className="h-11 w-11 text-primary" strokeWidth={1.6} aria-hidden="true" />
          <span className="text-xl font-semibold">Kéo CV vào đây</span>
          <span>
            hoặc{" "}
            <span className="font-semibold text-primary underline underline-offset-4">
              chọn tệp trên máy
            </span>
          </span>
          <span id="cv-hint" className="text-base text-ink-muted">
            PDF có chữ chọn được, Word .docx hoặc LaTeX .tex (một tệp), tối đa{" "}
            {Math.round(CV_MAX_BYTES / (1024 * 1024))} MB
          </span>
        </label>
      </div>

      {file ? (
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 rounded-xl bg-surface-subtle py-3 pl-5 pr-3">
          <p role="status" className="min-w-0 [overflow-wrap:anywhere]">
            <span className="font-semibold">{file.name}</span>{" "}
            <span className="text-ink-muted">
              {Math.max(1, Math.round(file.size / 1024)).toLocaleString("vi-VN")} KB
            </span>
          </p>
          <button
            type="button"
            onClick={onClear}
            className="inline-flex min-h-[44px] items-center rounded font-semibold underline sm:px-4 underline-offset-4 focus-ring"
          >
            Bỏ tệp này
          </button>
        </div>
      ) : null}
      {error ? <ErrorText id="cv-error">{error}</ErrorText> : null}
    </div>
  );
}
