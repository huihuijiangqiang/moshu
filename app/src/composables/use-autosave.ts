import { computed, onBeforeUnmount, ref, watch, type Ref } from 'vue'
import { changeDraftCopies, readDraftCopies, type DraftCopy } from './draft-copies'
import { BodyConflictError, contentApi, type BodyConflict } from '@/api/content'
import { getSessionUser } from '@/api/session'

export type SaveState = 'idle' | 'dirty' | 'saving' | 'saved' | 'offline' | 'error' | 'conflict'

interface PendingDraft {
  chapterId: string
  html: string
}

export interface RecoveryDraft extends DraftCopy { chapterId: string }

// 空白章节首次排版后，编辑器会替唯一的空段落分配编号。撤销输入时只剩编号，
// 它不应产生修订。保留作者显式加入的空行、格式、分隔线和清空已有正文的操作。
const emptyEditor = /^\s*(?:<p(?: data-paragraph-id="[^"]*")?><\/p>)?\s*$/
function sameBody(saved: string | undefined, current: string) {
  return saved === current || (saved !== undefined && emptyEditor.test(saved) && emptyEditor.test(current))
}

/**
 * Three-layer protection: IndexedDB first, throttled server upload second,
 * immutable server revisions last. Every unsaved chapter keeps its own queue slot.
 */
export function useAutosave(chapterId: Ref<string | null>, html: Ref<string>, throttleMs = 3000) {
  const state = ref<SaveState>('idle')
  const savedAt = ref<Date | null>(null)
  const savedRevision = ref<{ chapterId: string; rev: number }>()
  const online = ref(navigator.onLine)
  const recoveryCopies = ref<RecoveryDraft[]>([])
  const recoveryIndex = ref(0)
  const recoveryDraft = computed(() => recoveryCopies.value[recoveryIndex.value] ?? null)
  const conflict = ref<BodyConflict | null>(null)
  const storageWarning = ref(false)
  let timer: number | undefined
  let saving = false
  let inFlightChapter: string | undefined
  let finishedSaving: Promise<void> | undefined
  const accountId = getSessionUser()?.id
  const owner = crypto.getRandomValues(new Uint32Array(4)).join('-')
  const restored = new Map<string, DraftCopy>()
  const storageKey = (id: string) => accountId ? `draft:${accountId}:${id}` : `draft:${id}`
  let disposed = false
  let prepareSequence = 0
  const pendingByChapter = new Map<string, PendingDraft>()
  const cleanByChapter = new Map<string, string>()

  const onOnline = () => {
    online.value = true
    if (conflict.value) state.value = 'conflict'
    else if (pendingByChapter.size) void flush()
    else if (state.value === 'offline') state.value = 'idle'
  }
  const onOffline = () => {
    online.value = false
    if (!conflict.value) state.value = 'offline'
  }
  window.addEventListener('online', onOnline)
  window.addEventListener('offline', onOffline)

  async function persistDraft(id: string, content?: string) {
    const source = restored.get(id)
    try {
      const copy = content === undefined ? undefined : { owner, html: content, at: Date.now() }
      await changeDraftCopies(storageKey(id), owner, copy, source ? [source] : [])
      if (source && restored.get(id) === source) restored.delete(id)
    } catch {
      storageWarning.value = true
    }
  }

  async function flush(targetChapterId?: string) {
    if (saving) {
      if (!targetChapterId) return
      await finishedSaving
      if (saving || state.value === 'error') return
    }
    if (pendingByChapter.size === 0) return
    if (getSessionUser()?.id !== accountId) { state.value = 'error'; return }
    if (!online.value) { state.value = 'offline'; return }
    if (conflict.value) { state.value = 'conflict'; return }
    const requestedDraft = targetChapterId ? pendingByChapter.get(targetChapterId) : undefined
    if (targetChapterId && !requestedDraft) return
    const draft = requestedDraft ?? pendingByChapter.values().next().value as PendingDraft
    if (sameBody(cleanByChapter.get(draft.chapterId), draft.html)) {
      pendingByChapter.delete(draft.chapterId)
      await persistDraft(draft.chapterId)
      if (pendingByChapter.size) schedule()
      else state.value = 'idle'
      return
    }

    saving = true
    inFlightChapter = draft.chapterId
    let notify!: () => void
    finishedSaving = new Promise<void>(resolve => { notify = resolve })
    state.value = 'saving'
    try {
      const result = await contentApi.saveChapter(draft.chapterId, { content: draft.html })
      savedRevision.value = { chapterId: draft.chapterId, rev: result.rev }
      cleanByChapter.set(draft.chapterId, draft.html)
      const latest = pendingByChapter.get(draft.chapterId)
      if (latest?.html === draft.html) {
        pendingByChapter.delete(draft.chapterId)
        await persistDraft(draft.chapterId)
      }
      savedAt.value = new Date()
      state.value = 'saved'
    } catch (error) {
      if (error instanceof BodyConflictError) {
        const latest = pendingByChapter.get(draft.chapterId)
        conflict.value = {
          ...error.conflict,
          clientContentHtml: latest?.html ?? error.conflict.clientContentHtml
        }
        state.value = 'conflict'
      } else {
        state.value = online.value ? 'error' : 'offline'
      }
    } finally {
      saving = false
      inFlightChapter = undefined
      notify()
      if (pendingByChapter.size && state.value !== 'error' && state.value !== 'offline' && state.value !== 'conflict') {
        state.value = 'dirty'
        schedule()
      }
    }
  }

  async function flushAll(): Promise<boolean> {
    while (pendingByChapter.size && online.value && !conflict.value) {
      if (saving) await finishedSaving
      else await flush()
      if (state.value === 'error' || state.value === 'offline' || state.value === 'conflict') break
    }
    return pendingByChapter.size === 0
  }

  function schedule() {
    window.clearTimeout(timer)
    if (disposed) {
      void flush()
      return
    }
    timer = window.setTimeout(() => void flush(), throttleMs)
  }

  function markClean(id: string, content: string) {
    cleanByChapter.set(id, content)
    const pending = pendingByChapter.get(id)
    if (pending && sameBody(pending.html, content)) pendingByChapter.delete(id)
    if (!pendingByChapter.size && !saving) state.value = 'idle'
  }

  async function prepareChapter(id: string, serverHtml: string) {
    const sequence = ++prepareSequence
    recoveryCopies.value = []
    recoveryIndex.value = 0
    if (pendingByChapter.has(id)) return
    if (!cleanByChapter.has(id)) markClean(id, serverHtml)
    try {
      const copies = await readDraftCopies(storageKey(id))
      if (sequence !== prepareSequence || pendingByChapter.has(id) || disposed) return
      recoveryCopies.value = copies.filter(copy => !sameBody(copy.html, serverHtml))
        .map(copy => ({ ...copy, chapterId: id }))
      const synced = copies.filter(copy => sameBody(copy.html, serverHtml))
      if (synced.length) await changeDraftCopies(storageKey(id), null, undefined, synced)
    } catch {
      storageWarning.value = true
    }
  }

  function restoreLocalDraft() {
    const draft = recoveryDraft.value
    if (!draft || draft.chapterId !== chapterId.value) return null
    recoveryCopies.value = []
    restored.set(draft.chapterId, draft)
    pendingByChapter.set(draft.chapterId, draft)
    state.value = online.value ? 'dirty' : 'offline'
    schedule()
    return draft
  }

  async function discardLocalDraft() {
    const draft = recoveryDraft.value
    if (!draft || draft.chapterId !== chapterId.value) return
    const sequence = prepareSequence
    try {
      await changeDraftCopies(storageKey(draft.chapterId), null, undefined, [draft])
    } catch {
      storageWarning.value = true
      return
    }
    if (sequence !== prepareSequence) return
    recoveryCopies.value = recoveryCopies.value.filter(item => item !== draft)
    recoveryIndex.value = 0
  }

  async function acceptServerVersion() {
    const current = conflict.value
    if (!current) return null
    conflict.value = null
    pendingByChapter.delete(current.chapterId)
    cleanByChapter.set(current.chapterId, current.serverContentHtml)
    await persistDraft(current.chapterId)
    state.value = pendingByChapter.size ? 'dirty' : 'idle'
    if (pendingByChapter.size) schedule()
    return { chapterId: current.chapterId, html: current.serverContentHtml, rev: current.serverRev }
  }

  async function keepLocalVersion() {
    const current = conflict.value
    if (!current) return
    conflict.value = null
    pendingByChapter.set(current.chapterId, {
      chapterId: current.chapterId,
      html: pendingByChapter.get(current.chapterId)?.html ?? current.clientContentHtml
    })
    state.value = 'dirty'
    await flush()
  }

  async function recordConflict(next: BodyConflict) {
    conflict.value = next
    pendingByChapter.set(next.chapterId, {
      chapterId: next.chapterId,
      html: next.clientContentHtml
    })
    state.value = 'conflict'
    await persistDraft(next.chapterId, next.clientContentHtml)
  }

  async function retry() {
    if (!pendingByChapter.size || saving) return
    state.value = 'dirty'
    await flush()
  }

  watch(html, async (next) => {
    const id = chapterId.value
    if (!id) return
    // Undo before the debounce expires cancels that edit. If a save is already
    // in flight the undo itself must remain queued as the next revision.
    if (sameBody(cleanByChapter.get(id), next) && inFlightChapter !== id && conflict.value?.chapterId !== id) {
      if (pendingByChapter.delete(id)) {
        if (!pendingByChapter.size && !saving) state.value = 'idle'
        await persistDraft(id)
      }
      return
    }
    const draft = { chapterId: id, html: next }
    pendingByChapter.set(id, draft)
    if (conflict.value?.chapterId === id) {
      conflict.value = { ...conflict.value, clientContentHtml: next }
    }
    state.value = conflict.value ? 'conflict' : online.value ? 'dirty' : 'offline'
    await persistDraft(id, next)
    if (pendingByChapter.size && !saving && online.value && !conflict.value) schedule()
  })

  onBeforeUnmount(() => {
    disposed = true
    window.clearTimeout(timer)
    window.removeEventListener('online', onOnline)
    window.removeEventListener('offline', onOffline)
    void flush()
  })

  return {
    state, savedAt, savedRevision, online, recoveryDraft, recoveryCopies, recoveryIndex,
    conflict, storageWarning, flush, flushAll, retry, markClean,
    prepareChapter, restoreLocalDraft, discardLocalDraft, acceptServerVersion, keepLocalVersion,
    recordConflict
  }
}
