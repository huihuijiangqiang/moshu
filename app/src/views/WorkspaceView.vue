<script setup lang="ts">
import { computed, nextTick, onActivated, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { consumeWritingAction } from '@/router/writing-intent'
import { EditorContent } from '@tiptap/vue-3'
import ChapterCheck from '@/components/layout/ChapterCheck.vue'
import { shortTitle } from '@/components/layout/manuscript-title'
import ChapterPanel from '@/components/layout/ChapterPanel.vue'
import AiSidePanel from '@/components/layout/AiSidePanel.vue'
import AiFloatingBar from '@/components/editor/AiFloatingBar.vue'
import GenerationCostDialog from '@/components/editor/GenerationCostDialog.vue'
import DraftComparison from '@/components/editor/DraftComparison.vue'
import ChapterVersionDrawer from '@/components/editor/ChapterVersionDrawer.vue'
import TextReplacementDrawer from '@/components/editor/TextReplacementDrawer.vue'
import CodexSuggestList from '@/components/editor/CodexSuggestList.vue'
import AppIcon from '@/components/ui/AppIcon.vue'
import { canonicalBody, useNovelEditor } from '@/editor/use-novel-editor'
import { countProseWords } from '@/editor/prose-length'
import { editorEvidenceBlock, readerRows, type ReaderRow } from '@/editor/manuscript-lines'
import { highlightEditorEvidence } from '@/editor/extensions/EvidenceHighlight'
import { findParagraphTextSelection } from '@/editor/paragraph-selection'
import { useAutosave } from '@/composables/use-autosave'
import { useManuscriptPosition } from '@/composables/useManuscriptPosition'
import { useProjectNavigation } from '@/composables/use-project-navigation'
import { getSessionUser } from '@/api/session'
import { ApiError } from '@/api/http'
import { useProjectStore } from '@/stores/project'
import { useShellStore } from '@/stores/shell'
import { BodyConflictError, contentApi } from '@/api/content'
import { GenerationError, generationDraftApi, streamChapter, streamInline } from '@/api/generation'
import { ReviewConflictError, reviewApi } from '@/api/reviews'
import { scenesApi, type ChapterScene } from '@/api/scenes'
import type { GenerationControls, GenerationDraftDetail, GenerationDraftSummary, InlineGenerateOptions, ReviewAnchor, ReviewComment, ReviewRound, ReviewWorkspace, TextReplacementRun } from '@/types'

defineOptions({ name: 'WorkspaceView' })

const store = useProjectStore()
const shell = useShellStore()
const route = useRoute()
const router = useRouter()
const { toProject } = useProjectNavigation()
// Paragraph IDs and provenance marks often take more space than dialogue.
// Bound real text and editor complexity independently from serialized HTML.
function requiresPagedReader(content: string): boolean {
  if (content.length > 800_000) return true
  if (content.length <= 100_000 && (content.match(/<[a-z]/gi)?.length ?? 0) < 2_500) return false
  const template = document.createElement('template')
  template.innerHTML = content
  const body = template.content
  return (body.textContent?.length ?? 0) > 100_000 ||
    body.childElementCount > 2_500 || body.querySelectorAll('*').length > 8_000
}
const READER_PAGE_SIZE = 80
const initialContent = store.active?.content ?? ''
const html = ref(initialContent)
const proseWords = ref(0)
const largeChapter = ref(requiresPagedReader(initialContent))
const readerParagraphs = shallowRef<ReaderRow[]>([])
const readerPage = ref(1)
const readerPageCount = computed(() => Math.max(1, Math.ceil(readerParagraphs.value.length / READER_PAGE_SIZE)))
const visibleReaderParagraphs = computed(() => readerParagraphs.value.slice(
  (readerPage.value - 1) * READER_PAGE_SIZE,
  readerPage.value * READER_PAGE_SIZE
))
const chapterId = computed(() => store.activeId)
const generating = ref(false)
const costDialog = ref<InstanceType<typeof GenerationCostDialog>>()
const generationError = ref('')
const generationErrorCode = ref('')
const lastGenerationOptions = ref<GenerationControls | null>(null)
const chapterActionError = ref('')
const creatingChapter = ref(false)
const paneTab = ref<'body' | 'outline'>('body')
const versionOpen = ref(false)
const replacementOpen = ref(false)
const restoringVersion = ref(false)
const restoreError = ref('')
const generationDrafts = ref<GenerationDraftSummary[]>([])
const acceptingDraft = ref(false)
const draftsLoading = ref(false)
const draftsError = ref('')
const aiPanel = ref<InstanceType<typeof AiSidePanel> | null>(null)
const paper = ref<HTMLElement | null>(null)
const volume = computed(() => store.project?.volumes.find(vol => vol.id === store.active?.volumeId))
const activeIndex = computed(() => store.chapters.findIndex(chapter => chapter.id === store.activeId))
const previousChapter = computed(() => store.chapters[activeIndex.value - 1])
const nextChapter = computed(() => store.chapters[activeIndex.value + 1])
const reviewWorkspace = ref<ReviewWorkspace>()
const reviewAnchor = ref<ReviewAnchor>()
const reviewLoading = ref(false)
const reviewBusy = ref(false)
const reviewError = ref('')
const smallScreen = ref(false)
const teamReadOnly = computed(() => !!store.project && !store.canEditChapter)
const readOnly = computed(() => smallScreen.value || teamReadOnly.value)
const activeScene = ref<ChapterScene | null>(null)
let abort: (() => void) | null = null
let disposed = false
let chapterLoadSequence = 0
let draftLoadSequence = 0
let reviewLoadSequence = 0
let stoppedDraftTimer: ReturnType<typeof setTimeout> | null = null
let reviewHighlightTimer: ReturnType<typeof setTimeout> | null = null
let sentenceHighlightTimer: ReturnType<typeof setTimeout> | null = null
let locateParagraphId: string | null = null
let suppressRouteCleanupWatch = false
const loadedChapter = ref<string | null>(null)
const bodyFailed = ref(false)
const bodyAttempt = ref(0)
const bodyReady = computed(() => !!store.activeId && loadedChapter.value === store.activeId &&
  store.active?.content !== undefined && !bodyFailed.value)
async function retryBody() {
  if (!store.project && typeof route.params.projectId === 'string') {
    try { await store.load(route.params.projectId) } catch { bodyFailed.value = true }
  } else {
    bodyAttempt.value++
  }
}

const editor = useNovelEditor(largeChapter.value ? '' : html.value, (next, chars, words) => {
  const editorChapterId = loadedChapter.value
  if (!bodyReady.value || largeChapter.value || !editorChapterId) return
  html.value = next
  proseWords.value = words
  store.setWords(editorChapterId, chars)
  store.setContent(editorChapterId, next)
})

watch(editor, (current) => {
  if (current && !current.isDestroyed && largeChapter.value && !readerParagraphs.value.length) {
    const content = store.active?.content
    if (content) replaceEditorContent(content)
  }
})

const {
  state: saveState,
  savedAt,
  savedRevision,
  online,
  recoveryDraft,
  recoveryCopies,
  recoveryIndex,
  conflict: saveConflict,
  storageWarning,
  retry: retrySave,
  prepareChapter,
  restoreLocalDraft,
  discardLocalDraft,
  acceptServerVersion,
  keepLocalVersion,
  flush,
  flushAll,
  markClean,
  recordConflict
} = useAutosave(chapterId, html)

const activeRecovery = computed(() => recoveryDraft.value?.chapterId === store.activeId ? recoveryDraft.value : null)
const canEditBody = computed(() => bodyReady.value && !readOnly.value && !largeChapter.value && !activeRecovery.value)
watch([canEditBody, editor], ([editable, current]) => {
  if (current && !current.isDestroyed && current.isEditable !== editable) current.setEditable(editable, false)
})

const requestedChapterId = computed(() => typeof route.query.chapter === 'string' ? route.query.chapter : null)
const requestedDraftId = computed(() => typeof route.query.draft === 'string' ? route.query.draft : null)
const requestedSceneId = computed(() => typeof route.query.scene === 'string' ? route.query.scene : null)
const autoGenerateRequested = computed(() => route.query.autoGenerate === '1')
const projectId = computed(() => store.project?.id)

watch(savedRevision, (saved) => {
  if (!saved) return
  const chapter = store.chapters.find((item) => item.id === saved.chapterId)
  if (chapter) chapter.rev = saved.rev
})

const manuscriptPosition = useManuscriptPosition({
  userId: getSessionUser()?.id,
  projectId,
  chapter: () => store.active,
  editor,
  clean: () => !recoveryDraft.value && !saveConflict.value &&
    (saveState.value === 'idle' || saveState.value === 'saved'),
  bodyVisible: () => paneTab.value === 'body',
  largeChapter,
  readerPage,
  setPage: setReaderPage
})

function hasRenderableChapterContent(content: string) {
  const body = new DOMParser().parseFromString(content, 'text/html').body
  const text = body.textContent?.replace(/\u00a0/g, ' ').trim() ?? ''
  return Boolean(text || body.querySelector('img, video, audio, iframe, table, hr'))
}

function sentenceRouteTarget() {
  const paragraphId = typeof route.query.paragraph === 'string' ? route.query.paragraph : ''
  const start = typeof route.query.start === 'string' ? Number(route.query.start) : Number.NaN
  const end = typeof route.query.end === 'string' ? Number(route.query.end) : Number.NaN
  if (!paragraphId || !Number.isInteger(start) || !Number.isInteger(end)) return null
  return { paragraphId, start, end, rewrite: route.query.rewrite === '1' }
}

function highlightSentenceParagraph(paragraphId: string) {
  const target = document.querySelector(`[data-paragraph-id="${CSS.escape(paragraphId)}"]`)
  if (!(target instanceof HTMLElement)) return
  if (sentenceHighlightTimer) clearTimeout(sentenceHighlightTimer)
  document.querySelectorAll('.sentence-risk-located').forEach((element) => {
    element.classList.remove('sentence-risk-located')
  })
  target.classList.add('sentence-risk-located')
  target.scrollIntoView({ block: 'center', behavior: 'smooth' })
  sentenceHighlightTimer = setTimeout(() => {
    target.classList.remove('sentence-risk-located')
    sentenceHighlightTimer = null
  }, 2400)
}

// 切章或跨页打开指定章节：正文返回后再写入同一个编辑器实例。
watch(
  [() => store.activeId, () => store.chapters.length, requestedChapterId, requestedSceneId, () => route.path, projectId, bodyAttempt, requestedDraftId],
  async ([activeId, , requestedId, requestedScene]) => {
    if (route.path !== toProject('write') || projectId.value !== route.params.projectId || !activeId) {
      chapterLoadSequence++
      manuscriptPosition.leave()
      if (projectId.value === route.params.projectId && !store.loading && !store.chapters.length) {
        manuscriptPosition.forgetEmptyBook()
      }
      return
    }
    if (suppressRouteCleanupWatch && !requestedId) return
    const sequence = ++chapterLoadSequence
    manuscriptPosition.detach()
    bodyFailed.value = false
    const explicit = !!(requestedId || requestedScene || route.query.paragraph || autoGenerateRequested.value || locateParagraphId)
    const resumeId = manuscriptPosition.enter(store.chapters, explicit)
    if (resumeId || explicit) paneTab.value = 'body'
    const id = requestedId && store.chapters.some((chapter) => chapter.id === requestedId)
      ? requestedId
      : resumeId ?? activeId
    if (id !== activeId) {
      store.activeId = id
      return
    }
    // Re-entering a kept-alive editor must not replace unsaved text or AI candidates.
    if (!explicit && loadedChapter.value === id && store.active?.content === html.value) {
      await nextTick()
      if (!disposed && sequence === chapterLoadSequence) await manuscriptPosition.attach(true)
      return
    }
    const sentenceTarget = requestedId === id ? sentenceRouteTarget() : null
    loadedChapter.value = null
    editor.value?.setEditable(false, false)
    try {
      await store.openChapter(id)
      if (store.activeId === id && typeof store.active?.content !== 'string') throw new Error('missing_chapter_body')
    } catch {
      if (!disposed && sequence === chapterLoadSequence && store.activeId === id) bodyFailed.value = true
      return
    }
    if (disposed || sequence !== chapterLoadSequence || route.path !== toProject('write') || store.activeId !== id) return

    if (requestedScene && requestedId === id) {
      try {
        const sceneCards = await scenesApi.list(id)
        if (disposed || sequence !== chapterLoadSequence || route.path !== toProject('write') || store.activeId !== id) return
        activeScene.value = sceneCards.find((scene) => scene.id === requestedScene) ?? null
        paneTab.value = 'body'
      } catch {
        activeScene.value = null
      }
    } else if (activeScene.value?.chapterId !== id) {
      activeScene.value = null
    }

    const content = store.active?.content
    if (typeof content !== 'string') {
      bodyFailed.value = true
      return
    }
    try {
      await prepareChapter(id, content)
    } catch {
      if (!disposed && sequence === chapterLoadSequence && store.activeId === id) bodyFailed.value = true
      return
    }
    if (disposed || sequence !== chapterLoadSequence || route.path !== toProject('write') || store.activeId !== id) return
    const currentEditor = editor.value
    if (!currentEditor || currentEditor.isDestroyed) return
    replaceEditorContent(content)
    syncReviewAnchor()
    await nextTick()
    if (disposed || sequence !== chapterLoadSequence) return
    await manuscriptPosition.attach()
    if (disposed || sequence !== chapterLoadSequence) return
    if (locateParagraphId) {
      if (largeChapter.value) showReaderParagraph(locateParagraphId)
      await nextTick()
      const target = document.querySelector(`[data-paragraph-id="${CSS.escape(locateParagraphId)}"]`)
      target?.scrollIntoView({ block: 'center', behavior: 'smooth' })
      locateParagraphId = null
    }

    let rewriteSelection = false
    if (sentenceTarget) {
      if (largeChapter.value) {
        showReaderParagraph(sentenceTarget.paragraphId)
        await nextTick()
      }
      const selection = findParagraphTextSelection(
        currentEditor.state.doc,
        sentenceTarget.paragraphId,
        sentenceTarget.start,
        sentenceTarget.end
      )
      highlightSentenceParagraph(sentenceTarget.paragraphId)
      if (selection && !largeChapter.value) {
        currentEditor.commands.setTextSelection(selection)
        currentEditor.commands.focus()
        rewriteSelection = sentenceTarget.rewrite
      }
    }

    // 查询参数只负责一次跨页定位，消费后移除，避免用户在章节栏切换时被拉回旧章节。
    if (requestedId === id) {
      const draftId = requestedDraftId.value
      const sourceParagraph = typeof route.query.sourceParagraph === 'string' ? Number(route.query.sourceParagraph) : 0
      const sourceRev = typeof route.query.sourceRev === 'string' ? Number(route.query.sourceRev) : 0
      const requestedAction = autoGenerateRequested.value || route.query.rewrite === '1'
      const confirmedAction = requestedAction && consumeWritingAction(router)
      const shouldAutoGenerate = confirmedAction && !draftId && autoGenerateRequested.value
        && !hasRenderableChapterContent(content)
        && (store.chapters.find((chapter) => chapter.id === id)?.outline.length ?? 0) > 0
      const query = { ...route.query }
      delete query.chapter
      delete query.draft
      delete query.scene
      delete query.paragraph
      delete query.sourceParagraph
      delete query.sourceRev
      delete query.start
      delete query.end
      delete query.rewrite
      delete query.autoGenerate
      suppressRouteCleanupWatch = true
      try {
        await router.replace({ query })
        await nextTick()
      } finally {
        suppressRouteCleanupWatch = false
      }
      if (disposed || sequence !== chapterLoadSequence || route.path !== toProject('write') || store.activeId !== id) return
      if (sourceParagraph && sourceRev) {
        await locateEvidence(id, sourceRev, sourceParagraph)
      } else if (draftId && !store.canEditChapter) {
        chapterActionError.value = '当前没有查看本章候选的权限。'
      } else if (draftId) {
        if (/^[a-zA-Z0-9_-]{1,32}$/.test(draftId)) {
          await showDraftReview(draftId)
        } else {
          chapterActionError.value = '候选链接无效，请从候选列表重新打开。'
        }
      } else if (requestedAction && !confirmedAction) {
        chapterActionError.value = '已定位到原文。打开链接不会自动调用模型，如需生成请在写作台操作。'
      } else if (rewriteSelection && confirmedAction) runInline('改写语气')
      else if (shouldAutoGenerate) {
        void generateWhenEditorReady(id, {
          targetWords: 3000,
          model: 'basic',
          useStyleProfile: false,
          dialogueDensity: 'mid',
          instruction: '根据已经确认的开书骨架完成第一章，严格遵守章纲，结尾保留进入下一章的钩子。'
        })
      }
    }
  },
  { immediate: true }
)

const crumb = computed(() => {
  const c = store.active
  if (!c) return '写作台'
  const vol = store.project?.volumes.find((v) => v.id === c.volumeId)
  return `第${vol?.index ?? 1}卷 · 第 ${c.index} 章 ${shortTitle(c.title, '章')}`
})

watch(crumb, (v) => {
  if (route.path === toProject('write')) shell.setCrumb(v)
}, { immediate: true })
onActivated(() => shell.setCrumb(crumb.value))

let layout: 'overlay' | 'single' | 'wide' | undefined
function syncViewport() {
  const next = window.innerWidth <= 840 ? 'overlay' : window.innerWidth <= 1200 ? 'single' : 'wide'
  smallScreen.value = window.innerWidth <= 700
  if (next === layout) return
  const previous = layout
  layout = next
  if (shell.zen) return
  const reading = aiPanel.value?.reviewingDraft || (aiPanel.value?.previewOpen && !readOnly.value)
  if (next !== 'wide' && shell.rightOpen && reading) {
    // 缩放时保留候选审阅进度和提示词预览。手机仍只展示笔记、候选。
    shell.leftOpen = false
    return
  }
  if (next === 'overlay') {
    shell.leftOpen = false
    shell.rightOpen = false
  } else {
    if (previous === 'overlay') shell.leftOpen = true
    if (next === 'single') shell.rightOpen = false
    else if (previous) shell.rightOpen = true
  }
}

// 窄屏只展开一侧，命令面板、快捷键、退出纯净模式同样遵守这个宽度限制。
watch(() => [shell.leftOpen, shell.rightOpen] as const, ([left, right], [, wasRight]) => {
  if (layout === 'wide' || !left || !right) return
  if (wasRight) shell.rightOpen = false
  else shell.leftOpen = false
})

function openPanel(side: 'left' | 'right') {
  if (side === 'left') {
    if (layout !== 'wide') shell.rightOpen = false
    shell.leftOpen = true
  } else {
    if (layout !== 'wide') shell.leftOpen = false
    shell.rightOpen = true
  }
}

function handleChapterPick() {
  if (window.innerWidth <= 840) shell.leftOpen = false
}

async function createChapter() {
  if (!store.can('manage_outline') || creatingChapter.value || generating.value || acceptingDraft.value || readOnly.value || !store.project?.volumes.length) return
  creatingChapter.value = true
  chapterActionError.value = ''
  const currentId = store.activeId
  const book = store.loadedProjectId
  try {
    if (!online.value || recoveryDraft.value || saveConflict.value || !(await flushAll())) {
      chapterActionError.value = '当前章节尚未安全保存，未创建新章。'
      return
    }
    if (store.loadedProjectId !== book || currentId !== store.activeId || disposed) return
    const current = store.active
    const volume = store.project.volumes.find((item) => item.id === current?.volumeId) ?? store.project.volumes.at(-1)
    if (!volume) return
    const afterIndex = current?.volumeId === volume.id
      ? current.index
      : (store.chapters.filter((chapter) => chapter.volumeId === volume.id).at(-1)?.index ?? 0)
    const created = await store.insertChapterAfter(volume.id, afterIndex)
    if (!disposed && currentId === store.activeId && store.loadedProjectId === book) store.activeId = created.id
  } catch (error) {
    if (store.loadedProjectId === book) chapterActionError.value = error instanceof Error && error.message === 'chapter_order_changed'
      ? '目录已变更，未插入新章。请核对最新顺序后再试。'
      : '未能确认新章是否创建，请先刷新目录核对。'
  } finally {
    creatingChapter.value = false
  }
}

async function handleChapterReplaced(event: Event) {
  const detail = (event as CustomEvent<{ chapterIds?: string[] }>).detail
  const id = store.activeId
  if (!id || !detail?.chapterIds?.includes(id)) return
  const chapter = store.chapters.find((item) => item.id === id)
  if (!chapter || chapter.content === undefined || chapter.rev === undefined) return
  const serverContent = chapter.content
  // Keep unsaved local prose visible and turn the external replacement into the
  // same explicit conflict flow used by another browser tab.
  if (saveState.value === 'dirty' || saveState.value === 'saving' || saveState.value === 'conflict') {
    await recordConflict({
      chapterId: id,
      serverContentHtml: serverContent,
      serverRev: chapter.rev,
      clientContentHtml: html.value
    })
    chapterActionError.value = '自然化候选已更新云端正文；本地未保存修改仍在，请处理版本冲突。'
    return
  }
  replaceEditorContent(serverContent)
  markClean(id, serverContent)
  syncReviewAnchor()
  chapterActionError.value = '正文已同步自然化修改，版本已更新。'
}

function handleWorkspaceShortcut(event: KeyboardEvent) {
  if (route.path !== toProject('write')) return
  if (!readOnly.value && (event.ctrlKey || event.metaKey) && event.shiftKey && event.key.toLowerCase() === 'f') {
    event.preventDefault()
    void openTextReplacement()
  }
}

// 工作台会被 KeepAlive 暂存。从大纲等页面间接进入导出时也要等正文提交完成。
const releaseExportGuard = router.beforeEach(async to => {
  if (to.name !== 'export' || to.params.projectId !== store.loadedProjectId) return
  await nextTick()
  if (!acceptingDraft.value && !recoveryDraft.value && !saveConflict.value && await flushAll()) return
  chapterActionError.value = acceptingDraft.value
    ? '候选正在写入，请等保存完成后再导出。'
    : '有正文尚未同步。请先处理本地草稿、版本冲突或保存失败，再导出。'
  if (route.name !== 'write' && route.path !== toProject('write')) {
    return { path: toProject('write'), query: { chapter: saveConflict.value?.chapterId ?? store.activeId ?? undefined } }
  }
  return false
})

onMounted(() => {
  shell.setCrumb(crumb.value)
  syncViewport()
  window.addEventListener('resize', syncViewport)
  window.addEventListener('moshu:draft-action', handleDraftAction as EventListener)
  window.addEventListener('moshu:chapter-replaced', handleChapterReplaced)
  window.addEventListener('keydown', handleWorkspaceShortcut)
  editor.value?.on('selectionUpdate', syncReviewAnchor)
})

onBeforeUnmount(() => {
  releaseExportGuard()
  disposed = true
  abort?.()
  abort = null
  if (stoppedDraftTimer) clearTimeout(stoppedDraftTimer)
  if (reviewHighlightTimer) clearTimeout(reviewHighlightTimer)
  if (sentenceHighlightTimer) clearTimeout(sentenceHighlightTimer)
  editor.value?.off('selectionUpdate', syncReviewAnchor)
  window.removeEventListener('resize', syncViewport)
  window.removeEventListener('moshu:draft-action', handleDraftAction as EventListener)
  window.removeEventListener('moshu:chapter-replaced', handleChapterReplaced)
  window.removeEventListener('keydown', handleWorkspaceShortcut)
})

/** 折叠不用 display:none —— 改列宽，编辑器实例保持挂载 */
const cols = computed(() => {
  if (shell.zen) return '0px minmax(0, 1fr) 0px'
  const l = shell.leftOpen ? 'var(--left-w)' : '30px'
  const r = shell.rightOpen ? 'var(--right-w)' : '30px'
  return `${l} minmax(0, 1fr) ${r}`
})

const saveLabel = computed(() => {
  if (bodyFailed.value) return '读取失败'
  if (activeRecovery.value) return '等待选择草稿'
  if (!bodyReady.value) return store.activeId ? '读取中…' : '—'
  switch (saveState.value) {
    case 'saving':
      return '保存中…'
    case 'dirty':
      return '未保存'
    case 'offline':
      return storageWarning.value ? '离线 · 本地存储异常' : '离线 · 本地草稿'
    case 'error':
      return storageWarning.value ? '保存失败 · 请复制备份' : '保存失败 · 本地草稿'
    case 'conflict':
      return '版本冲突 · 等待处理'
    case 'saved':
      return `已保存 ${savedAt.value?.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }) ?? ''}`
    default:
      return '就绪'
  }
})

const activeSaveConflict = computed(() => saveConflict.value?.chapterId === store.activeId ? saveConflict.value : null)
const generationDisabledReason = computed(() => {
  if (largeChapter.value) return '本章已进入分页阅读，拆分后才能生成整章。'
  if (activeRecovery.value) return '请先选择要保留的草稿。'
  if (!online.value || saveState.value === 'offline') return '当前离线，联网后才能生成整章。'
  if (activeSaveConflict.value || saveState.value === 'conflict') return '请先处理正文版本冲突。'
  if (saveState.value === 'error') return '请先重试保存正文。'
  if (saveState.value === 'dirty' || saveState.value === 'saving') return '正文同步后即可生成整章。'
  return undefined
})
const restoreDisabledReason = computed(() => {
  if (activeRecovery.value) return '请先处理本地草稿，再恢复历史版本。'
  if (!online.value) return '联网后才能恢复历史版本。当前草稿仍保存在本地。'
  if (saveConflict.value) return '请先处理正文版本冲突，再恢复历史版本。'
  if (saveState.value === 'saving') return '当前正文正在保存，请稍候。'
  if (saveState.value === 'error') return '当前正文尚未保存成功，请先重试保存。'
  return undefined
})
const replacementDisabledReason = computed(() => {
  if (activeRecovery.value) return '请先处理本地草稿，再执行全书替换。'
  if (!online.value) return '联网后才能执行全书替换。当前草稿仍保存在本地。'
  if (saveConflict.value) return '请先处理正文版本冲突，再执行全书替换。'
  if (saveState.value === 'error') return '仍有正文未保存成功，请先重试保存。'
  if (saveState.value === 'dirty' || saveState.value === 'saving') return '正在同步本地草稿，完成后即可预览。'
  return undefined
})
const reviewSubmitDisabledReason = computed(() => {
  if (activeRecovery.value) return '请先处理本地草稿，再提交审稿。'
  if (!online.value) return '联网后才能提交审稿。'
  if (saveConflict.value) return '先处理正文版本冲突，再提交审稿。'
  if (saveState.value === 'error') return '正文尚未保存成功。'
  if (saveState.value === 'dirty' || saveState.value === 'saving') return '正文保存后即可提交审稿。'
  return undefined
})

function syncReviewAnchor() {
  const currentEditor = editor.value
  if (!currentEditor || currentEditor.isDestroyed) {
    reviewAnchor.value = undefined
    return
  }
  const { from, to, $from } = currentEditor.state.selection
  let depth = $from.depth
  while (depth > 0) {
    const node = $from.node(depth)
    const pid = typeof node.attrs.pid === 'string' ? node.attrs.pid : ''
    if (pid) {
      const start = $from.start(depth)
      const end = $from.end(depth)
      const selected = currentEditor.state.doc.textBetween(
        Math.max(from, start), Math.min(to, end), '\n'
      ).trim()
      reviewAnchor.value = {
        paragraphId: pid,
        paragraphText: node.textContent,
        selectedText: selected || undefined
      }
      return
    }
    depth -= 1
  }
  reviewAnchor.value = undefined
}

function replaceEditorContent(content: string, rev?: number) {
  const id = store.activeId
  const currentEditor = editor.value
  if (!id || !currentEditor || currentEditor.isDestroyed) return
  if (requiresPagedReader(content)) {
    const body = new DOMParser().parseFromString(content, 'text/html').body
    readerParagraphs.value = readerRows(body)
    proseWords.value = countProseWords(readerParagraphs.value.map((row, i, rows) =>
      (rows[i - 1]?.paragraph === row.paragraph ? '' : '\n') + row.text).join(''))
    readerPage.value = 1
    largeChapter.value = true
    currentEditor.commands.setContent('', { emitUpdate: false })
    currentEditor.setEditable(false, false)
  } else {
    readerParagraphs.value = []
    readerPage.value = 1
    largeChapter.value = false
    currentEditor.setEditable(!readOnly.value && !activeRecovery.value, false)
    currentEditor.commands.setContent(content, { emitUpdate: false })
    proseWords.value = countProseWords(currentEditor.state.doc.textBetween(0, currentEditor.state.doc.content.size, '\n', '\n'))
  }
  loadedChapter.value = id
  html.value = content
  store.setContent(id, content, rev)
}

function setReaderPage(page: number) {
  readerPage.value = Math.max(1, Math.min(readerPageCount.value, Number.isFinite(page) ? Math.floor(page) : 1))
  const pane = document.querySelector<HTMLElement>('.wk-pane-paper')
  if (pane) pane.scrollTop = 0
}

function jumpToReaderPage(event: Event) {
  setReaderPage(Number((event.target as HTMLInputElement).value))
}

function showReaderParagraph(paragraphId: string) {
  const index = readerParagraphs.value.findIndex((paragraph) => paragraph.id === paragraphId)
  if (index < 0) return false
  setReaderPage(Math.floor(index / READER_PAGE_SIZE) + 1)
  return true
}

function recoverDraft() {
  const draft = restoreLocalDraft()
  if (draft && draft.chapterId === store.activeId) {
    replaceEditorContent(draft.html)
    if (editor.value && !largeChapter.value) store.setWords(draft.chapterId, canonicalBody(editor.value).characters)
  }
}

async function discardDraft() {
  await discardLocalDraft()
}

async function useServerVersion() {
  const accepted = await acceptServerVersion()
  if (accepted && accepted.chapterId === store.activeId) {
    replaceEditorContent(accepted.html, accepted.rev)
    if (editor.value && !largeChapter.value) store.setWords(accepted.chapterId, canonicalBody(editor.value).characters)
  }
}

function openVersionHistory() {
  if (!store.activeId) return
  restoreError.value = ''
  versionOpen.value = true
}

async function openTextReplacement() {
  replacementOpen.value = true
  await flushAll()
}

async function refreshAfterReplacement(run: TextReplacementRun) {
  const ids = run.affectedChapters.map((item) => item.chapterId)
  await store.reloadReplacedChapters(ids)
  const active = store.active
  if (!active || !ids.includes(active.id)) return
  const content = active.content ?? ''
  markClean(active.id, content)
  replaceEditorContent(content, active.rev)
}

async function locateReplacement(chapterId: string, paragraphId?: string) {
  locateParagraphId = paragraphId ?? null
  replacementOpen.value = false
  if (store.activeId !== chapterId) {
    store.activeId = chapterId
    return
  }
  await nextTick()
  if (locateParagraphId) {
    const target = document.querySelector(`[data-paragraph-id="${CSS.escape(locateParagraphId)}"]`)
    target?.scrollIntoView({ block: 'center', behavior: 'smooth' })
    locateParagraphId = null
  }
}

async function restoreVersion(revision: number) {
  const id = store.activeId
  if (!id || restoringVersion.value || restoreDisabledReason.value) return
  restoreError.value = ''
  restoringVersion.value = true
  try {
    await flush(id)
    if (saveState.value === 'error' || saveState.value === 'offline' || saveState.value === 'conflict') {
      restoreError.value = '当前正文未能安全保存，历史版本没有恢复。'
      return
    }
    const restored = await contentApi.restoreChapterVersion(id, revision)
    markClean(id, restored.content)
    replaceEditorContent(restored.content, restored.rev)
    store.setWords(id, restored.words)
    versionOpen.value = false
  } catch (error) {
    if (error instanceof BodyConflictError) {
      await recordConflict(error.conflict)
      replaceEditorContent(error.conflict.clientContentHtml)
      store.setWords(id, new DOMParser().parseFromString(error.conflict.clientContentHtml, 'text/html').body.textContent?.length ?? 0)
      versionOpen.value = false
      return
    }
    restoreError.value = '历史版本恢复失败，正文没有被更改。请重试。'
  } finally {
    restoringVersion.value = false
  }
}

function openConflictChapter() {
  if (saveConflict.value) store.activeId = saveConflict.value.chapterId
}

const readMinutes = computed(() => Math.max(1, Math.round(proseWords.value / 350)))

async function loadGenerationDrafts() {
  const id = store.activeId
  const sequence = ++draftLoadSequence
  draftsError.value = ''
  if (!id || !store.canEditChapter) {
    draftsLoading.value = false
    generationDrafts.value = []
    return
  }
  draftsLoading.value = true
  try {
    const rows = await generationDraftApi.list(id)
    if (!disposed && sequence === draftLoadSequence && store.activeId === id) {
      generationDrafts.value = rows
      if (store.active) {
        store.active.hasCandidate = rows.some(draft =>
          (draft.status === 'ready' || draft.status === 'failed') && draft.generatedWords > 0)
        if (!store.active.hasCandidate && !store.active.words) store.active.status = 'outlined'
      }
    }
  } catch (error) {
    if (!disposed && sequence === draftLoadSequence && store.activeId === id) {
      generationDrafts.value = []
      draftsError.value = error instanceof Error ? error.message : '候选草稿加载失败'
    }
  } finally {
    if (!disposed && sequence === draftLoadSequence) draftsLoading.value = false
  }
}

watch([() => store.activeId, () => store.canEditChapter], () => {
  generationDrafts.value = []
  generationError.value = ''
  generationErrorCode.value = ''
  lastGenerationOptions.value = null
  chapterActionError.value = ''
  void loadGenerationDrafts()
}, { immediate: true })

async function loadReviews() {
  const pid = projectId.value
  const cid = store.activeId
  const sequence = ++reviewLoadSequence
  if (!pid || !cid) {
    reviewWorkspace.value = undefined
    reviewLoading.value = false
    return
  }
  reviewLoading.value = true
  reviewError.value = ''
  try {
    const result = await reviewApi.get(pid, cid)
    if (!disposed && sequence === reviewLoadSequence && store.activeId === cid) reviewWorkspace.value = result
  } catch (error) {
    if (!disposed && sequence === reviewLoadSequence) {
      reviewWorkspace.value = undefined
      reviewError.value = error instanceof Error ? error.message : '审稿记录加载失败'
    }
  } finally {
    if (!disposed && sequence === reviewLoadSequence) reviewLoading.value = false
  }
}

watch([projectId, () => store.activeId], () => {
  reviewAnchor.value = undefined
  reviewWorkspace.value = undefined
  void loadReviews()
}, { immediate: true })

async function runReviewAction(action: () => Promise<ReviewWorkspace>, failure: string) {
  if (reviewBusy.value) return
  reviewBusy.value = true
  reviewError.value = ''
  try {
    reviewWorkspace.value = await action()
  } catch (error) {
    if (error instanceof ReviewConflictError) {
      await loadReviews()
      reviewError.value = '审稿记录已被其他成员更新，已刷新为最新状态。'
    } else {
      reviewError.value = error instanceof Error && error.message ? error.message : failure
    }
  } finally {
    reviewBusy.value = false
  }
}

async function submitReview(note: string) {
  const pid = projectId.value
  const cid = store.activeId
  if (!pid || !cid || reviewSubmitDisabledReason.value) return
  await flush(cid)
  if (reviewSubmitDisabledReason.value) {
    reviewError.value = reviewSubmitDisabledReason.value
    return
  }
  await runReviewAction(() => reviewApi.submit(pid, cid, note), '提交审稿失败')
}

async function addReviewComment(roundId: string, content: string) {
  const pid = projectId.value
  const anchor = reviewAnchor.value
  if (!pid || !anchor) return
  await runReviewAction(
    () => reviewApi.addComment(pid, roundId, anchor.paragraphId, anchor.selectedText, content),
    '添加批注失败'
  )
}

async function updateReviewComment(roundId: string, comment: ReviewComment, content: string) {
  const pid = projectId.value
  if (!pid) return
  await runReviewAction(
    () => reviewApi.updateComment(pid, roundId, comment.id, comment.revision, content),
    '修改批注失败'
  )
}

async function resolveReviewComment(roundId: string, comment: ReviewComment) {
  const pid = projectId.value
  if (!pid) return
  await runReviewAction(
    () => reviewApi.resolveComment(pid, roundId, comment.id, comment.revision),
    '更新批注状态失败'
  )
}

async function decideReview(round: ReviewRound, decision: 'approved' | 'changes_requested', note: string) {
  const pid = projectId.value
  if (!pid) return
  await runReviewAction(
    () => reviewApi.decide(pid, round.id, round.revision, decision, note),
    decision === 'approved' ? '批准审稿失败' : '退回修改失败'
  )
}

function highlightReviewedBlock(target: HTMLElement) {
  paper.value?.querySelector('.large-reader-body .review-located-paragraph')?.classList.remove('review-located-paragraph')
  target.scrollIntoView({ block: 'center', behavior: 'smooth' })
  if (reviewHighlightTimer) clearTimeout(reviewHighlightTimer)
  const current = editor.value
  if (current && !largeChapter.value) {
    highlightEditorEvidence(current, target)
    reviewHighlightTimer = setTimeout(() => highlightEditorEvidence(current, null), 2400)
  } else {
    target.classList.add('review-located-paragraph')
    reviewHighlightTimer = setTimeout(() => target.classList.remove('review-located-paragraph'), 2400)
  }
}

async function locateEvidence(chapterId: string, bodyRev: number, paragraph: number) {
  if (!Number.isSafeInteger(paragraph) || paragraph < 1 || !Number.isSafeInteger(bodyRev) || bodyRev < 1) return
  if (store.activeId !== chapterId || !bodyReady.value) return
  if (store.active?.rev !== bodyRev || activeRecovery.value || saveConflict.value ||
      !['idle', 'saved'].includes(saveState.value)) {
    chapterActionError.value = `引用来自正文第 ${bodyRev} 版，当前版本或保存状态已变化。请同步后重新核对。`
    return
  }
  paneTab.value = 'body'
  const index = largeChapter.value ? readerParagraphs.value.findIndex(row => row.paragraph === paragraph) : -1
  if (index >= 0) setReaderPage(Math.floor(index / READER_PAGE_SIZE) + 1)
  await nextTick()
  if (store.activeId !== chapterId || store.active?.rev !== bodyRev || !paper.value) return
  const root = paper.value.querySelector<HTMLElement>('.prose .ProseMirror')
  const target = largeChapter.value
    ? index >= 0 && paper.value.querySelectorAll<HTMLElement>('.large-reader-body p')[index % READER_PAGE_SIZE]
    : root && editorEvidenceBlock(root, paragraph)
  if (!target) {
    chapterActionError.value = '当前正文中找不到引用的段落，请重新核对。'
    return
  }
  highlightReviewedBlock(target)
}

async function locateReviewComment(comment: ReviewComment) {
  paneTab.value = 'body'
  if (largeChapter.value) showReaderParagraph(comment.paragraphId)
  await nextTick()
  const target = document.querySelector<HTMLElement>(
    `.wk-pane-paper [data-paragraph-id="${CSS.escape(comment.paragraphId)}"]`
  )
  if (!target) {
    reviewError.value = `这条批注基于正文第 ${comment.bodyRevision} 版，当前正文中已没有对应段落。`
    return
  }
  highlightReviewedBlock(target)
}

function attachDraftIdentity(meta: { draftId?: string }) {
  if (meta.draftId) editor.value?.commands.setDraftCandidateId(meta.draftId)
}

function editorActionBlocked() {
  if (!bodyReady.value || teamReadOnly.value) return true
  if (activeRecovery.value) {
    chapterActionError.value = '请先选择要保留的草稿，再继续写作。'
    return true
  }
  if (!largeChapter.value) return false
  generationError.value = '本章已切换分页阅读，不能直接编辑或插入候选。请先将正文拆成常规章节。'
  return true
}

async function insertGenerationDraft(draft: GenerationDraftDetail) {
  if (editorActionBlocked() || acceptingDraft.value || generating.value || readOnly.value) return
  if (!editor.value || draft.chapterId !== store.activeId || !draft.content) return
  paneTab.value = 'body'
  // Reuse a streamed placeholder. After a reload the persisted text goes at
  // the end, never over a selection left in the manuscript.
  editor.value.chain().focus('end').insertPersistedDraft({ id: draft.id, runId: draft.runId, content: draft.content }).run()
  await acceptGenerationDraft(draft.id)
}

async function rejectGenerationDraft(id: string) {
  try {
    await generationDraftApi.reject(id)
    editor.value?.commands.rejectDraftById(id)
    await loadGenerationDrafts()
  } catch (error) {
    generationError.value = error instanceof Error ? error.message : '候选草稿舍弃失败'
  }
}

async function continueGenerationDraft(draft: GenerationDraftDetail, options: GenerationControls) {
  if (!store.canGenerate || editorActionBlocked()) return
  if (!editor.value || draft.chapterId !== store.activeId || !draft.content.trim() || generating.value || readOnly.value) return
  if (draft.status !== 'failed' || acceptingDraft.value) return
  const confirmed = await costDialog.value?.confirm({ chapterId: draft.chapterId, ...options }, draft.id)
  if (!confirmed || disposed || !store.canGenerate || !editor.value || draft.chapterId !== store.activeId ||
      generating.value || acceptingDraft.value || readOnly.value || editorActionBlocked()) return
  generationError.value = ''
  generationErrorCode.value = ''
  generating.value = true
  paneTab.value = 'body'
  let candidateId = ''
  try {
    const stop = generationDraftApi.continue(
      draft.id,
      { ...options, ...confirmed },
      {
        onChunk: (text) => {
          if (candidateId && draft.chapterId === store.activeId) editor.value?.commands.appendDraftText(text)
        },
        onMeta: (meta) => {
          if (!meta.draftId || !editor.value || draft.chapterId !== store.activeId) return
          candidateId = meta.draftId
          const prefix = draft.content.trimEnd()
          editor.value.chain().focus('end').insertAiDraft().setDraftCandidateId(candidateId).run()
          editor.value.commands.setDraftContentById(candidateId, /[。！？…!?.”’」』]$/.test(prefix) ? prefix + '\n' : prefix)
        },
        onDone: (result) => {
          if (candidateId && draft.chapterId === store.activeId) {
            if (typeof result?.mergedContent === 'string') {
              editor.value?.commands.setDraftContentById(candidateId, result.mergedContent)
            }
            if (typeof result?.runId === 'string') editor.value?.commands.setDraftRunId(result.runId)
            editor.value?.commands.setDraftStatus(completedDraftStatus(result))
          }
          generating.value = false
          abort = null
          void loadGenerationDrafts().then(() => {
            if (!disposed && candidateId && draft.chapterId === store.activeId) void showDraftReview(candidateId)
          })
        },
        onError: (error) => {
          const failure = describeGenerationError(error, '续写失败，请重试')
          generationError.value = failure.message
          generationErrorCode.value = failure.code
          if (candidateId && draft.chapterId === store.activeId) editor.value?.commands.setDraftStatus('pending')
          generating.value = false
          abort = null
          void loadGenerationDrafts()
        }
      }
    )
    abort = stop
  } catch (error) {
    const failure = describeGenerationError(error, '续写失败，请重试')
    generationError.value = failure.message
    generationErrorCode.value = failure.code
    if (candidateId && draft.chapterId === store.activeId) editor.value?.commands.setDraftStatus('pending')
    generating.value = false
    abort = null
    void loadGenerationDrafts()
  }
}

function completedDraftStatus(result?: Record<string, unknown>) {
  const quality = result?.quality as { requiresReview?: boolean } | undefined
  return quality?.requiresReview && typeof result?.draftId === 'string' ? 'review' : 'pending'
}

async function showDraftReview(id: string) {
  const chapter = store.activeId
  generationError.value = ''
  generationErrorCode.value = ''
  if (shell.zen) shell.zen = false
  openPanel('right')
  await nextTick()
  if (!disposed && store.activeId === chapter) await aiPanel.value?.openDraft({ id })
}

async function handleDraftAction(event: Event) {
  const detail = (event as CustomEvent<{ action?: string; draftId?: string }>).detail
  if (!detail?.draftId || acceptingDraft.value || readOnly.value || editorActionBlocked()) return
  if (detail.action === 'review') return showDraftReview(detail.draftId)
  if (detail.action === 'reject') {
    await rejectGenerationDraft(detail.draftId)
    return
  }
  if (detail.action !== 'accept') return
  await acceptGenerationDraft(detail.draftId)
}

async function acceptGenerationDraft(id: string) {
  const activeId = store.activeId
  const current = editor.value
  if (!current || !activeId || acceptingDraft.value || generating.value || editorActionBlocked()) return
  if (saveConflict.value || recoveryDraft.value || !online.value) {
    chapterActionError.value = '请先恢复网络并处理尚未同步的正文，再采纳候选。'
    return
  }
  if (!current.state.doc.content.content.some(node => node.type.name === 'aiDraft' && node.attrs.draftId === id)) {
    chapterActionError.value = '未找到候选位置，请从候选列表重新打开。'
    return
  }
  acceptingDraft.value = true
  chapterActionError.value = ''
  try {
    const accepted = await generationDraftApi.accept(id)
    if (disposed || current.isDestroyed || activeId !== store.activeId || current !== editor.value) return
    // The editor can still contain the original streamed candidate when the
    // author reviewed paragraphs in the side panel. The server response is
    // the source of truth: replace the candidate atomically with its accepted
    // content before saving, so rejected paragraphs cannot flow back in.
    if (accepted.id !== id || accepted.chapterId !== activeId || !accepted.content?.trim()) {
      throw new Error('候选采纳响应缺少可写入的正文')
    }
    if (!current.commands.acceptDraftById(id, accepted.content)) {
      chapterActionError.value = '候选位置已变化，请刷新后核对正文。'
      return
    }
    await nextTick()
    await flush(activeId)
    if (disposed || activeId !== store.activeId) return
    generationError.value = ''
    generationErrorCode.value = ''
    await loadGenerationDrafts()
  } catch (error) {
    if (disposed || activeId !== store.activeId) return
    let code = ''
    if (error instanceof ApiError && error.status === 409) {
      try { code = JSON.parse(error.message)?.detail?.code } catch { /* show safe fallback */ }
    }
    if (['DRAFT_QUALITY_REVIEW_REQUIRED', 'DRAFT_REVIEW_INCOMPLETE', 'DRAFT_REVIEW_EMPTY'].includes(code)) {
      await showDraftReview(id)
    } else {
      chapterActionError.value = '候选未能采纳，请核对候选和正文状态。无需重新生成。'
    }
  } finally {
    acceptingDraft.value = false
  }
}

function generate(options: GenerationControls) {
  if (!store.canGenerate || editorActionBlocked()) return
  if (!editor.value || generating.value || readOnly.value) return
  if (!store.activeId) return
  const expectedProvider = options.expectedProvider ?? aiPanel.value?.writingProvider()
  lastGenerationOptions.value = { ...options, expectedProvider }
  generationError.value = ''
  generationErrorCode.value = ''
  generating.value = true
  editor.value.chain().focus('end').insertAiDraft().run()
  abort = streamChapter(
    { chapterId: store.activeId, ...options, expectedProvider },
    {
      onChunk: (t) => editor.value?.commands.appendDraftText(t),
      onMeta: attachDraftIdentity,
      onDone: (result) => {
        if (typeof result?.runId === 'string') editor.value?.commands.setDraftRunId(result.runId)
        if (typeof result?.draftId === 'string') editor.value?.commands.setDraftCandidateId(result.draftId)
        editor.value?.commands.setDraftStatus(completedDraftStatus(result))
        generating.value = false
        abort = null
        void loadGenerationDrafts()
      },
      onError: (error) => {
        const failure = describeGenerationError(error, '生成失败，请重试')
        generationError.value = failure.message
        generationErrorCode.value = failure.code
        editor.value?.commands.setDraftStatus('pending')
        generating.value = false
        abort = null
        void loadGenerationDrafts()
      }
    }
  )
}

/**
 * The new-book route can arrive before EditorContent has mounted its TipTap
 * view. Starting the stream in that gap silently drops every chunk because
 * there is no mounted AI draft node to receive it.
 */
async function generateWhenEditorReady(expectedChapter: string, options: GenerationControls) {
  for (let attempt = 0; attempt < 12; attempt += 1) {
    await nextTick()
    if (disposed || route.path !== toProject('write') || store.activeId !== expectedChapter ||
      !bodyReady.value || hasRenderableChapterContent(html.value) || recoveryDraft.value || saveConflict.value) return
    const current = editor.value
    if (!disposed && current && !current.isDestroyed && current.view.dom.isConnected) {
      const confirmed = await costDialog.value?.confirm({
        chapterId: expectedChapter, ...options, expectedProvider: aiPanel.value?.writingProvider()
      })
      if (confirmed && !disposed && bodyReady.value && store.activeId === expectedChapter &&
          !hasRenderableChapterContent(html.value) && !recoveryDraft.value && !saveConflict.value) {
        generate({ ...options, ...confirmed })
      }
      return
    }
    await new Promise<void>((resolve) => window.setTimeout(resolve, 16))
  }
  if (!disposed) generationError.value = '编辑器仍在加载，未启动自动生成；请点击“按章纲生成整章”重试。'
}

function stop() {
  abort?.()
  abort = null
  generating.value = false
  editor.value?.commands.setDraftStatus('pending')
  stoppedDraftTimer = setTimeout(() => void loadGenerationDrafts(), 500)
}

function describeGenerationError(error: unknown, fallback: string) {
  if (error instanceof GenerationError) {
    return { code: error.code, message: error.message }
  }
  if (error instanceof TypeError || (error instanceof Error && /fetch|network|连接/i.test(error.message))) {
    return { code: 'network_error', message: '网络连接失败，已保留已生成内容。检查网络后可以重试。' }
  }
  return { code: 'generation_error', message: error instanceof Error && error.message ? error.message : fallback }
}

function retryGeneration() {
  if (lastGenerationOptions.value && !generating.value) generate({ ...lastGenerationOptions.value })
}

function downgradeGeneration() {
  if (lastGenerationOptions.value && !generating.value) {
    generate({ ...lastGenerationOptions.value, model: 'basic' })
  }
}

async function runInline(action: string) {
  if (!store.canGenerate || editorActionBlocked()) return
  if (!editor.value || !store.activeId || generating.value || readOnly.value) return
  const { from, to } = editor.value.state.selection
  const selectedText = editor.value.state.doc.textBetween(from, to, '\n')
  const contextFrom = Math.max(0, from - 6000)
  const contextTo = Math.min(editor.value.state.doc.content.size, to + 3000)
  const nearbyText = editor.value.state.doc.textBetween(contextFrom, contextTo, '\n')
  const inlineAction = action as InlineGenerateOptions['action']
  const targetWords = inlineAction === '续写'
    ? 800
    : Math.max(300, Math.min(3000, selectedText.length * (inlineAction === '扩写' ? 2 : 1)))

  const source = editor.value.state.doc
  const options: InlineGenerateOptions = {
    expectedProvider: aiPanel.value?.writingProvider(),
    chapterId: store.activeId, targetWords, model: 'basic',
    useStyleProfile: inlineAction === '按我的风格', dialogueDensity: 'mid',
    action: inlineAction, selectedText, nearbyText
  }
  const confirmed = await costDialog.value?.confirm(options)
  if (!confirmed || disposed || !store.canGenerate || !editor.value || options.chapterId !== store.activeId ||
      generating.value || readOnly.value || editorActionBlocked()) return
  if (!editor.value.state.doc.eq(source) || editor.value.state.selection.from !== from || editor.value.state.selection.to !== to) {
    chapterActionError.value = '正文或选区已变动，请重新选择后操作。未发起生成。'
    return
  }
  generationError.value = ''
  generationErrorCode.value = ''
  generating.value = true
  editor.value.chain().focus().insertAiDraft().run()
  abort = streamInline(
    { ...options, ...confirmed },
    {
      onChunk: (text) => editor.value?.commands.appendDraftText(text),
      onMeta: attachDraftIdentity,
      onDone: (result) => {
        if (typeof result?.runId === 'string') editor.value?.commands.setDraftRunId(result.runId)
        if (typeof result?.draftId === 'string') editor.value?.commands.setDraftCandidateId(result.draftId)
        editor.value?.commands.setDraftStatus(completedDraftStatus(result))
        generating.value = false
        abort = null
        void loadGenerationDrafts()
      },
      onError: (error) => {
        const failure = describeGenerationError(error, '行内生成失败，请重试')
        generationError.value = failure.message
        generationErrorCode.value = failure.code
        editor.value?.commands.setDraftStatus('pending')
        generating.value = false
        abort = null
        void loadGenerationDrafts()
      }
    }
  )
}

let bodyOffset = 0
watch(chapterId, () => { bodyOffset = 0 })
function showTab(tab: 'body' | 'outline') {
  if (tab === paneTab.value) return
  if (tab === 'outline') bodyOffset = paper.value?.scrollTop ?? 0
  paneTab.value = tab
  void nextTick(() => { if (paper.value) paper.value.scrollTop = tab === 'body' ? bodyOffset : 0 })
}

async function openChapterCheckTarget(target: 'outline' | 'drafts' | 'review' | 'hooks' | 'guard') {
  if (!store.active) return
  if (target === 'outline') return showTab('outline')
  if (target === 'guard') return openActiveSceneGuard()
  if (target === 'hooks') {
    await router.push({ path: toProject('outline'), query: { mode: 'hooks', chapter: store.active.id } })
    return
  }
  openPanel('right')
  await nextTick()
  aiPanel.value?.openTab(target)
}

function editChapterPlan() {
  if (!store.active) return
  router.push({ path: toProject('outline'), query: { chapter: store.active.id } })
}

function openActiveScenePlan() {
  if (!store.active || !activeScene.value) return
  router.push({
    path: toProject('outline'),
    query: { chapter: store.active.id, mode: 'scenes', scene: activeScene.value.id }
  })
}

function openActiveSceneGuard() {
  if (!store.active) return
  router.push({ path: toProject('guard'), query: { chapter: store.active.id } })
}
</script>

<template>
  <div class="wk-cols manuscript" :data-zen="shell.zen" :style="{ gridTemplateColumns: cols }">
    <GenerationCostDialog ref="costDialog" :chapter-id="store.activeId" :online="online" />
    <!-- 左：章节 -->
    <aside class="wk-pane wk-pane-left" :data-collapsed="!shell.leftOpen" aria-label="章节">
      <button class="panel-mobile-close" type="button" title="关闭章节" aria-label="关闭章节" @click="shell.leftOpen = false">
        <AppIcon name="close" />
      </button>
      <ChapterPanel v-if="shell.leftOpen" :create-chapter-action="createChapter"
        :create-disabled="!store.can('manage_outline') || creatingChapter || readOnly || generating || acceptingDraft" @pick="handleChapterPick" />
      <button v-else class="wk-stub" type="button" title="展开章节栏" @click="openPanel('left')">
        章节 {{ store.chapters.length }}
      </button>
    </aside>

    <!-- 中：正文。这一栏永不卸载 -->
    <main ref="paper" class="wk-pane wk-pane-paper">
      <div class="paper-bar">
        <button v-if="shell.leftOpen" type="button" class="panel-collapse icon-button" title="收起章节栏" aria-label="收起章节栏" @click="shell.leftOpen = false">
          <AppIcon name="panel-left" :size="18" />
        </button>
        <button class="paper-panel-toggle paper-panel-toggle-left" type="button" title="打开章节" @click="openPanel('left')">
          章节
        </button>
        <button
          class="paper-bar-tab"
          type="button"
          :aria-selected="paneTab === 'body'"
          @click="showTab('body')"
        >正文</button>
        <button
          class="paper-bar-tab"
          type="button"
          :aria-selected="paneTab === 'outline'"
          @click="showTab('outline')"
        >章纲 {{ store.active?.outline.length ?? 0 }}</button>

        <span class="paper-stats" :style="{ marginLeft: 'auto', fontFamily: 'var(--font-mono)' }"
          title="与生成目标一致。汉字逐字计，英数按词计，不计标点和未采纳候选">
          {{ proseWords.toLocaleString() }} 字
          <span v-if="store.active && store.active.words !== proseWords" class="paper-characters"> · {{ store.active.words.toLocaleString() }} 字符</span>
        </span>
        <span class="paper-read-time">约 {{ readMinutes }} 分钟</span>
        <span class="paper-divider" :style="{ width: 'var(--hair)', height: '12px', background: 'var(--line-strong)' }" />
        <span
          class="paper-save-state"
          :style="{
            color: saveState === 'offline' || saveState === 'error' || saveState === 'dirty' ? 'var(--alert-ink)' : 'var(--ink-3)',
            fontWeight: saveState === 'offline' || saveState === 'error' ? 700 : 400
          }"
        >{{ saveLabel }}</span>
        <button v-if="!readOnly" class="paper-history-button" type="button" title="正文版本历史" aria-label="正文版本历史" @click="openVersionHistory">
          <AppIcon name="history" :size="16" />
        </button>
        <button v-if="!readOnly" class="paper-history-button" type="button" title="全书查找与替换" aria-label="全书查找与替换" @click="openTextReplacement">
          <AppIcon name="search" :size="15" />
        </button>
        <button class="wk-btn wk-btn-xs zen-toggle" type="button" :title="shell.zen ? '退出纯净模式 ⌘\\' : '纯净模式 ⌘\\'" @click="shell.toggleZen()">
          {{ shell.zen ? '退出纯净' : '纯净模式' }}
        </button>
        <button class="paper-panel-toggle paper-panel-toggle-right" type="button" :title="readOnly ? '打开灵感速记' : '打开 AI 面板'" @click="openPanel('right')">
          {{ readOnly ? '速记' : 'AI' }}
        </button>
        <button v-if="shell.rightOpen" type="button" class="panel-collapse icon-button" title="收起助手栏" aria-label="收起助手栏" @click="shell.rightOpen = false">
          <AppIcon name="panel-right" :size="18" />
        </button>
      </div>

      <div v-if="readOnly" class="mobile-readonly-banner">
        <span v-if="teamReadOnly"><strong>本章只读</strong>{{ store.active?.assignedElsewhere ? '本章已分派给其他作者' : '你可以阅读正文和记录私人灵感' }}</span>
        <span v-else><strong>手机只读</strong> 正文不会在小屏上被误改</span>
        <button type="button" @click="openPanel('right')">记一条灵感</button>
      </div>

      <section v-if="activeScene" class="scene-context-strip" aria-label="当前场景卡片">
        <span class="scene-context-index">场 {{ String(activeScene.order).padStart(2, '0') }}</span>
        <div class="scene-context-main">
          <strong>{{ activeScene.goal || '未填写场景目标' }}</strong>
          <span>{{ activeScene.obstacle ? `阻力：${activeScene.obstacle}` : '阻力尚未补充' }}</span>
        </div>
        <div v-if="activeScene.turn" class="scene-context-turn"><span>转折</span><strong>{{ activeScene.turn }}</strong></div>
        <div class="scene-context-actions">
          <button class="wk-btn wk-btn-xs" type="button" @click="openActiveScenePlan"><AppIcon name="outline" />场景卡片</button>
          <button class="wk-btn wk-btn-xs" type="button" @click="openActiveSceneGuard"><AppIcon name="guard" />本章守卫</button>
          <button type="button" title="收起当前场景" aria-label="收起当前场景" @click="activeScene = null"><AppIcon name="close" :size="14" /></button>
        </div>
      </section>

      <div v-if="chapterActionError" class="workspace-action-error" role="alert" aria-live="polite">
        {{ chapterActionError }}
        <button type="button" @click="chapterActionError = ''">知道了</button>
      </div>

      <div v-if="!online" :style="{ padding: '5px var(--u4)', fontSize: 'var(--fs-sm)', fontWeight: 700, background: 'var(--alert)', color: 'var(--on-alert)' }">
        {{ readOnly ? '离线中 · 当前正文保持只读' : storageWarning ? '离线中 · 本地保存异常，请先复制正文备份' : '离线中 · 联网后会自动同步本地修改' }}
      </div>

      <div
        v-if="storageWarning"
        :style="{ padding: '6px var(--u4)', fontSize: 'var(--fs-sm)', fontWeight: 700, background: 'var(--alert)', color: 'var(--on-alert)' }"
      >
        本地存储出现异常，请保持联网，确认云端保存成功后再关闭页面。
      </div>

      <section v-if="activeRecovery" class="local-recovery" aria-label="本地草稿恢复">
        <header>
          <strong>发现未同步的本地草稿</strong>
          <select v-if="recoveryCopies.length > 1" v-model.number="recoveryIndex" aria-label="选择本地草稿">
            <option v-for="(copy, i) in recoveryCopies" :key="copy.owner" :value="i">
              {{ i + 1 }} / {{ recoveryCopies.length }} · {{ new Date(copy.at).toLocaleString('zh-CN', { hour12: false }) }}
            </option>
          </select>
          <time v-else>{{ new Date(activeRecovery.at).toLocaleString('zh-CN', { hour12: false }) }}</time>
        </header>
        <DraftComparison :key="activeRecovery.owner" :cloud="store.active?.content ?? ''"
          :local="activeRecovery.html" :chapter="store.active?.index" />
        <footer v-if="!readOnly">
          <span>恢复后会自动同步。{{ recoveryCopies.length > 1 ? '其他副本会保留。' : '' }}</span>
          <button class="wk-btn wk-btn-xs" type="button" @click="discardDraft">舍弃这份本地稿</button>
          <button class="wk-btn wk-btn-xs" type="button" data-primary="true" @click="recoverDraft">恢复本地草稿</button>
        </footer>
        <p v-else>小屏只读，请在本机放大窗口后选择版本。</p>
      </section>

      <div
        v-if="activeSaveConflict"
        :style="{ padding: 'var(--u3) var(--u4)', display: 'flex', alignItems: 'stretch', gap: 'var(--u3)', flexWrap: 'wrap', background: 'var(--alert-soft)', borderBottom: 'var(--hair) solid var(--alert-line)' }"
      >
        <div :style="{ width: '100%', fontWeight: 700, color: 'var(--alert-ink)' }">云端正文已更新，请选择保留哪一版</div>
        <DraftComparison :cloud="activeSaveConflict.serverContentHtml" :local="activeSaveConflict.clientContentHtml"
          :chapter="store.active?.index" :revision="activeSaveConflict.serverRev" />
        <div v-if="!readOnly" :style="{ display: 'flex', gap: 'var(--u2)', alignItems: 'center', flexWrap: 'wrap' }">
          <button class="wk-btn wk-btn-xs" type="button" @click="useServerVersion">采用云端</button>
          <button class="wk-btn wk-btn-xs" type="button" data-primary="true" @click="keepLocalVersion">保留本地并保存</button>
        </div>
      </div>

      <div
        v-else-if="saveConflict"
        :style="{ padding: '7px var(--u4)', display: 'flex', alignItems: 'center', gap: 'var(--u3)', background: 'var(--alert-soft)', borderBottom: 'var(--hair) solid var(--alert-line)', color: 'var(--alert-ink)' }"
      >
        <strong>另一章有版本冲突</strong>
        <button class="wk-btn wk-btn-xs" type="button" @click="openConflictChapter">打开处理</button>
      </div>

      <div
        v-if="saveState === 'error'"
        :style="{ padding: '7px var(--u4)', display: 'flex', alignItems: 'center', gap: 'var(--u3)', background: 'var(--alert-soft)', borderBottom: 'var(--hair) solid var(--alert-line)', color: 'var(--alert-ink)' }"
      >
        <strong>{{ storageWarning ? '保存失败，请复制正文备份后再重试' : '云端保存失败，本地草稿仍在' }}</strong>
        <button v-if="!readOnly" class="wk-btn wk-btn-xs" type="button" @click="retrySave">重试保存</button>
      </div>

      <div v-if="paneTab === 'body' && !bodyReady" class="workspace-loading">
        <template v-if="bodyFailed || (!store.loading && !store.project)">
          <strong role="alert">正文暂时无法加载</strong>
          <button type="button" class="wk-btn" @click="retryBody">重新加载</button>
        </template>
        <template v-else-if="!store.loading && !store.chapters.length">
          <strong>还没有章节</strong>
          <button type="button" class="wk-btn" @click="router.push(toProject('outline'))">打开大纲</button>
        </template>
        <template v-else>
          <span class="workspace-loading-mark" aria-hidden="true" />
          <strong role="status">{{ store.active ? '正在读取正文…' : '正在打开作品…' }}</strong>
        </template>
      </div>

      <header v-if="store.active && bodyReady && paneTab === 'body'" class="chapter-heading">
        <div v-if="volume" class="volume-title">第 {{ volume.index }} 卷<span v-if="shortTitle(volume.title, '卷')">{{ shortTitle(volume.title, '卷') }}</span></div>
        <h1><span>第 {{ store.active.index }} 章</span>{{ shortTitle(store.active.title, '章') }}</h1>
      </header>
      <section v-if="bodyReady && largeChapter && paneTab === 'body'" class="large-reader" aria-label="超长章节分页阅读">
        <div class="large-reader-nav">
          <div class="large-reader-status">
            <strong>分页阅读</strong>
            <span>本章篇幅较长，已切为只读。原文已保留。</span>
          </div>
          <div class="large-reader-pages">
            <button type="button" title="上一页" aria-label="上一页" :disabled="readerPage <= 1" @click="setReaderPage(readerPage - 1)"><AppIcon name="collapse" :size="15" /></button>
            <label>第 <input type="number" aria-label="跳转页码" min="1" :max="readerPageCount" :value="readerPage" @change="jumpToReaderPage"> / {{ readerPageCount }} 页</label>
            <button type="button" title="下一页" aria-label="下一页" :disabled="readerPage >= readerPageCount" @click="setReaderPage(readerPage + 1)"><AppIcon name="chevron" :size="15" /></button>
          </div>
        </div>
        <article class="large-reader-body">
          <p v-for="(paragraph, index) in visibleReaderParagraphs" :key="`${readerPage}-${index}`" :data-paragraph-id="paragraph.id || undefined">{{ paragraph.text }}</p>
        </article>
      </section>

      <!-- v-show 而非 v-if：编辑器不能因为切标签被卸载 -->
      <div v-show="bodyReady && paneTab === 'body' && !largeChapter" class="prose">
        <EditorContent :editor="editor" />
        <AiFloatingBar v-if="canEditBody && store.canGenerate && !shell.zen" @run="runInline" />
      </div>

      <footer v-if="bodyReady && paneTab === 'body' && (!largeChapter || readerPage === readerPageCount)" class="chapter-end">
        <ChapterCheck v-if="!readOnly && !shell.zen"
          :save-label="saveLabel" :online="online" :drafts="generationDrafts" :drafts-loading="draftsLoading"
          :drafts-error="draftsError" :review-workspace="reviewWorkspace" :review-loading="reviewLoading"
          :review-error="reviewError" @open="openChapterCheckTarget" />
        <nav v-if="previousChapter || nextChapter" aria-label="章节翻页">
          <button v-if="previousChapter" type="button" :disabled="generating" @click="store.activeId = previousChapter.id">
            <AppIcon name="collapse" /><span>上一章<strong>第 {{ previousChapter.index }} 章 · {{ shortTitle(previousChapter.title, '章') || '未命名章节' }}</strong></span>
          </button>
          <button v-if="nextChapter" type="button" class="next-chapter" :disabled="generating" @click="store.activeId = nextChapter.id">
            <span>下一章<strong>第 {{ nextChapter.index }} 章 · {{ shortTitle(nextChapter.title, '章') || '未命名章节' }}</strong></span><AppIcon name="chevron" />
          </button>
        </nav>
      </footer>

      <div v-if="paneTab === 'outline'" class="prose" :style="{ paddingTop: 'var(--u6)' }">
        <div class="row" :style="{ justifyContent: 'space-between', marginBottom: 'var(--u3)', paddingBottom: 'var(--u3)', borderBottom: 'var(--hair) solid var(--line)' }">
          <div class="wk-label">章纲节点</div>
          <button v-if="!readOnly && store.can('manage_outline')" class="wk-btn wk-btn-xs" type="button" @click="editChapterPlan">修改章纲</button>
        </div>
        <p
          v-if="store.active?.bodyNeedsRevision"
          :style="{ margin: '0 0 var(--u4)', padding: 'var(--u2) var(--u3)', borderLeft: '3px solid var(--alert)', background: 'var(--alert-soft)', color: 'var(--alert-ink)', fontWeight: 700 }"
        >章纲已更新，这一章的正文被标记为待调整。</p>
        <ol
          v-if="store.active?.outline.length"
          :style="{ margin: 0, padding: '0 0 0 22px', fontSize: 'var(--fs-md)', lineHeight: 2.1 }"
        >
          <li v-for="(o, i) in store.active.outline" :key="i">{{ o }}</li>
        </ol>
        <p v-else :style="{ color: 'var(--ink-3)' }">本章还没有章纲。</p>
        <p v-if="store.active?.outlineNote" :style="{ marginTop: 'var(--u5)', paddingTop: 'var(--u4)', borderTop: 'var(--hair) solid var(--line)', color: 'var(--ink-2)', lineHeight: 1.9 }">
          {{ store.active.outlineNote }}
        </p>
      </div>
    </main>

    <!-- 右：AI -->
    <aside class="wk-pane wk-pane-right" :data-collapsed="!shell.rightOpen" :aria-label="readOnly ? '灵感速记与候选预览' : 'AI 面板'">
      <button class="panel-mobile-close" type="button" :aria-label="readOnly ? '关闭速记与预览' : '关闭 AI 面板'" @click="shell.rightOpen = false">
        <AppIcon name="close" />
      </button>
      <AiSidePanel
        v-if="shell.rightOpen"
        ref="aiPanel"
        :online="online"
        :drafts-error="draftsError"
        @edit-outline="editChapterPlan"
        :inert="(!bodyReady || !!activeRecovery) && !readOnly"
        :generating="generating"
        :generation-disabled-reason="generationDisabledReason"
        :generation-error="generationError"
        :generation-error-code="generationErrorCode"
        :last-generation-options="lastGenerationOptions"
        :drafts="generationDrafts"
        :drafts-loading="draftsLoading"
        :accepting-draft="acceptingDraft"
        :review-workspace="reviewWorkspace"
        :review-anchor="reviewAnchor"
        :review-loading="reviewLoading"
        :review-busy="reviewBusy"
        :review-error="reviewError"
        :review-submit-disabled-reason="reviewSubmitDisabledReason"
        :mobile-read-only="smallScreen"
        :chapter-locked="teamReadOnly"
        :generation-restricted="!!store.project && !store.canGenerate"
        @generate="generate"
        @retry-generation="retryGeneration"
        @downgrade-generation="downgradeGeneration"
        @stop="stop"
        @insert-draft="insertGenerationDraft"
        @continue-draft="continueGenerationDraft"
        @reject-draft="rejectGenerationDraft"
        @refresh-drafts="loadGenerationDrafts"
        @refresh-reviews="loadReviews"
        @submit-review="submitReview"
        @add-review-comment="addReviewComment"
        @update-review-comment="updateReviewComment"
        @resolve-review-comment="resolveReviewComment"
        @decide-review="decideReview"
        @locate-review-comment="locateReviewComment"
        @locate-evidence="locateEvidence"
      />
      <button v-else class="wk-stub" type="button" :title="readOnly ? '打开灵感速记' : '展开 AI 面板'" @click="openPanel('right')">
        {{ readOnly ? '灵感速记' : 'AI 面板' }}
      </button>
    </aside>

    <CodexSuggestList />
    <ChapterVersionDrawer
      v-if="!readOnly && versionOpen && store.activeId"
      :chapter-id="store.activeId"
      :chapter-title="store.active?.title || '未命名章节'"
      :current-content="html"
      :restore-disabled-reason="restoreDisabledReason"
      :restoring="restoringVersion"
      :restore-error="restoreError"
      @close="versionOpen = false"
      @restore="restoreVersion"
    />
    <TextReplacementDrawer
      v-if="!readOnly && replacementOpen && store.project"
      :project-id="store.project.id"
      :active-chapter-id="store.activeId ?? undefined"
      :active-volume-id="store.active?.volumeId || undefined"
      :disabled-reason="replacementDisabledReason"
      @close="replacementOpen = false"
      @changed="refreshAfterReplacement"
      @locate="locateReplacement"
    />
  </div>
