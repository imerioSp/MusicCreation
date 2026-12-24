import Link from 'next/link'

export default function NotFound() {
  return (
    <main className="flex min-h-dvh items-center justify-center p-6">
      <div className="card w-full max-w-sm space-y-4 text-center">
        <h1 className="text-xl font-semibold">Pagina non trovata</h1>
        <p className="text-sm text-mc-text-2">L’indirizzo non esiste o è stato spostato.</p>
        <Link href="/dashboard" className="btn w-full">
          Torna alla dashboard
        </Link>
      </div>
    </main>
  )
}
