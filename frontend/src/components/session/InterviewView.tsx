import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  Clock,
  CornerDownRight,
  Globe,
  Keyboard,
  Loader2,
  MessageSquare,
  Mic,
  RefreshCw,
  RotateCcw,
  Send,
  Square,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { answerAudio, answerText, finishSession, getSession } from "../../api/client";
import { ApiError, errorMessageVi } from "../../api/errors";
import type { SessionView } from "../../api/types";
import { AudioRecorder, RecorderError, type RecordedAudio } from "../../audio/recorder";
import { LANGUAGE_LABELS, STAGE_LABELS } from "../../config/labels";
import {
  ANSWER_GRACE_SECONDS,
  ANSWER_MAX_CHARS,
  STT_MAX_AUDIO_BYTES,
  STT_MAX_DURATION_SECONDS,
  STT_MIN_DURATION_SECONDS,
} from "../../config/limits";
import { useByokStore } from "../../store/byokStore";
import { useSessionStore } from "../../store/sessionStore";
import {
  computeElapsedSeconds,
  computeOverdueSyncDelayMs,
  computeRemainingSeconds,
  decideOverdueSyncAction,
  formatClock,
  isFatalSyncError,
  OVERDUE_SYNC_INTERVAL_MS,
  OVERDUE_SYNC_MAX_DURATION_MS,
} from "./interviewClock";

interface InterviewViewProps {
  session: SessionView;
}

type AnswerMode = "voice" | "text";

const CONFLICT_SYNC_CODES = new Set([
  "turn_mismatch",
  "session_conflict",
  "concurrent_update",
]);

const STAGE_STEPS = [1, 2, 3, 4, 5, 6] as const;

