import { describe, expect, it } from "vitest";
import { CV_MAX_BYTES, JD_MAX_CHARS } from "../config/limits";
import { SAMPLE_JDS } from "../data/sampleJds";
import { hasFormErrors, validateSessionForm, type SessionFormValues } from "./sessionForm";

function sampleCv(name = "cv.pdf", type = "application/pdf"): File {
  return new File(["%PDF-1.4 sample content"], name, { type });
}

function validValues(overrides?: Partial<SessionFormValues>): SessionFormValues {
  return {
    jd: "J".repeat(80),
    cv: sampleCv(),
    technicalLanguage: "vi",
    hrLanguage: "en",
    consent: true,
    ...overrides,
  };
}

describe("validateSessionForm", () => {
  it("chấp nhận dữ liệu hợp lệ với CV .pdf, .docx và .tex", () => {
    const pdfErrors = validateSessionForm(validValues({ cv: sampleCv("cv.pdf", "application/pdf") }));
    expect(hasFormErrors(pdfErrors)).toBe(false);

    const docxErrors = validateSessionForm(
      validValues({
        cv: sampleCv(
          "cv.docx",
          "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
      }),
    );
    expect(hasFormErrors(docxErrors)).toBe(false);

    const texErrors = validateSessionForm(
      validValues({ cv: sampleCv("cv.tex", "application/x-tex") }),
    );
    expect(hasFormErrors(texErrors)).toBe(false);
  });

  it("chặn khi thiếu JD, thiếu CV hoặc chưa tích đồng ý", () => {
    const errors = validateSessionForm(
      validValues({ jd: "   ", cv: null, consent: false }),
    );
    expect(errors.jd).toBeTruthy();
    expect(errors.cv).toContain("CV");
    expect(errors.consent).toBeTruthy();
  });

  it("chặn JD quá ngắn hoặc quá dài", () => {
    const tooShort = validateSessionForm(validValues({ jd: "ngắn" }));
    expect(tooShort.jd).toContain("50");

    const tooLong = validateSessionForm(validValues({ jd: "a".repeat(JD_MAX_CHARS + 1) }));
    expect(tooLong.jd).toBeTruthy();
  });

  it("chặn CV định dạng .doc, .txt, .png không được hỗ trợ", () => {
    const legacyDoc = new File(["legacy doc content"], "old.doc", { type: "application/msword" });
    const legacyMsg = validateSessionForm(validValues({ cv: legacyDoc })).cv;
    expect(legacyMsg).toContain(".doc");
    expect(legacyMsg).toContain(".docx");

    const txtFile = new File(["plain text"], "notes.txt", { type: "text/plain" });
    const txtMsg = validateSessionForm(validValues({ cv: txtFile })).cv;
    expect(txtMsg).toContain("PDF");
    expect(txtMsg).toContain(".docx");
    expect(txtMsg).toContain(".tex");

    const pngFile = new File(["fake png"], "scan.png", { type: "image/png" });
    const pngMsg = validateSessionForm(validValues({ cv: pngFile })).cv;
    expect(pngMsg).toContain("PDF");
    expect(pngMsg).toContain(".docx");
    expect(pngMsg).toContain(".tex");
  });

  it("chặn CV rỗng hoặc lớn hơn 5 MB", () => {
    const emptyPdf = new File([], "empty.pdf", { type: "application/pdf" });
    expect(validateSessionForm(validValues({ cv: emptyPdf })).cv).toContain("rỗng");

    const emptyDocx = new File([], "empty.docx", {
      type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    });
    expect(validateSessionForm(validValues({ cv: emptyDocx })).cv).toContain("rỗng");

    const bigBytes = new Uint8Array(CV_MAX_BYTES + 1);
    const bigPdf = new File([bigBytes], "big.pdf", { type: "application/pdf" });
    expect(validateSessionForm(validValues({ cv: bigPdf })).cv).toContain("5 MB");
  });

  it("chấp nhận cả hai tổ hợp ngôn ngữ HR và kỹ thuật hợp lệ", () => {
    const errors = validateSessionForm(
      validValues({ hrLanguage: "vi", technicalLanguage: "en" }),
    );
    expect(hasFormErrors(errors)).toBe(false);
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
