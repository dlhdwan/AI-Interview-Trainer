import type { Language } from "../../api/types";
import { LANGUAGE_LABELS } from "../../config/labels";
import { ESTIMATED_PLANNING_SECONDS } from "../../config/limits";
import { WaitingRoom } from "./WaitingRoom";

const PLANNING_STEPS = [
  { label: "Đọc mô tả công việc và dự án trong CV", startsAt: 0 },
  { label: "Chọn câu hỏi cho sáu phần", startsAt: 15 },
  { label: "Soạn tiêu chí chấm, người phỏng vấn không được xem", startsAt: 38 },
] as const;

interface PlanningViewProps {
  hrLanguage: Language;
}

export function PlanningView({ hrLanguage }: PlanningViewProps) {
  return (
    <WaitingRoom
      title="Đang chuẩn bị buổi phỏng vấn"
      description="AI đang đọc mô tả công việc và dự án của bạn để chọn câu hỏi. Cứ để trang này mở."
      steps={PLANNING_STEPS}
      estimatedSeconds={ESTIMATED_PLANNING_SECONDS}
      progressLabel="Tiến độ chuẩn bị buổi phỏng vấn"
      note={`Trong lúc chờ, bạn tìm chỗ yên tĩnh và thử micro. Phần giới thiệu sẽ hỏi bằng ${LANGUAGE_LABELS[
        hrLanguage
      ].replace("Tiếng", "tiếng")}.`}
    />
  );
}
