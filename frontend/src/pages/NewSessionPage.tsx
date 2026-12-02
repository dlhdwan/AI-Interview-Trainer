import { AlertCircle, FileText, Loader2, ShieldCheck, Upload, X } from "lucide-react";
import { useRef, useState, type ChangeEvent, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { createSession } from "../api/client";
import { errorMessageVi } from "../api/errors";
import type { Language } from "../api/types";
import {
  CV_MAX_BYTES,
  CV_MAX_PAGES,
  JD_MAX_CHARS,
  JD_MIN_CHARS,
  PITCH_MAX_CHARS,
  PITCH_MIN_CHARS,
  SKILLS_MAX_CHARS,
} from "../config/limits";
import { SAMPLE_JDS } from "../data/sampleJds";
import { useSessionStore } from "../store/sessionStore";
import {
  hasFormErrors,
  validateCvFile,
  validateSessionForm,
  type SessionFormErrors,
} from "../validation/sessionForm";

export function NewSessionPage() {
  const navigate = useNavigate();
  const resetSession = useSessionStore((state) => state.resetSession);

  const [jd, setJd] = useState("");
  const [projectPitch, setProjectPitch] = useState("");
  const [skills, setSkills] = useState("");
  const [cvFile, setCvFile] = useState<File | null>(null);
  const [technicalLanguage, setTechnicalLanguage] = useState<Language>("vi");
  const [consent, setConsent] = useState(false);
  const [selectedSampleId, setSelectedSampleId] = useState("");

  const [errors, setErrors] = useState<SessionFormErrors>({});
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const jdRef = useRef<HTMLTextAreaElement | null>(null);
  const pitchRef = useRef<HTMLTextAreaElement | null>(null);
  const skillsRef = useRef<HTMLInputElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const consentRef = useRef<HTMLInputElement | null>(null);
  const submittingRef = useRef(false);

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
    } else if (validationErrors.projectPitch) {
      pitchRef.current?.focus();
    } else if (validationErrors.skills) {
      skillsRef.current?.focus();
    } else if (validationErrors.cv) {
      fileInputRef.current?.focus();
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

    const validationErrors = validateSessionForm({
      jd,
      projectPitch,
      skills,
      cv: cvFile,
      technicalLanguage,
      consent,
    });

    if (hasFormErrors(validationErrors)) {
      setErrors(validationErrors);
      focusFirstError(validationErrors);
      return;
    }

    setErrors({});
    submittingRef.current = true;
    setSubmitting(true);
    try {
      const response = await createSession({
        jd: jd.trim(),
        projectPitch: projectPitch.trim(),
        skills: skills.trim(),
        cv: cvFile,
        technicalLanguage,
        consent,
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
          Điền mô tả công việc và tóm tắt dự án để AI dựng bộ câu hỏi sát với vị trí bạn muốn
          luyện.
        </p>
      </header>

      <div className="flex items-start gap-3 rounded-xl border border-primary-border bg-primary-soft p-4 text-sm text-ink">
        <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0 text-primary" aria-hidden="true" />
        <p className="leading-relaxed">
          Hệ thống tự động ẩn họ tên, email, số điện thoại, địa chỉ và tên trường trước khi xử lý;
          không lưu tệp CV hay âm thanh, dữ liệu tự xóa sau 24 giờ. Bạn không cần nhập thông tin cá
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

        {/* Giới thiệu dự án (Project Pitch) */}
        <div className="space-y-3 p-5 sm:p-6">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <label htmlFor="pitch-input" className="text-base font-semibold text-ink">
              Giới thiệu dự án tiêu biểu (Project Pitch) <span className="text-danger">*</span>
            </label>
            <span className="text-xs text-ink-muted">
              Bắt buộc • tối thiểu {PITCH_MIN_CHARS} ký tự
            </span>
          </div>

          <textarea
            ref={pitchRef}
            id="pitch-input"
            name="project_pitch"
            autoComplete="off"
            rows={5}
            value={projectPitch}
            aria-invalid={Boolean(errors.projectPitch)}
            aria-describedby={errors.projectPitch ? "pitch-hint pitch-error" : "pitch-hint"}
            onChange={(e) => {
              setProjectPitch(e.target.value);
              if (errors.projectPitch) {
                setErrors((prev) => ({ ...prev, projectPitch: undefined }));
              }
            }}
            placeholder="Tóm tắt 1–2 dự án bạn tự tin nhất: bài toán, dữ liệu, mô hình/kiến trúc, cách đánh giá và kết quả…"
            className={`w-full rounded-xl border bg-surface px-3.5 py-2.5 text-sm leading-relaxed text-ink placeholder:text-ink-muted/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-1 ${
              errors.projectPitch
                ? "border-danger focus-visible:ring-danger"
                : "border-border-strong focus-visible:ring-primary"
            }`}
          />

          <div
            id="pitch-hint"
            className="flex flex-wrap items-center justify-between gap-2 text-xs text-ink-muted"
          >
            <span>
              Tối thiểu {PITCH_MIN_CHARS} ký tự, tối đa {PITCH_MAX_CHARS.toLocaleString("vi-VN")} ký
              tự
            </span>
            <span className="tabular-nums">
              {projectPitch.trim().length.toLocaleString("vi-VN")} /{" "}
              {PITCH_MAX_CHARS.toLocaleString("vi-VN")}
            </span>
          </div>

          {errors.projectPitch ? (
            <p
              id="pitch-error"
              role="alert"
              className="flex items-start gap-1.5 text-xs font-medium text-danger"
            >
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>{errors.projectPitch}</span>
            </p>
          ) : null}
        </div>

        {/* Phần tùy chọn: Skills và CV PDF */}
        <div className="space-y-5 p-5 sm:p-6">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="font-heading text-base font-semibold text-ink">Thông tin bổ sung</h2>
            <span className="rounded-full bg-surface-subtle px-2.5 py-0.5 text-xs font-medium text-ink-muted">
              Tùy chọn — có thể bỏ qua
            </span>
          </div>

          <div className="space-y-2">
            <label htmlFor="skills-input" className="block text-sm font-semibold text-ink">
              Kỹ năng (Skills — tùy chọn)
            </label>
            <input
              ref={skillsRef}
              id="skills-input"
              name="skills"
              type="text"
              autoComplete="off"
              value={skills}
              aria-invalid={Boolean(errors.skills)}
              aria-describedby={errors.skills ? "skills-hint skills-error" : "skills-hint"}
              onChange={(e) => {
                setSkills(e.target.value);
                if (errors.skills) {
                  setErrors((prev) => ({ ...prev, skills: undefined }));
                }
              }}
              placeholder="Ví dụ: Python, PyTorch, Hugging Face, RAG, Docker, PostgreSQL…"
              className={`min-h-[44px] w-full rounded-xl border bg-surface px-3.5 py-2 text-sm text-ink placeholder:text-ink-muted/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-1 ${
                errors.skills
                  ? "border-danger focus-visible:ring-danger"
                  : "border-border-strong focus-visible:ring-primary"
              }`}
            />
            <div
              id="skills-hint"
              className="flex flex-wrap items-center justify-between gap-2 text-xs text-ink-muted"
            >
              <span>
                Ngăn cách bằng dấu phẩy; tối đa {SKILLS_MAX_CHARS.toLocaleString("vi-VN")} ký tự
              </span>
              <span className="tabular-nums">
                {skills.trim().length.toLocaleString("vi-VN")} /{" "}
                {SKILLS_MAX_CHARS.toLocaleString("vi-VN")}
              </span>
            </div>
            {errors.skills ? (
              <p
                id="skills-error"
                role="alert"
                className="flex items-start gap-1.5 text-xs font-medium text-danger"
              >
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>{errors.skills}</span>
              </p>
            ) : null}
          </div>

          <div className="space-y-2">
            <label htmlFor="cv-input" className="block text-sm font-semibold text-ink">
              Tải CV PDF (tùy chọn)
            </label>
            <div className="rounded-xl border border-dashed border-border-strong bg-canvas/70 p-4 focus-within:ring-2 focus-within:ring-primary focus-within:ring-offset-1">
              <div className="flex flex-wrap items-center gap-3">
                <Upload className="h-4 w-4 shrink-0 text-ink-muted" aria-hidden="true" />
                <input
                  ref={fileInputRef}
                  id="cv-input"
                  name="cv"
                  type="file"
                  accept=".pdf,application/pdf"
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
              Chỉ nhận PDF có lớp văn bản, tối đa {Math.round(CV_MAX_BYTES / (1024 * 1024))} MB và{" "}
              {CV_MAX_PAGES} trang. Hệ thống chỉ trích dự án &amp; kỹ năng trong RAM rồi hủy tệp.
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

        {/* Ngôn ngữ phần kỹ thuật */}
        <fieldset className="space-y-3 p-5 sm:p-6">
          <legend className="text-base font-semibold text-ink">
            Ngôn ngữ phần hỏi kỹ thuật (giai đoạn 3–6)
          </legend>
          <div className="grid gap-3 sm:grid-cols-2">
            <label
              className={`flex min-h-[48px] cursor-pointer items-center gap-3 rounded-xl border px-4 py-3 text-sm transition-colors duration-150 focus-within:ring-2 focus-within:ring-primary focus-within:ring-offset-1 ${
                technicalLanguage === "vi"
                  ? "border-primary bg-primary-soft font-semibold text-ink"
                  : "border-border-strong bg-surface text-ink hover:bg-surface-subtle"
              }`}
            >
              <input
                type="radio"
                name="technical_language"
                value="vi"
                checked={technicalLanguage === "vi"}
                onChange={() => setTechnicalLanguage("vi")}
                className="h-4 w-4 accent-primary"
              />
              <span>Tiếng Việt</span>
            </label>

            <label
              className={`flex min-h-[48px] cursor-pointer items-center gap-3 rounded-xl border px-4 py-3 text-sm transition-colors duration-150 focus-within:ring-2 focus-within:ring-primary focus-within:ring-offset-1 ${
                technicalLanguage === "en"
                  ? "border-primary bg-primary-soft font-semibold text-ink"
                  : "border-border-strong bg-surface text-ink hover:bg-surface-subtle"
              }`}
            >
              <input
                type="radio"
                name="technical_language"
                value="en"
                checked={technicalLanguage === "en"}
                onChange={() => setTechnicalLanguage("en")}
                className="h-4 w-4 accent-primary"
              />
              <span>Tiếng Anh (English)</span>
            </label>
          </div>
          <p className="text-xs text-ink-muted">
            Lưu ý: Giai đoạn 1 (Giới thiệu &amp; Dự án) luôn hỏi bằng tiếng Anh; từ giai đoạn 2 theo lựa chọn này.
          </p>
        </fieldset>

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
