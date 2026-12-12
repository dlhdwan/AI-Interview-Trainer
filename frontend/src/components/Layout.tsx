import type { ReactNode } from "react";
import { Link, NavLink, useLocation } from "react-router-dom";
import { ServiceHoursNotice } from "./ServiceHoursNotice";
import { BrandMark } from "./ui/BrandMark";

interface LayoutProps {
  children: ReactNode;
}

function navLinkClass({ isActive }: { isActive: boolean }): string {
  const base =
    "inline-flex min-h-[44px] items-center rounded-lg px-3 py-2 text-sm font-medium transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2 focus-visible:ring-offset-surface";
  return isActive
    ? `${base} bg-primary-soft text-primary font-semibold`
    : `${base} text-ink-muted hover:bg-surface-subtle hover:text-ink`;
}

export function Layout({ children }: LayoutProps) {
  const location = useLocation();
  const isSessionRoute = location.pathname.startsWith("/s/");

  return (
    <div className="flex min-h-screen flex-col bg-canvas text-ink">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-lg focus:bg-primary focus:px-4 focus:py-2.5 focus:text-sm focus:font-semibold focus:text-white focus:outline-none focus:ring-2 focus:ring-primary focus:ring-offset-2"
      >
        Bỏ qua tới nội dung chính
      </a>

      <header className="sticky top-0 z-20 border-b border-border bg-surface/95 backdrop-blur-sm">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-2.5 sm:px-6">
          <Link
            to="/"
            className="inline-flex min-h-[44px] items-center gap-2.5 rounded-lg pr-2 font-heading text-base font-semibold tracking-tight text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2 focus-visible:ring-offset-surface"
          >
            <BrandMark />
            <span translate="no">AI Interview Trainer</span>
          </Link>

          {isSessionRoute ? (
            <div className="flex items-center gap-3">
              <span className="hidden rounded-full border border-border bg-canvas px-3 py-1 text-xs font-medium text-ink-muted sm:inline-flex">
                Phòng luyện tập
              </span>
              <Link
                to="/privacy"
                className="inline-flex min-h-[44px] items-center rounded-lg px-2.5 text-sm font-medium text-ink-muted transition-colors duration-150 hover:bg-surface-subtle hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2"
              >
                Quyền riêng tư
              </Link>
            </div>
          ) : (
            <nav aria-label="Điều hướng chính" className="flex flex-wrap items-center gap-1">
              <NavLink to="/" end className={navLinkClass}>
                Trang chủ
              </NavLink>
              <NavLink to="/new" className={navLinkClass}>
                Tạo buổi phỏng vấn
              </NavLink>
              <NavLink to="/privacy" className={navLinkClass}>
                Quyền riêng tư
              </NavLink>
            </nav>
          )}
        </div>
      </header>

      <ServiceHoursNotice />

      <main
        id="main-content"
        className="mx-auto w-full max-w-5xl flex-1 px-4 py-6 sm:px-6 sm:py-10"
      >
        {children}
      </main>

      <footer className="border-t border-border bg-surface">
        <div className="mx-auto flex max-w-5xl flex-col gap-2 px-4 py-4 text-xs text-ink-muted sm:flex-row sm:items-center sm:justify-between sm:px-6">
          <p>Phòng luyện phỏng vấn AI/ML — Không lưu CV, không lưu âm thanh, tự xóa trong vòng 24 giờ.</p>
          <Link
            to="/privacy"
            className="inline-flex min-h-[44px] items-center font-medium text-ink underline decoration-border-strong underline-offset-4 transition-colors duration-150 hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2 sm:min-h-0"
          >
            Chính sách quyền riêng tư
          </Link>
        </div>
      </footer>
    </div>
  );
}
