import { AlertCircle } from "lucide-react";
import { Link } from "react-router-dom";
import { failureMessageVi } from "../../api/errors";

interface FailedViewProps {
  failureCode: string | null;
}

export function FailedView({ failureCode }: FailedViewProps) {
  return (
    <section className="mx-auto max-w-xl space-y-5 rounded-2xl border border-danger-border bg-surface p-6 sm:p-8">
      <div className="flex items-start gap-3">
        <AlertCircle className="mt-0.5 h-5 w-5 shrink-0 text-danger" aria-hidden="true" />
        <div className="space-y-1.5">
          <h1 className="font-heading text-xl font-semibold text-ink">
            Không thể hoàn tất buổi phỏng vấn
          </h1>
          <p className="text-sm leading-relaxed text-ink-muted">{failureMessageVi(failureCode)}</p>
        </div>
      </div>
      <div>
        <Link
          to="/new"
          className="inline-flex min-h-[44px] items-center justify-center rounded-xl bg-primary px-5 py-2.5 text-sm font-semibold text-white transition-colors duration-150 hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2"
        >
          Tạo phiên phỏng vấn mới
        </Link>
      </div>
    </section>
  );
}
