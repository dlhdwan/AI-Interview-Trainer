import {
  AlertCircle,
  AlertTriangle,
  Check,
  CheckCircle2,
  Compass,
  Download,
  Lightbulb,
  Loader2,
  Star,
  Trash2,
} from "lucide-react";
import { useRef, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { deleteSession, sendFeedback } from "../../api/client";
import { ApiError, errorMessageVi } from "../../api/errors";
import type { EvaluationReport, JdMatchStatus } from "../../api/types";
import {
  IMPORTANCE_LABELS,
  JD_MATCH_STATUS_LABELS,
  LANGUAGE_LABELS,
  PROVENANCE_LABELS,
  SCORE_GROUP_LABELS,
  STAGE_LABELS,
} from "../../config/labels";
import { FEEDBACK_COMMENT_MAX_CHARS } from "../../config/limits";
import { useSessionStore } from "../../store/sessionStore";
import { ProgressBar } from "../ProgressBar";

interface ReportViewProps {
  report: EvaluationReport;
}

function formatScore(score: number | null): string {
  return score === null ? "Chưa chấm" : `${score.toFixed(1)} / 10`;
}

function formatPercent(weight: number): string {
  return `${Math.round(weight * 100)}%`;
}

function scorePercent(score: number | null): number {
  if (score === null) {
    return 0;
  }
  return Math.max(0, Math.min(100, (score / 10) * 100));
}

function scoreTone(score: number | null): "primary" | "sage" | "amber" | "danger" {
  if (score === null) {
    return "primary";
  }
  if (score >= 7.5) {
    return "sage";
  }
  if (score >= 5) {
    return "amber";
  }
  return "danger";
}

const JD_STATUS_BADGE_CLASSES: Record<JdMatchStatus, string> = {
  strong: "border-sage-border bg-sage-soft text-sage-ink",
  weak: "border-amber-border bg-amber-soft text-amber-ink",
  not_asked: "border-border bg-surface-subtle text-ink-muted",
  not_in_profile: "border-danger-border bg-danger-soft text-danger",
};

export function ReportView({ report }: ReportViewProps) {
  const navigate = useNavigate();
  const feedbackSubmitted = useSessionStore((state) => state.feedbackSubmitted);
  const markFeedbackSubmitted = useSessionStore((state) => state.markFeedbackSubmitted);
  const setNotice = useSessionStore((state) => state.setNotice);
  const resetSession = useSessionStore((state) => state.resetSession);

  const [rating, setRating] = useState<number>(0);
  const [comment, setComment] = useState("");
  const [feedbackError, setFeedbackError] = useState<string | null>(null);
  const [submittingFeedback, setSubmittingFeedback] = useState(false);

  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const submittingFeedbackRef = useRef(false);
  const deletingRef = useRef(false);

  function handleDownloadJson() {
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `bao-cao-phong-van-${report.session_id}.json`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    // Trì hoãn thu hồi để trình duyệt xử lý download bất đồng bộ (Safari/Firefox) kịp đọc Blob URL.
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function handleSubmitFeedback(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submittingFeedbackRef.current || deletingRef.current) {
      return;
    }
    setFeedbackError(null);
    if (rating < 1 || rating > 5) {
      setFeedbackError("Vui lòng chọn số sao từ 1 đến 5.");
      return;
    }
    const trimmed = comment.trim();
    if (trimmed.length > FEEDBACK_COMMENT_MAX_CHARS) {
      setFeedbackError(`Góp ý tối đa ${FEEDBACK_COMMENT_MAX_CHARS} ký tự.`);
      return;
    }

    submittingFeedbackRef.current = true;
    setSubmittingFeedback(true);
    try {
      await sendFeedback(report.session_id, {
        rating,
        comment: trimmed.length > 0 ? trimmed : null,
      });
      markFeedbackSubmitted();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.code === "feedback_already_sent") {
        markFeedbackSubmitted();
        return;
      }
      setFeedbackError(errorMessageVi(err));
    } finally {
      submittingFeedbackRef.current = false;
      setSubmittingFeedback(false);
    }
  }

  async function handleDeleteSession() {
    if (deletingRef.current || submittingFeedbackRef.current) {
      return;
    }
    setDeleteError(null);
    deletingRef.current = true;
    setDeleting(true);
    try {
      await deleteSession(report.session_id);
      resetSession();
      setNotice("Đã xóa toàn bộ dữ liệu buổi phỏng vấn.");
      navigate("/");
    } catch (err) {
      setDeleteError(errorMessageVi(err));
    } finally {
      deletingRef.current = false;
      setDeleting(false);
    }
  }

  return (
    <div className="space-y-8">
      {/* 1. Đầu trang: điểm tổng và hành động */}
      <section className="space-y-5 rounded-2xl border border-border bg-surface p-6 sm:p-8">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-2">
            <p className="text-sm font-medium text-ink-muted">
              Báo cáo đánh giá cuối buổi ({LANGUAGE_LABELS[report.language]})
            </p>
            <h1 className="font-heading text-2xl font-semibold text-ink sm:text-3xl">
              Điểm tổng kỹ thuật:{" "}
              <span className="tabular-nums text-primary">
                {formatScore(report.overall_score)}
              </span>
            </h1>
            <p className="max-w-[65ch] text-sm leading-relaxed text-ink-muted">
              {report.disclaimer}
            </p>
          </div>

          <div className="flex flex-wrap gap-2.5">
            <button
              type="button"
              onClick={handleDownloadJson}
              className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-border-strong bg-surface px-4 py-2 text-sm font-semibold text-ink transition-colors duration-150 hover:bg-surface-subtle focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2"
            >
              <Download className="h-4 w-4" aria-hidden="true" />
              <span>Tải báo cáo (JSON)</span>
            </button>
            <button
              type="button"
              disabled={deleting || submittingFeedback}
              onClick={() => setConfirmDelete(true)}
              className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-danger-border bg-surface px-4 py-2 text-sm font-semibold text-danger transition-colors duration-150 hover:bg-danger-soft focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-danger focus-visible:ring-offset-2 disabled:opacity-60"
            >
              <Trash2 className="h-4 w-4" aria-hidden="true" />
              <span>Xóa dữ liệu của tôi</span>
            </button>
          </div>
        </div>

        <ProgressBar
          percent={scorePercent(report.overall_score)}
          tone={scoreTone(report.overall_score)}
          label="Thanh điểm tổng kỹ thuật"
        />

        {confirmDelete ? (
          <div
            role="alertdialog"
            aria-label="Xác nhận xóa dữ liệu"
            className="flex flex-wrap items-center justify-between gap-4 overscroll-contain rounded-xl border border-danger-border bg-danger-soft p-4 text-sm text-ink"
          >
            <span className="max-w-[58ch] leading-relaxed">
              Bạn chắc chắn muốn xóa toàn bộ dữ liệu phiên, transcript, báo cáo và rubric ngay lập
              tức? Hãy tải báo cáo JSON trước nếu cần giữ lại.
            </span>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                disabled={deleting}
                onClick={() => setConfirmDelete(false)}
                className="inline-flex min-h-[44px] items-center rounded-lg border border-border-strong bg-surface px-4 py-2 text-xs font-semibold text-ink transition-colors duration-150 hover:bg-surface-subtle focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
              >
                Hủy
              </button>
              <button
                type="button"
                disabled={deleting}
                onClick={handleDeleteSession}
                className="inline-flex min-h-[44px] items-center rounded-lg bg-danger px-4 py-2 text-xs font-semibold text-white transition-colors duration-150 hover:bg-danger-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-danger focus-visible:ring-offset-1 disabled:opacity-60"
              >
                {deleting ? "Đang xóa…" : "Xác nhận xóa ngay"}
              </button>
            </div>
          </div>
        ) : null}

        {deleteError ? (
          <p
            role="alert"
            className="flex items-start gap-2 text-sm font-medium text-danger"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{deleteError}</span>
          </p>
        ) : null}
      </section>

      {/* 2. Điểm theo nhóm năng lực */}
      <section className="space-y-4">
        <h2 className="font-heading text-xl font-semibold text-ink">Điểm theo nhóm năng lực</h2>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {report.group_scores.map((item) => (
            <div
              key={item.group}
              className="flex flex-col justify-between gap-3 rounded-2xl border border-border bg-surface p-4"
            >
              <div className="space-y-2">
                <p className="text-sm font-semibold text-ink">{SCORE_GROUP_LABELS[item.group]}</p>
                <p className="font-heading text-2xl font-semibold tabular-nums text-ink">
                  {formatScore(item.score)}
                </p>
                <ProgressBar
                  percent={scorePercent(item.score)}
                  tone={scoreTone(item.score)}
                  size="sm"
                  label={`Điểm nhóm ${SCORE_GROUP_LABELS[item.group]}`}
                />
              </div>
              <dl className="grid grid-cols-2 gap-2 border-t border-border pt-2.5 text-xs text-ink-muted">
                <div>
                  <dt>Trọng số</dt>
                  <dd className="font-semibold tabular-nums text-ink">
                    {formatPercent(item.nominal_weight)}
                  </dd>
                </div>
                <div>
                  <dt>Hiệu lực</dt>
                  <dd className="font-semibold tabular-nums text-ink">
                    {formatPercent(item.effective_weight)}
                  </dd>
                </div>
              </dl>
            </div>
          ))}
        </div>
      </section>

      {/* 3. Điểm mạnh, điểm yếu, kế hoạch cải thiện */}
      <section className="grid gap-4 md:grid-cols-3">
        <div className="rounded-2xl border border-border border-t-4 border-t-sage-ink bg-surface p-5">
          <h2 className="flex items-center gap-2 font-heading text-base font-semibold text-sage-ink">
            <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>Điểm mạnh</span>
          </h2>
          {report.strengths.length > 0 ? (
            <ul className="mt-3 list-disc space-y-2 pl-5 text-sm leading-relaxed text-ink">
              {report.strengths.map((line, index) => (
                <li key={`${index}-${line.slice(0, 16)}`} className="break-words">
                  {line}
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-3 text-sm text-ink-muted">Chưa ghi nhận điểm mạnh nổi bật.</p>
          )}
        </div>

        <div className="rounded-2xl border border-border border-t-4 border-t-amber-accent bg-surface p-5">
          <h2 className="flex items-center gap-2 font-heading text-base font-semibold text-amber-ink">
            <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>Điểm cần cải thiện</span>
          </h2>
          {report.weaknesses.length > 0 ? (
            <ul className="mt-3 list-disc space-y-2 pl-5 text-sm leading-relaxed text-ink">
              {report.weaknesses.map((line, index) => (
                <li key={`${index}-${line.slice(0, 16)}`} className="break-words">
                  {line}
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-3 text-sm text-ink-muted">Không có điểm yếu lớn được ghi nhận.</p>
          )}
        </div>

        <div className="rounded-2xl border border-border border-t-4 border-t-primary bg-surface p-5">
          <h2 className="flex items-center gap-2 font-heading text-base font-semibold text-primary">
            <Compass className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>Kế hoạch ôn tập gợi ý</span>
          </h2>
          {report.improvement_plan.length > 0 ? (
            <ul className="mt-3 list-disc space-y-2 pl-5 text-sm leading-relaxed text-ink">
              {report.improvement_plan.map((line, index) => (
                <li key={`${index}-${line.slice(0, 16)}`} className="break-words">
                  {line}
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-3 text-sm text-ink-muted">Chưa có mục ôn tập bổ sung.</p>
          )}
        </div>
      </section>

      {/* 4. Chi tiết từng chủ đề */}
      <section className="space-y-4">
        <h2 className="font-heading text-xl font-semibold text-ink">Chi tiết từng chủ đề</h2>
        <div className="space-y-4">
          {report.topics.map((topic) => (
            <article
              key={topic.topic_id}
              className="space-y-4 rounded-2xl border border-border bg-surface p-5 sm:p-6"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0 space-y-1">
                  <h3 className="font-heading text-base font-semibold text-ink sm:text-lg">
                    {topic.name}
                  </h3>
                  <div className="flex flex-wrap items-center gap-2 text-xs text-ink-muted">
                    <span>{STAGE_LABELS[topic.stage]}</span>
                    <span aria-hidden="true">/</span>
                    <span>{SCORE_GROUP_LABELS[topic.group]}</span>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded-full border border-border bg-canvas px-2.5 py-1 text-xs font-medium text-ink-muted">
                    {PROVENANCE_LABELS[topic.provenance]}
                  </span>
                  {topic.capped_by_critical ? (
                    <span className="rounded-full border border-danger-border bg-danger-soft px-2.5 py-1 text-xs font-semibold text-danger">
                      Giới hạn tối đa 5.0 (lỗi nghiêm trọng)
                    </span>
                  ) : null}
                  <span className="rounded-xl bg-primary px-3.5 py-1.5 font-heading text-sm font-semibold tabular-nums text-white">
                    {topic.status === "not_asked" ? "Chưa hỏi" : formatScore(topic.score)}
                  </span>
                </div>
              </div>

              {topic.status === "scored" ? (
                <div className="grid gap-4 border-t border-border pt-4 text-sm md:grid-cols-2">
                  <div className="space-y-2">
                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                      <p className="font-semibold text-ink">
                        Ý chính đã nêu ({topic.matched_keys.length})
                      </p>
                      <span className="text-xs font-medium tabular-nums text-ink-muted">
                        Ý còn thiếu: {topic.missed_key_count}
                      </span>
                    </div>
                    {topic.matched_keys.length > 0 ? (
                      <ul className="space-y-1.5 text-ink">
                        {topic.matched_keys.map((item, idx) => (
                          <li
                            key={`${topic.topic_id}-k-${idx}`}
                            className="flex items-start gap-2 rounded-lg bg-sage-soft/60 px-3 py-2 text-sm"
                          >
                            <Check
                              className="mt-0.5 h-4 w-4 shrink-0 text-sage-ink"
                              aria-hidden="true"
                            />
                            <span className="break-words">{item}</span>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className="text-sm text-ink-muted">Chưa ghi nhận ý chính nào.</p>
                    )}
                  </div>

                  <div className="space-y-2">
                    <p className="font-semibold text-ink">
                      Bẫy / hiểu nhầm đã dính ({topic.triggered_traps.length})
                    </p>
                    {topic.triggered_traps.length > 0 ? (
                      <ul className="space-y-2">
                        {topic.triggered_traps.map((trap, idx) => (
                          <li
                            key={`${topic.topic_id}-t-${idx}`}
                            className="rounded-lg border border-danger-border bg-danger-soft p-3 text-xs text-ink"
                          >
                            <p className="break-words font-semibold text-danger">{trap.text}</p>
                            <p className="mt-1 text-xs text-ink-muted">
                              {trap.critical ? "Nghiêm trọng (Critical) — " : ""}
                              {trap.self_corrected
                                ? "Đã tự sửa sau câu hỏi vặn"
                                : trap.defended_after_probe
                                  ? "Vẫn bảo vệ sau khi bị hỏi vặn"
                                  : "Ghi nhận trong câu trả lời"}
                            </p>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className="rounded-lg bg-canvas px-3 py-2 text-sm text-ink-muted">
                        Không dính bẫy nào.
                      </p>
                    )}
                  </div>
                </div>
              ) : null}

              {topic.suspected_stt_errors.length > 0 ? (
                <div className="rounded-xl border border-amber-border bg-amber-soft px-3.5 py-2.5 text-xs leading-relaxed text-amber-ink">
                  <span className="font-semibold">Nghi lỗi nhận dạng giọng nói (STT): </span>
                  <span className="break-words">{topic.suspected_stt_errors.join("; ")}</span>
                </div>
              ) : null}
            </article>
          ))}
        </div>
      </section>

      {/* 5. Độ phủ JD */}
      <section className="space-y-4">
        <h2 className="font-heading text-xl font-semibold text-ink">Bản đồ khớp yêu cầu JD</h2>
        <div className="overflow-x-auto rounded-2xl border border-border bg-surface">
          <table className="min-w-full divide-y divide-border text-left text-sm">
            <thead className="bg-canvas text-xs font-semibold text-ink-muted">
              <tr>
                <th scope="col" className="px-4 py-3">
                  Mã
                </th>
                <th scope="col" className="px-4 py-3">
                  Yêu cầu JD
                </th>
                <th scope="col" className="px-4 py-3">
                  Mức độ
                </th>
                <th scope="col" className="px-4 py-3">
                  Trạng thái
                </th>
                <th scope="col" className="px-4 py-3 text-right">
                  Điểm
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {report.jd_match.map((entry) => (
                <tr key={entry.jd_requirement_id} className="hover:bg-canvas/50">
                  <td
                    translate="no"
                    className="whitespace-nowrap px-4 py-3 text-xs font-semibold tabular-nums text-ink-muted"
                  >
                    {entry.jd_requirement_id}
                  </td>
                  <td className="px-4 py-3 text-ink">{entry.summary}</td>
                  <td className="whitespace-nowrap px-4 py-3 text-xs text-ink-muted">
                    {IMPORTANCE_LABELS[entry.importance]}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3">
                    <span
                      className={`inline-flex rounded-full border px-2.5 py-0.5 text-xs font-semibold ${JD_STATUS_BADGE_CLASSES[entry.status]}`}
                    >
                      {JD_MATCH_STATUS_LABELS[entry.status]}
                    </span>
                  </td>
                  <td className="whitespace-nowrap px-4 py-3 text-right text-xs font-semibold tabular-nums text-ink">
                    {entry.score === null ? "—" : entry.score.toFixed(1)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* 6. Khu vực riêng cho Product Thinking — KHÔNG cộng vào điểm kỹ thuật */}
      <section
        data-testid="product-thinking-section"
        aria-label="Đánh giá Product Thinking tách riêng"
        className="space-y-4 rounded-2xl border-2 border-indigo-border bg-indigo-soft p-6"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="flex items-center gap-2 font-heading text-xl font-semibold text-indigo-ink">
            <Lightbulb className="h-5 w-5 shrink-0" aria-hidden="true" />
            <span>Tư duy sản phẩm (Product Thinking)</span>
          </h2>
          <span className="rounded-full border border-indigo-border bg-surface px-3 py-1 text-xs font-semibold text-indigo-ink">
            Báo cáo riêng — Không cộng vào điểm kỹ thuật
          </span>
        </div>

        <p className="text-sm leading-relaxed text-ink">{report.product_thinking.summary}</p>
        <p className="text-xs font-semibold tabular-nums text-indigo-ink">
          Số tiêu chí đã thể hiện: {report.product_thinking.observed_count} /{" "}
          {report.product_thinking.criteria.length}
        </p>

        {report.product_thinking.criteria.length > 0 ? (
          <div className="space-y-2.5">
            {report.product_thinking.criteria.map((item, idx) => (
              <div
                key={`${idx}-${item.criterion.slice(0, 16)}`}
                className="rounded-xl border border-indigo-border bg-surface p-3.5 text-sm"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-medium text-ink">{item.criterion}</span>
                  <span
                    className={
                      item.observed
                        ? "rounded-full border border-sage-border bg-sage-soft px-2.5 py-0.5 text-xs font-semibold text-sage-ink"
                        : "rounded-full border border-border bg-surface-subtle px-2.5 py-0.5 text-xs text-ink-muted"
                    }
                  >
                    {item.observed ? "Đã thể hiện" : "Chưa thể hiện"}
                  </span>
                </div>
                {item.evidence_quote ? (
                  <p className="mt-2 border-l-2 border-indigo-border pl-3 text-xs leading-relaxed text-ink-muted">
                    Trích dẫn ({item.turn_id}): “{item.evidence_quote}”
                  </p>
                ) : null}
              </div>
            ))}
          </div>
        ) : null}
      </section>

      {/* 7. Văn phong & Viết lại theo STAR */}
      <section className="space-y-4 rounded-2xl border border-border bg-surface p-6">
        <h2 className="font-heading text-xl font-semibold text-ink">
          Góp ý văn phong &amp; Viết lại theo STAR
        </h2>
        {report.style.feedback.length > 0 ? (
          <ul className="list-disc space-y-1.5 pl-5 text-sm leading-relaxed text-ink">
            {report.style.feedback.map((line, idx) => (
              <li key={`${idx}-${line.slice(0, 16)}`} className="break-words">
                {line}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-ink-muted">Không có góp ý văn phong bổ sung.</p>
        )}

        {report.style.star_rewrites.length > 0 ? (
          <div className="space-y-4 pt-2">
            {report.style.star_rewrites.map((star) => (
              <div
                key={star.turn_id}
                className="space-y-2.5 rounded-xl border border-border bg-canvas/70 p-4 text-sm"
              >
                <p className="text-xs font-semibold text-ink-muted">
                  Gợi ý diễn đạt lại (Lượt {star.turn_id})
                </p>
                <dl className="space-y-2 text-ink">
                  <div className="grid gap-1 sm:grid-cols-[96px_1fr]">
                    <dt translate="no" className="font-semibold text-primary">
                      Situation
                    </dt>
                    <dd className="leading-relaxed">{star.situation}</dd>
                  </div>
                  <div className="grid gap-1 sm:grid-cols-[96px_1fr]">
                    <dt translate="no" className="font-semibold text-primary">
                      Task
                    </dt>
                    <dd className="leading-relaxed">{star.task}</dd>
                  </div>
                  <div className="grid gap-1 sm:grid-cols-[96px_1fr]">
                    <dt translate="no" className="font-semibold text-primary">
                      Action
                    </dt>
                    <dd className="leading-relaxed">{star.action}</dd>
                  </div>
                  <div className="grid gap-1 sm:grid-cols-[96px_1fr]">
                    <dt translate="no" className="font-semibold text-primary">
                      Result
                    </dt>
                    <dd className="leading-relaxed">{star.result}</dd>
                  </div>
                </dl>
              </div>
            ))}
          </div>
        ) : null}
      </section>

      {/* 8. Khảo sát CSAT ẩn danh */}
      <section className="space-y-4 rounded-2xl border border-border bg-surface p-6">
        <h2 className="font-heading text-lg font-semibold text-ink">
          Đánh giá trải nghiệm buổi luyện tập
        </h2>
        {feedbackSubmitted ? (
          <p
            role="status"
            aria-live="polite"
            className="flex items-center gap-2 text-sm font-medium text-sage-ink"
          >
            <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>Cảm ơn bạn đã gửi đánh giá ẩn danh!</span>
          </p>
        ) : (
          <form onSubmit={handleSubmitFeedback} className="space-y-4">
            <div className="space-y-2">
              <p className="text-sm font-medium text-ink">Mức độ hài lòng (1–5 sao):</p>
              <div className="flex flex-wrap gap-2">
                {[1, 2, 3, 4, 5].map((star) => {
                  const selected = rating === star;
                  return (
                    <button
                      key={star}
                      type="button"
                      aria-label={`${star} sao`}
                      aria-pressed={selected}
                      onClick={() => {
                        setRating(star);
                        setFeedbackError(null);
                      }}
                      className={
                        selected
                          ? "inline-flex min-h-[44px] min-w-[56px] items-center justify-center gap-1.5 rounded-xl border border-primary bg-primary px-3.5 py-2 text-sm font-semibold text-white transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2"
                          : "inline-flex min-h-[44px] min-w-[56px] items-center justify-center gap-1.5 rounded-xl border border-border-strong bg-surface px-3.5 py-2 text-sm font-medium text-ink transition-colors duration-150 hover:bg-surface-subtle focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2"
                      }
                    >
                      <span className="tabular-nums">{star}</span>
                      <Star
                        className={`h-3.5 w-3.5 ${selected ? "fill-current" : "text-amber-accent"}`}
                        aria-hidden="true"
                      />
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="space-y-1.5">
              <label htmlFor="csat-comment" className="block text-sm font-medium text-ink">
                Góp ý thêm (tùy chọn)
              </label>
              <textarea
                id="csat-comment"
                name="csat_comment"
                autoComplete="off"
                rows={3}
                value={comment}
                onChange={(e) => setComment(e.target.value)}
                placeholder="Chia sẻ trải nghiệm hoặc điểm bạn muốn cải thiện (tối đa 500 ký tự)…"
                className="w-full rounded-xl border border-border-strong bg-surface px-3.5 py-2.5 text-sm text-ink placeholder:text-ink-muted/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
              />
              <div className="text-right text-xs tabular-nums text-ink-muted">
                {comment.trim().length} / {FEEDBACK_COMMENT_MAX_CHARS}
              </div>
            </div>

            {feedbackError ? (
              <p
                role="alert"
                className="flex items-start gap-1.5 text-xs font-medium text-danger"
              >
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>{feedbackError}</span>
              </p>
            ) : null}

            <button
              type="submit"
              disabled={submittingFeedback || deleting}
              className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-xl bg-primary px-5 py-2.5 text-sm font-semibold text-white transition-colors duration-150 hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2 disabled:opacity-60"
            >
              {submittingFeedback ? (
                <>
                  <Loader2 className="h-4 w-4 motion-safe:animate-spin" aria-hidden="true" />
                  <span>Đang gửi…</span>
                </>
              ) : (
                "Gửi đánh giá"
              )}
            </button>
          </form>
        )}
      </section>

      {/* 9. Thông tin phiên bản (thu gọn) */}
      <details className="rounded-2xl border border-border bg-surface text-xs text-ink-muted">
        <summary className="cursor-pointer list-none rounded-2xl px-5 py-3.5 font-semibold text-ink transition-colors duration-150 hover:bg-surface-subtle focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary">
          Thông tin phiên bản đánh giá
        </summary>
        <div className="space-y-1 border-t border-border px-5 py-4">
          <p>
            Ngân hàng câu hỏi: <span translate="no">{report.versions.bank_version}</span>
          </p>
          <p>
            Model:{" "}
            <span translate="no">
              {Object.entries(report.versions.models)
                .map(([role, name]) => `${role}=${name}`)
                .join(", ")}
            </span>
          </p>
          <p>
            Prompt:{" "}
            <span translate="no">
              {Object.entries(report.versions.prompts)
                .map(([role, ver]) => `${role}=${ver}`)
                .join(", ")}
            </span>
          </p>
        </div>
      </details>
    </div>
  );
}
