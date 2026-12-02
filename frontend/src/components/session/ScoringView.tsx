import { CheckCircle2, Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import { ESTIMATED_SCORING_SECONDS } from "../../config/limits";
import { ProgressBar } from "../ProgressBar";

const SCORING_STEPS = [
  "Đối chiếu từng lượt trả lời với chủ đề và lọc nhiễu nhận dạng giọng nói",
  "Chấm điểm từng nhóm năng lực và kiểm tra độ phủ yêu cầu JD",
  "Tổng hợp nhận xét Product Thinking và gợi ý diễn đạt theo STAR",
] as const;

export function ScoringView() {
  const [elapsedSeconds, setElapsedSeconds] = useState(0);

  useEffect(() => {
    const started = Date.now();
    const timer = window.setInterval(() => {
      setElapsedSeconds(Math.floor((Date.now() - started) / 1000));
    }, 1000);
    return () => window.clearInterval(timer);
  }, []);

  const percent = Math.min(95, Math.max(10, (elapsedSeconds / ESTIMATED_SCORING_SECONDS) * 95));
  const activeStepIndex = elapsedSeconds < 18 ? 0 : elapsedSeconds < 42 ? 1 : 2;

  return (
    <section className="mx-auto max-w-xl space-y-6 rounded-2xl border border-border bg-surface p-6 sm:p-8">
      <div className="space-y-2">
        <div className="inline-flex items-center gap-2 text-xs font-semibold text-primary">
          <Loader2 className="h-4 w-4 motion-safe:animate-spin" aria-hidden="true" />
          <span>Hoàn tất buổi phỏng vấn</span>
        </div>
        <h1 aria-live="polite" className="font-heading text-xl font-semibold text-ink sm:text-2xl">
          Đang chấm điểm…
        </h1>
        <p className="text-sm leading-relaxed text-ink-muted">
          Bạn đã hoàn thành phần trả lời. Hệ thống đang đối chiếu nội dung với rubric và tổng hợp
          gợi ý cải thiện; quá trình này thường mất khoảng 30–90 giây.
        </p>
      </div>

      <ol className="space-y-2.5" aria-label="Các bước chấm điểm">
        {SCORING_STEPS.map((label, index) => {
          const done = index < activeStepIndex;
          const active = index === activeStepIndex;
          return (
            <li
              key={label}
              className={`flex items-center gap-3 rounded-xl border px-3.5 py-2.5 text-sm ${
                active
                  ? "border-primary-border bg-primary-soft font-medium text-ink"
                  : done
                    ? "border-border bg-canvas/70 text-ink"
                    : "border-border bg-surface text-ink-muted"
              }`}
            >
              {done ? (
                <CheckCircle2 className="h-4 w-4 shrink-0 text-sage-ink" aria-hidden="true" />
              ) : active ? (
                <Loader2
                  className="h-4 w-4 shrink-0 text-primary motion-safe:animate-spin"
                  aria-hidden="true"
                />
              ) : (
                <span
                  aria-hidden="true"
                  className="inline-block h-4 w-4 shrink-0 rounded-full border-2 border-border-strong"
                />
              )}
              <span>{label}</span>
            </li>
          );
        })}
      </ol>

      <div className="space-y-2">
        <ProgressBar percent={percent} label="Tiến độ chấm điểm" />
        <div className="flex justify-between text-xs tabular-nums text-ink-muted">
          <span aria-live="off">Đã chờ: {elapsedSeconds} giây</span>
          <span>Tự động mở báo cáo khi hoàn tất</span>
        </div>
      </div>
    </section>
  );
}
