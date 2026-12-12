import type { Language } from "../../api/types";
import { LANGUAGE_LABELS } from "../../config/labels";

const LANGUAGES: readonly Language[] = ["vi", "en"];

interface LanguageChoiceProps {
  legend: string;
  hint: string;
  name: string;
  value: Language;
  onChange: (language: Language) => void;
}

/** Chọn ngôn ngữ cho một phần của buổi phỏng vấn (HR hoặc kỹ thuật). */
export function LanguageChoice({ legend, hint, name, value, onChange }: LanguageChoiceProps) {
  return (
    <fieldset className="min-w-0 rounded-xl bg-surface-subtle p-5">
      <legend className="float-left font-semibold">{legend}</legend>
      <p className="clear-both mb-3 text-base text-ink-muted">{hint}</p>
      <div className="space-y-2.5">
        {LANGUAGES.map((language) => (
          <label
            key={language}
            className="flex min-h-[48px] cursor-pointer items-center gap-3 rounded-[10px] bg-surface px-4"
          >
            <input
              type="radio"
              name={name}
              value={language}
              checked={value === language}
              onChange={() => onChange(language)}
              className="h-5 w-5 accent-primary focus-ring"
            />
            {LANGUAGE_LABELS[language]}
          </label>
        ))}
      </div>
    </fieldset>
  );
}
