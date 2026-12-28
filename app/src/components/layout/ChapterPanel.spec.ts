import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ChapterPanel from './ChapterPanel.vue'
import { useProjectStore } from '@/stores/project'
import type { Chapter } from '@/types'

function makeChapter(index: number, volumeId: string): Chapter {
  return {
    id: `chapter-${index}`,
    volumeId,
    index,
    title: `第 ${index} 章的标题`,
    words: index * 10,
    status: index === 150 ? 'drafting' : 'outlined',
    outline: [],
    outlineNote: '',
    content: ''
  }
}

function setupProject(chapterCount = 300, activeIndex = 150) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useProjectStore()
  store.project = {
    id: 'project-1',
    title: '长篇测试作品',
    dailyGoal: 2000,
    dailyWords: 0,
    styleProfile: null,
    volumes: [
      { id: 'volume-1', index: 1, title: '入局' },
      { id: 'volume-2', index: 2, title: '山河' },
      { id: 'volume-3', index: 3, title: '归途' }
    ]
  }
  store.chapters = Array.from({ length: chapterCount }, (_, offset) => {
    const index = offset + 1
    const volume = Math.min(3, Math.ceil(index / Math.max(1, chapterCount / 3)))
    return makeChapter(index, `volume-${volume}`)
  })
  store.activeId = `chapter-${activeIndex}`
  return { pinia, store }
}

function mountPanel(chapterCount = 300, activeIndex = 150) {
  const { pinia, store } = setupProject(chapterCount, activeIndex)
  const wrapper = mount(ChapterPanel, { attachTo: document.body, global: { plugins: [pinia] } })
  return { wrapper, store }
}

