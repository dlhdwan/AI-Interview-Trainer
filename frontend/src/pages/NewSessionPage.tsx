import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { createSession, getPublicConfig } from "../api/client";
import { ApiError, errorMessageVi } from "../api/errors";
import type { Language } from "../api/types";
import { ApiKeyField } from "../components/new-session/ApiKeyField";
import { CvDropZone } from "../components/new-session/CvDropZone";
import { LanguageChoice } from "../components/new-session/LanguageChoice";
import { ErrorText } from "../components/ui/ErrorText";
import { buttonClass } from "../components/ui/buttonClass";
import { JD_MAX_CHARS, JD_MIN_CHARS } from "../config/limits";
import { serviceNoticeVi } from "../config/serviceHours";
import { SAMPLE_JDS } from "../data/sampleJds";
import { useByokStore } from "../store/byokStore";
import { useSessionStore } from "../store/sessionStore";
import {
  hasFormErrors,
  validateCvFile,
  validateSessionForm,
  type SessionFormErrors,
} from "../validation/sessionForm";

type Step = 1 | 2 | 3;

/** Mỗi ô nằm ở bước nào, theo thứ tự đưa người dùng về sửa lỗi. */
const FIELD_STEPS: ReadonlyArray<[keyof SessionFormErrors, Step]> = [
  ["jd", 1],
  ["cv", 2],
  ["llmApiKey", 3],
  ["sttApiKey", 3],
  ["consent", 3],
];

const STEP_BARS = ["h-3", "h-7", "h-[18px]"] as const;

