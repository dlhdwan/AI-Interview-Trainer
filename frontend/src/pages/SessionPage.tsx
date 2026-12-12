import { AlertCircle, Loader2, RefreshCw } from "lucide-react";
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
import { POLL_INTERVAL_MS } from "../config/limits";
import { useByokStore } from "../store/byokStore";
import { useSessionStore } from "../store/sessionStore";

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
      <section className="mx-auto max-w-xl space-y-4 rounded-2xl border border-danger-border bg-surface p-6 sm:p-8">
        <div className="flex items-start gap-3">
          <AlertCircle className="mt-0.5 h-5 w-5 shrink-0 text-danger" aria-hidden="true" />
          <div className="space-y-1.5">
            <h1 className="font-heading text-xl font-semibold text-ink">
              Không thể truy cập phiên phỏng vấn
            </h1>
            <p className="text-sm leading-relaxed text-ink-muted">{fatalError}</p>
          </div>
        </div>
        <div className="flex flex-wrap gap-3 pt-2">
          <Link
            to="/new"
            className="inline-flex min-h-[44px] items-center justify-center rounded-xl bg-primary px-5 py-2.5 text-sm font-semibold text-white transition-colors duration-150 hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2"
          >
            Tạo phiên phỏng vấn mới
          </Link>
          <button
            type="button"
            onClick={() => void fetchInitialSession()}
            className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-xl border border-border-strong bg-surface px-4 py-2.5 text-sm font-semibold text-ink transition-colors duration-150 hover:bg-surface-subtle focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2"
          >
            <RefreshCw className="h-4 w-4" aria-hidden="true" />
            <span>Thử tải lại</span>
          </button>
        </div>
      </section>
    );
  }

  if (loading || !session || session.session_id !== sessionId) {
    return (
      <section className="mx-auto flex max-w-xl items-center gap-3 rounded-2xl border border-border bg-surface p-6 text-sm text-ink-muted">
        <Loader2 className="h-4 w-4 shrink-0 text-primary motion-safe:animate-spin" aria-hidden="true" />
        <span>Đang tải thông tin phiên phỏng vấn…</span>
      </section>
    );
  }

  if (session.status === "planning") {
    return <PlanningView />;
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
      <section className="mx-auto max-w-xl space-y-4 rounded-2xl border border-danger-border bg-surface p-6 sm:p-8">
        <div className="flex items-start gap-3">
          <AlertCircle className="mt-0.5 h-5 w-5 shrink-0 text-danger" aria-hidden="true" />
          <div className="space-y-1.5">
            <h1 className="font-heading text-lg font-semibold text-ink">Chưa tải được báo cáo</h1>
            <p className="text-sm leading-relaxed text-ink-muted">{reportError}</p>
          </div>
        </div>
        <button
          type="button"
          onClick={() => void fetchReport()}
          className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-xl bg-primary px-5 py-2.5 text-sm font-semibold text-white transition-colors duration-150 hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2"
        >
          <RefreshCw className="h-4 w-4" aria-hidden="true" />
          <span>Tải lại báo cáo</span>
        </button>
      </section>
    );
  }

  return (
    <section className="mx-auto flex max-w-xl items-center gap-3 rounded-2xl border border-border bg-surface p-6 text-sm text-ink-muted">
      <Loader2 className="h-4 w-4 shrink-0 text-primary motion-safe:animate-spin" aria-hidden="true" />
      <span>
        {loadingReport ? "Đang tải báo cáo đánh giá…" : "Đang chuẩn bị hiển thị báo cáo…"}
      </span>
    </section>
  );
}
