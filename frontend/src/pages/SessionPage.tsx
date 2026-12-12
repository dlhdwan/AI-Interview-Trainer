import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { getPublicConfig, getReport, getSession } from "../api/client";
import { ApiError, errorMessageVi } from "../api/errors";
import { FailedView } from "../components/session/FailedView";
import { InterviewView } from "../components/session/InterviewView";
import { PlanningView } from "../components/session/PlanningView";
import { ReadyView } from "../components/session/ReadyView";
import { ReportView } from "../components/session/ReportView";
import { ScoringView } from "../components/session/ScoringView";
import { MessageScreen } from "../components/ui/MessageScreen";
import { buttonClass } from "../components/ui/buttonClass";
import { POLL_INTERVAL_MS } from "../config/limits";
import { useByokStore } from "../store/byokStore";
import { useSessionStore } from "../store/sessionStore";

function LoadingText({ children }: { children: string }) {
  return (
    <p role="status" className="page-x flex flex-1 items-center py-16 text-xl font-semibold">
      {children}
    </p>
  );
}

export function SessionPage() {
  const { sessionId } = useParams<{ sessionId: string }>();

  const session = useSessionStore((state) => state.session);
  const report = useSessionStore((state) => state.report);
  const setSession = useSessionStore((state) => state.setSession);
  const setReport = useSessionStore((state) => state.setReport);
  const appConfig = useByokStore((state) => state.appConfig);
  const setAppConfig = useByokStore((state) => state.setAppConfig);

  const [loading, setLoading] = useState(true);
  const [fatalError, setFatalError] = useState<string | null>(null);
  const [reportError, setReportError] = useState<string | null>(null);
  const [loadingReport, setLoadingReport] = useState(false);

  const mountedRef = useRef(true);
  const initialReqRef = useRef(0);
  const reportReqRef = useRef(0);

  useEffect(() => {
    mountedRef.current = true;
    if (appConfig === null) {
      void getPublicConfig()
        .then((cfg) => {
          if (mountedRef.current) {
            setAppConfig(cfg);
          }
        })
        .catch(() => {
          // Không chặn hiển thị phiên nếu `/config` chưa phản hồi.
        });
    }
    return () => {
      mountedRef.current = false;
    };
  }, [appConfig, setAppConfig]);

  const fetchInitialSession = useCallback(
    async (isCancelled?: () => boolean) => {
      if (!sessionId) {
        setFatalError("Mã phiên phỏng vấn không hợp lệ.");
        setLoading(false);
        return;
      }
      const reqId = ++initialReqRef.current;
      setLoading(true);
      setFatalError(null);
      try {
        const view = await getSession(sessionId);
        if (isCancelled?.() || !mountedRef.current || reqId !== initialReqRef.current) {
          return;
        }
        setSession(view);
      } catch (err) {
        if (isCancelled?.() || !mountedRef.current || reqId !== initialReqRef.current) {
          return;
        }
        setFatalError(errorMessageVi(err));
      } finally {
        if (!isCancelled?.() && mountedRef.current && reqId === initialReqRef.current) {
          setLoading(false);
        }
      }
    },
    [sessionId, setSession],
  );

  useEffect(() => {
    setReportError(null);
    setLoadingReport(false);
    let cancelled = false;
    void fetchInitialSession(() => cancelled);
    return () => {
      cancelled = true;
      initialReqRef.current += 1;
    };
  }, [fetchInitialSession]);

  // Poll trạng thái mỗi 2.5 giây bằng setTimeout nối tiếp khi đang planning/scoring; dừng khi lỗi fatal hoặc rời trang.
  const status = session?.session_id === sessionId ? session?.status : undefined;
  const hasFatalError = fatalError !== null;
  useEffect(() => {
    if (!sessionId || hasFatalError || (status !== "planning" && status !== "scoring")) {
      return;
    }
    let cancelled = false;
    let timerId: number | null = null;

    const pollOnce = async () => {
      try {
        const view = await getSession(sessionId);
        if (cancelled || !mountedRef.current) {
          return;
        }
        setSession(view);
        if (view.status !== "planning" && view.status !== "scoring") {
          return;
        }
      } catch (err) {
        if (cancelled || !mountedRef.current) {
          return;
        }
        // Ngoài giờ mở cửa thì dừng hẳn: tab để qua đêm không được gọi API liên tục.
        if (
          err instanceof ApiError &&
          ([401, 404, 410].includes(err.status) || err.code === "service_closed")
        ) {
          cancelled = true;
          setFatalError(errorMessageVi(err));
          return;
        }
      }
      if (!cancelled && mountedRef.current) {
        timerId = window.setTimeout(() => {
          void pollOnce();
        }, POLL_INTERVAL_MS);
      }
    };

    timerId = window.setTimeout(() => {
      void pollOnce();
    }, POLL_INTERVAL_MS);

    return () => {
      cancelled = true;
      if (timerId !== null) {
        window.clearTimeout(timerId);
      }
    };
  }, [sessionId, status, hasFatalError, setSession]);

  const fetchReport = useCallback(
    async (isCancelled?: () => boolean) => {
      if (!sessionId) {
        return;
      }
      const reqId = ++reportReqRef.current;
      setLoadingReport(true);
      setReportError(null);
      try {
        const data = await getReport(sessionId);
        if (isCancelled?.() || !mountedRef.current || reqId !== reportReqRef.current) {
          return;
        }
        setReport(data);
      } catch (err) {
        if (isCancelled?.() || !mountedRef.current || reqId !== reportReqRef.current) {
          return;
        }
        setReportError(errorMessageVi(err));
      } finally {
        if (!isCancelled?.() && mountedRef.current && reqId === reportReqRef.current) {
          setLoadingReport(false);
        }
      }
    },
    [sessionId, setReport],
  );

  useEffect(() => {
    if (status !== "done" || (report && report.session_id === sessionId)) {
      return;
    }
    let cancelled = false;
    void fetchReport(() => cancelled);
    return () => {
      cancelled = true;
      reportReqRef.current += 1;
    };
  }, [status, report, sessionId, fetchReport]);

  if (fatalError) {
    return (
      <MessageScreen
        alert
        title="Không mở được buổi phỏng vấn này"
        actions={
          <>
            <Link to="/new" className={buttonClass("primary")}>
              Tạo buổi mới
            </Link>
            <button
              type="button"
              onClick={() => void fetchInitialSession()}
              className={buttonClass("secondary")}
            >
              Thử tải lại
            </button>
          </>
        }
      >
        {fatalError}
      </MessageScreen>
    );
  }

  if (loading || !session || session.session_id !== sessionId) {
    return <LoadingText>Đang mở phòng phỏng vấn…</LoadingText>;
  }

  if (session.status === "planning") {
    return <PlanningView hrLanguage={session.hr_language} />;
  }

  if (session.status === "ready") {
    return <ReadyView session={session} />;
  }

  if (session.status === "interviewing") {
    return <InterviewView session={session} />;
  }

  if (session.status === "scoring") {
    return <ScoringView />;
  }

  if (session.status === "failed") {
    return <FailedView failureCode={session.failure_code} />;
  }

  // Trạng thái "done"
  if (report && report.session_id === sessionId) {
    return <ReportView report={report} />;
  }

  if (reportError) {
    return (
      <MessageScreen
        alert
        title="Chưa tải được báo cáo"
        actions={
          <button type="button" onClick={() => void fetchReport()} className={buttonClass("primary")}>
            Tải lại báo cáo
          </button>
        }
      >
        {reportError}
      </MessageScreen>
    );
  }

  return (
    <LoadingText>
      {loadingReport ? "Đang tải báo cáo…" : "Đang chuẩn bị hiển thị báo cáo…"}
    </LoadingText>
  );
}
