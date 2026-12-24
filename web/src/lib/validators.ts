import { z } from 'zod'
import { CHANNEL_SLOTS } from './channels'
export const loginSchema = z.object({ password: z.string().min(1).max(200) })
export const ratingSchema = z.object({ rating: z.string().min(1).max(20) })
export const generateSchema = z.object({ prompt: z.string().min(1).max(2000), genre: z.string().max(100).optional(), market: z.string().max(100).optional(), artist_name: z.string().max(100).optional(), idea_id: z.string().max(100).optional() })
export const translateSchema = z.object({ title: z.string().max(200).optional(), prompt: z.string().max(2000).optional(), genre: z.string().max(100).optional(), market: z.string().max(100).optional(), summary: z.string().max(1000).optional(), artist_name: z.string().max(100).optional(), idea_id: z.string().max(100).optional() })
export const refreshLinkSchema = z.object({ channel: z.enum(CHANNEL_SLOTS) })
export const subStatusSchema = z.object({ status: z.enum(['active','paused','cancelled']) })
// I toni devono restare allineati a COMMENT_TONES in comments-model.ts.
export const commentDraftSchema = z.object({
  reply_text: z.string().min(1).max(1000),
  tone: z.enum(['auto', 'amichevole', 'professionale', 'ironico', 'entusiasta']).optional(),
})
export const reapproveNoteSchema = z.object({ note: z.string().max(500).optional() })
