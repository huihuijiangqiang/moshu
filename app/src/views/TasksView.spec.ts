import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const { overview, trigger } = vi.hoisted(() => ({ overview: vi.fn(), trigger: vi.fn() }))
vi.mock('@/api/tasks', () => ({
  tasksApi: { overview, trigger }
}))

import TasksView from './TasksView.vue'

describe('TasksView', () => {
  beforeEach(() => { vi.clearAllMocks() })

  it('renders persisted activity and starts a safe retry action', async () => {
    overview.mockResolvedValue({
      generated_at: '2026-09-08T00:00:00Z',
      counts: { total: 1, queued: 0, running: 0, succeeded: 0, failed: 1, cancelled: 0 },
      items: [{
        id: 'consistency:1', kind: 'consistency', title: '一致性扫描', project_id: 'p1', project_title: '春日记',
        chapter_id: 'c1', chapter_index: 1, chapter_title: '第一章', state: 'failed', source_status: 'failed',
        progress: 67, progress_label: '抽取 succeeded · 摘要 failed · 扫描 succeeded',
        created_at: '2026-09-08T00:00:00Z', updated_at: '2026-09-08T00:01:00Z', started_at: null,
        finished_at: null, error_code: 'provider_error', error_detail: '上游暂不可用', open_path: '/projects/p1/guard',
        retry: { method: 'POST', path: '/consistency/scan', body: { chapter_id: 'c1', body_rev: 1 }, label: '重新扫描' }
      }], limit: 25, offset: 0, total_matching: 1, has_more: false
    })
    trigger.mockResolvedValue(undefined)
    const wrapper = mount(TasksView, { attachTo: document.body })
    await flushPromises()
    expect(wrapper.text()).toContain('春日记')
    expect(wrapper.text()).toContain('需要处理')
    await wrapper.get('.task-actions .text-button').trigger('click')
    expect(trigger).not.toHaveBeenCalled()
    expect(wrapper.get('.retry-confirm').text()).toContain('可能产生费用')
    await wrapper.get('.retry-confirm button').trigger('click')
    expect(trigger).not.toHaveBeenCalled()
    await wrapper.get('.task-actions .text-button').trigger('click')
    await wrapper.get('.retry-confirm button:last-child').trigger('click')
    await flushPromises()
    expect(trigger).toHaveBeenCalledWith(expect.objectContaining({ path: '/consistency/scan' }))
    expect(wrapper.text()).toContain('已提交')
    wrapper.unmount()
  })

  it('queries the server for earlier pages and ignores outdated search responses', async () => {
    const result = {
      counts: { total: 150, running: 0, queued: 0, failed: 10, succeeded: 120, cancelled: 20 },
      items: [{ id: 'a', kind: 'consistency', title: '扫描', project_title: '第一本', chapter_index: 1,
        chapter_title: '第一章 · 开篇', state: 'succeeded', updated_at: '', progress: null }],
      total_matching: 150, limit: 25, offset: 0, has_more: true
    }
    overview.mockResolvedValue(result)
    const wrapper = mount(TasksView)
    await flushPromises()
    expect(wrapper.text()).toContain('第 1 章 · 开篇')
    expect(wrapper.findAll('.count-block').find((tab) => tab.text().includes('已结束'))!.text()).toContain('140')
    await wrapper.get('.tasks-pages button:last-child').trigger('click')
    await flushPromises()
    expect(overview.mock.lastCall?.[0]).toMatchObject({ offset: 25 })
    let finish!: (value: typeof result) => void
    overview.mockReturnValueOnce(new Promise((resolve) => { finish = resolve }))
    await wrapper.get('select').setValue('consistency')
    expect(overview.mock.lastCall?.[0]).toMatchObject({ offset: 0, kind: 'consistency' })
    overview.mockResolvedValue({ ...result, items: [], total_matching: 0, has_more: false })
    await wrapper.get('input').setValue('第二本 第1章')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(overview.mock.lastCall?.[0]).toMatchObject({ q: '第二本 第1章', offset: 0 })
    finish(result)
    await flushPromises()
    expect(wrapper.text()).not.toContain('第一本')
    expect(wrapper.text()).toContain('没有符合条件的任务')
    await wrapper.findAll('.count-block').find((tab) => tab.text().includes('需要处理'))!.trigger('click')
    expect(overview.mock.lastCall?.[0]).toMatchObject({ state: 'failed', offset: 0 })
    await wrapper.get('.tasks-search button').trigger('click')
    expect(overview.mock.lastCall?.[0]).toMatchObject({ state: 'all', kind: '', q: '' })
    wrapper.unmount()
  })

  it('lists only pending drafts for review and never retries a generation to open them', async () => {
    const result = {
      counts: { total: 151, running: 0, queued: 0, failed: 10, succeeded: 120, cancelled: 20, review: 1 },
      items: [], total_matching: 151, limit: 25, offset: 0, has_more: true
    }
    overview.mockResolvedValueOnce(result).mockResolvedValueOnce({
      ...result, total_matching: 1, has_more: false,
      items: [{ id: 'generation:pending', kind: 'generation', title: '正文生成', project_title: '春日记',
        chapter_index: 2, state: 'review', updated_at: '', progress: 100,
        open_path: '/projects/p1/write?chapter=c2&draft=pending' }]
    })
    const wrapper = mount(TasksView)
    await flushPromises()
    const tab = wrapper.findAll('.count-block').find((item) => item.text().includes('待采纳'))!
    expect(tab.get('strong').text()).toBe('1')
    await tab.trigger('click')
    await flushPromises()
    expect(overview.mock.lastCall?.[0]).toMatchObject({ state: 'review', offset: 0 })
    expect(tab.attributes('aria-pressed')).toBe('true')
    expect(wrapper.get('.task-actions button').text()).toBe('审阅候选')
    expect(trigger).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('shows an empty state when no activity is persisted', async () => {
    overview.mockResolvedValue({
      generated_at: '2026-09-08T00:00:00Z',
      counts: { total: 0, queued: 0, running: 0, succeeded: 0, failed: 0, cancelled: 0 },
      items: [], limit: 100, has_more: false
    })
    const wrapper = mount(TasksView)
    await flushPromises()
    expect(wrapper.text()).toContain('还没有任务记录')
    wrapper.unmount()
  })
})
