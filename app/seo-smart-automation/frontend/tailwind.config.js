/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  darkMode: "class",
  theme: {
    extend: {
      fontFamily: {
        // Body: Helvetica (Arial on Windows, which is the same design). Headings: Coolvetica if present, else Helvetica.
        sans: ['"Helvetica Neue"', "Helvetica", "Arial", "sans-serif"],
        display: ["Coolvetica", '"Helvetica Neue"', "Helvetica", "Arial", "sans-serif"],
      },
      colors: {
        // Accent colour: orange. To switch to the lime-green look, change these five values (e.g. 500: "#a3e635").
        brand: { 50: "#fff1ea", 100: "#ffe0d0", 500: "#f4622b", 600: "#e0521c", 700: "#b93e12" },
        ink: "#141414",
        surface: "#f5f5f4",
        page: "#e7e9ea",
      },
      borderRadius: { "4xl": "2rem" },
      boxShadow: { soft: "0 1px 2px rgba(16,24,40,.04), 0 8px 24px -12px rgba(16,24,40,.10)" },
    },
  },
  plugins: [],
};
