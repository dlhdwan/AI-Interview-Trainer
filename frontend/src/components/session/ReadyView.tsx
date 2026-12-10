import { AlertCircle, CheckCircle2, Clock, Globe, Loader2, Mic } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { getSession, startSession } from "../../api/client";
import { errorMessageVi } from "../../api/errors";
import type { SessionView } from "../../api/types";
import { LANGUAGE_LABELS } from "../../config/labels";
import { useSessionStore } from "../../store/sessionStore";

interface ReadyViewProps {
  session: SessionView;
}

export function ReadyView({ session }: ReadyViewProps) {
  const setSession = useSessionStore((state) => state.setSession);
  const setCurrentQuestion = useSessionStore((state) => state.setCurrentQuestion);

  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const startingRef = useRef(false);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  async function handleStart() {
    if (startingRef.current) {
      return;
    }
    startingRef.current = true;
    setError(null);
    setStarting(true);
    try {
      const firstQuestion = await startSession(session.session_id);
      // Chờ đồng bộ SessionView (có started_at) trước khi chuyển sang màn hình phỏng vấn để tránh race ghi đè state sau này.
      try {
        const refreshed = await getSession(session.session_id);
        if (mountedRef.current && useSessionStore.getState().sessionId === session.session_id) {
          setSession(refreshed);
        }
      } catch {
        // Chỉ fallback dùng câu hỏi đầu tiên nếu bước đồng bộ phụ tạm lỗi.
        if (mountedRef.current && useSessionStore.getState().sessionId === session.session_id) {
          setCurrentQuestion(firstQuestion);
        }
      }
    } catch (err) {
      if (mountedRef.current) {
        setError(errorMessageVi(err));
      }
    } finally {
      startingRef.current = false;
      if (mountedRef.current) {
        setStarting(false);
      }
    }
  }

  const limitMinutes =
    session.time_limit_seconds !== null ? Math.round(session.time_limit_seconds / 60) : null;

  return (
    <section className="mx-auto max-w-2xl space-y-6 rounded-2xl border border-border bg-surface p-6 sm:p-8">
      <div className="space-y-2.5">
        <span className="inline-flex items-center gap-1.5 rounded-full border border-sage-border bg-sage-soft px-3 py-1 text-xs font-semibold text-sage-ink">
          <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Kế hoạch đã sẵn sàng</span>
        </span>
        <h1 className="font-heading text-2xl font-semibold text-ink sm:text-3xl">
          Sẵn sàng bắt đầu phỏng vấn
        </h1>
        <p className="text-sm leading-relaxed text-ink-muted sm:text-base">
          {limitMinutes !== null
            ? "Cứ bình tĩnh trả lời như một buổi trao đổi kỹ thuật thông thường. Đồng hồ chỉ bắt đầu tính giờ khi bạn bấm vào phòng phỏng vấn."
            : "Cứ bình tĩnh trả lời như một buổi trao đổi kỹ thuật thông thường. Phiên không giới hạn thời gian và sẽ dừng khi đủ số câu hoặc khi bạn bấm kết thúc."}
        </p>
      </div>

      <dl className="grid grid-cols-3 gap-3 rounded-xl border border-border bg-canvas p-4 text-center">
        <div>
          <dt className="text-xs text-ink-muted">Cấu trúc</dt>
          <dd className="mt-1 font-heading text-lg font-semibold tabular-nums text-ink">
            6 giai đoạn
          </dd>
        </div>
        <div className="border-x border-border px-2">
          <dt className="text-xs text-ink-muted">Số câu chính</dt>
          <dd className="mt-1 font-heading text-lg font-semibold tabular-nums text-ink">
            Tối đa {session.max_main_questions}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-ink-muted">Thời lượng</dt>
          <dd className="mt-1 font-heading text-lg font-semibold tabular-nums text-ink">
            {limitMinutes !== null ? `${limitMinutes} phút` : "Không giới hạn"}
          </dd>
        </div>
      </dl>

      <div className="space-y-3 rounded-xl border border-border bg-canvas/60 p-4 text-sm text-ink">
        <p className="font-semibold text-ink">Lưu ý nhanh trước khi vào phòng:</p>
        <ul className="space-y-2.5 text-ink-muted">
          <li className="flex items-start gap-2.5">
            <Globe className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
            <span>
              Phần HR (giai đoạn 1 và 6) hỏi bằng{" "}
              <strong className="text-ink">{LANGUAGE_LABELS[session.hr_language]}</strong>; phần kỹ
              thuật (giai đoạn 2–5) hỏi bằng{" "}
              <strong className="text-ink">{LANGUAGE_LABELS[session.technical_language]}</strong>.
            </span>
          </li>
          <li className="flex items-start gap-2.5">
            <Mic className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
            <span>
              Trình duyệt sẽ xin quyền sử dụng <strong className="text-ink">micro</strong> khi bạn
              bấm ghi âm. Nếu chưa tiện nói, bạn có thể chuyển sang trả lời bằng văn bản bất cứ lúc
              nào.
            </span>
          </li>
          <li className="flex items-start gap-2.5">
            <Clock className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
            <span>Mỗi lượt ghi âm hợp lệ từ 1 giây đến tối đa 150 giây.</span>
          </li>
        </ul>
      </div>

      {error ? (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-xl border border-danger-border bg-danger-soft px-4 py-3 text-sm text-danger"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{error}</span>
        </div>
      ) : null}

      <div className="flex justify-end pt-1">
        <button
          type="button"
          disabled={starting}
          onClick={handleStart}
          className="inline-flex min-h-[48px] w-full items-center justify-center gap-2 rounded-xl bg-primary px-6 py-3 text-base font-semibold text-white transition-colors duration-150 hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60 sm:w-auto"
        >
          {starting ? (
            <>
              <Loader2 className="h-4 w-4 motion-safe:animate-spin" aria-hidden="true" />
              <span>Đang bắt đầu…</span>
            </>
          ) : (
            "Bắt đầu phỏng vấn"
          )}
        </button>
      </div>
    </section>
  );
}
