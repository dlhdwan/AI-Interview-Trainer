import { Check, ChevronDown } from "lucide-react";
import type { TopicReport } from "../../api/types";
import { PROVENANCE_LABELS, SCORE_GROUP_LABELS } from "../../config/labels";
import { formatScoreVi, trapNoteText } from "./reportText";

interface TopicDetailsProps {
  topic: TopicReport;
  defaultOpen: boolean;
}

/** Một chủ đề trong báo cáo: bấm để xem ý đúng, ý thiếu và chỗ hiểu nhầm. */
export function TopicDetails({ topic, defaultOpen }: TopicDetailsProps) {
  const scored = topic.status === "scored";
  const score = !scored ? "Chưa hỏi" : topic.score === null ? "Chưa chấm" : formatScoreVi(topic.score);

  return (
    <details open={defaultOpen} className="group border-b border-border">
      <summary className="flex min-h-[72px] cursor-pointer list-none items-center gap-4 py-3 focus-ring">
        <span className="min-w-0 flex-1">
          <span className="block break-words text-lg font-semibold leading-snug">{topic.name}</span>
          <span className="text-base text-ink-muted">{SCORE_GROUP_LABELS[topic.group]}</span>
        </span>
        <span className={`tabular-nums ${topic.score === null ? "text-ink-muted" : "text-2xl font-bold"}`}>
          {score}
        </span>
        <ChevronDown
          aria-hidden="true"
          className="h-5 w-5 shrink-0 transition-transform duration-200 group-open:rotate-180 print:hidden"
        />
      </summary>

      <div className="space-y-5 pb-8 pt-2">
        {scored ? (
          <div className="grid gap-x-14 gap-y-6 md:grid-cols-2">
            <div>
              <h3 className="mb-2 font-semibold">Ý bạn đã nêu đúng</h3>
              {topic.matched_keys.length > 0 ? (
                <ul className="space-y-2">
                  {topic.matched_keys.map((key, index) => (
                    <li key={index} className="flex items-start gap-3">
                      <Check
                        aria-hidden="true"
                        strokeWidth={2.6}
                        className="mt-1 h-5 w-5 shrink-0 text-primary"
                      />
                      <span className="min-w-0 break-words">{key}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-ink-muted">Chưa có ý nào.</p>
              )}
              {topic.missed_key_count > 0 ? (
                <p className="mt-2.5 text-ink-muted">Còn thiếu {topic.missed_key_count} ý.</p>
              ) : null}
            </div>

            <div>
              <h3 className="mb-2 font-semibold">Chỗ bạn hiểu nhầm</h3>
              {topic.triggered_traps.length > 0 ? (
                <ul className="space-y-3">
                  {topic.triggered_traps.map((trap, index) => (
                    <li key={index} className="break-words">
                      {trap.text}
                      <span className="block text-ink-muted">{trapNoteText(trap)}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-ink-muted">Không có.</p>
              )}
            </div>
          </div>
        ) : (
          <p className="text-ink-muted">Buổi này chưa hỏi tới chủ đề này nên không tính điểm.</p>
        )}

        {topic.capped_by_critical ? (
          <p className="font-semibold text-danger">
            Chủ đề này tối đa 5,0 điểm vì bạn vẫn giữ một lỗi nghiêm trọng.
          </p>
        ) : null}
        <div className="space-y-1 text-base text-ink-muted">
          {topic.suspected_stt_errors.length > 0 ? (
            <p className="break-words">
              Có thể máy nghe nhầm: {topic.suspected_stt_errors.join("; ")}.
            </p>
          ) : null}
          <p>{PROVENANCE_LABELS[topic.provenance]}.</p>
        </div>
      </div>
    </details>
  );
}
