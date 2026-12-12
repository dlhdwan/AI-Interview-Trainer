interface WaveformProps {
  bars?: number;
  /** Sóng chuyển động: micro đang bật hoặc hệ thống đang làm việc. */
  live?: boolean;
  /** Nằm phẳng khi chưa có tiếng. */
  flat?: boolean;
  /** Độ lớn tiếng nói 0–1; bỏ trống thì sóng cao hết cỡ. */
  level?: number;
  /** Lớp màu của thanh, ví dụ `bg-mic`. */
  barClass: string;
  className?: string;
}

/** Chiều cao thanh thứ `index`: hình bao thấp dần về hai đầu, cố định để không nhảy khi render lại. */
function barHeight(index: number, total: number): number {
  const ripple = Math.abs(Math.sin(index * 0.62) * Math.cos(index * 0.23 + 0.5));
  const envelope = Math.sin((Math.PI * (index + 1)) / (total + 1));
  return Math.round(12 + 88 * ripple * envelope);
}

/** Sóng âm trang trí, điểm nhận diện của sản phẩm. Trình đọc màn hình bỏ qua. */
export function Waveform({
  bars = 48,
  live = false,
  flat = false,
  level,
  barClass,
  className = "",
}: WaveformProps) {
  return (
    <div
      aria-hidden="true"
      className={`flex items-center gap-[clamp(2px,0.4vw,6px)] transition-transform duration-200 ${className}`}
      style={level === undefined ? undefined : { transform: `scaleY(${0.15 + 0.85 * level})` }}
    >
      {Array.from({ length: bars }, (_, index) => (
        <span
          key={index}
          className={`min-w-0 flex-1 rounded-full ${barClass} ${live ? "wave-live" : ""}`}
          style={{
            height: flat ? "6px" : `${barHeight(index, bars)}%`,
            animationDelay: `${-(index % 9) * 0.12}s`,
          }}
        />
      ))}
    </div>
  );
}
