import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../../api/client";
import type { QuestionView, SessionView } from "../../api/types";
import { useByokStore } from "../../store/byokStore";
import { useSessionStore } from "../../store/sessionStore";
import { InterviewView } from "./InterviewView";

const recorder = vi.hoisted(() => ({
  isRecording: false,
  isStarting: false,
  level: 0.5,
  start: vi.fn(),
  stop: vi.fn(),
  cancel: vi.fn(),
}));

vi.mock("../../audio/recorder", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../audio/recorder")>()),
  AudioRecorder: vi.fn(() => recorder),
}));

function question(overrides?: Partial<QuestionView>): QuestionView {
  return {
    turn_id: "turn_1",
    stage: "technical",
    stage_index: 4,
    kind: "main",
    main_question_index: 5,
    question: "Precision và recall khác nhau thế nào?",
    language: "vi",
    ...overrides,
  };
}

const SESSION: SessionView = {
  session_id: "sess_room",
  status: "interviewing",
  technical_language: "vi",
  hr_language: "en",
  stage: "technical",
  stage_index: 4,
  main_questions_asked: 5,
  max_main_questions: 10,
  started_at: new Date().toISOString(),
  time_limit_seconds: null,
  current_question: question(),
  failure_code: null,
};

/** Nối store như SessionPage để câu hỏi tiếp theo hiện ra sau khi gửi. */
function Room() {
  const session = useSessionStore((state) => state.session);
  return session ? <InterviewView session={session} /> : null;
}

const micButton = () => screen.getByRole("button", { name: /bắt đầu trả lời bằng giọng nói/i });

describe("InterviewView", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    recorder.isRecording = false;
    recorder.start.mockReset().mockImplementation(async () => {
      recorder.isRecording = true;
      return true;
    });
    recorder.stop.mockReset().mockImplementation(async () => {
      recorder.isRecording = false;
      return { blob: new Blob(["wav"], { type: "audio/wav" }), durationSeconds: 12 };
    });
    recorder.cancel.mockReset().mockImplementation(async () => {
      recorder.isRecording = false;
    });
    useByokStore.setState({ appConfig: null, llmApiKey: "", sttApiKey: "" });
    useSessionStore.getState().resetSession();
    useSessionStore.getState().setSession(SESSION);
  });

  it("gửi ngay khi đang ghi: dừng micro, gửi âm thanh rồi hiện câu hỏi thêm", async () => {
    const answerSpy = vi.spyOn(client, "answerAudio").mockResolvedValueOnce({
      transcript: "Precision là tỉ lệ dự đoán đúng",
      status: "interviewing",
      next: question({ turn_id: "turn_2", kind: "probe", question: "Vậy khi nào ưu tiên recall?" }),
    });
    const user = userEvent.setup();
    render(<Room />);

    await user.click(micButton());
    expect(await screen.findByText(/đang nghe, 0:00 trên 2:30/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Gửi câu trả lời" }));

    const nextQuestion = await screen.findByRole("heading", { name: /khi nào ưu tiên recall/i });
    expect(nextQuestion).toHaveFocus();
    expect(answerSpy).toHaveBeenCalledWith("sess_room", "turn_1", expect.any(Blob));
    expect(screen.getByText(/bạn vừa nói: “precision là tỉ lệ dự đoán đúng”/i)).toBeInTheDocument();
    expect(screen.getByText(/câu hỏi thêm cho câu chính 5/i)).toBeInTheDocument();
  });

  it("ghi lại thì bỏ đoạn cũ và mở micro lần nữa, không gửi gì", async () => {
    const answerSpy = vi.spyOn(client, "answerAudio");
    const user = userEvent.setup();
    render(<Room />);

    await user.click(micButton());
    await user.click(await screen.findByRole("button", { name: "Ghi lại" }));

    await waitFor(() => expect(recorder.start).toHaveBeenCalledTimes(2));
    expect(recorder.cancel).toHaveBeenCalledTimes(1);
    expect(answerSpy).not.toHaveBeenCalled();
  });

  it("gửi lỗi thì giữ đoạn vừa ghi để gửi lại", async () => {
    const answerSpy = vi.spyOn(client, "answerAudio").mockRejectedValue(new TypeError("network"));
    const user = userEvent.setup();
    render(<Room />);

    await user.click(micButton());
    await user.click(await screen.findByRole("button", { name: "Gửi câu trả lời" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByText(/đã thu 0:12/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Gửi câu trả lời" }));
    await waitFor(() => expect(answerSpy).toHaveBeenCalledTimes(2));
    expect(recorder.stop).toHaveBeenCalledTimes(1);
  });

  it("đoạn ghi dưới 1 giây thì không gửi", async () => {
    recorder.stop.mockImplementation(async () => {
      recorder.isRecording = false;
      return { blob: new Blob(["wav"]), durationSeconds: 0.4 };
    });
    const answerSpy = vi.spyOn(client, "answerAudio");
    const user = userEvent.setup();
    render(<Room />);

    await user.click(micButton());
    await user.click(await screen.findByRole("button", { name: "Gửi câu trả lời" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/ngắn hơn 1 giây/i);
    expect(answerSpy).not.toHaveBeenCalled();
    expect(micButton()).toBeInTheDocument();
  });

  it("chuyển sang gõ chữ lúc đang ghi thì tắt micro", async () => {
    const user = userEvent.setup();
    render(<Room />);

    await user.click(micButton());
    await user.click(await screen.findByRole("button", { name: "Gõ câu trả lời" }));

    expect(recorder.cancel).toHaveBeenCalledTimes(1);
    expect(await screen.findByLabelText(/câu trả lời của bạn/i)).toBeInTheDocument();
  });

  it("BYOK thiếu khóa Groq thì mở sẵn ô gõ chữ, nhập khóa xong mới hiện micro", async () => {
    useByokStore.setState({
      appConfig: {
        byok_enabled: true,
        server_llm_configured: false,
        server_stt_configured: false,
        time_limit_seconds: null,
      },
    });
    const user = userEvent.setup();
    render(<Room />);

    expect(screen.getByLabelText(/câu trả lời của bạn/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Trả lời bằng giọng nói" }));
    await user.type(screen.getByLabelText(/khóa groq/i), "fake-groq-key");
    await user.click(screen.getByRole("button", { name: "Dùng khóa này" }));
    expect(micButton()).toBeInTheDocument();
  });

  it("kết thúc sớm phải qua bước xác nhận", async () => {
    const finishSpy = vi
      .spyOn(client, "finishSession")
      .mockResolvedValueOnce({ session_id: "sess_room", status: "scoring" });
    vi.spyOn(client, "getSession").mockResolvedValueOnce({ ...SESSION, status: "scoring" });
    const user = userEvent.setup();
    render(<Room />);

    await user.click(screen.getByRole("button", { name: "Kết thúc sớm" }));
    expect(finishSpy).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Kết thúc" }));
    await waitFor(() => expect(finishSpy).toHaveBeenCalledWith("sess_room"));
  });
});
