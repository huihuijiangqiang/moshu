// Mirrors server/services/prose_length.py. Words in different paragraphs
// never merge, even when formatting splits one Latin word over several nodes.
const word = /[\u3007\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u{20000}-\u{2ee5f}\u{2f800}-\u{2fa1f}\u{30000}-\u{3347f}]|[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*/gu

export function countProseWords(text: string) {
  word.lastIndex = 0
  let total = 0
  while (word.test(text)) total++
  return total
}
