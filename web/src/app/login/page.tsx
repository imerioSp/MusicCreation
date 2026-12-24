'use client'

import { useState } from 'react'
import { useRouter } from 'next/navigation'
import { loginErrorMessage } from '@/lib/login-errors'

export default function LoginPage() {
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const router = useRouter()

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    setLoading(true)
    setError('')
    const response = await fetch('/api/gui/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password }),
    }).catch(() => null)
    const json = response ? await response.json().catch(() => null) : null
    setLoading(false)
    if (!response?.ok || !json?.ok) {
      setError(loginErrorMessage(json?.error))
      return
    }
    router.push('/dashboard')
    router.refresh()
  }

  return (
    <main className="flex min-h-dvh items-center justify-center p-6">
      <form method="post" onSubmit={submit} className="card w-full max-w-sm space-y-4">
        <div>
          <h1 className="text-xl font-semibold">MusicCreation GUI</h1>
          <p className="text-sm text-mc-text-2">Accesso admin</p>
        </div>
        <div>
          <label className="label" htmlFor="password">
            Password
          </label>
          <input
            id="password"
            name="password"
            autoComplete="current-password"
            className="input"
            type="password"
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            aria-invalid={error ? true : undefined}
            aria-describedby={error ? 'login-error' : undefined}
          />
        </div>
        {error && (
          <div id="login-error" role="alert" className="text-sm text-mc-bad">
            {error}
          </div>
        )}
        <button className="btn w-full" disabled={loading} aria-busy={loading} type="submit">
          {loading ? 'Accesso…' : 'Entra'}
        </button>
      </form>
    </main>
  )
}
