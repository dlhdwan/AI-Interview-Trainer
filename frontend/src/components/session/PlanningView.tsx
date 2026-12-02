import { CheckCircle2, Info, Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import { ESTIMATED_PLANNING_SECONDS } from "../../config/limits";
import { ProgressBar } from "../ProgressBar";

const PLANNING_STEPS = [
  "Phân tích mô tả công việc (JD) và trích thông tin dự án",
  "Lập kế hoạch 6 giai đoạn và chọn câu hỏi phù hợp",
  "Chuẩn bị bộ tiêu chí chấm điểm độc lập cho cuối buổi",
] as const;

export function PlanningView() {
  const [elapsedSeconds, setElapsedSeconds] = useState(0);

  useEffect(() => {
    const started = Date.now();
    const timer = window.setInterval(() => {
      setElapsedSeconds(Math.floor((Date.now() - started) / 1000));
    }, 1000);
    return () => window.clearInterval(timer);
  }, []);

  // Giới hạn tối đa 95% trước khi backend chuyển sang trạng thái ready.
  const percent = Math.min(95, Math.max(8, (elapsedSeconds / ESTIMATED_PLANNING_SECONDS) * 95));
  const activeStepIndex = elapsedSeconds < 15 ? 0 : elapsedSeconds < 38 ? 1 : 2;

  return (
    <section className="mx-auto max-w-xl space-y-6 rounded-2xl border border-border bg-surface p-6 sm:p-8">
      <div className="space-y-2">
        <div className="inline-flex items-center gap-2 text-xs font-semibold text-primary">
          <Loader2 className="h-4 w-4 motion-safe:animate-spin" aria-hidden="true" />
          <span>Đang chuẩn bị phòng phỏng vấn</span>
        </div>
        <h1 aria-live="polite" className="font-heading text-xl font-semibold text-ink sm:text-2xl">
          Đang chuẩn bị buổi phỏng vấn…
        </h1>
        <p className="text-sm leading-relaxed text-ink-muted">
          Hệ thống đang đọc kỹ JD và dự án của bạn để sắp xếp câu hỏi theo đúng trình tự. Quá trình
          này thường mất khoảng 20–60 giây.
        </p>
      </div>

      <ol className="space-y-2.5" aria-label="Các bước chuẩn bị">
        {PLANNING_STEPS.map((label, index) => {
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
        <ProgressBar percent={percent} label="Tiến độ chuẩn bị buổi phỏng vấn" />
        <div className="flex justify-between text-xs tabular-nums text-ink-muted">
          <span aria-live="off">Đã chờ: {elapsedSeconds} giây</span>
          <span>Ước lượng: ~{ESTIMATED_PLANNING_SECONDS} giây</span>
        </div>
      </div>

      <div className="flex items-start gap-2.5 rounded-xl border border-border bg-canvas p-3.5 text-xs leading-relaxed text-ink-muted">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
        <span>
          Mẹo nhỏ: Hãy kiểm tra micro hoặc chọn nơi yên tĩnh. Giai đoạn đầu (Giới thiệu &amp;
          Dự án) sẽ hỏi bằng tiếng Anh.
        </span>
      </div>
    </section>
  );
}
