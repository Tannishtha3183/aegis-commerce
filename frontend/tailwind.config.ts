import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
    "./components/**/*.{js,ts,jsx,tsx,mdx}",
    "./lib/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        alabaster: "#F8F8F4",
        mist: "#E8EFE9",
        sage: "#477D69",
        sageDeep: "#366252",
        celadon: "#B7D8C8",
        ink: "#273B33",
        muted: "#77847B",
        lavender: "#DCD9F5",
        lavenderInk: "#4E478C",
        sand: "#F2E6D9",
        sandInk: "#8F5438",
        line: "#E1E5DF",
      },
      fontFamily: {
        display: ["var(--font-display)", "system-ui", "sans-serif"],
        sans: ["var(--font-sans)", "system-ui", "sans-serif"],
        mono: ["var(--font-mono)", "ui-monospace", "monospace"],
      },
      boxShadow: {
        soft: "0 1px 2px rgba(39, 59, 51, 0.04), 0 8px 24px -12px rgba(39, 59, 51, 0.08)",
        elevated: "0 2px 6px rgba(39, 59, 51, 0.05), 0 18px 42px -18px rgba(39, 59, 51, 0.14)",
        modal: "0 24px 64px -16px rgba(39, 59, 51, 0.22), 0 4px 16px -4px rgba(39, 59, 51, 0.08)",
      },
      borderRadius: {
        sheet: "20px",
      },
    },
  },
  plugins: [],
};

export default config;
