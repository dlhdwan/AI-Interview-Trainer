import {
  AlertCircle,
  ExternalLink,
  Eye,
  EyeOff,
  FileText,
  KeyRound,
  Loader2,
  ShieldCheck,
  Upload,
  X,
} from "lucide-react";
import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { createSession, getPublicConfig } from "../api/client";
import { errorMessageVi } from "../api/errors";
import type { Language } from "../api/types";
import { CV_MAX_BYTES, JD_MAX_CHARS, JD_MIN_CHARS } from "../config/limits";
import { serviceNoticeVi } from "../config/serviceHours";
import { SAMPLE_JDS } from "../data/sampleJds";
import { useByokStore } from "../store/byokStore";
import { useSessionStore } from "../store/sessionStore";
import {
  CV_ACCEPTED_EXTENSIONS,
  hasFormErrors,
  validateCvFile,
  validateSessionForm,
  type SessionFormErrors,
} from "../validation/sessionForm";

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

  const [jd, setJd] = useState("");
  const [cvFile, setCvFile] = useState<File | null>(null);
  const [technicalLanguage, setTechnicalLanguage] = useState<Language>("vi");
  const [hrLanguage, setHrLanguage] = useState<Language>("en");
  const [consent, setConsent] = useState(false);
  const [selectedSampleId, setSelectedSampleId] = useState("");
  const [showLlmKey, setShowLlmKey] = useState(false);
  const [showSttKey, setShowSttKey] = useState(false);

  const [errors, setErrors] = useState<SessionFormErrors>({});
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const jdRef = useRef<HTMLTextAreaElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const llmKeyRef = useRef<HTMLInputElement | null>(null);
  const sttKeyRef = useRef<HTMLInputElement | null>(null);
  const consentRef = useRef<HTMLInputElement | null>(null);
  const submittingRef = useRef(false);

  const byokRequired = Boolean(appConfig?.byok_enabled);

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

  function applySample(sampleId: string) {
    setSelectedSampleId(sampleId);
    const sample = SAMPLE_JDS.find((item) => item.id === sampleId);
    if (sample) {
      setJd(sample.content);
      setErrors((prev) => ({ ...prev, jd: undefined }));
    }
  }

  function handleSelectSample(event: ChangeEvent<HTMLSelectElement>) {
    applySample(event.target.value);
  }

  function handleCvChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0] ?? null;
    if (!file) {
      setCvFile(null);
      setErrors((prev) => ({ ...prev, cv: undefined }));
      return;
    }
    const cvError = validateCvFile(file);
    if (cvError) {
      setCvFile(null);
      setErrors((prev) => ({ ...prev, cv: cvError }));
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
      return;
    }
    setCvFile(file);
    setErrors((prev) => ({ ...prev, cv: undefined }));
  }

  function handleClearCv() {
    setCvFile(null);
    setErrors((prev) => ({ ...prev, cv: undefined }));
    if (fileInputRef.current) {
      fileInputRef.current.value = "";
    }
  }

  function focusFirstError(validationErrors: SessionFormErrors) {
    if (validationErrors.jd) {
      jdRef.current?.focus();
    } else if (validationErrors.cv) {
      fileInputRef.current?.focus();
    } else if (validationErrors.llmApiKey) {
      llmKeyRef.current?.focus();
    } else if (validationErrors.sttApiKey) {
      sttKeyRef.current?.focus();
    } else if (validationErrors.consent) {
      consentRef.current?.focus();
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submittingRef.current) {
      return;
    }
    setSubmitError(null);

    // Server cũng từ chối, nhưng chặn ở đây để người dùng khỏi tải CV lên vô ích.
    const closedNotice = serviceNoticeVi(appConfig?.service_hours, new Date());
    if (closedNotice !== null) {
      setSubmitError(closedNotice);
      return;
    }

    const validationErrors = validateSessionForm({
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

    if (hasFormErrors(validationErrors)) {
      setErrors(validationErrors);
      focusFirstError(validationErrors);
      return;
    }

    if (!cvFile) {
      return;
    }

    setErrors({});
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
      setSubmitError(errorMessageVi(err));
    } finally {
      submittingRef.current = false;
      setSubmitting(false);
    }
  }

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <header className="space-y-1.5">
        <h1 className="font-heading text-2xl font-semibold text-ink text-balance sm:text-3xl">
          Thiết lập buổi phỏng vấn
        </h1>
        <p className="text-sm leading-relaxed text-ink-muted sm:text-base">
          Điền mô tả công việc và tải CV để AI dựng bộ câu hỏi sát với vị trí bạn muốn luyện.
          Dự án và kỹ năng sẽ được lấy từ CV.
        </p>
      </header>

      <div className="flex items-start gap-3 rounded-xl border border-primary-border bg-primary-soft p-4 text-sm text-ink">
        <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0 text-primary" aria-hidden="true" />
        <p className="leading-relaxed">
          Hệ thống tự động ẩn họ tên, email, số điện thoại, địa chỉ và tên trường trước khi xử lý;
          không lưu tệp CV hay âm thanh, dữ liệu tự xóa trong vòng 24 giờ. Bạn không cần nhập thông tin cá
          nhân nhạy cảm vào biểu mẫu.
        </p>
      </div>

      <form
        noValidate
        onSubmit={handleSubmit}
        className="divide-y divide-border rounded-2xl border border-border bg-surface"
      >
        {/* Mô tả công việc (JD) */}
        <div className="space-y-3 p-5 sm:p-6">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <label htmlFor="jd-input" className="text-base font-semibold text-ink">
              Mô tả công việc (JD) <span className="text-danger">*</span>
            </label>
            <span className="text-xs text-ink-muted">Bắt buộc • tối thiểu {JD_MIN_CHARS} ký tự</span>
          </div>

          <div className="space-y-2 rounded-xl border border-border bg-canvas/80 p-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-semibold text-ink">
                Chưa có sẵn JD? Chọn nhanh một mẫu vị trí AI/ML:
              </span>
              <div className="flex items-center gap-2">
                <label htmlFor="sample-jd-select" className="text-xs font-medium text-ink-muted">
                  Chọn JD mẫu
                </label>
                <select
                  id="sample-jd-select"
                  name="sample_jd"
                  value={selectedSampleId}
                  onChange={handleSelectSample}
                  className="min-h-[44px] rounded-lg border border-border-strong bg-surface px-3 py-1.5 text-xs font-medium text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-1"
                >
                  <option value="">-- Tự nhập hoặc chọn mẫu --</option>
                  {SAMPLE_JDS.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.title} ({item.roleTag})
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="flex flex-wrap gap-2" role="group" aria-label="Các mẫu JD gợi ý">
              {SAMPLE_JDS.map((item) => {
                const selected = selectedSampleId === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    aria-pressed={selected}
                    onClick={() => applySample(item.id)}
                    className={
                      selected
                        ? "inline-flex min-h-[44px] items-center rounded-lg border border-primary bg-primary-soft px-3 py-1.5 text-xs font-semibold text-primary transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-1"
                        : "inline-flex min-h-[44px] items-center rounded-lg border border-border-strong bg-surface px-3 py-1.5 text-xs font-medium text-ink transition-colors duration-150 hover:bg-surface-subtle focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-1"
                    }
                  >
                    {item.title}
                  </button>
                );
              })}
            </div>
          </div>

          <textarea
            ref={jdRef}
            id="jd-input"
            name="jd"
            autoComplete="off"
            rows={7}
            value={jd}
            aria-invalid={Boolean(errors.jd)}
            aria-describedby={errors.jd ? "jd-hint jd-error" : "jd-hint"}
            onChange={(e) => {
              setJd(e.target.value);
              if (errors.jd) {
                setErrors((prev) => ({ ...prev, jd: undefined }));
              }
            }}
            placeholder="Dán mô tả công việc vị trí AI/ML mà bạn muốn luyện tập (tối thiểu 50 ký tự)…"
            className={`w-full rounded-xl border bg-surface px-3.5 py-2.5 text-sm leading-relaxed text-ink placeholder:text-ink-muted/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-1 ${
              errors.jd
                ? "border-danger focus-visible:ring-danger"
                : "border-border-strong focus-visible:ring-primary"
            }`}
          />

          <div
            id="jd-hint"
            className="flex flex-wrap items-center justify-between gap-2 text-xs text-ink-muted"
          >
            <span>
              Tối thiểu {JD_MIN_CHARS} ký tự, tối đa {JD_MAX_CHARS.toLocaleString("vi-VN")} ký tự
            </span>
            <span className="tabular-nums">
              {jd.trim().length.toLocaleString("vi-VN")} / {JD_MAX_CHARS.toLocaleString("vi-VN")}
            </span>
          </div>

          {errors.jd ? (
            <p
              id="jd-error"
              role="alert"
              className="flex items-start gap-1.5 text-xs font-medium text-danger"
            >
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>{errors.jd}</span>
            </p>
          ) : null}
        </div>

        {/* CV (bắt buộc): dự án và kỹ năng được trích từ CV */}
        <div className="space-y-3 p-5 sm:p-6">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <label htmlFor="cv-input" className="text-base font-semibold text-ink">
              CV của bạn <span className="text-danger">*</span>
            </label>
            <span className="text-xs text-ink-muted">Bắt buộc • PDF, DOCX hoặc TEX</span>
          </div>

          <div className="space-y-2">
            <div className="rounded-xl border border-dashed border-border-strong bg-canvas/70 p-4 focus-within:ring-2 focus-within:ring-primary focus-within:ring-offset-1">
              <div className="flex flex-wrap items-center gap-3">
                <Upload className="h-4 w-4 shrink-0 text-ink-muted" aria-hidden="true" />
                <input
                  ref={fileInputRef}
                  id="cv-input"
                  name="cv"
                  type="file"
                  accept={CV_ACCEPTED_EXTENSIONS.join(",")}
                  aria-invalid={Boolean(errors.cv)}
                  aria-describedby={errors.cv ? "cv-hint cv-error" : "cv-hint"}
                  onChange={handleCvChange}
                  className="block w-full max-w-sm text-sm text-ink-muted file:mr-3 file:min-h-[40px] file:cursor-pointer file:rounded-lg file:border file:border-border-strong file:bg-surface file:px-3.5 file:py-1.5 file:text-xs file:font-semibold file:text-ink hover:file:bg-surface-subtle focus-visible:outline-none"
                />
                {cvFile ? (
                  <button
                    type="button"
                    onClick={handleClearCv}
                    className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg border border-border-strong bg-surface px-3 py-1.5 text-xs font-semibold text-ink transition-colors duration-150 hover:bg-surface-subtle focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-1"
                  >
                    <X className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Bỏ chọn CV</span>
                  </button>
                ) : null}
              </div>

              {cvFile ? (
                <p className="mt-3 inline-flex items-center gap-2 rounded-lg border border-primary-border bg-primary-soft px-3 py-1.5 text-xs font-medium text-ink">
                  <FileText className="h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
                  <span>
                    Đã chọn: {cvFile.name} ({Math.max(1, Math.round(cvFile.size / 1024))} KB)
                  </span>
                </p>
              ) : null}
            </div>

            <p id="cv-hint" className="text-xs leading-relaxed text-ink-muted">
              PDF có lớp chữ, Word .docx hoặc LaTeX .tex, tối đa{" "}
              {Math.round(CV_MAX_BYTES / (1024 * 1024))} MB. CV cần có mục dự án (Projects). Hệ thống
              chỉ trích dự án &amp; kỹ năng trong RAM rồi hủy tệp; LaTeX chỉ đọc một tệp, không hỗ
              trợ \input.
            </p>
            {errors.cv ? (
              <p
                id="cv-error"
                role="alert"
                className="flex items-start gap-1.5 text-xs font-medium text-danger"
              >
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>{errors.cv}</span>
              </p>
            ) : null}
          </div>
        </div>

        {/* Ngôn ngữ từng phần */}
        <div className="space-y-6 p-5 sm:p-6">
          <LanguageFieldset
            legend="Phần HR (Giới thiệu & Tình huống)"
            hint="Giai đoạn 1 và 6. Mặc định Tiếng Anh."
            name="hr_language"
            value={hrLanguage}
            onChange={setHrLanguage}
          />
          <LanguageFieldset
            legend="Phần kỹ thuật (Đào sâu dự án, Skills, Technical, JD)"
            hint="Giai đoạn 2 đến 5. Mặc định Tiếng Việt."
            name="technical_language"
            value={technicalLanguage}
            onChange={setTechnicalLanguage}
          />
        </div>

        {/* Khóa API cá nhân (BYOK): chỉ hiện khi server bật BYOK; Gemini bắt buộc, Groq cho giọng nói */}
        {byokRequired ? (
          <div className="space-y-4 p-5 sm:p-6">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <KeyRound className="h-4 w-4 text-primary" aria-hidden="true" />
                <h2 className="text-base font-semibold text-ink">
                  Khóa API của bạn <span className="text-danger">*</span>
                </h2>
              </div>
              {llmApiKey.trim() || sttApiKey.trim() ? (
                <button
                  type="button"
                  onClick={() => {
                    clearKeys();
                    setErrors((prev) => ({ ...prev, llmApiKey: undefined, sttApiKey: undefined }));
                  }}
                  className="inline-flex min-h-[36px] items-center gap-1 rounded-lg border border-border-strong bg-surface px-2.5 py-1 text-xs font-medium text-ink-muted hover:bg-surface-subtle hover:text-ink"
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Xóa khóa đã nhập</span>
                </button>
              ) : null}
            </div>

            <p className="text-xs leading-relaxed text-ink-muted">
              Khuyên dùng đủ cả 2 khóa (<strong>Gemini</strong> + <strong>Groq</strong>) để phỏng vấn
              bằng giọng nói mượt nhất và tối ưu hạn mức miễn phí. Khóa chỉ giữ trong tab hiện tại
              (tự xóa khi đóng tab) và bản mã hóa cho chấm điểm được xóa ngay khi kết thúc phiên.
            </p>

            <div className="grid gap-4 sm:grid-cols-2">
              {/* Gemini API Key */}
              <div className="space-y-1.5">
                <div className="flex items-baseline justify-between gap-2">
                  <label htmlFor="llm-api-key-input" className="text-sm font-semibold text-ink">
                    Gemini API Key <span className="text-danger">*</span>
                  </label>
                  <a
                    href="https://aistudio.google.com/apikey"
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline"
                  >
                    <span>Lấy khóa miễn phí</span>
                    <ExternalLink className="h-3 w-3" aria-hidden="true" />
                  </a>
                </div>
                <div className="relative">
                  <input
                    ref={llmKeyRef}
                    id="llm-api-key-input"
                    name="llm_api_key"
                    type={showLlmKey ? "text" : "password"}
                    autoComplete="off"
                    spellCheck={false}
                    value={llmApiKey}
                    aria-invalid={Boolean(errors.llmApiKey)}
                    onChange={(e) => {
                      setLlmApiKey(e.target.value);
                      if (errors.llmApiKey) {
                        setErrors((prev) => ({ ...prev, llmApiKey: undefined }));
                      }
                    }}
                    placeholder="AIza... (bắt buộc)"
                    className={`min-h-[44px] w-full rounded-xl border bg-surface py-2 pl-3.5 pr-10 text-sm text-ink placeholder:text-ink-muted/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-1 ${
                      errors.llmApiKey
                        ? "border-danger focus-visible:ring-danger"
                        : "border-border-strong focus-visible:ring-primary"
                    }`}
                  />
                  <button
                    type="button"
                    aria-label={showLlmKey ? "Ẩn Gemini API Key" : "Hiện Gemini API Key"}
                    onClick={() => setShowLlmKey((prev) => !prev)}
                    className="absolute right-2 top-1/2 -translate-y-1/2 rounded-lg p-1.5 text-ink-muted hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                  >
                    {showLlmKey ? (
                      <EyeOff className="h-4 w-4" aria-hidden="true" />
                    ) : (
                      <Eye className="h-4 w-4" aria-hidden="true" />
                    )}
                  </button>
                </div>
                <p className="text-xs text-ink-muted">
                  Dùng cho lập kế hoạch, phỏng vấn và chấm điểm.
                </p>
                {errors.llmApiKey ? (
                  <p
                    role="alert"
                    className="flex items-start gap-1.5 text-xs font-medium text-danger"
                  >
                    <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span>{errors.llmApiKey}</span>
                  </p>
                ) : null}
              </div>

              {/* Groq API Key (tùy chọn, khuyến khích cho giọng nói) */}
              <div className="space-y-1.5">
                <div className="flex flex-wrap items-baseline justify-between gap-1.5">
                  <label htmlFor="stt-api-key-input" className="text-sm font-semibold text-ink">
                    Groq API Key{" "}
                    <span className="ml-1 inline-flex rounded-md bg-sage-soft px-1.5 py-0.5 text-[11px] font-semibold text-sage-ink">
                      Khuyên dùng cho giọng nói
                    </span>
                  </label>
                  <a
                    href="https://console.groq.com/keys"
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline"
                  >
                    <span>Lấy khóa miễn phí</span>
                    <ExternalLink className="h-3 w-3" aria-hidden="true" />
                  </a>
                </div>
                <div className="relative">
                  <input
                    ref={sttKeyRef}
                    id="stt-api-key-input"
                    name="stt_api_key"
                    type={showSttKey ? "text" : "password"}
                    autoComplete="off"
                    spellCheck={false}
                    value={sttApiKey}
                    aria-invalid={Boolean(errors.sttApiKey)}
                    onChange={(e) => {
                      setSttApiKey(e.target.value);
                      if (errors.sttApiKey) {
                        setErrors((prev) => ({ ...prev, sttApiKey: undefined }));
                      }
                    }}
                    placeholder="gsk_... (bỏ trống để gõ văn bản)"
                    className={`min-h-[44px] w-full rounded-xl border bg-surface py-2 pl-3.5 pr-10 text-sm text-ink placeholder:text-ink-muted/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-1 ${
                      errors.sttApiKey
                        ? "border-danger focus-visible:ring-danger"
                        : "border-border-strong focus-visible:ring-primary"
                    }`}
                  />
                  <button
                    type="button"
                    aria-label={showSttKey ? "Ẩn Groq API Key" : "Hiện Groq API Key"}
                    onClick={() => setShowSttKey((prev) => !prev)}
                    className="absolute right-2 top-1/2 -translate-y-1/2 rounded-lg p-1.5 text-ink-muted hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                  >
                    {showSttKey ? (
                      <EyeOff className="h-4 w-4" aria-hidden="true" />
                    ) : (
                      <Eye className="h-4 w-4" aria-hidden="true" />
                    )}
                  </button>
                </div>
                <p className="text-xs text-ink-muted">
                  Bật nhận dạng giọng nói Whisper siêu nhanh. Bỏ trống thì trả lời bằng văn bản.
                </p>
                {errors.sttApiKey ? (
                  <p
                    role="alert"
                    className="flex items-start gap-1.5 text-xs font-medium text-danger"
                  >
                    <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span>{errors.sttApiKey}</span>
                  </p>
                ) : null}
              </div>
            </div>
          </div>
        ) : null}

        {/* Ô đồng ý & nút gửi */}
        <div className="space-y-5 p-5 sm:p-6">
          <div className="space-y-2">
            <label className="flex min-h-[44px] cursor-pointer items-start gap-3 rounded-xl border border-border bg-canvas/60 p-3.5 text-sm text-ink transition-colors duration-150 hover:bg-surface-subtle focus-within:ring-2 focus-within:ring-primary focus-within:ring-offset-1">
              <input
                ref={consentRef}
                type="checkbox"
                name="consent"
                checked={consent}
                aria-invalid={Boolean(errors.consent)}
                onChange={(e) => {
                  setConsent(e.target.checked);
                  if (errors.consent) {
                    setErrors((prev) => ({ ...prev, consent: undefined }));
                  }
                }}
                className="mt-0.5 h-4 w-4 shrink-0 rounded border-border-strong accent-primary"
              />
              <span className="leading-relaxed">
                Tôi đồng ý cho hệ thống ghi âm và xử lý câu trả lời theo{" "}
                <Link
                  to="/privacy"
                  className="font-semibold text-primary underline underline-offset-4 hover:text-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                >
                  chính sách quyền riêng tư
                </Link>
                . <span className="text-danger">*</span>
              </span>
            </label>
            {errors.consent ? (
              <p
                role="alert"
                className="flex items-start gap-1.5 text-xs font-medium text-danger"
              >
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>{errors.consent}</span>
              </p>
            ) : null}
          </div>

          {submitError ? (
            <div
              role="alert"
              className="flex items-start gap-2.5 rounded-xl border border-danger-border bg-danger-soft px-4 py-3 text-sm text-danger"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{submitError}</span>
            </div>
          ) : null}

          <div className="flex justify-end">
            <button
              type="submit"
              disabled={submitting}
              className="inline-flex min-h-[48px] w-full items-center justify-center gap-2 rounded-xl bg-primary px-6 py-3 text-sm font-semibold text-white transition-colors duration-150 hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60 sm:w-auto"
            >
              {submitting ? (
                <>
                  <Loader2 className="h-4 w-4 motion-safe:animate-spin" aria-hidden="true" />
                  <span>Đang tạo buổi phỏng vấn…</span>
                </>
              ) : (
                "Bắt đầu chuẩn bị phỏng vấn"
              )}
            </button>
          </div>
        </div>
      </form>
    </div>
  );
}

