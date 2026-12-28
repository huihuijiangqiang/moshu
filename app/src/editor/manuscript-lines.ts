// The evidence API numbers nonempty lines, including hard breaks. Blank editor
// blocks occupy screen space but do not count towards a source paragraph.
export function manuscriptLines(block: Element): string[] {
  if (!block.querySelector('br,p,div,h1,h2,h3,h4,h5,h6,li,blockquote,section,article,tr,table,pre')) {
    return (block.textContent ?? '').split(/\r?\n/).map(line => line.trim()).filter(Boolean)
  }
  const copy = block.cloneNode(true) as Element
  for (const end of copy.querySelectorAll('br,p,div,h1,h2,h3,h4,h5,h6,li,blockquote,section,article,tr,table,pre')) {
    end.after('\n')
  }
  return (copy.textContent ?? '').split(/\r?\n/).map(line => line.trim()).filter(Boolean)
}

export function editorEvidenceBlock(root: HTMLElement, paragraph: number): HTMLElement | null {
  if (!Number.isSafeInteger(paragraph) || paragraph < 1) return null
  for (const block of Array.from(root.children)) {
    if (block.matches('[data-ai-draft], .ai-draft')) continue
    paragraph -= manuscriptLines(block).length
    if (paragraph <= 0) return block as HTMLElement
  }
  return null
}

export interface ReaderRow { id: string; text: string; paragraph: number }

export function readerRows(body: HTMLElement): ReaderRow[] {
  const rows: ReaderRow[] = []
  let paragraph = 0
  const blocks = body.children.length ? Array.from(body.children) : [body]
  for (const node of blocks) {
    let id = node.getAttribute('data-paragraph-id') ?? ''
    for (const text of manuscriptLines(node)) {
      paragraph++
      for (let offset = 0; offset < text.length;) {
        let end = Math.min(offset + 8000, text.length)
        if (end < text.length && /[\uD800-\uDBFF]/.test(text[end - 1])) end--
        rows.push({ id, text: text.slice(offset, end), paragraph })
        id = ''
        offset = end
      }
    }
  }
  return rows
}
