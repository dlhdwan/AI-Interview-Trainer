export type ButtonVariant = "primary" | "secondary" | "light" | "outline-night" | "danger";

const BASE =
  "inline-flex min-h-[52px] items-center justify-center gap-2.5 rounded-[10px] px-6 text-base font-semibold transition-colors duration-150 disabled:cursor-not-allowed disabled:opacity-60";

const VARIANTS: Record<ButtonVariant, string> = {
  primary: "bg-primary text-white hover:bg-primary-hover focus-ring",
  secondary: "border border-border-strong bg-surface text-ink hover:bg-surface-subtle focus-ring",
  light: "bg-white text-ink hover:bg-surface-subtle focus-ring",
  "outline-night": "border border-night-line text-white hover:bg-night-raised focus-ring",
  danger: "bg-danger text-white hover:bg-danger/90 focus-ring",
};

/** Lớp Tailwind dùng chung cho nút và link trông như nút. */
export function buttonClass(variant: ButtonVariant, extra = ""): string {
  return `${BASE} ${VARIANTS[variant]} ${extra}`.trim();
}
