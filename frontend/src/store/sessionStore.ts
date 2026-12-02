import { create } from "zustand";
import type {
  AnswerResponse,
  EvaluationReport,
  QuestionView,
  SessionStatus,
  SessionView,
  Stage,
  TurnKind,
} from "../api/types";

export interface TranscriptEntry {
  turnId: string;
  stage: Stage;
  kind: TurnKind;
  mainQuestionIndex: number;
  question: string;
  transcript: string;
}

interface SessionState {
  sessionId: string | null;
  session: SessionView | null;
  transcriptHistory: TranscriptEntry[];
  report: EvaluationReport | null;
  feedbackSubmitted: boolean;
  notice: string | null;
  setSession: (session: SessionView) => void;
  setCurrentQuestion: (question: QuestionView) => void;
  applyAnswerResult: (
    sessionId: string,
    answeredQuestion: QuestionView,
    response: AnswerResponse,
  ) => void;
  applyFinishResult: (sessionId: string, status: SessionStatus) => void;
  setReport: (report: EvaluationReport | null) => void;
  markFeedbackSubmitted: () => void;
  setNotice: (notice: string | null) => void;
  resetSession: () => void;
}

/** Store chỉ giữ dữ liệu phiên hiện tại trong RAM; không ghi xuống đĩa trình duyệt. */
export const useSessionStore = create<SessionState>((set) => ({
  sessionId: null,
  session: null,
  transcriptHistory: [],
  report: null,
  feedbackSubmitted: false,
  notice: null,

  setSession: (session) =>
    set((prev) => {
      const switched = prev.sessionId !== null && prev.sessionId !== session.session_id;
      return {
        sessionId: session.session_id,
        session,
        transcriptHistory: switched ? [] : prev.transcriptHistory,
        report: switched ? null : prev.report,
        feedbackSubmitted: switched ? false : prev.feedbackSubmitted,
      };
    }),

  setCurrentQuestion: (question) =>
    set((prev) => {
      if (!prev.session) {
        return prev;
      }
      return {
        session: {
          ...prev.session,
          status: "interviewing",
          stage: question.stage,
          stage_index: question.stage_index,
          main_questions_asked: Math.max(
            prev.session.main_questions_asked,
            question.main_question_index,
          ),
          current_question: question,
        },
      };
    }),

  applyAnswerResult: (sessionId, answeredQuestion, response) =>
    set((prev) => {
      if (
        !prev.session ||
        prev.session.session_id !== sessionId ||
        prev.session.status !== "interviewing"
      ) {
        return prev;
      }

      const alreadyRecorded = prev.transcriptHistory.some(
        (item) => item.turnId === answeredQuestion.turn_id,
      );
      const nextHistory = alreadyRecorded
        ? prev.transcriptHistory
        : [
            ...prev.transcriptHistory,
            {
              turnId: answeredQuestion.turn_id,
              stage: answeredQuestion.stage,
              kind: answeredQuestion.kind,
              mainQuestionIndex: answeredQuestion.main_question_index,
              question: answeredQuestion.question,
              transcript: response.transcript,
            },
          ];

      const nextQuestion = response.next;
      return {
        transcriptHistory: nextHistory,
        session: {
          ...prev.session,
          status: response.status,
          stage: nextQuestion ? nextQuestion.stage : prev.session.stage,
          stage_index: nextQuestion ? nextQuestion.stage_index : prev.session.stage_index,
          main_questions_asked: nextQuestion
            ? Math.max(prev.session.main_questions_asked, nextQuestion.main_question_index)
            : prev.session.main_questions_asked,
          current_question: nextQuestion,
        },
      };
    }),

  applyFinishResult: (sessionId, status) =>
    set((prev) => {
      if (!prev.session || prev.session.session_id !== sessionId) {
        return prev;
      }
      return {
        session: {
          ...prev.session,
          status,
          current_question: null,
        },
      };
    }),

  setReport: (report) => set({ report }),

  markFeedbackSubmitted: () => set({ feedbackSubmitted: true }),

  setNotice: (notice) => set({ notice }),

  resetSession: () =>
    set({
      sessionId: null,
      session: null,
      transcriptHistory: [],
      report: null,
      feedbackSubmitted: false,
    }),
}));
