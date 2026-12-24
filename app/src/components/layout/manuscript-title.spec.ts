import { expect, it } from 'vitest'
import { shortTitle } from './manuscript-title'

it('omits duplicate numbered prefixes only when a number is shown separately', () => {
  expect(shortTitle('第 85 章 · 夜航', '章')).toBe('夜航')
  expect(shortTitle('第四卷：失约', '卷')).toBe('失约')
  expect(shortTitle('第０９章　收网', '章')).toBe('收网')
  expect(shortTitle('第七章', '章')).toBe('')
  expect(shortTitle('第一章鱼市场', '章')).toBe('第一章鱼市场')
  expect(shortTitle('第一卷：纸上荒原', '章')).toBe('第一卷：纸上荒原')
})
