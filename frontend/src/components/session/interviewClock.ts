/** Hàm thuần tính, định dạng thời gian và điều phối đồng bộ khi hết thời gian phỏng vấn. */

import { ApiError } from "../../api/errors";
import type { SessionStatus } from "../../api/types";

export const OVERDUE_SYNC_BUFFER_SECONDS = 2;
export const OVERDUE_SYNC_INTERVAL_MS = 5_000;
export const OVERDUE_SYNC_MAX_DURATION_MS = 120_000;

/** Định dạng số giây không âm thành `MM:SS`. */
export function formatClock(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(totalSeconds));
  const minutes = Math.floor(safe / 60);
  const seconds = safe % 60;
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

/** Tính số giây đã trôi qua kể từ lúc bắt đầu buổi phỏng vấn (dùng khi không giới hạn thời gian). */
export function computeElapsedSeconds(
  startedAt: string | null,
  nowMs: number = Date.now(),
): number | null {
  if (!startedAt) {
    return null;
  }
  const startMs = Date.parse(startedAt);
  if (!Number.isFinite(startMs)) {
    return null;
  }
  return Math.max(0, Math.floor((nowMs - startMs) / 1000));
}

/** Tính số giây còn lại, chặn trong khoảng [0, limitSeconds] (trả null nếu không đặt trần thời gian). */
export function computeRemainingSeconds(
  startedAt: string | null,
  limitSeconds: number | null,
  nowMs: number = Date.now(),
): number | null {
  if (!startedAt || limitSeconds === null) {
    return null;
  }
  const startMs = Date.parse(startedAt);
  if (!Number.isFinite(startMs)) {
    return null;
  }
  const safeLimit = Math.max(0, Math.floor(limitSeconds));
  const elapsed = Math.floor((nowMs - startMs) / 1000);
  return Math.min(safeLimit, Math.max(0, safeLimit - elapsed));
}

/** Tính độ trễ (ms) tới mốc hết giờ + thời gian ân hạn + biên an toàn; null nếu không đặt trần. */
export function computeOverdueSyncDelayMs(
  startedAt: string | null,
  limitSeconds: number | null,
  graceSeconds: number,
  nowMs: number = Date.now(),
  bufferSeconds: number = OVERDUE_SYNC_BUFFER_SECONDS,
): number | null {
  if (!startedAt || limitSeconds === null) {
    return null;
  }
  const startMs = Date.parse(startedAt);
  if (!Number.isFinite(startMs)) {
    return null;
  }
  const safeLimit = Math.max(0, Math.floor(limitSeconds));
  const safeGrace = Math.max(0, Math.floor(graceSeconds));
  const safeBuffer = Math.max(0, Math.floor(bufferSeconds));
  const deadlineMs = startMs + (safeLimit + safeGrace + safeBuffer) * 1000;
  return Math.max(1_000, deadlineMs - nowMs);
}

/** Kiểm tra lỗi đồng bộ phiên có phải lỗi không thể tự phục hồi (401/404/410) hay không. */
export function isFatalSyncError(err: unknown): boolean {
  return err instanceof ApiError && (err.status === 401 || err.status === 404 || err.status === 410);
}

export type OverdueSyncOutcome =
  | { kind: "success"; status: SessionStatus }
  | { kind: "error"; fatal: boolean };

export type OverdueSyncAction = "stop_done" | "stop_fatal" | "stop_timeout" | "retry";

/** Quyết định hành động tiếp theo của vòng poll sau thời gian ân hạn. */
export function decideOverdueSyncAction(params: {
  outcome: OverdueSyncOutcome;
  pollStartedAtMs: number;
  nowMs: number;
  maxDurationMs?: number;
}): OverdueSyncAction {
  const { outcome, pollStartedAtMs, nowMs, maxDurationMs = OVERDUE_SYNC_MAX_DURATION_MS } = params;

  if (outcome.kind === "success") {
    if (outcome.status !== "interviewing") {
      return "stop_done";
    }
    return nowMs - pollStartedAtMs >= maxDurationMs ? "stop_timeout" : "retry";
  }

  if (outcome.fatal) {
    return "stop_fatal";
  }
  return nowMs - pollStartedAtMs >= maxDurationMs ? "stop_timeout" : "retry";
}
