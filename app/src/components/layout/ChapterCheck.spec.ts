import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { storyHooksApi } from '@/api/story-hooks'
import { useGuardStore } from '@/stores/guard'
import { useProjectStore } from '@/stores/project'
import type { GenerationDraftSummary, ReviewWorkspace, StoryHook } from '@/types'
import ChapterCheck from './ChapterCheck.vue'

function mountCheck(online = true) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const project = useProjectStore()
  project.project = { id: 'p1', title: '剑起山河', volumes: [], dailyWords: 10, dailyGoal: 1000, styleProfile: null }
  project.chapters = [1, 2, 3].map(n => ({
    id: `c${n}`, title: '断刃', index: n * 1024, volumeId: 'v1',
    outline: ['重回兵器坊'], outlineNote: '', bodyNeedsRevision: n === 2,
    words: n === 3 ? 0 : 1200, status: 'drafting', content: '<p>雪停了。</p>'
  }))
  project.activeId = 'c2'
  const guard = useGuardStore()
  guard.loadedProjectId = 'p1'
  const wrapper = mount(ChapterCheck, {
    global: { plugins: [pinia] },
    props: { saveLabel: '已保存 08:00', online }
  })
  const toggle = () => wrapper.get('button[aria-expanded]').trigger('click')
  const row = (target: string) => wrapper.get(`[data-target="${target}"]`)
  return { wrapper, project, guard, toggle, row }
}

function hook(payoffByChapter: number, status: StoryHook['status'] = 'open'): StoryHook {
  return {
    id: `h-${payoffByChapter}-${status}`, projectId: 'p1', sourceChapterId: 'c1',
    hookType: '悬念', concreteEvent: '城门落锁', unresolvedQuestion: '谁在城外？',
    payoffByChapter, status, noveltySignature: '', resolution: '', revision: 1, createdAt: '', updatedAt: ''
  }
}

describe('本章检查', () => {
  afterEach(() => vi.restoreAllMocks())

  it('展开才读伏笔，按卷章顺序识别到期项，打开各入口不改正文或触发扫描', async () => {
    const list = vi.spyOn(storyHooksApi, 'list').mockResolvedValue([
      hook(1), hook(2), hook(2, 'deferred'), hook(2, 'resolved'), hook(3)
    ])
    const { project, guard, wrapper, toggle, row } = mountCheck()
    const rescan = vi.spyOn(guard, 'rescan')
    expect(list).not.toHaveBeenCalled()
    expect(wrapper.find('[data-target]').exists()).toBe(false)
    expect(wrapper.text()).toContain('已保存 08:00')
    await toggle()
    await flushPromises()
    expect(list).toHaveBeenCalledWith('p1', ['open', 'deferred'])
    expect(row('outline').text()).toContain('正文待调整')
    expect(row('hooks').text()).toContain('2 条计划本章回收')
    expect(row('guard').text()).toContain('尚未检查')
    const targets = ['outline', 'drafts', 'hooks', 'guard', 'review']
    for (const target of targets) await row(target).trigger('click')
    expect(wrapper.emitted('open')).toEqual(targets.map(target => [target]))
    expect(project.active?.content).toBe('<p>雪停了。</p>')
    expect(rescan).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('只展示本章待处理的候选、最近一轮批注及已检查版本', async () => {
    vi.spyOn(storyHooksApi, 'list').mockResolvedValue([])
    const { wrapper, toggle, row, guard } = mountCheck()
    const drafts = [
      { chapterId: 'c2', status: 'ready' }, { chapterId: 'c2', status: 'rejected' },
      { chapterId: 'c2', status: 'accepted' }, { chapterId: 'c1', status: 'failed' }
    ].map(item => ({ ...item, projectId: 'p1' })) as GenerationDraftSummary[]
    const reviewWorkspace = {
      chapterId: 'c2',
      rounds: [{ stale: true, status: 'approved', comments: [{ status: 'open' }, { status: 'resolved' }] }]
    } as ReviewWorkspace
    await wrapper.setProps({ drafts, reviewWorkspace })
    guard.overview.runs = [{
      chapterId: 'c2', chapterIndex: 2048, chapterTitle: '断刃', bodyRev: 7, updatedAt: '', status: 'completed',
      phases: { scan: 'succeeded', extract: 'succeeded', summary: 'succeeded' }
    }]
    await toggle()
    await flushPromises()
    expect(row('drafts').text()).toContain('1 份待处理')
    expect(row('review').text()).toContain('旧版意见 · 1 条批注待处理')
    expect(row('guard').text()).toContain('第 7 版暂无待办')
    expect(row('hooks').text()).toContain('本章没有到期伏笔')
    wrapper.unmount()
  })

  it('离线、尚未载入及读取失败时不给出已检查的结论', async () => {
    const list = vi.spyOn(storyHooksApi, 'list').mockRejectedValue(new Error('offline'))
    const { wrapper, row, toggle } = mountCheck(false)
    await toggle()
    expect(list).not.toHaveBeenCalled()
    expect(row('hooks').text()).toContain('离线，尚未检查')
    await wrapper.setProps({ online: true, draftsLoading: true, reviewLoading: true })
    expect(row('drafts').text()).toContain('读取中')
    expect(row('review').text()).toContain('读取中')
    await wrapper.setProps({ drafts: [], draftsLoading: false, draftsError: true, reviewLoading: false, reviewError: 'error' })
    await flushPromises()
    for (const target of ['drafts', 'review', 'hooks']) expect(row(target).text()).toContain('读取失败，尚未检查')
    wrapper.unmount()
  })

  it('切章时收起，前一章的延迟响应不会覆盖新章的检查结果', async () => {
    let resolveFirst!: (hooks: StoryHook[]) => void
    vi.spyOn(storyHooksApi, 'list')
      .mockImplementationOnce(() => new Promise(resolve => { resolveFirst = resolve }))
      .mockResolvedValueOnce([hook(3)])
    const { wrapper, toggle, project, row } = mountCheck()
    await toggle()
    project.activeId = 'c3'
    await flushPromises()
    expect(wrapper.get('button[aria-expanded]').attributes('aria-expanded')).toBe('false')
    await toggle()
    resolveFirst([])
    await flushPromises()
    expect(row('hooks').text()).toContain('1 条计划本章回收')
    expect(row('guard').text()).toContain('正文为空，尚未检查')
    wrapper.unmount()
  })
})
