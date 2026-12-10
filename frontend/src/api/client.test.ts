import { afterEach, describe, expect, it, vi } from "vitest";
import {
  answerAudio,
  answerText,
  createSession,
  deleteSession,
  finishSession,
  getReport,
  getSession,
  sendFeedback,
  startSession,
} from "./client";
import { ApiError } from "./errors";

function mockJsonResponse(body: unknown, status = 200, headers?: Record<string, string>): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json",
      ...headers,
    },
  });
}

describe("API client", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("createSession gửi multipart với đúng tên trường và consent=true", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(mockJsonResponse({ session_id: "abc123", status: "planning" }, 202));

    const pdfFile = new File(["%PDF-1.4 sample"], "cv.pdf", { type: "application/pdf" });
    const result = await createSession({
      jd: "A".repeat(60),
      cv: pdfFile,
      technicalLanguage: "vi",
      hrLanguage: "en",
      consent: true,
    });

    expect(result).toEqual({ session_id: "abc123", status: "planning" });
    expect(fetchSpy).toHaveBeenCalledTimes(1);

    const [url, init] = fetchSpy.mock.calls[0];
    expect(url).toBe("/api/v1/sessions");
    expect(init?.method).toBe("POST");
    expect(init?.credentials).toBe("same-origin");
    expect(init?.body).toBeInstanceOf(FormData);

    const form = init?.body as FormData;
    expect(form.get("jd")).toBe("A".repeat(60));
    expect(form.get("technical_language")).toBe("vi");
    expect(form.get("hr_language")).toBe("en");
    expect(form.get("consent")).toBe("true");
    expect(form.get("cv")).toBeInstanceOf(File);
    expect(form.has("project_pitch")).toBe(false);
    expect(form.has("skills")).toBe(false);
    expect(Array.from(form.keys()).sort()).toEqual([
      "consent",
      "cv",
      "hr_language",
      "jd",
      "technical_language",
    ]);
  });

  it("createSession gửi đúng hr_language và technical_language khi chọn ngôn ngữ khác mặc định", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(mockJsonResponse({ session_id: "abc456", status: "planning" }, 202));

    const pdfFile = new File(["%PDF-1.4 sample"], "cv.pdf", { type: "application/pdf" });
    await createSession({
      jd: "A".repeat(60),
      cv: pdfFile,
      technicalLanguage: "en",
      hrLanguage: "vi",
      consent: true,
    });

    const [, init] = fetchSpy.mock.calls[0];
    const form = init?.body as FormData;
    expect(form.get("hr_language")).toBe("vi");
    expect(form.get("technical_language")).toBe("en");
  });

  it("answerText gửi JSON với turn_id và text", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      mockJsonResponse({
        transcript: "Xin chào",
        status: "interviewing",
        next: null,
      }),
    );

    await answerText("sess_1", "turn_1", "Xin chào");

    const [url, init] = fetchSpy.mock.calls[0];
    expect(url).toBe("/api/v1/sessions/sess_1/answers");
    expect(init?.method).toBe("POST");
    expect(init?.credentials).toBe("same-origin");
    expect(init?.headers).toEqual({ "Content-Type": "application/json" });
    expect(init?.body).toBe(JSON.stringify({ turn_id: "turn_1", text: "Xin chào" }));
  });

  it("answerAudio gửi body WAV với Content-Type audio/wav và header X-Turn-Id", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      mockJsonResponse({
        transcript: "Hello",
        status: "interviewing",
        next: null,
      }),
    );

    const wav = new Blob([new Uint8Array([82, 73, 70, 70])], { type: "audio/wav" });
    await answerAudio("sess_1", "turn_2", wav);

    const [url, init] = fetchSpy.mock.calls[0];
    expect(url).toBe("/api/v1/sessions/sess_1/answers");
    expect(init?.method).toBe("POST");
    expect(init?.credentials).toBe("same-origin");
    expect(init?.headers).toEqual({
      "Content-Type": "audio/wav",
      "X-Turn-Id": "turn_2",
    });
    expect(init?.body).toBe(wav);
  });

  it("gọi đúng method và URL cho getSession, startSession, finishSession, getReport, sendFeedback, deleteSession", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(mockJsonResponse({ session_id: "s1", status: "ready" }))
      .mockResolvedValueOnce(mockJsonResponse({ turn_id: "t1", stage: "intro_project" }))
      .mockResolvedValueOnce(mockJsonResponse({ session_id: "s1", status: "scoring" }, 202))
      .mockResolvedValueOnce(mockJsonResponse({ session_id: "s1", overall_score: 8.0 }))
      .mockResolvedValueOnce(mockJsonResponse({ session_id: "s1", status: "done" }, 202))
      .mockResolvedValueOnce(mockJsonResponse({ session_id: "s1", status: "deleted" }, 202));

    await getSession("s1");
    await startSession("s1");
    await finishSession("s1");
    await getReport("s1");
    await sendFeedback("s1", { rating: 5, comment: "Tốt" });
    await deleteSession("s1");

    expect(fetchSpy.mock.calls.map(([u, i]) => [u, i?.method])).toEqual([
      ["/api/v1/sessions/s1", "GET"],
      ["/api/v1/sessions/s1/start", "POST"],
      ["/api/v1/sessions/s1/finish", "POST"],
      ["/api/v1/sessions/s1/report", "GET"],
      ["/api/v1/sessions/s1/feedback", "POST"],
      ["/api/v1/sessions/s1", "DELETE"],
    ]);
  });

  it("chuyển body { error: { code, message, details } } và Retry-After thành ApiError", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      mockJsonResponse(
        {
          error: {
            code: "waiting_room_full",
            message: "Hệ thống đang đầy.",
            details: [{ loc: ["body", "jd"], type: "too_short" }],
          },
        },
        503,
        { "Retry-After": "30" },
      ),
    );

    let caught: unknown;
    try {
      await getSession("s1");
    } catch (err) {
      caught = err;
    }

    expect(caught).toBeInstanceOf(ApiError);
    const apiErr = caught as ApiError;
    expect(apiErr.status).toBe(503);
    expect(apiErr.code).toBe("waiting_room_full");
    expect(apiErr.retryAfter).toBe(30);
    expect(apiErr.details).toEqual([{ loc: ["body", "jd"], type: "too_short" }]);
  });
});
