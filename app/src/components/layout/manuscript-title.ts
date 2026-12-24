// 仅在界面已单列序号时调用。保留存储的原题以及“第一章鱼市场”这类自然标题。
export function shortTitle(title: string | undefined, unit: '卷' | '章') {
  const raw = title?.trim() ?? ''
  const prefix = /^第\s*[0-9０-９零〇一二两三四五六七八九十百千万]+\s*(卷|章)(?:\s*[·:：、—.．-]\s*|\s+|$)/u.exec(raw)
  return prefix?.[1] === unit ? raw.slice(prefix[0].length) : raw
}
