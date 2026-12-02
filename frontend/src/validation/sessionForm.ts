import type { Language } from "../api/types";
import {
  CV_MAX_BYTES,
  JD_MAX_CHARS,
  JD_MIN_CHARS,
  PITCH_MAX_CHARS,
  PITCH_MIN_CHARS,
  SKILLS_MAX_CHARS,
} from "../config/limits";

export interface SessionFormValues {
  jd: string;
  projectPitch: string;
  skills: string;
  cv: File | null;
  technicalLanguage: Language;
  consent: boolean;
}

export interface SessionFormErrors {
  jd?: string;
  projectPitch?: string;
  skills?: string;
  cv?: string;
  consent?: string;
}

/** Kiểm tra tệp CV PDF trước khi gửi (đuôi .pdf, MIME hợp lệ, không rỗng, <= 5 MB). */
export function validateCvFile(file: File): string | undefined {
  const lowerName = file.name.toLowerCase();
  const validMime = file.type === "" || file.type === "application/pdf";
  if (!lowerName.endsWith(".pdf") || !validMime) {
    return "Chỉ chấp nhận tệp CV định dạng PDF (.pdf).";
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

  const pitchLength = values.projectPitch.trim().length;
  if (pitchLength === 0) {
    errors.projectPitch = "Vui lòng nhập phần giới thiệu dự án (Project Pitch).";
  } else if (pitchLength < PITCH_MIN_CHARS) {
    errors.projectPitch = `Project Pitch quá ngắn: cần ít nhất ${PITCH_MIN_CHARS} ký tự.`;
  } else if (pitchLength > PITCH_MAX_CHARS) {
    errors.projectPitch = `Project Pitch quá dài: tối đa ${PITCH_MAX_CHARS.toLocaleString("vi-VN")} ký tự.`;
  }

  if (values.skills.trim().length > SKILLS_MAX_CHARS) {
    errors.skills = `Skills quá dài: tối đa ${SKILLS_MAX_CHARS.toLocaleString("vi-VN")} ký tự.`;
  }

  if (values.cv) {
    const cvError = validateCvFile(values.cv);
    if (cvError) {
      errors.cv = cvError;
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
