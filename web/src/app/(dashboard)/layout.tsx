import { redirect } from 'next/navigation'
import { requireAdmin } from '@/lib/auth'
export const dynamic = 'force-dynamic'
export default async function DashboardLayout({ children }: { children: React.ReactNode }) {
  const s = await requireAdmin(); if (!s) redirect('/login'); return <>{children}</>
}
