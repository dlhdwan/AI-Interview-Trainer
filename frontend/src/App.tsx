import { AlertCircle } from "lucide-react";
import { BrowserRouter, Link, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { HomePage } from "./pages/HomePage";
import { NewSessionPage } from "./pages/NewSessionPage";
import { PrivacyPage } from "./pages/PrivacyPage";
import { SessionPage } from "./pages/SessionPage";

function NotFoundPage() {
  return (
    <section className="mx-auto max-w-xl space-y-4 rounded-2xl border border-border bg-surface p-6 sm:p-8">
      <div className="flex items-start gap-3">
        <AlertCircle className="mt-0.5 h-5 w-5 shrink-0 text-amber-accent" aria-hidden="true" />
        <div className="space-y-1.5">
          <h1 className="font-heading text-xl font-semibold text-ink">Không tìm thấy trang</h1>
          <p className="text-sm leading-relaxed text-ink-muted">
            Đường dẫn bạn truy cập không tồn tại hoặc đã thay đổi.
          </p>
        </div>
      </div>
      <div className="pt-1">
        <Link
          to="/"
          className="inline-flex min-h-[44px] items-center justify-center rounded-xl bg-primary px-5 py-2.5 text-sm font-semibold text-white transition-colors duration-150 hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2"
        >
          Về trang chủ
        </Link>
      </div>
    </section>
  );
}

export function AppRoutes() {
  return (
    <Layout>
      <Routes>
        <Route path="/" element={<HomePage />} />
        <Route path="/new" element={<NewSessionPage />} />
        <Route path="/s/:sessionId" element={<SessionPage />} />
        <Route path="/privacy" element={<PrivacyPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </Layout>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <AppRoutes />
    </BrowserRouter>
  );
}
