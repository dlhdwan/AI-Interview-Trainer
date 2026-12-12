import type { ErrorDetail } from "./types";

/** Lỗi chuẩn hóa trả về từ API hoặc lỗi kết nối mạng (`status = 0`). */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details?: ErrorDetail[];
  readonly retryAfter?: number;

  constructor(options: {
    status: number;
    code: string;
    message: string;
    details?: ErrorDetail[];
    retryAfter?: number;
  }) {
    super(options.message);
    this.name = "ApiError";
    this.status = options.status;
    this.code = options.code;
    this.details = options.details;
    this.retryAfter = options.retryAfter;
  }
}

/** Đọc header Retry-After dạng số giây nguyên/thực không âm. */
export function parseRetryAfter(value: string | null): number | undefined {
  if (!value) {
    return undefined;
  }
  const trimmed = value.trim();
  if (!/^\d+(\.\d+)?$/.test(trimmed)) {
    return undefined;
  }
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : undefined;
}

const LOC_FIELD_LABELS: Record<string, string> = {
  jd: "Mô tả công việc (JD)",
  cv: "Tệp CV",
  technical_language: "Ngôn ngữ kỹ thuật",
  hr_language: "Ngôn ngữ phần HR",
  consent: "Đồng ý xử lý dữ liệu",
  turn_id: "Mã lượt câu hỏi",
  "x-turn-id": "Mã lượt câu hỏi",
  text: "Câu trả lời",
  rating: "Điểm đánh giá sao",
  comment: "Góp ý",
};

function fieldNamesFromDetails(details: ErrorDetail[] | undefined): string[] {
  if (!details || details.length === 0) {
    return [];
  }
  const labels: string[] = [];
  const seen = new Set<string>();
  for (const detail of details) {
    const parts = detail.loc.filter((part): part is string => typeof part === "string");
    // Bỏ tiền tố vị trí như "body", "query", "header" để lấy tên ô thật.
    const candidate =
      [...parts].reverse().find((part) => part !== "body" && part !== "query" && part !== "header") ??
      parts[parts.length - 1];
    if (!candidate) {
      continue;
    }
    const label = LOC_FIELD_LABELS[candidate.toLowerCase()] ?? candidate;
    if (!seen.has(label)) {
      seen.add(label);
      labels.push(label);
    }
  }
  return labels;
}

const VALIDATION_CODE_MESSAGES: Record<string, string> = {
  jd_empty: "Mô tả công việc (JD) không được để trống.",
  jd_too_short: "Mô tả công việc (JD) quá ngắn (cần ít nhất 50 ký tự).",
  jd_too_long: "Mô tả công việc (JD) vượt quá 10.000 ký tự.",
  technical_language_invalid: "Ngôn ngữ kỹ thuật chỉ hỗ trợ Tiếng Việt hoặc Tiếng Anh.",
  hr_language_invalid: "Ngôn ngữ phần HR chỉ hỗ trợ Tiếng Việt hoặc Tiếng Anh.",
  consent_required: "Bạn cần tích đồng ý xử lý dữ liệu để bắt đầu.",
  cv_required: "Bạn cần tải lên CV (PDF, Word .docx hoặc LaTeX .tex).",
  cv_unsupported_format:
    "Định dạng CV không được hỗ trợ. Hãy gửi PDF có lớp chữ, Word .docx hoặc LaTeX .tex.",
  cv_legacy_doc:
    "Tệp Word .doc đời cũ (hoặc tệp Word đặt mật khẩu) không đọc được. Hãy lưu lại thành .docx hoặc xuất ra PDF rồi gửi lại.",
  cv_too_large: "Tệp CV quá lớn (tối đa 5 MB). Hãy giảm dung lượng rồi gửi lại.",
  cv_too_many_pages: "CV vượt quá 10 trang cho phép. Hãy rút gọn CV rồi gửi lại.",
  cv_unreadable:
    "Không đọc được tệp CV (tệp hỏng, không đúng định dạng hoặc quá lớn khi giải nén). Hãy xuất lại tệp rồi gửi lại.",
  cv_encrypted: "Tệp CV đang đặt mật khẩu, vui lòng gỡ mật khẩu rồi tải lại.",
  cv_no_text_layer:
    "Tệp PDF là bản scan, không có lớp chữ. Hãy xuất lại CV thành PDF có chữ chọn được, hoặc gửi Word .docx hoặc LaTeX .tex.",
  cv_empty: "CV không có nội dung chữ để đọc. Hãy kiểm tra tệp rồi gửi lại.",
  cv_no_projects:
    "Không tìm thấy dự án kỹ thuật nào trong CV, hãy bổ sung mục Projects rồi gửi lại.",
  answer_empty: "Câu trả lời không được để trống.",
  answer_too_long: "Câu trả lời vượt quá 4.000 ký tự.",
  audio_invalid: "Bản ghi âm WAV bị hỏng hoặc không đầy đủ, vui lòng thu lại.",
  audio_too_short: "Đoạn ghi âm quá ngắn (cần tối thiểu 1 giây), hãy trả lời dài hơn.",
  audio_too_long: "Đoạn ghi âm vượt quá thời lượng cho phép, hãy trả lời ngắn gọn hơn.",
  multipart_invalid: "Dữ liệu biểu mẫu gửi lên không hợp lệ, vui lòng kiểm tra lại.",
  intake_invalid: "Dữ liệu đầu vào không hợp lệ, vui lòng kiểm tra lại các ô nhập.",
  llm_api_key_required: "Vui lòng nhập khóa API Gemini của bạn để bắt đầu.",
  api_key_invalid: "Khóa API không đúng định dạng (không chứa khoảng trắng hay ký tự lạ).",
};

