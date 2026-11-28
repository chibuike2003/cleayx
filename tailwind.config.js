/** @type {import('tailwindcss').Config} */
// Clearyx design tokens — "editorial ledger": warm paper, ink, one evergreen accent,
// a confident serif for display and figures, a neutral grotesk for reading, hairline rules.
module.exports = {
  content: ['./templates/**/*.html', './static/clearyx.js'],
  theme: {
    extend: {
      colors: {
        paper: { DEFAULT: '#F5F2EA', 50: '#FBFAF6', 100: '#F5F2EA', 200: '#ECE7DB', 300: '#E0D9C8' },
        ink: { DEFAULT: '#16150F', 900: '#16150F', 800: '#2A2922', 700: '#45443B', 600: '#5C5A50', 500: '#6B685E', 400: '#8C897E', 300: '#C9C5B8' },
        line: { DEFAULT: '#E2DDD0', strong: '#CBC5B4' },
        accent: { DEFAULT: '#1E4D3B', 50: '#EEF3EF', 100: '#DCE7DF', 200: '#B7CEBF', 500: '#2F6B53', 600: '#1E4D3B', 700: '#163A2C', 800: '#0F281F' },
        brick: { DEFAULT: '#9F3A2C', 50: '#F8ECE9', 100: '#F0D6D0', 600: '#9F3A2C', 700: '#7E2C21' },
        ochre: { DEFAULT: '#8E5C0C', 50: '#F8F0E1', 100: '#F0E0BF', 600: '#8E5C0C', 700: '#74490A' },
      },
      fontFamily: {
        serif: ['Fraunces', 'Iowan Old Style', 'Georgia', 'serif'],
        sans: ['Inter', 'system-ui', '-apple-system', 'Segoe UI', 'Roboto', 'sans-serif'],
        mono: ['"IBM Plex Mono"', 'ui-monospace', 'SFMono-Regular', 'Menlo', 'monospace'],
      },
      fontSize: {
        'display-xl': ['clamp(3.25rem, 7.2vw, 6.75rem)', { lineHeight: '0.98', letterSpacing: '-0.035em' }],
        'display-lg': ['clamp(2.5rem, 5vw, 4.25rem)', { lineHeight: '1.02', letterSpacing: '-0.03em' }],
        'display': ['clamp(2rem, 3.4vw, 2.875rem)', { lineHeight: '1.08', letterSpacing: '-0.025em' }],
        'title': ['1.625rem', { lineHeight: '1.2', letterSpacing: '-0.015em' }],
      },
      letterSpacing: { eyebrow: '0.14em' },
      borderRadius: { DEFAULT: '6px', lg: '10px', xl: '14px' },
      boxShadow: {
        card: '0 1px 0 rgba(22,21,15,0.04), 0 1px 2px rgba(22,21,15,0.04)',
        lift: '0 1px 0 rgba(22,21,15,0.04), 0 12px 32px -12px rgba(22,21,15,0.18)',
        modal: '0 24px 64px -16px rgba(22,21,15,0.35)',
      },
      maxWidth: { page: '1240px', prose: '68ch' },
      keyframes: {
        // Starts mostly visible so content is never hidden if a browser pauses or skips animations.
        rise: { '0%': { opacity: '0.6', transform: 'translateY(10px)' }, '100%': { opacity: '1', transform: 'none' } },
        'fade-in': { '0%': { opacity: '0.4' }, '100%': { opacity: '1' } },
        marquee: { '0%': { transform: 'translateX(0)' }, '100%': { transform: 'translateX(-50%)' } },
      },
      animation: {
        rise: 'rise 0.7s cubic-bezier(0.2, 0.7, 0.2, 1) both',
        'fade-in': 'fade-in 0.4s ease-out both',
        marquee: 'marquee 40s linear infinite',
      },
    },
  },
  plugins: [],
};
