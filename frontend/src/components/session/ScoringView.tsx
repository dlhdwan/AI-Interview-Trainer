import { ESTIMATED_SCORING_SECONDS } from "../../config/limits";
import { WaitingRoom } from "./WaitingRoom";

const SCORING_STEPS = [
  { label: "Xếp từng câu trả lời vào đúng chủ đề", startsAt: 0 },
  { label: "Chấm từng chủ đề và đối chiếu với mô tả công việc", startsAt: 18 },
  { label: "Viết nhận xét và gợi ý ôn tập", startsAt: 42 },
] as const;

export function ScoringView() {
  return (
    <WaitingRoom
      title="Đang chấm điểm"
      description="Bạn đã trả lời xong. AI đang chấm từng chủ đề và viết gợi ý ôn tập."
      steps={SCORING_STEPS}
      estimatedSeconds={ESTIMATED_SCORING_SECONDS}
      progressLabel="Tiến độ chấm điểm"
      note="Báo cáo sẽ tự mở khi chấm xong."
    />
  );
}
