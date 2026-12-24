import { beforeEach, describe, expect, it, vi } from 'vitest'
import { request } from './http'
import { shelfApi } from './shelf'

vi.mock('./http', () => ({ USE_MOCK: false, request: vi.fn(), delay: vi.fn() }))

const project = {
  id: 'sword', title: '剑起山河', genre: '武侠', status: 'ongoing',
  words: 100_001, chapters: 89, last_chapter_title: '断刃',
  updated_at: '2026-09-01T11:00:00+08:00', codex_count: 142, guard_open: 3,
  target_words_daily: 6000, today_words: 2780
}

describe('shelf summaries', () => {
  beforeEach(() => { vi.mocked(request).mockReset() })

  it('sorts by the actual update instant, keeping the order of equal timestamps', async () => {
    vi.mocked(request).mockResolvedValueOnce([
      project,
      { ...project, id: 'river', updated_at: '2026-09-01T03:30:00Z' },
      { ...project, id: 'city', updated_at: '2026-09-01T11:30:00+08:00' }
    ])
    const books = await shelfApi.listBooks()
    expect(books.map((book) => book.id)).toEqual(['river', 'city', 'sword'])
    expect(books[2]).toMatchObject({
      updatedAt: project.updated_at, lastChapterTitle: '断刃', chapters: 89,
      words: 100_001, dailyGoal: 6000, todayWords: 2780
    })
    expect(books[2]?.lastTouched).toContain('断刃')
    expect(books[2]?.lastTouched).not.toContain('89')
    expect(request).toHaveBeenCalledExactlyOnceWith('/projects')
  })

  it('does not infer a chapter, a total target, or completion from a word count', async () => {
    vi.mocked(request).mockResolvedValueOnce([
      { ...project, chapters: 0, words: 0, last_chapter_title: null, target_words_daily: null },
      { ...project, id: 'short', words: 99_999 },
      { ...project, id: 'long' },
      { ...project, id: 'complete', status: 'finished' }
    ])
    const books = await shelfApi.listBooks()
    expect(books.map((book) => book.status)).toEqual(['planning', 'ongoing', 'ongoing', 'finished'])
    expect(books[0]?.dailyGoal).toBeUndefined()
    expect(books[0]?.lastChapterTitle).toBeUndefined()
    expect(books[0]?.lastTouched).not.toContain(' · ')
    for (const book of books) {
      expect(book).not.toHaveProperty('targetWords')
      expect(book).not.toHaveProperty('progress')
    }
  })

  it('keeps a book with an unusable timestamp available at the end of the list', async () => {
    vi.mocked(request).mockResolvedValueOnce([
      { ...project, id: 'old', updated_at: '' },
      project
    ])
    const books = await shelfApi.listBooks()
    expect(books.map((book) => book.id)).toEqual(['sword', 'old'])
    expect(books[1]?.updatedAt).toBeUndefined()
    expect(books[1]?.lastTouched).toBe('断刃')
  })

  it('uses the creation response and submitted chapter plans without a second request', async () => {
    vi.mocked(request).mockResolvedValueOnce({
      id: 'new', title: '山中', genre: null, created_at: project.updated_at,
      first_chapter_id: 'first', target_words_daily: 1800, volumes: []
    })
    const book = await shelfApi.createBook({
      title: '山中', genre: '', inspiration: '', synopsis: '', protagonist: '', coreHook: '',
      firstPayoff: '', longTermArc: '', audience: '', template: '', tags: [], volumes: [],
      chapters: [{ title: '入山', outline: [] }, { title: '下山', outline: [] }]
    })
    expect(book).toMatchObject({
      firstChapterId: 'first', chapters: 2, updatedAt: project.updated_at, dailyGoal: 1800
    })
    expect(book).not.toHaveProperty('targetWords')
    expect(book).not.toHaveProperty('progress')
    expect(request).toHaveBeenCalledTimes(1)
  })
})
