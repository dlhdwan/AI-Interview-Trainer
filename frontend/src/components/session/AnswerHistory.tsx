import { STAGE_LABELS } from "../../config/labels";
import type { TranscriptEntry } from "../../store/sessionStore";

interface AnswerHistoryProps {
  id: string;
  entries: TranscriptEntry[];
}

/** Các câu đã trả lời trong buổi, mở ra khi người dùng muốn xem lại. */
export function AnswerHistory({ id, entries }: AnswerHistoryProps) {
  return (
    <ol id={id} className="w-full max-w-[820px] text-left">
      {entries.map((entry) => (
        <li key={entry.turnId} className="space-y-2 border-t border-night-line py-5">
          <p className="text-base text-night-muted">
            {STAGE_LABELS[entry.stage]} ·{" "}
            {entry.kind === "probe"
              ? `hỏi thêm cho câu ${entry.mainQuestionIndex}`
              : `câu chính ${entry.mainQuestionIndex}`}
          </p>
          <p className="whitespace-pre-wrap break-words font-semibold">{entry.question}</p>
          <p className="whitespace-pre-wrap break-words text-night-muted">{entry.transcript}</p>
        </li>
      ))}
    </ol>
  );
}
