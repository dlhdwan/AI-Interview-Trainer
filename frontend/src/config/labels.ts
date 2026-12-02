import type {
  Importance,
  JdMatchStatus,
  Language,
  Provenance,
  ScoreGroup,
  Stage,
} from "../api/types";

/** Nhãn tiếng Việt cho 6 giai đoạn phỏng vấn. */
export const STAGE_LABELS: Record<Stage, string> = {
  intro_project: "Giới thiệu & Dự án",
  project_deep_dive: "Đào sâu Dự án",
  skills: "Kỹ năng & Công cụ",
  technical: "Kiến thức Kỹ thuật",
  jd_gap: "Kiểm tra độ phủ JD",
  scenario: "Tình huống thực tế",
};

/** Nhãn tiếng Việt cho 4 nhóm chấm điểm. */
export const SCORE_GROUP_LABELS: Record<ScoreGroup, string> = {
  project: "Dự án",
  skills_technical: "Kỹ năng & Kỹ thuật",
  jd_gap: "Độ phủ JD",
  scenario: "Tình huống",
};

/** Nhãn tiếng Việt cho trạng thái khớp yêu cầu JD. */
export const JD_MATCH_STATUS_LABELS: Record<JdMatchStatus, string> = {
  strong: "Trả lời vững",
  weak: "Trả lời còn yếu",
  not_asked: "Chưa được hỏi tới",
  not_in_profile: "Hồ sơ chưa thể hiện",
};

/** Nhãn mức ưu tiên của yêu cầu JD. */
export const IMPORTANCE_LABELS: Record<Importance, string> = {
  must: "Bắt buộc",
  nice: "Ưu tiên thêm",
};

/** Nhãn ngôn ngữ câu hỏi. */
export const LANGUAGE_LABELS: Record<Language, string> = {
  en: "Tiếng Anh",
  vi: "Tiếng Việt",
};

/** Nhãn nguồn gốc rubric của chủ đề. */
export const PROVENANCE_LABELS: Record<Provenance, string> = {
  reviewed: "Rubric đã duyệt",
  generated: "Rubric do AI sinh, chưa qua người duyệt",
};
