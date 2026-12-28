import type { Config } from "tailwindcss";

// Colors are driven by CSS variables defined in src/index.css,
// so light/dark are a matter of swapping those variables, not editing components.
export default {
  darkMode: ["class"],
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        border: "hsl(var(--border))",
        background: "hsl(var(--background))",
        foreground: "hsl(var(--foreground))",
        bubble: "hsl(var(--bubble))",
        evidence: "hsl(var(--evidence))",
        destructive: "hsl(var(--destructive))",
        marker: {
          DEFAULT: "hsl(var(--marker))",
          foreground: "hsl(var(--marker-foreground))",
        },
        muted: {
          foreground: "hsl(var(--muted-foreground))",
        },
      },
      fontFamily: {
        sans: ['"Mona Sans Variable"', "system-ui", "sans-serif"],
      },
    },
  },
  plugins: [],
} satisfies Config;
