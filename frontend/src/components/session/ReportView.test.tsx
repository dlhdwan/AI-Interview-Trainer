import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../../api/client";
import type { EvaluationReport } from "../../api/types";
import { useSessionStore } from "../../store/sessionStore";
import { ReportView } from "./ReportView";

function sampleReport(overrides?: Partial<EvaluationReport>): EvaluationReport {
  return {
    schema_version: 1,
    session_id: "sess_report_1",
    language: "vi",
    overall_score: 7.6,
    group_scores: [
      {
        group: "project",
        nominal_weight: 0.3,
        effective_weight: 0.3,
        score: 8.0,
        topic_ids: ["T1"],
      },
      {
        group: "skills_technical",
        nominal_weight: 0.4,
        effective_weight: 0.4,
        score: 7.5,
        topic_ids: ["T2"],
      },
      {
        group: "jd_gap",
        nominal_weight: 0.15,
        effective_weight: 0.15,
        score: 7.0,
        topic_ids: ["T3"],
      },
      {
        group: "scenario",
        nominal_weight: 0.15,
        effective_weight: 0.15,
        score: 7.5,
        topic_ids: ["T4"],
      },
    ],
    topics: [
      {
        topic_id: "T1",
        name: "Data Leakage trong Pipeline",
        stage: "project_deep_dive",
        group: "project",
        status: "scored",
        provenance: "generated",
        score: 8.0,
        capped_by_critical: false,
        matched_keys: ["Tách tập train/test trước khi chuẩn hóa đặc trưng"],
        missed_key_count: 1,
        triggered_traps: [
          {
            text: "Fit scaler trên toàn bộ tập dữ liệu trước khi chia",
            critical: false,
            self_corrected: true,
            defended_after_probe: false,
          },
        ],
        suspected_stt_errors: ["lo ra -> LoRA"],
      },
    ],
    jd_match: [
      {
        jd_requirement_id: "R1",
        summary: "Hiểu rõ chống rò rỉ dữ liệu và đánh giá mô hình",
        importance: "must",
        status: "strong",
        topic_ids: ["T1"],
        score: 8.0,
      },
    ],
    strengths: ["Nắm vững cách tách dữ liệu tránh rò rỉ"],
    weaknesses: ["Cần giải thích rõ hơn về đánh đổi độ trễ khi suy luận"],
    improvement_plan: ["Ôn lại kỹ thuật lượng tử hóa và đo p95 latency"],
    product_thinking: {
      criteria: [
        {
          criterion: "Gắn chỉ số mô hình với tác động người dùng",
          observed: true,
          turn_id: "turn_3",
          evidence_quote: "Ưu tiên Recall cao để không bỏ sót ca lỗi nghiêm trọng",
        },
      ],
      observed_count: 1,
      summary: "Đã chú ý tới đánh đổi Precision/Recall theo bài toán thực tế.",
    },
    style: {
      feedback: ["Trả lời mạch lạc, nên thêm số liệu đo kiểm cụ thể."],
      star_rewrites: [
        {
          turn_id: "turn_2",
          situation: "Hệ thống tìm kiếm tài liệu gặp tỷ lệ bỏ sót cao.",
          task: "Cải thiện độ phủ truy xuất cho truy vấn tiếng Việt.",
          action: "Kết hợp BM25 với dense embedding theo RRF.",
          result: "Cải thiện rõ rệt chất lượng truy xuất [bổ sung số liệu của bạn].",
        },
      ],
    },
    disclaimer: "Kết quả mang tính luyện tập, không bảo đảm kết quả tuyển dụng thực tế.",
    versions: {
      prompts: { evaluator: "v1" },
      models: { agent1: "gemini-2.5-pro" },
      bank_version: "2026-12-01",
    },
    ...overrides,
  };
}

