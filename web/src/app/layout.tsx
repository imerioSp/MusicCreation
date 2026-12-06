import './globals.css'
import type { Metadata } from 'next'
export const metadata: Metadata = { title: 'MusicCreation GUI', description: 'Admin GUI MusicCreation' }
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return <html lang="it"><body>{children}</body></html>
}
