import { describe, expect, it } from "vitest";
import { CV_MAX_BYTES, JD_MAX_CHARS, PITCH_MAX_CHARS, SKILLS_MAX_CHARS } from "../config/limits";
import { SAMPLE_JDS } from "../data/sampleJds";
import { hasFormErrors, validateSessionForm, type SessionFormValues } from "./sessionForm";

function validValues(overrides?: Partial<SessionFormValues>): SessionFormValues {
  return {
    jd: "J".repeat(80),
    projectPitch: "P".repeat(80),
    skills: "Python, PyTorch",
    cv: null,
    technicalLanguage: "vi",
    consent: true,
    ...overrides,
  };
}

describe("validateSessionForm", () => {
  it("chấp nhận dữ liệu hợp lệ", () => {
    const errors = validateSessionForm(validValues());
    expect(hasFormErrors(errors)).toBe(false);
  });

  it("chặn khi thiếu JD, thiếu Project Pitch hoặc chưa tích đồng ý", () => {
    const errors = validateSessionForm(
      validValues({ jd: "   ", projectPitch: "", consent: false }),
    );
    expect(errors.jd).toBeTruthy();
    expect(errors.projectPitch).toBeTruthy();
    expect(errors.consent).toBeTruthy();
  });

  it("chặn JD và Project Pitch quá ngắn hoặc quá dài", () => {
    const tooShort = validateSessionForm(
      validValues({ jd: "ngắn", projectPitch: "cũng ngắn" }),
    );
    expect(tooShort.jd).toContain("50");
    expect(tooShort.projectPitch).toContain("50");

    const tooLong = validateSessionForm(
      validValues({
        jd: "a".repeat(JD_MAX_CHARS + 1),
        projectPitch: "b".repeat(PITCH_MAX_CHARS + 1),
        skills: "c".repeat(SKILLS_MAX_CHARS + 1),
      }),
    );
    expect(tooLong.jd).toBeTruthy();
    expect(tooLong.projectPitch).toBeTruthy();
    expect(tooLong.skills).toBeTruthy();
  });

  it("chặn CV không phải PDF, rỗng hoặc lớn hơn 5 MB", () => {
    const docx = new File(["hello"], "cv.docx", {
      type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    });
    expect(validateSessionForm(validValues({ cv: docx })).cv).toContain("PDF");

    const emptyPdf = new File([], "empty.pdf", { type: "application/pdf" });
    expect(validateSessionForm(validValues({ cv: emptyPdf })).cv).toContain("rỗng");

    const bigBytes = new Uint8Array(CV_MAX_BYTES + 1);
    const bigPdf = new File([bigBytes], "big.pdf", { type: "application/pdf" });
    expect(validateSessionForm(validValues({ cv: bigPdf })).cv).toContain("5 MB");
  });
});

describe("SAMPLE_JDS", () => {
  it("có đủ 5 JD mẫu, mỗi JD nằm trong khoảng 600–1500 ký tự", () => {
    expect(SAMPLE_JDS).toHaveLength(5);
    for (const sample of SAMPLE_JDS) {
      expect(sample.content.length).toBeGreaterThanOrEqual(600);
      expect(sample.content.length).toBeLessThanOrEqual(1500);
    }
  });
});