export function NewSessionPage() {
  const navigate = useNavigate();
  const resetSession = useSessionStore((state) => state.resetSession);
  const llmApiKey = useByokStore((state) => state.llmApiKey);
  const sttApiKey = useByokStore((state) => state.sttApiKey);
  const appConfig = useByokStore((state) => state.appConfig);
  const setLlmApiKey = useByokStore((state) => state.setLlmApiKey);
  const setSttApiKey = useByokStore((state) => state.setSttApiKey);
  const setAppConfig = useByokStore((state) => state.setAppConfig);
  const clearKeys = useByokStore((state) => state.clearKeys);

  const [step, setStep] = useState<Step>(1);
  const [jd, setJd] = useState("");
  const [cvFile, setCvFile] = useState<File | null>(null);
  const [technicalLanguage, setTechnicalLanguage] = useState<Language>("vi");
  const [hrLanguage, setHrLanguage] = useState<Language>("en");
  const [consent, setConsent] = useState(false);
  const [selectedSampleId, setSelectedSampleId] = useState("");

  const [errors, setErrors] = useState<SessionFormErrors>({});
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  /** Ô cần focus sau khi bước mới đã hiện ra; `tick` đổi để lần sau vẫn chạy lại. */
  const [focusRequest, setFocusRequest] = useState<{
    field: keyof SessionFormErrors | "heading";
    tick: number;
  } | null>(null);

  const headingRef = useRef<HTMLHeadingElement | null>(null);
  const jdRef = useRef<HTMLTextAreaElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const llmKeyRef = useRef<HTMLInputElement>(null);
  const sttKeyRef = useRef<HTMLInputElement>(null);
  const consentRef = useRef<HTMLInputElement | null>(null);
  const submittingRef = useRef(false);

  const byokRequired = Boolean(appConfig?.byok_enabled);

  const steps: ReadonlyArray<{ id: Step; name: string; note: string }> = [
    { id: 1, name: "Mô tả công việc", note: "Vị trí bạn muốn luyện" },
    { id: 2, name: "CV của bạn", note: "Có phần dự án" },
    { id: 3, name: byokRequired ? "Ngôn ngữ và khóa AI" : "Ngôn ngữ", note: "Bước cuối" },
  ];

  useEffect(() => {
    let active = true;
    void getPublicConfig()
      .then((cfg) => {
        if (active) {
          setAppConfig(cfg);
        }
      })
      .catch(() => {
        // Bỏ qua nếu môi trường test không mock `/config`; giữ mặc định không bắt buộc BYOK.
      });
    return () => {
      active = false;
    };
  }, [setAppConfig]);

  useEffect(() => {
    if (!focusRequest) {
      return;
    }
    const targets = {
      heading: headingRef,
      jd: jdRef,
      cv: fileInputRef,
      llmApiKey: llmKeyRef,
      sttApiKey: sttKeyRef,
      consent: consentRef,
    };
    targets[focusRequest.field].current?.focus();
  }, [focusRequest]);

  function requestFocus(field: keyof SessionFormErrors | "heading") {
    setFocusRequest((prev) => ({ field, tick: (prev?.tick ?? 0) + 1 }));
  }

  function goToStep(next: Step) {
    setStep(next);
    setSubmitError(null);
    requestFocus("heading");
  }

  function clearError(field: keyof SessionFormErrors) {
    setErrors((prev) => (prev[field] ? { ...prev, [field]: undefined } : prev));
  }

  function applySample(sampleId: string) {
    const sample = SAMPLE_JDS.find((item) => item.id === sampleId);
    if (sample) {
      setSelectedSampleId(sampleId);
      setJd(sample.content);
      clearError("jd");
    }
  }

  function handleSelectCv(file: File) {
    const cvError = validateCvFile(file);
    setCvFile(cvError ? null : file);
    setErrors((prev) => ({ ...prev, cv: cvError }));
  }

  function handleClearCv() {
    setCvFile(null);
    clearError("cv");
    requestFocus("cv");
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submittingRef.current) {
      return;
    }
    setSubmitError(null);

    if (step === 3) {
      // Server cũng từ chối, nhưng chặn ở đây để người dùng khỏi tải CV lên vô ích.
      const closedNotice = serviceNoticeVi(appConfig?.service_hours, new Date());
      if (closedNotice !== null) {
        setSubmitError(closedNotice);
        return;
      }
    }

    const allErrors = validateSessionForm({
      jd,
      cv: cvFile,
      technicalLanguage,
      hrLanguage,
      consent,
      // BYOK tắt thì server bỏ qua khóa: không kiểm, không gửi.
      llmApiKey: byokRequired ? llmApiKey : "",
      sttApiKey: byokRequired ? sttApiKey : "",
      requireLlmApiKey: byokRequired,
    });
    // Chỉ báo lỗi của các bước đã đi qua, không báo trước lỗi ở bước chưa mở.
    const reached = FIELD_STEPS.filter(([, fieldStep]) => fieldStep <= step);
    const validationErrors: SessionFormErrors = Object.fromEntries(
      reached.map(([field]) => [field, allErrors[field]]),
    );
    const firstError = reached.find(([field]) => validationErrors[field]);

    if (firstError && hasFormErrors(validationErrors)) {
      setErrors(validationErrors);
      setStep(firstError[1]);
      requestFocus(firstError[0]);
      return;
    }
    setErrors({});

    if (step < 3) {
      goToStep(step === 1 ? 2 : 3);
      return;
    }
    if (!cvFile) {
      return;
    }

    submittingRef.current = true;
    setSubmitting(true);
    try {
      const response = await createSession({
        jd: jd.trim(),
        cv: cvFile,
        technicalLanguage,
        hrLanguage,
        consent,
        ...(byokRequired && llmApiKey.trim() ? { llmApiKey: llmApiKey.trim() } : {}),
        ...(byokRequired && sttApiKey.trim() ? { sttApiKey: sttApiKey.trim() } : {}),
      });
      resetSession();
      navigate(`/s/${response.session_id}`);
    } catch (err) {
      const message = errorMessageVi(err);
      if (err instanceof ApiError && err.code.startsWith("cv_")) {
        // CV không đọc được hoặc thiếu dự án: đưa về đúng bước để đổi tệp.
        setErrors({ cv: message });
        setStep(2);
        requestFocus("cv");
      } else {
        setSubmitError(message);
      }
    } finally {
      submittingRef.current = false;
      setSubmitting(false);
    }
  }

  return (
    <div className="flex flex-1 flex-col lg:grid lg:grid-cols-[minmax(0,1fr)_minmax(0,1.9fr)]">
      <aside className="flex flex-col gap-5 bg-night px-5 py-7 text-white lg:gap-8 lg:py-[3.25rem] lg:pl-[max(1.25rem,calc((100vw-1240px)/2))] lg:pr-10">
        <h1 className="text-balance text-[1.75rem] font-bold leading-tight tracking-[-0.025em] lg:text-[2.5rem]">
          Chuẩn bị buổi phỏng vấn
        </h1>
        <ol className="grid grid-cols-3 gap-1.5 lg:grid-cols-1">
          {steps.map(({ id, name, note }) => (
            <li key={id}>
              <button
                type="button"
                disabled={submitting}
                aria-current={step === id ? "step" : undefined}
                onClick={() => goToStep(id)}
                className={`flex h-full w-full flex-col items-start gap-2 rounded-xl p-3 text-left transition-colors duration-150 focus-ring lg:min-h-[64px] lg:flex-row lg:items-center lg:gap-4 lg:px-4 lg:py-2.5 ${
                  step === id ? "bg-night-raised" : "hover:bg-night-raised/60"
                }`}
              >
                <span aria-hidden="true" className="flex h-[30px] shrink-0 items-center gap-[3px]">
                  {STEP_BARS.map((height) => (
                    <span
                      key={height}
                      className={`w-1 rounded-full ${height} ${step >= id ? "bg-white" : "bg-night-line"}`}
                    />
                  ))}
                </span>
                <span>
                  <span className="block text-base font-semibold leading-snug lg:text-[1.0625rem]">
                    {name}
                  </span>
                  <span className="hidden text-base text-night-muted lg:block">{note}</span>
                </span>
              </button>
            </li>
          ))}
        </ol>
        <p className="hidden max-w-[40ch] text-base text-night-muted lg:mt-auto lg:block">
          Họ tên, email, số điện thoại và tên trường được ẩn trước khi AI đọc. CV không được lưu lại.
        </p>
      </aside>

      <form
        noValidate
        onSubmit={handleSubmit}
        className="flex min-w-0 flex-1 flex-col gap-6 px-5 pb-10 pt-8 lg:pb-11 lg:pl-[4.5rem] lg:pr-[max(1.25rem,calc((100vw-1240px)/2))] lg:pt-[3.25rem]"
      >
        {step === 1 ? (
          <>
            <h2 ref={headingRef} tabIndex={-1} className="title-section outline-none">
              Bạn muốn luyện cho vị trí nào?
            </h2>
            <div className="space-y-3">
              <p className="text-ink-muted">Dán mô tả công việc, hoặc chọn một mẫu có sẵn.</p>
              <div role="group" aria-label="Mẫu mô tả công việc" className="flex flex-wrap gap-2.5">
                {SAMPLE_JDS.map(({ id, title }) => {
                  const selected = selectedSampleId === id;
                  return (
                    <button
                      key={id}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => applySample(id)}
                      className={`inline-flex min-h-[44px] items-center rounded-full border px-4 text-base font-medium transition-colors duration-150 focus-ring ${
                        selected
                          ? "border-primary bg-primary text-white"
                          : "border-border-strong bg-surface hover:bg-surface-subtle"
                      }`}
                    >
                      {title}
                    </button>
                  );
                })}
              </div>
            </div>
            <div className="space-y-2">
              <label htmlFor="jd-input" className="block font-semibold">
                Mô tả công việc (JD)
              </label>
              <textarea
                ref={jdRef}
                id="jd-input"
                name="jd"
                autoComplete="off"
                rows={10}
                value={jd}
                aria-invalid={Boolean(errors.jd)}
                aria-describedby={errors.jd ? "jd-hint jd-error" : "jd-hint"}
                onChange={(event) => {
                  setJd(event.target.value);
                  setSelectedSampleId("");
                  clearError("jd");
                }}
                className={`block w-full resize-y rounded-xl border bg-surface px-4 py-3.5 focus-ring ${
                  errors.jd ? "border-danger" : "border-border-strong"
                }`}
              />
              <p id="jd-hint" className="text-base tabular-nums text-ink-muted">
                {jd.trim().length.toLocaleString("vi-VN")} trên{" "}
                {JD_MAX_CHARS.toLocaleString("vi-VN")} ký tự, cần ít nhất {JD_MIN_CHARS}
              </p>
              {errors.jd ? <ErrorText id="jd-error">{errors.jd}</ErrorText> : null}
            </div>
          </>
        ) : null}

        {step === 2 ? (
          <>
            <h2 ref={headingRef} tabIndex={-1} className="title-section outline-none">
              Gửi CV có phần dự án
            </h2>
            <p className="max-w-[60ch] text-ink-muted">
              AI hỏi dựa trên dự án và kỹ năng trong CV, nên bạn không cần nhập lại.
            </p>
            <CvDropZone
              file={cvFile}
              error={errors.cv}
              inputRef={fileInputRef}
              onSelect={handleSelectCv}
              onClear={handleClearCv}
            />
          </>
        ) : null}

        {step === 3 ? (
          <>
            <h2 ref={headingRef} tabIndex={-1} className="title-section outline-none">
              {byokRequired ? "Chọn ngôn ngữ và nhập khóa AI" : "Chọn ngôn ngữ phỏng vấn"}
            </h2>
            <div className="grid gap-4 sm:grid-cols-2">
              <LanguageChoice
                legend="Giới thiệu và tình huống"
                hint="Phần 1 và 6"
                name="hr_language"
                value={hrLanguage}
                onChange={setHrLanguage}
              />
              <LanguageChoice
                legend="Phần kỹ thuật"
                hint="Phần 2 đến 5"
                name="technical_language"
                value={technicalLanguage}
                onChange={setTechnicalLanguage}
              />
            </div>

            {/* Khóa API cá nhân chỉ hiện khi server bật BYOK. */}
            {byokRequired ? (
              <div className="space-y-4">
                <div className="grid gap-6 xl:grid-cols-2">
                  <ApiKeyField
                    id="llm-api-key-input"
                    name="llm_api_key"
                    provider="Gemini"
                    requirement="bắt buộc"
                    hint="Để AI đặt câu hỏi và chấm điểm."
                    placeholder="AIza…"
                    getKeyUrl="https://aistudio.google.com/apikey"
                    value={llmApiKey}
                    error={errors.llmApiKey}
                    inputRef={llmKeyRef}
                    onChange={(value) => {
                      setLlmApiKey(value);
                      clearError("llmApiKey");
                    }}
                  />
                  <ApiKeyField
                    id="stt-api-key-input"
                    name="stt_api_key"
                    provider="Groq"
                    requirement="nên có"
                    hint="Để trả lời bằng giọng nói. Không có thì bạn gõ chữ."
                    placeholder="gsk_…"
                    getKeyUrl="https://console.groq.com/keys"
                    value={sttApiKey}
                    error={errors.sttApiKey}
                    inputRef={sttKeyRef}
                    onChange={(value) => {
                      setSttApiKey(value);
                      clearError("sttApiKey");
                    }}
                  />
                </div>
                <p className="text-base text-ink-muted">
                  Khóa chỉ nằm trong tab này và mất khi đóng tab. Bản mã hóa trên máy chủ được xóa
                  khi buổi phỏng vấn kết thúc.
                  {llmApiKey.trim() || sttApiKey.trim() ? (
                    <>
                      {" "}
                      <button
                        type="button"
                        onClick={() => {
                          clearKeys();
                          clearError("llmApiKey");
                          clearError("sttApiKey");
                        }}
                        className="rounded py-2 font-semibold text-ink underline underline-offset-4 focus-ring"
                      >
                        Xóa khóa đã nhập
                      </button>
                    </>
                  ) : null}
                </p>
              </div>
            ) : null}

            <div className="space-y-3">
              <label className="flex min-h-[44px] cursor-pointer items-start gap-3.5">
                <input
                  ref={consentRef}
                  type="checkbox"
                  name="consent"
                  checked={consent}
                  aria-invalid={Boolean(errors.consent)}
                  aria-describedby={errors.consent ? "consent-error" : undefined}
                  onChange={(event) => {
                    setConsent(event.target.checked);
                    clearError("consent");
                  }}
                  className="mt-0.5 h-[22px] w-[22px] shrink-0 accent-primary focus-ring"
                />
                <span>
                  Tôi đồng ý cho hệ thống ghi âm và xử lý câu trả lời theo{" "}
                  <Link
                    to="/privacy"
                    target="_blank"
                    className="rounded font-medium text-primary underline underline-offset-4 hover:text-primary-hover focus-ring"
                  >
                    chính sách quyền riêng tư
                  </Link>
                  .
                </span>
              </label>
              {errors.consent ? <ErrorText id="consent-error">{errors.consent}</ErrorText> : null}
            </div>
          </>
        ) : null}

        {submitError ? <ErrorText>{submitError}</ErrorText> : null}

        <div className="mt-auto flex flex-wrap items-center justify-between gap-3 pt-3">
          {step > 1 ? (
            <button
              type="button"
              disabled={submitting}
              onClick={() => goToStep(step === 3 ? 2 : 1)}
              className="inline-flex min-h-[52px] items-center rounded-[10px] px-4 font-semibold hover:bg-surface-subtle focus-ring disabled:opacity-60"
            >
              Quay lại
            </button>
          ) : null}
          <button type="submit" disabled={submitting} className={buttonClass("primary", "ml-auto")}>
            {step < 3 ? "Tiếp tục" : submitting ? "Đang gửi CV…" : "Tạo buổi phỏng vấn"}
          </button>
        </div>
      </form>
    </div>
  );
}
