import { FileText, Lock, ShieldCheck, Trash2 } from "lucide-react";
import { Link } from "react-router-dom";

export function PrivacyPage() {
  return (
    <article className="mx-auto max-w-[68ch] space-y-6 rounded-2xl border border-border bg-surface p-6 sm:p-8">
      <header className="space-y-2 border-b border-border pb-5">
        <h1 className="font-heading text-2xl font-semibold text-ink sm:text-3xl">
          Chính sách quyền riêng tư
        </h1>
        <p className="text-sm leading-relaxed text-ink-muted sm:text-base">
          <span translate="no">AI Interview Trainer</span> được thiết kế theo nguyên tắc giảm thiểu
          dữ liệu và bảo vệ quyền riêng tư ngay từ đầu.
        </p>
      </header>

      <section className="space-y-2 text-sm leading-relaxed text-ink sm:text-base">
        <h2 className="flex items-center gap-2 font-heading text-base font-semibold text-ink">
          <FileText className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
          <span>1. Dữ liệu chúng tôi thu thập</span>
        </h2>
        <p className="text-ink-muted">
          Chỉ hai mục bắt buộc là Mô tả công việc (JD) và Giới thiệu dự án (Project Pitch). Danh
          sách kỹ năng (Skills) và tệp CV PDF là tùy chọn. Nếu tải lên CV, hệ thống chỉ trích xuất
          tên dự án và kỹ năng cần thiết cho buổi phỏng vấn.
        </p>
      </section>

      <section className="space-y-2 text-sm leading-relaxed text-ink sm:text-base">
        <h2 className="flex items-center gap-2 font-heading text-base font-semibold text-ink">
          <ShieldCheck className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
          <span>2. Ẩn PII và thuộc tính nhạy cảm</span>
        </h2>
        <p className="text-ink-muted">
          Mọi ô nhập văn bản, nội dung trích từ CV và transcript câu trả lời đều đi qua bộ lọc ẩn
          PII tự động để xóa họ tên, email, số điện thoại, liên kết cá nhân, địa chỉ, ngày sinh, tên
          trường, giới tính và độ tuổi trước khi gửi tới mô hình AI hoặc lưu trữ. Vui lòng không chủ
          động nhập dữ liệu nhạy cảm vào biểu mẫu.
        </p>
      </section>

      <section className="space-y-2 text-sm leading-relaxed text-ink sm:text-base">
        <h2 className="flex items-center gap-2 font-heading text-base font-semibold text-ink">
          <Lock className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
          <span>3. Xử lý CV và âm thanh hoàn toàn trong bộ nhớ</span>
        </h2>
        <p className="text-ink-muted">
          Tệp CV PDF và bản ghi âm WAV của bạn chỉ nằm trong bộ nhớ RAM trong lúc trích xuất hoặc
          nhận dạng giọng nói rồi được giải phóng ngay, không ghi thành tệp trên đĩa máy chủ và
          không lưu trữ lâu dài. Trên trình duyệt, hệ thống cũng không ghi nội dung JD, CV,
          transcript hay báo cáo vào bộ nhớ trình duyệt.
        </p>
      </section>

      <section className="space-y-2 text-sm leading-relaxed text-ink sm:text-base">
        <h2 className="flex items-center gap-2 font-heading text-base font-semibold text-ink">
          <Trash2 className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
          <span>4. Thời hạn lưu trữ &amp; xóa ngay</span>
        </h2>
        <p className="text-ink-muted">
          Dữ liệu phiên (kế hoạch, transcript đã ẩn PII, rubric niêm phong và báo cáo) tự động hết
          hạn và bị xóa sạch sau 24 giờ. Sau khi xem báo cáo, bạn có thể tải báo cáo về máy dưới
          dạng JSON và bấm nút <strong className="text-ink">“Xóa dữ liệu của tôi”</strong> để xóa
          toàn bộ dữ liệu phiên ngay lập tức.
        </p>
        <p className="text-ink-muted">
          Đánh giá hài lòng (CSAT 1–5 sao và góp ý ngắn) được lưu tách biệt hoàn toàn, không gắn mã
          phiên để phục vụ cải thiện chất lượng hệ thống (tối đa 90 ngày).
        </p>
      </section>

      <div className="border-t border-border pt-5">
        <Link
          to="/new"
          className="inline-flex min-h-[44px] items-center justify-center rounded-xl bg-primary px-5 py-2.5 text-sm font-semibold text-white transition-colors duration-150 hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2"
        >
          Quay lại tạo buổi phỏng vấn
        </Link>
      </div>
    </article>
  );
}
