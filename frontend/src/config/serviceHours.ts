import type { ServiceHours } from "../api/types";

export type ServiceState = "open" | "closing" | "closed";

const VIETNAM_OFFSET_MINUTES = 7 * 60;
const MINUTES_PER_DAY = 24 * 60;

/** Trạng thái mở cửa tại thời điểm `now`, luôn tính theo giờ Việt Nam dù máy người dùng ở múi giờ nào. */
export function serviceStateAt(hours: ServiceHours | null | undefined, now: Date): ServiceState {
  if (!hours) {
    return "open";
  }
  const utcMinutes = now.getUTCHours() * 60 + now.getUTCMinutes();
  const minute = (utcMinutes + VIETNAM_OFFSET_MINUTES) % MINUTES_PER_DAY;
  const close = hours.close_hour * 60;
  if (minute < hours.open_hour * 60 || minute >= close) {
    return "closed";
  }
  return minute >= close - hours.last_session_minutes ? "closing" : "open";
}

/** Câu báo giờ mở cửa; `null` khi đang nhận phiên bình thường. */
export function serviceNoticeVi(hours: ServiceHours | null | undefined, now: Date): string | null {
  const state = serviceStateAt(hours, now);
  if (!hours || state === "open") {
    return null;
  }
  if (state === "closing") {
    return `Web đóng cửa lúc ${hours.close_hour}h nên không nhận buổi phỏng vấn mới nữa. Nếu đang phỏng vấn, bạn hãy làm xong và lưu báo cáo trước ${hours.close_hour}h.`;
  }
  return `Web đang ngoài giờ mở cửa. Giờ hoạt động: ${hours.open_hour}h đến ${hours.close_hour}h mỗi ngày (giờ Việt Nam).`;
}
