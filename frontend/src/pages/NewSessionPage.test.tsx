import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as client from "../api/client";
import { ApiError } from "../api/errors";
import type { PublicAppConfig } from "../api/types";
import { CV_MAX_BYTES, JD_MAX_CHARS } from "../config/limits";
import { useByokStore } from "../store/byokStore";
import { NewSessionPage } from "./NewSessionPage";

const VALID_JD = "J".repeat(60);
const BASE_CONFIG: PublicAppConfig = {
  byok_enabled: false,
  server_llm_configured: true,
  server_stt_configured: true,
  time_limit_seconds: null,
};

function renderPage() {
  return render(
    <MemoryRouter>
      <NewSessionPage />
    </MemoryRouter>,
  );
}

function docxCv(name = "candidate.docx"): File {
  return new File(["fake docx content"], name, {
    type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  });
}

const next = (user: UserEvent) => user.click(screen.getByRole("button", { name: "Tiếp tục" }));
const submit = (user: UserEvent) =>
  user.click(screen.getByRole("button", { name: "Tạo buổi phỏng vấn" }));

async function goToCvStep(user: UserEvent) {
  fireEvent.change(screen.getByLabelText(/mô tả công việc \(jd\)/i), {
    target: { value: VALID_JD },
  });
  await next(user);
}

async function goToLastStep(user: UserEvent, cv = docxCv()) {
  await goToCvStep(user);
  fireEvent.change(screen.getByLabelText(/cv của bạn/i), { target: { files: [cv] } });
  await next(user);
}

