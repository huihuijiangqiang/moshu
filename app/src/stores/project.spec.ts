import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { contentApi } from '@/api/content'
import { ApiError } from '@/api/http'
import type { Chapter, Project } from '@/types'
import { useProjectStore } from './project'

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(finish => { resolve = finish })
  return { promise, resolve }
}

describe('project chapter loading', () => {
  const chapter: Chapter = {
    id: 'ch', volumeId: 'vol', index: 1, title: '潮声', words: 2,
    status: 'done', outline: [], outlineNote: ''
  }
  const detail = { ...chapter, content: '<p>正文</p>', rev: 3 }
  const project: Project = {
    id: 'p1', title: '第一本', dailyGoal: 1000, dailyWords: 0, styleProfile: null,
    volumes: [{ id: 'vol', index: 1, title: '渡口' }]
  }
  beforeEach(() => {
    setActivePinia(createPinia())
    const store = useProjectStore()
    store.loadedProjectId = project.id
    store.project = { ...project }
    store.chapters = [{ ...chapter }]
    store.activeId = chapter.id
  })
  afterEach(() => vi.restoreAllMocks())

  it('优先续写标记，旧目录跳过预建空章，只有章纲时从第一章开始', async () => {
    const store = useProjectStore()
    const blank: Chapter = { ...chapter, id: 'next', index: 2, words: 0, status: 'outlined' }
    vi.spyOn(contentApi, 'getProject').mockResolvedValue({ ...project })
    vi.spyOn(contentApi, 'listChapters')
      .mockResolvedValueOnce([chapter, blank, { ...blank, id: 'last', index: 3 }])
      .mockResolvedValueOnce([{ ...blank, id: 'first', index: 1 }, blank])
      .mockResolvedValueOnce([{ ...chapter, status: 'drafting' }, { ...blank, words: 100 }])
      .mockResolvedValueOnce([chapter, { ...blank, hasCandidate: true }])
      .mockResolvedValueOnce([])
    for (const [i, expected] of ['ch', 'first', 'ch', 'next', null].entries()) {
      await store.load('book-' + i)
      expect(store.activeId).toBe(expected)
    }
  })

  it('中间插章后正文前后页与目录同序，并保留原有正文和修订', async () => {
    const store = useProjectStore()
    store.chapters = [detail, { ...chapter, index: 2, id: 'last', volumeId: 'vol2' }]
    const insert = vi.spyOn(contentApi, 'insertChapter')
      .mockResolvedValueOnce({ ...chapter, id: 'middle', index: 2 })
      .mockResolvedValueOnce({ ...chapter, id: 'new-volume', volumeId: 'empty', index: 3 })
    await store.insertChapterAfter('vol', 1)
    expect(insert).toHaveBeenCalledWith('p1', 'vol', 1, { afterId: 'ch', count: 2 })
    await store.insertChapterAfter('empty', 0)
    expect(store.chapters.map(c => [c.id, c.index])).toEqual([
      ['ch', 1], ['middle', 2], ['new-volume', 3], ['last', 4]
    ])
    expect(store.chapters[0]).toMatchObject({ rev: 3, content: detail.content })
    expect(store.totalChapters).toBe(4)
  })

  it('旧目录插章冲突时重新加载，不替作者重试或覆盖当前稿', async () => {
    const store = useProjectStore()
    store.chapters = [detail]
    const insert = vi.spyOn(contentApi, 'insertChapter').mockRejectedValueOnce(new ApiError(409, 'CHAPTER_ORDER_CHANGED'))
    vi.spyOn(contentApi, 'getProject').mockResolvedValueOnce({ ...project })
    vi.spyOn(contentApi, 'listChapters').mockResolvedValueOnce([{ ...chapter, id: 'changed' }, { ...chapter, index: 2 }])
    await expect(store.insertChapterAfter('vol', 1)).rejects.toThrow('chapter_order_changed')
    expect(insert).toHaveBeenCalledOnce()
    expect(store.chapters.map(c => c.id)).toEqual(['changed', 'ch'])
    expect(store.active).toMatchObject({ index: 2, content: detail.content })
  })

  it('插章返回之前切换作品不会污染另一本书的章节列表', async () => {
    const store = useProjectStore()
    const pending = deferred<Chapter>()
    vi.spyOn(contentApi, 'insertChapter').mockReturnValueOnce(pending.promise)
    const inserting = store.insertChapterAfter('vol', 1)
    vi.spyOn(contentApi, 'getProject').mockResolvedValueOnce({ ...project, id: 'p2' })
    vi.spyOn(contentApi, 'listChapters').mockResolvedValueOnce([{ ...chapter, id: 'other' }])
    await store.load('p2')
    pending.resolve({ ...chapter, id: 'middle', index: 2 })
    await expect(inserting).rejects.toThrow('project_changed')
    expect(store.chapters.map(c => c.id)).toEqual(['other'])
  })

  it('修改章纲响应只更新大纲，不替换尚在编辑中的正文和版本', async () => {
    const store = useProjectStore()
    const pending = deferred<Chapter>()
    vi.spyOn(contentApi, 'updateChapterPlan').mockReturnValueOnce(pending.promise)
    const updating = store.updateChapterPlan('ch', {
      title: '新标题', outline: [], outlineNote: '', baseRevision: 0, bodyNeedsRevision: false
    })
    store.setContent('ch', '<p>新正文</p>', 9)
    pending.resolve({ ...detail, title: '新标题', outlineRevision: 1 })
    await updating
    expect(store.active).toMatchObject({ title: '新标题', content: '<p>新正文</p>', rev: 9, outlineRevision: 1 })
  })

  it('coalesces a preload and a workspace request and caches even an empty chapter', async () => {
    const store = useProjectStore()
    const read = deferred<Chapter>()
    const fetchBody = vi.spyOn(contentApi, 'getChapter').mockReturnValue(read.promise)
    const preload = store.openChapter('ch')
    const editor = store.openChapter('ch')
    expect(fetchBody).toHaveBeenCalledTimes(1)
    expect(store.active?.content).toBeUndefined()
    read.resolve({ ...chapter, words: 0, content: '', rev: 0 })
    await Promise.all([preload, editor])
    await store.openChapter('ch')
    expect(fetchBody).toHaveBeenCalledTimes(1)
    expect(store.active).toMatchObject({ content: '', rev: 0 })
  })

  it('propagates a shared failure, then permits retry without caching a missing body', async () => {
    const store = useProjectStore()
    const fetchBody = vi.spyOn(contentApi, 'getChapter')
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce(undefined)
      .mockResolvedValueOnce({ ...detail, id: 'another' })
      .mockResolvedValueOnce({ ...detail, content: undefined })
      .mockResolvedValueOnce(detail)
    const failures = await Promise.allSettled([store.openChapter('ch'), store.openChapter('ch')])
    expect(failures.map(item => item.status)).toEqual(['rejected', 'rejected'])
    expect(fetchBody).toHaveBeenCalledTimes(1)
    await expect(store.openChapter('ch')).rejects.toThrow('chapter_not_found')
    await expect(store.openChapter('ch')).rejects.toThrow('chapter_not_found')
    await expect(store.openChapter('ch')).rejects.toThrow('chapter_body_missing')
    expect(store.active?.content).toBeUndefined()
    await store.openChapter('ch')
    expect(store.active).toMatchObject({ content: detail.content, rev: detail.rev })
    await expect(store.openChapter('missing')).rejects.toThrow('chapter_not_found')
    expect(store.activeId).toBe('ch')
  })

  it('keeps edits made while the body or chapter list was in flight', async () => {
    const store = useProjectStore()
    const body = deferred<Chapter>()
    const rows = deferred<Chapter[]>()
    vi.spyOn(contentApi, 'getChapter').mockReturnValue(body.promise)
    vi.spyOn(contentApi, 'getProject').mockResolvedValue({ ...project })
    vi.spyOn(contentApi, 'listChapters').mockReturnValue(rows.promise)
    const opening = store.openChapter('ch')
    const refreshing = store.refreshStructure()
    store.setContent('ch', '<p>编辑中的正文</p>', 6)
    store.setWords('ch', 6)
    body.resolve(detail)
    await opening
    rows.resolve([{ ...chapter, title: '重命名' }])
    await refreshing
    expect(store.active).toMatchObject({ title: '重命名', content: '<p>编辑中的正文</p>', rev: 6, words: 6 })
  })

  it('applies a pending detail to refreshed metadata and leaves the selected chapter alone', async () => {
    const store = useProjectStore()
    const body = deferred<Chapter>()
    vi.spyOn(contentApi, 'getChapter').mockReturnValue(body.promise)
    vi.spyOn(contentApi, 'getProject').mockResolvedValue({ ...project })
    vi.spyOn(contentApi, 'listChapters').mockResolvedValue([
      { ...chapter, title: '新标题' }, { ...chapter, id: 'next', index: 2 }
    ])
    const opening = store.openChapter('ch')
    await store.refreshStructure()
    store.activeId = 'next'
    body.resolve(detail)
    await opening
    expect(store.activeId).toBe('next')
    expect(store.chapters[0]).toMatchObject({ title: '新标题', content: detail.content, rev: 3 })
  })

  it('does not let an earlier project response overwrite a new project or remove its pending request', async () => {
    const store = useProjectStore()
    const oldBody = deferred<Chapter>()
    const newBody = deferred<Chapter>()
    const oldRows = deferred<Chapter[]>()
    vi.spyOn(contentApi, 'getProject')
      .mockResolvedValueOnce({ ...project })
      .mockResolvedValueOnce({ ...project, id: 'p2', title: '第二本' })
    vi.spyOn(contentApi, 'listChapters')
      .mockReturnValueOnce(oldRows.promise)
      .mockResolvedValueOnce([{ ...chapter, title: '同编号的另一章' }])
    const fetchBody = vi.spyOn(contentApi, 'getChapter')
      .mockReturnValueOnce(oldBody.promise)
      .mockReturnValueOnce(newBody.promise)
    const obsolete = [store.openChapter('ch'), store.refreshStructure()]
    await store.load('p2')
    const opening = store.openChapter('ch')
    oldBody.resolve(detail)
    oldRows.resolve([{ ...chapter }])
    await Promise.all(obsolete)
    expect(store.active?.content).toBeUndefined()
    expect(store.project?.id).toBe('p2')
    const joining = store.openChapter('ch')
    expect(fetchBody).toHaveBeenCalledTimes(2)
    newBody.resolve({ ...detail, content: '<p>新书</p>', rev: 1 })
    await Promise.all([opening, joining])
    expect(store.active).toMatchObject({ title: '同编号的另一章', content: '<p>新书</p>', rev: 1 })
  })

  it('invalidates an outstanding read after a replacement even for the same chapter', async () => {
    const store = useProjectStore()
    const oldBody = deferred<Chapter>()
    vi.spyOn(contentApi, 'getProject').mockResolvedValue({ ...project })
    vi.spyOn(contentApi, 'listChapters').mockResolvedValue([{ ...chapter }])
    const fetchBody = vi.spyOn(contentApi, 'getChapter')
      .mockReturnValueOnce(oldBody.promise)
      .mockResolvedValueOnce({ ...detail, content: '<p>已替换</p>', rev: 7 })
    const first = store.openChapter('ch')
    await store.reloadReplacedChapters(['ch'])
    oldBody.resolve(detail)
    await first
    expect(fetchBody).toHaveBeenCalledTimes(2)
    expect(store.active).toMatchObject({ content: '<p>已替换</p>', rev: 7 })
  })
})

