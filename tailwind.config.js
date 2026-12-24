// Gerar o CSS: veja scripts/build_css.sh
module.exports = {
  content: ["./app/dashboard/templates/**/*.html", "./app/dashboard/static/app.js"],
  safelist: ["badge-V", "badge-E", "badge-D"],
  theme: {
    extend: {
      colors: { brand: {
        bg: "#08090D", surface: "#0F121A", card: "#131722", border: "rgba(255,255,255,0.08)",
        mint: "#00F59B", mintDark: "#10B981", accent: "#5BE38F", cyan: "#38BDF8",
        text: "#EEF1F8", muted: "#94A3B8", subtle: "#8695AB",
      } },
      fontFamily: {
        sans: ['"Plus Jakarta Sans"', "system-ui", "sans-serif"],
        display: ['"Outfit"', "system-ui", "sans-serif"],
        mono: ['"JetBrains Mono"', "monospace"],
      },
      boxShadow: {
        "glow-mint": "0 0 35px -5px rgba(0,245,155,0.25)",
        "glow-cyan": "0 0 35px -5px rgba(56,189,248,0.25)",
        "card-elevated": "0 20px 40px -15px rgba(0,0,0,0.7)",
      },
    },
  },
};
