import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import { SHELF_BOOKS } from '@/api/mock/shelf'
import BookCover from './BookCover.vue'
import mountain from './covers/mountain.svg'
import river from './covers/river.svg'
import city from './covers/city.svg'
import spring from './covers/spring.svg'
import space from './covers/space.svg'

describe('BookCover', () => {
  it.each([
    ['剑起山河', mountain],
    ['长夜渡舟', river],
    ['城南旧事簿', city],
    ['春风不度', spring],
    ['失重花园', space]
  ])('matches the subject of %s before the broader genre', (title, artwork) => {
    const book = { ...SHELF_BOOKS[0], title, genre: '悬疑' }
    const cover = mount(BookCover, { props: { book } })
    expect(cover.get('img').attributes('src')).toBe(artwork)
    expect(cover.text()).toBe(title)
  })

  it('keeps the same art when list order changes and a book moves into compact view', async () => {
    const book = { ...SHELF_BOOKS[0], title: '迢迢', genre: '', id: 'book-36' }
    const cover = mount(BookCover, { props: { book } })
    const art = cover.get('img').attributes('src')
    await cover.setProps({ book: { ...book, coverTone: 'space' }, compact: true })
    expect(cover.get('img').attributes('src')).toBe(art)
    expect(cover.text()).toBe('')
    expect(cover.attributes('aria-hidden')).toBe('true')
    expect(cover.find('button,a').exists()).toBe(false)
  })

  it('uses the genre when the title is empty and keeps long titles intact for visual clamping', async () => {
    const book = { ...SHELF_BOOKS[0], title: ' ', genre: '科幻' }
    const cover = mount(BookCover, { props: { book } })
    expect(cover.text()).toBe('未命名作品')
    expect(cover.get('img').attributes('src')).toBe(space)
    const title = '春天里的一场美梦与九十九个誓言'
    await cover.setProps({ book: { ...book, title } })
    expect(cover.text()).toBe(title)
    expect(cover.get('img').attributes('src')).toBe(spring)
  })
})