describe('ChapterPanel', () => {
  beforeEach(() => { document.body.innerHTML = '' })

  it('keeps a 300 chapter project virtualized and reveals the active chapter', async () => {
    const { wrapper } = mountPanel()
    await flushPromises()

    expect(wrapper.findAll('[data-chapter-id]').length).toBeLessThan(40)
    expect(wrapper.get('[data-chapter-id="chapter-150"]').attributes('aria-selected')).toBe('true')
    expect(wrapper.get('.chapter-viewport').element.scrollTop).toBeGreaterThan(0)
    wrapper.unmount()
  })

  it('resynchronizes its virtual viewport when KeepAlive reattaches the same chapter', async () => {
    const { pinia, store } = setupProject(300, 289)
    const wrapper = mount({
      components: { ChapterPanel },
      data: () => ({ show: true }),
      template: '<KeepAlive><ChapterPanel v-if="show" /></KeepAlive>'
    }, { attachTo: document.body, global: { plugins: [pinia] } })
    await flushPromises()
    const viewport = wrapper.get('.chapter-viewport').element
    const originalTop = viewport.scrollTop
    expect(originalTop).toBeGreaterThan(0)
    await wrapper.setData({ show: false })
    viewport.scrollTop = 0 // 浏览器重新挂载时复位，不触发 scroll 事件。
    Object.defineProperty(viewport, 'clientHeight', { configurable: true, value: 320 })
    await wrapper.setData({ show: true })
    await flushPromises()
    expect(wrapper.get('.chapter-viewport').element).toBe(viewport)
    expect(viewport.scrollTop).toBeGreaterThan(originalTop)
    expect(wrapper.get('[data-chapter-id][tabindex="0"]').attributes('data-chapter-id')).toBe(store.activeId)
    expect(wrapper.get('.chapter-sticky-group').text()).toContain('归途')
    wrapper.unmount()
  })

  it('keeps a visible chapter in the tab order after scrolling away from the active chapter', async () => {
    const { wrapper } = mountPanel()
    await flushPromises()
    const viewport = wrapper.get('.chapter-viewport')

    viewport.element.scrollTop = 0
    await viewport.trigger('scroll')
    await flushPromises()

    const rendered = wrapper.findAll('[data-chapter-id]')
    expect(rendered.some((row) => row.attributes('tabindex') === '0')).toBe(true)
    expect(wrapper.find('[data-chapter-id="chapter-150"]').exists()).toBe(false)
    expect(rendered[0]?.attributes('aria-setsize')).toBe('300')
    wrapper.unmount()
  })

  it('moves focus with navigation keys and opens a chapter only on activation', async () => {
    const { wrapper, store } = mountPanel(12, 3)
    await flushPromises()
    const current = wrapper.get('[data-chapter-id="chapter-3"]')

    await current.trigger('keydown', { key: 'ArrowDown' })
    await flushPromises()
    expect(document.activeElement?.getAttribute('data-chapter-id')).toBe('chapter-4')
    expect(store.activeId).toBe('chapter-3')

    await wrapper.get('[data-chapter-id="chapter-4"]').trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(store.activeId).toBe('chapter-4')

    await wrapper.get('[data-chapter-id="chapter-4"]').trigger('keydown', { key: 'End' })
    await flushPromises()
    expect(document.activeElement?.getAttribute('data-chapter-id')).toBe('chapter-12')
    wrapper.unmount()
  })

  it('resets the virtual viewport and keyboard target after filtering', async () => {
    const { wrapper } = mountPanel(300, 250)
    await flushPromises()
    const viewport = wrapper.get('.chapter-viewport')
    expect(viewport.element.scrollTop).toBeGreaterThan(0)

    await wrapper.get('input[aria-label="筛选章节"]').setValue('第 17 章')
    await flushPromises()

    expect(viewport.element.scrollTop).toBe(0)
    expect(wrapper.findAll('[data-chapter-id]')).toHaveLength(1)
    expect(wrapper.get('[data-chapter-id="chapter-17"]').text()).toContain('第 17 章的标题')
    wrapper.unmount()
  })

  it('exposes the new chapter action from the writing sidebar', async () => {
    const { wrapper } = mountPanel(12, 3)
    await flushPromises()
    await wrapper.get('button[aria-label="新建章节"]').trigger('click')
    expect(wrapper.emitted('create-chapter')).toHaveLength(1)
    wrapper.unmount()
  })

  it('selects a chapter without issuing a second body request or mislabeling a finished manuscript', async () => {
    const { wrapper, store } = mountPanel(150, 149)
    const fetchBody = vi.spyOn(store, 'openChapter')
    store.project!.status = 'finished'
    store.chapters[149].content = undefined
    await flushPromises()
    const last = wrapper.get('[data-chapter-id="chapter-150"]')
    await last.trigger('click')
    expect(store.activeId).toBe('chapter-150')
    expect(wrapper.emitted('pick')).toHaveLength(1)
    expect(fetchBody).not.toHaveBeenCalled()
    expect(last.get('.chapter-words').text()).toBe('1.5k')
    expect(last.attributes('aria-label')).not.toContain('在写')
    wrapper.unmount()
  })

  it('keeps full volume and chapter names and precise word counts available to assistive technology', async () => {
    const { wrapper, store } = mountPanel(12, 1)
    const title = '渡口最后一班船离岸之前，家属签下第三份死亡证明'
    const volume = '海雾里没有人承认见过那艘船'
    store.project!.volumes[0].title = volume
    Object.assign(store.chapters[0], { title, status: 'done', words: 3561 })
    await flushPromises()
    const current = wrapper.get('[data-chapter-id="chapter-1"]')
    expect(current.attributes('aria-label')).toContain(title)
    expect(current.attributes('title')).toContain(`${(3561).toLocaleString()} 字符（含标点）`)
    expect(current.get('.chapter-words').text()).toBe('3.6k')
    expect(wrapper.get('.chapter-sticky-group').attributes('title')).toContain(volume)
    wrapper.unmount()
  })

  it('filters by padded chapter number, Chinese chapter label or volume without stealing input method keys', async () => {
    const { wrapper, store } = mountPanel(300, 150)
    store.chapters[16].title = '潮汐'
    await flushPromises()
    const input = wrapper.get('input[aria-label="筛选章节"]')
    for (const query of ['017', '第 17 章', '17章']) {
      await input.setValue(query)
      expect(wrapper.findAll('[data-chapter-id]')).toHaveLength(1)
      expect(wrapper.get('[data-chapter-id="chapter-17"]').text()).toContain('潮汐')
    }
    await input.setValue('归途')
    expect(wrapper.get('.chapter-count').text()).toBe('100 / 300')
    await input.trigger('keydown', { key: 'Escape', isComposing: true })
    expect((input.element as HTMLInputElement).value).toBe('归途')
    await input.trigger('keydown', { key: 'ArrowDown' })
    await flushPromises()
    expect(document.activeElement?.getAttribute('data-chapter-id')).toBe('chapter-201')
    expect(store.activeId).toBe('chapter-150')
    wrapper.unmount()
  })

  it('locates the current chapter after an empty search without reopening the manuscript', async () => {
    const { wrapper, store } = mountPanel(300, 250)
    await flushPromises()
    const input = wrapper.get('input[aria-label="筛选章节"]')
    await input.setValue('无此章名')
    expect(wrapper.find('.chapter-empty').exists()).toBe(true)
    await wrapper.get('button[aria-label="定位当前章节"]').trigger('click')
    await flushPromises()
    expect((input.element as HTMLInputElement).value).toBe('')
    expect(wrapper.get('.chapter-viewport').element.scrollTop).toBeGreaterThan(0)
    expect(document.activeElement?.getAttribute('data-chapter-id')).toBe(store.activeId)
    expect(wrapper.emitted('pick')).toBeUndefined()
    wrapper.unmount()
  })

  it('switches the pinned volume and keeps the tab stop below it, outside the overscan region', async () => {
    const { wrapper } = mountPanel(300, 1)
    await flushPromises()
    const viewport = wrapper.get('.chapter-viewport')
    const rowHeight = parseFloat((wrapper.element as HTMLElement).style.getPropertyValue('--chapter-height'))
    viewport.element.scrollTop = 101 * rowHeight
    await viewport.trigger('scroll')
    expect(wrapper.get('.chapter-sticky-group').text()).toContain('山河')
    expect(wrapper.get('[data-chapter-id][tabindex="0"]').attributes('data-chapter-id')).toBe('chapter-101')
    wrapper.unmount()
  })

  it('reveals an externally selected chapter even when it is outside the current search', async () => {
    const { wrapper, store } = mountPanel(300, 1)
    await flushPromises()
    const input = wrapper.get('input[aria-label="筛选章节"]')
    await input.setValue('入局')
    store.activeId = 'chapter-289'
    await flushPromises()
    expect((input.element as HTMLInputElement).value).toBe('')
    expect(wrapper.get('[aria-selected="true"]').attributes('data-chapter-id')).toBe('chapter-289')
    wrapper.unmount()
  })
})
