import { Eye, EyeOff } from "lucide-react";
import { useState, type RefObject } from "react";
import { ErrorText } from "../ui/ErrorText";

interface ApiKeyFieldProps {
  id: string;
  name: string;
  provider: string;
  requirement: string;
  hint: string;
  placeholder: string;
  getKeyUrl: string;
  value: string;
  error?: string;
  inputRef: RefObject<HTMLInputElement>;
  onChange: (value: string) => void;
}

/** Ô nhập khóa API cá nhân, mặc định che ký tự. */
export function ApiKeyField({
  id,
  name,
  provider,
  requirement,
  hint,
  placeholder,
  getKeyUrl,
  value,
  error,
  inputRef,
  onChange,
}: ApiKeyFieldProps) {
  const [visible, setVisible] = useState(false);
  const ToggleIcon = visible ? EyeOff : Eye;

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-x-2">
        <label htmlFor={id} className="font-semibold">
          Khóa {provider}, {requirement}
        </label>
        <a
          href={getKeyUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="rounded font-medium text-primary underline underline-offset-4 hover:text-primary-hover focus-ring"
        >
          Lấy khóa miễn phí
        </a>
      </div>
      <div className="relative">
        <input
          ref={inputRef}
          id={id}
          name={name}
          type={visible ? "text" : "password"}
          autoComplete="off"
          spellCheck={false}
          value={value}
          aria-invalid={Boolean(error)}
          aria-describedby={error ? `${id}-hint ${id}-error` : `${id}-hint`}
          onChange={(event) => onChange(event.target.value)}
          placeholder={placeholder}
          className={`min-h-[52px] w-full rounded-[10px] border bg-surface pl-4 pr-14 text-base placeholder:text-ink-muted focus-ring ${
            error ? "border-danger" : "border-border-strong"
          }`}
        />
        <button
          type="button"
          aria-label={visible ? `Ẩn khóa ${provider}` : `Hiện khóa ${provider}`}
          onClick={() => setVisible((prev) => !prev)}
          className="absolute right-1 top-1 grid h-11 w-11 place-items-center rounded-lg text-ink-muted hover:text-ink focus-ring"
        >
          <ToggleIcon className="h-5 w-5" aria-hidden="true" />
        </button>
      </div>
      <p id={`${id}-hint`} className="text-base text-ink-muted">
        {hint}
      </p>
      {error ? <ErrorText id={`${id}-error`}>{error}</ErrorText> : null}
    </div>
  );
}
