import type { ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { useSessionStore } from "../store/sessionStore";
import { ServiceHoursNotice } from "./ServiceHoursNotice";
import { BrandMark } from "./ui/BrandMark";

interface LayoutProps {
  children: ReactNode;
}

/**
 * Khung chung. Trang ngoài nền trắng; trang phiên nền tối như bước vào phòng phỏng vấn,
 * tới khi có báo cáo thì sáng trở lại.
 */
export function Layout({ children }: LayoutProps) {
  const { pathname } = useLocation();
  const status = useSessionStore((state) =>
    state.session && pathname === `/s/${state.session.session_id}` ? state.session.status : null,
  );
  const night = pathname.startsWith("/s/") && status !== "done" && status !== "failed";
  // Lúc đang phỏng vấn, màn hình tự có thanh tiến độ riêng nên bỏ thanh điều hướng.
  const inRoom = status === "interviewing";

  return (
    <div
      className={`flex min-h-[100dvh] flex-col text-base leading-relaxed sm:text-[1.0625rem] ${
        night ? "bg-night text-white" : "bg-surface text-ink"
      }`}
    >
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-[10px] focus:bg-primary focus:px-5 focus:py-3 focus:font-semibold focus:text-white focus:outline focus:outline-[3px] focus:outline-offset-[3px] focus:outline-primary-line"
      >
        Bỏ qua tới nội dung chính
      </a>

      <ServiceHoursNotice />

      {inRoom ? null : (
        <header className="page-x flex flex-wrap items-center justify-between gap-x-2 gap-y-1 py-3.5 print:hidden">
          <Link
            to="/"
            className="inline-flex min-h-[44px] items-center gap-2 rounded font-bold tracking-tight sm:gap-2.5 sm:text-lg focus-ring"
          >
            <BrandMark />
            <span translate="no">AI Interview Trainer</span>
          </Link>
          <Link
            to="/privacy"
            className="inline-flex min-h-[44px] items-center rounded text-base font-medium underline-offset-4 hover:underline focus-ring"
          >
            Quyền riêng tư
          </Link>
        </header>
      )}

      <main id="main-content" className="page-main flex w-full flex-1 flex-col">
        {children}
      </main>
    </div>
  );
}
