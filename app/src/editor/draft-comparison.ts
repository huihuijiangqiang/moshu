// 用不挂入页面的模板提取可读正文。保留段落和换行，预览与本地下载都不执行 HTML。
export function draftText(html: string) {
  const template = document.createElement('template')
  template.innerHTML = html
  const root = template.content
  root.querySelectorAll('script,style,template,iframe,object').forEach(node => node.remove())
  root.querySelectorAll('br').forEach(node => node.replaceWith('\n'))
  root.querySelectorAll('p,h1,h2,h3,h4,h5,h6,li,div').forEach(node => node.append('\n'))
  return (root.textContent ?? '').replace(/\n$/, '')
}

function aroundChange(text: string, offset: number) {
  if (!text) return '空白正文'
  let start = Math.max(0, Math.min(text.length - 144, offset - 48))
  let end = Math.min(text.length, start + 144)
  if (start && /[\uDC00-\uDFFF]/.test(text.charAt(start))) start--
  if (end < text.length && /[\uDC00-\uDFFF]/.test(text.charAt(end))) end++
  return (start ? '…' : '') + text.slice(start, end) + (end < text.length ? '…' : '')
}

export function compareDrafts(cloudHtml: string, localHtml: string) {
  const cloud = draftText(cloudHtml)
  const local = draftText(localHtml)
  let offset = 0
  let characters = 0
  for (const character of cloud) {
    if (!local.startsWith(character, offset)) break
    offset += character.length
    characters++
  }
  const hint = cloud === local ? '正文文字相同，请核对排版。'
    : characters ? `首处文字差异在第 ${(characters + 1).toLocaleString()} 个字符。` : ''
  return { cloud, local, hint, cloudExcerpt: aroundChange(cloud, offset), localExcerpt: aroundChange(local, offset) }
}
