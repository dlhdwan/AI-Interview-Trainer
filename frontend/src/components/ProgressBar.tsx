interface ProgressBarProps {
  percent: number;
  label: string;
  night?: boolean;
}

/** Thanh tiến độ hoặc thanh điểm (0–100). */
export function ProgressBar({ percent, label, night = false }: ProgressBarProps) {
  const value = Math.max(0, Math.min(100, Math.round(percent)));
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={value}
      className={`h-3 w-full overflow-hidden rounded-full ${night ? "bg-night-raised" : "bg-border"}`}
    >
      <div
        className={`h-full rounded-full transition-[width] duration-500 ease-out ${night ? "bg-white" : "bg-primary"}`}
        style={{ width: `${value}%` }}
      />
    </div>
  );
}
