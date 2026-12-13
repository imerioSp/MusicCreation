import { err, ok } from '@/lib/api-response'
import { requireAdmin } from '@/lib/auth'
import { NotionError, queryVideos } from '@/lib/notion-video'

function param(url: URL, name: string, max: number): string | undefined {
  const value = url.searchParams.get(name)?.trim()
  if (!value) return undefined
  return value.slice(0, max)
}

export async function GET(req: Request) {
  const session = await requireAdmin()
  if (!session) return err('unauthorized', 401)

  const url = new URL(req.url)
  try {
    const data = await queryVideos({
      channel: param(url, 'canale', 40),
      language: param(url, 'lingua', 10),
      status: param(url, 'stato', 40),
      query: param(url, 'q', 120),
      cursor: param(url, 'cursor', 200),
      pageSize: Number(url.searchParams.get('limit') || 25),
    })
    return ok(data)
  } catch (e) {
    if (e instanceof NotionError) return err(e.code, e.status)
    return err('notion_error', 502)
  }
}
