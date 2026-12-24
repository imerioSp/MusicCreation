import { readFileSync } from 'node:fs';

/** Solo nome e alias finiscono nel bundle client: il resto del profilo resta sul server. */
function publicChannels() {
  const raw = String(process.env.NEXT_PUBLIC_CHANNELS || process.env.CHANNELS_CONFIG || '').trim();
  if (!raw) return '';
  const data = JSON.parse(raw.startsWith('{') ? raw : readFileSync(raw, 'utf8'));
  const out = {};
  for (const slot of ['channel_a', 'channel_b']) {
    const profile = data?.[slot];
    if (profile) out[slot] = { name: profile.name, aliases: profile.aliases };
  }
  return JSON.stringify(out);
}

const isDev = process.env.NODE_ENV === 'development';
// Next inserisce script e stili inline per l'idratazione: servono 'unsafe-inline' finché non si usano nonce.
const csp = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${isDev ? " 'unsafe-eval'" : ''}`,
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: https:",
  "font-src 'self' data:",
  `connect-src 'self'${isDev ? ' ws:' : ''}`,
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join('; ');

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  env: { NEXT_PUBLIC_CHANNELS: publicChannels() },
  async headers() {
    return [
      { source: '/(.*)', headers: [
        { key: 'Content-Security-Policy', value: csp },
        { key: 'X-Content-Type-Options', value: 'nosniff' },
        { key: 'X-Frame-Options', value: 'DENY' },
        { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
        { key: 'Permissions-Policy', value: 'camera=(), microphone=(), geolocation=()' },
      ]},
      { source: '/api/gui/:path*', headers: [{ key: 'Cache-Control', value: 'no-store' }] },
    ];
  },
};
export default nextConfig;
