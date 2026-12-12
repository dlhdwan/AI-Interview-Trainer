import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as client from "../api/client";
import { CV_MAX_BYTES, JD_MAX_CHARS } from "../config/limits";
import { useByokStore } from "../store/byokStore";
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

  it("không gửi khi thiếu JD, thiếu CV hoặc chưa tích đồng ý", async () => {
    const createSpy = vi.spyOn(client, "createSession");
    const user = userEvent.setup();

    renderPage();
    await user.click(screen.getByRole("button", { name: /bắt đầu chuẩn bị phỏng vấn/i }));

    expect(createSpy).not.toHaveBeenCalled();
    expect(screen.getByText(/vui lòng nhập mô tả công việc/i)).toBeInTheDocument();
    expect(screen.getByText(/vui lòng tải lên cv/i)).toBeInTheDocument();
    expect(screen.getByText(/cần đồng ý xử lý dữ liệu/i)).toBeInTheDocument();
    expect(screen.queryByLabelText(/project pitch|giới thiệu dự án/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/kỹ năng|skills/i)).not.toBeInTheDocument();
  });

  it("ngoài giờ mở cửa thì báo giờ hoạt động và không gửi", async () => {
    const config = {
      byok_enabled: false,
      server_llm_configured: true,
      server_stt_configured: true,
      time_limit_seconds: null,
      service_hours: { open_hour: 8, close_hour: 24, last_session_minutes: 60 },
    };
    vi.spyOn(client, "getPublicConfig").mockResolvedValue(config);
    vi.spyOn(Date.prototype, "getUTCHours").mockReturnValue(20); // 3h sáng giờ Việt Nam
    const createSpy = vi.spyOn(client, "createSession");
    const user = userEvent.setup();
    useByokStore.getState().setAppConfig(config);

    renderPage();
    await user.click(screen.getByRole("button", { name: /bắt đầu chuẩn bị phỏng vấn/i }));

    expect(createSpy).not.toHaveBeenCalled();
    expect(screen.getByText(/đang ngoài giờ mở cửa/i)).toBeInTheDocument();
    useByokStore.setState({ appConfig: null });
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

  it("chặn CV sai định dạng (.doc, .txt, .png) hoặc lớn hơn 5 MB", () => {
    renderPage();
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

  it("chấp nhận CV định dạng .docx và .tex hợp lệ", () => {
    renderPage();
    const fileInput = screen.getByLabelText(/cv của bạn/i) as HTMLInputElement;

    const docxFile = new File(["fake docx content"], "resume.docx", {
      type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    });
    fireEvent.change(fileInput, { target: { files: [docxFile] } });
    expect(screen.getByText(/đã chọn: resume\.docx/i)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    const texFile = new File(["\\section{Projects}"], "resume.tex", { type: "application/x-tex" });
    fireEvent.change(fileInput, { target: { files: [texFile] } });
    expect(screen.getByText(/đã chọn: resume\.tex/i)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("gửi tạo phiên khi đủ JD, CV hợp lệ và đã tích đồng ý", async () => {
    const createSpy = vi
      .spyOn(client, "createSession")
      .mockResolvedValueOnce({ session_id: "sess_1", status: "planning" });
    const user = userEvent.setup();

    renderPage();
    const jdInput = screen.getByLabelText(/mô tả công việc \(jd\)/i);
    fireEvent.change(jdInput, { target: { value: "J".repeat(60) } });

    const fileInput = screen.getByLabelText(/cv của bạn/i);
    const docxFile = new File(["fake docx content"], "candidate.docx", {
      type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    });
    fireEvent.change(fileInput, { target: { files: [docxFile] } });

    const consentCheckbox = screen.getByRole("checkbox", { name: /tôi đồng ý/i });
    await user.click(consentCheckbox);
    await user.click(screen.getByRole("button", { name: /bắt đầu chuẩn bị phỏng vấn/i }));

    await waitFor(() =>
      expect(screen.getByRole("button", { name: /bắt đầu chuẩn bị phỏng vấn/i })).toBeEnabled(),
    );

    expect(createSpy).toHaveBeenCalledTimes(1);
    expect(createSpy).toHaveBeenCalledWith({
      jd: "J".repeat(60),
      cv: docxFile,
      technicalLanguage: "vi",
      hrLanguage: "en",
      consent: true,
    });
  });

  it("mặc định chọn Tiếng Anh cho phần HR và Tiếng Việt cho phần kỹ thuật", () => {
    renderPage();

    const hrGroup = screen.getByRole("group", { name: /phần hr/i });
    const techGroup = screen.getByRole("group", { name: /phần kỹ thuật/i });

    expect(within(hrGroup).getByRole("radio", { name: /tiếng anh/i })).toBeChecked();
    expect(within(hrGroup).getByRole("radio", { name: /tiếng việt/i })).not.toBeChecked();

    expect(within(techGroup).getByRole("radio", { name: /tiếng việt/i })).toBeChecked();
    expect(within(techGroup).getByRole("radio", { name: /tiếng anh/i })).not.toBeChecked();
  });

  it("đổi HR sang Tiếng Việt và kỹ thuật sang Tiếng Anh rồi gửi createSession đúng ngôn ngữ", async () => {
    const createSpy = vi
      .spyOn(client, "createSession")
      .mockResolvedValueOnce({ session_id: "sess_2", status: "planning" });
    const user = userEvent.setup();

    renderPage();
    const jdInput = screen.getByLabelText(/mô tả công việc \(jd\)/i);
    fireEvent.change(jdInput, { target: { value: "J".repeat(60) } });

    const fileInput = screen.getByLabelText(/cv của bạn/i);
    const docxFile = new File(["fake docx content"], "candidate.docx", {
      type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    });
    fireEvent.change(fileInput, { target: { files: [docxFile] } });

    const hrGroup = screen.getByRole("group", { name: /phần hr/i });
    const techGroup = screen.getByRole("group", { name: /phần kỹ thuật/i });
    const hrViRadio = within(hrGroup).getByRole("radio", { name: /tiếng việt/i });
    const techEnRadio = within(techGroup).getByRole("radio", { name: /tiếng anh/i });

    await user.click(hrViRadio);
    await user.click(techEnRadio);
    expect(hrViRadio).toBeChecked();
    expect(techEnRadio).toBeChecked();

    const consentCheckbox = screen.getByRole("checkbox", { name: /tôi đồng ý/i });
    await user.click(consentCheckbox);
    await user.click(screen.getByRole("button", { name: /bắt đầu chuẩn bị phỏng vấn/i }));

    await waitFor(() =>
      expect(screen.getByRole("button", { name: /bắt đầu chuẩn bị phỏng vấn/i })).toBeEnabled(),
    );

    expect(createSpy).toHaveBeenCalledTimes(1);
    expect(createSpy).toHaveBeenCalledWith({
      jd: "J".repeat(60),
      cv: docxFile,
      hrLanguage: "vi",
      technicalLanguage: "en",
      consent: true,
    });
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
