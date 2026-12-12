import { AlertCircle } from "lucide-react";

interface ErrorTextProps {
  id?: string;
  children: string;
  /** Đặt trên nền tối của phòng phỏng vấn. */
  night?: boolean;
}

/** Thông báo lỗi có biểu tượng, đọc ngay bởi trình đọc màn hình. */
export function ErrorText({ id, children, night = false }: ErrorTextProps) {
  return (
    <p
      id={id}
      role="alert"
      className={`flex items-start gap-2.5 rounded-xl px-4 py-3 text-base font-medium ${
        night ? "bg-white text-danger" : "bg-danger-soft text-danger"
      }`}
    >
      <AlertCircle className="mt-1 h-4 w-4 shrink-0" aria-hidden="true" />
      <span className="min-w-0 break-words">{children}</span>
    </p>
  );
}
