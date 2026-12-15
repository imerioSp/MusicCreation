import { NextRequest } from 'next/server'

/**
 * IP del client. Su Vercel `x-real-ip` è impostato dalla piattaforma; in un
 * deployment dietro proxy si usa l'ultimo hop di `x-forwarded-for` (quello
 * aggiunto dal proxy fidato), mai il primo, che è controllabile dal client.
 */
export function clientIp(req: NextRequest): string {
  const real = req.headers.get('x-real-ip')?.trim()
  if (real) return real
  const hops = (req.headers.get('x-forwarded-for') || '')
    .split(',')
    .map((hop) => hop.trim())
    .filter(Boolean)
  return hops.length ? hops[hops.length - 1] : 'unknown'
}
