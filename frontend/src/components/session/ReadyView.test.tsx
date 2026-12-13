import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { SessionView } from "../../api/types";
import { ReadyView } from "./ReadyView";

function makeReadySession(overrides?: Partial<SessionView>): SessionView {
  return {
    session_id: "sess_ready",
    status: "ready",
    technical_language: "vi",
    hr_language: "en",
    stage: null,
    stage_index: null,
    main_questions_asked: 0,
    max_main_questions: 10,
    started_at: null,
    time_limit_seconds: 1800,
    current_question: null,
    failure_code: null,
    ...overrides,
  };
}

describe("ReadyView", () => {
  it("báo độ dài buổi theo số chủ đề, không dùng chữ câu chính", () => {
    render(<ReadyView session={makeReadySession({ max_main_questions: 8 })} />);

    expect(screen.getByText("Tối đa 8 chủ đề")).toBeInTheDocument();
    expect(screen.queryByText(/câu chính/i)).not.toBeInTheDocument();
  });

  it("hiển thị đúng hai ngôn ngữ mặc định (HR Tiếng Anh, kỹ thuật Tiếng Việt)", () => {
    render(<ReadyView session={makeReadySession({ hr_language: "en", technical_language: "vi" })} />);

    const languageNote = screen.getByText(/phần hr/i);
    expect(languageNote).toHaveTextContent(
      /phần hr.*hỏi bằng tiếng anh; phần kỹ thuật.*hỏi bằng tiếng việt/i,
    );
  });

  it("hiển thị đúng khi đổi ngôn ngữ sang HR Tiếng Việt và kỹ thuật Tiếng Anh", () => {
    render(<ReadyView session={makeReadySession({ hr_language: "vi", technical_language: "en" })} />);

    const languageNote = screen.getByText(/phần hr/i);
    expect(languageNote).toHaveTextContent(
      /phần hr.*hỏi bằng tiếng việt; phần kỹ thuật.*hỏi bằng tiếng anh/i,
    );
  });

  it("hiển thị đúng khi cả hai phần dùng cùng một ngôn ngữ", () => {
    render(<ReadyView session={makeReadySession({ hr_language: "en", technical_language: "en" })} />);

    const languageNote = screen.getByText(/phần hr/i);
    expect(languageNote).toHaveTextContent(
      /phần hr.*hỏi bằng tiếng anh; phần kỹ thuật.*hỏi bằng tiếng anh/i,
    );
  });
});