function formatRetrySuffix(retryAfter?: number): string {
  if (retryAfter === undefined) {
    return "";
  }
  const rounded = Math.ceil(retryAfter);
  return ` (thử lại sau khoảng ${rounded} giây)`;
}

/** Chuyển đổi ApiError hoặc lỗi bất kỳ thành thông báo tiếng Việt thân thiện, không lộ dữ liệu nhạy cảm. */
export function errorMessageVi(err: unknown): string {
  if (!(err instanceof ApiError)) {
    return "Không thể kết nối tới máy chủ. Vui lòng kiểm tra mạng và thử lại.";
  }

  if (err.status === 0) {
    return "Mất kết nối tới máy chủ. Vui lòng kiểm tra mạng và thử lại.";
  }

  if (err.status === 401) {
    if (err.code === "llm_auth_error") {
      return "Khóa API Gemini không hợp lệ hoặc đã bị từ chối. Vui lòng kiểm tra lại khóa API của bạn.";
    }
    if (err.code === "stt_auth_error") {
      return "Khóa API Groq không hợp lệ hoặc đã bị từ chối. Vui lòng kiểm tra lại hoặc chuyển sang trả lời bằng văn bản.";
    }
    return "Phiên làm việc không hợp lệ hoặc đã hết hạn. Vui lòng tạo phiên mới.";
  }

  if (err.status === 403) {
    return "Nguồn gửi yêu cầu không được phép.";
  }

  if (err.status === 404 || err.status === 410) {
    return "Phiên phỏng vấn không tồn tại hoặc đã hết hạn (dữ liệu tự xóa trong vòng 24 giờ).";
  }

  if (err.status === 409) {
    if (err.code === "turn_mismatch") {
      return "Câu hỏi hiện tại đã thay đổi. Đang đồng bộ lại trạng thái phiên.";
    }
    if (err.code === "feedback_already_sent") {
      return "Bạn đã gửi đánh giá cho phiên này rồi.";
    }
    if (err.code === "report_not_ready") {
      return "Báo cáo chưa sẵn sàng, vui lòng đợi thêm một lát.";
    }
    if (err.code === "concurrent_update") {
      return "Có thao tác khác vừa cập nhật phiên, vui lòng tải lại trạng thái.";
    }
    return "Trạng thái phiên hiện tại không cho phép thực hiện thao tác này.";
  }

  if (err.status === 413) {
    return "Dữ liệu hoặc tệp gửi lên quá lớn (CV và audio tối đa 5 MB).";
  }

  if (err.status === 415) {
    if (err.code === "audio_unsupported_format") {
      return "Định dạng âm thanh không được hỗ trợ (chỉ nhận WAV PCM 16-bit mono).";
    }
    return "Định dạng dữ liệu gửi lên không được hỗ trợ.";
  }

  if (err.status === 422) {
    if (err.code in VALIDATION_CODE_MESSAGES) {
      return VALIDATION_CODE_MESSAGES[err.code];
    }
    const fields = fieldNamesFromDetails(err.details);
    if (fields.length > 0) {
      return `Dữ liệu chưa hợp lệ ở mục: ${fields.join(", ")}. Vui lòng kiểm tra lại.`;
    }
    return "Dữ liệu gửi lên chưa đúng định dạng hoặc thiếu thông tin bắt buộc.";
  }

  if (err.status === 400) {
    if (err.code in VALIDATION_CODE_MESSAGES) {
      return VALIDATION_CODE_MESSAGES[err.code];
    }
    return "Dữ liệu gửi lên không hợp lệ, vui lòng kiểm tra lại.";
  }

  if (err.status === 429) {
    if (err.code === "stt_budget_exceeded") {
      return "Bạn đã dùng hết thời lượng ghi âm của phiên này. Hãy chuyển sang trả lời bằng văn bản.";
    }
    if (err.code === "answer_attempts_exceeded") {
      return "Phiên này đã gửi quá nhiều lượt trả lời. Vui lòng kết thúc phiên để xem báo cáo.";
    }
    return `Bạn thao tác quá nhanh hoặc vượt giới hạn lượt tạo phiên${formatRetrySuffix(err.retryAfter)}.`;
  }

  if (err.status === 503) {
    if (err.code === "waiting_room_full") {
      return `Hệ thống đang phục vụ đủ số phiên tối đa (phòng chờ)${formatRetrySuffix(err.retryAfter)}. Vui lòng thử lại sau ít phút.`;
    }
    if (err.code === "service_closed") {
      return "Web đang ngoài giờ mở cửa. Phiên đang làm dở vẫn được giữ, bạn quay lại bằng đúng trình duyệt này khi web mở cửa để làm tiếp.";
    }
    if (err.code === "service_closing") {
      return "Web sắp tới giờ đóng cửa nên không nhận buổi phỏng vấn mới. Vui lòng quay lại khi web mở cửa.";
    }
    if (err.code === "service_unavailable") {
      return "Hệ thống đang bảo trì hoặc tạm ngừng nhận phiên mới. Vui lòng quay lại sau.";
    }
    if (err.code === "stt_unconfigured") {
      return "Dịch vụ nhận dạng giọng nói hiện chưa khả dụng. Bạn có thể chuyển sang trả lời bằng văn bản.";
    }
    if (err.code === "provider_unavailable") {
      return "Dịch vụ AI tạm thời không phản hồi, vui lòng thử lại thao tác vừa rồi.";
    }
    if (err.code === "storage_unavailable") {
      return "Hệ thống lưu trữ tạm thời gián đoạn, vui lòng thử lại sau.";
    }
    return `Dịch vụ tạm thời bận${formatRetrySuffix(err.retryAfter)}. Vui lòng thử lại sau.`;
  }

  if (err.status >= 500) {
    return "Hệ thống đang gặp sự cố kỹ thuật, vui lòng thử lại sau ít phút.";
  }

  return "Đã xảy ra lỗi không xác định. Vui lòng thử lại.";
}

