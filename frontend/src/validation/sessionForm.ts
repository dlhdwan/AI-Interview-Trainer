import type { Language } from "../api/types";
import { CV_MAX_BYTES, JD_MAX_CHARS, JD_MIN_CHARS } from "../config/limits";

export interface SessionFormValues {
  jd: string;
  cv: File | null;
  technicalLanguage: Language;
  hrLanguage: Language;
  consent: boolean;
  llmApiKey?: string;
  sttApiKey?: string;
  requireLlmApiKey?: boolean;
}

export interface SessionFormErrors {
  jd?: string;
  cv?: string;
  llmApiKey?: string;
  sttApiKey?: string;
  consent?: string;
}

function validateApiKeyFormat(raw: string): string | undefined {
  const trimmed = raw.trim();
  if (!trimmed) {
    return undefined;
  }
  if (trimmed.length > 256 || /\s/.test(trimmed)) {
    return "Khóa API không hợp lệ (không chứa khoảng trắng và tối đa 256 ký tự).";
  }
  return undefined;
}

/** Đuôi CV được nhận (backend vẫn nhận diện lại theo nội dung file, không tin đuôi). */
export const CV_ACCEPTED_EXTENSIONS = [".pdf", ".docx", ".tex"] as const;

/** Kiểm tra tệp CV trước khi gửi (đuôi .pdf/.docx/.tex, không rỗng, <= 5 MB). */
export function validateCvFile(file: File): string | undefined {
  const lowerName = file.name.toLowerCase();
  if (lowerName.endsWith(".doc")) {
    return "Tệp Word .doc đời cũ không đọc được. Hãy lưu lại thành .docx hoặc xuất ra PDF.";
  }
  if (!CV_ACCEPTED_EXTENSIONS.some((ext) => lowerName.endsWith(ext))) {
    return "Chỉ chấp nhận CV định dạng PDF (.pdf), Word (.docx) hoặc LaTeX (.tex).";
  }
  if (file.size === 0) {
    return "Tệp CV đang rỗng.";
  }
  if (file.size > CV_MAX_BYTES) {
    return "Tệp CV vượt quá dung lượng tối đa 5 MB.";
  }
  return undefined;
}

/** Kiểm tra toàn bộ form tạo phiên theo giới hạn của backend (`src/core/config.py`). */
export function validateSessionForm(values: SessionFormValues): SessionFormErrors {
  const errors: SessionFormErrors = {};

  const jdLength = values.jd.trim().length;
  if (jdLength === 0) {
    errors.jd = "Vui lòng nhập mô tả công việc (JD).";
  } else if (jdLength < JD_MIN_CHARS) {
    errors.jd = `JD quá ngắn: cần ít nhất ${JD_MIN_CHARS} ký tự.`;
  } else if (jdLength > JD_MAX_CHARS) {
    errors.jd = `JD quá dài: tối đa ${JD_MAX_CHARS.toLocaleString("vi-VN")} ký tự.`;
  }

  if (!values.cv) {
    errors.cv = "Vui lòng tải lên CV (PDF, Word .docx hoặc LaTeX .tex).";
  } else {
    const cvError = validateCvFile(values.cv);
    if (cvError) {
      errors.cv = cvError;
    }
  }

  if (values.requireLlmApiKey && !(values.llmApiKey ?? "").trim()) {
    errors.llmApiKey = "Vui lòng nhập khóa API Gemini của bạn để bắt đầu.";
  } else if (values.llmApiKey) {
    const llmKeyErr = validateApiKeyFormat(values.llmApiKey);
    if (llmKeyErr) {
      errors.llmApiKey = llmKeyErr;
    }
  }

  if (values.sttApiKey) {
    const sttKeyErr = validateApiKeyFormat(values.sttApiKey);
    if (sttKeyErr) {
      errors.sttApiKey = sttKeyErr;
    }
  }

  if (!values.consent) {
    errors.consent = "Bạn cần đồng ý xử lý dữ liệu theo chính sách quyền riêng tư để bắt đầu.";
  }

  return errors;
}

export function hasFormErrors(errors: SessionFormErrors): boolean {
  return Object.values(errors).some((msg) => Boolean(msg));
}
