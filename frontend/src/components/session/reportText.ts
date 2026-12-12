import type { GroupScore, TrapNote } from "../../api/types";
import { SCORE_GROUP_LABELS } from "../../config/labels";

/** Chênh lệch tối thiểu giữa nhóm cao nhất và thấp nhất để nêu tên trong câu tóm tắt. */
const NOTABLE_GAP = 1;

/** Điểm kiểu Việt Nam, một chữ số thập phân: `7,2`. */
export function formatScoreVi(score: number): string {
  return score.toFixed(1).replace(".", ",");
}

/** Câu tóm tắt đầu báo cáo, suy ra từ điểm từng nhóm (không gọi thêm AI). */
export function reportHeadline(overallScore: number | null, groups: GroupScore[]): string {
  const scored = groups
    .flatMap(({ group, score }) =>
      score === null ? [] : [{ name: SCORE_GROUP_LABELS[group].toLowerCase(), score }],
    )
    .sort((a, b) => b.score - a.score);
  const best = scored[0];
  const worst = scored[scored.length - 1];

  if (overallScore === null || !best || !worst) {
    return "Chưa đủ câu trả lời để chấm điểm";
  }
  if (scored.length === 1) {
    return `Buổi này mới chấm được phần ${best.name}`;
  }
  if (best.score - worst.score < NOTABLE_GAP) {
    return "Điểm các phần khá đều nhau";
  }
  return `Cao nhất ở phần ${best.name}, thấp\u00a0nhất ở phần ${worst.name}`;
}

/** Giải thích ngắn cho một chỗ hiểu nhầm; chuỗi rỗng nếu không có gì thêm. */
export function trapNoteText(trap: TrapNote): string {
  const parts: string[] = [];
  if (trap.critical) {
    parts.push("Đây là lỗi nghiêm trọng.");
  }
  if (trap.self_corrected) {
    parts.push("Bạn đã tự sửa khi được hỏi lại nên chỉ bị trừ nhẹ.");
  } else if (trap.defended_after_probe) {
    parts.push("Bạn vẫn giữ ý này sau khi được hỏi lại.");
  }
  return parts.join(" ");
}
