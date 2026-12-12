import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { buttonClass } from "../components/ui/buttonClass";

const SECTIONS: ReadonlyArray<{ title: string; body: ReactNode }> = [
  {
    title: "Web nhận gì từ bạn",
    body: (
      <p>
        Hai thứ bắt buộc là mô tả công việc (JD) và CV (PDF, Word .docx hoặc LaTeX .tex). Từ CV, hệ
        thống chỉ lấy phần dự án và kỹ năng cần cho buổi phỏng vấn.
      </p>
    ),
  },
  {
    title: "Thông tin cá nhân được ẩn trước",
    body: (
      <p>
        Mọi ô nhập, nội dung lấy từ CV và câu trả lời đều đi qua bộ lọc tự động để ẩn họ tên, email,
        số điện thoại, liên kết cá nhân, địa chỉ, ngày sinh, tên trường, giới tính và độ tuổi trước
        khi gửi tới mô hình AI hoặc lưu lại. Bộ lọc có thể sót, nên bạn đừng chủ động ghi thông tin
        nhạy cảm.
      </p>
    ),
  },
  {
    title: "CV và âm thanh chỉ nằm trong bộ nhớ",
    body: (
      <p>
        Tệp CV và bản ghi âm chỉ ở trong RAM lúc đọc chữ hoặc nhận dạng giọng nói, xong là bỏ, không
        ghi ra đĩa máy chủ. Trình duyệt cũng không lưu JD, CV, câu trả lời hay báo cáo.
      </p>
    ),
  },
  {
    title: "Tự xóa trong vòng 24 giờ",
    body: (
      <>
        <p>
          Câu hỏi, câu trả lời đã ẩn thông tin, tiêu chí chấm và báo cáo đều tự xóa trong vòng 24
          giờ. Xem xong, bạn nên lưu báo cáo thành PDF rồi bấm{" "}
          <strong className="font-semibold text-ink">“Xóa dữ liệu của tôi”</strong> ở cuối báo cáo
          để xóa ngay.
        </p>
        <p>
          Số sao và góp ý ngắn được lưu riêng, không gắn với buổi phỏng vấn của bạn, tối đa 90 ngày.
        </p>
      </>
    ),
  },
];

export function PrivacyPage() {
  return (
    <article className="page-x pb-20 pt-10 lg:pt-16">
      <h1 className="max-w-[18ch] text-balance text-[2.25rem] font-bold leading-tight tracking-tight sm:text-[3rem]">
        Dữ liệu của bạn được dùng thế nào
      </h1>
      <div className="mt-12">
        {SECTIONS.map(({ title, body }) => (
          <section
            key={title}
            className="grid gap-x-16 gap-y-3 border-t border-border py-8 lg:grid-cols-[1fr_1.6fr]"
          >
            <h2 className="text-xl font-semibold leading-snug">{title}</h2>
            <div className="max-w-[68ch] space-y-3 text-ink-muted">{body}</div>
          </section>
        ))}
      </div>
      <Link to="/new" className={buttonClass("primary", "mt-4")}>
        Vào phòng phỏng vấn
      </Link>
    </article>
  );
}
