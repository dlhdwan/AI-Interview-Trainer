import { describe, expect, it } from "vitest";
import type { GroupScore, ScoreGroup } from "../../api/types";
import { formatScoreVi, reportHeadline, trapNoteText } from "./reportText";

function group(name: ScoreGroup, score: number | null): GroupScore {
  return {
    group: name,
    nominal_weight: 0.25,
    effective_weight: score === null ? 0 : 0.25,
    score,
    topic_ids: score === null ? [] : ["T1"],
  };
}

describe("reportHeadline", () => {
  it("nêu phần cao nhất và thấp nhất khi chênh lệch rõ", () => {
    expect(
      reportHeadline(7.2, [group("skills_technical", 7.1), group("project", 8), group("jd_gap", 5.5)]),
    ).toBe("Cao nhất ở phần dự án, thấp\u00a0nhất ở phần yêu cầu công việc");
  });

  it("không gọi tên phần yếu khi điểm gần bằng nhau", () => {
    expect(reportHeadline(7.5, [group("project", 7.6), group("scenario", 7.4)])).toBe(
      "Điểm các phần khá đều nhau",
    );
  });

  it("bỏ qua nhóm chưa chấm", () => {
    expect(reportHeadline(6, [group("project", 6), group("jd_gap", null)])).toBe(
      "Buổi này mới chấm được phần dự án",
    );
    expect(reportHeadline(null, [group("project", null)])).toBe("Chưa đủ câu trả lời để chấm điểm");
  });
});

describe("formatScoreVi", () => {
  it("dùng dấu phẩy và luôn có một chữ số thập phân", () => {
    expect(formatScoreVi(7.25)).toMatch(/^7,[23]$/);
    expect(formatScoreVi(10)).toBe("10,0");
  });
});

describe("trapNoteText", () => {
  const base = { text: "x", critical: false, self_corrected: false, defended_after_probe: false };

  it("phân biệt tự sửa, giữ nguyên và lỗi nghiêm trọng", () => {
    expect(trapNoteText(base)).toBe("");
    expect(trapNoteText({ ...base, self_corrected: true })).toMatch(/tự sửa/);
    expect(trapNoteText({ ...base, critical: true, defended_after_probe: true })).toBe(
      "Đây là lỗi nghiêm trọng. Bạn vẫn giữ ý này sau khi được hỏi lại.",
    );
  });
});
