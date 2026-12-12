import { describe, expect, it } from "vitest";
import type { ServiceHours } from "../api/types";
import { serviceNoticeVi, serviceStateAt } from "./serviceHours";

const HOURS: ServiceHours = { open_hour: 8, close_hour: 24, last_session_minutes: 60 };

/** Giờ Việt Nam (UTC+7) trong ngày 14/12/2026. */
function vn(time: string): Date {
  return new Date(`2026-12-14T${time}:00+07:00`);
}

describe("serviceStateAt", () => {
  it.each([
    ["00:00", "closed"],
    ["07:59", "closed"],
    ["08:00", "open"],
    ["22:59", "open"],
    ["23:00", "closing"],
    ["23:59", "closing"],
  ])("lúc %s là %s", (time, expected) => {
    expect(serviceStateAt(HOURS, vn(time))).toBe(expected);
  });

  it("không cấu hình giờ thì luôn mở", () => {
    expect(serviceStateAt(null, vn("03:00"))).toBe("open");
    expect(serviceStateAt(undefined, vn("03:00"))).toBe("open");
  });
});

describe("serviceNoticeVi", () => {
  it("chỉ báo khi sắp đóng hoặc đã đóng cửa", () => {
    expect(serviceNoticeVi(HOURS, vn("12:00"))).toBeNull();
    expect(serviceNoticeVi(HOURS, vn("23:30"))).toMatch(/không nhận buổi phỏng vấn mới/);
    expect(serviceNoticeVi(HOURS, vn("02:00"))).toMatch(/8h đến 24h/);
  });
});
