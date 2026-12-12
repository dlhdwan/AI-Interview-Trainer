import type { ReactNode } from "react";

interface MessageScreenProps {
  title: string;
  children: ReactNode;
  actions?: ReactNode;
  /** Báo lỗi: trình đọc màn hình đọc ngay. */
  alert?: boolean;
}

/** Màn hình một thông báo ngắn kèm việc cần làm; lấy màu chữ theo nền sáng hoặc tối của trang. */
export function MessageScreen({ title, children, actions, alert = false }: MessageScreenProps) {
  return (
    <section
      role={alert ? "alert" : undefined}
      className="page-x flex flex-1 flex-col justify-center gap-5 py-16"
    >
      <h1 className="max-w-[22ch] text-balance text-[2rem] font-bold leading-tight tracking-tight sm:text-[2.75rem]">
        {title}
      </h1>
      <p className="max-w-[60ch] break-words text-lg opacity-85">{children}</p>
      {actions ? <div className="mt-2 flex flex-wrap gap-3">{actions}</div> : null}
    </section>
  );
}
