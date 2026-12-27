import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import WorkspaceView from './WorkspaceView.vue'
import { contentApi } from '@/api/content'
import { useCodexStore } from '@/stores/codex'
import { useProjectStore } from '@/stores/project'

describe('writing workspace word count', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    document.body.innerHTML = ''
  })

  it('keeps the loaded chapter count during editor initialization', async () => {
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
    const chapter = store.chapters[0]
    if (!chapter) throw new Error('test chapter not found')
    chapter.words = 4
    chapter.content = undefined
    store.activeId = chapter.id
    vi.spyOn(contentApi, 'getChapter').mockResolvedValue({ ...chapter, content: '<p>四字正文</p>', rev: 1 })
    vi.spyOn(contentApi, 'getContextBudget').mockResolvedValue({ layers: [] })
    vi.spyOn(contentApi, 'listProjectNotes').mockResolvedValue([])

    const wrapper = mount(WorkspaceView, { attachTo: document.body, global: { plugins: [pinia, router] } })
    await vi.waitFor(() => expect(wrapper.get('.ProseMirror').text()).toContain('四字正文'))
    await flushPromises()
    expect(store.active?.words).toBe(4)
    expect(wrapper.get('.paper-stats').text()).toBe('4 字')
    wrapper.unmount()
  })
})