const FAILURE_CODE_MESSAGES: Record<string, string> = {
  no_answers: "Buổi phỏng vấn kết thúc khi chưa có câu trả lời nào được ghi nhận.",
  state_missing: "Dữ liệu trạng thái buổi phỏng vấn không đầy đủ nên không thể chấm điểm.",
  rubric_missing: "Không tìm thấy bộ tiêu chí đánh giá của phiên này (có thể đã hết hạn).",
  rubric_mismatch: "Bộ tiêu chí đánh giá không khớp với kế hoạch buổi phỏng vấn.",
  llm_invalid_output: "Mô hình AI trả về dữ liệu không đúng cấu trúc sau nhiều lần thử lại.",
  llm_auth_error: "Khóa API Gemini của bạn không hợp lệ hoặc đã bị từ chối trong lúc xử lý phiên.",
  llm_api_key_missing: "Phiên thiếu khóa API Gemini để lập kế hoạch hoặc chấm điểm.",
  byok_key_decrypt_failed: "Không giải mã được khóa API của phiên. Vui lòng tạo phiên mới.",
  byok_key_invalid: "Dữ liệu khóa API của phiên bị hỏng. Vui lòng tạo phiên mới.",
  byok_key_missing: "Máy chủ chưa cấu hình khóa mã hóa cho chế độ tự nhập khóa API. Vui lòng báo quản trị viên.",
  external_provider_error: "Nhà cung cấp AI gặp sự cố tạm thời trong lúc xử lý phiên.",
  storage_unavailable: "Không truy cập được kho lưu trữ khi xử lý phiên.",
};

/** Chuyển `failure_code` của phiên `failed` thành thông báo tiếng Việt dễ hiểu. */
export function failureMessageVi(failureCode: string | null): string {
  if (!failureCode) {
    return "Xin lỗi, chưa thể hoàn tất buổi phỏng vấn lúc này. Vui lòng tạo phiên mới để thử lại.";
  }
  return (
    FAILURE_CODE_MESSAGES[failureCode] ??
    "Xin lỗi, quá trình chuẩn bị hoặc chấm điểm gặp sự cố. Vui lòng tạo phiên mới để thử lại."
  );
}
