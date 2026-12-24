import { describe, expect, it } from 'vitest'
import {
  buildNotionFilter,
  channelLabel,
  channelSlug,
  mapNotionPage,
  normalizeVideoStats,
  summarizeVideos,
  type VideoRecord,
} from '@/lib/video-model'

function page(properties: Record<string, any>, id = 'p1') {
  return { id, last_edited_time: '2026-12-12T10:00:00.000Z', properties }
}

describe('video-model', () => {
  it('maps Notion canali display names to repo slugs and back', () => {
    expect(channelSlug('Channel A')).toBe('channel_a')
    expect(channelSlug('Channel B')).toBe('channel_b')
    expect(channelSlug('CHANNEL A')).toBe('channel_a')
    expect(channelLabel('channel_b')).toBe('Channel B')
    expect(channelSlug('Nuovo canale')).toBe('nuovo-canale')
  })

  it('maps a Notion page to the shared record', () => {
    const record = mapNotionPage(page({
      Name: { type: 'title', title: [{ plain_text: 'channel_b-2026-12-12-01' }] },
      'Video ID': { type: 'rich_text', rich_text: [{ plain_text: 'yt-123' }] },
      'Titolo YouTube': { type: 'rich_text', rich_text: [{ plain_text: 'Titolo SEO' }] },
      Descrizione: { type: 'rich_text', rich_text: [{ plain_text: 'Descrizione' }] },
      Tag: { type: 'rich_text', rich_text: [{ plain_text: 'phonk, beat , ' }] },
      'Data Pubblicazione': { type: 'date', date: { start: '2026-12-12' } },
      'Data Programmazione': { type: 'date', date: null },
      'Link YouTube': { type: 'url', url: 'https://youtu.be/x' },
      'Link Drive': { type: 'url', url: null },
      Canale: { type: 'select', select: { name: 'Channel B' } },
      Lingua: { type: 'select', select: { name: 'it' } },
      'Stato Monetizzazione': { type: 'status', status: { name: 'Attiva' } },
      'Stato Pubblicazione': { type: 'status', status: { name: 'Pubblicato' } },
      Note: { type: 'rich_text', rich_text: [{ plain_text: 'ok' }] },
    }))

    expect(record).toMatchObject({
      id: 'p1',
      name: 'channel_b-2026-12-12-01',
      videoId: 'yt-123',
      youtubeTitle: 'Titolo SEO',
      tags: ['phonk', 'beat'],
      publishedAt: '2026-12-12',
      scheduledAt: null,
      youtubeUrl: 'https://youtu.be/x',
      driveUrl: null,
      channel: 'channel_b',
      channelLabel: 'Channel B',
      language: 'IT',
      monetizationStatus: 'Attiva',
      publicationStatus: 'Pubblicato',
      notes: 'ok',
    })
  })

  it('defaults a missing publication status to Bozza', () => {
    const record = mapNotionPage(page({ Name: { type: 'title', title: [] } }))
    expect(record.publicationStatus).toBe('Bozza')
    expect(record.channelLabel).toBe('Canale non indicato')
  })

  it('builds a single filter, an and-filter and no filter', () => {
    expect(buildNotionFilter({})).toBeUndefined()
    expect(buildNotionFilter({ channel: 'channel_a' })).toEqual({ property: 'Canale', select: { equals: 'Channel A' } })
    const and = buildNotionFilter({ channel: 'channel_b', status: 'Bozza', language: 'it', query: ' x ' })
    expect(and.and).toHaveLength(4)
    expect(and.and[0]).toEqual({ property: 'Canale', select: { equals: 'Channel B' } })
    expect(and.and[1]).toEqual({ property: 'Lingua', select: { equals: 'IT' } })
    expect(and.and[3].or[0]).toEqual({ property: 'Name', title: { contains: 'x' } })
  })

  it('summarizes counts per channel and publication status', () => {
    const base: VideoRecord = {
      id: '1', name: 'a', videoId: '', youtubeTitle: '', description: '', tags: [],
      publishedAt: null, scheduledAt: null, youtubeUrl: null, driveUrl: null,
      channel: 'channel_a', channelLabel: 'Channel A', language: 'IT',
      monetizationStatus: '', publicationStatus: 'Pubblicato', notes: '', lastEditedAt: null,
    }
    const stats = summarizeVideos([base, { ...base, id: '2', channel: 'channel_b', publicationStatus: 'Bozza' }, { ...base, id: '3' }])
    expect(stats.total).toBe(3)
    expect(stats.byChannel).toEqual({ channel_a: 2, channel_b: 1 })
    expect(stats.byPublicationStatus).toEqual({ Pubblicato: 2, Bozza: 1 })
    expect(stats.truncated).toBe(false)
  })

  it('normalizes a stats response without byChannel instead of crashing', () => {
    const stats = normalizeVideoStats({ total: 4, truncated: false, byPublicationStatus: { Bozza: 4 }, updatedAt: 'now' })
    expect(stats.byChannel).toEqual({})
    expect(stats.byPublicationStatus).toEqual({ Bozza: 4 })
    expect(stats.total).toBe(4)
  })

  it('falls back to safe values for an invalid stats payload', () => {
    expect(normalizeVideoStats(undefined)).toEqual({ total: 0, truncated: false, byChannel: {}, byPublicationStatus: {}, updatedAt: '' })
    expect(normalizeVideoStats('boom')).toEqual({ total: 0, truncated: false, byChannel: {}, byPublicationStatus: {}, updatedAt: '' })
    const stats = normalizeVideoStats({ total: 'x', truncated: 'yes', byChannel: { channel_a: 'due', channel_b: 3 }, byPublicationStatus: null })
    expect(stats.total).toBe(0)
    expect(stats.truncated).toBe(false)
    expect(stats.byChannel).toEqual({ channel_b: 3 })
    expect(stats.byPublicationStatus).toEqual({})
  })
})
