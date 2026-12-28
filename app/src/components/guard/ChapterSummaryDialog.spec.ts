import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { chapterSummaryApi, type ChapterSummary } from '@/api/consistency'
import * as http from '@/api/http'
import { useGuardStore } from '@/stores/guard'
import { useProjectStore } from '@/stores/project'
import GuardView from '@/views/GuardView.vue'
import ChapterSummaryDialog from './ChapterSummaryDialog.vue'

vi.mock('@/api/http', async importOriginal => ({
  ...await importOriginal<typeof http>(), USE_MOCK: false
}))

const runs = [3, 5].map(index => ({
  chapterId: 'c' + index, chapterIndex: index, chapterTitle: '木桥' + index, status: 'completed',
  bodyRev: index + 1, phases: { summary: 'succeeded', extract: 'succeeded', scan: 'succeeded' },
  updatedAt: '2026-01-01'
}))
const preview: ChapterSummary = {
  body_rev: 4, summary_revision: 'a'.repeat(64), summary: 'A boat leaves the shore.',
  state: 'ready', queued: false, model: 'summary-small'
}

function render(chapterId: string | null = null) {
  return mount(ChapterSummaryDialog, {
    attachTo: document.body, props: { projectId: 'project', chapterId, runs }
  })
}

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  document.body.replaceChildren()
})