describe("NewSessionPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    useByokStore.setState({ appConfig: null, llmApiKey: "", sttApiKey: "" });
  });

  it("giữ người dùng ở bước đang thiếu và chỉ báo lỗi của bước đó", async () => {
    const createSpy = vi.spyOn(client, "createSession");
    const user = userEvent.setup();
    renderPage();

    await next(user);
    expect(screen.getByRole("alert")).toHaveTextContent(/vui lòng nhập mô tả công việc/i);
    expect(screen.getByLabelText(/mô tả công việc \(jd\)/i)).toHaveFocus();

    await goToCvStep(user);
    await next(user);
    expect(screen.getByRole("alert")).toHaveTextContent(/vui lòng tải lên cv/i);

    fireEvent.change(screen.getByLabelText(/cv của bạn/i), { target: { files: [docxCv()] } });
    await next(user);
    await submit(user);
    expect(screen.getByRole("alert")).toHaveTextContent(/cần đồng ý xử lý dữ liệu/i);
    expect(createSpy).not.toHaveBeenCalled();
  });

  it("nhảy thẳng tới bước cuối rồi gửi thì được đưa về bước còn thiếu", async () => {
    const createSpy = vi.spyOn(client, "createSession");
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: /ngôn ngữ/i }));
    await user.click(screen.getByRole("checkbox", { name: /tôi đồng ý/i }));
    await submit(user);

    expect(createSpy).not.toHaveBeenCalled();
    expect(screen.getByLabelText(/mô tả công việc \(jd\)/i)).toHaveFocus();
  });

  it("ngoài giờ mở cửa thì báo giờ hoạt động và không gửi", async () => {
    const config: PublicAppConfig = {
      ...BASE_CONFIG,
      service_hours: { open_hour: 8, close_hour: 24, last_session_minutes: 60 },
    };
    vi.spyOn(client, "getPublicConfig").mockResolvedValue(config);
    vi.spyOn(Date.prototype, "getUTCHours").mockReturnValue(20); // 3h sáng giờ Việt Nam
    const createSpy = vi.spyOn(client, "createSession");
    const user = userEvent.setup();
    useByokStore.getState().setAppConfig(config);

    renderPage();
    await goToLastStep(user);
    await submit(user);

    expect(createSpy).not.toHaveBeenCalled();
    expect(screen.getByText(/đang ngoài giờ mở cửa/i)).toBeInTheDocument();
  });

  it("báo lỗi khi JD quá ngắn hoặc quá dài", async () => {
    const user = userEvent.setup();
    renderPage();
    const jdInput = screen.getByLabelText(/mô tả công việc \(jd\)/i);

    await user.type(jdInput, "Quá ngắn");
    await next(user);
    expect(screen.getByText(/jd quá ngắn/i)).toBeInTheDocument();

    fireEvent.change(jdInput, { target: { value: "A".repeat(JD_MAX_CHARS + 10) } });
    await next(user);
    expect(screen.getByText(/jd quá dài/i)).toBeInTheDocument();
  });

  it("chặn CV sai định dạng (.doc, .txt, .png) hoặc lớn hơn 5 MB", async () => {
    const user = userEvent.setup();
    renderPage();
    await goToCvStep(user);
    const fileInput = screen.getByLabelText(/cv của bạn/i) as HTMLInputElement;
    expect(fileInput.accept).toBe(".pdf,.docx,.tex");

    const docFile = new File(["legacy doc"], "old.doc", { type: "application/msword" });
    fireEvent.change(fileInput, { target: { files: [docFile] } });
    expect(screen.getByText(/word \.doc đời cũ/i)).toBeInTheDocument();

    const txtFile = new File(["hello"], "notes.txt", { type: "text/plain" });
    fireEvent.change(fileInput, { target: { files: [txtFile] } });
    expect(screen.getByText(/chỉ chấp nhận cv định dạng pdf/i)).toBeInTheDocument();

    const pngFile = new File(["fake png"], "scan.png", { type: "image/png" });
    fireEvent.change(fileInput, { target: { files: [pngFile] } });
    expect(screen.getByText(/chỉ chấp nhận cv định dạng pdf/i)).toBeInTheDocument();

    const oversizedPdf = new File([new Uint8Array(CV_MAX_BYTES + 1)], "cv.pdf", {
      type: "application/pdf",
    });
    fireEvent.change(fileInput, { target: { files: [oversizedPdf] } });
    expect(screen.getByText(/vượt quá dung lượng tối đa 5 mb/i)).toBeInTheDocument();
  });

  it("nhận CV .docx khi chọn tệp, .tex khi kéo thả, và bỏ được tệp", async () => {
    const user = userEvent.setup();
    renderPage();
    await goToCvStep(user);

    fireEvent.change(screen.getByLabelText(/cv của bạn/i), {
      target: { files: [docxCv("resume.docx")] },
    });
    expect(screen.getByText("resume.docx")).toBeInTheDocument();

    const texFile = new File(["\\section{Projects}"], "resume.tex", { type: "application/x-tex" });
    fireEvent.drop(screen.getByText("Kéo CV vào đây"), { dataTransfer: { files: [texFile] } });
    expect(screen.getByText("resume.tex")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Bỏ tệp này" }));
    expect(screen.queryByText("resume.tex")).not.toBeInTheDocument();
  });

  it("gửi tạo phiên với ngôn ngữ mặc định HR Tiếng Anh, kỹ thuật Tiếng Việt", async () => {
    const createSpy = vi
      .spyOn(client, "createSession")
      .mockResolvedValueOnce({ session_id: "sess_1", status: "planning" });
    const user = userEvent.setup();
    const cv = docxCv();

    renderPage();
    await goToLastStep(user, cv);
    const hrGroup = screen.getByRole("group", { name: /giới thiệu và tình huống/i });
    const techGroup = screen.getByRole("group", { name: /phần kỹ thuật/i });
    expect(within(hrGroup).getByRole("radio", { name: /tiếng anh/i })).toBeChecked();
    expect(within(techGroup).getByRole("radio", { name: /tiếng việt/i })).toBeChecked();

    await user.click(screen.getByRole("checkbox", { name: /tôi đồng ý/i }));
    await submit(user);

    await waitFor(() => expect(createSpy).toHaveBeenCalledTimes(1));
    expect(createSpy).toHaveBeenCalledWith({
      jd: VALID_JD,
      cv,
      technicalLanguage: "vi",
      hrLanguage: "en",
      consent: true,
    });
  });

  it("đổi ngôn ngữ hai phần rồi gửi đúng lựa chọn, kể cả sau khi quay lại bước trước", async () => {
    const createSpy = vi
      .spyOn(client, "createSession")
      .mockResolvedValueOnce({ session_id: "sess_2", status: "planning" });
    const user = userEvent.setup();

    renderPage();
    await goToLastStep(user);
    const hrGroup = screen.getByRole("group", { name: /giới thiệu và tình huống/i });
    const techGroup = screen.getByRole("group", { name: /phần kỹ thuật/i });
    await user.click(within(hrGroup).getByRole("radio", { name: /tiếng việt/i }));
    await user.click(within(techGroup).getByRole("radio", { name: /tiếng anh/i }));
    await user.click(screen.getByRole("checkbox", { name: /tôi đồng ý/i }));

    await user.click(screen.getByRole("button", { name: "Quay lại" }));
    expect(screen.getByText("candidate.docx")).toBeInTheDocument();
    await next(user);
    await submit(user);

    await waitFor(() => expect(createSpy).toHaveBeenCalledTimes(1));
    expect(createSpy).toHaveBeenCalledWith(
      expect.objectContaining({ hrLanguage: "vi", technicalLanguage: "en", consent: true }),
    );
  });

  it("CV bị server từ chối thì quay về bước CV kèm lý do", async () => {
    vi.spyOn(client, "createSession").mockRejectedValueOnce(
      new ApiError({ status: 422, code: "cv_no_projects", message: "no projects" }),
    );
    const user = userEvent.setup();

    renderPage();
    await goToLastStep(user);
    await user.click(screen.getByRole("checkbox", { name: /tôi đồng ý/i }));
    await submit(user);

    expect(await screen.findByRole("heading", { name: /gửi cv có phần dự án/i })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(/dự án/i);
  });

  it("khi bật BYOK thì bắt buộc khóa Gemini và gửi kèm khóa đã nhập", async () => {
    const config: PublicAppConfig = { ...BASE_CONFIG, byok_enabled: true };
    vi.spyOn(client, "getPublicConfig").mockResolvedValue(config);
    useByokStore.getState().setAppConfig(config);
    const createSpy = vi
      .spyOn(client, "createSession")
      .mockResolvedValueOnce({ session_id: "sess_3", status: "planning" });
    const user = userEvent.setup();

    renderPage();
    await goToLastStep(user);
    await user.click(screen.getByRole("checkbox", { name: /tôi đồng ý/i }));
    await submit(user);
    expect(createSpy).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent(/khóa api gemini/i);

    const geminiInput = screen.getByLabelText(/^khóa gemini/i);
    expect(geminiInput).toHaveFocus();
    expect(geminiInput).toHaveAttribute("type", "password");
    await user.type(geminiInput, "fake-gemini-key");
    await submit(user);

    await waitFor(() => expect(createSpy).toHaveBeenCalledTimes(1));
    expect(createSpy).toHaveBeenCalledWith(
      expect.objectContaining({ llmApiKey: "fake-gemini-key" }),
    );
  });

  it("chọn mẫu sẽ điền nội dung vào ô JD", async () => {
    const user = userEvent.setup();
    renderPage();

    const sample = screen.getByRole("button", { name: "AI/ML Engineer Intern" });
    await user.click(sample);

    expect(sample).toHaveAttribute("aria-pressed", "true");
    const jdInput = screen.getByLabelText(/mô tả công việc \(jd\)/i) as HTMLTextAreaElement;
    expect(jdInput.value.length).toBeGreaterThanOrEqual(600);
    expect(jdInput.value).toContain("AI/ML Engineer Intern");
  });
});
