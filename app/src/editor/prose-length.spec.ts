import { expect, it } from 'vitest'
import { countProseWords } from './prose-length'

it('matches the chapter target counter and resets between successive calls', () => {
  expect(countProseWords("二〇二六年，𠮷！ A-17 don't  68 🕔")).toBe(9)
  expect(countProseWords('……。，　《》')).toBe(0)
  expect(countProseWords('A-17\nB-20')).toBe(2)
})
