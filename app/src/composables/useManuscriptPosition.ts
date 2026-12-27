import { nextTick, onBeforeUnmount, watch, type Ref } from 'vue'
import type { Editor } from '@tiptap/core'
import type { Chapter } from '@/types'

type Id = string | null | undefined
export interface ManuscriptPosition {
  chapterId: string
  chapterIndex: number
  updatedAt: number
  revision?: number
  cursor?: number
  page?: number
  scrollTop?: number
}

const positionKey = (userId: string, projectId: string) =>
  'moshu.position.v1.' + JSON.stringify([userId, projectId])
const recentKey = (userId: string) => 'moshu.recent.v1.' + userId
const validNumber = (n: unknown): n is number => Number.isSafeInteger(n) && Number(n) >= 0

export function readManuscriptPosition(userId: Id, projectId: Id): ManuscriptPosition | null {
  if (!userId || !projectId) return null
  const key = positionKey(userId, projectId)
  // 同一本书可在不同标签页对照阅读。刷新优先恢复本页，新标签页再读取浏览器书签。
  return readPosition(() => sessionStorage.getItem(key)) ?? readPosition(() => localStorage.getItem(key))
}

function readPosition(source: () => string | null): ManuscriptPosition | null {
  try {
    const data = JSON.parse(source() ?? 'null')
    if (!data || typeof data.chapterId !== 'string' || !data.chapterId ||
      !validNumber(data.chapterIndex) || !validNumber(data.updatedAt)) return null
    const position: ManuscriptPosition = {
      chapterId: data.chapterId, chapterIndex: data.chapterIndex, updatedAt: data.updatedAt
    }
    for (const key of ['revision', 'cursor', 'page', 'scrollTop'] as const) {
      if (validNumber(data[key])) position[key] = data[key]
    }
    return position
  } catch {
    return null
  }
}

export function readRecentProjectId(userId: Id): string | null {
  if (!userId) return null
  try {
    const id = localStorage.getItem(recentKey(userId))
    return readManuscriptPosition(userId, id) ? id : null
  } catch {
    return null
  }
}

interface PositionOptions {
  userId: Id
  projectId: Readonly<Ref<Id>>
  chapter: () => Chapter | null
  editor: Readonly<Ref<Editor | undefined>>
  clean: () => boolean
  bodyVisible: () => boolean
  largeChapter: Ref<boolean>
  readerPage: Ref<number>
  setPage: (page: number) => void
}

/** Position is local to this account and browser. Never persist manuscript text or the selection range. */
export function useManuscriptPosition(options: PositionOptions) {
  const { userId } = options
  let visiting: Id
  let resume: ManuscriptPosition | null = null
  let bound: { projectId: string; chapterId: string; editor: Editor; pane: HTMLElement | null } | null = null
  let pending: ManuscriptPosition | null = null
  let timer: ReturnType<typeof setTimeout> | undefined

  function flush() {
    clearTimeout(timer)
    timer = undefined
    if (!userId || !bound || !pending) return
    const key = positionKey(userId, bound.projectId)
    const snapshot = JSON.stringify(pending)
    try { sessionStorage.setItem(key, snapshot) } catch { /* 仍尝试写入持久书签。 */ }
    try {
      localStorage.setItem(key, snapshot)
      if (localStorage.getItem(recentKey(userId)) !== bound.projectId) {
        localStorage.setItem(recentKey(userId), bound.projectId)
      }
    } catch {
      // Private browsing or quota limits must not interfere with editing and autosave.
    }
    pending = null
  }

  function capture() {
    const chapter = options.chapter()
    if (!bound || !chapter || bound.projectId !== options.projectId.value ||
      bound.chapterId !== chapter.id || !options.bodyVisible() || bound.editor.isDestroyed) return
    pending = { chapterId: chapter.id, chapterIndex: chapter.index, updatedAt: Date.now() }
    if (options.clean() && validNumber(chapter.rev)) {
      pending.revision = chapter.rev
      pending.scrollTop = Math.max(0, Math.round(bound.pane?.scrollTop ?? 0))
      if (options.largeChapter.value) pending.page = options.readerPage.value
      else pending.cursor = bound.editor.state.selection.head
    }
    if (!timer) timer = setTimeout(flush, 350)
  }

  function detach() {
    flush()
    bound?.editor.off('selectionUpdate', capture)
    bound?.pane?.removeEventListener('scroll', capture)
    bound = null
  }

  function leave() {
    detach()
    visiting = null
    resume = null
  }

  function forgetEmptyBook() {
    const id = options.projectId.value
    if (!userId || !id) return
    try { sessionStorage.removeItem(positionKey(userId, id)) } catch { /* 存储限制不影响编辑。 */ }
    try {
      localStorage.removeItem(positionKey(userId, id))
      if (localStorage.getItem(recentKey(userId)) === id) localStorage.removeItem(recentKey(userId))
    } catch {
      // The server chapter list is authoritative even when storage cannot be cleared.
    }
  }

  // Only the first visit may select a chapter. Subsequent clicks, even while
  // chapter content is still in flight, must take precedence over the bookmark.
  function enter(chapters: Chapter[], explicit: boolean) {
    const id = options.projectId.value
    if (!userId || !id) return
    if (explicit) resume = null
    if (id === visiting) return
    leave()
    visiting = id
    if (explicit) return
    const saved = readManuscriptPosition(userId, id)
    if (saved && chapters.some(chapter => chapter.id === saved.chapterId)) {
      resume = saved
      return saved.chapterId
    }
  }

  async function attach(keepViewport = false) {
    const projectId = options.projectId.value
    const chapter = options.chapter()
    const editor = options.editor.value
    if (!userId || !projectId || !chapter || !editor || editor.isDestroyed) return
    detach()
    const pane = editor.view.dom.closest<HTMLElement>('.wk-pane-paper')
    const current = { projectId, chapterId: chapter.id, editor, pane }
    bound = current
    const saved = resume
    resume = null
    const matching = saved && saved.chapterId === chapter.id && saved.revision !== undefined &&
      saved.revision === chapter.rev && options.clean() && options.bodyVisible()
    if (!keepViewport && matching && options.largeChapter.value && saved.page) {
      options.setPage(saved.page)
      await nextTick()
      if (bound !== current) return
    } else if (!keepViewport && matching && !options.largeChapter.value && saved.cursor !== undefined) {
      const doc = editor.state.doc
      if (saved.cursor <= doc.content.size && doc.resolve(saved.cursor).parent.isTextblock) {
        editor.commands.setTextSelection(saved.cursor)
      }
    }
    // KeepAlive preserves the editor's document and selection, but browsers may
    // reset scrollTop while its container is detached from the document.
    if (pane && options.bodyVisible() && (matching || !keepViewport)) {
      pane.scrollTop = matching ? saved.scrollTop ?? 0 : 0
    }
    pane?.addEventListener('scroll', capture, { passive: true })
    editor.on('selectionUpdate', capture)
    capture()
    flush()
  }

  watch([options.readerPage, options.clean, options.bodyVisible, () => options.chapter()?.rev, () => options.chapter()?.index], capture)
  window.addEventListener('pagehide', flush)
  onBeforeUnmount(() => {
    leave()
    window.removeEventListener('pagehide', flush)
  })
  return { enter, attach, detach, leave, forgetEmptyBook }
}