</template>

<style scoped>
.local-recovery {
  padding: 14px clamp(14px, 3vw, 32px);
  background: var(--alert-soft);
  border-bottom: var(--hair) solid var(--alert-line);
  font-size: var(--fs-sm);
  color: var(--ink-2);
}
.local-recovery header, .local-recovery footer { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.local-recovery header strong { color: var(--alert-ink); margin-right: auto; }
.local-recovery select { color: var(--ink); font: inherit; background: var(--panel); border: var(--hair) solid var(--line-strong); padding: 5px; max-width: 100%; }
.local-recovery footer span { margin-right: auto; }
.manuscript { background: var(--line); }
.manuscript[data-zen="true"] { gap: 0; }
.manuscript[data-zen="true"] > aside { visibility: hidden; }
.manuscript[data-zen="true"] .paper-bar { max-width: var(--prose-w); margin: auto; background: var(--paper); }
.manuscript[data-zen="true"] .paper-bar > .zen-toggle { display: inline-flex; }
.manuscript[data-zen="true"] .paper-panel-toggle { display: none; }
.wk-pane-paper { --gutter: clamp(20px, 3vw, 36px); container-type: inline-size; }
.paper-bar { background: var(--paper); gap: 12px; white-space: nowrap; }
.paper-bar .paper-stats { font-variant-numeric: tabular-nums; }
.paper-characters { color: var(--ink-3); }
@container (max-width: 680px) {
  .paper-bar .paper-characters { display: none; }
}
.paper-bar-tab { padding-inline: 4px; }
.paper-bar-tab[aria-selected="true"] { color: var(--primary); }
@media (max-width: 840px) {
  .paper-bar .panel-collapse { display: none; }
}
.chapter-heading, .chapter-end, .wk-pane-paper .prose, .wk-pane-paper .large-reader-body {
  width: 100%; max-width: var(--prose-w); margin-inline: auto; padding: 0 var(--gutter);
}
.chapter-heading { padding-top: clamp(26px, 5.5cqw, 48px); margin-bottom: 28px; }
.volume-title { display: flex; align-items: center; gap: 12px; color: var(--primary); font-size: 13px; font-weight: 550; }
.volume-title span { border-left: 1px solid var(--primary-line); padding-left: 12px; line-height: 1.2; }
.chapter-heading h1 { margin: 10px 0 0; font: 750 clamp(23px, 4.2cqw, 30px)/1.52 var(--font-prose); overflow-wrap: anywhere; }
.chapter-heading h1 span { margin-right: .65em; white-space: nowrap; }
.wk-pane-paper .prose :deep(.ProseMirror), .wk-pane-paper .large-reader-body {
  font: 440 18px/1.95 var(--font-prose);
  color: var(--ink);
  overflow-wrap: anywhere;
}
.wk-pane-paper .prose :deep(.ProseMirror p), .wk-pane-paper .large-reader-body p { margin: 0 0 .65em; line-break: strict; }
.chapter-end { margin-top: 36px; padding-bottom: 72px; }
.chapter-end nav { display: flex; justify-content: space-between; gap: 16px; margin-top: 24px; border-top: 1px solid var(--line); padding-top: 24px; }
.chapter-end button { display: flex; align-items: center; gap: 10px; border: none; padding: 0; min-width: 0; max-width: 48%; text-align: left; cursor: pointer; font-size: 13px; color: var(--ink-3); background: transparent; }
.chapter-end button:hover, .chapter-end button:hover strong { color: var(--primary); }
.chapter-end button:disabled { opacity: .6; cursor: wait; }
.chapter-end .next-chapter { margin-left: auto; text-align: right; }
.chapter-end nav svg { flex: none; }
.chapter-end nav span { min-width: 0; }
.chapter-end nav strong { display: block; font-size: 15px; color: var(--ink); margin-top: 4px; overflow-wrap: anywhere; }
@container (max-width: 620px) {
  .paper-bar { gap: 8px; padding: 0 10px; }
  .paper-bar .paper-read-time, .paper-bar .paper-divider { display: none; }
  .paper-bar-tab { padding: 0; }
}
@container (max-width: 475px) {
  .paper-bar { font-size: 12px; }
  .paper-bar .paper-stats { font-size: 11px; }
  .paper-bar .paper-save-state { display: none; }
  .chapter-heading { margin-bottom: 22px; }
  .wk-pane-paper .prose :deep(.ProseMirror), .wk-pane-paper .large-reader-body { font-size: 17px; }
}

.large-reader { min-height: 100%; }
.large-reader-nav { position: sticky; top: var(--row-h-md); z-index: 2; display: flex; align-items: center; justify-content: space-between; gap: var(--u3); min-height: 50px; padding: 8px var(--u4); border-bottom: var(--hair) solid var(--line); background: var(--panel); }
.large-reader-status { display: flex; align-items: baseline; gap: var(--u3); min-width: 0; font-size: var(--fs-xs); color: var(--ink-3); }
.large-reader-status strong { flex: none; color: var(--ink); font-size: var(--fs-sm); }
.large-reader-pages { display: flex; align-items: center; gap: 6px; flex: none; font: 500 var(--fs-xs)/1.2 var(--font-mono); color: var(--ink-2); }
.large-reader-pages button { display: grid; place-items: center; width: 28px; height: 28px; padding: 0; border: var(--hair) solid var(--line); border-radius: 3px; color: var(--ink-2); background: var(--paper); cursor: pointer; }
.large-reader-pages button:disabled { opacity: .35; cursor: default; }
.large-reader-pages button:focus-visible, .large-reader-pages input:focus-visible { outline: 2px solid var(--primary); outline-offset: 1px; }
.large-reader-pages input { width: 48px; height: 28px; padding: 0 3px; border: var(--hair) solid var(--line); border-radius: 3px; color: var(--ink); background: var(--paper); font: inherit; text-align: center; }
.large-reader-body { max-width: var(--prose-w); margin: 0 auto; padding: 40px var(--u6) 140px; color: var(--ink); font: 17.5px/2.14 var(--font-prose); overflow-wrap: anywhere; }
.large-reader-body p { margin: 0 0 1.05em; white-space: pre-wrap; }
@media (max-width: 700px) {
  .large-reader-nav { flex-wrap: wrap; padding: 8px var(--u3); }
  .large-reader-status { flex-wrap: wrap; gap: 2px 8px; }
  .large-reader-body { padding: 28px var(--u4) 90px; }
}
.paper-history-button {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  flex: none;
  padding: 0;
  color: var(--ink-3);
  background: transparent;
  border: var(--hair) solid transparent;
  border-radius: 4px;
  cursor: pointer;
}
.paper-history-button:hover { color: var(--ink); background: var(--panel-sunken); border-color: var(--line); }
.paper-history-button:focus-visible { outline: 2px solid var(--primary); outline-offset: 1px; }
.scene-context-strip { min-width: 0; display: grid; grid-template-columns: auto minmax(180px, 1fr) minmax(140px, .7fr) auto; align-items: stretch; border-bottom: var(--hair) solid var(--line-strong); background: var(--panel); box-shadow: inset 3px 0 0 var(--alert); }
.scene-context-index { display: grid; place-items: center; min-width: 58px; padding: 9px 10px; border-right: var(--hair) solid var(--line); color: var(--alert-ink); font: 700 10px/1 var(--font-mono); }
.scene-context-main, .scene-context-turn { min-width: 0; display: grid; align-content: center; gap: 3px; padding: 8px 12px; border-right: var(--hair) solid var(--line); }
.scene-context-main strong, .scene-context-turn strong { overflow: hidden; color: var(--ink); font-size: var(--fs-sm); text-overflow: ellipsis; white-space: nowrap; }
.scene-context-main span, .scene-context-turn span { overflow: hidden; color: var(--ink-3); font-size: var(--fs-xs); text-overflow: ellipsis; white-space: nowrap; }
.scene-context-turn span { color: var(--alert-ink); font: 700 9px/1.2 var(--font-mono); }
.scene-context-actions { display: flex; align-items: center; gap: 5px; padding: 7px 9px; }
.scene-context-actions > button:last-child { width: 26px; height: 26px; display: grid; place-items: center; padding: 0; border: 0; color: var(--ink-3); background: transparent; cursor: pointer; }
.scene-context-actions > button:focus-visible { outline: 2px solid var(--primary); outline-offset: 1px; }
.mobile-readonly-banner { min-height: 38px; display: flex; align-items: center; justify-content: space-between; gap: var(--u3); padding: 6px var(--u3); border-bottom: var(--hair) solid var(--primary-line); color: var(--ink-3); background: var(--primary-soft); font-size: var(--fs-xs); }
.mobile-readonly-banner strong { margin-right: 5px; color: var(--primary); }
.mobile-readonly-banner button { flex: none; min-height: 26px; padding: 0 8px; border: var(--hair) solid var(--primary); border-radius: 3px; color: var(--primary); background: transparent; font-size: var(--fs-xs); cursor: pointer; }
.mobile-readonly-banner button:hover { color: var(--paper); background: var(--primary); }
.workspace-action-error { display: flex; align-items: center; justify-content: space-between; gap: var(--u3); padding: 7px var(--u4); color: var(--alert-ink); background: var(--alert-soft); border-bottom: var(--hair) solid var(--alert-line); font-size: var(--fs-sm); line-height: 1.5; }
.workspace-action-error button { flex: none; padding: 2px 6px; color: var(--alert-ink); background: transparent; border: var(--hair) solid var(--alert); border-radius: 3px; font-size: var(--fs-xs); cursor: pointer; }
.workspace-loading { min-height: 38vh; display: flex; align-items: center; justify-content: center; gap: 12px; color: var(--ink-2); }
.workspace-loading strong { color: var(--ink); font-size: var(--fs-sm); }
.workspace-loading span { color: var(--ink-3); font-size: var(--fs-xs); }
.workspace-loading-mark { width: 15px; height: 15px; border: 2px solid var(--line-strong); border-top-color: var(--primary); border-radius: 50%; animation: workspace-loading-spin 720ms linear infinite; }
@keyframes workspace-loading-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .workspace-loading-mark { animation: none; } }
@media (max-width: 1100px) {
  .scene-context-strip { grid-template-columns: auto minmax(0, 1fr) auto; }
  .scene-context-turn { display: none; }
}
@media (max-width: 700px) {
  .scene-context-strip { grid-template-columns: auto minmax(0, 1fr); }
  .scene-context-actions { grid-column: 1 / -1; justify-content: flex-end; border-top: var(--hair) solid var(--line); }
}
:deep(.review-located-paragraph) {
  background: var(--alert-soft);
  box-shadow: -4px 0 0 var(--alert);
  transition: background 160ms ease, box-shadow 160ms ease;
}
:deep(.sentence-risk-located) {
  background: color-mix(in srgb, var(--accent) 10%, transparent);
  box-shadow: -4px 0 0 var(--accent);
  transition: background 180ms ease, box-shadow 180ms ease;
}
</style>