interface LanguageFieldsetProps {
  legend: string;
  hint: string;
  name: string;
  value: Language;
  onChange: (language: Language) => void;
}

const LANGUAGE_OPTIONS: ReadonlyArray<{ value: Language; label: string }> = [
  { value: "vi", label: "Tiếng Việt" },
  { value: "en", label: "Tiếng Anh (English)" },
];

/** Nhóm radio chọn ngôn ngữ cho một phần của buổi phỏng vấn (HR hoặc kỹ thuật). */
function LanguageFieldset({ legend, hint, name, value, onChange }: LanguageFieldsetProps) {
  return (
    <fieldset className="space-y-3">
      <legend className="text-base font-semibold text-ink">{legend}</legend>
      <div className="grid gap-3 sm:grid-cols-2">
        {LANGUAGE_OPTIONS.map((option) => (
          <label
            key={option.value}
            className={`flex min-h-[48px] cursor-pointer items-center gap-3 rounded-xl border px-4 py-3 text-sm transition-colors duration-150 focus-within:ring-2 focus-within:ring-primary focus-within:ring-offset-1 ${
              value === option.value
                ? "border-primary bg-primary-soft font-semibold text-ink"
                : "border-border-strong bg-surface text-ink hover:bg-surface-subtle"
            }`}
          >
            <input
              type="radio"
              name={name}
              value={option.value}
              checked={value === option.value}
              onChange={() => onChange(option.value)}
              className="h-4 w-4 accent-primary"
            />
            <span>{option.label}</span>
          </label>
        ))}
      </div>
      <p className="text-xs text-ink-muted">{hint}</p>
    </fieldset>
  );
}
