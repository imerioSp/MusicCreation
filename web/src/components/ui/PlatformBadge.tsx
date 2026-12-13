import { platformLabel } from '@/lib/platforms'

const PLATFORM_META: Record<string, { icon: string; color: string }> = {
  youtube: { icon: '▶', color: 'var(--mc-youtube)' },
  youtube_short: { icon: '▶', color: 'var(--mc-youtube)' },
  tiktok: { icon: '♪', color: 'var(--mc-tiktok)' },
  instagram: { icon: '◎', color: 'var(--mc-instagram)' },
  buffer: { icon: '◇', color: 'var(--mc-buffer)' },
  mail: { icon: '✉', color: 'var(--mc-mail)' },
  music: { icon: '♫', color: 'var(--mc-music)' },
  spotify: { icon: '♫', color: 'var(--mc-ok)' },
}

/** Piattaforma: icona + nome, mai solo il colore. */
export function PlatformBadge({ platform }: { platform: string }) {
  const key = String(platform || '').toLowerCase()
  const meta = PLATFORM_META[key] ?? { icon: '•', color: 'var(--mc-text-2)' }
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-mc-border px-2 py-0.5 text-xs text-mc-text-2">
      <span aria-hidden="true" style={{ color: meta.color }}>
        {meta.icon}
      </span>
      {platformLabel(key)}
    </span>
  )
}
