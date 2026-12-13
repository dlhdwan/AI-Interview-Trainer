import { Link } from "react-router-dom";
import type { Stage } from "../api/types";
import { ProgressBar } from "../components/ProgressBar";
import { Waveform } from "../components/ui/Waveform";
import { buttonClass } from "../components/ui/buttonClass";
import { SCORE_GROUP_LABELS, STAGE_LABELS } from "../config/labels";
import { useByokStore } from "../store/byokStore";
import { useSessionStore } from "../store/sessionStore";

const STAGES: ReadonlyArray<{ stage: Stage; note: string }> = [
  { stage: "intro_project", note: "Bản thân và dự án nổi bật" },
  { stage: "project_deep_dive", note: "Vì sao bạn chọn cách làm đó" },
  { stage: "skills", note: "Công cụ bạn ghi trong CV" },
  { stage: "technical", note: "Kiến thức nền AI/ML" },
  { stage: "jd_gap", note: "Điểm trong JD chưa được hỏi" },
  { stage: "scenario", note: "Xử lý việc thực tế" },
];

const SAMPLE_SCORES = [
  { name: SCORE_GROUP_LABELS.project, score: 8.0 },
  { name: SCORE_GROUP_LABELS.skills_technical, score: 7.1 },
  { name: SCORE_GROUP_LABELS.jd_gap, score: 5.5 },
  { name: SCORE_GROUP_LABELS.scenario, score: 7.5 },
] as const;

/** Mỗi giai đoạn có một dáng sóng riêng, cố định. */
function stageBars(stageIndex: number): number[] {
  return Array.from({ length: 11 }, (_, bar) =>
    Math.round(8 + 34 * Math.abs(Math.sin((bar + 1) * (0.5 + stageIndex * 0.17) + stageIndex))),
  );
}

