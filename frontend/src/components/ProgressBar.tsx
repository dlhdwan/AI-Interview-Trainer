type ProgressTone = "primary" | "sage" | "amber" | "danger";
type ProgressSize = "sm" | "md";

interface ProgressBarProps {
  percent: number;
  label: string;
  tone?: ProgressTone;
  size?: ProgressSize;
}

const WIDTH_CLASSES: readonly string[] = [
  "w-0",
  "w-[5%]",
  "w-[10%]",
  "w-[15%]",
  "w-[20%]",
  "w-[25%]",
  "w-[30%]",
  "w-[35%]",
  "w-[40%]",
  "w-[45%]",
  "w-[50%]",
  "w-[55%]",
  "w-[60%]",
  "w-[65%]",
  "w-[70%]",
  "w-[75%]",
  "w-[80%]",
  "w-[85%]",
  "w-[90%]",
  "w-[95%]",
  "w-full",
];

const TONE_CLASSES: Record<ProgressTone, string> = {
  primary: "bg-primary",
  sage: "bg-sage-ink",
  amber: "bg-amber-accent",
  danger: "bg-danger",
};

const SIZE_CLASSES: Record<ProgressSize, string> = {
  sm: "h-2",
  md: "h-2.5",
};

function widthClassForPercent(percent: number): string {
  const clamped = Math.max(0, Math.min(100, percent));
  const step = Math.round((clamped / 100) * (WIDTH_CLASSES.length - 1));
  return WIDTH_CLASSES[step] ?? "w-0";
}

export function ProgressBar({
  percent,
  label,
  tone = "primary",
  size = "md",
}: ProgressBarProps) {
  const clamped = Math.max(0, Math.min(100, Math.round(percent)));
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={clamped}
      className={`${SIZE_CLASSES[size]} w-full overflow-hidden rounded-full bg-surface-subtle`}
    >
      <div
        className={`h-full rounded-full transition-[width] duration-500 ease-out ${TONE_CLASSES[tone]} ${widthClassForPercent(clamped)}`}
      />
    </div>
  );
}
