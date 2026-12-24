import type { Config } from 'tailwindcss'

const config: Config = {
  content: ['./src/**/*.{js,ts,jsx,tsx,mdx}'],
  theme: {
    extend: {
      screens: { md900: '900px' },
      colors: {
        mc: {
          bg: 'var(--mc-bg)',
          surface: 'var(--mc-surface)',
          'surface-2': 'var(--mc-surface-2)',
          'surface-3': 'var(--mc-surface-3)',
          border: 'var(--mc-border)',
          'border-strong': 'var(--mc-border-strong)',
          text: 'var(--mc-text)',
          'text-2': 'var(--mc-text-2)',
          'text-3': 'var(--mc-text-3)',
          brand: 'var(--mc-brand)',
          ok: 'var(--mc-ok)',
          warn: 'var(--mc-warn)',
          bad: 'var(--mc-bad)',
          info: 'var(--mc-info)',
          youtube: 'var(--mc-youtube)',
          tiktok: 'var(--mc-tiktok)',
          instagram: 'var(--mc-instagram)',
          buffer: 'var(--mc-buffer)',
          mail: 'var(--mc-mail)',
          music: 'var(--mc-music)',
        },
      },
      maxWidth: { content: 'var(--mc-content-max)' },
      transitionTimingFunction: { mc: 'cubic-bezier(.2,.8,.2,1)' },
    },
  },
  plugins: [],
}
export default config
