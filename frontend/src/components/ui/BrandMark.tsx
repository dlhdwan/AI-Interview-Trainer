/** Logo: bong bóng hội thoại có sóng âm bên trong. Cùng hình với `public/favicon.svg`. */
export function BrandMark() {
  return (
    <svg viewBox="0 0 32 32" aria-hidden="true" className="h-8 w-8 shrink-0 sm:h-9 sm:w-9">
      <path
        className="fill-primary"
        d="M16 2C8 2 2 7.6 2 15c0 4 1.8 7.4 4.7 9.7L6 29.2c-.1.9.8 1.5 1.6 1.1l5.2-2.6c1 .2 2.1.3 3.2.3 8 0 14-5.6 14-13S24 2 16 2z"
      />
      <g className="fill-white">
        <rect x="8.5" y="11.5" width="3.4" height="7" rx="1.7" />
        <rect x="14.3" y="7.5" width="3.4" height="15" rx="1.7" />
        <rect x="20.1" y="10" width="3.4" height="10" rx="1.7" />
      </g>
    </svg>
  );
}
