import { get, update } from 'idb-keyval'

export interface DraftCopy {
  owner: string
  html: string
  at: number
}

type StoredDraft = { copies: DraftCopy[] } | { html: string; at: number } | undefined

function unpack(value: StoredDraft): DraftCopy[] {
  if (!value) return []
  // 升级前每章只有一个本地稿，仍可由作者选择恢复。
  const items = 'copies' in value ? value.copies : [{ ...value, owner: 'legacy' }]
  if (!Array.isArray(items) || !items.every(item =>
    item && typeof item.owner === 'string' && typeof item.html === 'string' && Number.isFinite(item.at)
  )) throw new Error('invalid_local_draft')
  return items
}

export async function readDraftCopies(key: string) {
  return unpack(await get<StoredDraft>(key)).sort((a, b) => b.at - a.at)
}

// 同一章的读、合并和写回必须在同一个 IndexedDB 事务中完成。
// 保存或撤销只处理本编辑器的副本。作者明确选过的旧稿也要比对内容和时间，
// 防止选择之后原标签页又输入了新文字，导致本页清掉另一边的最新稿。
export function changeDraftCopies(key: string, owner: string | null, copy?: DraftCopy, selected: DraftCopy[] = []) {
  return update<StoredDraft>(key, previous => {
    const copies = unpack(previous).filter(item => item.owner !== owner && !selected.some(snapshot =>
      snapshot.owner === item.owner && snapshot.at === item.at && snapshot.html === item.html))
    if (copy) copies.push(copy)
    return copies.length ? { copies } : undefined
  })
}
