/** Tekly — "Liquid Clay Studio" theme, ported verbatim from the Stitch export. */
import plugin from "tailwindcss/plugin";
import { cssVars, themeColors } from "./theme.tokens.js";

const T = themeColors();
const { light, dark } = cssVars();

/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  darkMode: "class",
  theme: {
    extend: {
      keyframes: { 'drawer-in': { from: { transform: 'translateX(100%)' }, to: { transform: 'translateX(0)' } } },
      animation: { 'drawer-in': 'drawer-in .3s cubic-bezier(.16,1,.3,1)' },
      colors: {
        // Printed-document previews (receipts, estimates) stay white paper in dark mode too.
        paper: "#ffffff",
        "paper-ink": "#14213f",   // text on a paper preview: stays dark in dark mode too
        // Tekly Go's camera and photo viewers: a near-black stage with white controls, in both themes.
        camera: { DEFAULT: "#0b1020", ink: "#ffffff" },
        surface: "#faf8ff",
        "surface-dim": "#cdd9ff",
        "surface-bright": "#faf8ff",
        "surface-container-lowest": "#ffffff",
        "surface-container-low": "#f2f3ff",
        "surface-container": "#eaedff",
        "surface-container-high": "#e2e7ff",
        "surface-container-highest": "#dae2ff",
        "surface-variant": "#dae2ff",
        outline: "#727784",
        "outline-variant": "#c2c6d5",
        primary: "#0059ba",
        "primary-container": "#2c72d9",
        "on-primary": "#ffffff",
        "on-primary-container": "#fefcff",
        secondary: "#6848be",
        "secondary-container": "#a484fe",
        tertiary: "#00685d",
        "ink-primary": "#14213f",
        "ink-secondary": "#435577",
        "ink-tertiary": "#6c7a99",
        "ink-placeholder": "#9aa7c4",
        "status-new-bg": "rgba(79, 142, 247, 0.15)", "status-new-ink": "#326fd1",
        "status-diagnosed-bg": "rgba(44, 212, 192, 0.15)", "status-diagnosed-ink": "#0a9887",
        "status-waiting-bg": "rgba(251, 191, 86, 0.2)", "status-waiting-ink": "#b7791f",
        "status-repair-bg": "rgba(8, 145, 178, 0.12)", "status-repair-ink": "#0e7490",
        "status-ready-bg": "rgba(74, 222, 128, 0.18)", "status-ready-ink": "#1e8a44",
        "status-done-bg": "rgba(34, 197, 94, 0.18)", "status-done-ink": "#15803d",
        "status-overdue-bg": "rgba(251, 113, 133, 0.15)", "status-overdue-ink": "#be123c",
        "status-draft-bg": "rgba(108, 122, 153, 0.14)", "status-draft-ink": "#435577",
      },
      // Surfaces, borders, text, primary and soft tints resolve through theme tokens
      // (theme.tokens.js): `bg-white` is a surface, `text-white` stays white.
      backgroundColor: T.bg,
      borderColor: T.border,
      textColor: T.text,
      ringColor: T.ring,
      fontFamily: {
        sans: ["Geist Variable", "Geist", "Inter", "system-ui", "sans-serif"],
        mono: ["Geist Mono Variable", "Geist Mono", "JetBrains Mono", "ui-monospace", "monospace"],
      },
      // Tekly Go's five type steps (size/line-height): large title, title, body, subhead, caption.
      fontSize: {
        // Web app steps between Tailwind's own (xs 12, sm 14, base 16, xl 20, 2xl 24).
        "2xs": ["11px", { lineHeight: "16px" }],
        label: ["13px", { lineHeight: "20px" }],   // field labels and bylines on the work order
        md: ["15px", { lineHeight: "22px" }],
        title: ["17px", { lineHeight: "24px" }],
        display: ["28px", { lineHeight: "34px" }],
        hero: ["44px", { lineHeight: "1" }],   // the one big amount on a job (work-order drawer)
        "go-display": ["28px", { lineHeight: "34px" }],
        "go-title": ["20px", { lineHeight: "25px" }],
        "go-body": ["16px", { lineHeight: "22px" }],
        "go-sub": ["14px", { lineHeight: "19px" }],
        "go-caption": ["12px", { lineHeight: "16px" }],
      },
      // One corner system (design pass 1): 8px for every control (buttons, inputs, selects, filter
      // chips — rounded-lg and rounded-xl), 12px for cards and panels (rounded-2xl), 16px only for
      // large sheets (rounded-3xl). rounded-full stays for status badges, avatars and toggles.
      borderRadius: { lg: "8px", xl: "8px", "2xl": "12px", "3xl": "16px" },
      boxShadow: {
        // Shadows follow the theme (soft clay in light; quiet in dark, where surfaces carry depth).
        "clay-sm": "var(--sh-sm)",
        "clay-card": "var(--sh-card)",
        "clay-drawer": "var(--sh-drawer)",
        drawer: "var(--sh-menu)",   // used by menus and popovers
        menu: "var(--sh-menu)",
        control: "var(--sh-control)",             // a 34px control on the work order: lift + 1px ring
        "control-main": "var(--sh-control-main)",
        "specular-inset": "inset 0 1px 1.5px rgba(255, 255, 255, 0.9), inset 0 -1px 1px rgba(0, 0, 0, 0.03)",
        "2xs": "0 1px 2px rgba(20,33,63,.06)",
        xs: "0 1px 3px rgba(20,33,63,.08)",
      },
    },
  },
  plugins: [
    plugin(({ addBase }) => {
      // `.always-light` keeps a subtree in the light palette inside the dark app: previews of
      // customer-facing pages (which are always light) shown in Settings.
      addBase({ ":root": light, ".dark": { ...dark, "color-scheme": "dark" }, ".dark .always-light": { ...light, "color-scheme": "light", color: "rgb(var(--c-ink-primary))" } });
    }),
  ],
};
