import { useState, type FormEvent } from "react";
import { buttonClass } from "../ui/buttonClass";

interface SttKeyFormProps {
  onSave: (key: string) => void;
}

/** Xin khóa Groq khi người dùng muốn nói nhưng chưa nhập khóa nhận dạng giọng nói. */
export function SttKeyForm({ onSave }: SttKeyFormProps) {
  const [draft, setDraft] = useState("");

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const key = draft.trim();
    if (key) {
      onSave(key);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="w-full max-w-[620px] space-y-3 text-left">
      <label htmlFor="stt-key-input" className="block font-semibold">
        Khóa Groq để nhận dạng giọng nói
      </label>
      <p id="stt-key-hint" className="text-night-muted">
        Khóa miễn phí, chỉ giữ trong tab này. Không có khóa thì bạn vẫn gõ câu trả lời được.
      </p>
      <div className="flex flex-wrap gap-3">
        <input
          id="stt-key-input"
          type="password"
          autoComplete="off"
          spellCheck={false}
          aria-describedby="stt-key-hint"
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          placeholder="gsk_…"
          className="min-h-[52px] min-w-0 flex-1 basis-56 rounded-[10px] border border-night-line bg-night-raised px-4 text-white placeholder:text-night-muted focus-ring"
        />
        <button type="submit" disabled={!draft.trim()} className={buttonClass("light")}>
          Dùng khóa này
        </button>
      </div>
    </form>
  );
}
