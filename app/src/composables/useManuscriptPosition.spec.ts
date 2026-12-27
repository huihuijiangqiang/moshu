import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { get as idbGet } from 'idb-keyval'
import type { Editor } from '@tiptap/core'
import * as session from '@/api/session'
import { contentApi } from '@/api/content'
import { useProjectStore } from '@/stores/project'
import WorkspaceView from '@/views/WorkspaceView.vue'
import { readManuscriptPosition, readRecentProjectId } from './useManuscriptPosition'

vi.mock('idb-keyval', () => ({ get: vi.fn(), set: vi.fn(), del: vi.fn() }))

const memory = new Map<string, string>()
const body = '<p data-paragraph-id="a">第一段小说内容</p><p data-paragraph-id="b">第二段小说内容</p>'
const position = () => readManuscriptPosition('writer', 'p1')

async function open(options: { query?: string; rev?: number; large?: boolean; deleted?: boolean } = {}) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/projects/:projectId/write', component: WorkspaceView },
      { path: '/workspace', component: { template: '<div />' } }
    ]
  })
  await router.push('/projects/p1/write' + (options.query ?? ''))
  const store = useProjectStore()
  await store.load('p1')
  store.chapters = store.chapters.filter(c => c.id === 'ch87' || (!options.deleted && c.id === 'ch88'))
  for (const chapter of store.chapters) {
    chapter.rev = options.rev ?? 3
    chapter.content = options.large
      ? Array.from({ length: 170 }, (_, i) => '<p>段落' + (i + 1) + '。'.repeat(720) + '</p>').join('')
      : body
  }
  store.activeId = 'ch87'
  const wrapper = mount(WorkspaceView, { attachTo: document.body, global: { plugins: [pinia, router] } })
  await flushPromises()
  const editor = (wrapper.get('.ProseMirror').element as HTMLElement & { editor: Editor }).editor
  const pane = wrapper.get('.wk-pane-paper').element
  return { wrapper, store, editor, pane, router }
}

async function rememberSecondChapter() {
  const { store, wrapper, editor, pane } = await open()
  store.activeId = 'ch88'
  await flushPromises()
  editor.commands.setTextSelection(5)
  pane.scrollTop = 136
  pane.dispatchEvent(new Event('scroll'))
  wrapper.unmount()
}