export function InterviewView({ session }: InterviewViewProps) {
  const setSession = useSessionStore((state) => state.setSession);
  const applyAnswerResult = useSessionStore((state) => state.applyAnswerResult);
  const applyFinishResult = useSessionStore((state) => state.applyFinishResult);
  const transcriptHistory = useSessionStore((state) => state.transcriptHistory);
  const sttApiKey = useByokStore((state) => state.sttApiKey);
  const appConfig = useByokStore((state) => state.appConfig);
  const setSttApiKey = useByokStore((state) => state.setSttApiKey);

  const needsGroqKeyForVoice = Boolean(appConfig?.byok_enabled) && !sttApiKey.trim();

  const [mode, setMode] = useState<AnswerMode>(() => (needsGroqKeyForVoice ? "text" : "voice"));
  const [startingRecord, setStartingRecord] = useState(false);
  const [isRecording, setIsRecording] = useState(false);
  const [recordingSeconds, setRecordingSeconds] = useState(0);
  const [recordedAudio, setRecordedAudio] = useState<RecordedAudio | null>(null);
  const [textAnswer, setTextAnswer] = useState("");
  const [lastTranscript, setLastTranscript] = useState<string | null>(null);
  const [historyExpanded, setHistoryExpanded] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [finishing, setFinishing] = useState(false);
  const [confirmFinish, setConfirmFinish] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [syncingQuestion, setSyncingQuestion] = useState(false);
  const [syncQuestionError, setSyncQuestionError] = useState<string | null>(null);
  const [overdueSyncTimedOut, setOverdueSyncTimedOut] = useState(false);
  const [overdueSyncFatalError, setOverdueSyncFatalError] = useState<string | null>(null);
  const [overdueRetryError, setOverdueRetryError] = useState<string | null>(null);
  const [retryingOverdueSync, setRetryingOverdueSync] = useState(false);
  const [remainingSeconds, setRemainingSeconds] = useState<number | null>(() =>
    computeRemainingSeconds(session.started_at, session.time_limit_seconds),
  );
  const [elapsedSeconds, setElapsedSeconds] = useState<number | null>(() =>
    computeElapsedSeconds(session.started_at),
  );

  const recorderRef = useRef<AudioRecorder | null>(null);
  const recordIntervalRef = useRef<number | null>(null);
  const stoppingRef = useRef(false);
  const submittingRef = useRef(false);
  const finishingRef = useRef(false);
  const startingRecordRef = useRef(false);
  const syncingQuestionRef = useRef(false);
  const retryingOverdueSyncRef = useRef(false);
  const mountedRef = useRef(true);

  const currentQuestion = session.current_question;
  const isTimeUp = remainingSeconds === 0;
  const busy = submitting || finishing || startingRecord;

  // Đồng hồ đếm ngược (khi có giới hạn) hoặc đếm thời gian đã trôi qua (khi không giới hạn).
  useEffect(() => {
    setRemainingSeconds(computeRemainingSeconds(session.started_at, session.time_limit_seconds));
    setElapsedSeconds(computeElapsedSeconds(session.started_at));
    if (!session.started_at) {
      return;
    }
    const timer = window.setInterval(() => {
      setRemainingSeconds(computeRemainingSeconds(session.started_at, session.time_limit_seconds));
      setElapsedSeconds(computeElapsedSeconds(session.started_at));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [session.started_at, session.time_limit_seconds]);

  // Sau khi hết giờ chính thức, poll nối tiếp sau thời gian ân hạn để chuyển sang chấm điểm.
  useEffect(() => {
    setOverdueSyncTimedOut(false);
    setOverdueSyncFatalError(null);
    setOverdueRetryError(null);

    if (!isTimeUp || !session.started_at) {
      return;
    }
    const initialDelayMs = computeOverdueSyncDelayMs(
      session.started_at,
      session.time_limit_seconds,
      ANSWER_GRACE_SECONDS,
    );
    if (initialDelayMs === null) {
      return;
    }

    let cancelled = false;
    let timerId: number | null = null;
    let pollStartedAtMs: number | null = null;

    const scheduleNext = (delayMs: number) => {
      if (cancelled || !mountedRef.current) {
        return;
      }
      timerId = window.setTimeout(() => {
        void pollOnce();
      }, delayMs);
    };

    const pollOnce = async () => {
      if (cancelled || !mountedRef.current) {
        return;
      }
      if (pollStartedAtMs === null) {
        pollStartedAtMs = Date.now();
      }

      try {
        const fresh = await getSession(session.session_id);
        const storeState = useSessionStore.getState();
        if (
          cancelled ||
          !mountedRef.current ||
          storeState.sessionId !== session.session_id ||
          storeState.session?.status !== "interviewing"
        ) {
          return;
        }
        setSession(fresh);

        const action = decideOverdueSyncAction({
          outcome: { kind: "success", status: fresh.status },
          pollStartedAtMs,
          nowMs: Date.now(),
          maxDurationMs: OVERDUE_SYNC_MAX_DURATION_MS,
        });
        if (action === "retry") {
          scheduleNext(OVERDUE_SYNC_INTERVAL_MS);
        } else if (action === "stop_timeout") {
          setOverdueSyncTimedOut(true);
        }
      } catch (err) {
        const storeState = useSessionStore.getState();
        if (
          cancelled ||
          !mountedRef.current ||
          storeState.sessionId !== session.session_id ||
          storeState.session?.status !== "interviewing"
        ) {
          return;
        }
        const fatal = isFatalSyncError(err);
        const action = decideOverdueSyncAction({
          outcome: { kind: "error", fatal },
          pollStartedAtMs,
          nowMs: Date.now(),
          maxDurationMs: OVERDUE_SYNC_MAX_DURATION_MS,
        });
        if (action === "retry") {
          scheduleNext(OVERDUE_SYNC_INTERVAL_MS);
        } else if (action === "stop_fatal") {
          setOverdueSyncFatalError(errorMessageVi(err));
        } else if (action === "stop_timeout") {
          setOverdueSyncTimedOut(true);
          setOverdueRetryError(errorMessageVi(err));
        }
      }
    };

    scheduleNext(initialDelayMs);

    return () => {
      cancelled = true;
      if (timerId !== null) {
        window.clearTimeout(timerId);
        timerId = null;
      }
    };
  }, [isTimeUp, session.session_id, session.started_at, session.time_limit_seconds, setSession]);

  // Dọn tài nguyên micro khi rời màn hình phỏng vấn.
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (recordIntervalRef.current !== null) {
        window.clearInterval(recordIntervalRef.current);
        recordIntervalRef.current = null;
      }
      if (recorderRef.current) {
        void recorderRef.current.cancel();
      }
    };
  }, []);

  // Xóa bản ghi âm / ô nhập khi sang câu hỏi mới.
  useEffect(() => {
    setRecordedAudio(null);
    setTextAnswer("");
    setError(null);
    setSyncQuestionError(null);
  }, [currentQuestion?.turn_id]);

  const syncMissingQuestion = useCallback(async () => {
    if (syncingQuestionRef.current) {
      return;
    }
    syncingQuestionRef.current = true;
    if (mountedRef.current) {
      setSyncingQuestion(true);
      setSyncQuestionError(null);
    }
    try {
      const fresh = await getSession(session.session_id);
      if (mountedRef.current && useSessionStore.getState().sessionId === session.session_id) {
        setSession(fresh);
      }
    } catch (err) {
      if (mountedRef.current) {
        setSyncQuestionError(errorMessageVi(err));
      }
    } finally {
      syncingQuestionRef.current = false;
      if (mountedRef.current) {
        setSyncingQuestion(false);
      }
    }
  }, [session.session_id, setSession]);

  // Khi đang ở trạng thái interviewing nhưng thiếu câu hỏi hiện tại, tự động đồng bộ lại từ server.
  useEffect(() => {
    if (!currentQuestion) {
      void syncMissingQuestion();
    }
  }, [currentQuestion, syncMissingQuestion]);

  const syncSessionIfConflict = useCallback(
    async (err: unknown) => {
      if (!(err instanceof ApiError) || err.status !== 409 || !CONFLICT_SYNC_CODES.has(err.code)) {
        return;
      }
      try {
        const fresh = await getSession(session.session_id);
        if (mountedRef.current && useSessionStore.getState().sessionId === session.session_id) {
          setSession(fresh);
        }
      } catch {
        // Bỏ qua lỗi đồng bộ phụ; người dùng thấy thông báo lỗi chính.
      }
    },
    [session.session_id, setSession],
  );

  const handleRetryOverdueSync = useCallback(async () => {
    if (retryingOverdueSyncRef.current) {
      return;
    }
    const targetSessionId = session.session_id;
    retryingOverdueSyncRef.current = true;
    setRetryingOverdueSync(true);
    setOverdueRetryError(null);
    try {
      const fresh = await getSession(targetSessionId);
      const storeState = useSessionStore.getState();
      if (
        !mountedRef.current ||
        storeState.sessionId !== targetSessionId ||
        storeState.session?.status !== "interviewing"
      ) {
        return;
      }
      setSession(fresh);
      if (fresh.status === "interviewing") {
        setOverdueRetryError(
          "Phiên vẫn đang ở trạng thái phỏng vấn trên máy chủ. Bạn có thể bấm “Thử tải lại” sau ít giây hoặc bấm “Kết thúc sớm”.",
        );
      }
    } catch (err) {
      if (!mountedRef.current || useSessionStore.getState().sessionId !== targetSessionId) {
        return;
      }
      if (isFatalSyncError(err)) {
        setOverdueSyncTimedOut(false);
        setOverdueSyncFatalError(errorMessageVi(err));
      } else {
        setOverdueRetryError(errorMessageVi(err));
      }
    } finally {
      retryingOverdueSyncRef.current = false;
      if (mountedRef.current) {
        setRetryingOverdueSync(false);
      }
    }
  }, [session.session_id, setSession]);

  const stopRecording = useCallback(async () => {
    if (stoppingRef.current || !recorderRef.current?.isRecording) {
      return;
    }
    stoppingRef.current = true;
    if (recordIntervalRef.current !== null) {
      window.clearInterval(recordIntervalRef.current);
      recordIntervalRef.current = null;
    }
    try {
      const result = await recorderRef.current.stop();
      if (!mountedRef.current) {
        return;
      }
      setIsRecording(false);

      if (result.durationSeconds < STT_MIN_DURATION_SECONDS) {
        setRecordedAudio(null);
        setError("Đoạn ghi âm ngắn hơn 1 giây. Vui lòng nói rõ hơn và thu lại.");
        return;
      }
      if (result.durationSeconds > STT_MAX_DURATION_SECONDS) {
        setRecordedAudio(null);
        setError(
          `Đoạn ghi âm vượt quá ${STT_MAX_DURATION_SECONDS} giây. Vui lòng trả lời ngắn gọn hơn.`,
        );
        return;
      }
      if (result.blob.size > STT_MAX_AUDIO_BYTES) {
        setRecordedAudio(null);
        setError("Tệp âm thanh vượt quá 5 MB cho phép. Vui lòng thu ngắn lại hoặc gõ văn bản.");
        return;
      }
      setRecordedAudio(result);
      setError(null);
    } catch (err) {
      if (!mountedRef.current) {
        return;
      }
      setIsRecording(false);
      setError(
        err instanceof RecorderError
          ? err.message
          : "Không thể dừng ghi âm đúng cách, vui lòng thử thu lại.",
      );
    } finally {
      stoppingRef.current = false;
    }
  }, []);

  async function handleStartRecording() {
    if (
      startingRecordRef.current ||
      submittingRef.current ||
      finishingRef.current ||
      isRecording
    ) {
      return;
    }
    startingRecordRef.current = true;
    setStartingRecord(true);
    setError(null);
    setRecordedAudio(null);
    if (!recorderRef.current) {
      recorderRef.current = new AudioRecorder();
    }
    try {
      const started = await recorderRef.current.start({
        maxDurationSeconds: STT_MAX_DURATION_SECONDS,
        onMaxDurationReached: () => {
          void stopRecording();
        },
      });
      if (!started || !mountedRef.current) {
        return;
      }
      if (recordIntervalRef.current !== null) {
        window.clearInterval(recordIntervalRef.current);
        recordIntervalRef.current = null;
      }
      const startedAt = Date.now();
      setRecordingSeconds(0);
      setIsRecording(true);
      recordIntervalRef.current = window.setInterval(() => {
        const elapsed = Math.min(STT_MAX_DURATION_SECONDS, (Date.now() - startedAt) / 1000);
        setRecordingSeconds(elapsed);
        if (elapsed >= STT_MAX_DURATION_SECONDS) {
          void stopRecording();
        }
      }, 250);
    } catch (err) {
      if (!mountedRef.current) {
        return;
      }
      setIsRecording(false);
      if (err instanceof RecorderError) {
        setError(err.message);
        if (
          err.code === "permission_denied" ||
          err.code === "not_supported" ||
          err.code === "device_unavailable"
        ) {
          setMode("text");
        }
      } else {
        setError("Không thể khởi động micro. Bạn có thể chuyển sang trả lời bằng văn bản.");
        setMode("text");
      }
    } finally {
      startingRecordRef.current = false;
      if (mountedRef.current) {
        setStartingRecord(false);
      }
    }
  }

  async function handleSubmitAudio() {
    if (
      !currentQuestion ||
      !recordedAudio ||
      submittingRef.current ||
      finishingRef.current ||
      startingRecordRef.current ||
      isRecording
    ) {
      return;
    }
    if (
      recordedAudio.durationSeconds < STT_MIN_DURATION_SECONDS ||
      recordedAudio.durationSeconds > STT_MAX_DURATION_SECONDS ||
      recordedAudio.blob.size > STT_MAX_AUDIO_BYTES
    ) {
      setError("Bản ghi âm không đạt giới hạn thời lượng hoặc dung lượng cho phép.");
      return;
    }

    submittingRef.current = true;
    setError(null);
    setSubmitting(true);
    try {
      const response = await answerAudio(
        session.session_id,
        currentQuestion.turn_id,
        recordedAudio.blob,
      );
      if (mountedRef.current) {
        setLastTranscript(response.transcript);
        setRecordedAudio(null);
      }
      applyAnswerResult(session.session_id, currentQuestion, response);
    } catch (err) {
      if (mountedRef.current) {
        setError(errorMessageVi(err));
      }
      await syncSessionIfConflict(err);
    } finally {
      submittingRef.current = false;
      if (mountedRef.current) {
        setSubmitting(false);
      }
    }
  }

  async function handleSubmitText(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (
      !currentQuestion ||
      submittingRef.current ||
      finishingRef.current ||
      startingRecordRef.current
    ) {
      return;
    }
    const trimmed = textAnswer.trim();
    if (!trimmed) {
      setError("Vui lòng nhập câu trả lời trước khi gửi.");
      return;
    }
    if (trimmed.length > ANSWER_MAX_CHARS) {
      setError(`Câu trả lời vượt quá ${ANSWER_MAX_CHARS.toLocaleString("vi-VN")} ký tự.`);
      return;
    }

    submittingRef.current = true;
    setError(null);
    setSubmitting(true);
    try {
      const response = await answerText(session.session_id, currentQuestion.turn_id, trimmed);
      if (mountedRef.current) {
        setLastTranscript(response.transcript);
        setTextAnswer("");
      }
      applyAnswerResult(session.session_id, currentQuestion, response);
    } catch (err) {
      if (mountedRef.current) {
        setError(errorMessageVi(err));
      }
      await syncSessionIfConflict(err);
    } finally {
      submittingRef.current = false;
      if (mountedRef.current) {
        setSubmitting(false);
      }
    }
  }

  async function handleConfirmFinish() {
    if (finishingRef.current || submittingRef.current || startingRecordRef.current) {
      return;
    }
    finishingRef.current = true;
    setError(null);
    setFinishing(true);
    try {
      if (recorderRef.current && (recorderRef.current.isRecording || recorderRef.current.isStarting)) {
        if (recordIntervalRef.current !== null) {
          window.clearInterval(recordIntervalRef.current);
          recordIntervalRef.current = null;
        }
        await recorderRef.current.cancel();
        if (mountedRef.current) {
          setIsRecording(false);
        }
      }
      const res = await finishSession(session.session_id);
      if (
        mountedRef.current &&
        useSessionStore.getState().sessionId === session.session_id &&
        res.status !== "deleted"
      ) {
        applyFinishResult(session.session_id, res.status);
      }
      try {
        const fresh = await getSession(session.session_id);
        if (mountedRef.current && useSessionStore.getState().sessionId === session.session_id) {
          setSession(fresh);
        }
      } catch {
        // Bỏ qua lỗi đồng bộ phụ vì trạng thái phiên đã được chuyển ngay từ kết quả finishSession.
      }
    } catch (err) {
      if (mountedRef.current) {
        setError(errorMessageVi(err));
      }
      await syncSessionIfConflict(err);
    } finally {
      finishingRef.current = false;
      if (mountedRef.current) {
        setFinishing(false);
        setConfirmFinish(false);
      }
    }
  }

  if (!currentQuestion) {
    return (
      <section className="mx-auto max-w-2xl space-y-4 rounded-2xl border border-border bg-surface p-6">
        <div className="flex items-center gap-2.5 text-sm text-ink-muted">
          {syncingQuestion ? (
            <Loader2
              className="h-4 w-4 shrink-0 text-primary motion-safe:animate-spin"
              aria-hidden="true"
            />
          ) : (
            <AlertCircle className="h-4 w-4 shrink-0 text-amber-accent" aria-hidden="true" />
          )}
          <span>
            {syncingQuestion
              ? "Đang đồng bộ câu hỏi hiện tại từ máy chủ…"
              : "Chưa nhận được câu hỏi hiện tại của buổi phỏng vấn."}
          </span>
        </div>
        {syncQuestionError ? (
          <p role="alert" className="text-sm font-medium text-danger">
            {syncQuestionError}
          </p>
        ) : null}
        <button
          type="button"
          disabled={syncingQuestion}
          onClick={() => void syncMissingQuestion()}
          className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-border-strong bg-surface px-4 py-2 text-sm font-semibold text-ink transition-colors duration-150 hover:bg-surface-subtle focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2 disabled:opacity-60"
        >
          <RefreshCw className="h-4 w-4" aria-hidden="true" />
          <span>{syncingQuestion ? "Đang tải lại…" : "Thử tải lại"}</span>
        </button>
      </section>
    );
  }

  const stageLabel = STAGE_LABELS[currentQuestion.stage];
  const isProbe = currentQuestion.kind === "probe";
  const clockColorClass =
    remainingSeconds === null
      ? "text-ink"
      : remainingSeconds <= 120
        ? "text-danger"
        : remainingSeconds <= 300
          ? "text-amber-ink"
          : "text-ink";

  return (
    <div className="mx-auto max-w-3xl space-y-5">
      {/* 1. Thanh tiến độ 6 giai đoạn & đồng hồ ít áp lực */}
      <section
        aria-label="Tiến độ buổi phỏng vấn"
        className="space-y-3 rounded-2xl border border-border bg-surface px-4 py-3.5 sm:px-5"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 flex-wrap items-center gap-2 text-sm">
            <span className="font-heading font-semibold text-ink">
              Giai đoạn {currentQuestion.stage_index}/6: {stageLabel}
            </span>
            <span className="rounded-md bg-surface-subtle px-2.5 py-0.5 text-xs font-medium tabular-nums text-ink-muted">
              Câu chính {currentQuestion.main_question_index}/{session.max_main_questions}
            </span>
          </div>

          <div className="flex items-center gap-3">
            {remainingSeconds !== null ? (
              <div
                aria-label="Thời gian còn lại"
                className="inline-flex items-center gap-1.5 rounded-lg bg-canvas px-2.5 py-1.5 text-sm"
              >
                <Clock className={`h-4 w-4 shrink-0 ${clockColorClass}`} aria-hidden="true" />
                <span
                  aria-live="off"
                  className={`font-heading font-semibold tabular-nums ${clockColorClass}`}
                >
                  {formatClock(remainingSeconds)}
                </span>
              </div>
            ) : elapsedSeconds !== null ? (
              <div
                aria-label="Thời gian đã phỏng vấn"
                className="inline-flex items-center gap-1.5 rounded-lg bg-canvas px-2.5 py-1.5 text-sm"
              >
                <Clock className="h-4 w-4 shrink-0 text-ink-muted" aria-hidden="true" />
                <span
                  aria-live="off"
                  className="font-heading font-semibold tabular-nums text-ink"
                >
                  {formatClock(elapsedSeconds)}
                </span>
              </div>
            ) : null}

            <button
              type="button"
              disabled={busy}
              onClick={() => setConfirmFinish(true)}
              className="inline-flex min-h-[44px] items-center rounded-xl border border-border-strong bg-surface px-3.5 py-2 text-xs font-semibold text-ink-muted transition-colors duration-150 hover:border-danger-border hover:bg-danger-soft hover:text-danger focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-danger focus-visible:ring-offset-1 disabled:opacity-60"
            >
              Kết thúc sớm
            </button>
          </div>
        </div>

        {/* Thang 6 bước trực quan */}
        <div className="grid grid-cols-6 gap-1.5" aria-hidden="true">
          {STAGE_STEPS.map((step) => {
            const passed = step < currentQuestion.stage_index;
            const current = step === currentQuestion.stage_index;
            return (
              <div
                key={step}
                className={`h-1.5 rounded-full transition-colors duration-200 ${
                  passed
                    ? "bg-primary"
                    : current
                      ? "bg-primary/65 ring-1 ring-primary"
                      : "bg-surface-subtle"
                }`}
              />
            );
          })}
        </div>
      </section>

      {isTimeUp ? (
        overdueSyncFatalError ? (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-xl border border-danger-border bg-danger-soft px-4 py-3 text-sm text-danger"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{overdueSyncFatalError}</span>
          </div>
        ) : (
          <div
            role="status"
            aria-live="polite"
            className="space-y-3 rounded-xl border border-amber-border bg-amber-soft px-4 py-3.5 text-sm text-amber-ink"
          >
            <p className="leading-relaxed">
              Đã hết thời gian phỏng vấn chính thức. Bạn còn {Math.round(ANSWER_GRACE_SECONDS / 60)}{" "}
              phút ân hạn để hoàn tất câu trả lời hiện tại hoặc bấm “Kết thúc sớm”; hệ thống sẽ tự
              động chuyển sang chấm điểm sau khi hết thời gian ân hạn.
            </p>
            {overdueSyncTimedOut ? (
              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-amber-border pt-2.5">
                <p className="text-xs font-medium text-amber-ink">
                  {overdueRetryError ??
                    "Chưa thể tự động đồng bộ chuyển sang chấm điểm sau thời gian chờ. Bạn có thể bấm “Thử tải lại” hoặc “Kết thúc sớm”."}
                </p>
                <button
                  type="button"
                  disabled={retryingOverdueSync || busy}
                  onClick={() => void handleRetryOverdueSync()}
                  className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg border border-amber-border bg-surface px-3.5 py-2 text-xs font-semibold text-amber-ink transition-colors duration-150 hover:bg-amber-soft focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-accent disabled:opacity-60"
                >
                  <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{retryingOverdueSync ? "Đang tải lại…" : "Thử tải lại"}</span>
                </button>
              </div>
            ) : null}
          </div>
        )
      ) : null}

      {confirmFinish ? (
        <div
          role="alertdialog"
          aria-label="Xác nhận kết thúc sớm"
          className="flex flex-wrap items-center justify-between gap-4 overscroll-contain rounded-2xl border border-amber-border bg-amber-soft px-5 py-4 text-sm text-amber-ink"
        >
          <span className="max-w-[54ch] leading-relaxed">
            Bạn chắc chắn muốn kết thúc buổi phỏng vấn sớm? Các phần chưa hỏi sẽ được ghi nhận là
            chưa phủ trong báo cáo.
          </span>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={finishing}
              onClick={() => setConfirmFinish(false)}
              className="inline-flex min-h-[44px] items-center rounded-xl border border-border-strong bg-surface px-4 py-2 text-xs font-semibold text-ink transition-colors duration-150 hover:bg-surface-subtle focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
            >
              Tiếp tục phỏng vấn
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={handleConfirmFinish}
              className="inline-flex min-h-[44px] items-center rounded-xl bg-danger px-4 py-2 text-xs font-semibold text-white transition-colors duration-150 hover:bg-danger-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-danger focus-visible:ring-offset-1 disabled:opacity-60"
            >
              {finishing ? "Đang kết thúc…" : "Xác nhận kết thúc"}
            </button>
          </div>
        </div>
      ) : null}

      {/* 2. Câu hỏi hiện tại — tâm điểm đọc rõ ràng */}
      <section
        aria-label="Câu hỏi hiện tại"
        className={`rounded-2xl border border-border border-l-4 bg-surface p-6 sm:p-8 ${
          isProbe ? "border-l-amber-accent" : "border-l-primary"
        }`}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span
            className={
              isProbe
                ? "inline-flex items-center gap-1.5 rounded-lg bg-amber-soft px-3 py-1 text-xs font-semibold text-amber-ink"
                : "inline-flex items-center gap-1.5 rounded-lg bg-primary-soft px-3 py-1 text-xs font-semibold text-primary"
            }
          >
            {isProbe ? (
              <CornerDownRight className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <MessageSquare className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            <span>{isProbe ? "Câu hỏi vặn — đào sâu thêm" : "Câu hỏi chính"}</span>
          </span>

          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-ink-muted">
            <Globe className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{LANGUAGE_LABELS[currentQuestion.language]}</span>
          </span>
        </div>

        <p className="mt-4 whitespace-pre-wrap break-words font-heading text-xl font-medium leading-[1.6] text-ink sm:text-2xl">
          {currentQuestion.question}
        </p>
      </section>

      {/* 3. Khu vực trả lời cố định (sticky bottom dock) — trạng thái ĐANG GHI ÂM nổi bật nhất */}
      <section
        aria-label="Khu vực trả lời"
        className={`sticky bottom-3 z-10 safe-bottom-pad space-y-4 rounded-2xl p-5 shadow-md transition-[background-color,border-color] duration-150 sm:p-6 ${
          isRecording
            ? "border-2 border-danger bg-danger-soft"
            : "border border-border-strong bg-surface"
        }`}
      >
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/80 pb-3">
          <h2 className="font-heading text-sm font-semibold text-ink">
            {mode === "voice" ? "Trả lời bằng giọng nói" : "Trả lời bằng văn bản"}
          </h2>

          <button
            type="button"
            disabled={isRecording || busy}
            onClick={() => {
              setMode((prev) => (prev === "voice" ? "text" : "voice"));
              setError(null);
            }}
            className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold text-primary transition-colors duration-150 hover:bg-primary-soft focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary disabled:cursor-not-allowed disabled:opacity-50"
          >
            {mode === "voice" ? (
              <>
                <Keyboard className="h-4 w-4" aria-hidden="true" />
                <span>Trả lời bằng văn bản</span>
              </>
            ) : (
              <>
                <Mic className="h-4 w-4" aria-hidden="true" />
                <span>Chuyển sang ghi âm giọng nói</span>
              </>
            )}
          </button>
        </div>

        {mode === "voice" ? (
          needsGroqKeyForVoice ? (
            <div className="space-y-3 rounded-xl border border-amber-border bg-amber-soft p-4 text-sm text-amber-ink">
              <p className="font-semibold">
                Cần khóa API Groq để bật ghi âm giọng nói (Whisper).
              </p>
              <p className="text-xs leading-relaxed">
                Bạn có thể dán khóa Groq miễn phí ngay bên dưới để nói, hoặc chuyển sang trả lời
                bằng văn bản mà không cần khóa Groq.
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  aria-label="Groq API Key"
                  value={sttApiKey}
                  onChange={(e) => setSttApiKey(e.target.value)}
                  placeholder="Dán Groq API Key (gsk_...)"
                  className="min-h-[44px] flex-1 rounded-xl border border-amber-border bg-surface px-3.5 py-2 text-sm text-ink placeholder:text-ink-muted/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                />
                <button
                  type="button"
                  onClick={() => setMode("text")}
                  className="inline-flex min-h-[44px] items-center rounded-xl border border-border-strong bg-surface px-4 py-2 text-xs font-semibold text-ink hover:bg-surface-subtle"
                >
                  Gõ văn bản thay thế
                </button>
              </div>
            </div>
          ) : (
            <div className="space-y-4">
            {isRecording ? (
              <div className="flex flex-col items-center gap-4 py-1 text-center">
                <div className="flex flex-wrap items-center justify-center gap-3">
                  <span className="relative flex h-3.5 w-3.5" aria-hidden="true">
                    <span className="absolute inline-flex h-full w-full rounded-full bg-danger opacity-75 motion-safe:animate-ping" />
                    <span className="relative inline-flex h-3.5 w-3.5 rounded-full bg-danger" />
                  </span>
                  <span className="font-heading text-sm font-semibold text-danger">
                    Đang ghi âm
                  </span>
                  <span className="inline-flex h-5 items-center gap-1" aria-hidden="true">
                    <span className="rec-bar-1 h-4 w-1 rounded-full bg-danger" />
                    <span className="rec-bar-2 h-5 w-1 rounded-full bg-danger" />
                    <span className="rec-bar-3 h-3.5 w-1 rounded-full bg-danger" />
                    <span className="rec-bar-4 h-[18px] w-1 rounded-full bg-danger" />
                  </span>
                </div>

                <p
                  aria-live="off"
                  className="font-heading text-2xl font-semibold tabular-nums text-danger"
                >
                  {formatClock(recordingSeconds)}{" "}
                  <span className="text-base font-medium text-danger/75">
                    / {formatClock(STT_MAX_DURATION_SECONDS)}
                  </span>
                </p>

                <button
                  type="button"
                  disabled={finishing}
                  onClick={() => void stopRecording()}
                  className="inline-flex min-h-[56px] min-w-[220px] items-center justify-center gap-2.5 rounded-full bg-danger px-7 py-3 text-base font-semibold text-white shadow-sm transition-colors duration-150 hover:bg-danger-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-danger focus-visible:ring-offset-2 disabled:opacity-60"
                >
                  <Square className="h-4 w-4 fill-current" aria-hidden="true" />
                  <span>Dừng ghi âm</span>
                </button>
              </div>
            ) : recordedAudio ? (
              <div className="space-y-4">
                <div className="flex items-center gap-2 rounded-xl border border-sage-border bg-sage-soft px-3.5 py-2.5 text-sm font-medium text-sage-ink">
                  <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span className="tabular-nums">
                    Đã thu {recordedAudio.durationSeconds.toFixed(1)} giây (
                    {Math.max(1, Math.round(recordedAudio.blob.size / 1024))} KB)
                  </span>
                </div>

                <div className="flex flex-wrap items-center justify-center gap-3 sm:justify-end">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={handleStartRecording}
                    className="inline-flex min-h-[48px] items-center justify-center gap-2 rounded-xl border border-border-strong bg-surface px-5 py-2.5 text-sm font-semibold text-ink transition-colors duration-150 hover:bg-surface-subtle focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2 disabled:opacity-60"
                  >
                    <RotateCcw className="h-4 w-4" aria-hidden="true" />
                    <span>Thu lại</span>
                  </button>

                  <button
                    type="button"
                    disabled={busy}
                    onClick={handleSubmitAudio}
                    className="inline-flex min-h-[48px] items-center justify-center gap-2 rounded-xl bg-primary px-6 py-2.5 text-sm font-semibold text-white transition-colors duration-150 hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2 disabled:opacity-60"
                  >
                    {submitting ? (
                      <>
                        <Loader2
                          className="h-4 w-4 motion-safe:animate-spin"
                          aria-hidden="true"
                        />
                        <span>Đang nhận dạng &amp; xử lý…</span>
                      </>
                    ) : (
                      <>
                        <Send className="h-4 w-4" aria-hidden="true" />
                        <span>Gửi câu trả lời</span>
                      </>
                    )}
                  </button>
                </div>
              </div>
            ) : (
              <div className="flex flex-col items-center gap-3 py-1 text-center">
                <button
                  type="button"
                  disabled={busy}
                  onClick={handleStartRecording}
                  className="inline-flex min-h-[60px] min-w-[230px] items-center justify-center gap-2.5 rounded-full bg-primary px-7 py-3 text-base font-semibold text-white shadow-sm transition-colors duration-150 hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2 disabled:opacity-60"
                >
                  {startingRecord ? (
                    <>
                      <Loader2 className="h-5 w-5 motion-safe:animate-spin" aria-hidden="true" />
                      <span>Đang mở micro…</span>
                    </>
                  ) : (
                    <>
                      <Mic className="h-5 w-5" aria-hidden="true" />
                      <span>Bắt đầu ghi âm</span>
                    </>
                  )}
                </button>
                <p className="text-xs text-ink-muted">
                  Tối thiểu {STT_MIN_DURATION_SECONDS} giây, tối đa {STT_MAX_DURATION_SECONDS} giây
                  • Âm thanh chỉ xử lý tạm trong RAM, không lưu lại.
                </p>
              </div>
            )}
            </div>
          )
        ) : (
          <form onSubmit={handleSubmitText} className="space-y-3">
            <label htmlFor="text-answer-input" className="sr-only">
              Nội dung câu trả lời
            </label>
            <textarea
              id="text-answer-input"
              name="text_answer"
              autoComplete="off"
              rows={4}
              value={textAnswer}
              onChange={(e) => setTextAnswer(e.target.value)}
              disabled={busy}
              placeholder="Nhập câu trả lời của bạn…"
              className="w-full rounded-xl border border-border-strong bg-surface px-3.5 py-2.5 text-sm leading-relaxed text-ink placeholder:text-ink-muted/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary disabled:bg-surface-subtle"
            />
            <div className="flex items-center justify-between text-xs text-ink-muted">
              <span>Tối đa {ANSWER_MAX_CHARS.toLocaleString("vi-VN")} ký tự</span>
              <span className="tabular-nums">
                {textAnswer.trim().length.toLocaleString("vi-VN")} /{" "}
                {ANSWER_MAX_CHARS.toLocaleString("vi-VN")}
              </span>
            </div>
            <div className="flex justify-end">
              <button
                type="submit"
                disabled={busy}
                className="inline-flex min-h-[48px] items-center justify-center gap-2 rounded-xl bg-primary px-6 py-2.5 text-sm font-semibold text-white transition-colors duration-150 hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2 disabled:opacity-60"
              >
                {submitting ? (
                  <>
                    <Loader2 className="h-4 w-4 motion-safe:animate-spin" aria-hidden="true" />
                    <span>Đang gửi…</span>
                  </>
                ) : (
                  <>
                    <Send className="h-4 w-4" aria-hidden="true" />
                    <span>Gửi câu trả lời</span>
                  </>
                )}
              </button>
            </div>
          </form>
        )}

        {error ? (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-xl border border-danger-border bg-danger-soft px-4 py-3 text-sm text-danger"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{error}</span>
          </div>
        ) : null}
      </section>

      {/* 4. Transcript lượt vừa trả lời */}
      {lastTranscript !== null ? (
        <section
          aria-live="polite"
          className="rounded-xl border border-sage-border bg-sage-soft p-4 text-sm text-ink"
        >
          <p className="text-xs font-semibold text-sage-ink">
            Transcript vừa ghi nhận (đã ẩn PII)
          </p>
          <p className="mt-1.5 whitespace-pre-wrap break-words leading-relaxed">{lastTranscript}</p>
        </section>
      ) : null}

      {/* 5. Lịch sử các lượt trước — thu gọn mặc định để giữ tập trung */}
      {transcriptHistory.length > 0 ? (
        <section className="overflow-hidden rounded-2xl border border-border bg-surface">
          <button
            type="button"
            aria-expanded={historyExpanded}
            aria-controls="transcript-history-list"
            onClick={() => setHistoryExpanded((prev) => !prev)}
            className="flex min-h-[48px] w-full items-center justify-between gap-3 px-5 py-3 text-left text-sm font-semibold text-ink transition-colors duration-150 hover:bg-surface-subtle focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary"
          >
            <span className="tabular-nums">
              Lịch sử các lượt đã trả lời ({transcriptHistory.length})
            </span>
            <ChevronDown
              aria-hidden="true"
              className={`h-4 w-4 shrink-0 text-ink-muted transition-transform duration-200 ${
                historyExpanded ? "rotate-180" : ""
              }`}
            />
          </button>

          {historyExpanded ? (
            <div
              id="transcript-history-list"
              className="space-y-3 border-t border-border bg-canvas/50 p-4 sm:p-5"
            >
              {transcriptHistory.map((item) => (
                <div
                  key={item.turnId}
                  className="space-y-1.5 rounded-xl border border-border bg-surface p-3.5 text-sm"
                >
                  <p className="text-xs font-semibold text-ink-muted">
                    {STAGE_LABELS[item.stage]} —{" "}
                    {item.kind === "probe" ? "Hỏi vặn" : `Câu chính ${item.mainQuestionIndex}`}
                  </p>
                  <p className="whitespace-pre-wrap break-words font-medium text-ink">
                    {item.question}
                  </p>
                  <p className="whitespace-pre-wrap break-words text-ink-muted">
                    Trả lời: {item.transcript}
                  </p>
                </div>
              ))}
            </div>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}
