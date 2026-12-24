import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { contentApi } from '@/api/content'
import { compareShelfUpdates, SHELF_BOOKS } from '@/api/mock/shelf'
import * as session from '@/api/session'
import { shelfApi } from '@/api/shelf'
import ShelfView from './ShelfView.vue'

enableAutoUnmount(afterEach)

function bookmark(userId: string, projectId: string, chapterIndex: number) {
  localStorage.setItem('moshu.recent.v1.' + userId, projectId)
  localStorage.setItem('moshu.position.v1.' + JSON.stringify([userId, projectId]), JSON.stringify({
    chapterId: projectId + '-ch' + chapterIndex, chapterIndex, updatedAt: Date.now()
  }))
}

async function openShelf(userId = 'writer') {
  vi.mocked(session.getSessionUser).mockReturnValue({ id: userId, name: '作者', email: null, plan: 'studio' })
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/workspace', component: ShelfView },
      { path: '/projects/new', component: { template: '<div />' } },
      { path: '/projects/:projectId/:section', component: { template: '<div />' } }
    ]
  })
  await router.push('/workspace')
  const wrapper = mount(ShelfView, { global: { plugins: [createPinia(), router] } })
  await flushPromises()
  const titles = () => wrapper.findAll('article .book-name strong').map(el => el.text())
  const filter = (label: string) => wrapper.findAll('nav[aria-label="作品状态"] button')
    .find(button => button.text().startsWith(label))!
  return { wrapper, router, titles, filter }
}

