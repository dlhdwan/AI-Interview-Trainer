import { beforeEach, describe, expect, it } from "vitest";
import type { AnswerResponse, QuestionView, SessionView } from "../api/types";
import { useSessionStore } from "./sessionStore";

function makeQuestion(turnId: string, mainIndex = 1): QuestionView {
  return {
    turn_id: turnId,
    stage: "intro_project",
    stage_index: 1,
    kind: "main",
    main_question_index: mainIndex,
    question: `Câu hỏi ${turnId}`,
    language: "en",
  };
}

function makeSession(overrides?: Partial<SessionView>): SessionView {
  return {
    session_id: "sess_1",
    status: "interviewing",
    technical_language: "vi",
    hr_language: "en",
    stage: "intro_project",
    stage_index: 1,
    main_questions_asked: 1,
    max_main_questions: 10,
    started_at: "2026-12-03T00:00:00Z",
    time_limit_seconds: 1800,
    current_question: makeQuestion("turn_1"),
    failure_code: null,
    ...overrides,
  };
}

describe("useSessionStore", () => {
  beforeEach(() => {
    useSessionStore.getState().resetSession();
  });

  it("applyAnswerResult cập nhật phiên khi khớp sessionId và đang interviewing", () => {
    const q1 = makeQuestion("turn_1", 1);
    const q2 = makeQuestion("turn_2", 2);
    useSessionStore.getState().setSession(makeSession({ current_question: q1 }));

    const response: AnswerResponse = {
      transcript: "Tôi đã triển khai hệ thống RAG.",
      status: "interviewing",
      next: q2,
    };

    useSessionStore.getState().applyAnswerResult("sess_1", q1, response);

    const state = useSessionStore.getState();
    expect(state.session?.status).toBe("interviewing");
    expect(state.session?.current_question?.turn_id).toBe("turn_2");
    expect(state.transcriptHistory).toHaveLength(1);
    expect(state.transcriptHistory[0].turnId).toBe("turn_1");
  });

  it("applyAnswerResult bỏ qua nếu khác sessionId", () => {
    const q1 = makeQuestion("turn_1", 1);
    const q2 = makeQuestion("turn_2", 2);
    useSessionStore.getState().setSession(makeSession({ session_id: "sess_B", current_question: q1 }));

    useSessionStore.getState().applyAnswerResult("sess_A", q1, {
      transcript: "Câu trả lời cũ",
      status: "interviewing",
      next: q2,
    });

    const state = useSessionStore.getState();
    expect(state.session?.session_id).toBe("sess_B");
    expect(state.session?.current_question?.turn_id).toBe("turn_1");
    expect(state.transcriptHistory).toHaveLength(0);
  });

  it("applyAnswerResult bỏ qua không ghi đè ngược khi phiên không còn interviewing", () => {
    const q1 = makeQuestion("turn_1", 1);
    const q2 = makeQuestion("turn_2", 2);
    useSessionStore.getState().setSession(
      makeSession({
        status: "scoring",
        current_question: null,
      }),
    );

    useSessionStore.getState().applyAnswerResult("sess_1", q1, {
      transcript: "Phản hồi đến trễ",
      status: "interviewing",
      next: q2,
    });

    const state = useSessionStore.getState();
    expect(state.session?.status).toBe("scoring");
    expect(state.session?.current_question).toBeNull();
    expect(state.transcriptHistory).toHaveLength(0);
  });

  it("applyFinishResult chuyển trạng thái ngay khi khớp sessionId và bỏ qua khi khác phiên", () => {
    useSessionStore.getState().setSession(makeSession({ session_id: "sess_1" }));

    useSessionStore.getState().applyFinishResult("sess_other", "scoring");
    expect(useSessionStore.getState().session?.status).toBe("interviewing");

    useSessionStore.getState().applyFinishResult("sess_1", "scoring");
    expect(useSessionStore.getState().session?.status).toBe("scoring");
    expect(useSessionStore.getState().session?.current_question).toBeNull();
  });
});
