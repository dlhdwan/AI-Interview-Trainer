/** Kiểu dữ liệu TypeScript khớp 1-1 với `src/api/schemas.py`, `src/schemas/public.py`, `src/schemas/report.py` và `src/ports/session_store.py`. */

export type SessionStatus =
  | "planning"
  | "ready"
  | "interviewing"
  | "scoring"
  | "done"
  | "failed";

export type ResponseStatus = SessionStatus | "deleted";

export type Stage =
  | "intro_project"
  | "project_deep_dive"
  | "skills"
  | "technical"
  | "jd_gap"
  | "scenario";

export type Language = "en" | "vi";
export type TurnKind = "main" | "probe";
export type Importance = "must" | "nice";
export type ScoreGroup = "project" | "skills_technical" | "jd_gap" | "scenario";
export type JdMatchStatus = "strong" | "weak" | "not_asked" | "not_in_profile";
export type TopicReportStatus = "scored" | "not_asked";
export type Provenance = "reviewed" | "generated";

export interface QuestionView {
  turn_id: string;
  stage: Stage;
  stage_index: number;
  kind: TurnKind;
  main_question_index: number;
  question: string;
  language: Language;
}

export interface SessionView {
  session_id: string;
  status: SessionStatus;
  technical_language: Language;
  hr_language: Language;
  stage: Stage | null;
  stage_index: number | null;
  main_questions_asked: number;
  max_main_questions: number;
  started_at: string | null;
  time_limit_seconds: number | null;
  current_question: QuestionView | null;
  failure_code: string | null;
}

export interface CreateSessionResponse {
  session_id: string;
  status: SessionStatus;
}

export interface AnswerTextRequest {
  turn_id: string;
  text: string;
}

export interface AnswerResponse {
  transcript: string;
  status: SessionStatus;
  next: QuestionView | null;
}

export interface StatusResponse {
  session_id: string;
  status: ResponseStatus;
}

export interface FeedbackRequest {
  rating: number;
  comment?: string | null;
}

export interface ErrorDetail {
  loc: Array<string | number>;
  type: string;
}

export interface ErrorBody {
  code: string;
  message: string;
  details?: ErrorDetail[];
}

export interface ErrorResponse {
  error: ErrorBody;
}

export interface GroupScore {
  group: ScoreGroup;
  nominal_weight: number;
  effective_weight: number;
  score: number | null;
  topic_ids: string[];
}

export interface JdMatchEntry {
  jd_requirement_id: string;
  summary: string;
  importance: Importance;
  status: JdMatchStatus;
  topic_ids: string[];
  score: number | null;
}

export interface TrapNote {
  text: string;
  critical: boolean;
  self_corrected: boolean;
  defended_after_probe: boolean;
}

export interface TopicReport {
  topic_id: string;
  name: string;
  stage: Stage;
  group: ScoreGroup;
  status: TopicReportStatus;
  provenance: Provenance;
  score: number | null;
  capped_by_critical: boolean;
  matched_keys: string[];
  missed_key_count: number;
  triggered_traps: TrapNote[];
  suspected_stt_errors: string[];
}

export interface ProductThinkingCriterionResult {
  criterion: string;
  observed: boolean;
  turn_id: string | null;
  evidence_quote: string | null;
}

export interface ProductThinkingReport {
  criteria: ProductThinkingCriterionResult[];
  observed_count: number;
  summary: string;
}

export interface StarRewrite {
  turn_id: string;
  situation: string;
  task: string;
  action: string;
  result: string;
}

export interface StyleReport {
  feedback: string[];
  star_rewrites: StarRewrite[];
}

export interface ReportVersions {
  prompts: Record<string, string>;
  models: Record<string, string>;
  bank_version: string;
}

export interface EvaluationReport {
  schema_version: 1;
  session_id: string;
  language: Language;
  overall_score: number | null;
  group_scores: GroupScore[];
  topics: TopicReport[];
  jd_match: JdMatchEntry[];
  strengths: string[];
  weaknesses: string[];
  improvement_plan: string[];
  product_thinking: ProductThinkingReport;
  style: StyleReport;
  disclaimer: string;
  versions: ReportVersions;
}

export interface PublicAppConfig {
  byok_enabled: boolean;
  server_llm_configured: boolean;
  server_stt_configured: boolean;
  time_limit_seconds: number | null;
  service_hours?: ServiceHours | null;
}

/** Giờ mở cửa theo giờ Việt Nam; `close_hour` có thể là 24. */
export interface ServiceHours {
  open_hour: number;
  close_hour: number;
  last_session_minutes: number;
}

export interface CreateSessionInput {
  jd: string;
  cv: File;
  technicalLanguage: Language;
  hrLanguage: Language;
  consent: boolean;
  llmApiKey?: string;
  sttApiKey?: string;
}