describe("ReportView", () => {
  beforeEach(() => {
    useSessionStore.getState().resetSession();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("hiển thị đầy đủ báo cáo và tách riêng Product Thinking với ghi chú không cộng điểm", () => {
    render(
      <MemoryRouter>
        <ReportView report={sampleReport()} />
      </MemoryRouter>,
    );

    expect(screen.getByText("7,6")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
      "Cao nhất ở phần dự án, thấp nhất ở phần yêu cầu công việc",
    );
    expect(screen.getByText("Data Leakage trong Pipeline")).toBeInTheDocument();
    expect(screen.getByText(/chưa có người duyệt/i)).toBeInTheDocument();
    expect(screen.getByText(/còn thiếu 1 ý/i)).toBeInTheDocument();
    expect(screen.getByText(/đã tự sửa khi được hỏi lại/i)).toBeInTheDocument();
    expect(screen.getByText(/có thể máy nghe nhầm: lo ra -> LoRA/i)).toBeInTheDocument();

    const ptSection = screen.getByTestId("product-thinking-section");
    expect(within(ptSection).getByText(/không cộng vào điểm kỹ thuật/i)).toBeInTheDocument();
    expect(
      within(ptSection).getByText(/gắn chỉ số mô hình với tác động người dùng/i),
    ).toBeInTheDocument();
  });

  it("hiển thị chuỗi <script> trong dữ liệu dưới dạng text thuần, không thực thi XSS", () => {
    const xssPayload = '<script>alert("xss")</script>';
    const report = sampleReport({
      strengths: [xssPayload],
      product_thinking: {
        criteria: [],
        observed_count: 0,
        summary: `Nhận xét chứa ${xssPayload} để kiểm tra`,
      },
    });

    const { container } = render(
      <MemoryRouter>
        <ReportView report={report} />
      </MemoryRouter>,
    );

    expect(container.querySelectorAll("script")).toHaveLength(0);
    expect(screen.getByText(xssPayload)).toBeInTheDocument();
  });

  it("cho phép gửi đánh giá CSAT 1–5 sao", async () => {
    const sendSpy = vi
      .spyOn(client, "sendFeedback")
      .mockResolvedValueOnce({ session_id: "sess_report_1", status: "done" });
    const user = userEvent.setup();

    render(
      <MemoryRouter>
        <ReportView report={sampleReport()} />
      </MemoryRouter>,
    );

    await user.click(screen.getByRole("button", { name: "5 sao" }));
    await user.type(screen.getByLabelText(/góp ý thêm/i), "Rất hữu ích");
    await user.click(screen.getByRole("button", { name: /gửi đánh giá/i }));

    expect(sendSpy).toHaveBeenCalledWith("sess_report_1", {
      rating: 5,
      comment: "Rất hữu ích",
    });
    expect(screen.getByText(/cảm ơn bạn đã gửi đánh giá ẩn danh/i)).toBeInTheDocument();
  });

  it("lưu PDF: mở hết chủ đề lúc in rồi đóng lại như cũ", async () => {
    const printSpy = vi.fn();
    vi.stubGlobal("print", printSpy);
    const [topic] = sampleReport().topics;
    const report = sampleReport({
      topics: [topic!, { ...topic!, topic_id: "T2", name: "Chủ đề thứ hai" }],
    });
    const user = userEvent.setup();

    const { container } = render(
      <MemoryRouter>
        <ReportView report={report} />
      </MemoryRouter>,
    );
    const openStates = () =>
      Array.from(container.querySelectorAll("details")).map((item) => item.open);

    await user.click(screen.getByRole("button", { name: "Lưu báo cáo PDF" }));
    expect(printSpy).toHaveBeenCalledTimes(1);

    expect(openStates()).toEqual([true, false]);
    window.dispatchEvent(new Event("beforeprint"));
    expect(openStates()).toEqual([true, true]);
    window.dispatchEvent(new Event("afterprint"));
    expect(openStates()).toEqual([true, false]);
    vi.unstubAllGlobals();
  });

  it("chỉ xóa dữ liệu sau khi người dùng xác nhận", async () => {
    const deleteSpy = vi
      .spyOn(client, "deleteSession")
      .mockResolvedValueOnce({ session_id: "sess_report_1", status: "deleted" });
    const user = userEvent.setup();

    render(
      <MemoryRouter>
        <ReportView report={sampleReport()} />
      </MemoryRouter>,
    );

    await user.click(screen.getByRole("button", { name: "Xóa dữ liệu của tôi" }));
    expect(deleteSpy).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Xóa hết" }));
    expect(deleteSpy).toHaveBeenCalledWith("sess_report_1");
  });
});
