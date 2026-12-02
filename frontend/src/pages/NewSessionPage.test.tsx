import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as client from "../api/client";
import { CV_MAX_BYTES, JD_MAX_CHARS } from "../config/limits";
import { NewSessionPage } from "./NewSessionPage";

function renderPage() {
  return render(
    <MemoryRouter>
      <NewSessionPage />
    </MemoryRouter>,
  );
}

describe("NewSessionPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("không gửi khi thiếu JD, thiếu Project Pitch hoặc chưa tích đồng ý", async () => {
    const createSpy = vi.spyOn(client, "createSession");
    const user = userEvent.setup();

    renderPage();
    await user.click(screen.getByRole("button", { name: /bắt đầu chuẩn bị phỏng vấn/i }));

    expect(createSpy).not.toHaveBeenCalled();
    expect(screen.getByText(/vui lòng nhập mô tả công việc/i)).toBeInTheDocument();
    expect(screen.getByText(/vui lòng nhập phần giới thiệu dự án/i)).toBeInTheDocument();
    expect(screen.getByText(/cần đồng ý xử lý dữ liệu/i)).toBeInTheDocument();
  });

  it("báo lỗi khi JD quá ngắn hoặc quá dài", async () => {
    const createSpy = vi.spyOn(client, "createSession");
    const user = userEvent.setup();

    renderPage();
    const jdInput = screen.getByLabelText(/mô tả công việc \(jd\)/i);
    await user.type(jdInput, "Quá ngắn");
    await user.click(screen.getByRole("button", { name: /bắt đầu chuẩn bị phỏng vấn/i }));

    expect(createSpy).not.toHaveBeenCalled();
    expect(screen.getByText(/jd quá ngắn/i)).toBeInTheDocument();

    fireEvent.change(jdInput, { target: { value: "A".repeat(JD_MAX_CHARS + 10) } });
    await user.click(screen.getByRole("button", { name: /bắt đầu chuẩn bị phỏng vấn/i }));
    expect(screen.getByText(/jd quá dài/i)).toBeInTheDocument();
  });

  it("chặn CV không phải PDF hoặc lớn hơn 5 MB", async () => {
    renderPage();
    const fileInput = screen.getByLabelText(/tải cv pdf/i) as HTMLInputElement;

    const txtFile = new File(["hello"], "notes.txt", { type: "text/plain" });
    fireEvent.change(fileInput, { target: { files: [txtFile] } });
    expect(screen.getByText(/chỉ chấp nhận tệp cv định dạng pdf/i)).toBeInTheDocument();

    const oversizedPdf = new File([new Uint8Array(CV_MAX_BYTES + 1)], "cv.pdf", {
      type: "application/pdf",
    });
    fireEvent.change(fileInput, { target: { files: [oversizedPdf] } });
    expect(screen.getByText(/vượt quá dung lượng tối đa 5 mb/i)).toBeInTheDocument();
  });

  it("chọn JD mẫu sẽ điền nội dung vào ô JD", async () => {
    const user = userEvent.setup();
    renderPage();

    const select = screen.getByLabelText(/chọn jd mẫu/i);
    await user.selectOptions(select, "ml-engineer");

    const jdInput = screen.getByLabelText(/mô tả công việc \(jd\)/i) as HTMLTextAreaElement;
    expect(jdInput.value.length).toBeGreaterThanOrEqual(600);
    expect(jdInput.value).toContain("AI/ML Engineer Intern");
  });
});
