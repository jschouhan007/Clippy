import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  darkMode: "class",
  theme: {
    extend: {
      fontFamily: {
        sans: [
          "Inter",
          '"Segoe UI"',
          "ui-sans-serif",
          "system-ui",
          "-apple-system",
          "BlinkMacSystemFont",
          "sans-serif",
        ],
        mono: [
          '"JetBrains Mono"',
          '"Cascadia Code"',
          "ui-monospace",
          "SFMono-Regular",
          "Menlo",
          "Monaco",
          "Consolas",
          "monospace",
        ],
      },
      colors: {
        background: "var(--background)",
        foreground: "var(--foreground)",
        cf: {
          bg: "rgb(var(--cf-bg) / <alpha-value>)",
          panel: "rgb(var(--cf-panel) / <alpha-value>)",
          deep: "rgb(var(--cf-deep) / <alpha-value>)",
          border: "rgb(var(--cf-border) / <alpha-value>)",
          text: "rgb(var(--cf-text) / <alpha-value>)",
          muted: "rgb(var(--cf-muted) / <alpha-value>)",
          dim: "rgb(var(--cf-dim) / <alpha-value>)",
          accent: "rgb(var(--cf-accent) / <alpha-value>)",
          "accent-bright": "rgb(var(--cf-accent-bright) / <alpha-value>)",
          "accent-ink": "rgb(var(--cf-accent-ink) / <alpha-value>)",
          moss: "rgb(var(--cf-moss) / <alpha-value>)",
          raised: "rgb(var(--cf-raised) / <alpha-value>)",
          "raised-hover": "rgb(var(--cf-raised-hover) / <alpha-value>)",
          error: "rgb(var(--cf-error) / <alpha-value>)",
          warn: "rgb(var(--cf-warn) / <alpha-value>)",
        },
      },
    },
  },
  plugins: [],
};
export default config;
