import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import * as http from '@/api/http'
import GuardCoverage from './GuardCoverage.vue'

const props = { projectId: 'book', chapterId: null as string | null }
const whole = { facts: 1234, chapters: 4, linked: 32, ordered: 0, ordered_chapters: 0 }

describe('守卫证据范围', () => {
  beforeEach(() => vi.restoreAllMocks())

  it('没有可靠时序时解释限制，不将零告警等同于没有矛盾', async () => {
    const read = vi.spyOn(http, 'request').mockResolvedValue(whole)
    const view = mount(GuardCoverage, { props })
    await flushPromises()
    expect(read).toHaveBeenCalledWith('/consistency/projects/book/evidence-coverage', expect.anything())
    expect(view.text()).toContain('4 章 · 1,234 条事实')
    expect(view.text()).toContain('32 条关联了设定')
    expect(view.text()).toContain('仍需人工核对')
    view.unmount()
  })

  it('旧作品的慢响应不能覆盖新章节，重算后更新统计', async () => {
    let resolveFirst!: (value: unknown) => void
    const read = vi.spyOn(http, 'request')
      .mockImplementationOnce(() => new Promise(resolve => { resolveFirst = resolve }))
      .mockResolvedValueOnce({ ...whole, facts: 5, linked: 3, ordered: 1, ordered_chapters: 1 })
      .mockResolvedValueOnce({ ...whole, facts: 0, chapters: 0, linked: 0 })
    const view = mount(GuardCoverage, { props })
    await view.setProps({ projectId: 'next', chapterId: 'chapter/1' })
    await flushPromises()
    expect(read.mock.calls[0][1]?.signal?.aborted).toBe(true)
    expect(read.mock.calls[1][0]).toBe('/consistency/projects/next/evidence-coverage?chapter_id=chapter%2F1')
    resolveFirst(whole)
    await flushPromises()
    expect(view.text()).toContain('本章 · 5 条事实')
    expect(view.text()).not.toContain('1,234')
    await view.setProps({ updatedAt: '2026-03-01' })
    await flushPromises()
    expect(view.text()).toContain('还没有可供比对的事实')
    view.unmount()
  })

  it('检查过程中保留已有证据，等检查结束再刷新一次', async () => {
    const read = vi.spyOn(http, 'request').mockResolvedValueOnce(whole).mockResolvedValue({ ...whole, facts: 1399 })
    const view = mount(GuardCoverage, { props: { ...props, checking: true, updatedAt: 'start' } })
    await flushPromises()
    expect(view.text()).toContain('检查结束后更新统计')
    await view.setProps({ updatedAt: 'scanning' })
    await view.setProps({ updatedAt: 'summarizing' })
    expect(read).toHaveBeenCalledTimes(1)
    expect(view.text()).toContain('1,234 条事实')
    await view.setProps({ checking: false, updatedAt: 'done' })
    await flushPromises()
    expect(view.text()).toContain('1,399 条事实')
    expect(read).toHaveBeenCalledTimes(2)
    view.unmount()
  })

  it('统计失败可单独重试，只有一章有时间证据时不宣称跨章可比', async () => {
    vi.spyOn(http, 'request').mockRejectedValueOnce(new Error('internal'))
      .mockResolvedValueOnce({ ...whole, ordered: 2, ordered_chapters: 1 })
    const view = mount(GuardCoverage, { props })
    await flushPromises()
    expect(view.text()).toContain('暂时无法读取')
    await view.get('button').trigger('click')
    await flushPromises()
    expect(view.text()).toContain('无法据此核对跨章先后')
    view.unmount()
  })
})
