/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: ['"Be Vietnam Pro"', "system-ui", "sans-serif"],
      },
      maxWidth: {
        page: "1240px",
      },
      colors: {
        surface: "rgb(var(--c-surface) / <alpha-value>)",
        "surface-subtle": "rgb(var(--c-surface-subtle) / <alpha-value>)",
        ink: "rgb(var(--c-ink) / <alpha-value>)",
        "ink-muted": "rgb(var(--c-ink-muted) / <alpha-value>)",
        border: "rgb(var(--c-border) / <alpha-value>)",
        "border-strong": "rgb(var(--c-border-strong) / <alpha-value>)",
        primary: "rgb(var(--c-primary) / <alpha-value>)",
        "primary-hover": "rgb(var(--c-primary-hover) / <alpha-value>)",
        "primary-soft": "rgb(var(--c-primary-soft) / <alpha-value>)",
        "primary-line": "rgb(var(--c-primary-line) / <alpha-value>)",
        night: "rgb(var(--c-night) / <alpha-value>)",
        "night-raised": "rgb(var(--c-night-raised) / <alpha-value>)",
        "night-line": "rgb(var(--c-night-line) / <alpha-value>)",
        "night-muted": "rgb(var(--c-night-muted) / <alpha-value>)",
        mic: "rgb(var(--c-mic) / <alpha-value>)",
        danger: "rgb(var(--c-danger) / <alpha-value>)",
        "danger-soft": "rgb(var(--c-danger-soft) / <alpha-value>)",
      },
    },
  },
  plugins: [],
};