export function HomePage() {
  const notice = useSessionStore((state) => state.notice);
  const setNotice = useSessionStore((state) => state.setNotice);
  const hours = useByokStore((state) => state.appConfig?.service_hours);

  return (
    <>
      {notice ? (
        <div
          role="status"
          className="page-x flex items-center justify-between gap-4 bg-primary-soft py-2 font-medium"
        >
          <span>{notice}</span>
          <button
            type="button"
            onClick={() => setNotice(null)}
            className="inline-flex min-h-[44px] items-center rounded px-3 text-base font-semibold underline underline-offset-4 focus-ring"
          >
            Đóng
          </button>
        </div>
      ) : null}

      <section className="grid items-center gap-x-14 lg:grid-cols-[1fr_1.1fr] lg:px-5 lg:pb-16 lg:pt-6 xl:gap-x-[4.5rem] min-[1280px]:px-[calc((100%-1240px)/2)]">
        <div className="flex flex-col justify-center gap-6 px-5 pb-14 pt-10 lg:p-0">
          <h1 className="text-balance text-[2.25rem] font-bold leading-[1.12] tracking-[-0.025em] sm:text-[2.75rem] xl:text-[3.375rem]">
            Tập phỏng vấn AI/ML bằng chính giọng nói của bạn
          </h1>
          <p className="max-w-[44ch] text-lg text-ink-muted">
            Gửi mô tả công việc và CV. AI hỏi về đúng dự án bạn đã làm, vặn lại khi bạn trả lời chưa
            rõ, rồi chấm điểm từng chủ đề.
          </p>
          <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
            <Link to="/new" className={buttonClass("primary")}>
              Vào phòng phỏng vấn
            </Link>
            <a
              href="#bao-cao-mau"
              className="inline-flex min-h-[44px] items-center rounded font-semibold text-primary underline-offset-4 hover:underline focus-ring"
            >
              Xem báo cáo mẫu
            </a>
          </div>
          <p className="text-base text-ink-muted">
            {hours ? `Mở cửa từ ${hours.open_hour}h đến ${hours.close_hour}h mỗi ngày. ` : ""}
            Không cần tạo tài khoản.
          </p>
        </div>

        <div className="flex flex-col justify-between gap-10 bg-night px-5 py-10 text-white sm:px-10 lg:min-h-[560px] lg:rounded-[28px] xl:p-12">
          <p className="flex flex-wrap justify-between gap-2 text-base text-night-muted">
            <span>{STAGE_LABELS.project_deep_dive}</span>
            <span>Buổi phỏng vấn mẫu</span>
          </p>
          <p className="text-balance text-2xl font-semibold leading-snug tracking-[-0.01em] xl:text-[2rem]">
            Mô hình của bạn đạt accuracy 95% nhưng người dùng vẫn báo kết quả sai. Bạn kiểm tra gì
            trước?
          </p>
          <div className="space-y-5">
            <Waveform live bars={44} barClass="bg-mic" className="h-28 lg:h-36" />
            <p className="flex items-center gap-3 text-base">
              <span aria-hidden="true" className="h-3 w-3 rounded-full bg-mic" />
              <span className="font-semibold">Đang nghe bạn trả lời</span>
              <span className="ml-auto tabular-nums text-night-muted">0:42</span>
            </p>
          </div>
        </div>
      </section>

      <section className="page-x bg-surface-subtle py-16 lg:py-[4.5rem]">
        <h2 className="title-section mb-9 text-balance">
          Một buổi đi qua sáu phần, tối đa 10 chủ đề chính
        </h2>
        <ol className="grid grid-cols-2 gap-x-5 gap-y-8 md:grid-cols-3 lg:grid-cols-6">
          {STAGES.map(({ stage, note }, index) => (
            <li key={stage} className="flex flex-col gap-2.5">
              <span aria-hidden="true" className="flex h-11 items-center gap-1">
                {stageBars(index).map((height, bar) => (
                  <span
                    key={bar}
                    className="w-[5px] rounded-full bg-ink"
                    style={{ height: `${height}px` }}
                  />
                ))}
              </span>
              <span className="font-semibold leading-snug">{STAGE_LABELS[stage]}</span>
              <span className="text-base leading-normal text-ink-muted">{note}</span>
            </li>
          ))}
        </ol>
      </section>

      <section
        id="bao-cao-mau"
        className="page-x grid scroll-mt-4 gap-12 py-16 lg:grid-cols-[1fr_1.4fr] lg:gap-[4.5rem] lg:py-20"
      >
        <div className="space-y-4">
          <h2 className="title-section text-balance">Xong buổi, bạn biết ngay cần ôn gì</h2>
          <p className="flex items-baseline gap-2.5">
            <span className="text-[5.5rem] font-bold leading-none tracking-[-0.05em] lg:text-[8.5rem]">
              7,2
            </span>
            <span className="text-xl text-ink-muted">trên 10</span>
          </p>
          <p className="max-w-[40ch] text-ink-muted">
            Số liệu minh họa. Điểm do AI chấm, chỉ dùng để luyện tập.
          </p>
        </div>
        <div className="space-y-5">
          {SAMPLE_SCORES.map(({ name, score }) => (
            <div key={name} className="space-y-2">
              <p className="flex justify-between gap-4 font-semibold">
                <span>{name}</span>
                <span className="tabular-nums">{score.toFixed(1).replace(".", ",")}</span>
              </p>
              <ProgressBar percent={score * 10} label={`Điểm mẫu phần ${name}`} />
            </div>
          ))}
          <div className="!mt-8 border-t border-border pt-6">
            <p className="mb-2 font-semibold">Nên ôn tiếp</p>
            <p className="text-ink-muted">
              Cách đo độ trễ p95, lượng tử hóa mô hình và tự đưa một mô hình nhỏ lên cloud.
            </p>
          </div>
        </div>
      </section>

      <section className="page-x flex flex-wrap items-center justify-between gap-x-16 gap-y-8 bg-night py-16 text-white lg:py-[4.5rem]">
        <div className="min-w-0 flex-1 basis-[420px] space-y-3.5">
          <h2 className="title-section text-balance">Không giữ CV, không giữ giọng nói</h2>
          <p className="max-w-[60ch] text-night-muted">
            Họ tên, email, số điện thoại và tên trường được ẩn trước khi AI đọc. Nội dung buổi phỏng
            vấn tự xóa trong vòng 24 giờ, hoặc xóa ngay khi bạn muốn.
          </p>
        </div>
        <Link to="/new" className={buttonClass("light")}>
          Vào phòng phỏng vấn
        </Link>
      </section>
    </>
  );
}
