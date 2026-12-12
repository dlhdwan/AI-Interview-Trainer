import { CheckCircle2, Clock, Mic, ShieldCheck } from "lucide-react";
import { Link } from "react-router-dom";
import { useSessionStore } from "../store/sessionStore";

const INTERVIEW_STAGES = [
  { name: "Giới thiệu & Dự án", languageNote: "Tiếng Anh" },
  { name: "Đào sâu Dự án", languageNote: "EN / VI" },
  { name: "Kỹ năng & Công cụ", languageNote: "EN / VI" },
  { name: "Kiến thức Kỹ thuật cốt lõi", languageNote: "EN / VI" },
  { name: "Kiểm tra độ phủ yêu cầu JD", languageNote: "EN / VI" },
  { name: "Tình huống thực tế & Product Thinking", languageNote: "EN / VI" },
] as const;

export function HomePage() {
  const notice = useSessionStore((state) => state.notice);
  const setNotice = useSessionStore((state) => state.setNotice);

  return (
    <div className="space-y-8">
      {notice ? (
        <div
          role="status"
          aria-live="polite"
          className="flex items-center justify-between gap-4 rounded-xl border border-sage-border bg-sage-soft px-4 py-3 text-sm text-sage-ink"
        >
          <div className="flex items-center gap-2.5">
            <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{notice}</span>
          </div>
          <button
            type="button"
            onClick={() => setNotice(null)}
            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-lg px-3 text-xs font-semibold text-sage-ink transition-colors duration-150 hover:bg-surface/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sage-ink focus-visible:ring-offset-2"
          >
            Đóng
          </button>
        </div>
      ) : null}

      <section className="grid gap-8 lg:grid-cols-[1.15fr_0.85fr] lg:items-start">
        <div className="space-y-6 pt-1">
          <div className="space-y-4">
            <h1 className="font-heading text-3xl font-semibold leading-[1.2] tracking-tight text-ink text-balance sm:text-4xl">
              Phòng luyện phỏng vấn kỹ thuật AI/ML bằng giọng nói
            </h1>
            <p className="max-w-[58ch] text-base leading-relaxed text-ink-muted text-pretty sm:text-lg">
              Dán mô tả công việc (JD) và tải CV của bạn. AI sẽ đặt câu hỏi bằng chữ
              qua 6 giai đoạn, lắng nghe câu trả lời bằng giọng nói và tổng hợp báo cáo chấm điểm
              theo từng chủ đề.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <Link
              to="/new"
              className="inline-flex min-h-[48px] items-center justify-center rounded-xl bg-primary px-6 py-3 text-base font-semibold text-white transition-colors duration-150 hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2"
            >
              Bắt đầu luyện phỏng vấn
            </Link>
            <Link
              to="/privacy"
              className="inline-flex min-h-[48px] items-center justify-center rounded-xl border border-border-strong bg-surface px-5 py-3 text-sm font-semibold text-ink transition-colors duration-150 hover:bg-surface-subtle focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2"
            >
              Cam kết quyền riêng tư
            </Link>
          </div>

          <dl className="grid gap-5 border-t border-border pt-6 sm:grid-cols-3">
            <div className="space-y-1.5">
              <dt className="flex items-center gap-2 text-sm font-semibold text-ink">
                <Clock className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
                <span>Tối đa 10 câu chính</span>
              </dt>
              <dd className="text-sm leading-relaxed text-ink-muted">
                Hỏi xoáy tối đa 2 lượt mỗi câu, dừng sớm khi đã đủ tín hiệu.
              </dd>
            </div>

            <div className="space-y-1.5">
              <dt className="flex items-center gap-2 text-sm font-semibold text-ink">
                <Mic className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
                <span>Nói hoặc gõ chữ</span>
              </dt>
              <dd className="text-sm leading-relaxed text-ink-muted">
                Thu âm ngay trên trình duyệt, không lưu tệp âm thanh.
              </dd>
            </div>

            <div className="space-y-1.5">
              <dt className="flex items-center gap-2 text-sm font-semibold text-ink">
                <ShieldCheck className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
                <span>Ẩn PII &amp; xóa trong vòng 24 giờ</span>
              </dt>
              <dd className="text-sm leading-relaxed text-ink-muted">
                CV và giọng nói chỉ xử lý trong RAM rồi hủy ngay.
              </dd>
            </div>
          </dl>
        </div>

        <aside
          aria-label="Lộ trình buổi phỏng vấn"
          className="rounded-2xl border border-border bg-surface p-6"
        >
          <h2 className="font-heading text-lg font-semibold text-ink">
            Lộ trình một buổi luyện tập
          </h2>
          <p className="mt-1 text-sm text-ink-muted">
            Câu hỏi thích ứng theo JD thực tế và dự án của bạn qua 6 bước:
          </p>

          <ol className="mt-5 space-y-2.5">
            {INTERVIEW_STAGES.map((stage, index) => (
              <li
                key={stage.name}
                className="flex items-center justify-between gap-3 rounded-xl border border-border bg-canvas/70 px-3.5 py-2.5 text-sm"
              >
                <div className="flex min-w-0 items-center gap-3">
                  <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-primary-soft text-xs font-semibold tabular-nums text-primary">
                    {index + 1}
                  </span>
                  <span className="font-medium text-ink">{stage.name}</span>
                </div>
                <span className="shrink-0 rounded-md bg-surface px-2 py-0.5 text-xs font-medium text-ink-muted">
                  {stage.languageNote}
                </span>
              </li>
            ))}
          </ol>

          <p className="mt-5 border-t border-border pt-4 text-xs leading-relaxed text-ink-muted">
            Người phỏng vấn không thấy đáp án mẫu khi đặt câu hỏi. Tư duy sản phẩm (Product
            Thinking) được đánh giá tách riêng, không cộng vào điểm kỹ thuật.
          </p>
        </aside>
      </section>
    </div>
  );
}
