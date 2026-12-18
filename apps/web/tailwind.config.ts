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
          '"Segoe UI Variable Text"',
          '"Segoe UI Variable"',
          '"Plus Jakarta Sans"',
          '"Nunito Sans"',
          '"Segoe UI"',
          "ui-sans-serif",
          "system-ui",
          "-apple-system",
          "BlinkMacSystemFont",
          "sans-serif",
        ],
        display: [
          '"Segoe UI Variable Display"',
          '"Segoe UI Variable Text"',
          '"Plus Jakarta Sans"',
          '"Segoe UI"',
          "ui-sans-serif",
          "system-ui",
          "sans-serif",
        ],
        mono: [
          '"Segoe UI Variable Small"',
          '"Segoe UI Variable Text"',
          '"Segoe UI"',
          "ui-sans-serif",
          "system-ui",
          "sans-serif",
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
