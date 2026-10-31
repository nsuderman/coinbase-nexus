/** @type {import('tailwindcss').Config} */
// Design tokens live in src/index.css as CSS variables (RGB channels) so the
// palette can be re-themed (e.g. light mode) without touching components.
const token = (name) => `rgb(var(--${name}) / <alpha-value>)`;

export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        canvas: token('canvas'),
        panel: token('panel'),
        raised: token('raised'),
        hover: token('hover'),
        fg: {
          DEFAULT: token('fg'),
          2: token('fg-2'),
          3: token('fg-3'),
          4: token('fg-4'),
        },
        accent: token('accent'),
        up: token('up'),
        down: token('down'),
        warn: token('warn'),
        line: {
          DEFAULT: 'rgb(255 255 255 / 0.07)',
          strong: 'rgb(255 255 255 / 0.12)',
        },
      },
      fontFamily: {
        sans: ['Inter', 'system-ui', '-apple-system', 'Segoe UI', 'sans-serif'],
        mono: ['JetBrains Mono', 'ui-monospace', 'SFMono-Regular', 'monospace'],
      },
      opacity: {
        3: '0.03',
        6: '0.06',
        8: '0.08',
        12: '0.12',
        35: '0.35',
      },
      fontSize: {
        '2xs': ['10.5px', '14px'],
        xs: ['11.5px', '16px'],
        sm: ['13px', '20px'],
        base: ['14px', '22px'],
      },
      borderRadius: {
        DEFAULT: '6px',
        md: '6px',
        lg: '10px',
        xl: '14px',
      },
      boxShadow: {
        pop: '0 12px 32px -8px rgb(0 0 0 / 0.6), 0 0 0 1px rgb(255 255 255 / 0.08)',
      },
      keyframes: {
        'packet-x': {
          '0%': { left: '0%', opacity: '0' },
          '15%': { opacity: '1' },
          '85%': { opacity: '1' },
          '100%': { left: '100%', opacity: '0' },
        },
        'node-flash': {
          '0%': { opacity: '1' },
          '100%': { opacity: '0' },
        },
        'soft-ping': {
          '0%': { transform: 'scale(1)', opacity: '0.6' },
          '80%, 100%': { transform: 'scale(2.4)', opacity: '0' },
        },
        'fade-in': {
          '0%': { opacity: '0', transform: 'translateY(-4px)' },
          '100%': { opacity: '1', transform: 'translateY(0)' },
        },
        'slide-in': {
          '0%': { transform: 'translateX(100%)' },
          '100%': { transform: 'translateX(0)' },
        },
        caret: {
          '0%, 100%': { opacity: '1' },
          '50%': { opacity: '0' },
        },
      },
      animation: {
        'packet-x': 'packet-x 1100ms cubic-bezier(0.4, 0, 0.2, 1) forwards',
        'node-flash': 'node-flash 900ms ease-out forwards',
        'soft-ping': 'soft-ping 1.8s cubic-bezier(0, 0, 0.2, 1) infinite',
        'fade-in': 'fade-in 140ms ease-out',
        'slide-in': 'slide-in 200ms cubic-bezier(0.32, 0.72, 0, 1)',
        caret: 'caret 1s steps(1) infinite',
      },
    },
  },
  plugins: [],
};
