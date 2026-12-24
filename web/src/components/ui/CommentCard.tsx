import { StatusBadge } from '@/components/StatusBadge'
import { PlatformBadge } from './PlatformBadge'

export type CommentCardData = {
  id: string
  author: string
  platform: string
  excerpt: string
  videoTitle?: string
  age?: string
  category?: string
  status?: string
  unread?: boolean
}

export type CommentCardProps = {
  comment: CommentCardData
  selected?: boolean
  onSelect?: (id: string) => void
}

/**
 * Riga commento selezionabile da tastiera: è un vero bottone con `aria-pressed`,
 * non una div cliccabile. Lo stato "non letto" è scritto, non solo un pallino.
 */
export function CommentCard({ comment, selected = false, onSelect }: CommentCardProps) {
  const meta = [comment.videoTitle, comment.age, comment.category].filter(Boolean).join(' · ')
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={() => onSelect?.(comment.id)}
      className={`w-full rounded-lg border p-3 text-left transition ${
        selected ? 'border-mc-brand bg-mc-surface-2' : 'border-mc-border bg-mc-surface hover:bg-mc-surface-2'
      }`}
    >
      <span className="flex flex-wrap items-center gap-2">
        <span className="min-w-0 break-words font-medium text-mc-text [overflow-wrap:anywhere]">{comment.author}</span>
        <PlatformBadge platform={comment.platform} />
        {comment.unread && <span className="text-xs font-medium text-mc-brand">Non letto</span>}
        <span className="ml-auto">
          <StatusBadge status={comment.status} />
        </span>
      </span>
      <span className="mt-1 line-clamp-2 break-words [overflow-wrap:anywhere] text-sm text-mc-text-2">{comment.excerpt}</span>
      {meta && <span className="mt-1 block break-words text-xs text-mc-text-3 [overflow-wrap:anywhere]">{meta}</span>}
    </button>
  )
}
