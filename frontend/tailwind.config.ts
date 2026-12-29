import type { Config } from "tailwindcss";

// Lumen design system.
//
// Brand colours are sampled from the official AfyaCall logo: a deep teal
// (#0F3F43) and a fresh lime (#AACE3A). The `brand` and `lime` scales are
// fixed hex values for brand moments (logo tiles, hero panels).
//
// Everything a page uses for surfaces, text, lines, actions and status is a
// *semantic* token backed by a CSS variable (see globals.css), so Light and
// Dark themes swap in one place. Variables hold space-separated RGB channels
// so Tailwind's opacity modifiers keep working (bg-accent/10, ...).
const v = (name: string) => `rgb(var(--${name}) / <alpha-value>)`;

const config: Config = {
  darkMode: "class",
  content: ["./src/**/*.{js,ts,jsx,tsx,mdx}"],
  theme: {
    extend: {
      colors: {
        brand: {
          50: "#eef7f3",
          100: "#d7ebe2",
          200: "#adcfc9",
          300: "#7fb0ab",
          400: "#4f8c8a",
          500: "#1f6b6b",
          600: "#155457",
          700: "#123f42",
          800: "#0f3f43", // logo teal
          900: "#0a2c2f",
          950: "#061c1e",
        },
        lime: {
          50: "#f6faec",
          100: "#e9f4cd",
          200: "#d5eb9f",
          300: "#bcdd69",
          400: "#aace3a", // logo green
          500: "#93bf28",
          600: "#729720",
          700: "#57731e",
          800: "#485c1e",
          900: "#3d4e1e",
        },
        canvas: v("canvas"),
        ink: { DEFAULT: v("ink"), muted: v("ink-muted"), faint: v("ink-faint") },
        surface: {
          DEFAULT: v("surface"),
          subtle: v("surface-subtle"),
          sunken: v("surface-sunken"),
          raised: v("surface-raised"),
        },
        line: { DEFAULT: v("line"), strong: v("line-strong") },
        accent: {
          DEFAULT: v("accent"),
          hover: v("accent-hover"),
          fg: v("accent-fg"),
          soft: v("accent-soft"),
          ink: v("accent-ink"),
        },
        highlight: v("highlight"),
        focus: v("focus"),
        success: { DEFAULT: v("success"), soft: v("success-soft"), ink: v("success-ink") },
        warning: { DEFAULT: v("warning"), soft: v("warning-soft"), ink: v("warning-ink") },
        danger: { DEFAULT: v("danger"), soft: v("danger-soft"), ink: v("danger-ink") },
        info: { DEFAULT: v("info"), soft: v("info-soft"), ink: v("info-ink") },
      },
      fontFamily: {
        sans: [
          "var(--font-inter)",
          "-apple-system",
          "BlinkMacSystemFont",
          "Segoe UI",
          "Roboto",
          "Helvetica Neue",
          "Arial",
          "sans-serif",
        ],
        mono: ["ui-monospace", "SFMono-Regular", "Menlo", "Consolas", "monospace"],
      },
      boxShadow: {
        soft: "0 1px 2px 0 rgb(var(--shadow) / 0.05), 0 1px 3px 0 rgb(var(--shadow) / 0.07)",
        card: "0 1px 2px 0 rgb(var(--shadow) / 0.04), 0 8px 24px -12px rgb(var(--shadow) / 0.12)",
        lifted: "0 16px 40px -12px rgb(var(--shadow) / 0.28), 0 4px 12px -4px rgb(var(--shadow) / 0.12)",
        glow: "0 0 0 4px rgb(var(--highlight) / 0.18)",
        "inner-line": "inset 0 1px 0 0 rgb(255 255 255 / 0.06)",
      },
      borderRadius: {
        xl: "0.875rem",
        "2xl": "1.25rem",
      },
      keyframes: {
        "fade-in": { from: { opacity: "0" }, to: { opacity: "1" } },
        "slide-up": {
          from: { opacity: "0", transform: "translateY(8px)" },
          to: { opacity: "1", transform: "translateY(0)" },
        },
        "slide-in-right": {
          from: { opacity: "0", transform: "translateX(24px)" },
          to: { opacity: "1", transform: "translateX(0)" },
        },
        "slide-in-left": {
          from: { opacity: "0", transform: "translateX(-24px)" },
          to: { opacity: "1", transform: "translateX(0)" },
        },
        "sheet-up": {
          from: { opacity: "0", transform: "translateY(32px)" },
          to: { opacity: "1", transform: "translateY(0)" },
        },
        "scale-in": {
          from: { opacity: "0", transform: "scale(0.97)" },
          to: { opacity: "1", transform: "scale(1)" },
        },
        shimmer: {
          "0%": { backgroundPosition: "-400px 0" },
          "100%": { backgroundPosition: "400px 0" },
        },
        indeterminate: {
          "0%": { transform: "translateX(-100%)" },
          "100%": { transform: "translateX(300%)" },
        },
      },
      animation: {
        "fade-in": "fade-in 0.25s ease-out",
        "slide-up": "slide-up 0.35s cubic-bezier(0.16, 1, 0.3, 1)",
        "slide-in-right": "slide-in-right 0.3s cubic-bezier(0.16, 1, 0.3, 1)",
        "slide-in-left": "slide-in-left 0.3s cubic-bezier(0.16, 1, 0.3, 1)",
        "sheet-up": "sheet-up 0.3s cubic-bezier(0.16, 1, 0.3, 1)",
        "scale-in": "scale-in 0.18s cubic-bezier(0.16, 1, 0.3, 1)",
        shimmer: "shimmer 1.4s linear infinite",
        indeterminate: "indeterminate 1.6s ease-in-out infinite",
      },
    },
  },
  plugins: [],
};

export default config;
