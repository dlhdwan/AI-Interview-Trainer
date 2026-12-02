/** Giới hạn đầu vào và thời gian khớp với `src/core/config.py` và `src/api/routes/reports.py`. */

export const JD_MIN_CHARS = 50;
export const JD_MAX_CHARS = 10_000;

export const PITCH_MIN_CHARS = 50;
export const PITCH_MAX_CHARS = 5_000;

export const SKILLS_MAX_CHARS = 1_000;

export const CV_MAX_BYTES = 5 * 1024 * 1024;
export const CV_MAX_PAGES = 10;

export const ANSWER_MAX_CHARS = 4_000;

export const STT_MIN_DURATION_SECONDS = 1.0;
export const STT_MAX_DURATION_SECONDS = 150;
export const STT_MAX_AUDIO_BYTES = 5 * 1024 * 1024;
export const WAV_TARGET_SAMPLE_RATE = 16_000;
export const ANSWER_GRACE_SECONDS = 180;

export const FEEDBACK_COMMENT_MAX_CHARS = 500;

export const POLL_INTERVAL_MS = 2_500;
export const ESTIMATED_PLANNING_SECONDS = 60;
export const ESTIMATED_SCORING_SECONDS = 60;
