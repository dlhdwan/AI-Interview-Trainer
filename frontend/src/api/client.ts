import { ApiError, parseRetryAfter } from "./errors";
import type {
  AnswerResponse,
  AnswerTextRequest,
  CreateSessionInput,
  CreateSessionResponse,
  ErrorResponse,
  EvaluationReport,
  FeedbackRequest,
  QuestionView,
  SessionView,
  StatusResponse,
} from "./types";

const API_BASE = "/api/v1";

function isErrorResponse(value: unknown): value is ErrorResponse {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const record = value as Record<string, unknown>;
  if (typeof record.error !== "object" || record.error === null) {
    return false;
  }
  const err = record.error as Record<string, unknown>;
  return typeof err.code === "string" && typeof err.message === "string";
}

async function parseError(response: Response): Promise<ApiError> {
  const retryAfter = parseRetryAfter(response.headers.get("Retry-After"));
  try {
    const raw: unknown = await response.json();
    if (isErrorResponse(raw)) {
      return new ApiError({
        status: response.status,
        code: raw.error.code,
        message: raw.error.message,
        details: raw.error.details,
        retryAfter,
      });
    }
  } catch {
    // Phản hồi không phải JSON: rơi về lỗi HTTP chung.
  }
  return new ApiError({
    status: response.status,
    code: "http_error",
    message: `HTTP ${response.status}`,
    retryAfter,
  });
}

async function requestJson<T>(path: string, init: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      credentials: "same-origin",
    });
  } catch {
    throw new ApiError({
      status: 0,
      code: "network_error",
      message: "Lỗi kết nối mạng.",
    });
  }
  if (!response.ok) {
    throw await parseError(response);
  }
  return (await response.json()) as T;
}

function normalizePdfFile(file: File): File {
  if (file.type === "application/pdf") {
    return file;
  }
  // Một số trình duyệt để rỗng File.type với .pdf; backend kiểm header content-type của part cv.
  return new File([file], file.name, { type: "application/pdf" });
}

/** Tạo phiên phỏng vấn mới (`POST /api/v1/sessions`, multipart/form-data). */
export async function createSession(input: CreateSessionInput): Promise<CreateSessionResponse> {
  const form = new FormData();
  form.append("jd", input.jd);
  form.append("project_pitch", input.projectPitch);
  if (input.skills && input.skills.trim().length > 0) {
    form.append("skills", input.skills.trim());
  }
  form.append("technical_language", input.technicalLanguage);
  form.append("consent", input.consent ? "true" : "false");
  if (input.cv) {
    form.append("cv", normalizePdfFile(input.cv));
  }
  return requestJson<CreateSessionResponse>("/sessions", {
    method: "POST",
    body: form,
  });
}

/** Lấy trạng thái hiện tại của phiên (`GET /api/v1/sessions/{id}`). */
export async function getSession(sessionId: string): Promise<SessionView> {
  return requestJson<SessionView>(`/sessions/${encodeURIComponent(sessionId)}`, {
    method: "GET",
  });
}

/** Bắt đầu buổi phỏng vấn và nhận câu hỏi đầu tiên (`POST /api/v1/sessions/{id}/start`). */
export async function startSession(sessionId: string): Promise<QuestionView> {
  return requestJson<QuestionView>(`/sessions/${encodeURIComponent(sessionId)}/start`, {
    method: "POST",
  });
}

/** Gửi câu trả lời dạng văn bản (`POST /api/v1/sessions/{id}/answers`, JSON). */
export async function answerText(
  sessionId: string,
  turnId: string,
  text: string,
): Promise<AnswerResponse> {
  const payload: AnswerTextRequest = { turn_id: turnId, text };
  return requestJson<AnswerResponse>(`/sessions/${encodeURIComponent(sessionId)}/answers`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });
}

/** Gửi câu trả lời dạng giọng nói WAV (`POST /api/v1/sessions/{id}/answers`, `audio/wav` + `X-Turn-Id`). */
export async function answerAudio(
  sessionId: string,
  turnId: string,
  wavBlob: Blob,
): Promise<AnswerResponse> {
  return requestJson<AnswerResponse>(`/sessions/${encodeURIComponent(sessionId)}/answers`, {
    method: "POST",
    headers: {
      "Content-Type": "audio/wav",
      "X-Turn-Id": turnId,
    },
    body: wavBlob,
  });
}

/** Kết thúc sớm buổi phỏng vấn và chuyển sang chấm điểm (`POST /api/v1/sessions/{id}/finish`). */
export async function finishSession(sessionId: string): Promise<StatusResponse> {
  return requestJson<StatusResponse>(`/sessions/${encodeURIComponent(sessionId)}/finish`, {
    method: "POST",
  });
}

/** Tải báo cáo đánh giá cuối buổi (`GET /api/v1/sessions/{id}/report`). */
export async function getReport(sessionId: string): Promise<EvaluationReport> {
  return requestJson<EvaluationReport>(`/sessions/${encodeURIComponent(sessionId)}/report`, {
    method: "GET",
  });
}

/** Gửi đánh giá CSAT ẩn danh (`POST /api/v1/sessions/{id}/feedback`). */
export async function sendFeedback(
  sessionId: string,
  payload: FeedbackRequest,
): Promise<StatusResponse> {
  return requestJson<StatusResponse>(`/sessions/${encodeURIComponent(sessionId)}/feedback`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });
}

/** Xóa ngay toàn bộ dữ liệu phiên (`DELETE /api/v1/sessions/{id}`). */
export async function deleteSession(sessionId: string): Promise<StatusResponse> {
  return requestJson<StatusResponse>(`/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  });
}
