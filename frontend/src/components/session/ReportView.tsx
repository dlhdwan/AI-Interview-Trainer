import { useEffect, useRef } from "react";
import type { EvaluationReport, StarRewrite } from "../../api/types";
import { IMPORTANCE_LABELS, JD_MATCH_STATUS_LABELS, SCORE_GROUP_LABELS } from "../../config/labels";
import { ProgressBar } from "../ProgressBar";
import { buttonClass } from "../ui/buttonClass";
import { ReportActions } from "./ReportActions";
import { TopicDetails } from "./TopicDetails";
import { formatScoreVi, reportHeadline } from "./reportText";

const PDF_TITLE = "Báo cáo phỏng vấn AI/ML";

const STAR_PARTS: ReadonlyArray<{ key: Exclude<keyof StarRewrite, "turn_id">; label: string }> = [
  { key: "situation", label: "Bối cảnh" },
  { key: "task", label: "Nhiệm vụ" },
  { key: "action", label: "Hành động" },
  { key: "result", label: "Kết quả" },
];

interface ReportViewProps {
  report: EvaluationReport;
}

function formatPercent(weight: number): string {
  return `${Math.round(weight * 100)}%`;
}

function Remarks({ title, lines, empty }: { title: string; lines: string[]; empty: string }) {
  return (
    <div>
      <h3 className="mb-1.5 font-semibold">{title}</h3>
      {lines.length > 0 ? (
        <ul className="space-y-2 text-ink-muted">
          {lines.map((line, index) => (
            <li key={index} className="break-words">
              {line}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-ink-muted">{empty}</p>
      )}
    </div>
  );
}

export function ReportView({ report }: ReportViewProps) {
  const rootRef = useRef<HTMLDivElement | null>(null);
  const { product_thinking: productThinking, style, versions } = report;

  // Bản PDF phải có đủ chi tiết: mở hết các chủ đề lúc in rồi đóng lại như cũ.
  useEffect(() => {
    let opened: HTMLDetailsElement[] = [];
    let pageTitle = document.title;

    const handleBeforePrint = () => {
      const closed = rootRef.current?.querySelectorAll<HTMLDetailsElement>("details:not([open])");
      opened = Array.from(closed ?? []);
      opened.forEach((item) => {
        item.open = true;
      });
      pageTitle = document.title;
      document.title = PDF_TITLE;
    };
    const handleAfterPrint = () => {
      opened.forEach((item) => {
        item.open = false;
      });
      opened = [];
      document.title = pageTitle;
    };

    window.addEventListener("beforeprint", handleBeforePrint);
    window.addEventListener("afterprint", handleAfterPrint);
    return () => {
      window.removeEventListener("beforeprint", handleBeforePrint);
      window.removeEventListener("afterprint", handleAfterPrint);
    };
  }, []);

  const planCount = report.improvement_plan.length;

  return (
    <div ref={rootRef}>
      <section className="grid lg:grid-cols-[1.1fr_1fr]">
        <div className="flex flex-col justify-center gap-5 bg-surface-subtle px-5 py-12 lg:py-16 lg:pl-[max(1.25rem,calc((100vw-1240px)/2))] lg:pr-12">
          <p className="font-semibold">Điểm kỹ thuật của bạn</p>
          {report.overall_score !== null ? (
            <p className="flex flex-wrap items-baseline gap-x-3.5">
              <span className="text-[7rem] font-bold leading-[0.95] tracking-[-0.055em] sm:text-[9rem] xl:text-[12.5rem]">
                {formatScoreVi(report.overall_score)}
              </span>
              <span className="text-2xl text-ink-muted">trên 10</span>
            </p>
          ) : null}
          <h1 className="max-w-[20em] text-balance text-2xl font-semibold leading-snug tracking-[-0.015em] sm:text-[1.875rem]">
            {reportHeadline(report.overall_score, report.group_scores)}
          </h1>
          <p className="max-w-[56ch] text-base text-ink-muted">{report.disclaimer}</p>
          <div className="print:hidden">
            <button type="button" onClick={() => window.print()} className={buttonClass("primary")}>
              Lưu báo cáo PDF
            </button>
          </div>
        </div>

        <div className="flex flex-col justify-center gap-5 bg-night px-5 py-12 text-white sm:px-10 lg:py-16 lg:pl-14 lg:pr-[max(1.25rem,calc((100vw-1240px)/2))] print:bg-white print:px-5 print:text-ink">
          <h2 className="title-section">
            {planCount > 1 ? `Ôn ${planCount} việc này trước` : "Nên ôn tiếp"}
          </h2>
          {planCount > 0 ? (
            <ol>
              {report.improvement_plan.map((line, index) => (
                <li
                  key={index}
                  className="break-words border-t border-night-line py-4 text-lg font-medium leading-snug"
                >
                  {line}
                </li>
              ))}
            </ol>
          ) : (
            <p className="text-night-muted print:text-ink-muted">Chưa có gợi ý ôn tập.</p>
          )}
        </div>
      </section>

      <section className="page-x grid gap-x-20 gap-y-12 py-16 lg:grid-cols-[1.2fr_1fr] lg:py-[4.5rem]">
        <div className="space-y-6">
          <h2 className="title-section">Điểm từng nhóm</h2>
          {report.group_scores.map(({ group, score, effective_weight: weight }) => (
            <div key={group} className="space-y-2">
              <p className="flex flex-wrap items-baseline gap-x-3">
                <span className="font-semibold">{SCORE_GROUP_LABELS[group]}</span>
                {score !== null ? (
                  <span className="text-base text-ink-muted">chiếm {formatPercent(weight)}</span>
                ) : null}
                <span
                  className={`ml-auto tabular-nums ${score === null ? "text-ink-muted" : "font-bold"}`}
                >
                  {score === null ? "Chưa chấm" : formatScoreVi(score)}
                </span>
              </p>
              <ProgressBar
                percent={(score ?? 0) * 10}
                label={`Điểm nhóm ${SCORE_GROUP_LABELS[group]}`}
              />
            </div>
          ))}
        </div>
        <div className="space-y-6">
          <h2 className="title-section">Nhận xét chung</h2>
          <Remarks title="Bạn làm tốt" lines={report.strengths} empty="Chưa có điểm nổi bật." />
          <Remarks title="Cần sửa" lines={report.weaknesses} empty="Không có điểm yếu lớn." />
          <Remarks title="Cách trình bày" lines={style.feedback} empty="Không có góp ý thêm." />
        </div>
      </section>

      <section className="page-x pb-16 lg:pb-[4.5rem]">
        <h2 className="title-section border-b-2 border-ink pb-3.5">Chi tiết từng chủ đề</h2>
        {report.topics.map((topic, index) => (
          <TopicDetails key={topic.topic_id} topic={topic} defaultOpen={index === 0} />
        ))}
      </section>

      <section className="page-x bg-surface-subtle py-16">
        <h2 className="title-section mb-6">Bạn khớp với công việc tới đâu</h2>
        <div
          role="region"
          aria-label="Bảng đối chiếu yêu cầu công việc"
          tabIndex={0}
          className="overflow-x-auto focus-ring"
        >
          <table className="w-full border-collapse text-left">
            <thead>
              <tr className="border-b-2 border-ink text-base">
                <th scope="col" className="w-[46%] pb-3 pr-4 font-semibold">
                  Yêu cầu
                </th>
                <th scope="col" className="hidden pb-3 pr-4 font-semibold sm:table-cell">
                  Mức độ
                </th>
                <th scope="col" className="pb-3 pr-4 font-semibold">
                  Kết quả
                </th>
                <th scope="col" className="pb-3 text-right font-semibold">
                  Điểm
                </th>
              </tr>
            </thead>
            <tbody>
              {report.jd_match.map((entry) => (
                <tr key={entry.jd_requirement_id} className="border-b border-border align-top">
                  <th scope="row" className="break-words py-4 pr-4 font-medium">
                    {entry.summary}
                    <span className="block text-base font-normal text-ink-muted sm:hidden">
                      {IMPORTANCE_LABELS[entry.importance]}
                    </span>
                  </th>
                  <td className="hidden py-4 pr-4 text-ink-muted sm:table-cell">{IMPORTANCE_LABELS[entry.importance]}</td>
                  <td className="py-4 pr-4 font-semibold">{JD_MATCH_STATUS_LABELS[entry.status]}</td>
                  <td
                    className={`py-4 text-right tabular-nums ${entry.score === null ? "text-ink-muted" : "font-bold"}`}
                  >
                    {entry.score === null ? "Không chấm" : formatScoreVi(entry.score)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="page-x grid gap-x-20 gap-y-14 py-16 lg:grid-cols-[1.2fr_1fr] lg:py-[4.5rem]">
        {style.star_rewrites.length > 0 ? (
          <div className="space-y-5">
            <h2 className="title-section">Thử nói lại theo STAR</h2>
            <p className="text-ink-muted">
              Viết lại từ chính câu trả lời của bạn. Chỗ nào cần số liệu, bạn tự điền số đã đo được.
            </p>
            {style.star_rewrites.map((star) => (
              <dl
                key={star.turn_id}
                className="space-y-3.5 border-t border-border pt-5 first-of-type:border-t-0 first-of-type:pt-0"
              >
                {STAR_PARTS.map(({ key, label }) => (
                  <div key={key} className="grid gap-x-5 gap-y-0.5 sm:grid-cols-[108px_1fr]">
                    <dt className="font-semibold">{label}</dt>
                    <dd className="min-w-0 break-words">{star[key]}</dd>
                  </div>
                ))}
              </dl>
            ))}
          </div>
        ) : null}

        {/* Tư duy sản phẩm luôn đứng riêng, không cộng vào điểm kỹ thuật. */}
        <div data-testid="product-thinking-section" className="space-y-4">
          <h2 className="title-section">Tư duy sản phẩm</h2>
          <p className="text-ink-muted">Phần này xem riêng, không cộng vào điểm kỹ thuật.</p>
          <p className="break-words">{productThinking.summary}</p>
          {productThinking.criteria.length > 0 ? (
            <ul className="space-y-4">
              {productThinking.criteria.map((item, index) => (
                <li key={index} className="space-y-2.5 border-t border-border pt-4">
                  <p>
                    <span className="font-semibold">
                      {item.observed ? "Đã thể hiện" : "Chưa thể hiện"}:
                    </span>{" "}
                    <span className="break-words">{item.criterion}</span>
                  </p>
                  {item.evidence_quote ? (
                    <blockquote className="break-words rounded-xl bg-surface-subtle px-5 py-4">
                      “{item.evidence_quote}”
                    </blockquote>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      </section>

      <p className="page-x break-words pb-10 text-base text-ink-muted">
        Ngân hàng câu hỏi <span translate="no">{versions.bank_version}</span>, mô hình{" "}
        <span translate="no">{Array.from(new Set(Object.values(versions.models))).join(", ")}</span>,
        prompt{" "}
        <span translate="no">
          {Object.entries(versions.prompts)
            .map(([role, version]) => `${role} ${version}`)
            .join(", ")}
        </span>
        .
      </p>

      <ReportActions sessionId={report.session_id} />
    </div>
  );
}
