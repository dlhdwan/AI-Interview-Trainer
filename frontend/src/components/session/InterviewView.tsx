import { Mic } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { answerAudio, answerText, finishSession, getSession } from "../../api/client";
import { ApiError, errorMessageVi } from "../../api/errors";
import type { SessionView } from "../../api/types";
import { AudioRecorder, RecorderError, type RecordedAudio } from "../../audio/recorder";
import { STAGE_LABELS } from "../../config/labels";
import {
  ANSWER_GRACE_SECONDS,
  ANSWER_MAX_CHARS,
  STT_MAX_AUDIO_BYTES,
  STT_MAX_DURATION_SECONDS,
  STT_MIN_DURATION_SECONDS,
} from "../../config/limits";
import { useByokStore } from "../../store/byokStore";
import { useSessionStore } from "../../store/sessionStore";
import { ErrorText } from "../ui/ErrorText";
import { MessageScreen } from "../ui/MessageScreen";
import { Waveform } from "../ui/Waveform";
import { buttonClass } from "../ui/buttonClass";
import { AnswerHistory } from "./AnswerHistory";
import { SttKeyForm } from "./SttKeyForm";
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

const QUIET_BUTTON =
  "inline-flex min-h-[44px] items-center rounded px-2 text-base text-night-muted underline underline-offset-[5px] transition-colors duration-150 hover:text-white focus-ring disabled:opacity-60";

/** `00:42` → `0:42`. */
function shortClock(totalSeconds: number): string {
  return formatClock(totalSeconds).replace(/^0/, "");
}

