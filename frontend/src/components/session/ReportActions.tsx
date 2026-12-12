import { Star } from "lucide-react";
import { useRef, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { deleteSession, sendFeedback } from "../../api/client";
import { ApiError, errorMessageVi } from "../../api/errors";
import { FEEDBACK_COMMENT_MAX_CHARS } from "../../config/limits";
import { useSessionStore } from "../../store/sessionStore";
import { ErrorText } from "../ui/ErrorText";
import { buttonClass } from "../ui/buttonClass";

const RATINGS = [1, 2, 3, 4, 5] as const;

interface ReportActionsProps {
  sessionId: string;
}

/** Cuối báo cáo: đánh giá ẩn danh, luyện buổi mới và xóa dữ liệu. Không in ra PDF. */
export function ReportActions({ sessionId }: ReportActionsProps) {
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
      await sendFeedback(sessionId, {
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
      await deleteSession(sessionId);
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
    <section className="page-x grid gap-x-20 gap-y-12 bg-night py-14 text-white lg:grid-cols-[1fr_1.2fr] print:hidden">
      <div className="space-y-4">
        <h2 className="title-section">Buổi luyện này có ích không?</h2>
        {feedbackSubmitted ? (
          <p role="status" className="text-night-muted">
            Cảm ơn bạn đã gửi đánh giá ẩn danh!
          </p>
        ) : (
          <form onSubmit={handleSubmitFeedback} className="space-y-4">
            <div role="group" aria-label="Số sao" className="flex flex-wrap gap-2">
              {RATINGS.map((star) => (
                <button
                  key={star}
                  type="button"
                  aria-label={`${star} sao`}
                  aria-pressed={rating === star}
                  onClick={() => {
                    setRating(star);
                    setFeedbackError(null);
                  }}
                  className="grid h-[52px] w-[52px] place-items-center rounded-[10px] bg-night-raised transition-colors duration-150 hover:bg-night-line focus-ring"
                >
                  <Star
                    aria-hidden="true"
                    strokeWidth={1.6}
                    className={`h-6 w-6 ${star <= rating ? "fill-current" : ""}`}
                  />
                </button>
              ))}
            </div>
            <div className="space-y-2">
              <label htmlFor="csat-comment" className="block font-semibold">
                Góp ý thêm (không bắt buộc)
              </label>
              <textarea
                id="csat-comment"
                name="csat_comment"
                autoComplete="off"
                rows={3}
                aria-describedby="csat-hint"
                value={comment}
                onChange={(e) => setComment(e.target.value)}
                className="block w-full resize-y rounded-xl border border-night-line bg-night-raised px-4 py-3 text-white focus-ring"
              />
              <p id="csat-hint" className="text-base text-night-muted">
                Đánh giá ẩn danh, tối đa {FEEDBACK_COMMENT_MAX_CHARS} ký tự.
              </p>
            </div>
            {feedbackError ? <ErrorText night>{feedbackError}</ErrorText> : null}
            <button
              type="submit"
              disabled={submittingFeedback || deleting}
              className={buttonClass("outline-night")}
            >
              {submittingFeedback ? "Đang gửi…" : "Gửi đánh giá"}
            </button>
          </form>
        )}
      </div>

      <div className="space-y-4">
        <h2 className="title-section">Dữ liệu của bạn</h2>
        <p className="max-w-[56ch] text-night-muted">
          Báo cáo tự xóa trong vòng 24 giờ. Muốn giữ thì bạn lưu PDF trước.
        </p>
        {confirmDelete ? (
          <div
            role="alertdialog"
            aria-label="Xác nhận xóa dữ liệu"
            className="space-y-4 rounded-xl bg-night-raised p-5"
          >
            <p>Xóa hết câu trả lời và báo cáo? Bạn không lấy lại được.</p>
            <div className="flex flex-wrap gap-3">
              <button
                type="button"
                autoFocus
                disabled={deleting}
                onClick={() => setConfirmDelete(false)}
                className={buttonClass("light")}
              >
                Giữ lại
              </button>
              <button
                type="button"
                disabled={deleting}
                onClick={handleDeleteSession}
                className={buttonClass("danger")}
              >
                {deleting ? "Đang xóa…" : "Xóa hết"}
              </button>
            </div>
          </div>
        ) : (
          <div className="flex flex-wrap gap-3">
            <Link to="/new" className={buttonClass("light")}>
              Luyện buổi mới
            </Link>
            <button
              type="button"
              disabled={submittingFeedback}
              onClick={() => setConfirmDelete(true)}
              className={buttonClass("outline-night")}
            >
              Xóa dữ liệu của tôi
            </button>
          </div>
        )}
        {deleteError ? <ErrorText night>{deleteError}</ErrorText> : null}
      </div>
    </section>
  );
}
