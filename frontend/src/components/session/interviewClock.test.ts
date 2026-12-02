import { describe, expect, it } from "vitest";
import { ApiError } from "../../api/errors";
import {
  computeOverdueSyncDelayMs,
  computeRemainingSeconds,
  decideOverdueSyncAction,
  formatClock,
  isFatalSyncError,
  OVERDUE_SYNC_MAX_DURATION_MS,
} from "./interviewClock";

describe("computeRemainingSeconds", () => {
  const startedAt = "2026-12-03T10:00:00.000Z";
  const startMs = Date.parse(startedAt);

  it("chặn trên bằng limitSeconds khi đồng hồ client chậm hơn server", () => {
    const clientBehindMs = startMs - 15_000;
    expect(computeRemainingSeconds(startedAt, 1800, clientBehindMs)).toBe(1800);
  });

  it("tính đúng số giây còn lại và chặn dưới bằng 0 khi hết giờ", () => {
    expect(computeRemainingSeconds(startedAt, 1800, startMs + 65_000)).toBe(1735);
    expect(computeRemainingSeconds(startedAt, 1800, startMs + 1_800_000)).toBe(0);
    expect(computeRemainingSeconds(startedAt, 1800, startMs + 1_900_000)).toBe(0);
  });

  it("trả về null khi startedAt rỗng hoặc không hợp lệ", () => {
    expect(computeRemainingSeconds(null, 1800, startMs)).toBeNull();
    expect(computeRemainingSeconds("not-a-date", 1800, startMs)).toBeNull();
  });

  it("formatClock hiển thị MM:SS ổn định", () => {
    expect(formatClock(1800)).toBe("30:00");
    expect(formatClock(65)).toBe("01:05");
    expect(formatClock(-3)).toBe("00:00");
  });
});

describe("computeOverdueSyncDelayMs", () => {
  const startedAt = "2026-12-03T10:00:00.000Z";
  const startMs = Date.parse(startedAt);

  it("trả về đúng độ trễ tới mốc hết ân hạn cộng biên an toàn", () => {
    const nowMs = startMs + 1_800_000;
    expect(computeOverdueSyncDelayMs(startedAt, 1800, 180, nowMs)).toBe(182_000);
  });

  it("chặn dưới tối thiểu 1000 ms khi đã qua mốc hết ân hạn", () => {
    const pastDeadlineMs = startMs + 2_000_000;
    expect(computeOverdueSyncDelayMs(startedAt, 1800, 180, pastDeadlineMs)).toBe(1_000);
    const nearDeadlineMs = startMs + (1800 + 180 + 2) * 1000 - 400;
    expect(computeOverdueSyncDelayMs(startedAt, 1800, 180, nearDeadlineMs)).toBe(1_000);
  });

  it("trả về null khi startedAt rỗng hoặc không hợp lệ", () => {
    expect(computeOverdueSyncDelayMs(null, 1800, 180, startMs)).toBeNull();
    expect(computeOverdueSyncDelayMs("invalid", 1800, 180, startMs)).toBeNull();
  });
});

describe("isFatalSyncError", () => {
  it("nhận diện 401, 404, 410 là lỗi fatal", () => {
    for (const status of [401, 404, 410]) {
      expect(
        isFatalSyncError(new ApiError({ status, code: "fatal", message: "fatal" })),
      ).toBe(true);
    }
  });

  it("xem lỗi tạm thời và lỗi ngoài ApiError là không fatal", () => {
    for (const status of [0, 409, 429, 500, 502, 503]) {
      expect(
        isFatalSyncError(new ApiError({ status, code: "temp", message: "temp" })),
      ).toBe(false);
    }
    expect(isFatalSyncError(new Error("network"))).toBe(false);
    expect(isFatalSyncError(null)).toBe(false);
    expect(isFatalSyncError("error")).toBe(false);
  });
});

describe("decideOverdueSyncAction", () => {
  const pollStartedAtMs = 1_000_000;

  it("dừng ngay khi server đã chuyển sang trạng thái khác interviewing", () => {
    for (const status of ["scoring", "done", "failed"] as const) {
      expect(
        decideOverdueSyncAction({
          outcome: { kind: "success", status },
          pollStartedAtMs,
          nowMs: pollStartedAtMs + OVERDUE_SYNC_MAX_DURATION_MS + 10_000,
        }),
      ).toBe("stop_done");
    }
  });

  it("tiếp tục thử lại khi vẫn đang interviewing và chưa quá 2 phút", () => {
    expect(
      decideOverdueSyncAction({
        outcome: { kind: "success", status: "interviewing" },
        pollStartedAtMs,
        nowMs: pollStartedAtMs + OVERDUE_SYNC_MAX_DURATION_MS - 1,
      }),
    ).toBe("retry");
  });

  it("dừng timeout khi vẫn đang interviewing và đã đạt ngưỡng 2 phút", () => {
    expect(
      decideOverdueSyncAction({
        outcome: { kind: "success", status: "interviewing" },
        pollStartedAtMs,
        nowMs: pollStartedAtMs + OVERDUE_SYNC_MAX_DURATION_MS,
      }),
    ).toBe("stop_timeout");
  });

  it("dừng ngay khi gặp lỗi fatal dù mới bắt đầu poll", () => {
    expect(
      decideOverdueSyncAction({
        outcome: { kind: "error", fatal: true },
        pollStartedAtMs,
        nowMs: pollStartedAtMs,
      }),
    ).toBe("stop_fatal");
  });

  it("thử lại khi lỗi tạm thời trong giới hạn 2 phút và dừng timeout khi quá hạn", () => {
    expect(
      decideOverdueSyncAction({
        outcome: { kind: "error", fatal: false },
        pollStartedAtMs,
        nowMs: pollStartedAtMs + 30_000,
      }),
    ).toBe("retry");

    expect(
      decideOverdueSyncAction({
        outcome: { kind: "error", fatal: false },
        pollStartedAtMs,
        nowMs: pollStartedAtMs + OVERDUE_SYNC_MAX_DURATION_MS,
      }),
    ).toBe("stop_timeout");
  });
});
