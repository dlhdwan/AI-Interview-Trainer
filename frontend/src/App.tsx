import { BrowserRouter, Link, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { MessageScreen } from "./components/ui/MessageScreen";
import { buttonClass } from "./components/ui/buttonClass";
import { HomePage } from "./pages/HomePage";
import { NewSessionPage } from "./pages/NewSessionPage";
import { PrivacyPage } from "./pages/PrivacyPage";
import { SessionPage } from "./pages/SessionPage";

function NotFoundPage() {
  return (
    <MessageScreen
      title="Không tìm thấy trang"
      actions={
        <Link to="/" className={buttonClass("primary")}>
          Về trang chủ
        </Link>
      }
    >
      Đường dẫn này không tồn tại hoặc đã thay đổi.
    </MessageScreen>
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
