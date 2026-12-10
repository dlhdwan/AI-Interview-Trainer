import { describe, expect, it } from "vitest";
import { ApiError, errorMessageVi, failureMessageVi, parseRetryAfter } from "./errors";

describe("parseRetryAfter", () => {
  it("trả về số giây hợp lệ hoặc undefined", () => {
    expect(parseRetryAfter("30")).toBe(30);
    expect(parseRetryAfter(" 12.5 ")).toBe(12.5);
    expect(parseRetryAfter(null)).toBeUndefined();
    expect(parseRetryAfter("Wed, 21 Oct 2015 07:28:00 GMT")).toBeUndefined();
    expect(parseRetryAfter("-5")).toBeUndefined();
  });
});

describe("errorMessageVi", () => {
  it("đổi các mã HTTP chính sang thông báo tiếng Việt dễ hiểu", () => {
    const cases: Array<[ApiError, string]> = [
      [new ApiError({ status: 0, code: "network_error", message: "" }), "Mất kết nối"],
      [new ApiError({ status: 401, code: "session_unauthorized", message: "" }), "hết hạn"],
      [new ApiError({ status: 404, code: "session_not_found", message: "" }), "không tồn tại"],
      [new ApiError({ status: 410, code: "gone", message: "" }), "hết hạn"],
      [new ApiError({ status: 409, code: "turn_mismatch", message: "" }), "Câu hỏi hiện tại"],
      [new ApiError({ status: 409, code: "session_conflict", message: "" }), "không cho phép"],
      [new ApiError({ status: 413, code: "payload_too_large", message: "" }), "quá lớn"],
      [new ApiError({ status: 415, code: "audio_unsupported_format", message: "" }), "WAV PCM"],
      [new ApiError({ status: 429, code: "rate_limit_exceeded", message: "", retryAfter: 45 }), "45 giây"],
      [new ApiError({ status: 503, code: "waiting_room_full", message: "", retryAfter: 30 }), "phòng chờ"],
      [new ApiError({ status: 503, code: "service_unavailable", message: "" }), "bảo trì"],
    ];

    for (const [err, expectedSnippet] of cases) {
      expect(errorMessageVi(err)).toContain(expectedSnippet);
    }
  });

  it("lỗi 422 nêu tên ô từ details.loc và không lặp lại giá trị người dùng gửi", () => {
    const sensitiveMessage = "SECRET_JD_CONTENT_999";
    const sensitiveDetailType = "value_error_SECRET_DETAIL_888";
    const err = new ApiError({
      status: 422,
      code: "validation_error",
      message: `Invalid input: ${sensitiveMessage}`,
      details: [
        { loc: ["body", "jd"], type: sensitiveDetailType },
        { loc: ["body", "text"], type: "string_too_short" },
      ],
    });

    const msg = errorMessageVi(err);
    expect(msg).toContain("Mô tả công việc (JD)");
    expect(msg).toContain("Câu trả lời");
    expect(msg).not.toContain(sensitiveMessage);
    expect(msg).not.toContain(sensitiveDetailType);
    expect(msg).not.toContain("string_too_short");
  });

  it("đổi các mã lỗi CV (422) sang thông báo tiếng Việt cụ thể", () => {
    const cvCases: Array<[string, string]> = [
      ["cv_required", "tải lên CV"],
      ["cv_unsupported_format", "Định dạng CV không được hỗ trợ"],
      ["cv_legacy_doc", ".doc đời cũ"],
      ["cv_too_large", "5 MB"],
      ["cv_too_many_pages", "10 trang"],
      ["cv_unreadable", "Không đọc được tệp CV"],
      ["cv_encrypted", "mật khẩu"],
      ["cv_no_text_layer", "không có lớp chữ"],
      ["cv_empty", "không có nội dung chữ"],
      ["cv_no_projects", "Không tìm thấy dự án"],
    ];

    for (const [code, expectedSnippet] of cvCases) {
      const err = new ApiError({ status: 422, code, message: "RAW_BACKEND_MSG" });
      const msg = errorMessageVi(err);
      expect(msg).toContain(expectedSnippet);
      expect(msg).not.toContain("RAW_BACKEND_MSG");
    }
  });

  it("đổi mã lỗi hr_language_invalid và technical_language_invalid (422) sang thông báo tiếng Việt", () => {
    const hrErr = new ApiError({
      status: 422,
      code: "hr_language_invalid",
      message: "RAW_BACKEND_MSG",
    });
    const hrMsg = errorMessageVi(hrErr);
    expect(hrMsg).toContain("Ngôn ngữ phần HR");
    expect(hrMsg).toContain("Tiếng Việt hoặc Tiếng Anh");
    expect(hrMsg).not.toContain("RAW_BACKEND_MSG");

    const techErr = new ApiError({
      status: 422,
      code: "technical_language_invalid",
      message: "RAW_BACKEND_MSG",
    });
    const techMsg = errorMessageVi(techErr);
    expect(techMsg).toContain("Ngôn ngữ kỹ thuật");
    expect(techMsg).toContain("Tiếng Việt hoặc Tiếng Anh");
    expect(techMsg).not.toContain("RAW_BACKEND_MSG");

    const detailErr = new ApiError({
      status: 422,
      code: "validation_error",
      message: "",
      details: [{ loc: ["body", "hr_language"], type: "literal_error" }],
    });
    expect(errorMessageVi(detailErr)).toContain("Ngôn ngữ phần HR");
  });

  it("trả thông báo lỗi mạng khi nhận giá trị không phải ApiError", () => {
    expect(errorMessageVi(new TypeError("Failed to fetch"))).toContain("Không thể kết nối");
  });
});

describe("failureMessageVi", () => {
  it("ánh xạ failure_code sang tiếng Việt thân thiện", () => {
    expect(failureMessageVi("no_answers")).toContain("chưa có câu trả lời");
    expect(failureMessageVi(null)).toContain("tạo phiên mới");
    expect(failureMessageVi("unknown_code")).toContain("tạo phiên mới");
  });
});