describe('单章摘要维护', () => {
  it('全书和单章守卫按当前作品的生成及守卫权限显示入口，不在后台请求摘要', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(), routes: [{ path: '/projects/:projectId/guard', component: GuardView }]
    })
    await router.push('/projects/project/guard')
    const read = vi.spyOn(chapterSummaryApi, 'read')
    const guard = useGuardStore()
    const project = useProjectStore()
    project.project = {
      id: 'project', title: '测试作品', volumes: [], dailyGoal: 0, dailyWords: 0, styleProfile: null,
      permissions: ['view', 'run_guard']
    }
    project.loadedProjectId = guard.loadedProjectId = 'project'
    guard.loaded = true
    guard.overview = { ...guard.overview, canRunGuard: true, completed: 2, bodyRevisions: { c3: 4, c5: 6 }, runs }
    const wrapper = mount(GuardView, { global: { plugins: [pinia, router], stubs: { GuardCoverage: true } } })
    expect(wrapper.findComponent(ChapterSummaryDialog).exists()).toBe(false)
    project.project.permissions = ['view', 'run_guard', 'generate']
    await flushPromises()
    expect(wrapper.get('.guard-controls').text()).toContain('章节摘要')
    await router.push('/projects/project/guard?chapter=c5')
    await flushPromises()
    expect(wrapper.get('.guard-controls').text()).toContain('本章摘要')
    expect(read).not.toHaveBeenCalled()
    guard.overview.canRunGuard = false
    await flushPromises()
    expect(wrapper.findComponent(ChapterSummaryDialog).exists()).toBe(false)
    wrapper.unmount()
  })

  it('只对已完成的章节开放，打开和取消不生成', async () => {
    const read = vi.spyOn(chapterSummaryApi, 'read').mockResolvedValue({ ...preview, language_warning: true })
    const refresh = vi.spyOn(chapterSummaryApi, 'refresh')
    const confirm = vi.fn().mockReturnValue(false)
    vi.stubGlobal('confirm', confirm)
    const wrapper = render('c3')
    expect(read).not.toHaveBeenCalled()
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(read).toHaveBeenCalledWith('project', 'c3', 4, expect.any(AbortSignal))
    expect(wrapper.get('.summary-text').text()).toBe(preview.summary)
    expect(wrapper.get('.summary-warning').text()).toContain('核对人名')
    expect(wrapper.findAll('option')).toHaveLength(1)
    await wrapper.get('footer button').trigger('click')
    const message = confirm.mock.calls[0][0]
    expect(message).toContain('第 3 章已保存版本 4')
    expect(message).toContain('summary-small')
    expect(message).toContain('上游费用')
    expect(message).toContain('不扣个人积分')
    expect(refresh).not.toHaveBeenCalled()
    await wrapper.setProps({ runs: [{ ...runs[0], status: 'failed' }] })
    expect(wrapper.get('dialog').element.open).toBe(false)
    expect(wrapper.text()).not.toContain(preview.summary)
    expect(wrapper.text()).not.toContain('本章摘要')
    wrapper.unmount()
  })

  it('确认后仅提交一次，轮询期间旧摘要继续可读，成功后切换', async () => {
    vi.useFakeTimers()
    vi.stubGlobal('confirm', vi.fn().mockReturnValue(true))
    const read = vi.spyOn(chapterSummaryApi, 'read')
      .mockResolvedValueOnce(preview)
      .mockResolvedValueOnce({ ...preview, state: 'succeeded', summary: '船离开了码头。' })
    const refresh = vi.spyOn(chapterSummaryApi, 'refresh').mockResolvedValue({ ...preview, state: 'queued', queued: true })
    const wrapper = render()
    await wrapper.get('button').trigger('click')
    await flushPromises()
    await wrapper.get('footer button').trigger('click')
    await flushPromises()
    await wrapper.get('footer button').trigger('click')
    expect(refresh).toHaveBeenCalledTimes(1)
    expect(refresh).toHaveBeenCalledWith('project', 'c3', preview, expect.any(AbortSignal))
    expect(wrapper.text()).toContain('摘要已排队')
    expect(wrapper.text()).toContain(preview.summary)
    await vi.advanceTimersByTimeAsync(3000)
    await flushPromises()
    expect(wrapper.text()).toContain('船离开了码头。')
    expect(wrapper.text()).not.toContain(preview.summary)
    await vi.advanceTimersByTimeAsync(6000)
    expect(read).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })

  it('切章或项目切换后取消旧请求，失败只显示本章原摘要', async () => {
    let release!: (view: ChapterSummary) => void
    const read = vi.spyOn(chapterSummaryApi, 'read')
      .mockImplementationOnce(() => new Promise(resolve => { release = resolve }))
      .mockResolvedValueOnce({ ...preview, body_rev: 6, state: 'failed', summary: '小满藏起借据。' })
    const wrapper = render()
    await wrapper.get('button').trigger('click')
    await wrapper.get('select').setValue('c5')
    release(preview)
    await flushPromises()
    expect(read.mock.calls[0][3].aborted).toBe(true)
    expect(wrapper.text()).not.toContain(preview.summary)
    expect(wrapper.text()).toContain('小满藏起借据。')
    expect(wrapper.text()).toContain('原摘要已保留')
    await wrapper.setProps({ projectId: 'other' })
    expect(read.mock.calls[1][3].aborted).toBe(true)
    expect(wrapper.text()).not.toContain('小满藏起借据。')
    wrapper.unmount()
  })

  it('服务端发现版本冲突时清除旧确认，刷新只重读检查状态', async () => {
    vi.stubGlobal('confirm', vi.fn().mockReturnValue(true))
    vi.spyOn(chapterSummaryApi, 'read').mockResolvedValue(preview)
    const refresh = vi.spyOn(chapterSummaryApi, 'refresh').mockRejectedValue(new http.ApiError(409, 'private data'))
    const wrapper = render()
    await wrapper.get('button').trigger('click')
    await flushPromises()
    await wrapper.get('footer button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('private data')
    expect(wrapper.find('footer button').exists()).toBe(false)
    await wrapper.get('[role="alert"] button').trigger('click')
    expect(wrapper.emitted('reload')).toHaveLength(1)
    expect(refresh).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('仅向独立的摘要接口发送版本和确认，不发送正文或原摘要', async () => {
    const request = vi.spyOn(http, 'request').mockResolvedValue(preview)
    const signal = new AbortController().signal
    await chapterSummaryApi.read('a/b', 'c?d', 4, signal)
    await chapterSummaryApi.refresh('a/b', 'c?d', preview, signal)
    const base = '/consistency/projects/a%2Fb/chapters/c%3Fd/summary'
    expect(request).toHaveBeenNthCalledWith(1, base + '?body_rev=4', { signal, cache: 'no-store' })
    expect(request).toHaveBeenNthCalledWith(2, base + '/refresh', {
      method: 'POST', signal,
      body: JSON.stringify({ body_rev: 4, summary_revision: preview.summary_revision, confirm_model_usage: true })
    })
  })
})