describe('ShelfView', () => {
  beforeEach(() => {
    const memory = new Map<string, string>()
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => memory.get(key) ?? null,
      setItem: (key: string, value: string) => memory.set(key, value)
    })
    vi.spyOn(session, 'getSessionUser')
    vi.spyOn(shelfApi, 'listBooks').mockResolvedValue(structuredClone(SHELF_BOOKS).sort(compareShelfUpdates))
    vi.spyOn(contentApi, 'getWritingProgress').mockResolvedValue([])
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('keeps the search field usable after zero matches and can clear both filters', async () => {
    const { wrapper, filter, titles } = await openShelf()
    const search = () => wrapper.get<HTMLInputElement>('input[aria-label="搜索作品"]')
    await search().setValue('没有这本书')
    expect(wrapper.get('[role="status"]').text()).toContain('没有符合条件的作品')
    expect(search().element.value).toBe('没有这本书')
    await search().setValue('  纸船灯影  ')
    expect(titles()).toEqual(['长夜渡舟'])
    await filter('已完稿').trigger('click')
    await wrapper.get('[role="status"] button').trigger('click')
    expect(search().element.value).toBe('')
    expect(filter('全部作品').attributes('aria-pressed')).toBe('true')
    expect(titles()).toHaveLength(SHELF_BOOKS.length)
    expect(contentApi.getWritingProgress).toHaveBeenCalledExactlyOnceWith('p1', 7)
  })

  it('loads only the current account’s recent chapter and the corresponding writing totals', async () => {
    bookmark('writer', 'p3', 7)
    bookmark('second', 'p1', 85)
    const { wrapper, router } = await openShelf()
    const resume = wrapper.get('[aria-label="最近作品"]')
    expect(resume.get('h2').text()).toBe('长夜渡舟')
    expect(resume.text()).toContain('上次读到第 7 章')
    expect(resume.get('.trend-total').text()).toContain('932')
    expect(contentApi.getWritingProgress).toHaveBeenCalledExactlyOnceWith('p3', 7)
    await resume.get('.resume-actions [data-primary]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/projects/p3/write')
    const other = await openShelf('second')
    expect(other.wrapper.get('.resume h2').text()).toBe('剑起山河')
    expect(other.wrapper.get('.resume-last').text()).toContain('第 85 章')
    expect(contentApi.getWritingProgress).toHaveBeenLastCalledWith('p1', 7)
  })

  it('falls back to an available work if the recent project is no longer accessible', async () => {
    bookmark('writer', 'removed', 21)
    const { wrapper } = await openShelf()
    expect(wrapper.get('.resume h2').text()).toBe('剑起山河')
    expect(wrapper.get('.resume-last').text()).not.toContain('第 21 章')
    expect(contentApi.getWritingProgress).toHaveBeenCalledExactlyOnceWith('p1', 7)
  })

  it('prioritizes active manuscripts but keeps a recently read finished book free of writing goals', async () => {
    const finished = SHELF_BOOKS.find(book => book.status === 'finished')!
    vi.mocked(shelfApi.listBooks).mockResolvedValueOnce([finished, ...SHELF_BOOKS.filter(book => book.id !== finished.id)])
    expect((await openShelf()).wrapper.find('.trend').exists()).toBe(true)
    bookmark('writer', finished.id, 3)
    const { wrapper } = await openShelf()
    expect(wrapper.get('.resume h2').text()).toBe(finished.title)
    expect(wrapper.get('.book-info').text()).toContain('导出作品')
    expect(wrapper.find('.trend').exists()).toBe(false)
    expect(contentApi.getWritingProgress).toHaveBeenCalledTimes(1)
  })

  it('opens finished manuscripts for reading, planning works in outline and issues on their own book', async () => {
    const { wrapper, router } = await openShelf()
    await wrapper.get('article [aria-label="打开《城南旧事簿》"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/projects/p2/write')
    await wrapper.get('article [aria-label="打开《春风不度》"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/projects/p4/outline')
    await wrapper.get('article [aria-label="《长夜渡舟》1 条待处理"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/projects/p3/guard')
  })

  it('filters and sorts the shelf, preserving the view preference across visits', async () => {
    const { wrapper, filter, titles } = await openShelf()
    expect(wrapper.get('.books').attributes('data-view')).toBe('grid')
    await filter('正在写').trigger('click')
    expect(titles()).toEqual(['剑起山河', '长夜渡舟', '失重花园'])
    await wrapper.get('[aria-label="作品排序"]').setValue('issues')
    expect(titles()).toEqual(['剑起山河', '失重花园', '长夜渡舟'])
    await wrapper.get('[title="列表视图"]').trigger('click')
    expect(wrapper.get('.books').attributes('data-view')).toBe('list')
    await filter('全部作品').trigger('click')
    expect(wrapper.get('.resume h2').text()).toBe('剑起山河')
    expect(contentApi.getWritingProgress).toHaveBeenCalledTimes(1)
    const reopened = await openShelf()
    expect(reopened.wrapper.get('.books').attributes('data-view')).toBe('list')
    await reopened.wrapper.get('[title="网格视图"]').trigger('click')
    expect(reopened.wrapper.get('.books').attributes('data-view')).toBe('grid')
  })

  it('offers retry when loading fails and shows the shelf once the retry succeeds', async () => {
    vi.mocked(shelfApi.listBooks).mockRejectedValueOnce(new Error('offline'))
    const { wrapper, titles } = await openShelf()
    expect(wrapper.get('[role="alert"]').text()).toContain('作品库暂时无法加载')
    expect(contentApi.getWritingProgress).not.toHaveBeenCalled()
    await wrapper.get('[role="alert"] button').trigger('click')
    await flushPromises()
    expect(shelfApi.listBooks).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(titles()).toHaveLength(SHELF_BOOKS.length)
  })

  it('distinguishes an empty library from a failed search and opens the creation wizard', async () => {
    vi.mocked(shelfApi.listBooks).mockResolvedValueOnce([])
    const { wrapper, router } = await openShelf()
    expect(wrapper.text()).toContain('写下第一本书')
    expect(contentApi.getWritingProgress).not.toHaveBeenCalled()
    await wrapper.get('.empty button').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/projects/new')
  })

  it('keeps the manuscript available on a phone if daily progress fails to load', async () => {
    vi.stubGlobal('innerWidth', 390)
    bookmark('writer', 'p3', 7)
    vi.mocked(contentApi.getWritingProgress).mockRejectedValueOnce(new Error('offline'))
    const { wrapper } = await openShelf()
    expect(wrapper.get('.trend').text()).toContain('日更记录暂时无法加载')
    expect(wrapper.get('.resume-actions [data-primary]').text()).toContain('继续阅读')
    expect(wrapper.findAll('article')).toHaveLength(SHELF_BOOKS.length)
  })
})
