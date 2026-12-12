import { Check } from "lucide-react";
import { useEffect, useState } from "react";
import { ProgressBar } from "../ProgressBar";
import { Waveform } from "../ui/Waveform";

interface WaitingStep {
  label: string;
  /** Số giây ước lượng tới lúc bước này bắt đầu. */
  startsAt: number;
}

interface WaitingRoomProps {
  title: string;
  description: string;
  steps: readonly WaitingStep[];
  estimatedSeconds: number;
  progressLabel: string;
  note: string;
}

/** Màn hình chờ khi AI chuẩn bị câu hỏi hoặc chấm điểm. */
export function WaitingRoom({
  title,
  description,
  steps,
  estimatedSeconds,
  progressLabel,
  note,
}: WaitingRoomProps) {
  const [elapsedSeconds, setElapsedSeconds] = useState(0);

  useEffect(() => {
    const started = Date.now();
    const timer = window.setInterval(() => {
      setElapsedSeconds(Math.floor((Date.now() - started) / 1000));
    }, 1000);
    return () => window.clearInterval(timer);
  }, []);

  // Dừng ở 95% tới khi backend báo xong thật.
  const percent = Math.min(95, Math.max(8, (elapsedSeconds / estimatedSeconds) * 95));
  const activeStepIndex = steps.reduce(
    (active, step, index) => (elapsedSeconds >= step.startsAt ? index : active),
    0,
  );

  return (
    <section className="page-x flex flex-1 flex-col justify-center gap-10 py-10">
      <Waveform live bars={56} barClass="bg-primary-line" className="h-24 sm:h-32" />

      <div className="grid gap-10 lg:grid-cols-[1.1fr_1fr] lg:gap-16">
        <div className="space-y-4">
          <h1
            aria-live="polite"
            className="text-balance text-[2rem] font-bold leading-tight tracking-tight sm:text-[2.75rem]"
          >
            {title}
          </h1>
          <p className="max-w-[52ch] text-lg text-night-muted">{description}</p>
        </div>

        <div className="space-y-6">
          <ol className="space-y-4" aria-label="Các bước đang làm">
            {steps.map(({ label }, index) => {
              const done = index < activeStepIndex;
              const active = index === activeStepIndex;
              return (
                <li
                  key={label}
                  aria-current={active ? "step" : undefined}
                  className={`flex items-start gap-3 ${active ? "font-semibold" : "text-night-muted"}`}
                >
                  <span aria-hidden="true" className="mt-1.5 grid h-4 w-4 shrink-0 place-items-center">
                    {done ? (
                      <Check className="h-4 w-4" />
                    ) : (
                      <span
                        className={`h-2.5 w-2.5 rounded-full ${active ? "bg-primary-line" : "border border-night-line"}`}
                      />
                    )}
                  </span>
                  <span>{label}</span>
                </li>
              );
            })}
          </ol>
          <div className="space-y-2.5">
            <ProgressBar night percent={percent} label={progressLabel} />
            <p className="text-base tabular-nums text-night-muted">
              Đã chờ {elapsedSeconds} giây, thường mất khoảng {estimatedSeconds} giây
            </p>
          </div>
        </div>
      </div>

      <p className="border-t border-night-line pt-5 text-night-muted">{note}</p>
    </section>
  );
}
