import { err, ok } from '@/lib/api-response'
import { requireAdmin } from '@/lib/auth'
import { NotionError, getVideo } from '@/lib/notion-video'

const NOTION_ID = /^(?:[0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/i

export async function GET(_req: Request, ctx: { params: Promise<{ id: string }> }) {
  const session = await requireAdmin()
  if (!session) return err('unauthorized', 401)

  const { id } = await ctx.params
  const clean = String(id || '').trim()
  if (!NOTION_ID.test(clean)) return err('invalid_id', 400)

  try {
    const video = await getVideo(clean)
    if (!video) return err('not_found', 404)
    return ok(video)
  } catch (e) {
    if (e instanceof NotionError) return err(e.code, e.status)
    return err('notion_error', 502)
  }
}
