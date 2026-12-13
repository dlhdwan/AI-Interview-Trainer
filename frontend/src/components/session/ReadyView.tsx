import { useEffect, useRef, useState } from "react";
import { getSession, startSession } from "../../api/client";
import { errorMessageVi } from "../../api/errors";
import type { SessionView } from "../../api/types";
import { LANGUAGE_LABELS } from "../../config/labels";
import { STT_MAX_DURATION_SECONDS } from "../../config/limits";
import { useSessionStore } from "../../store/sessionStore";
import { ErrorText } from "../ui/ErrorText";
import { Waveform } from "../ui/Waveform";
import { buttonClass } from "../ui/buttonClass";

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

  const facts = [
    { term: "Độ dài", value: `Tối đa ${session.max_main_questions} chủ đề` },
    { term: "Thời gian", value: limitMinutes !== null ? `${limitMinutes} phút` : "Không giới hạn" },
    { term: "Mỗi lần nói", value: `Tối đa ${STT_MAX_DURATION_SECONDS} giây` },
  ];

  return (
    <section className="page-x flex flex-1 flex-col justify-center gap-10 py-10">
      <Waveform flat bars={56} barClass="bg-night-line" className="h-10" />

      <div className="grid gap-10 lg:grid-cols-[1.1fr_1fr] lg:gap-16">
        <div className="space-y-6">
          <h1 className="text-balance text-[2rem] font-bold leading-tight tracking-tight sm:text-[2.75rem]">
            {"Phòng đã sẵn\u00a0sàng, mời bạn vào"}
          </h1>
          <p className="max-w-[52ch] text-lg text-night-muted">
            {limitMinutes !== null
              ? "Đồng hồ chỉ chạy khi bạn bấm bắt đầu. Cứ trả lời như đang nói chuyện với một kỹ sư trong nhóm."
              : "Không giới hạn thời gian. Cứ trả lời như đang nói chuyện với một kỹ sư trong nhóm."}
          </p>
          {error ? <ErrorText night>{error}</ErrorText> : null}
          <button
            type="button"
            disabled={starting}
            onClick={handleStart}
            className={buttonClass("light", "w-full sm:w-auto")}
          >
            {starting ? "Đang bắt đầu…" : "Bắt đầu phỏng vấn"}
          </button>
        </div>

        <div className="space-y-6">
          <dl>
            {facts.map(({ term, value }) => (
              <div
                key={term}
                className="flex flex-wrap justify-between gap-x-6 border-b border-night-line py-3.5 first:pt-0"
              >
                <dt className="text-night-muted">{term}</dt>
                <dd className="font-semibold tabular-nums">{value}</dd>
              </div>
            ))}
          </dl>
          <ul className="space-y-3 text-night-muted">
            <li>
              Phần HR (giới thiệu và tình huống) hỏi bằng{" "}
              <strong className="font-semibold text-white">
                {LANGUAGE_LABELS[session.hr_language]}
              </strong>
              ; phần kỹ thuật (bốn phần ở giữa) hỏi bằng{" "}
              <strong className="font-semibold text-white">
                {LANGUAGE_LABELS[session.technical_language]}
              </strong>
              .
            </li>
            <li>
              Trình duyệt sẽ xin quyền dùng micro ở lần trả lời đầu tiên. Chưa tiện nói thì bạn gõ
              câu trả lời lúc nào cũng được.
            </li>
          </ul>
        </div>
      </div>
    </section>
  );
}
