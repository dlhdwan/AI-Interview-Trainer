/** Logo: ứng viên (đầu tròn) và AI (đầu vuông có mắt) trong khung thoại, cái bàn là thanh tiến độ luyện tập. */
export function BrandMark() {
  return (
    <svg viewBox="0 0 32 32" fill="none" aria-hidden="true" className="h-8 w-8 shrink-0">
      <path className="fill-primary" d="M9 0h14a9 9 0 0 1 9 9v14a9 9 0 0 1-9 9H0V9a9 9 0 0 1 9-9Z" />
      <path fill="#fff" d="M3 22v-2a6 6 0 0 1 12 0v2ZM17 22v-2a6 6 0 0 1 12 0v2Z" />
      <circle cx="9" cy="8" r="4" fill="#fff" />
      <rect x="18" y="4" width="10" height="8" rx="2.5" fill="#fff" />
      <circle className="fill-primary" cx="21" cy="8" r="1.2" />
      <circle className="fill-primary" cx="25" cy="8" r="1.2" />
      <rect className="fill-primary-line" x="3" y="24" width="26" height="3" rx="1.5" />
      <rect x="3" y="24" width="17" height="3" rx="1.5" fill="#fff" />
    </svg>
  );
}
