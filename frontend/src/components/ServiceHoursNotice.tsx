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
    <div role="status" className="page-x bg-surface-subtle py-3 text-base text-ink print:hidden">
      <p className="flex items-start gap-2.5">
        <Clock className="mt-1 h-4 w-4 shrink-0" aria-hidden="true" />
        <span>{notice}</span>
      </p>
    </div>
  );
}
