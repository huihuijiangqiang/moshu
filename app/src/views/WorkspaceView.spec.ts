import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { openWritingAction } from '@/router/writing-intent'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import WorkspaceView from './WorkspaceView.vue'
import { contentApi } from '@/api/content'
import { ApiError } from '@/api/http'
import { useCodexStore } from '@/stores/codex'
import { useProjectStore } from '@/stores/project'
import { useShellStore } from '@/stores/shell'
import { GenerationError, generationDraftApi, streamChapter } from '@/api/generation'
import { scenesApi, type ChapterScene } from '@/api/scenes'
import type { GenerationDraftDetail, GenerationDraftSummary } from '@/types'

vi.mock('@/api/generation', async () => {
  const actual = await vi.importActual<typeof import('@/api/generation')>('@/api/generation')
  return { ...actual, streamChapter: vi.fn(() => () => undefined) }
})

describe('mobile writing workspace', () => {
  const originalWidth = window.innerWidth

  beforeEach(() => {
    document.body.innerHTML = ''
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 390 })
  })

  afterEach(() => {
    vi.restoreAllMocks()
    document.body.innerHTML = ''
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: originalWidth })
  })

  it.each(['viewer', 'assigned'])('keeps the shared chapter read-only without loading drafts for %s', async access => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1440 })
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:projectId/write', component: WorkspaceView }]
    })
    await router.push('/projects/p1/write')
    const store = useProjectStore()
    await router.isReady()
    await Promise.all([store.load('p1'), useCodexStore().load('p1')])
    store.project!.orgId = 'team'
    store.project!.permissions = access === 'viewer' ? ['view'] : ['view', 'edit_body', 'manage_outline', 'generate']
    if (access === 'assigned') store.chapters.forEach(chapter => { chapter.assignedElsewhere = true })
    const list = vi.spyOn(generationDraftApi, 'list').mockResolvedValue([])
    vi.spyOn(contentApi, 'listProjectNotes').mockResolvedValue([])
    const view = mount(WorkspaceView, { attachTo: document.body, global: { plugins: [pinia, router] } })
    await flushPromises()
    expect(view.get('.ProseMirror').attributes('contenteditable')).toBe('false')
    expect(view.get('.mobile-readonly-banner').text()).toContain('本章只读')
    expect(view.find('.ai-floating').exists()).toBe(false)
    expect(view.get('.chapter-create').attributes('disabled')).toBeDefined()
    expect(view.text()).not.toContain('按章纲生成整章')
    expect(view.findAll('.wk-pane-right .wk-tab').map(button => button.text())).toEqual(['笔记', '资料'])
    expect(list).not.toHaveBeenCalled()
    view.unmount()
  })

  it('keeps manuscript read-only and opens the persistent quick-note panel', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/projects/:projectId/write', component: WorkspaceView },
        { path: '/projects/:projectId/outline', component: { template: '<div />' } },
        { path: '/projects/:projectId/guard', component: { template: '<div />' } }
      ]
    })
    await router.push('/projects/p1/write')
    await router.isReady()
    await Promise.all([useProjectStore().load('p1'), useCodexStore().load('p1')])
    vi.spyOn(contentApi, 'getContextBudget').mockResolvedValue({ layers: [] })
    vi.spyOn(contentApi, 'listProjectNotes').mockResolvedValue([])

    const wrapper = mount(WorkspaceView, {
      attachTo: document.body,
      global: { plugins: [pinia, router] }
    })
    await flushPromises()

    expect(wrapper.get('.mobile-readonly-banner').text()).toContain('手机只读')
    expect(wrapper.get('.ProseMirror').attributes('contenteditable')).toBe('false')
    expect(wrapper.find('.ai-floating').exists()).toBe(false)
    await wrapper.get('.mobile-readonly-banner button').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.wk-pane-right .wk-tab').map((button) => button.text())).toEqual(['笔记', '候选'])
    wrapper.unmount()
  })

  it('keeps an open prompt when resizing across desktop and tablet layouts, while phones stay read-only', async () => {
    const resize = async (width: number) => {
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: width })
      window.dispatchEvent(new Event('resize'))
      await flushPromises()
    }
    await resize(1440)
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:projectId/write', component: WorkspaceView }]
    })
    await router.push('/projects/p1/write')
    await useProjectStore().load('p1')
    const shell = useShellStore()
    shell.rightOpen = true
    const wrapper = mount(WorkspaceView, { attachTo: document.body, global: { plugins: [pinia, router] } })
    await flushPromises()
    await wrapper.findAll('button').find(button => button.text() === '预览提示词')!.trigger('click')
    await flushPromises()
    const preview = wrapper.get('.prompt-preview').element
    for (const width of [1024, 768, 1440]) {
      await resize(width)
      expect(wrapper.get('.prompt-preview').element).toBe(preview)
    }
    await resize(390)
    expect(wrapper.find('.prompt-preview').exists()).toBe(false)
    expect(wrapper.get('.ProseMirror').attributes('contenteditable')).toBe('false')
    expect(streamChapter).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('creates a chapter from the writing sidebar after the current body is safe', async () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1200 })
    Object.defineProperty(navigator, 'onLine', { configurable: true, value: true })
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/projects/:projectId/write', component: WorkspaceView },
        { path: '/projects/:projectId/outline', component: { template: '<div />' } },
        { path: '/projects/:projectId/guard', component: { template: '<div />' } },
        { path: '/projects/:projectId/codex', component: { template: '<div />' } }
      ]
    })
    await router.push('/projects/p1/write')
    await router.isReady()
    const store = useProjectStore()
    await Promise.all([store.load('p1'), useCodexStore().load('p1')])
    const shell = useShellStore()
    shell.leftOpen = true
    shell.rightOpen = false
    const current = store.active
    if (!current) throw new Error('active chapter not found')
    const created = {
      ...current,
      id: 'ch-new-from-write',
      index: current.index + 1,
      title: '未命名章节',
      words: 0,
      content: ''
    }
    const insert = vi.spyOn(contentApi, 'insertChapter').mockResolvedValue(created)
    const wrapper = mount(WorkspaceView, {
      attachTo: document.body,
      global: { plugins: [pinia, router] }
    })
    await flushPromises()
    expect(wrapper.find('.mobile-readonly-banner').exists()).toBe(false)

    await wrapper.get('.wk-pane-left button[aria-label="新建章节"]').trigger('click')
    await vi.waitFor(() => expect(insert).toHaveBeenCalledTimes(1), { timeout: 3000 })
    await flushPromises()
    expect(insert).toHaveBeenCalledWith('p1', current.volumeId, current.index, { afterId: current.id, count: 5 })
    expect(store.activeId).toBe(created.id)
    expect(store.chapters[store.chapters.indexOf(current) + 1]?.id).toBe(created.id)
    wrapper.unmount()
  })

  it('pages an oversized chapter without loading it into the editor', async () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1280 })
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:projectId/write', component: WorkspaceView }]
    })
    await router.push('/projects/p1/write')
    await router.isReady()
    const store = useProjectStore()
    await Promise.all([store.load('p1'), useCodexStore().load('p1')])
    const large = store.chapters.find((chapter) => chapter.id === 'ch87')
    const normal = store.chapters.find((chapter) => chapter.id === 'ch88')
    if (!large || !normal) throw new Error('test chapters not found')
    large.content = Array.from({ length: 200 }, (_, index) =>
      `<p data-paragraph-id="large-${index + 1}">段落${index + 1}${'叙述'.repeat(350)}</p>`
    ).join('')
    expect(new DOMParser().parseFromString(large.content, 'text/html').body.children.length).toBe(200)
    normal.content = Array.from({ length: 820 }, (_, index) =>
      `<p data-paragraph-id="dialogue-${index}" data-origin="${'a'.repeat(110)}">普通章节正文，人物对话第${index}段。</p>`
    ).join('')
    expect(normal.content.length).toBeGreaterThan(120_000)
    store.activeId = large.id
    vi.spyOn(contentApi, 'getContextBudget').mockResolvedValue({ layers: [] })
    vi.spyOn(contentApi, 'listProjectNotes').mockResolvedValue([])

    const wrapper = mount(WorkspaceView, { attachTo: document.body, global: { plugins: [pinia, router] } })
    await vi.waitFor(() => expect(wrapper.findAll('.large-reader-body p')).toHaveLength(80))
    expect(wrapper.get('.large-reader-body p').text()).toContain('段落1')
    expect(wrapper.get('.ProseMirror').text()).toBe('')

    await wrapper.get('button[aria-label="下一页"]').trigger('click')
    expect(wrapper.get('.large-reader-body p').text()).toContain('段落81')
    store.activeId = normal.id
    await vi.waitFor(() => expect(wrapper.find('.large-reader').exists()).toBe(false), { timeout: 8000 })
    expect(wrapper.get('.ProseMirror').text()).toContain('普通章节正文')
    expect(wrapper.get('.ProseMirror').text()).toContain('人物对话第819段。')
    expect(wrapper.get('.ProseMirror').attributes('contenteditable')).toBe('true')
    wrapper.unmount()
  })

  it('starts the first chapter candidate once after the wizard redirects', async () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1200 })
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:projectId/write', component: WorkspaceView }]
    })
    await openWritingAction(router, '/projects/p1/write?chapter=ch88&autoGenerate=1')
    await router.isReady()
    const store = useProjectStore()
    await Promise.all([store.load('p1'), useCodexStore().load('p1')])
    const chapter = store.chapters.find((item) => item.id === 'ch88')
    if (!chapter) throw new Error('chapter not found')
    chapter.content = '<p data-paragraph-id="empty-first-paragraph"></p>'
    vi.spyOn(contentApi, 'getContextBudget').mockResolvedValue({ layers: [] })
    vi.spyOn(contentApi, 'listProjectNotes').mockResolvedValue([])

    const wrapper = mount(WorkspaceView, {
      attachTo: document.body,
      global: { plugins: [pinia, router] }
    })
    await vi.waitFor(() => expect(streamChapter).toHaveBeenCalledTimes(1), { timeout: 3000 })

    expect(streamChapter).toHaveBeenCalledWith(
      expect.objectContaining({ chapterId: 'ch88', targetWords: 3000, model: 'basic' }),
      expect.any(Object)
    )
    expect(router.currentRoute.value.query.autoGenerate).toBeUndefined()
    expect(router.currentRoute.value.query.chapter).toBeUndefined()
    const draft: GenerationDraftDetail = {
      id: 'draft-test', runId: 'run', projectId: 'p1', chapterId: 'ch88', kind: 'chapter',
      status: 'ready', generatedWords: 12, excerpt: '夜风里。', requestSummary: {}, errorCode: null,
      createdAt: '2026-09-08T10:00:00Z', updatedAt: '2026-09-08T10:01:00Z', acceptedAt: null,
      reviewVersion: 0, review: { total: 1, pending: 1, accepted: 0, rejected: 0 },
      content: '夜风里。', segments: [{ id: 's1', decision: 'pending', text: '夜风里。' }]
    }
    vi.spyOn(generationDraftApi, 'list').mockResolvedValue([draft])
    vi.spyOn(generationDraftApi, 'get').mockResolvedValue(draft)
    const accept = vi.spyOn(generationDraftApi, 'accept').mockRejectedValueOnce(
      new ApiError(409, JSON.stringify({ detail: { code: 'DRAFT_QUALITY_REVIEW_REQUIRED' } }))
    )
    const stream = vi.mocked(streamChapter).mock.calls[0]![1]
    stream.onChunk?.('夜风里。')
    stream.onDone?.({ draftId: draft.id, quality: { requiresReview: true } })
    await flushPromises()
    const review = wrapper.get('.ai-draft-bar .chip-strong')
    expect(review.text()).toContain('审阅后采纳')
    await review.trigger('click')
    await flushPromises()
    expect(accept).not.toHaveBeenCalled()
    expect(wrapper.find('.draft-detail').exists()).toBe(true)
    await wrapper.get('.draft-back').trigger('click')
    // Older streams lack the review flag. Their 409 must lead to review as well.
    window.dispatchEvent(new CustomEvent('moshu:draft-action', { detail: { action: 'accept', draftId: draft.id } }))
    await flushPromises()
    expect(accept).toHaveBeenCalledTimes(1)
    expect(wrapper.find('.draft-detail').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('DRAFT_QUALITY_REVIEW_REQUIRED')
    expect(wrapper.text()).not.toContain('生成未完成')
    expect(streamChapter).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('keeps scene context visible and links it back to planning and chapter guard', async () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1200 })
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/projects/:projectId/write', component: WorkspaceView },
        { path: '/projects/:projectId/outline', component: { template: '<div />' } },
        { path: '/projects/:projectId/guard', component: { template: '<div />' } }
      ]
    })
    const scene: ChapterScene = {
      id: 'scene-ch89-review', chapterId: 'ch89', order: 2,
      goal: '拿到出城文书', obstacle: '校尉认出了印泥', turn: '校尉提出交换条件',
      infoGain: '', emotionShift: '', hook: '', status: 'ready', rev: 1, outlineRev: 1,
      createdAt: '2026-01-01T00:00:00Z', updatedAt: '2026-01-01T00:00:00Z'
    }
    vi.spyOn(scenesApi, 'list').mockResolvedValue([scene])
    vi.spyOn(contentApi, 'getContextBudget').mockResolvedValue({ layers: [] })
    vi.spyOn(contentApi, 'listProjectNotes').mockResolvedValue([])
    await router.push('/projects/p1/write?chapter=ch89&scene=scene-ch89-review')
    await router.isReady()
    await Promise.all([useProjectStore().load('p1'), useCodexStore().load('p1')])

    const wrapper = mount(WorkspaceView, {
      attachTo: document.body,
      global: { plugins: [pinia, router] }
    })
    await vi.waitFor(() => expect(wrapper.find('.scene-context-strip').exists()).toBe(true))
    expect(wrapper.get('.scene-context-strip').text()).toContain('拿到出城文书')

    await wrapper.findAll('.scene-context-actions button')[0].trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/projects/p1/outline')
    expect(router.currentRoute.value.query).toMatchObject({
      chapter: 'ch89', mode: 'scenes', scene: 'scene-ch89-review'
    })

    await router.push('/projects/p1/write?chapter=ch89&scene=scene-ch89-review')
    await flushPromises()
    await wrapper.findAll('.scene-context-actions button')[1].trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/projects/p1/guard')
    expect(router.currentRoute.value.query).toMatchObject({ chapter: 'ch89' })
    wrapper.unmount()
  })

  it.each(['editor', 'paged', 'stale'] as const)('opens cited paragraphs only on the matching saved version · %s', async mode => {
    vi.mocked(streamChapter).mockClear()
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1440 })
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:projectId/write', component: WorkspaceView }]
    })
    const paragraph = mode === 'paged' ? 82 : 2
    await router.push('/projects/p1/write?chapter=ch87&sourceParagraph=' + paragraph + '&sourceRev=5')
    await router.isReady()
    const store = useProjectStore()
    await store.load('p1')
    const intro = mode === 'paged' ? ('<p>' + '雨'.repeat(1300) + '</p>').repeat(81) : '<p>开头。</p><p></p>'
    vi.spyOn(contentApi, 'getChapter').mockResolvedValue({
      ...store.chapters.find(item => item.id === 'ch87')!,
      content: intro + '<p>渡口没有那只木箱。</p>', rev: mode === 'stale' ? 6 : 5
    })
    store.activeId = 'ch87'
    vi.spyOn(contentApi, 'listProjectNotes').mockResolvedValue([])
    const wrapper = mount(WorkspaceView, { attachTo: document.body, global: { plugins: [pinia, router] } })
    await vi.waitFor(() => expect(router.currentRoute.value.query.sourceRev).toBeUndefined(), { timeout: 4000 })
    await flushPromises()
    if (mode === 'stale') {
      expect(wrapper.text()).toContain('引用来自正文第 5 版')
      expect(wrapper.find('.review-located-paragraph').exists()).toBe(false)
    } else {
      expect(wrapper.get('.review-located-paragraph').text()).toBe('渡口没有那只木箱。')
      if (mode === 'paged') expect(wrapper.get<HTMLInputElement>('[aria-label="跳转页码"]').element.value).toBe('2')
    }
    expect(router.currentRoute.value.query).toEqual({})
    expect(streamChapter).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('applies an external naturalization replacement immediately when the editor is clean', async () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1200 })
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:projectId/write', component: WorkspaceView }]
    })
    await router.push('/projects/p1/write?chapter=ch87')
    await router.isReady()
    const store = useProjectStore()
    await store.load('p1')
    const chapterStructure = store.chapters.find((item) => item.id === 'ch87')
    if (!chapterStructure) throw new Error('chapter not found')
    vi.spyOn(contentApi, 'getChapter').mockResolvedValue({
      ...chapterStructure,
      content: '<p>沈砚正在检查旧伤。</p>',
      rev: 1
    })
    store.activeId = 'ch87'
    await store.openChapter('ch87')
    vi.spyOn(contentApi, 'getContextBudget').mockResolvedValue({ layers: [] })
    vi.spyOn(contentApi, 'listProjectNotes').mockResolvedValue([])
    const wrapper = mount(WorkspaceView, { attachTo: document.body, global: { plugins: [pinia, router] } })
    await vi.waitFor(() => expect(wrapper.get('.ProseMirror').text()).toContain('沈砚'), { timeout: 3000 })
    const chapter = store.chapters.find((item) => item.id === 'ch87')
    if (!chapter) throw new Error('chapter not found')
    chapter.content = '<p>自然化后的正文</p>'
    chapter.rev = (chapter.rev ?? 0) + 1
    window.dispatchEvent(new CustomEvent('moshu:chapter-replaced', { detail: { chapterIds: ['ch87'] } }))
    await vi.waitFor(() => expect(wrapper.get('.ProseMirror').text()).toContain('自然化后的正文'))
    expect(wrapper.text()).toContain('正文已同步自然化修改')
    wrapper.unmount()
  })

  it('protects a pending or failed body and retries without treating it as an empty manuscript', async () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1280 })
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:projectId/write', component: WorkspaceView }]
    })
    await router.push('/projects/p1/write')
    const store = useProjectStore()
    await store.load('p1')
    const chapter = store.active!
    chapter.content = undefined
    let fail!: () => void
    vi.spyOn(contentApi, 'getChapter')
      .mockImplementationOnce(() => new Promise((_, reject) => { fail = () => reject(new Error('network')) }))
      .mockResolvedValueOnce({ ...chapter, content: '<p>恢复的章节</p>', rev: 7 })
    const changes = vi.spyOn(store, 'setWords')
    const wrapper = mount(WorkspaceView, { attachTo: document.body, global: { plugins: [pinia, router] } })
    await flushPromises()
    expect(wrapper.get('.workspace-loading').text()).toContain('正在读取正文')
    expect(wrapper.get('.ProseMirror').attributes('contenteditable')).toBe('false')
    expect(wrapper.find('.ai-bar').exists()).toBe(false)
    fail()
    await flushPromises()
    expect(wrapper.get('.workspace-loading').text()).toContain('正文暂时无法加载')
    expect(chapter.content).toBeUndefined()
    await wrapper.get('.workspace-loading button').trigger('click')
    await vi.waitFor(() => expect(wrapper.get('.ProseMirror').text()).toContain('恢复的章节'))
    expect(wrapper.get('.ProseMirror').attributes('contenteditable')).toBe('true')
    window.dispatchEvent(new Event('resize'))
    await flushPromises()
    expect(changes).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('locates a specific interrupted candidate without starting a new paid request, then handles a failed continuation', async () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1280 })
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:projectId/write', component: WorkspaceView }]
    })
    await router.push('/projects/p1/write')
    await router.isReady()
    const store = useProjectStore()
    await Promise.all([store.load('p1'), useCodexStore().load('p1')])
    const chapterId = store.activeId
    if (!chapterId) throw new Error('active chapter not found')
    const summary: GenerationDraftSummary = {
      id: 'draft-interrupted', runId: 'run-interrupted', projectId: 'p1', chapterId, kind: 'chapter',
      status: 'failed', generatedWords: 320, excerpt: '雨声压住了院外的脚步。',
      requestSummary: {
        targetWords: 2500, model: 'advanced', modelId: 'auto', contextMode: 'deep',
        instruction: '院外有人', dialogueDensity: 'low', useStyleProfile: false
      },
      errorCode: 'network_error', createdAt: '2026-09-08T10:00:00Z', updatedAt: '2026-09-08T10:01:00Z',
      acceptedAt: null, reviewVersion: 0, review: { total: 1, pending: 1, accepted: 0, rejected: 0 }
    }
    const detail: GenerationDraftDetail = {
      ...summary,
      content: '雨声压住了院外的脚步。',
      segments: [{ id: 'segment-1', text: '雨声压住了院外的脚步。', decision: 'pending' }]
    }
    vi.spyOn(contentApi, 'getContextBudget').mockResolvedValue({ layers: [] })
    vi.spyOn(contentApi, 'listProjectNotes').mockResolvedValue([])
    vi.spyOn(generationDraftApi, 'list').mockResolvedValue([summary])
    vi.spyOn(generationDraftApi, 'get').mockResolvedValue(detail)
    const continuation = vi.spyOn(generationDraftApi, 'continue').mockImplementation(() => {
      throw new GenerationError('continuation_not_available', '当前候选已经无法继续，请重新生成')
    })

    vi.mocked(streamChapter).mockClear()
    await router.push({ query: { chapter: chapterId, draft: summary.id, autoGenerate: '1' } })
    const wrapper = mount(WorkspaceView, { attachTo: document.body, global: { plugins: [pinia, router] } })
    await flushPromises()
    await vi.waitFor(() => expect(wrapper.find('.workspace-loading').exists()).toBe(false))
    await vi.waitFor(() => expect(wrapper.find('.draft-detail').exists()).toBe(true))
    expect(generationDraftApi.get).toHaveBeenCalledWith('draft-interrupted')
    expect(wrapper.get('.draft-detail').text()).toContain('雨声压住了院外的脚步。')
    expect(router.currentRoute.value.query.draft).toBeUndefined()
    expect(streamChapter).not.toHaveBeenCalled()
    expect(continuation).not.toHaveBeenCalled()
    for (const width of [1024, 768, 390, 320, 1280]) {
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: width })
      window.dispatchEvent(new Event('resize'))
      await flushPromises()
      expect(wrapper.get('.draft-detail').text()).toContain('雨声压住了院外的脚步。')
      if (width <= 700) {
        expect(wrapper.get('.draft-detail').text()).toContain('只读预览')
        expect(wrapper.find('.draft-actions, .draft-review-tools, .draft-segment button').exists()).toBe(false)
        expect(wrapper.get('.ProseMirror').attributes('contenteditable')).toBe('false')
      }
    }
    const continueButton = wrapper.findAll('.draft-actions button').find((button) => button.text() === '从末尾继续')
    if (!continueButton) throw new Error('continue button not found')
    const additional = wrapper.get<HTMLInputElement>('[aria-label="追加字数"]')
    expect(additional.element.value).toBe('2180')
    await additional.setValue('199')
    expect(continueButton.attributes('disabled')).toBeDefined()
    await additional.setValue('1200')
    await wrapper.get('[aria-label="续写要求"]').setValue('收束本章')
    await continueButton.trigger('click')
    await flushPromises()

    expect(continuation).toHaveBeenCalledWith('draft-interrupted', {
      expectedProvider: { source: 'platform', configId: null },
      targetWords: 1200, model: 'advanced', modelId: 'auto', contextMode: 'deep',
      instruction: '收束本章', dialogueDensity: 'low', useStyleProfile: false
    }, expect.any(Object))
    expect(wrapper.get('.draft-resume').text()).toContain('当前候选已经无法继续')
    expect(continueButton.attributes('disabled')).toBeUndefined()
    const aiTab = wrapper.findAll('.wk-tab').find((button) => button.text() === 'AI')
    if (!aiTab) throw new Error('AI tab not found')
    await aiTab.trigger('click')
    expect(wrapper.get('.generation-recovery').text()).toContain('当前候选已经无法继续，请重新生成')
    wrapper.unmount()
  })
})