describe('manuscript positions', () => {
  beforeEach(() => {
    memory.clear()
    sessionStorage.clear()
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => memory.get(key) ?? null,
      setItem: (key: string, value: string) => memory.set(key, value),
      removeItem: (key: string) => memory.delete(key)
    })
    vi.spyOn(session, 'getSessionUser').mockReturnValue({ id: 'writer', name: '作者', email: null, plan: 'studio' })
    vi.spyOn(contentApi, 'getContextBudget').mockResolvedValue({ layers: [] })
    vi.spyOn(contentApi, 'listProjectNotes').mockResolvedValue([])
    vi.mocked(idbGet).mockReset()
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    document.body.innerHTML = ''
  })

  it('remembers the last chapter, cursor and scroll without recording text or crossing account boundaries', async () => {
    await rememberSecondChapter()
    expect(position()).toMatchObject({ chapterId: 'ch88', chapterIndex: 88, cursor: 5, scrollTop: 136, revision: 3 })
    expect(readRecentProjectId('writer')).toBe('p1')
    expect(readRecentProjectId('someone-else')).toBeNull()
    expect(readManuscriptPosition('writer', 'other')).toBeNull()
    expect(readManuscriptPosition(null, 'p1')).toBeNull()
    expect([...memory.values()].join('')).not.toContain('小说内容')
    const { store, editor, pane, wrapper } = await open()
    expect(store.activeId).toBe('ch88')
    expect(editor.state.selection.head).toBe(5)
    expect(pane.scrollTop).toBe(136)
    store.activeId = 'ch87'
    await flushPromises()
    expect(position()?.chapterId).toBe('ch87')
    wrapper.unmount()
  })

  it('keeps each open tab on its own chapter and falls back to the shared bookmark in a fresh tab', async () => {
    await rememberSecondChapter()
    const key = [...memory.keys()].find(key => key.startsWith('moshu.position.'))!
    const fromOtherTab = JSON.stringify({ chapterId: 'ch87', chapterIndex: 87, updatedAt: Date.now() + 500 })
    memory.set(key, fromOtherTab)
    expect(position()).toMatchObject({ chapterId: 'ch88', cursor: 5 })
    expect(sessionStorage.getItem(key)).not.toContain('小说内容')
    sessionStorage.clear()
    expect(position()).toMatchObject({ chapterId: 'ch87' })
    sessionStorage.setItem(key, 'malformed')
    expect(position()).toMatchObject({ chapterId: 'ch87' })
  })

  it('honors an explicit deep link and lets a deleted chapter fall back to the active chapter', async () => {
    await rememberSecondChapter()
    const linked = await open({ query: '?chapter=ch87&paragraph=a&start=0&end=2' })
    expect(linked.store.activeId).toBe('ch87')
    expect(linked.editor.state.selection.from).toBe(1)
    expect(linked.editor.state.selection.to).toBe(3)
    linked.wrapper.unmount()
    await rememberSecondChapter()
    const fallback = await open({ deleted: true })
    expect(fallback.store.activeId).toBe('ch87')
    expect(position()?.chapterId).toBe('ch87')
    fallback.store.chapters = []
    fallback.store.activeId = null
    await flushPromises()
    expect(position()).toBeNull()
    expect(readRecentProjectId('writer')).toBeNull()
    fallback.wrapper.unmount()
  })

  it('resumes the chapter only if a newer revision or local recovery draft invalidates precise positioning', async () => {
    await rememberSecondChapter()
    const changed = await open({ rev: 4 })
    expect(changed.store.activeId).toBe('ch88')
    expect(changed.pane.scrollTop).toBe(0)
    expect(changed.editor.state.selection.head).not.toBe(5)
    changed.wrapper.unmount()
    await rememberSecondChapter()
    vi.mocked(idbGet).mockResolvedValue({ html: '<p>本地修改</p>', at: Date.now() })
    const dirty = await open()
    expect(dirty.wrapper.text()).toContain('恢复本地草稿')
    expect(dirty.wrapper.get('.local-recovery').text()).toContain('本地修改')
    expect(dirty.wrapper.get('.ProseMirror').attributes('contenteditable')).toBe('false')
    expect(dirty.wrapper.find('.ai-floating').exists()).toBe(false)
    expect(dirty.editor.getText()).not.toContain('本地修改')
    expect(position()?.cursor).toBeUndefined()
    dirty.wrapper.unmount()
  })

  it('reopens a paged manuscript on the same page without inserting it into the editor', async () => {
    const first = await open({ large: true })
    await first.wrapper.get('button[aria-label="下一页"]').trigger('click')
    first.wrapper.unmount()
    expect(position()?.page).toBe(2)
    const second = await open({ large: true })
    expect(second.wrapper.get('.large-reader-body p').text()).toContain('段落81')
    expect(second.editor.getText()).toBe('')
    second.wrapper.unmount()
  })

  it('restores the viewport of a cached editor when the browser resets it while detached', async () => {
    const { router, editor, pane, wrapper } = await open()
    editor.commands.setTextSelection(6)
    pane.scrollTop = 1260
    pane.dispatchEvent(new Event('scroll'))
    await router.push('/workspace')
    await flushPromises()
    pane.scrollTop = 0
    await router.push('/projects/p1/write')
    await flushPromises()
    expect(editor.state.selection.head).toBe(6)
    expect(pane.scrollTop).toBe(1260)
    wrapper.unmount()
  })

  it('keeps the current manuscript intact on a round trip through the shelf and skips unsaved offsets', async () => {
    const { router, editor, pane, wrapper } = await open()
    vi.spyOn(contentApi, 'saveChapter').mockResolvedValue({ rev: 4 })
    editor.commands.insertContent('尚未保存')
    pane.scrollTop = 272
    await flushPromises()
    await router.push('/workspace')
    expect(position()?.cursor).toBeUndefined()
    await router.push('/projects/p1/write')
    await flushPromises()
    expect(editor.getText()).toContain('尚未保存')
    expect(pane.scrollTop).toBe(272)
    wrapper.unmount()
  })

  it('uses the acknowledged revision when a pending save succeeds', async () => {
    const { editor, store, wrapper } = await open()
    const save = vi.spyOn(contentApi, 'saveChapter').mockResolvedValue({ rev: 4 })
    editor.commands.insertContent('写作')
    await flushPromises()
    window.dispatchEvent(new Event('online'))
    await flushPromises()
    expect(save).toHaveBeenCalledTimes(1)
    expect(store.active?.rev).toBe(4)
    window.dispatchEvent(new Event('pagehide'))
    expect(position()).toMatchObject({ revision: 4, cursor: editor.state.selection.head })
    wrapper.unmount()
  })

  it('ignores unreadable or malformed browser storage', () => {
    vi.stubGlobal('localStorage', { getItem: () => '{' })
    expect(position()).toBeNull()
    vi.stubGlobal('localStorage', { getItem: () => { throw new Error('storage disabled') } })
    expect(readRecentProjectId('writer')).toBeNull()
  })
})
