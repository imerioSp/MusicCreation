import { err, ok } from '@/lib/api-response'
import { requireAdmin } from '@/lib/auth'
import { NotionError, videoStats } from '@/lib/notion-video'

export async function GET() {
  const session = await requireAdmin()
  if (!session) return err('unauthorized', 401)

  try {
    return ok(await videoStats())
  } catch (e) {
    if (e instanceof NotionError) return err(e.code, e.status)
    return err('notion_error', 502)
  }
}
