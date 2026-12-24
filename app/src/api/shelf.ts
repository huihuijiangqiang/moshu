import { USE_MOCK, request } from './http'
import { compareShelfUpdates, shelfApi as mockShelfApi, type ShelfBook } from './mock/shelf'

export type { ShelfBook } from './mock/shelf'

export interface CreateBookInput {
  title: string
  genre: string
  inspiration: string
  synopsis: string
  protagonist: string
  coreHook: string
  firstPayoff: string
  longTermArc: string
  audience: string
  template: string
  tags: string[]
  volumes: Array<{ title: string; summary: string }>
  chapters?: Array<{ title: string; outline: string[]; volumeIndex?: number }>
  targetPlatform?: 'fanqie' | 'qimao' | 'qidian' | 'general'
}

export interface UpdateBookInput {
  title: string
  genre: string
  status: 'ongoing' | 'finished' | 'archived'
  dailyGoal: number
}

interface ProjectListDto {
  id: string
  title: string
  genre: string | null
  status: string
  words: number
  chapters: number
  codex_count: number
  guard_open: number
  last_chapter_title: string | null
  updated_at: string
  target_words_daily: number
  today_words: number
}

interface ProjectCreateDto {
  id: string
  title: string
  genre: string | null
  created_at: string
  target_words_daily: number
  volumes: Array<{ id: string; title: string; idx: number }>
  first_chapter_id?: string | null
}

const updatedDate = new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric' })

function statusFromDto(status: string, chapters: number): ShelfBook['status'] {
  if (status === 'archived') return 'archived'
  if (status === 'finished') return 'finished'
  return chapters === 0 ? 'planning' : 'ongoing'
}

function shelfBookFromDto(dto: ProjectListDto): ShelfBook {
  const lastChapterTitle = dto.last_chapter_title?.trim() || undefined
  const timestamp = Date.parse(dto.updated_at)
  const touched = Number.isFinite(timestamp) ? updatedDate.format(timestamp) : ''

  return {
    id: dto.id,
    title: dto.title,
    genre: dto.genre ?? '题材待补充',
    status: statusFromDto(dto.status, dto.chapters),
    words: dto.words,
    chapters: dto.chapters,
    codexCount: dto.codex_count,
    guardOpen: dto.guard_open,
    updatedAt: Number.isFinite(timestamp) ? dto.updated_at : undefined,
    lastChapterTitle,
    lastTouched: [touched, lastChapterTitle].filter(Boolean).join(' · '),
    dailyGoal: dto.target_words_daily || undefined,
    todayWords: dto.today_words
  }
}

const realShelfApi = {
  async listBooks(): Promise<ShelfBook[]> {
    const rows = await request<ProjectListDto[]>('/projects')
    // 接口按作品资料更新时间返回，但每行的 updated_at 还计入了章节更新。
    return rows.map(shelfBookFromDto).sort(compareShelfUpdates)
  },

  async createBook(input: CreateBookInput): Promise<ShelfBook> {
    const project = await request<ProjectCreateDto>('/projects', {
      method: 'POST',
      body: JSON.stringify({
        title: input.title,
        genre: input.genre,
        inspiration: input.inspiration,
        synopsis: input.synopsis,
        protagonist: input.protagonist,
        core_hook: input.coreHook,
        first_payoff: input.firstPayoff,
        long_term_arc: input.longTermArc,
        audience: input.audience,
        template: input.template,
        tags: input.tags,
        volumes: input.volumes,
        chapters: input.chapters ?? [],
        target_platform: input.targetPlatform ?? 'general'
      })
    })
    return {
      id: project.id,
      firstChapterId: project.first_chapter_id ?? undefined,
      title: project.title,
      genre: project.genre ?? '题材待补充',
      status: 'planning',
      words: 0,
      chapters: input.chapters?.length || 1,
      codexCount: [input.protagonist, input.coreHook].filter((value) => value.trim()).length,
      guardOpen: 0,
      updatedAt: project.created_at,
      lastTouched: '刚刚 · 创建故事骨架',
      dailyGoal: project.target_words_daily || undefined,
      todayWords: 0
    }
  },

  async updateBook(id: string, input: UpdateBookInput): Promise<ShelfBook> {
    const project = await request<{
      id: string; title: string; genre: string | null; status: string; target_words_daily: number
    }>(`/projects/${id}`, {
      method: 'PATCH',
      body: JSON.stringify({
        title: input.title,
        genre: input.genre,
        status: input.status,
        target_words_daily: input.dailyGoal
      })
    })
    const existing = (await realShelfApi.listBooks()).find((book) => book.id === id)
    if (!existing) throw new Error('book_not_found')
    return {
      ...existing,
      title: project.title,
      genre: project.genre ?? '题材待补充',
      status: statusFromDto(project.status, existing.chapters),
      dailyGoal: project.target_words_daily || undefined
    }
  }
}

export const shelfApi = USE_MOCK ? mockShelfApi : realShelfApi
