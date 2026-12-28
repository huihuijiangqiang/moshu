import { expect, it } from 'vitest'
import { editorEvidenceBlock, readerRows } from './manuscript-lines'

it('keeps saved evidence positions stable through empty blocks, headings, marks and hard breaks', () => {
  const root = document.createElement('div')
  root.innerHTML = '<p></p><h2>灯塔</h2><p>&nbsp;</p><p data-paragraph-id="a">雾<b>起</b><br>船靠岸</p>'
    + '<blockquote><p>木箱</p><p>密信</p></blockquote><p>完</p>'
  const rows = readerRows(root)
  expect(rows.map(row => row.text)).toEqual(['灯塔', '雾起', '船靠岸', '木箱', '密信', '完'])
  expect(rows.map(row => row.paragraph)).toEqual([1, 2, 3, 4, 5, 6])
  expect(editorEvidenceBlock(root, 3)?.getAttribute('data-paragraph-id')).toBe('a')
  expect(editorEvidenceBlock(root, 5)?.tagName).toBe('BLOCKQUOTE')
  expect(editorEvidenceBlock(root, 6)?.textContent).toBe('完')
  expect(editorEvidenceBlock(root, 7)).toBeNull()
  expect(editorEvidenceBlock(root, 0)).toBeNull()
  expect(root.querySelector('p b')?.textContent).toBe('起')
})

it('splits long reader rows without splitting a character or renumbering later evidence', () => {
  const root = document.createElement('div')
  const line = '甲'.repeat(7999) + '𠮷乙'
  root.innerHTML = '<p data-paragraph-id="first">' + line + '</p><p>结束</p>'
  const rows = readerRows(root)
  expect(rows.map(row => row.paragraph)).toEqual([1, 1, 2])
  expect(rows[1]).toEqual({ paragraph: 1, text: '𠮷乙', id: '' })
  expect(rows[0].text + rows[1].text).toBe(line)
})