export function InterviewView({ session }: InterviewViewProps) {
  const setSession = useSessionStore((state) => state.setSession);
  const applyAnswerResult = useSessionStore((state) => state.applyAnswerResult);
  const applyFinishResult = useSessionStore((state) => state.applyFinishResult);
  const transcriptHistory = useSessionStore((state) => state.transcriptHistory);
  const sttApiKey = useByokStore((state) => state.sttApiKey);
  const appConfig = useByokStore((state) => state.appConfig);
  const setSttApiKey = useByokStore((state) => state.setSttApiKey);

  const needsGroqKeyForVoice = Boolean(appConfig?.byok_enabled) && !sttApiKey.trim();

  // Người dùng chưa chọn thì đi theo cấu hình, vì `/config` có thể về sau câu hỏi đầu tiên.
  const [chosenMode, setMode] = useState<AnswerMode | null>(null);
  const mode = chosenMode ?? (needsGroqKeyForVoice ? "text" : "voice");
  const [startingRecord, setStartingRecord] = useState(false);
  const [isRecording, setIsRecording] = useState(false);
  const [recordingSeconds, setRecordingSeconds] = useState(0);
  const [voiceLevel, setVoiceLevel] = useState(0);
  const [recordedAudio, setRecordedAudio] = useState<RecordedAudio | null>(null);
  const [textAnswer, setTextAnswer] = useState("");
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
  const questionRef = useRef<HTMLHeadingElement | null>(null);
  const sendButtonRef = useRef<HTMLButtonElement | null>(null);
  const seenTurnIdRef = useRef(session.current_question?.turn_id);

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
    // Nút vừa bấm đã biến mất, nên đưa focus về câu hỏi mới để trình đọc màn hình đọc luôn.
    if (currentQuestion && currentQuestion.turn_id !== seenTurnIdRef.current) {
      seenTurnIdRef.current = currentQuestion.turn_id;
      questionRef.current?.focus();
    }
    // Chỉ chạy khi đổi câu hỏi, không chạy khi server trả lại cùng một câu.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentQuestion?.turn_id]);

  // Đang nghe thì nút micro được thay bằng nút gửi: giữ focus cho người dùng bàn phím.
  useEffect(() => {
    if (isRecording) {
      sendButtonRef.current?.focus();
    }
  }, [isRecording]);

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

  const stopRecording = useCallback(async (): Promise<RecordedAudio | null> => {
    if (stoppingRef.current || !recorderRef.current?.isRecording) {
      return null;
    }
    stoppingRef.current = true;
    if (recordIntervalRef.current !== null) {
      window.clearInterval(recordIntervalRef.current);
      recordIntervalRef.current = null;
    }
    try {
      const result = await recorderRef.current.stop();
      if (!mountedRef.current) {
        return null;
      }
      setIsRecording(false);

      if (result.durationSeconds < STT_MIN_DURATION_SECONDS) {
        setRecordedAudio(null);
        setError("Đoạn ghi âm ngắn hơn 1 giây. Vui lòng nói rõ hơn và thu lại.");
        return null;
      }
      if (result.durationSeconds > STT_MAX_DURATION_SECONDS) {
        setRecordedAudio(null);
        setError(
          `Đoạn ghi âm vượt quá ${STT_MAX_DURATION_SECONDS} giây. Vui lòng trả lời ngắn gọn hơn.`,
        );
        return null;
      }
      if (result.blob.size > STT_MAX_AUDIO_BYTES) {
        setRecordedAudio(null);
        setError("Tệp âm thanh vượt quá 5 MB cho phép. Vui lòng thu ngắn lại hoặc gõ văn bản.");
        return null;
      }
      setRecordedAudio(result);
      setError(null);
      return result;
    } catch (err) {
      if (!mountedRef.current) {
        return null;
      }
      setIsRecording(false);
      setError(
        err instanceof RecorderError
          ? err.message
          : "Không thể dừng ghi âm đúng cách, vui lòng thử thu lại.",
      );
      return null;
    } finally {
      stoppingRef.current = false;
    }
  }, []);

  /** Bỏ đoạn đang ghi hoặc vừa ghi. Trả về `false` nếu đang bận dừng ghi âm. */
  async function discardRecording(): Promise<boolean> {
    if (stoppingRef.current) {
      return false;
    }
    stoppingRef.current = true;
    if (recordIntervalRef.current !== null) {
      window.clearInterval(recordIntervalRef.current);
      recordIntervalRef.current = null;
    }
    try {
      await recorderRef.current?.cancel();
    } finally {
      stoppingRef.current = false;
    }
    if (!mountedRef.current) {
      return false;
    }
    setIsRecording(false);
    setRecordedAudio(null);
    setError(null);
    return true;
  }

  async function handleRestartRecording() {
    if (submittingRef.current || finishingRef.current || startingRecordRef.current) {
      return;
    }
    if (await discardRecording()) {
      await handleStartRecording();
    }
  }

  async function handleToggleMode() {
    if (submittingRef.current || finishingRef.current || startingRecordRef.current) {
      return;
    }
    if (recorderRef.current?.isRecording && !(await discardRecording())) {
      return;
    }
    setMode(mode === "voice" ? "text" : "voice");
    setError(null);
  }

  async function handleStartRecording() {
    if (
      startingRecordRef.current ||
      submittingRef.current ||
      finishingRef.current ||
      recorderRef.current?.isRecording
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
      setVoiceLevel(0);
      setIsRecording(true);
      recordIntervalRef.current = window.setInterval(() => {
        const elapsed = Math.min(STT_MAX_DURATION_SECONDS, (Date.now() - startedAt) / 1000);
        setRecordingSeconds(elapsed);
        setVoiceLevel(recorderRef.current?.level ?? 0);
        if (elapsed >= STT_MAX_DURATION_SECONDS) {
          void stopRecording();
        }
      }, 200);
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

  /** Gửi câu trả lời: đang ghi thì dừng rồi gửi luôn, đã dừng thì gửi đoạn vừa thu. */
  async function handleSendVoice() {
    if (submittingRef.current || finishingRef.current || startingRecordRef.current) {
      return;
    }
    const audio = recorderRef.current?.isRecording ? await stopRecording() : recordedAudio;
    if (!currentQuestion || !audio || submittingRef.current || finishingRef.current) {
      return;
    }

    submittingRef.current = true;
    setError(null);
    setSubmitting(true);
    try {
      const response = await answerAudio(
        session.session_id,
        currentQuestion.turn_id,
        audio.blob,
      );
      if (mountedRef.current) {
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
      <MessageScreen
        title={syncingQuestion ? "Đang lấy câu hỏi…" : "Chưa nhận được câu hỏi"}
        actions={
          <button
            type="button"
            disabled={syncingQuestion}
            onClick={() => void syncMissingQuestion()}
            className={buttonClass("light")}
          >
            {syncingQuestion ? "Đang tải lại…" : "Thử tải lại"}
          </button>
        }
      >
        {syncQuestionError ?? "Câu hỏi hiện tại đang được tải từ máy chủ."}
      </MessageScreen>
    );
  }

  const isProbe = currentQuestion.kind === "probe";
  const lastAnswer = transcriptHistory[transcriptHistory.length - 1];
  const longQuestion = currentQuestion.question.length > 180;

  let voiceStatus = "Bấm micro khi bạn sẵn sàng";
  if (startingRecord) {
    voiceStatus = "Đang mở micro…";
  } else if (submitting) {
    voiceStatus = "AI đang nghe lại câu trả lời của bạn";
  } else if (recordedAudio) {
    voiceStatus = `Đã thu ${shortClock(recordedAudio.durationSeconds)}. Bạn gửi luôn hoặc ghi lại.`;
  }

  return (
    <div className="flex flex-1 flex-col px-4 pb-[max(1.75rem,env(safe-area-inset-bottom))] pt-4 sm:px-8 lg:px-11">
      <header className="space-y-3.5">
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
          <p>
            <span className="font-semibold">{STAGE_LABELS[currentQuestion.stage]}</span>
            <span className="text-night-muted">
              {" "}
              · câu chính {currentQuestion.main_question_index}, tối đa {session.max_main_questions}
            </span>
          </p>
          <div className="flex w-full items-center justify-between gap-5 sm:w-auto">
            {remainingSeconds !== null ? (
              <p
                className={`tabular-nums ${
                  remainingSeconds <= 300 ? "font-semibold text-white" : "text-night-muted"
                }`}
              >
                Còn {shortClock(remainingSeconds)}
              </p>
            ) : elapsedSeconds !== null ? (
              <p className="tabular-nums text-night-muted">
                Đã phỏng vấn {Math.floor(elapsedSeconds / 60)} phút
              </p>
            ) : null}
            <button
              type="button"
              disabled={busy}
              onClick={() => setConfirmFinish(true)}
              className="inline-flex min-h-[44px] items-center rounded-[10px] border border-night-line px-4 text-base font-medium transition-colors duration-150 hover:bg-night-raised focus-ring disabled:opacity-60"
            >
              Kết thúc sớm
            </button>
          </div>
        </div>

        <div
          role="img"
          aria-label={`Đang ở phần ${currentQuestion.stage_index} trên 6`}
          className="grid grid-cols-6 gap-1.5"
        >
          {STAGE_STEPS.map((step) => (
            <span
              key={step}
              className={`h-1 rounded-full ${
                step < currentQuestion.stage_index
                  ? "bg-white"
                  : step === currentQuestion.stage_index
                    ? "bg-primary-line"
                    : "bg-night-raised"
              }`}
            />
          ))}
        </div>

        {confirmFinish ? (
          <div
            role="alertdialog"
            aria-label="Xác nhận kết thúc sớm"
            className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 rounded-xl bg-night-raised px-5 py-4"
          >
            <span>Kết thúc bây giờ? AI chỉ chấm những câu bạn đã trả lời.</span>
            <div className="flex flex-wrap gap-2.5">
              <button
                type="button"
                autoFocus
                disabled={finishing}
                onClick={() => setConfirmFinish(false)}
                className={buttonClass("light")}
              >
                Phỏng vấn tiếp
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={handleConfirmFinish}
                className={buttonClass("outline-night")}
              >
                {finishing ? "Đang kết thúc…" : "Kết thúc"}
              </button>
            </div>
          </div>
        ) : null}

        {isTimeUp ? (
          overdueSyncFatalError ? (
            <ErrorText night>{overdueSyncFatalError}</ErrorText>
          ) : (
            <div role="status" className="space-y-3 rounded-xl bg-night-raised px-5 py-4">
              <p>
                Đã hết giờ. Bạn còn {Math.round(ANSWER_GRACE_SECONDS / 60)} phút để trả lời nốt câu
                này, sau đó hệ thống tự chuyển sang chấm điểm.
              </p>
              {overdueSyncTimedOut ? (
                <div className="flex flex-wrap items-center justify-between gap-3 border-t border-night-line pt-3">
                  <p className="min-w-0 flex-1 basis-72 text-night-muted">
                    {overdueRetryError ??
                      "Chưa tự chuyển sang chấm điểm được. Bạn bấm “Thử tải lại” hoặc “Kết thúc sớm”."}
                  </p>
                  <button
                    type="button"
                    disabled={retryingOverdueSync || busy}
                    onClick={() => void handleRetryOverdueSync()}
                    className={buttonClass("outline-night")}
                  >
                    {retryingOverdueSync ? "Đang tải lại…" : "Thử tải lại"}
                  </button>
                </div>
              ) : null}
            </div>
          )
        ) : null}
      </header>

      <section
        aria-label="Câu hỏi hiện tại"
        className="flex flex-1 flex-col items-center justify-center gap-6 py-9 text-center"
      >
        {isProbe && lastAnswer ? (
          <p className="line-clamp-3 max-w-[62ch] break-words text-night-muted">
            Bạn vừa nói: “{lastAnswer.transcript}”
          </p>
        ) : null}
        <h1
          ref={questionRef}
          tabIndex={-1}
          lang={currentQuestion.language}
          className={`max-w-[25em] whitespace-pre-wrap text-balance break-words font-semibold leading-snug tracking-[-0.015em] outline-none ${
            longQuestion
              ? "text-xl sm:text-2xl lg:text-[1.75rem]"
              : "text-2xl sm:text-[2rem] lg:text-[2.5rem]"
          }`}
        >
          {currentQuestion.question}
        </h1>
        {isProbe ? (
          <p className="text-night-muted">
            Câu hỏi thêm cho câu chính {currentQuestion.main_question_index}
          </p>
        ) : null}
      </section>

      <section aria-label="Trả lời" className="flex flex-col items-center gap-4">
        {mode === "text" ? (
          <form onSubmit={handleSubmitText} className="w-full max-w-[820px] space-y-3.5">
            <label htmlFor="text-answer-input" className="block font-semibold">
              Câu trả lời của bạn
            </label>
            <textarea
              id="text-answer-input"
              name="text_answer"
              autoComplete="off"
              rows={5}
              value={textAnswer}
              onChange={(e) => setTextAnswer(e.target.value)}
              disabled={busy}
              className="block w-full resize-y rounded-xl border border-night-line bg-night-raised px-4 py-3.5 text-white focus-ring disabled:opacity-60"
            />
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="text-base tabular-nums text-night-muted">
                {textAnswer.trim().length.toLocaleString("vi-VN")} trên{" "}
                {ANSWER_MAX_CHARS.toLocaleString("vi-VN")} ký tự
              </p>
              <button type="submit" disabled={busy} className={buttonClass("light")}>
                {submitting ? "Đang gửi…" : "Gửi câu trả lời"}
              </button>
            </div>
          </form>
        ) : needsGroqKeyForVoice ? (
          <SttKeyForm onSave={setSttApiKey} />
        ) : (
          <>
            <Waveform
              bars={56}
              live={isRecording || submitting}
              flat={!isRecording && !submitting && !recordedAudio}
              level={isRecording ? voiceLevel : undefined}
              barClass={
                isRecording ? "bg-mic" : recordedAudio || submitting ? "bg-primary-line" : "bg-night-line"
              }
              className="h-20 w-full max-w-[900px] sm:h-[6.5rem]"
            />
            {isRecording ? (
              <p className="font-medium tabular-nums">
                Đang nghe, {shortClock(recordingSeconds)} trên {shortClock(STT_MAX_DURATION_SECONDS)}
              </p>
            ) : (
              <p role="status" className="font-medium tabular-nums">
                {voiceStatus}
              </p>
            )}

            <div className="flex min-h-[96px] items-center justify-center gap-3 sm:gap-6">
              {isRecording || (recordedAudio && !startingRecord) ? (
                <>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleRestartRecording()}
                    className={buttonClass("outline-night")}
                  >
                    Ghi lại
                  </button>
                  <button
                    ref={sendButtonRef}
                    type="button"
                    disabled={busy}
                    onClick={() => void handleSendVoice()}
                    className={`inline-flex min-h-[64px] items-center justify-center rounded-[10px] px-7 font-bold text-ink transition-colors duration-150 focus-ring disabled:opacity-60 ${
                      isRecording ? "bg-mic hover:bg-mic/90" : "bg-white hover:bg-surface-subtle"
                    }`}
                  >
                    {submitting ? "Đang gửi…" : "Gửi câu trả lời"}
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleStartRecording()}
                  aria-label="Bắt đầu trả lời bằng giọng nói"
                  className="grid h-24 w-24 place-items-center rounded-full bg-white text-ink transition-colors duration-150 hover:bg-surface-subtle focus-ring disabled:opacity-60"
                >
                  <Mic className="h-9 w-9" strokeWidth={1.9} aria-hidden="true" />
                </button>
              )}
            </div>
          </>
        )}

        {error ? <ErrorText night>{error}</ErrorText> : null}

        <div className="flex flex-wrap items-center justify-center gap-x-6">
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleToggleMode()}
            className={QUIET_BUTTON}
          >
            {mode === "voice" ? "Gõ câu trả lời" : "Trả lời bằng giọng nói"}
          </button>
          {transcriptHistory.length > 0 ? (
            <button
              type="button"
              aria-expanded={historyExpanded}
              aria-controls="answer-history"
              onClick={() => setHistoryExpanded((prev) => !prev)}
              className={QUIET_BUTTON}
            >
              {historyExpanded ? "Ẩn câu đã trả lời" : `Xem lại ${transcriptHistory.length} câu đã trả lời`}
            </button>
          ) : null}
        </div>

        {historyExpanded && transcriptHistory.length > 0 ? (
          <AnswerHistory id="answer-history" entries={transcriptHistory} />
        ) : null}
      </section>
    </div>
  );
}