describe('project store editor content', () => {
  beforeEach(() => setActivePinia(createPinia()))

  afterEach(() => vi.restoreAllMocks())

  it('keeps the latest editor content in memory across chapter switches', () => {
    const store = useProjectStore()
    store.chapters = [{
      id: 'ch-1', volumeId: 'v-1', index: 1, title: '第一章', words: 0,
      status: 'drafting', outline: [], outlineNote: '', content: '<p>old</p>', rev: 1
    }]

    store.setContent('ch-1', '<p>edited</p>', 2)

    expect(store.chapters[0]?.content).toBe('<p>edited</p>')
    expect(store.chapters[0]?.rev).toBe(2)
  })

  it('preserves a loaded body and its matching revision across structure refreshes', async () => {
    const store = useProjectStore()
    store.loadedProjectId = 'p-1'
    store.activeId = 'ch-1'
    store.chapters = [{
      id: 'ch-1', volumeId: 'v-1', index: 1, title: '第一章', words: 4,
      status: 'drafting', outline: [], outlineNote: '', content: '<p>本地正文</p>', rev: 7
    }]
    vi.spyOn(contentApi, 'getProject').mockResolvedValue({
      id: 'p-1', title: '测试作品', genre: '悬疑', status: 'ongoing', dailyGoal: 2000,
      dailyWords: 0, styleProfile: null,
      volumes: [{ id: 'v-1', index: 1, title: '第一卷' }]
    })
    vi.spyOn(contentApi, 'listChapters').mockResolvedValue([{
      id: 'ch-1', volumeId: 'v-1', index: 2, title: '改名后的第一章', words: 4,
      status: 'drafting', outline: [], outlineNote: ''
    }])

    await store.refreshStructure()

    expect(store.chapters[0]).toMatchObject({
      index: 2,
      title: '改名后的第一章',
      content: '<p>本地正文</p>',
      rev: 7
    })
  })

  it('keeps the body revision returned by the chapter detail endpoint', async () => {
    const store = useProjectStore()
    store.chapters = [{
      id: 'ch-1', volumeId: 'v-1', index: 1, title: '第一章', words: 4,
      status: 'drafting', outline: [], outlineNote: ''
    }]
    vi.spyOn(contentApi, 'getChapter').mockResolvedValue({
      ...store.chapters[0]!, content: '<p>云端正文</p>', rev: 9
    })

    await store.openChapter('ch-1')

    expect(store.chapters[0]).toMatchObject({ content: '<p>云端正文</p>', rev: 9 })
  })

  it('ignores a slower project load after navigation moved to another project', async () => {
    const store = useProjectStore()
    let resolveFirst!: (value: Awaited<ReturnType<typeof contentApi.getProject>>) => void
    const firstProject = new Promise<Awaited<ReturnType<typeof contentApi.getProject>>>((resolve) => {
      resolveFirst = resolve
    })
    vi.spyOn(contentApi, 'getProject')
      .mockImplementationOnce(() => firstProject)
      .mockResolvedValueOnce({
        id: 'p-2', title: '第二本', genre: '悬疑', status: 'ongoing', dailyGoal: 2000,
        dailyWords: 0, styleProfile: null, volumes: [{ id: 'v-2', index: 1, title: '第一卷' }]
      })
    vi.spyOn(contentApi, 'listChapters')
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([{
        id: 'ch-2', volumeId: 'v-2', index: 1, title: '第一章', words: 0,
        status: 'outlined', outline: [], outlineNote: ''
      }])

    const firstLoad = store.load('p-1')
    const secondLoad = store.load('p-2')
    resolveFirst({
      id: 'p-1', title: '第一本', genre: '种田', status: 'ongoing', dailyGoal: 2000,
      dailyWords: 0, styleProfile: null, volumes: [{ id: 'v-1', index: 1, title: '第一卷' }]
    })
    await Promise.all([firstLoad, secondLoad])

    expect(store.loadedProjectId).toBe('p-2')
    expect(store.project?.title).toBe('第二本')
    expect(store.chapters[0]?.id).toBe('ch-2')
  })
})
