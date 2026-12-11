import { statusBadgeClass, statusInfo } from '@/lib/status'

export function StatusBadge({ status }: { status?: string | null }) {
  const info = statusInfo(status)
  return (
    <span className={`badge ${statusBadgeClass(status)}`}>
      <span aria-hidden="true">{info.icon}</span>
      {info.label}
    </span>
  )
}
