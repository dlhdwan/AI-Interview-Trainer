import { useEffect, useState } from "react";
import { Clock } from "lucide-react";
import { getPublicConfig } from "../api/client";
import { serviceNoticeVi } from "../config/serviceHours";
import { useByokStore } from "../store/byokStore";

const REFRESH_INTERVAL_MS = 30_000;

/** Dải thông báo khi web sắp đóng hoặc đang ngoài giờ mở cửa; trong giờ thì không hiện gì. */
export function ServiceHoursNotice() {
  const appConfig = useByokStore((state) => state.appConfig);
  const setAppConfig = useByokStore((state) => state.setAppConfig);
  const [now, setNow] = useState(() => new Date());

  useEffect(() => {
    if (appConfig !== null) {
      return;
    }
    let active = true;
    void getPublicConfig()
      .then((cfg) => {
        if (active) {
          setAppConfig(cfg);
        }
      })
      .catch(() => {
        // Không tải được cấu hình thì không báo gì; API vẫn tự từ chối ngoài giờ.
      });
    return () => {
      active = false;
    };
  }, [appConfig, setAppConfig]);

  useEffect(() => {
    const timerId = window.setInterval(() => setNow(new Date()), REFRESH_INTERVAL_MS);
    return () => window.clearInterval(timerId);
  }, []);

  const notice = serviceNoticeVi(appConfig?.service_hours, now);
  if (notice === null) {
    return null;
  }
  return (
    <div role="status" className="border-b border-primary-border bg-primary-soft text-sm text-ink">
      <p className="mx-auto flex max-w-5xl items-start gap-2.5 px-4 py-3 leading-relaxed sm:px-6">
        <Clock className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
        <span>{notice}</span>
      </p>
    </div>
  );
}
