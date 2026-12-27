import { describe, expect, it } from 'vitest'
import { compareDrafts, draftText } from './draft-comparison'

describe('正文恢复对照', () => {
  it('即使长章开头相同也能定位章尾的第一处差异', () => {
    const same = '河面结了冰。'.repeat(2000)
    const preview = compareDrafts('<p>' + same + '他没有回头。</p>', '<p>' + same + '她回头了。</p>')
    expect(preview.cloudExcerpt).toContain('他没有回头。')
    expect(preview.localExcerpt).toContain('她回头了。')
    expect(preview.hint).toContain((same.length + 1).toLocaleString())
    expect(preview.cloudExcerpt.length).toBeLessThan(150)
  })
  it('按可读字符定位，保留空段、换行和转义内容', () => {
    expect(compareDrafts('🌌甲', '🌌乙').hint).toContain('第 2 个字符')
    expect(draftText('<p>甲<br>乙</p><p></p><p>丙 &amp; 丁</p><script>不属于正文</script>')).toBe('甲\n乙\n\n丙 & 丁')
    expect(compareDrafts('<p>甲</p>', '<p><strong>甲</strong></p>').hint).toContain('文字相同')
    expect(compareDrafts('', '<p>新稿</p>').cloudExcerpt).toBe('空白正文')
  })
})
