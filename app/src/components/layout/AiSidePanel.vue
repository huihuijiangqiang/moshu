<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, useId, watch } from 'vue'
import { useRouter } from 'vue-router'
import { contentApi } from '@/api/content'
import { modelConfigApi } from '@/api/model-config'
import { ApiError, USE_MOCK } from '@/api/http'
import { getLoginId } from '@/api/session'
import { useProjectStore } from '@/stores/project'
import { codexEntrySearchText, useCodexStore } from '@/stores/codex'
import { useGuardStore } from '@/stores/guard'
import { useStylesStore } from '@/stores/styles'
import { CODEX_KIND_LABEL, type CodexEntry, type CodexStateHistoryItem, type ContextMode, type GenerationControls, type GuardIssue, type ProjectNote } from '@/types'
import { useProjectNavigation } from '@/composables/use-project-navigation'
import { bindingFromConfig, generationDraftApi, longGenerationApi, previewGeneration, validGenerationQuote, type GenerationPreview, type LongGenerationPlan } from '@/api/generation'
import GenerationCostDialog from '@/components/editor/GenerationCostDialog.vue'
import AppIcon from '@/components/ui/AppIcon.vue'
import ReviewPanel from '@/components/editor/ReviewPanel.vue'
import EvidenceChecks from '@/components/editor/EvidenceChecks.vue'
import ManuscriptCheck from '@/components/editor/ManuscriptCheck.vue'
import ProseControls from './ProseControls.vue'
import { chapterGuardState } from './chapter-guard-state'
import type { ChapterMode, ModelBinding, GenerationDraftDecision, GenerationDraftDetail, GenerationDraftSummary, ReviewAnchor, ReviewComment, ReviewRound, ReviewWorkspace } from '@/types'

/**
 * AI 面板。三件事按重要性排：能不能生成（章纲 + 参数）、
 * 生成会带什么进去（四层预算）、生成前有什么没解决（守卫提醒）。
 * 弹性预算必须逐层可见，作者应知道上下文被哪些材料占用。
 */
const props = withDefaults(defineProps<{
  online?: boolean
  generating?: boolean
  generationDisabledReason?: string
  generationError?: string
  generationErrorCode?: string
  lastGenerationOptions?: GenerationControls | null
  drafts?: GenerationDraftSummary[]
  draftsLoading?: boolean
  draftsError?: string | boolean
  acceptingDraft?: boolean
  reviewWorkspace?: ReviewWorkspace
  reviewAnchor?: ReviewAnchor
  reviewLoading?: boolean
  reviewBusy?: boolean
  reviewError?: string
  reviewSubmitDisabledReason?: string
  mobileReadOnly?: boolean
  chapterLocked?: boolean
  generationRestricted?: boolean
}>(), { online: true })
const emit = defineEmits<{
  editOutline: []
  generate: [options: GenerationControls]
  retryGeneration: []
  downgradeGeneration: []
  stop: []
  insertDraft: [draft: GenerationDraftDetail]
  continueDraft: [draft: GenerationDraftDetail, options: GenerationControls]
  rejectDraft: [id: string]
  refreshDrafts: []
  refreshReviews: []
  submitReview: [note: string]
  addReviewComment: [roundId: string, content: string]
  updateReviewComment: [roundId: string, comment: ReviewComment, content: string]
  resolveReviewComment: [roundId: string, comment: ReviewComment]
  decideReview: [round: ReviewRound, decision: 'approved' | 'changes_requested', note: string]
  locateReviewComment: [comment: ReviewComment]
  locateEvidence: [chapterId: string, bodyRev: number, paragraph: number]
}>()

const router = useRouter()
const project = useProjectStore()
const codex = useCodexStore()
const guard = useGuardStore()
const styles = useStylesStore()
const { toProject } = useProjectNavigation()

const contextBudget = ref<Awaited<ReturnType<typeof contentApi.getContextBudget>> | null>(null)
const budgetExpanded = ref(false)
let budgetRequest: AbortController | undefined
const tabLabels = { ai: 'AI', long: '长篇', drafts: '候选', refs: '资料', review: '审稿', notes: '笔记' }
type PanelTab = keyof typeof tabLabels
const tab = ref<PanelTab>('ai')
const tabsEl = ref<HTMLElement>()
const panelId = useId()
const outlineExpanded = ref(false)
const outlinePreview = computed(() => {
  const outline = project.active?.outline ?? []
  const items = outline.slice(0, 4).map(item => {
    const characters = Array.from(item)
    return characters.length > 42 ? characters.slice(0, 42).join('') + '…' : item
  })
  return { items, shortened: items.length < outline.length || items.some((item, i) => item !== outline[i]) }
})
const visibleOutline = computed(() => outlineExpanded.value ? project.active?.outline : outlinePreview.value.items)
const targetWords = ref(3000)
const stopAtParagraph = ref(false)
const resumeAtParagraph = ref(false)
const lengthUndo = ref<{ draftId: string; reviewVersion: number; ids: string[] } | null>(null)
const model = ref<'basic' | 'advanced'>('basic')
const contextMode = ref<ContextMode>('smart')
const chapterInstruction = ref('')
const chapterMode = ref<ChapterMode>('serial')
const chapterDialogue = ref<GenerationControls['dialogueDensity']>('mid')
const chapterUseStyle = ref(true)
const loadingContext = ref(false)
const contextError = ref('')
const selectedDraft = ref<GenerationDraftDetail | null>(null)
const segmentList = ref<HTMLElement>()
const additionalWords = ref(800)
const continuationNote = ref('')
const canContinueDraft = computed(() => {
  const draft = selectedDraft.value
  return draft?.status === 'failed' && !!draft.content.trim()
    && !props.mobileReadOnly && !props.generationRestricted && !props.chapterLocked
})
const validWordCount = computed(() => Number.isInteger(additionalWords.value)
  && additionalWords.value >= 200 && additionalWords.value <= 20000)
const draftDetailLoading = ref(false)
const draftDetailError = ref('')
const draftReviewBusy = ref(false)
const referenceScope = ref<'chapter' | 'all'>('chapter')
const referenceQuery = ref('')
const selectedReferenceId = ref<string | null>(null)
const referenceStates = ref<CodexStateHistoryItem[]>([])
const referenceStatesLoading = ref(false)
const referenceStatesError = ref('')
const previewOpen = ref(false)
const previewLoading = ref(false)
const checkingGeneration = ref(false)
const generationNotice = ref('')
const previewError = ref('')
const preview = ref<GenerationPreview | null>(null)
const previewOptionsKey = ref('')
const notes = ref<ProjectNote[]>([])
const noteDraft = ref('')
const notesLoading = ref(false)
const noteBusy = ref(false)
const noteError = ref('')
const longPlan = ref<LongGenerationPlan | null>(null)
const longTargetWords = ref(4800)
const longSegmentWords = ref(2400)
const longInstruction = ref('')
const longDialogue = ref<GenerationControls['dialogueDensity']>('mid')
const longUseStyle = ref(true)
const longPlanLoading = ref(false)
const longPlanBusy = ref(false)
const longSubmitting = ref(false)
const longPlanError = ref('')
const longModel = ref<'basic' | 'advanced'>('basic')
const longContextMode = ref<ContextMode>('smart')
const longAutoRun = ref(false)
const longCostDialog = ref<InstanceType<typeof GenerationCostDialog>>()
const longAllowed = computed(() => props.online && availableTabs.value.includes('long'))
let longPollTimer: number | null = null
let longAutoProvider: ModelBinding | undefined
let longAutoRateId: string | undefined
let longAutoBilling: GenerationControls['expectedBilling']
let longApprovedSegments: Map<string, number> | undefined
let longAutoLogin: string | null = null
let longScope = 0
let referenceStateRequest = 0
let previewRequest: AbortController | undefined
let previewTime = 0
let notesRequest = 0

const CONTEXT_MODES: ReadonlyArray<{ value: ContextMode; label: string; budget: number; title: string }> = [
  { value: 'smart', label: '智能', budget: 208000, title: '按作品长度与本章关联内容在 64k 至 208k 间弹性分配' },
  { value: 'fast', label: '快速', budget: 64000, title: '减少远距资料，优先保证生成速度' },
  { value: 'standard', label: '标准', budget: 128000, title: '兼顾最近正文、设定与历史摘要' },
  { value: 'deep', label: '深度', budget: 208000, title: '为长篇关键章节加载更多远距证据' }
]
const CONTEXT_MODE_BUDGET = Object.fromEntries(
  CONTEXT_MODES.map((item) => [item.value, item.budget])
) as Record<ContextMode, number>
const availableTabs = computed<PanelTab[]>(() => {
  if (props.chapterLocked) return props.mobileReadOnly ? ['notes'] : ['notes', 'refs']
  if (props.mobileReadOnly) return ['notes', 'drafts']
  if (props.generationRestricted) return ['drafts', 'refs', 'review', 'notes']
  return ['ai', 'long', 'drafts', 'refs', 'review', 'notes']
})
const tabCounts = computed<Partial<Record<PanelTab, number>>>(() => ({
  drafts: props.draftsLoading || props.draftsError ? undefined : props.drafts?.length,
  review: props.reviewLoading || props.reviewError ? undefined
    : props.reviewWorkspace?.rounds[0]?.comments.filter(item => item.status === 'open').length
}))

function openTab(target: PanelTab) {
  if (!availableTabs.value.includes(target)) return
  if (target !== 'ai') closePromptPreview()
  tab.value = target
  const pane = tabsEl.value?.closest<HTMLElement>('.wk-pane-right')
  if (pane) pane.scrollTop = 0
  void nextTick(() => tabsEl.value?.querySelector<HTMLButtonElement>('[aria-selected="true"]')?.focus({ preventScroll: true }))
}

function moveTab(event: KeyboardEvent) {
  const tabs = availableTabs.value
  const index = tabs.indexOf(tab.value)
  const next = {
    ArrowLeft: (index - 1 + tabs.length) % tabs.length,
    ArrowRight: (index + 1) % tabs.length,
    Home: 0,
    End: tabs.length - 1
  }[event.key]
  if (next === undefined) return
  event.preventDefault()
  openTab(tabs[next])
}

function locateEvidence(chapterId: string, bodyRev: number, paragraph: number) {
  emit('locateEvidence', chapterId, bodyRev, paragraph)
}

const reviewingDraft = computed(() => tab.value === 'drafts' && !!(selectedDraft.value || draftDetailLoading.value))
defineExpose({ openTab, openDraft, reviewingDraft, previewOpen, writingProvider })

watch(availableTabs, (tabs) => {
  if (!tabs.includes(tab.value)) {
    tab.value = tabs[0]!
    closePromptPreview()
  }
}, { immediate: true })

async function loadNotes() {
  const projectId = project.project?.id
  const requestId = ++notesRequest
  if (!projectId) {
    notes.value = []
    notesLoading.value = false
    noteError.value = ''
    return
  }
  notesLoading.value = true
  noteError.value = ''
  try {
    const result = await contentApi.listProjectNotes(projectId)
    if (requestId === notesRequest) notes.value = result
  } catch {
    if (requestId === notesRequest) noteError.value = '灵感速记加载失败，请稍后重试。'
  } finally {
    if (requestId === notesRequest) notesLoading.value = false
  }
}

const longNextSegment = computed(() => longPlan.value?.segments.find((segment) => segment.status === 'pending' || segment.status === 'failed') ?? null)
const longFailedNeedsReset = computed(() => {
  const segment = longNextSegment.value
  if (segment?.status !== 'failed') return false
  const length = segment.validation?.checks.find((check) => check.id === 'length')
  return Boolean(length && !length.ok && length.actual && length.target && length.actual > length.target)
})
const longRunning = computed(() => Boolean(longPlan.value?.segments.some((segment) => segment.status === 'running')))
const longSavedFailure = computed(() => longPlan.value?.segments.some(segment => segment.status === 'failed' && segment.generatedWords > 0))
const longPlanLocked = computed(() => longSavedFailure.value || Boolean(longPlan.value?.segments.some((segment) => ['running', 'ready', 'accepted'].includes(segment.status))))
const longReadyCount = computed(() => longPlan.value?.segments.filter((segment) => segment.status === 'ready').length ?? 0)
const longCompletedCount = computed(() => longPlan.value?.segments.filter((segment) => segment.status === 'ready' || segment.status === 'accepted').length ?? 0)
const longActiveCount = computed(() => longPlan.value?.segments.filter((segment) => segment.status !== 'skipped').length ?? 0)
const longProgressPercent = computed(() => longActiveCount.value ? Math.min(100, (longCompletedCount.value / longActiveCount.value) * 100) : 0)
const longComplete = computed(() => Boolean(longPlan.value && longActiveCount.value > 0 && longCompletedCount.value === longActiveCount.value))

function clearLongPoll() {
  if (longPollTimer !== null) {
    window.clearTimeout(longPollTimer)
    longPollTimer = null
  }
}

function resetLongScope() {
  ++longScope
  stopLongAutoRun()
  clearLongPoll()
  longPlanLoading.value = false
  longPlanBusy.value = false
  longSubmitting.value = false
  longPlan.value = null
  longPlanError.value = ''
}

function scheduleLongPoll() {
  clearLongPoll()
  if (!longRunning.value || !project.activeId) return
  longPollTimer = window.setTimeout(() => {
    longPollTimer = null
    void loadLongPlan()
  }, 4000)
}

async function loadLongPlan() {
  const chapterId = project.activeId
  const scope = longScope
  if (!chapterId || longPlanLoading.value || longPlanBusy.value) return
  longPlanLoading.value = true
  longPlanError.value = ''
  try {
    const plan = await longGenerationApi.getPlan(chapterId)
    if (scope !== longScope || chapterId !== project.activeId) return
    if (plan.chapterId !== chapterId) throw new Error('章节与分段计划不一致，请重新读取。')
    longPlan.value = plan
    if (typeof plan.targetWords === 'number') longTargetWords.value = plan.targetWords
    if (typeof plan.segmentWords === 'number') longSegmentWords.value = plan.segmentWords
  } catch (error) {
    if (scope !== longScope) return
    stopLongAutoRun()
    const message = error instanceof Error ? error.message : '长篇计划加载失败'
    if ((error instanceof ApiError && error.status === 404) || message === '404') longPlan.value = null
    else longPlanError.value = message
    return
  } finally {
    if (scope === longScope) {
      longPlanLoading.value = false
      scheduleLongPoll()
    }
  }
  if (longAutoRun.value) await pumpLongAutoRun()
}

// 切回同一章也属于新会话。已发出的操作留在原章节，不能替新章节下发下一段或切换面板。
async function updateLongPlan<T>(
  execute: (chapterId: string) => Promise<T>, apply: (result: T) => void, fallback: string
) {
  const chapterId = project.activeId
  const scope = longScope
  if (!chapterId || longPlanBusy.value || longPlanLoading.value) return
  if (longPlan.value && longPlan.value.chapterId !== chapterId) return
  longPlanBusy.value = true
  longPlanError.value = ''
  try {
    const result = await execute(chapterId)
    if (scope === longScope && chapterId === project.activeId) apply(result)
  } catch (error) {
    if (scope !== longScope) return
    stopLongAutoRun()
    longPlanError.value = conflictCode(error) === 'GENERATION_QUOTE_CHANGED'
      ? '平台费率已变化，已暂停连续生成。本段未扣积分，请核对用量与费用后继续。'
      : conflictCode(error) === 'SEGMENT_CHECKPOINT_CONFLICT'
        ? '分段进度已变化，已暂停生成。请刷新计划后重新确认。'
      : conflictCode(error) === 'SEGMENT_CONTENT_PROTECTED'
        ? '已有分段保存了文字，本次未更新计划。请刷新计划，先处理已保存的段落。'
      : modelChanged(error) ? refreshModelNotice()
      : error instanceof ApiError ? fallback : error instanceof Error ? error.message : fallback
  } finally {
    if (scope === longScope) {
      longPlanBusy.value = false
      scheduleLongPoll()
    }
  }
}

async function createLongPlan() {
  if (longPlanLocked.value) return
  await updateLongPlan(chapterId => longGenerationApi.createPlan({
    chapterId,
    targetWords: Math.max(800, Math.min(1_000_000, Math.round(longTargetWords.value))),
    segmentWords: Math.max(800, Math.min(32_000, Math.round(longSegmentWords.value))),
    scenePurposes: project.active?.outline ?? []
  }), plan => { longPlan.value = plan }, '长篇计划创建失败')
}

async function queueLongNext() {
  const segment = longNextSegment.value
  if (!segment || longRunning.value || !longAllowed.value) return
  if (longFailedNeedsReset.value) {
    longPlanError.value = '这段已超出计划字数，继续续写无法通过校验。请先清空失败候选并重写。'
    return
  }
  const scope = longScope
  const automatic = longAutoRun.value
  const expectedProvider = automatic ? longAutoProvider : writingProvider()
  if (!expectedProvider) {
    stopLongAutoRun()
    longPlanError.value = refreshModelNotice()
    return
  }
  const options = {
    model: longModel.value,
    contextMode: longContextMode.value,
    dialogueDensity: longDialogue.value ?? 'mid',
    useStyleProfile: longUseStyle.value,
    instruction: longInstruction.value.trim()
  }
  await updateLongPlan(async chapterId => {
    let provider = expectedProvider
    let billing = automatic ? longAutoBilling : undefined
    if (!automatic || !longApprovedSegments) {
      // Only pending checkpoints before the first failure belong to this approval.
      const eligible = new Map<string, number>()
      if (automatic) {
        for (const item of longPlan.value?.segments ?? []) {
          if (item.status === 'failed') break
          if (item.status === 'pending') eligible.set(item.id, item.revision)
        }
      }
      const approved = await longCostDialog.value?.confirm(
        { ...options, chapterId, targetWords: segment.targetWords, expectedProvider },
        undefined, { id: segment.id, revision: segment.revision, count: automatic ? eligible.size : 1 }
      )
      if (scope !== longScope || chapterId !== project.activeId) return
      if (!approved?.expectedProvider || !longAllowed.value || longNextSegment.value?.id !== segment.id ||
          (automatic && !longAutoRun.value)) {
        stopLongAutoRun()
        return
      }
      provider = approved.expectedProvider
      billing = approved.expectedBilling
      if (automatic) {
        longAutoProvider = provider
        longAutoBilling = billing
        longAutoRateId = billing?.rateId
        longApprovedSegments = eligible
      }
    }
    if (automatic) {
      if (longAutoLogin !== getLoginId() || longApprovedSegments?.get(segment.id) !== segment.revision) {
        stopLongAutoRun()
        longPlanError.value = '账号或分段进度已变化，已暂停连续生成。请重新确认剩余段落。'
        return
      }
      longApprovedSegments.delete(segment.id)
    }
    longSubmitting.value = true
    try {
      return await longGenerationApi.queueSegment(segment.id, {
        ...options, expectedProvider: provider, expectedRevision: segment.revision,
        expectedBilling: billing, expectedRateId: automatic ? longAutoRateId : billing?.rateId
      })
    } finally {
      if (scope === longScope) longSubmitting.value = false
    }
  }, queued => {
    if (!queued) return
    if (longAutoRun.value && !longAutoRateId && queued.rateId) longAutoRateId = queued.rateId
    if (longPlan.value) {
      longPlan.value = {
        ...longPlan.value,
        segments: longPlan.value.segments.map(item => item.id === queued.id ? { ...item, ...queued } : item)
      }
    }
  }, '长篇分段排队失败')
}

async function resetLongFailedSegment() {
  const segment = longNextSegment.value
  if (!segment || segment.status !== 'failed' || longPlanBusy.value) return
  if (!window.confirm(`清空第 ${segment.index + 1} 段的失败候选？已生成的 ${segment.generatedWords.toLocaleString()} 字将无法恢复。清空后不会自动生成。`)) return
  const scope = longScope
  await updateLongPlan(() => longGenerationApi.resetSegment(segment), () => {}, '重写准备失败，请刷新计划后重试')
  if (scope === longScope && !longPlanError.value) await loadLongPlan()
}

/** 只逐段下发，遇到失败的候选就暂停，交由作者决定。 */
async function pumpLongAutoRun() {
  if (!longAutoRun.value || !longPlan.value || longPlanBusy.value || longRunning.value) return
  const next = longNextSegment.value
  if (!next || next.status === 'failed') {
    stopLongAutoRun()
    return
  }
  await queueLongNext()
}

function startLongAutoRun() {
  if (!longAllowed.value || !longPlan.value || longRunning.value || !longNextSegment.value || longPlanBusy.value || longPlanLoading.value) return
  stopLongAutoRun()
  longAutoLogin = getLoginId()
  longAutoProvider = writingProvider()
  longAutoRun.value = true
  void pumpLongAutoRun()
}

function stopLongAutoRun() {
  longAutoRun.value = false
  longAutoLogin = null
  longAutoProvider = undefined
  longAutoRateId = undefined
  longAutoBilling = undefined
  longApprovedSegments = undefined
}

function toggleLongAutoRun() {
  if (longAutoRun.value) stopLongAutoRun()
  else startLongAutoRun()
}

async function mergeLongPlan() {
  if (!longReadyCount.value) return
  await updateLongPlan(chapterId => longGenerationApi.merge(chapterId), () => {
    selectedDraft.value = null
    emit('refreshDrafts')
    tab.value = 'drafts'
  }, '长篇候选合并失败')
}

watch(
  () => (props.drafts ?? []).map((draft) => draft.id),
  (ids) => {
    if (selectedDraft.value && !ids.includes(selectedDraft.value.id)) {
      selectedDraft.value = null
      draftDetailError.value = ''
    }
  },
)

watch(() => project.activeId, () => {
  resetLongScope()
  longInstruction.value = ''
  longTargetWords.value = 4800
  longSegmentWords.value = 2400
  if (tab.value === 'long') void loadLongPlan()
}, { flush: 'sync' })

watch(() => tab.value, (value) => {
  if (value === 'long') void loadLongPlan()
})

watch(longAllowed, allowed => {
  if (!allowed) resetLongScope()
  else if (tab.value === 'long') void loadLongPlan()
}, { flush: 'sync' })

onBeforeUnmount(() => {
  resetLongScope()
  closePromptPreview()
  cancelBudgetRequest()
})

watch(() => project.project?.id, () => void loadNotes(), { immediate: true })

async function createNote() {
  const projectId = project.project?.id
  const content = noteDraft.value.trim()
  if (!projectId || !content || noteBusy.value) return
  noteBusy.value = true
  noteError.value = ''
  try {
    const note = await contentApi.createProjectNote(projectId, content, project.activeId ?? undefined)
    if (project.project?.id === projectId) {
      notes.value.unshift(note)
      noteDraft.value = ''
    }
  } catch {
    if (project.project?.id === projectId) noteError.value = '灵感速记保存失败，请稍后重试。'
  } finally {
    noteBusy.value = false
  }
}

async function deleteNote(note: ProjectNote) {
  const projectId = project.project?.id
  if (!projectId || noteBusy.value) return
  noteBusy.value = true
  noteError.value = ''
  try {
    await contentApi.deleteProjectNote(projectId, note.id)
    if (project.project?.id === projectId) {
      notes.value = notes.value.filter((item) => item.id !== note.id)
    }
  } catch {
    if (project.project?.id === projectId) noteError.value = '灵感速记删除失败，请稍后重试。'
  } finally {
    noteBusy.value = false
  }
}

function noteTime(value: string) {
  return new Date(value).toLocaleString('zh-CN', {
    month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit'
  })
}

watch(() => project.project?.styleProfile, id => {
  if (id) void styles.load().catch(() => { /* 保留「已绑定风格档」的降级显示 */ })
}, { immediate: true })

function cancelBudgetRequest() {
  budgetRequest?.abort()
  budgetRequest = undefined
  loadingContext.value = false
}

// 装配会执行向量检索。仅在作者主动展开时请求，浏览章节和改稿不应触发。
async function loadBudget() {
  const projectId = project.project?.id
  const chapterId = project.activeId
  if (!projectId || !chapterId || tab.value !== 'ai' || props.mobileReadOnly ||
      loadingContext.value || previewLoading.value || contextBudget.value || currentPreview.value) return
  if (!props.online) {
    contextError.value = '当前离线，联网后可以重试。'
    return
  }
  const controller = new AbortController()
  budgetRequest = controller
  loadingContext.value = true
  contextError.value = ''
  try {
    const result = await contentApi.getContextBudget(projectId, chapterId, contextMode.value, controller.signal)
    if (!controller.signal.aborted) contextBudget.value = result
  } catch {
    if (!controller.signal.aborted) contextError.value = '未能读取本章参考资料，请稍后重试。'
  } finally {
    if (controller === budgetRequest) {
      budgetRequest = undefined
      loadingContext.value = false
    }
  }
}

function toggleBudget(event: Event) {
  budgetExpanded.value = (event.currentTarget as HTMLDetailsElement).open
  if (budgetExpanded.value) void loadBudget()
}

function generationOptions(): GenerationControls {
  return {
    targetWords: Math.max(200, Math.min(20000, Math.round(targetWords.value || 3000))),
    ...(stopAtParagraph.value && { stopAtParagraph: true }),
    model: model.value,
    useStyleProfile: chapterUseStyle.value,
    dialogueDensity: chapterDialogue.value,
    instruction: chapterInstruction.value.trim(),
    chapterMode: chapterMode.value,
    contextMode: contextMode.value
  }
}

function generationOptionsKey(options = generationOptions()) {
  const chapter = project.active
  return JSON.stringify({
    projectId: project.project?.id, chapterId: project.activeId, rev: chapter?.rev,
    outline: chapter?.outlineRevision, pov: chapter?.povRevision, style: project.project?.styleProfile, ...options
  })
}

const previewStale = computed(() => Boolean(preview.value && previewOptionsKey.value !== generationOptionsKey()))
const currentPreview = computed(() => previewStale.value ? null : preview.value)

watch(() => generationOptionsKey(), () => {
  generationNotice.value = ''
  cancelBudgetRequest()
  budgetExpanded.value = false
  contextBudget.value = null
  contextError.value = ''
  if (previewLoading.value) {
    if (checkingGeneration.value) generationNotice.value = '内容或参数已变化，已取消检查。请确认后重新生成。'
    cancelPreviewRequest()
    if (previewOpen.value) previewError.value = '本章内容或生成参数已变化，请重新检查。'
  }
})

watch(() => props.generationDisabledReason || !props.online || props.generating, blocked => {
  if (blocked && checkingGeneration.value) stopPreflight()
})

watch(tab, value => {
  if (value === 'ai') return
  budgetExpanded.value = false
  cancelBudgetRequest()
})

async function loadPromptPreview(showPanel: boolean): Promise<GenerationPreview | null> {
  if (!project.activeId || previewLoading.value || props.mobileReadOnly || tab.value !== 'ai') return null
  cancelBudgetRequest()
  contextError.value = ''
  const controller = new AbortController()
  previewRequest = controller
  const chapterId = project.activeId
  const options = generationOptions()
  const optionsKey = generationOptionsKey(options)
  if (showPanel) previewOpen.value = true
  generationNotice.value = ''
  checkingGeneration.value = !showPanel
  previewLoading.value = true
  previewError.value = ''
  try {
    const expectedProvider = writingProvider()
    const result = await previewGeneration({ chapterId, ...options, expectedProvider }, controller.signal)
    if (controller.signal.aborted || optionsKey !== generationOptionsKey()) return null
    const demonstration = USE_MOCK && result.projectId === 'mock-project' && !result.billing
    if (!demonstration && (result.chapterId !== chapterId || result.targetWords !== options.targetWords ||
        !validGenerationQuote(result, expectedProvider))) {
      preview.value = null
      previewOpen.value = true
      previewError.value = '未能核对本章模型和费用，请重新预览。未发起生成。'
      return null
    }
    preview.value = result
    previewOptionsKey.value = optionsKey
    previewTime = Date.now()
    if (!showPanel && !expectedProvider) {
      previewOpen.value = true
      generationNotice.value = '已读取模型和计费方式，请核对后再次点击生成。'
      return null
    }
    return result
  } catch (error) {
    if (!controller.signal.aborted) {
      preview.value = null
      previewError.value = modelChanged(error) ? refreshModelNotice()
        : error instanceof ApiError && error.status === 403
        ? '当前账号没有本章生成权限，请核对团队角色和章节分工。'
        : '本章检查未完成，没有发起正文生成。请检查网络后重试。'
      previewOpen.value = true
    }
    return null
  } finally {
    if (previewRequest === controller) {
      previewRequest = undefined
      checkingGeneration.value = false
      previewLoading.value = false
    }
  }
}

function platformQuote(result: GenerationPreview | null): GenerationControls['expectedBilling'] {
  const billing = result?.billing
  if (!result || !validGenerationQuote(result) || billing?.mode !== 'platform' || !billing.rateId) return
  return { mode: 'platform', rateId: billing.rateId, estimatedReservedCredits: billing.estimatedReservedCredits }
}

const visibleQuote = computed(() => platformQuote(currentPreview.value))

async function requestGeneration() {
  if (previewLoading.value || props.generating || props.generationDisabledReason || !props.online) return
  generationNotice.value = ''
  const previous = visibleQuote.value
  // 只复用刚展示的同章检查。生成端仍按最新内容装配并校验权限和预算后才预扣。
  const recent = previewOpen.value && Date.now() - previewTime < 30_000 ? currentPreview.value : null
  const result = recent ?? await loadPromptPreview(false)
  if (!result || props.generationDisabledReason || props.generating || !props.online) return
  if (result.preflight.blocking) {
    previewOpen.value = true
    return
  }
  const quote = platformQuote(result)
  if (quote && (!previous || previous.rateId !== quote.rateId ||
      previous.estimatedReservedCredits < quote.estimatedReservedCredits)) {
    generationNotice.value = previous
      ? '平台费率或预留积分已变化。请核对新费用后再确认，本次未扣积分。'
      : '请确认本次积分上限，未使用的积分会退回。'
    return
  }
  emit('generate', {
    ...generationOptions(), expectedProvider: result.provider, ...(quote && { expectedBilling: quote })
  })
}

async function downgradeGeneration() {
  if (!props.lastGenerationOptions?.expectedBilling) return emit('downgradeGeneration')
  model.value = 'basic'
  // 等待旧档位的检查失效，避免参数监听器取消刚发起的新预览。
  await nextTick()
  openPromptPreview()
}

function openPromptPreview() {
  void loadPromptPreview(true)
  void nextTick(() => {
    const pane = tabsEl.value?.closest<HTMLElement>('.wk-pane-right')
    if (pane) pane.scrollTop = 0
  })
}

function cancelPreviewRequest() {
  previewRequest?.abort()
  previewRequest = undefined
  checkingGeneration.value = false
  previewLoading.value = false
}

function stopPreflight() {
  closePromptPreview()
  generationNotice.value = '检查已取消，未提交正文生成。'
}

function closePromptPreview() {
  cancelPreviewRequest()
  previewOpen.value = false
}

const layers = computed(() => currentPreview.value?.layers.map(layer => ({
  key: layer.key, tokens: layer.tokens, detail: `${layer.items.length} 项`, label: LAYER_LABEL[layer.key] ?? layer.key
})) ?? contextBudget.value?.layers ?? [])
const total = computed(() => currentPreview.value?.tokenBudget.context ?? layers.value.reduce((s, l) => s + l.tokens, 0))
const contextBudgetLimit = computed(() => currentPreview.value?.tokenBudget.total ?? contextBudget.value?.contextBudget ?? CONTEXT_MODE_BUDGET[contextMode.value])
const over = computed(() => total.value > contextBudgetLimit.value)
const k = (n: number) => (n / 1000).toFixed(1) + 'k'
const layerShare = (tokens: number) => total.value ? Math.min(100, (tokens / total.value) * 100) : 0
const LAYER_LABEL: Record<string, string> = {
  resident: '常驻设定',
  retrieved: '本章相关设定',
  summary: '前情摘要',
  adjacent: '相邻章节原文'
}

const previewContextStats = computed(() => {
  if (!preview.value) return null
  const value = preview.value
  const stats = value.contextStats ?? value.context_stats
  return {
    mode: stats?.mode ?? value.tokenBudget.mode ?? contextMode.value,
    budget: stats?.budgetTokens ?? stats?.budget_tokens ?? value.tokenBudget.total,
    used: stats?.usedTokens ?? stats?.used_tokens ?? value.tokenBudget.context,
    modelWindow: stats?.modelWindowTokens ?? stats?.model_window_tokens ?? value.tokenBudget.modelWindow,
    reservedOutput: stats?.reservedOutputTokens ?? stats?.reserved_output_tokens ?? value.tokenBudget.reservedOutput,
    safetyMargin: stats?.safetyMarginTokens ?? value.tokenBudget.safetyMargin,
    usableContext: stats?.usableContextTokens ?? value.tokenBudget.usableContext
  }
})

const SKILL_LABELS: Record<string, string> = {
  'base.novel.zh': '中文小说', 'craft.dramatic-motion': '冲突与转折', 'task.chapter': '整章创作',
  'task.segment': '长篇分段', 'task.resume-chapter': '断点续写', 'task.continue': '续写',
  'task.aftermath': '事件余波', 'task.finale': '全书终章', 'task.expand': '扩写',
  'task.polish': '润色', 'task.rewrite-tone': '改写语气', 'task.author-style': '作者风格',
  'task.naturalize': '自然化改写', 'genre.female-lead': '女性角色', 'genre.science-fiction': '科幻',
  'genre.farming': '种田经营', 'genre.romance': '言情', 'genre.mystery': '悬疑',
  'genre.fantasy': '幻想冒险', 'genre.historical': '历史',
  'scene.political': '权谋', 'scene.relationship': '情感关系', 'scene.negotiation': '谈判',
  'scene.combat': '战斗', 'scene.business': '经营', 'scene.investigation': '调查', 'scene.general': '通用场景'
}

const distantSources = computed(() => {
  const layer = currentPreview.value?.layers.find(row => row.key === 'summary')
  // The server's item list is approximate after trimming. Link only sources
  // that can be checked against an intact layer and the current book's TOC.
  if (!layer?.tokens || layer.trimReason || currentPreview.value?.tokenBudget.trimmedLayers.includes('summary')) return []
  const current = project.active?.index ?? 0
  const earlier = new Map(project.chapters.filter(c => c.index < current).map(c => [c.id, c]))
  const groups = new Map<string, { id: string; title: string; index: number; count: number; local: number; revision?: number }>()
  for (const item of layer.items) {
    if (item.kind !== 'chapter_chunk' || typeof item.chapterId !== 'string') continue
    const chapter = earlier.get(item.chapterId)
    if (!chapter) continue
    const group = groups.get(chapter.id)
    const local = item.source === 'local_phrase' ? 1 : 0
    if (group) {
      group.count++
      group.local += local
    }
    else groups.set(chapter.id, {
      id: chapter.id, title: chapter.title, index: chapter.index, count: 1, local,
      revision: typeof item.bodyRev === 'number' ? item.bodyRev : undefined
    })
  }
  return [...groups.values()].sort((a, b) => a.index - b.index)
})

const previewLayers = computed(() => (preview.value?.layers ?? []).map(layer => {
  const trimmed = layer.trimReason || preview.value?.tokenBudget.trimmedLayers.includes(layer.key)
  // 裁剪后的条目清单是估算值，只以实际装配文本为准。
  const names = [...new Set(layer.items.map(item => item.name)
    .filter((name): name is string => typeof name === 'string' && !!name.trim()))]
  const sources = layer.key === 'summary' ? distantSources.value : []
  const summary = trimmed ? '已按预算裁剪，展开核对保留内容'
    : !layer.tokens ? '本次没有引用'
    : sources.length ? `含 ${sources.length} 章的 ${sources.reduce((count, source) => count + source.count, 0)} 段远距原文，展开核对来源`
    : names.length ? names.slice(0, 3).join('、') + (layer.items.length > 3 ? ` 等 ${layer.items.length} 项` : '')
    : `共 ${layer.items.length} 项`
  return { ...layer, label: layer.label ?? LAYER_LABEL[layer.key] ?? layer.key, summary, sources }
}))

const previewContextSections = computed(() => (preview.value?.sections ?? []).map((section, index) => ({
  key: section.key ?? `${section.source ?? section.label ?? 'section'}-${index}`,
  label: section.label ?? section.source ?? section.key ?? '上下文资料',
  source: section.source,
  included: section.includedTokens ?? section.included_tokens ?? 0,
  available: section.availableTokens ?? section.available_tokens,
  trimReason: section.trimReason ?? section.trim_reason
})))

function contextModeLabel(mode?: ContextMode) {
  return CONTEXT_MODES.find((item) => item.value === mode)?.label ?? '智能'
}

type ModelChoice =
  | { source: 'user'; model: string; binding: ModelBinding }
  | { source: 'platform' | 'loading' | 'unknown' | 'unavailable' }
const configuredModel = ref<ModelChoice>({ source: 'loading' })
const modelRefresh = ref(0)

function writingProvider(): ModelBinding | undefined {
  if (currentPreview.value) return currentPreview.value.provider
  const choice = configuredModel.value
  if (choice.source === 'user') return choice.binding
  if (choice.source === 'platform') return { source: 'platform', configId: null }
}

function conflictCode(error: unknown): string | undefined {
  if (!(error instanceof ApiError) || error.status !== 409) return
  try { return JSON.parse(error.message)?.detail?.code } catch { return undefined }
}

function modelChanged(error: unknown) {
  return conflictCode(error) === 'MODEL_CONFIG_CHANGED'
}

function segmentProblem(segment: LongGenerationPlan['segments'][number]) {
  if (segment.validation?.checks.some(check => check.id === 'length' && !check.ok)) return '字数未通过校验'
  switch (segment.errorCode) {
    case 'generation_quote_changed': return '费率变化或本段预留超出上限，本段未扣积分，请核对费用后再试'
    case 'model_config_changed': return '排队期间模型配置已变更，请确认后重试'
    case 'insufficient_credits': return '可用积分不足，本段未下发'
    case 'generation_access_revoked': return '已失去本章写作权限，生成已停止'
    case 'generation_preflight_blocked': return '上下文超出预算，请缩小范围后重试'
    case 'generation_preparation_failed': return '生成准备失败，请检查模型配置后重试'
    case 'stream_interrupted': return '生成中断，可从已保存的内容继续'
    case 'worker_dispatch_failed': return '分段暂时无法排队，请稍后重试'
    default: return '本段生成未完成，请检查已保存的内容后重试'
  }
}

function refreshModelNotice() {
  preview.value = null
  previewOptionsKey.value = ''
  configuredModel.value = { source: 'loading' }
  modelRefresh.value++
  return '需要重新确认模型和计费来源。已停止下发，请核对最新配置后再试。'
}

watch(() => props.generationErrorCode, code => {
  if (code === 'MODEL_CONFIG_CHANGED' || code === 'MODEL_CONFIG_UNAVAILABLE') refreshModelNotice()
  if (code === 'GENERATION_QUOTE_CHANGED') {
    closePromptPreview()
    preview.value = null
    previewOptionsKey.value = ''
    generationNotice.value = ''
  }
})
watch([() => availableTabs.value.includes('ai') && props.online, modelRefresh], async ([canGenerate], _, onCleanup) => {
  if (!canGenerate) return
  let active = true
  onCleanup(() => { active = false })
  try {
    const config = await modelConfigApi.get()
    if (!active) return
    const binding = bindingFromConfig(config)
    configuredModel.value = binding?.source === 'user'
      ? { source: 'user', model: config.model, binding }
      : { source: binding ? 'platform' : 'unavailable' }
  } catch {
    if (active) configuredModel.value = { source: 'unknown' }
  }
}, { immediate: true })
const personalModel = computed(() => {
  const checked = currentPreview.value
  if (checked) return checked.provider.source === 'user' ? checked.model.id : ''
  return configuredModel.value.source === 'user' ? configuredModel.value.model : ''
})
const modelLabel = computed(() => {
  if (personalModel.value) return '个人模型'
  if (!currentPreview.value) {
    if (configuredModel.value.source === 'unavailable') return '未连接模型'
    if (configuredModel.value.source === 'unknown') return '模型待确认'
    if (configuredModel.value.source === 'loading') return '读取模型中'
  }
  return model.value === 'advanced' ? '高级档' : '基础档'
})
function billingLabel(result: GenerationPreview) {
  if (result.provider.source === 'user') return '由服务商计费，站内不扣积分'
  const quote = platformQuote(result)
  if (quote) return `最多预留 ${quote.estimatedReservedCredits.toLocaleString()} 积分，按实际用量结算`
  const hold = result.billing?.estimatedReservedCredits
  return hold == null ? '按平台实际用量计费' : `预计预留 ${hold.toLocaleString()} 积分，按实际用量结算`
}
const goalLabel = computed(() => generationOptions().targetWords.toLocaleString('zh-CN'))
const guardState = computed(() => chapterGuardState(project.active, project.project?.id, guard, props.online))

const guardRows = computed(() => {
  if (!props.online || guard.loadedProjectId !== project.project?.id) return []
  const active = project.activeId
  const rank = (issue: GuardIssue) => (issue.chapterId === active ? 2 : 0) + (issue.severity === 'high' ? 1 : 0)
  return [...guard.open].sort((a, b) => rank(b) - rank(a)).slice(0, 3)
})

function openGuard(issue?: GuardIssue) {
  if (issue) guard.tab = issue.kind
  const query = issue?.chapterId ? { chapter: issue.chapterId } : {}
  router.push({ path: toProject('guard'), query })
}

const canRetryGeneration = computed(() => Boolean(props.generationError && props.lastGenerationOptions
  && props.generationErrorCode !== 'MODEL_CONFIG_CHANGED' && props.generationErrorCode !== 'GENERATION_QUOTE_CHANGED'))
const canDowngradeGeneration = computed(() => Boolean(
  canRetryGeneration.value && !personalModel.value && (
    props.lastGenerationOptions?.model === 'advanced'
    || (!props.lastGenerationOptions?.expectedBilling && (
      props.generationErrorCode === 'INSUFFICIENT_CREDITS' || props.generationErrorCode === 'insufficient_credits'
    ))
  )
))
const generationErrorLabel = computed(() => {
  switch (props.generationErrorCode) {
    case 'GENERATION_QUOTE_CHANGED':
      return '平台费用已变化'
    case 'MODEL_CONFIG_CHANGED':
      return '模型配置已变更'
    case 'MODEL_CONFIG_UNAVAILABLE':
      return '模型配置不可用'
    case 'AUTH_REQUIRED':
    case 'TOKEN_EXPIRED':
    case 'unauthorized':
      return '登录状态已失效'
    case 'INSUFFICIENT_CREDITS':
    case 'insufficient_credits':
      return '积分不足'
    case 'GENERATION_CONFLICT':
    case 'generation_conflict':
      return '版本冲突'
    case 'network_error':
      return '网络连接失败'
    default:
      return '生成未完成'
  }
})
const styleName = computed(() => {
  const id = project.project?.styleProfile
  return id ? styles.byId.get(id)?.name ?? '已绑定风格档' : undefined
})

/** 本章引用的设定：mock 下按章号反查 refChapters */
const refs = computed(() => {
  const idx = project.active?.index
  if (!idx) return []
  return codex.entries.filter((e) => e.refChapters.includes(idx))
})

const referenceRows = computed(() => {
  const query = referenceQuery.value.trim().toLowerCase()
  const pool = referenceScope.value === 'chapter' && !query ? refs.value : codex.entries
  return [...pool]
    .filter((entry) => entry.status === 'confirmed')
    .filter((entry) => !query || codexEntrySearchText(entry).includes(query))
    .sort((left, right) => Number(right.resident) - Number(left.resident) || right.refChapters.length - left.refChapters.length)
})

const selectedReference = computed(() => selectedReferenceId.value ? codex.byId.get(selectedReferenceId.value) ?? null : null)

const referenceFacts = computed(() => {
  const entry = selectedReference.value
  if (!entry) return []
  if (entry.kind !== 'character') return entry.facts ?? []
  return [
    { label: '当前状态', value: entry.character?.currentState },
    { label: '行动动机', value: entry.character?.motivation },
    { label: '能力', value: entry.character?.ability },
    { label: '能力边界', value: entry.character?.limitation },
    { label: '语言习惯', value: entry.character?.speech }
  ].filter((item): item is { label: string; value: string } => Boolean(item.value))
})

const effectiveReferenceStates = computed(() => {
  const targetIndex = project.active?.index ?? Number.MAX_SAFE_INTEGER
  const latest = new Map<string, CodexStateHistoryItem>()
  referenceStates.value
    .filter((item) => item.source === 'author' && item.chapterIndex <= targetIndex)
    .forEach((item) => {
      const previous = latest.get(item.stateKey)
      if (!previous || previous.chapterIndex <= item.chapterIndex) latest.set(item.stateKey, item)
    })
  return [...latest.values()].sort((left, right) => left.stateKey.localeCompare(right.stateKey))
})

watch(() => project.activeId, () => {
  ++referenceStateRequest
  chapterInstruction.value = ''
  chapterMode.value = 'serial'
  continuationNote.value = ''
  generationNotice.value = ''
  ++draftRequest
  draftDetailLoading.value = false
  closePromptPreview()
  outlineExpanded.value = false
  selectedDraft.value = null
  draftDetailError.value = ''
  selectedReferenceId.value = null
  referenceStates.value = []
  referenceStatesLoading.value = false
  preview.value = null
  previewOptionsKey.value = ''
  previewError.value = ''
})

watch(
  [selectedReferenceId, () => project.project?.id],
  async ([entryId, projectId]) => {
    const requestId = ++referenceStateRequest
    referenceStates.value = []
    referenceStatesError.value = ''
    if (!entryId || !projectId) {
      referenceStatesLoading.value = false
      return
    }
    referenceStatesLoading.value = true
    try {
      const result = await contentApi.listCodexStateHistory(projectId, entryId)
      if (requestId === referenceStateRequest) referenceStates.value = result
    } catch {
      if (requestId === referenceStateRequest) referenceStatesError.value = '当前状态加载失败。'
    } finally {
      if (requestId === referenceStateRequest) referenceStatesLoading.value = false
    }
  }
)

function openReference(entry: CodexEntry) {
  selectedReferenceId.value = entry.id
}

function openFullReference(entry: CodexEntry) {
  codex.kind = entry.kind
  codex.query = entry.name
  router.push(toProject('codex'))
}

let draftRequest = 0
const showPendingOnly = ref(false)
const reviewSegments = computed(() => {
  const segments = selectedDraft.value?.segments ?? []
  return showPendingOnly.value && !props.mobileReadOnly ? segments.filter(segment => segment.decision === 'pending') : segments
})

watch(() => selectedDraft.value?.review.pending, count => {
  if (!count) showPendingOnly.value = false
})

async function openDraft(draft: Pick<GenerationDraftSummary, 'id'>) {
  if (props.chapterLocked) return
  const sequence = ++draftRequest
  const chapter = project.activeId
  openTab('drafts')
  showPendingOnly.value = false
  selectedDraft.value = null
  draftDetailLoading.value = true
  draftDetailError.value = ''
  try {
    const data = await generationDraftApi.get(draft.id)
    if (sequence !== draftRequest || project.activeId !== chapter) return
    if (data.chapterId !== chapter || data.id !== draft.id || data.projectId !== project.loadedProjectId) {
      draftDetailError.value = '这份候选不属于当前章节。'
      return
    }
    if (data.status === 'accepted' || data.status === 'rejected') {
      draftDetailError.value = data.status === 'accepted' ? '这份候选已经采纳，请核对当前正文。' : '这份候选已经舍弃。'
      return
    }
    selectedDraft.value = data
    const original = data.requestSummary
    lengthUndo.value = null
    resumeAtParagraph.value = !!original.stopAtParagraph
    const remaining = (original.targetWords ?? 0) + (original.prefixWords ?? 0) - data.generatedWords
    additionalWords.value = remaining > 0 ? Math.min(20000, Math.max(200, remaining)) : 800
    continuationNote.value = original.instruction ?? ''
    // An interrupted draft opens at the saved seam. Normal reviews start at the top.
    if (canContinueDraft.value) {
      await nextTick()
      const list = segmentList.value
      if (list && sequence === draftRequest) list.scrollTop = list.scrollHeight
    }
  } catch {
    if (sequence === draftRequest) draftDetailError.value = '候选内容加载失败，请刷新列表重试。'
  } finally {
    if (sequence === draftRequest) draftDetailLoading.value = false
  }
}

function resumeDraft() {
  const draft = selectedDraft.value
  if (!draft || !canContinueDraft.value || !validWordCount.value || props.generating || draftReviewBusy.value) return
  const original = draft.requestSummary
  const expectedProvider = writingProvider()
  if (!expectedProvider) {
    draftDetailError.value = refreshModelNotice()
    return
  }
  emit('continueDraft', draft, {
    expectedProvider,
    targetWords: additionalWords.value,
    ...(draft.kind === 'chapter' && resumeAtParagraph.value && { stopAtParagraph: true }),
    instruction: continuationNote.value.trim(),
    model: original.model ?? 'basic',
    modelId: original.modelId ?? undefined,
    contextMode: original.contextMode ?? 'smart',
    dialogueDensity: original.dialogueDensity ?? 'mid',
    useStyleProfile: original.useStyleProfile ?? true
  })
}

function draftLabel(draft: GenerationDraftSummary) {
  if (draft.requestSummary.continuationOfDraftId) return draft.kind === 'chapter' ? '整章续写' : '行内续写'
  if (draft.requestSummary.action) return draft.requestSummary.action
  return draft.kind === 'chapter' ? '整章生成' : '行内生成'
}

function draftTime(value: string) {
  return new Date(value).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

function rejectSelected() {
  if (props.mobileReadOnly || !selectedDraft.value) return
  emit('rejectDraft', selectedDraft.value.id)
  selectedDraft.value = null
}

const acceptedDraftContent = computed(() => selectedDraft.value?.segments
  .filter((segment) => segment.decision === 'accepted')
  .map((segment) => segment.text)
  .join('\n') ?? '')

const selectedDraftWarnings = computed(() => selectedDraft.value?.coverage?.checks.filter(
  (check) => !check.id.startsWith('continuity.') && check.checkType === 'quality'
    && check.severity === 'warning' && ['attention', 'author_review'].includes(check.status)
) ?? [])

async function locateCandidateParagraph(number: number) {
  const draft = selectedDraft.value
  const target = draft?.segments.filter(row => row.decision !== 'rejected')[number - 1]
  if (!target) return
  showPendingOnly.value = false
  await nextTick()
  if (draft !== selectedDraft.value) return
  const node = Array.from(segmentList.value?.querySelectorAll<HTMLElement>('[data-segment-id]') ?? [])
    .find(element => element.dataset.segmentId === target.id)
  node?.focus({ preventScroll: true })
  node?.scrollIntoView({ block: 'center' })
}

// The API deliberately bounds one review request so an accidental click on
// a million-character candidate cannot create an oversized JSON payload. A
// long segment can contain well over 500 paragraphs, so bulk review must be
// sent as versioned batches and each response becomes the base for the next.
const DRAFT_REVIEW_BATCH_SIZE = 400

async function decideDraftSegments(segmentIds: string[], decision: GenerationDraftDecision) {
  const draft = selectedDraft.value
  if (props.mobileReadOnly || !draft || draftReviewBusy.value || props.acceptingDraft || draft.status === 'streaming' || !segmentIds.length) return
  const sequence = draftRequest
  draftReviewBusy.value = true
  draftDetailError.value = ''
  try {
    const uniqueIds = [...new Set(segmentIds)]
    for (let start = 0; start < uniqueIds.length; start += DRAFT_REVIEW_BATCH_SIZE) {
      const current = selectedDraft.value
      if (sequence !== draftRequest || current?.id !== draft.id) break
      const batch = uniqueIds.slice(start, start + DRAFT_REVIEW_BATCH_SIZE)
      const reviewed = await generationDraftApi.review(
        current.id,
        batch,
        decision,
        current.reviewVersion,
      )
      if (sequence === draftRequest && selectedDraft.value?.id === draft.id) selectedDraft.value = reviewed
    }
  } catch {
    if (sequence !== draftRequest || selectedDraft.value?.id !== draft.id) return
    draftDetailError.value = '审阅未能保存，请核对最新段落后再试。'
    try {
      const latest = await generationDraftApi.get(draft.id)
      if (sequence === draftRequest && selectedDraft.value?.id === draft.id) selectedDraft.value = latest
    } catch {
      // 保留原稿，避免二次加载失败让作者失去当前阅读位置。
    }
  } finally {
    draftReviewBusy.value = false
  }
}

async function setLengthBoundary() {
  const draft = selectedDraft.value
  const proposal = draft?.length?.suggestion
  if (!draft || !proposal || draftReviewBusy.value) return
  const index = draft.segments.findIndex(segment => segment.id === proposal.throughId)
  if (index < 0) return
  const items = draft.segments.slice(index + 1).filter(segment => segment.decision !== 'rejected')
  if (!items.length || items.length !== proposal.remaining || items.some(row => row.decision !== 'pending')) return
  const ids = items.map(item => item.id)
  await decideDraftSegments(ids, 'rejected')
  const current = selectedDraft.value
  if (current?.id === draft.id && !draftDetailError.value
      && current.reviewVersion === draft.reviewVersion + Math.ceil(ids.length / DRAFT_REVIEW_BATCH_SIZE)) {
    lengthUndo.value = { draftId: current.id, reviewVersion: current.reviewVersion, ids }
  }
}

async function undoLengthBoundary() {
  const change = lengthUndo.value
  const draft = selectedDraft.value
  if (!change || !draft || draft.id !== change.draftId || draft.reviewVersion !== change.reviewVersion) return
  await decideDraftSegments(change.ids, 'pending')
  lengthUndo.value = null
}

function decideAllDraftSegments(decision: Exclude<GenerationDraftDecision, 'pending'>) {
  // 批量操作只处理待定段落，不推翻已经做出的逐段决定。
  const ids = selectedDraft.value?.segments.filter(segment => segment.decision === 'pending').map(segment => segment.id) ?? []
  void decideDraftSegments(ids, decision)
}

function insertReviewedDraft() {
  const draft = selectedDraft.value
  if (props.mobileReadOnly || !draft || draft.review.pending > 0 || !acceptedDraftContent.value) return
  emit('insertDraft', { ...draft, content: acceptedDraftContent.value })
}

function forwardReviewComment(roundId: string, content: string) {
  emit('addReviewComment', roundId, content)
}

function forwardReviewCommentUpdate(roundId: string, comment: ReviewComment, content: string) {
  emit('updateReviewComment', roundId, comment, content)
}

function forwardReviewCommentResolution(roundId: string, comment: ReviewComment) {
  emit('resolveReviewComment', roundId, comment)
}

function forwardReviewDecision(round: ReviewRound, decision: 'approved' | 'changes_requested', note: string) {
  emit('decideReview', round, decision, note)
}
</script>

<template>
  <div class="assistant-pane">
    <GenerationCostDialog ref="longCostDialog" :chapter-id="project.activeId" :online="longAllowed" />
    <div ref="tabsEl" class="wk-tabs assistant-tabs" role="tablist" aria-label="写作助手" @keydown="moveTab">
      <button
        v-for="t in availableTabs"
        :key="t"
        :id="`${panelId}-${t}`"
        :aria-controls="panelId"
        :tabindex="tab === t ? 0 : -1"
        class="wk-tab"
        type="button"
        role="tab"
        :aria-selected="tab === t"
        @click="openTab(t)"
      >
        {{ tabLabels[t] }}
        <span v-if="tabCounts[t]" class="assistant-count" :title="`${tabCounts[t]} 条`">{{ (tabCounts[t] ?? 0) > 9 ? '9+' : tabCounts[t] }}</span>
      </button>
    </div>

    <div :id="panelId" role="tabpanel" :aria-labelledby="`${panelId}-${tab}`">
    <div v-if="previewOpen && tab === 'ai'" class="prompt-preview" role="region" aria-label="生成提示词预览">
      <div class="prompt-preview-head">
        <div>
          <div class="wk-label">生成前检查</div>
          <h2>本次提示词</h2>
        </div>
        <button class="prompt-preview-close" type="button" aria-label="关闭提示词预览" @click="closePromptPreview"><AppIcon name="close" :size="15" /></button>
      </div>

      <p v-if="previewLoading" class="prompt-preview-state" role="status">正在查找相关设定和前文，不生成正文、不扣写作积分…</p>
      <div v-else-if="previewError" class="prompt-preview-state prompt-preview-error" role="alert">
        <p>{{ previewError }}</p>
        <button class="wk-btn wk-btn-xs" type="button" @click="openPromptPreview">重新检查</button>
      </div>
      <template v-else-if="preview">
        <div v-if="previewStale" class="prompt-preview-stale" role="status">
          <span>本章内容或生成参数已变化，请重新检查。</span>
          <button class="wk-btn wk-btn-xs" type="button" @click="openPromptPreview">按当前参数刷新</button>
        </div>
        <div class="prompt-preview-summary">
          <span>{{ preview.chapterTitle }}</span>
          <span>目标 {{ preview.targetWords.toLocaleString() }} 字</span>
        </div>
        <p class="model-billing">{{ preview.model.id }} · {{ billingLabel(preview) }}</p>

        <section class="prompt-preview-section" aria-labelledby="preflight-title">
          <div class="wk-label" id="preflight-title">写作前检查</div>
          <p v-if="preview.preflight.blocking" class="prompt-preview-note prompt-preview-warning">提示词超过硬预算，请缩小上下文范围后重试。</p>
          <p v-else-if="preview.preflight.promptTokens > preview.preflight.budget" class="prompt-preview-note prompt-preview-warning">提示词已占用安全余量，建议缩小上下文范围。</p>
          <p v-else-if="!preview.preflight.warningCount" class="prompt-preview-note">本次提示词在预算内。</p>
          <details v-if="preview.preflight.checks.length" class="prompt-layer" :open="preview.preflight.blocking || preview.preflight.checks.length <= 3">
            <summary>{{ preview.preflight.warningCount ? `有 ${preview.preflight.warningCount} 项需要复核` : '查看检查项' }}<AppIcon name="chevron" :size="14" /></summary>
            <ul class="prompt-preview-checks">
              <li v-for="check in preview.preflight.checks" :key="check.id" :title="check.id">{{ check.message }}</li>
            </ul>
          </details>
        </section>

        <section class="prompt-preview-section">
          <div class="wk-label">本章参考</div>
          <EvidenceChecks v-if="preview.coverage?.checks" :checks="preview.coverage.checks" mode="prompt" />
          <details v-if="preview.handoffItems?.length" class="prompt-layer">
            <summary>
              <span class="prompt-reference">
                <span>前情出处 <small>{{ preview.handoffTokens?.toLocaleString() }} tokens</small></span>
                <span>{{ preview.handoffItems[0].handoffState === 'ready' ? '上一章检查已完成' : '上一章检查未完成，已引用正文' }}</span>
              </span>
              <AppIcon name="chevron" :size="14" />
            </summary>
            <div v-for="source in preview.handoffItems" :key="source.id" class="handoff-source">
              <RouterLink v-if="source.chapterId" target="_blank" rel="noopener"
                :to="{ path: toProject('write'), query: { chapter: source.chapterId } }">{{ source.name }} ↗</RouterLink>
              <p>{{ source.quote }}</p>
            </div>
          </details>
          <details v-for="layer in previewLayers" :key="layer.key" class="prompt-layer">
            <summary>
              <span class="prompt-reference">
                <span>{{ layer.label }} <small>{{ layer.tokens.toLocaleString() }} tokens</small></span>
                <span>{{ layer.summary }}</span>
              </span>
              <AppIcon name="chevron" :size="14" />
            </summary>
            <nav v-if="layer.sources.length" class="prompt-sources" aria-label="远距原文来源">
              <p>在新标签页核对章节当前正文</p>
              <RouterLink
                v-for="source in layer.sources" :key="source.id" target="_blank" rel="noopener"
                :to="{ path: toProject('write'), query: { chapter: source.id } }"
                :title="source.title + (source.revision ? ` · 引用正文第 ${source.revision} 版` : '')"
              >第 {{ source.index }} 章 · {{ source.count }} 段{{ source.local ? (source.local === source.count ? ' · 字词匹配' : ` · 含 ${source.local} 段字词匹配`) : '' }}</RouterLink>
            </nav>
            <pre>{{ layer.content || '（这一层为空）' }}</pre>
          </details>
          <p v-if="preview.tokenBudget.trimmedLayers.length" class="prompt-preview-note prompt-preview-warning">
            已按预算裁剪：{{ preview.tokenBudget.trimmedLayers.map(key => LAYER_LABEL[key] ?? key).join('、') }}
          </p>
        </section>

        <section class="prompt-preview-section">
          <div class="wk-label">写作技能 · {{ preview.skills.length }}</div>
          <div class="prompt-skill-list">
            <span v-for="skill in preview.skills" :key="skill.id" class="prompt-skill" :title="`${skill.id} · ${skill.version}`">
              {{ SKILL_LABELS[skill.id] ?? skill.id }}
            </span>
          </div>
        </section>

        <section v-if="previewContextStats" class="prompt-preview-section context-stats" aria-label="上下文用量">
          <div class="row-between">
            <div class="wk-label">上下文用量 · {{ contextModeLabel(previewContextStats.mode) }}</div>
            <span class="prompt-preview-metric">
              {{ previewContextStats.used.toLocaleString() }} / {{ previewContextStats.budget.toLocaleString() }}
            </span>
          </div>
          <div class="context-stat-grid">
            <span v-if="previewContextStats.modelWindow"><small>模型窗口</small>{{ k(previewContextStats.modelWindow) }}</span>
            <span v-if="previewContextStats.reservedOutput"><small>输出预留</small>{{ k(previewContextStats.reservedOutput) }}</span>
            <span v-if="previewContextStats.safetyMargin"><small>安全余量</small>{{ k(previewContextStats.safetyMargin) }}</span>
            <span v-if="previewContextStats.usableContext"><small>可用上限</small>{{ k(previewContextStats.usableContext) }}</span>
          </div>
          <div v-if="previewContextSections.length" class="context-section-list">
            <div v-for="section in previewContextSections" :key="section.key" class="context-section-row">
              <span><strong>{{ section.label }}</strong><small v-if="section.source">{{ section.source }}</small></span>
              <span>{{ section.included.toLocaleString() }}<template v-if="section.available !== undefined"> / {{ section.available.toLocaleString() }}</template></span>
              <p v-if="section.trimReason">{{ section.trimReason }}</p>
            </div>
          </div>
        </section>

        <section class="prompt-preview-section">
          <div class="wk-label">完整提示词</div>
          <p class="prompt-preview-note">
            {{ preview.provider.source === 'user' ? '自带模型' : '平台模型' }} · {{ preview.model.id }} · {{ preview.tokenBudget.prompt.toLocaleString() }} tokens
          </p>
          <details v-for="message in preview.messages" :key="message.role" class="prompt-message" :open="message.role === 'user'">
            <summary>{{ message.role === 'system' ? '写作规则' : '本章任务' }}<AppIcon name="chevron" :size="14" /></summary>
            <pre>{{ message.content }}</pre>
          </details>
        </section>
      </template>
    </div>

    <template v-if="tab === 'ai'">
      <section class="assistant-section assistant-plan" aria-label="本章章纲">
        <header class="assistant-heading">
          <h2>本章章纲</h2>
          <button class="assistant-link" type="button" :disabled="!project.active" @click="emit('editOutline')">
            <AppIcon name="edit" :size="14" />{{ project.active?.outline.length ? '修改章纲' : '编写章纲' }}
          </button>
        </header>
        <p v-if="project.active?.bodyNeedsRevision" class="assistant-warning">章纲已更新，正文待调整。</p>
        <ol v-if="visibleOutline?.length" class="plan-beats">
          <li v-for="(beat, i) in visibleOutline" :key="i">
            <span aria-hidden="true">{{ i + 1 }}</span><span>{{ beat }}</span>
          </li>
        </ol>
        <p v-else class="assistant-empty">写下本章要发生的事，动笔时可以随时对照。</p>
        <button
          v-if="outlinePreview.shortened"
          class="assistant-link plan-expand" type="button" :aria-expanded="outlineExpanded"
          @click="outlineExpanded = !outlineExpanded"
        >
          {{ outlineExpanded ? '收起章纲' : '展开完整章纲' }}
          <AppIcon name="chevron" :size="13" />
        </button>
        <ManuscriptCheck
          v-if="project.active && !props.chapterLocked"
          :chapter-id="project.active.id" :revision="project.active.rev"
          :outline="project.active.outline" :outline-revision="project.active.outlineRevision" :online="props.online"
          @locate="locateEvidence"
        />
      </section>

      <section class="assistant-section assistant-generation" aria-label="AI 助手">
        <header class="assistant-heading">
          <h2>AI 助手</h2>
          <button
            v-if="!props.generating" class="assistant-link" type="button" :disabled="previewLoading || !project.active || !props.online"
            @click="openPromptPreview"
          >预览提示词</button>
        </header>
        <details class="assistant-details generation-settings">
          <summary>
            <span>生成参数</span>
            <span class="assistant-metric">{{ modelLabel }} · {{ goalLabel }} 字</span>
            <AppIcon name="chevron" :size="13" />
          </summary>
          <div class="generation-fields">
            <div v-if="personalModel" class="personal-model"><span>个人模型</span><strong :title="personalModel">{{ personalModel }}</strong></div>
            <label v-else>模型档位
              <select v-model="model" class="wk-input" :disabled="props.generating">
                <option value="basic">基础档</option>
                <option value="advanced">高级档</option>
              </select>
            </label>
            <label>目标字数
              <input v-model.number="targetWords" class="wk-input" type="number" min="200" max="20000" step="100" :disabled="props.generating">
            </label>
            <div class="context-mode-field">
              <span>上下文范围</span>
              <div class="context-mode-control" role="radiogroup" aria-label="上下文范围">
                <button
                  v-for="item in CONTEXT_MODES" :key="item.value" type="button" role="radio"
                  :aria-checked="contextMode === item.value" :title="item.title" :disabled="props.generating" @click="contextMode = item.value"
                >{{ item.label }}</button>
              </div>
            </div>
            <label class="chapter-mode">
              <span>章节作用</span>
              <select v-model="chapterMode" class="wk-input" :disabled="props.generating">
                <option value="serial">推进剧情</option>
                <option value="aftermath">事件余波</option>
                <option value="finale">全书终章</option>
              </select>
              <small v-if="chapterMode !== 'serial'">{{ chapterMode === 'finale'
                ? '收束全书的核心问题和人物关系，不再要求下章悬念。'
                : '让人物消化上次选择的后果，允许放慢节奏。' }}</small>
            </label>
            <ProseControls
              v-model:dialogue="chapterDialogue" v-model:use-style="chapterUseStyle"
              v-model:instruction="chapterInstruction" scope="chapter"
              :style-name="styleName" :disabled="props.generating"
            />
          </div>
        </details>
        <label class="length-toggle">
          <input v-model="stopAtParagraph" type="checkbox" :disabled="props.generating">
          达到 {{ goalLabel }} 字后在段末停笔
        </label>
        <p v-if="stopAtParagraph" class="model-billing">不计标点。停笔后请审阅结尾，已收到的文字全部保留。服务商可能继续计费。</p>
        <p v-if="currentPreview || personalModel" class="model-billing">
          {{ currentPreview ? billingLabel(currentPreview) : '由服务商计费，站内不扣积分' }}
        </p>
        <p v-else-if="configuredModel.source === 'unavailable'" class="model-billing">请先在账户中连接模型。</p>
        <p v-else-if="configuredModel.source === 'unknown'" class="model-billing">无法读取配置，请先预览确认计费方式。</p>
        <button
          v-if="props.generating" class="wk-btn wk-btn-block" type="button" @click="emit('stop')"
        >停止生成</button>
        <div v-else-if="checkingGeneration" class="preflight-progress">
          <span role="status">正在检查本章，尚未生成正文</span>
          <button class="wk-btn wk-btn-xs" type="button" @click="stopPreflight">取消检查</button>
        </div>
        <button
          v-else class="wk-btn wk-btn-block" type="button" data-primary="true"
          :disabled="previewLoading || !project.active || !props.online || !!props.generationDisabledReason" @click="requestGeneration"
        >{{ previewLoading ? '正在预览提示词…' : visibleQuote
          ? `确认生成 · 最多 ${visibleQuote.estimatedReservedCredits.toLocaleString()} 积分` : '按章纲生成整章' }}</button>
        <p v-if="!props.generating && (props.generationDisabledReason || generationNotice)" class="prompt-preview-note" role="status">
          {{ props.generationDisabledReason || generationNotice }}
        </p>
        <div v-if="props.generationError" class="generation-recovery" role="alert">
          <div class="generation-recovery-title">
            <strong>{{ generationErrorLabel }}</strong>
          </div>
          <p>{{ props.generationError }}</p>
          <div class="generation-recovery-actions">
            <button v-if="props.generationErrorCode === 'GENERATION_QUOTE_CHANGED'"
              class="wk-btn wk-btn-xs" type="button" :disabled="props.generating || previewLoading || !props.online"
              @click="openPromptPreview"
            >重新预览费用</button>
            <button
              v-if="canRetryGeneration"
              class="wk-btn wk-btn-xs"
              type="button"
              :disabled="props.generating || previewLoading || !!props.generationDisabledReason"
              @click="emit('retryGeneration')"
            >重试</button>
            <button
              v-if="canDowngradeGeneration"
              class="wk-btn wk-btn-xs"
              type="button"
              :disabled="props.generating || previewLoading || !!props.generationDisabledReason"
              data-primary="true"
              @click="downgradeGeneration"
            >{{ props.lastGenerationOptions?.expectedBilling ? '预览基础档费用' : '切换基础档重试' }}</button>
            <button class="wk-btn wk-btn-xs" type="button" @click="openTab('drafts')">
              查看已保留片段
            </button>
          </div>
          <small>失败内容会保留在“候选”中，确认后再放入正文。</small>
        </div>
      </section>

      <details class="assistant-section assistant-details context-budget" :open="budgetExpanded" @toggle="toggleBudget">
        <summary>
          <span>上下文预算 · {{ contextModeLabel(contextMode) }}</span>
          <span v-if="loadingContext || previewLoading" class="assistant-metric">装配中…</span>
          <span v-else-if="contextError" class="assistant-warning">读取失败</span>
          <span v-else-if="!currentPreview && !contextBudget" class="assistant-metric">展开查看</span>
          <span v-else class="assistant-metric" :class="{ 'assistant-warning': over }">{{ k(total) }} / {{ k(contextBudgetLimit) }}</span>
          <AppIcon name="chevron" :size="13" />
        </summary>
        <p v-if="contextError" class="assistant-warning">{{ contextError }}</p>
        <button
          v-if="!loadingContext && !previewLoading && !currentPreview && !contextBudget"
          class="assistant-link" type="button" @click="loadBudget"
        >{{ contextError ? '重试' : '查看预算' }}</button>
        <div v-for="layer in layers" :key="layer.key" class="budget-layer">
          <div class="row-between">
            <span :title="layer.detail">{{ layer.label }}</span><span class="assistant-metric">{{ k(layer.tokens) }}</span>
          </div>
          <div class="bar" :data-layer="layer.key"><span :style="{ width: layerShare(layer.tokens) + '%' }" /></div>
        </div>
      </details>

      <section class="assistant-section assistant-guard" aria-label="守卫提醒">
        <header class="assistant-heading">
          <h2>守卫提醒</h2>
          <button class="assistant-link" type="button" @click="openGuard()">
            查看全部<AppIcon name="chevron" :size="13" />
          </button>
        </header>
        <p class="assistant-empty guard-status" role="status" :class="{ 'assistant-warning': guardState.attention }">
          本章 · <span>{{ guardState.text }}</span>
        </p>
        <button
          v-for="issue in guardRows" :key="issue.id" type="button" class="issue-row"
          :data-severity="issue.severity" @click="openGuard(issue)"
        >
          <span class="issue-meta">
            <span><small v-if="issue.severity === 'high'">优先核对 · </small>{{ issue.category }}</span>
            <small>{{ issue.chapterId === project.activeId ? '本章' : issue.chapterRef }}</small>
          </span>
          <span>{{ issue.title }}</span>
        </button>
      </section>
    </template>

    <template v-else-if="tab === 'long'">
      <div class="wk-head"><span>长篇分段</span><span class="wk-head-push">整本可累计至 100 万字</span><button class="draft-refresh" type="button" title="刷新长篇计划" aria-label="刷新长篇计划" @click="loadLongPlan"><AppIcon name="restore" :size="14" /></button></div>
      <section class="long-generation-card" aria-label="长篇分段生成">
        <p class="long-generation-intro">本章可以分段生成，逐段核对后再合并到候选区。离开页面后，可从已保存的进度继续。</p>
        <div class="long-generation-fields">
          <label><span>目标字数</span><input v-model.number="longTargetWords" type="number" min="800" max="1000000" step="1000" :disabled="longPlanLocked" /></label>
          <label><span>每段字数</span><input v-model.number="longSegmentWords" type="number" min="800" max="32000" step="200" :disabled="longPlanLocked" /></label>
          <div v-if="personalModel" class="personal-model"><span>个人模型</span><strong :title="personalModel">{{ personalModel }}</strong></div>
          <label v-else><span>模型档位</span><select v-model="longModel" :disabled="longPlanBusy || longRunning || longAutoRun"><option value="basic">基础档</option><option value="advanced">高级档</option></select></label>
          <label><span>上下文</span><select v-model="longContextMode" :disabled="longPlanBusy || longRunning || longAutoRun"><option value="smart">智能</option><option value="standard">标准</option><option value="deep">深度</option><option value="fast">快速</option></select></label>
        </div>
        <p v-if="personalModel" class="model-billing">由服务商按段计费，站内不扣积分</p>
        <p v-else-if="configuredModel.source === 'platform'" class="model-billing">平台按段结算积分，费率变化或单段超过上限时暂停。<RouterLink to="/usage">查看费用</RouterLink></p>
        <ProseControls
          v-model:dialogue="longDialogue" v-model:use-style="longUseStyle"
          v-model:instruction="longInstruction" scope="segment"
          :style-name="styleName" :disabled="longPlanBusy || longRunning || longAutoRun"
        />
        <p v-if="longPlanError" class="long-generation-error" role="alert">{{ longPlanError }}</p>
        <p v-if="longSavedFailure" class="long-generation-state">失败段已保存文字，暂时锁定计划。{{ longFailedNeedsReset ? '该段已超长。' : '重试会保留断点。' }}清空后无法恢复。</p>
        <p v-if="longPlanLoading" class="long-generation-state" role="status">正在读取分段计划…</p>
        <template v-if="longPlan?.segments.length">
          <div class="long-generation-progress">
            <div class="row-between"><strong>{{ longCompletedCount }} / {{ longActiveCount }} 段已完成</strong><span>{{ longPlan.targetWords?.toLocaleString() ?? longTargetWords.toLocaleString() }} 字</span></div>
            <div class="long-generation-progress-bar"><span :style="{ width: `${longProgressPercent}%` }" /></div>
          </div>
          <div class="long-generation-segments">
            <div v-for="segment in longPlan.segments" :key="segment.id" class="long-generation-segment" :data-status="segment.status">
              <span class="long-generation-index">{{ String(segment.index + 1).padStart(2, '0') }}</span>
              <span class="long-generation-segment-main"><strong>{{ segment.status === 'running' ? '生成中' : segment.status === 'ready' ? '待合并' : segment.status === 'accepted' ? '已采纳' : segment.status === 'failed' ? '需要重试' : segment.status === 'skipped' ? '已跳过' : '待生成' }}</strong><small>{{ segment.generatedWords.toLocaleString() }} / {{ segment.targetWords.toLocaleString() }} 字</small></span>
              <span v-if="segment.errorCode" class="long-generation-segment-error">{{ segmentProblem(segment) }}</span>
            </div>
          </div>
          <div class="long-generation-actions">
            <button v-if="!longPlanLocked" class="wk-btn" type="button" :disabled="longPlanBusy || longRunning" @click="createLongPlan">更新计划</button>
            <button class="wk-btn" type="button"
              :disabled="longPlanBusy || longRunning || !longNextSegment || longFailedNeedsReset" @click="queueLongNext">
              {{ longCostDialog?.shown && !longAutoRun ? '待确认费用' : longSubmitting ? '排队中…' :
                longRunning ? '当前段生成中…' : longNextSegment?.status === 'failed' ? '重试当前段' : '生成下一段' }}
            </button>
            <button v-if="longNextSegment?.status === 'failed' && longNextSegment.generatedWords > 0"
              class="wk-btn" type="button" :disabled="longPlanBusy || longRunning" @click="resetLongFailedSegment">清空并重写</button>
            <button class="wk-btn" type="button"
              :disabled="longPlanBusy || (!longAutoRun && (longRunning || !longNextSegment))" @click="toggleLongAutoRun">
              {{ longAutoRun ? (longCostDialog?.shown ? '待确认费用' : '暂停连续生成') : '连续生成剩余' }}
            </button>
            <button class="wk-btn" data-primary="true" type="button" :disabled="longPlanBusy || !longReadyCount"
              @click="mergeLongPlan">{{ longComplete ? '合并全部候选' : '合并已完成段落' }}</button>
          </div>
          <p v-if="longAutoRun && (!longPlanBusy || longRunning)" class="long-generation-state" role="status">连续生成已开启，每段完成后自动排队下一段，遇到失败会暂停。</p>
        </template>
        <button v-else class="wk-btn" data-primary="true" type="button" :disabled="longPlanBusy || longPlanLoading || !project.activeId" @click="createLongPlan">{{ longPlanBusy ? '创建中…' : '创建长篇计划' }}</button>
      </section>
    </template>

    <template v-else-if="tab === 'drafts'">
      <div class="wk-head">
        <span>生成候选</span>
        <span class="wk-head-push">{{ props.draftsLoading || props.draftsError ? '—' : `${props.drafts?.length ?? 0} 条` }}</span>
        <button class="draft-refresh" type="button" title="刷新候选" aria-label="刷新候选" @click="emit('refreshDrafts')">
          <AppIcon name="restore" :size="14" />
        </button>
      </div>

      <div v-if="selectedDraft" class="draft-detail" :class="{ 'draft-reading': props.mobileReadOnly, 'draft-resumable': canContinueDraft }">
        <button class="draft-back" type="button" @click="selectedDraft = null">返回候选列表</button>
        <div class="row-between">
          <strong>{{ draftLabel(selectedDraft) }}</strong>
          <span class="pill" :class="selectedDraft.status === 'failed' ? 'pill-alert' : 'pill-soft'">
            {{ selectedDraft.status === 'streaming' ? '生成中' : selectedDraft.status === 'failed' ? '生成中断' : '待采纳' }}
          </span>
        </div>
        <div class="draft-meta">
          {{ selectedDraft.generatedWords }} 字 · {{ draftTime(selectedDraft.createdAt) }} ·
          {{ selectedDraft.review.accepted }} 接受 / {{ selectedDraft.review.rejected }} 拒绝 / {{ selectedDraft.review.pending }} 待定
        </div>
        <section v-if="selectedDraft.length" class="draft-length" aria-label="候选篇幅">
          <div class="row-between">
            <strong>保留 {{ selectedDraft.length.words.toLocaleString() }} 字</strong>
            <span>目标 {{ selectedDraft.length.target.toLocaleString() }} 字</span>
          </div>
          <small>含待定段落，不计标点。{{ selectedDraft.length.state === 'long'
            ? '已超过目标 10% 以上。' : selectedDraft.length.state === 'short' ? '未达到目标的 90%。' : '在目标的 ±10% 内。' }}</small>
          <div v-if="selectedDraft.length.suggestion && selectedDraft.status !== 'streaming'">
            <p>可在原第 {{ selectedDraft.length.suggestion.throughParagraph }} 段收尾，约 {{ selectedDraft.length.suggestion.words.toLocaleString() }} 字。</p>
            <blockquote>{{ selectedDraft.length.suggestion.ending }}</blockquote>
            <button v-if="!props.mobileReadOnly" type="button" class="wk-btn wk-btn-xs"
              :disabled="draftReviewBusy || props.acceptingDraft || !props.online" @click="setLengthBoundary">
              将其后 {{ selectedDraft.length.suggestion.remaining }} 段标为拒绝
            </button>
            <small>原文保留，可撤销。请确认最后的细纲和结尾仍然完整。</small>
          </div>
          <button v-if="!props.mobileReadOnly && lengthUndo?.draftId === selectedDraft.id && lengthUndo.reviewVersion === selectedDraft.reviewVersion"
            class="wk-btn wk-btn-xs" type="button" :disabled="draftReviewBusy || props.acceptingDraft || !props.online"
            @click="undoLengthBoundary">撤销本次分段</button>
        </section>
        <EvidenceChecks v-if="selectedDraft.coverage?.checks" :key="selectedDraft.id"
          :checks="selectedDraft.coverage.checks" mode="candidate" @locate="locateCandidateParagraph" />
        <details v-if="selectedDraftWarnings.length" class="draft-quality" aria-label="采纳前质量检查" open>
          <summary class="draft-quality-head">
            <strong>采纳前检查</strong>
            <span>{{ selectedDraftWarnings.length }} 项需复核</span>
          </summary>
          <p>候选已保存，审阅不会重新生成。</p>
          <ul>
            <li v-for="check in selectedDraftWarnings" :key="check.id">
              <strong>{{ check.label }}</strong>
              <span>{{ check.message }}</span>
              <small v-if="check.evidence.length">{{ check.evidence.slice(0, 3).join(' · ') }}</small>
            </li>
          </ul>
        </details>
        <div v-if="props.mobileReadOnly" class="draft-meta">只读预览，接受、舍弃或续写请在电脑上操作。</div>
        <div v-else-if="selectedDraft.review.pending" class="draft-review-tools">
          <label v-if="selectedDraft.review.pending < selectedDraft.segments.length"><input v-model="showPendingOnly" type="checkbox">只看待定</label>
          <button class="wk-btn wk-btn-xs" type="button" :disabled="draftReviewBusy || selectedDraft.status === 'streaming'" @click="decideAllDraftSegments('accepted')">{{ selectedDraft.review.pending === selectedDraft.segments.length ? '全部接受' : '接受待定' }}</button>
          <button class="wk-btn wk-btn-xs" type="button" :disabled="draftReviewBusy || selectedDraft.status === 'streaming'" @click="decideAllDraftSegments('rejected')">{{ selectedDraft.review.pending === selectedDraft.segments.length ? '全部拒绝' : '拒绝待定' }}</button>
        </div>
        <div v-if="selectedDraft.segments.length" ref="segmentList" class="draft-segments" aria-label="候选段落审阅">
          <article
            v-for="segment in reviewSegments"
            :key="segment.id"
            class="draft-segment"
            tabindex="-1"
            :data-segment-id="segment.id"
            :data-decision="segment.decision"
          >
            <p>{{ segment.text }}</p>
            <footer v-if="!props.mobileReadOnly">
              <span>{{ segment.decision === 'accepted' ? '已接受' : segment.decision === 'rejected' ? '已拒绝' : '待决定' }}</span>
              <button
                v-if="segment.decision !== 'accepted'"
                type="button"
                :disabled="draftReviewBusy || selectedDraft.status === 'streaming'"
                @click="decideDraftSegments([segment.id], 'accepted')"
              >接受</button>
              <button
                v-if="segment.decision !== 'rejected'"
                type="button"
                :disabled="draftReviewBusy || selectedDraft.status === 'streaming'"
                @click="decideDraftSegments([segment.id], 'rejected')"
              >拒绝</button>
              <button
                v-if="segment.decision !== 'pending'"
                type="button"
                :disabled="draftReviewBusy || selectedDraft.status === 'streaming'"
                @click="decideDraftSegments([segment.id], 'pending')"
              >撤销</button>
            </footer>
          </article>
        </div>
        <div v-else class="draft-prose">{{ selectedDraft.content || '没有可恢复的内容。' }}</div>
        <section v-if="canContinueDraft" class="draft-resume" aria-label="中断续写">
          <label>追加字数
            <input v-model.number="additionalWords" type="number" min="200" max="20000" required :disabled="props.generating" aria-label="追加字数">
          </label>
          <p v-if="!validWordCount" class="draft-warning" role="alert">请填写 200 到 20000 之间的整数。</p>
          <label v-if="selectedDraft.kind === 'chapter'" class="length-toggle">
            <input v-model="resumeAtParagraph" type="checkbox" :disabled="props.generating">
            达到追加字数后在段末停笔
          </label>
          <textarea v-model="continuationNote" rows="3" maxlength="2000" :disabled="props.generating" aria-label="续写要求" placeholder="想怎样接下去写？可选填" />
          <small>从已保存的末尾继续，生成一份新候选。原稿和正文会保留，新增请求按模型用量计费。</small>
          <p v-if="props.generationError" class="draft-warning" role="alert">{{ props.generationError }}</p>
        </section>
        <p v-else-if="selectedDraft.status === 'failed'" class="draft-warning">{{ selectedDraft.content.trim() ? '这次生成提前中断，已保留完成的部分。' : '生成中断，尚未保存正文片段。' }}</p>
        <p v-else-if="selectedDraft.status === 'streaming'" class="draft-warning">候选仍在写入，完成或停止后才能处理。</p>
        <p v-if="draftDetailError" class="draft-warning" role="alert">{{ draftDetailError }}</p>
        <div v-if="!props.mobileReadOnly" class="draft-actions">
          <button
            v-if="canContinueDraft"
            class="wk-btn wk-btn-xs"
            type="button"
            :disabled="draftReviewBusy || props.generating || !props.online || props.acceptingDraft || !validWordCount"
            @click="resumeDraft"
          >{{ props.generating ? '正在生成…' : '从末尾继续' }}</button>
          <button class="wk-btn wk-btn-xs" type="button" :disabled="selectedDraft.status === 'streaming' || draftReviewBusy || props.acceptingDraft || props.generating" @click="rejectSelected">舍弃</button>
          <button
            class="wk-btn wk-btn-xs"
            data-primary="true"
            type="button"
            :disabled="!acceptedDraftContent || selectedDraft.review.pending > 0 || selectedDraft.status === 'streaming' || draftReviewBusy || props.acceptingDraft || props.generating"
            @click="insertReviewedDraft"
          >{{ props.acceptingDraft ? '正在采纳…' : '采纳到正文' }}</button>
        </div>
      </div>

      <div v-else>
        <p v-if="props.draftsLoading || draftDetailLoading" class="draft-state">正在读取候选…</p>
        <p v-else-if="props.draftsError" class="draft-state draft-state-error" role="alert">候选暂时无法读取，请刷新重试。</p>
        <template v-else>
          <p v-if="draftDetailError" class="draft-state draft-state-error" role="alert">{{ draftDetailError }}</p>
          <button
            v-for="draft in props.drafts"
            :key="draft.id"
            class="draft-row"
            type="button"
            @click="openDraft(draft)"
          >
            <span class="row-between">
              <strong>{{ draftLabel(draft) }}</strong>
              <span :class="draft.status === 'failed' ? 'draft-status-failed' : 'muted'">
                {{ draft.status === 'streaming' ? '生成中' : draft.status === 'failed' ? '已中断' : `${draft.generatedWords} 字` }}
              </span>
            </span>
            <span class="draft-excerpt">{{ draft.excerpt || '等待生成内容…' }}</span>
            <span class="draft-time">{{ draftTime(draft.createdAt) }}</span>
          </button>
        </template>
        <p v-if="!props.draftsLoading && !props.draftsError && !props.drafts?.length" class="draft-state">
          生成结果会保存在这里，刷新页面后仍可找回。
        </p>
      </div>
    </template>

    <template v-else-if="tab === 'refs'">
      <div v-if="selectedReference" class="reference-detail">
        <div class="reference-detail-bar">
          <button type="button" @click="selectedReferenceId = null">返回资料</button>
          <button type="button" @click="openFullReference(selectedReference)">完整档案 →</button>
        </div>
        <header class="reference-identity">
          <span class="wk-label">{{ CODEX_KIND_LABEL[selectedReference.kind] }}</span>
          <h2>{{ selectedReference.name }}</h2>
          <p v-if="selectedReference.aliases.length">又名 {{ selectedReference.aliases.join('、') }}</p>
        </header>
        <p class="reference-summary">{{ selectedReference.summary }}</p>

        <section v-if="referenceFacts.length" class="reference-section">
          <div class="wk-label">写作核对</div>
          <dl>
            <div v-for="fact in referenceFacts" :key="fact.label"><dt>{{ fact.label }}</dt><dd>{{ fact.value }}</dd></div>
          </dl>
        </section>

        <section class="reference-section">
          <div class="row-between"><span class="wk-label">本章有效状态</span><small>截至第 {{ project.active?.index ?? '—' }} 章</small></div>
          <p v-if="referenceStatesLoading" class="reference-state-message">正在读取状态…</p>
          <p v-else-if="referenceStatesError" class="reference-state-message is-error">{{ referenceStatesError }}</p>
          <dl v-else-if="effectiveReferenceStates.length" class="reference-states">
            <div v-for="item in effectiveReferenceStates" :key="item.stateKey">
              <dt>{{ item.stateKey }} <small>第 {{ item.chapterIndex }} 章</small></dt><dd>{{ item.value }}</dd>
            </div>
          </dl>
          <p v-else class="reference-state-message">当前章节之前没有作者状态记录。</p>
        </section>

        <section v-if="selectedReference.relations?.length" class="reference-section">
          <div class="wk-label">关联</div>
          <button v-for="relation in selectedReference.relations" :key="`${relation.name}-${relation.relation}`" class="reference-relation" type="button" :disabled="!relation.targetId" @click="relation.targetId && (selectedReferenceId = relation.targetId)">
            <span><strong>{{ relation.name }}</strong><small>{{ relation.relation }}</small></span><span>→</span>
          </button>
        </section>
      </div>

      <div v-else class="reference-browser">
        <div class="wk-head"><span>写作资料</span><span class="wk-head-push">{{ referenceRows.length }} 条</span></div>
        <div class="reference-tools">
          <input v-model="referenceQuery" class="wk-input" placeholder="搜索人物、地点或约束" aria-label="搜索写作资料">
          <div class="reference-scope" aria-label="资料范围">
            <button type="button" :aria-pressed="referenceScope === 'chapter'" @click="referenceScope = 'chapter'">本章 {{ refs.length }}</button>
            <button type="button" :aria-pressed="referenceScope === 'all'" @click="referenceScope = 'all'">全部 {{ codex.entries.length }}</button>
          </div>
        </div>
        <button v-for="entry in referenceRows" :key="entry.id" class="reference-row" type="button" :data-reference-id="entry.id" @click="openReference(entry)">
          <span class="reference-row-title"><strong>{{ entry.name }}</strong><span>{{ CODEX_KIND_LABEL[entry.kind] }}</span><small v-if="entry.resident">常驻</small></span>
          <span>{{ entry.summary }}</span>
        </button>
        <p v-if="!referenceRows.length" class="reference-empty">
          {{ referenceQuery ? '没有匹配资料。可按人物动机、能力或地点名搜索。' : '本章还没有显式引用。切换“全部”可查阅整本设定库。' }}
        </p>
      </div>
    </template>

    <template v-else-if="tab === 'review'">
    <div v-if="project.active && !props.chapterLocked" class="assistant-section">
      <ManuscriptCheck :chapter-id="project.active.id" :revision="project.active.rev"
        :outline="project.active.outline" :outline-revision="project.active.outlineRevision" :online="props.online"
        @locate="locateEvidence" />
    </div>
    <ReviewPanel
      :workspace="reviewWorkspace"
      :anchor="reviewAnchor"
      :loading="reviewLoading"
      :busy="reviewBusy"
      :error="reviewError"
      :submit-disabled-reason="reviewSubmitDisabledReason"
      @refresh="emit('refreshReviews')"
      @submit="emit('submitReview', $event)"
      @add-comment="forwardReviewComment"
      @update-comment="forwardReviewCommentUpdate"
      @resolve-comment="forwardReviewCommentResolution"
      @decide="forwardReviewDecision"
      @locate="emit('locateReviewComment', $event)"
    />
    </template>

    <template v-else>
      <div class="wk-head"><span>灵感速记</span><span class="wk-head-push">仅自己可见</span></div>
      <div class="quick-notes">
        <form class="quick-note-form" @submit.prevent="createNote">
          <textarea v-model="noteDraft" class="wk-input" maxlength="2000" rows="5" placeholder="记下突然想到的情节、对白或待核对事项。" />
          <div><small>{{ project.active ? `保存到第 ${project.active.index} 章` : '保存到当前作品' }}</small><button class="wk-btn wk-btn-xs" data-primary="true" type="submit" :disabled="!noteDraft.trim() || noteBusy">{{ noteBusy ? '保存中…' : '保存速记' }}</button></div>
        </form>
        <p v-if="noteError" class="quick-note-state is-error" role="alert">{{ noteError }}</p>
        <p v-else-if="notesLoading" class="quick-note-state" role="status">正在读取速记…</p>
        <div v-else-if="notes.length" class="quick-note-list">
          <article v-for="note in notes" :key="note.id" class="quick-note-row">
            <p>{{ note.content }}</p>
            <footer><span>{{ note.chapterIndex ? `第 ${note.chapterIndex} 章${note.chapterTitle ? ` · ${note.chapterTitle}` : ''}` : '全书' }} · {{ noteTime(note.createdAt) }}</span><button type="button" title="删除速记" aria-label="删除速记" :disabled="noteBusy" @click="deleteNote(note)"><AppIcon name="trash" :size="13" /></button></footer>
          </article>
        </div>
        <p v-else class="quick-note-state">还没有速记。这里的内容不会进入 AI 上下文。</p>
      </div>
    </template>
    </div>
  </div>
</template>

<style scoped>
.assistant-pane {
  container-type: inline-size;
  min-width: 0;
  overflow-wrap: anywhere;
  color: var(--ink);
  font: var(--fs)/1.6 var(--font-ui);
}
.assistant-pane :is(button, summary):focus-visible { outline: 2px solid var(--primary); outline-offset: -2px; }
.assistant-tabs {
  position: sticky;
  top: 0;
  z-index: 4;
  align-items: stretch;
  padding-inline: var(--u2);
  background: var(--panel);
}
.assistant-tabs .wk-tab {
  display: inline-flex;
  flex: 1 1 auto;
  align-items: center;
  justify-content: center;
  gap: 2px;
  min-width: 0;
  height: var(--row-h-md);
  padding: 0 var(--u1);
  color: var(--ink-2);
  font-size: var(--fs);
  white-space: nowrap;
}
.assistant-tabs .wk-tab:hover { color: var(--primary); background: var(--primary-soft); }
.assistant-tabs .wk-tab[aria-selected="true"] { color: var(--primary); }
.assistant-count { color: var(--primary); font: 600 var(--fs-xs)/1 var(--font-ui); }
.assistant-pane :deep(.wk-head) { position: static; font-size: var(--fs-sm); }
.assistant-section {
  margin-inline: var(--u5);
  padding-block: var(--u4);
  border-bottom: var(--hair) solid var(--line);
}
.assistant-heading {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: var(--u2);
}
.assistant-heading h2 {
  margin: 0;
  font: 650 var(--fs-md)/1.6 var(--font-ui);
  color: var(--ink);
}
.assistant-link {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: var(--u1);
  min-height: 28px;
  padding: 0;
  border: 0;
  color: var(--primary);
  background: transparent;
  font: 500 var(--fs-sm)/1.5 var(--font-ui);
  cursor: pointer;
}
.assistant-link:hover { color: var(--primary-hover); text-decoration: underline; text-underline-offset: 4px; }
.assistant-link:disabled { color: var(--ink-3); text-decoration: none; cursor: default; }
.assistant-empty, p.assistant-warning { margin: var(--u2) 0 0; color: var(--ink-2); font-size: var(--fs-sm); line-height: 1.8; }
.plan-beats { margin: var(--u3) 0 var(--u1); padding: 0; list-style: none; }
.plan-beats li {
  display: grid;
  grid-template-columns: 18px minmax(0, 1fr);
  gap: var(--u2);
  position: relative;
  padding-bottom: var(--u3);
  color: var(--ink);
  line-height: 1.8;
}
.plan-beats li:last-child { padding-bottom: 0; }
.plan-beats li:not(:last-child)::after {
  position: absolute;
  content: "";
  top: 23px;
  bottom: 0;
  left: 9px;
  border-left: var(--hair) solid var(--primary-line);
}
.plan-beats li > span:first-child {
  color: var(--primary);
  font: 600 var(--fs-sm)/23px var(--font-mono);
  text-align: center;
}
.plan-beats li > span:last-child { white-space: pre-line; }
.plan-expand { margin: var(--u1) 0 0 26px; }
.plan-expand svg { transform: rotate(90deg); }
.plan-expand[aria-expanded="true"] svg { transform: rotate(-90deg); }
.assistant-details { color: var(--ink-2); font-size: var(--fs-sm); }
.assistant-details summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--u1);
  min-height: 36px;
  cursor: pointer;
  list-style: none;
}
.assistant-details summary::-webkit-details-marker { display: none; }
.assistant-details summary:hover { color: var(--primary); }
.assistant-details summary > :first-child { flex-shrink: 0; }
.assistant-details summary > :nth-child(2) { margin-left: auto; text-align: right; }
.assistant-details summary > svg { flex: none; color: var(--primary); }
.assistant-details[open] summary > svg { transform: rotate(90deg); }
.assistant-metric { font-variant-numeric: tabular-nums; color: var(--ink-2); }
.assistant-pane .assistant-warning { color: var(--alert-ink); }
.generation-settings { margin-bottom: var(--u2); }
.generation-fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--u3);
  padding-block: var(--u2);
}
.generation-fields label { display: grid; gap: var(--u1); }
.length-toggle, .draft-resume .length-toggle { display: flex; align-items: center; justify-content: flex-start; gap: 7px; margin: 10px 0; font-size: var(--fs-sm); line-height: 1.65; color: var(--ink-2); cursor: pointer; }
.length-toggle input, .draft-resume .length-toggle input { width: 15px; height: 15px; margin: 0; accent-color: var(--primary); }
.draft-length { padding: var(--u3); background: var(--panel-sunken); font-size: var(--fs-sm); line-height: 1.7; }
.draft-length small { display: block; margin-top: 4px; color: var(--ink-2); }
.draft-length p { margin: 8px 0 4px; }
.draft-length blockquote { margin: 6px 0 10px; padding-left: 8px; border-left: 2px solid var(--primary-line); font-family: var(--font-serif); }
.personal-model { display: grid; gap: 4px; min-width: 0; font-size: var(--fs-sm); }
.personal-model strong { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-weight: 500; color: var(--ink); }
.model-billing { color: var(--ink-3); margin: 0 0 var(--u2); font-size: var(--fs-xs); line-height: 1.65; overflow-wrap: anywhere; }
.generation-fields .wk-input { min-width: 0; font-size: var(--fs-sm); }
.generation-fields > div:not(.personal-model) { grid-column: 1 / -1; }
.generation-fields .chapter-mode { grid-column: 1 / -1; grid-template-columns: auto 1fr; align-items: center; column-gap: var(--u3); }
.chapter-mode small { grid-column: 1 / -1; color: var(--ink-3); font-size: var(--fs-xs); line-height: 1.6; }
.context-budget { padding-block: var(--u1); }
.preflight-progress { display: flex; align-items: center; justify-content: space-between; gap: var(--u2); font-size: var(--fs-sm); color: var(--ink-2); }
.preflight-progress button { flex: none; }
.context-budget[open] { padding-bottom: var(--u4); }
.budget-layer { display: grid; gap: var(--u1); margin-top: var(--u2); }
.assistant-guard { border-bottom: 0; }
.issue-row {
  display: grid;
  gap: var(--u1);
  width: 100%;
  padding: var(--u3) 0;
  border: 0;
  border-bottom: var(--hair) solid var(--line);
  background: transparent;
  color: var(--ink-2);
  text-align: left;
  font: var(--fs)/1.7 var(--font-ui);
  cursor: pointer;
}
.issue-row:last-child { border: 0; }
.issue-row:hover { color: var(--primary); }
.issue-meta { display: flex; align-items: baseline; justify-content: space-between; gap: var(--u2); }
.issue-meta span { flex: none; max-width: 60%; color: var(--ink); font-size: var(--fs-sm); font-weight: 600; }
.issue-meta > small { text-align: right; font-size: var(--fs-xs); color: var(--ink-3); }
.issue-meta span small { font: inherit; }
.issue-row[data-severity="high"] .issue-meta span { color: var(--alert-ink); }
@container (max-width: 288px) {
  .assistant-tabs { padding-inline: var(--u1); }
  .assistant-tabs .wk-tab { padding: 0 2px; font-size: var(--fs-sm); }
  .assistant-section { margin-inline: var(--u3); }
  .assistant-details summary { min-height: 40px; }
  .assistant-metric { font-size: var(--fs-xs); }
}
@media (max-width: 840px) {
  .assistant-tabs { padding-right: 40px; }
}
@media (max-width: 700px) {
  .assistant-tabs { padding-right: 48px; height: 44px; }
  .assistant-tabs .wk-tab { height: 44px; }
  .draft-reading { padding: 16px clamp(16px, 5vw, 36px) 28px; }
}
.prompt-preview {
  position: relative;
  z-index: 2;
  padding: 0 var(--u5) var(--u3);
  color: var(--ink-2);
  background: var(--panel-sunken);
  border-bottom: var(--hair) solid var(--line-strong);
}
.prompt-preview-head {
  position: sticky;
  top: var(--row-h-md);
  z-index: 1;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--u3);
  padding-block: var(--u3);
  background: var(--panel-sunken);
}
.prompt-preview-head h2 { margin: 3px 0 0; color: var(--ink); font-family: var(--font-prose); font-size: 20px; font-weight: 600; }
.prompt-preview-close { width: 26px; height: 26px; padding: 0; color: var(--ink-3); background: transparent; border: 0; font-size: 20px; line-height: 1; cursor: pointer; }
.prompt-preview-close:hover { color: var(--ink); }
.prompt-preview-stale { display: flex; align-items: center; justify-content: space-between; gap: var(--u2); margin: var(--u3) 0; padding: var(--u2); color: var(--alert-ink); background: var(--alert-soft); border-left: 2px solid var(--alert); font-size: var(--fs-xs); line-height: 1.6; }
.prompt-preview-summary { display: flex; flex-wrap: wrap; gap: 6px 12px; margin: var(--u3) 0; color: var(--ink-3); font: var(--fs-xs)/1.5 var(--font-mono); }
.prompt-preview-summary span:first-child { color: var(--ink); font-family: var(--font-prose); font-size: var(--fs); }
.prompt-preview-section { padding: var(--u3) 0; border-top: var(--hair) solid var(--line); }
.prompt-skill-list { display: flex; flex-wrap: wrap; gap: 5px; margin-top: var(--u2); }
.prompt-skill { padding: 3px 6px; color: var(--ink-2); background: var(--panel); border: var(--hair) solid var(--line); font-size: var(--fs-sm); }
.prompt-preview-note { margin: var(--u2) 0 0; color: var(--ink-3); font-size: var(--fs-xs); line-height: 1.6; }
.prompt-preview-warning { color: var(--alert-ink); }
.prompt-preview-checks { display: grid; gap: 6px; margin: 0; padding: 0 10px 10px 24px; color: var(--ink-2); font-size: var(--fs-sm); line-height: 1.6; }
.prompt-preview-checks li { padding-left: 2px; }
.prompt-preview-metric { color: var(--ink-3); font: var(--fs-xs) var(--font-mono); }
.context-stat-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 1px;
  margin-top: var(--u2);
  background: var(--line);
  border: var(--hair) solid var(--line);
}
.context-stat-grid > span {
  min-width: 0;
  display: grid;
  gap: 2px;
  padding: 7px 8px;
  color: var(--ink-2);
  background: var(--panel);
  font: 11px/1.35 var(--font-mono);
}
.context-stat-grid small { color: var(--ink-4); font-family: var(--font-ui); font-size: 9px; }
.context-section-list { margin-top: var(--u2); border-top: var(--hair) solid var(--line); }
.context-section-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 3px var(--u2);
  padding: 7px 0;
  border-bottom: var(--hair) solid var(--line);
}
.context-section-row > span:first-child { min-width: 0; display: flex; align-items: baseline; gap: 6px; }
.context-section-row strong { overflow: hidden; color: var(--ink-2); font-size: var(--fs-xs); text-overflow: ellipsis; white-space: nowrap; }
.context-section-row small { color: var(--ink-4); font-size: 9px; }
.context-section-row > span:nth-child(2) { color: var(--ink-4); font: 10px/1.5 var(--font-mono); }
.context-section-row p { grid-column: 1 / -1; margin: 0; color: var(--alert-ink); font-size: 10px; line-height: 1.5; }
.prompt-layer, .prompt-message { margin-top: 5px; background: var(--panel); border: var(--hair) solid var(--line); }
.prompt-layer summary, .prompt-message summary { display: flex; justify-content: space-between; gap: var(--u2); padding: 7px 8px; color: var(--ink-2); font-size: var(--fs-xs); cursor: pointer; list-style: none; }
.prompt-layer summary::-webkit-details-marker, .prompt-message summary::-webkit-details-marker { display: none; }
.prompt-layer summary, .prompt-message summary { align-items: center; font-size: var(--fs-sm); }
.prompt-layer summary:hover, .prompt-message summary:hover { background: var(--primary-soft); }
:is(.prompt-layer, .prompt-message) summary > svg { flex: none; color: var(--ink-3); }
:is(.prompt-layer, .prompt-message)[open] summary > svg { transform: rotate(90deg); }
.prompt-reference { display: grid; min-width: 0; gap: 2px; }
.prompt-reference small { margin-left: var(--u2); color: var(--ink-3); font: var(--fs-xs) var(--font-mono); }
.prompt-reference > span:last-child { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; color: var(--ink-3); font-size: var(--fs-xs); }
.prompt-sources { display: flex; flex-wrap: wrap; gap: 6px; padding: var(--u2); font-size: var(--fs-xs); }
.prompt-sources p { width: 100%; margin: 0; color: var(--ink-3); }
.prompt-sources a { padding: 4px 7px; color: var(--primary); background: var(--primary-soft); text-decoration: none; }
.prompt-sources a:is(:hover, :focus-visible) { text-decoration: underline; }
.prompt-layer pre, .prompt-message pre { max-height: min(50vh, 460px); overflow: auto; margin: 0; padding: var(--u3); color: var(--ink-2); border-top: var(--hair) solid var(--line); font: var(--fs-sm)/1.8 var(--font-ui); white-space: pre-wrap; overflow-wrap: anywhere; }
.prompt-preview-state { margin: var(--u4) 0; color: var(--ink-3); font-size: var(--fs-sm); line-height: 1.7; }
.prompt-preview-error { color: var(--alert-ink); }
.prompt-preview-error p { margin: 0 0 var(--u2); }
.prompt-preview:focus-within { outline: 2px solid var(--primary-line); outline-offset: -2px; }
.draft-refresh {
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  padding: 0;
  color: var(--ink-3);
  background: transparent;
  border: 0;
  border-radius: 4px;
  cursor: pointer;
}
.draft-refresh:hover { color: var(--ink); background: var(--panel-sunken); }
.draft-refresh:focus-visible,
.draft-row:focus-visible,
.draft-back:focus-visible { outline: 2px solid var(--primary); outline-offset: -2px; }
.draft-row {
  display: grid;
  gap: 5px;
  width: 100%;
  padding: var(--u3);
  text-align: left;
  color: var(--ink);
  background: transparent;
  border: 0;
  border-bottom: var(--hair) solid var(--line);
  cursor: pointer;
}
.draft-row:hover { background: var(--panel-sunken); }
.draft-row strong { font-size: var(--fs); }
.draft-excerpt {
  display: -webkit-box;
  overflow: hidden;
  color: var(--ink-2);
  font-size: var(--fs-sm);
  line-height: 1.6;
  white-space: normal;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}
.draft-time,
.draft-meta { color: var(--ink-4); font-family: var(--font-mono); font-size: var(--fs-xs); }
.draft-status-failed { color: var(--alert-ink); font-size: var(--fs-sm); }
.draft-state { margin: 0; padding: var(--u5) var(--u3); color: var(--ink-3); line-height: 1.7; }
.draft-state-error { color: var(--alert-ink); }
.draft-detail { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--u3); padding: var(--u3); overflow-wrap: anywhere; }
.draft-quality { padding: var(--u3); color: var(--alert-ink); background: var(--alert-soft); border-left: 3px solid var(--alert); }
.draft-quality-head { display: flex; align-items: baseline; gap: var(--u2); cursor: pointer; }
.draft-quality-head::after { content: '展开'; color: var(--ink-3); margin-left: auto; font-size: var(--fs-xs); }
.draft-quality[open] .draft-quality-head::after { content: '收起'; }
.draft-quality-head strong { font-size: var(--fs-sm); }
.draft-quality p { margin: 8px 0; font-size: 13px; line-height: 1.65; }
.draft-quality-head span { color: var(--ink-3); font-size: var(--fs-sm); }
.draft-quality ul { display: grid; gap: var(--u2); margin: var(--u2) 0 0; padding: 0; list-style: none; }
.draft-quality li { display: grid; gap: 2px; padding-top: var(--u2); border-top: var(--hair) solid var(--line-strong); }
.draft-quality li strong { font-size: var(--fs-sm); }
.draft-quality li span { color: var(--ink-2); font-size: var(--fs-sm); line-height: 1.65; }
.draft-quality li small { color: var(--ink-3); font-size: var(--fs-xs); line-height: 1.6; overflow-wrap: anywhere; }
.draft-back {
  justify-self: start;
  padding: 0;
  color: var(--ink-3);
  background: transparent;
  border: 0;
  cursor: pointer;
}
.draft-back:hover { color: var(--ink); }
.draft-prose {
  max-height: min(52vh, 520px);
  overflow: auto;
  padding: var(--u3) 0;
  color: var(--ink-2);
  font-family: var(--font-serif);
  line-height: 1.85;
  white-space: pre-wrap;
  border-top: var(--hair) solid var(--line);
  border-bottom: var(--hair) solid var(--line);
}
.draft-review-tools { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: var(--u2); }
.draft-review-tools label { display: flex; align-items: center; gap: 5px; margin-right: auto; color: var(--ink-2); font-size: var(--fs-sm); }
.draft-review-tools input { accent-color: var(--primary); }
.draft-segments { display: grid; gap: var(--u2); max-height: min(52vh, 520px); overflow: auto; }
.draft-segment {
  display: grid;
  gap: var(--u2);
  padding: var(--u3);
  background: var(--panel-sunken);
  border-left: 3px solid var(--line-strong);
}
.draft-segment[data-decision='accepted'] { border-left-color: var(--success); }
.draft-segment:focus { outline: 2px solid var(--primary); outline-offset: -2px; background: var(--primary-soft); }
.handoff-source { padding: 8px 0; font-size: var(--fs-sm); overflow-wrap: anywhere; }
.handoff-source a { color: var(--primary); font-size: var(--fs-xs); }
.handoff-source p { margin: 4px 0; font: var(--fs-sm)/1.8 var(--font-serif); }
.draft-segment[data-decision='rejected'] { color: var(--ink-4); border-left-color: var(--alert); }
.draft-segment p { margin: 0; font-family: var(--font-serif); font-size: var(--fs); line-height: 1.85; white-space: pre-wrap; }
.draft-segment[data-decision='rejected'] p { text-decoration: line-through; }
.draft-reading .draft-segments, .draft-reading .draft-prose { max-height: none; overflow: visible; }
.draft-reading .draft-segments { gap: 1em; padding-block: var(--u3); border-top: var(--hair) solid var(--line); }
.draft-reading .draft-segment { padding: 0; background: transparent; border-left: none; }
.draft-reading .draft-segment p, .draft-reading .draft-prose { font-size: 16px; line-height: 1.9; }
.draft-segment footer { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: var(--u2); color: var(--ink-3); font-size: var(--fs-xs); }
.draft-segment footer span { margin-right: auto; }
.draft-segment footer button { padding: 2px 5px; color: var(--ink-2); background: transparent; border: 0; cursor: pointer; }
.draft-segment footer button:hover { color: var(--ink); background: var(--panel); }
.draft-segment footer button:focus-visible { outline: 2px solid var(--primary); outline-offset: 1px; }
.long-generation-card { display: grid; gap: var(--u4); padding: var(--u4); }
.long-generation-intro { margin: 0; color: var(--ink-3); font-size: var(--fs-sm); line-height: 1.7; }
.long-generation-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--u3); }
.long-generation-fields label { display: grid; gap: 5px; color: var(--ink-3); font-size: var(--fs-xs); }
.long-generation-fields input, .long-generation-fields select { width: 100%; min-width: 0; padding: 7px 8px; color: var(--ink); background: var(--paper); border: var(--hair) solid var(--line-strong); border-radius: 3px; font: inherit; }
.long-generation-fields input:focus, .long-generation-fields select:focus { outline: 2px solid var(--primary-soft); border-color: var(--primary); }
.long-generation-error { margin: 0; padding: 7px 9px; color: var(--alert-ink); background: var(--alert-soft); border-left: 3px solid var(--alert); font-size: var(--fs-sm); line-height: 1.6; }
.long-generation-state { margin: 0; color: var(--ink-3); font-size: var(--fs-sm); }
.long-generation-progress { display: grid; gap: 7px; color: var(--ink-2); font-size: var(--fs-xs); }
.long-generation-progress-bar { height: 5px; overflow: hidden; background: var(--line); border-radius: 2px; }
.long-generation-progress-bar span { display: block; height: 100%; background: var(--primary); transition: width .25s ease; }
.long-generation-segments { display: grid; gap: 5px; max-height: 250px; overflow: auto; }
.long-generation-segment { display: grid; grid-template-columns: 28px minmax(0, 1fr) auto; align-items: center; gap: var(--u2); min-height: 42px; padding: 6px 8px; border-bottom: var(--hair) solid var(--line); }
.long-generation-segment[data-status='running'] { border-left: 3px solid var(--primary); }
.long-generation-segment[data-status='ready'], .long-generation-segment[data-status='accepted'] { border-left: 3px solid var(--success); }
.long-generation-segment[data-status='failed'] { border-left: 3px solid var(--alert); }
.long-generation-index { color: var(--ink-4); font: 700 var(--fs-xs)/1 var(--font-mono); }
.long-generation-segment-main { display: grid; gap: 2px; min-width: 0; }
.long-generation-segment-main strong { color: var(--ink-2); font-size: var(--fs-sm); }
.long-generation-segment-main small { color: var(--ink-4); font-size: var(--fs-xs); }
.long-generation-segment-error { max-width: 90px; overflow: hidden; color: var(--alert-ink); font: var(--fs-2xs)/1.3 var(--font-mono); text-overflow: ellipsis; white-space: nowrap; }
.long-generation-actions { display: flex; flex-wrap: wrap; gap: var(--u2); }
@media (max-width: 420px) { .long-generation-fields { grid-template-columns: 1fr; } }
.draft-warning { margin: 0; color: var(--alert-ink); font-size: var(--fs-sm); line-height: 1.6; }
.draft-resume { display: grid; gap: var(--u2); min-width: 0; color: var(--ink-2); font-size: var(--fs-sm); }
.draft-resume label { display: flex; justify-content: space-between; align-items: center; gap: var(--u2); }
.draft-resume input, .draft-resume textarea { min-width: 0; padding: 7px 9px; color: var(--ink); border: var(--hair) solid var(--line-strong); border-radius: 6px; background: var(--panel); font: inherit; }
.draft-resume input { width: 7em; }
.draft-resume textarea { resize: vertical; line-height: 1.6; }
.draft-resume small { color: var(--ink-3); font-size: var(--fs-xs); line-height: 1.6; }
.draft-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: var(--u2); position: sticky; bottom: 0; padding: var(--u3) 0; border-top: var(--hair) solid var(--line); background: var(--panel); }
.draft-actions .wk-btn { min-height: 32px; font-size: var(--fs-sm); }
.draft-resumable .draft-segments { max-height: clamp(150px, 100dvh - 570px, 450px); }
.draft-resumable .draft-actions { position: static; }
.generation-recovery {
  display: grid;
  gap: 7px;
  margin-top: var(--u3);
  padding: var(--u3);
  color: var(--alert-ink);
  background: var(--alert-soft);
  border-left: 3px solid var(--alert);
}
.generation-recovery-title { display: flex; align-items: baseline; gap: var(--u2); }
.generation-recovery-title strong { color: var(--alert-ink); font-size: var(--fs-sm); }
.generation-recovery p { margin: 0; font-size: var(--fs-sm); line-height: 1.65; overflow-wrap: anywhere; }
.generation-recovery-actions { display: flex; flex-wrap: wrap; gap: var(--u2); }
.generation-recovery small { color: var(--ink-3); font-size: var(--fs-xs); line-height: 1.5; }
.context-mode-field { display: grid; gap: 5px; color: var(--ink-2); }
.context-mode-control {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  min-height: 27px;
  overflow: hidden;
  border: var(--hair) solid var(--line-strong);
  border-radius: 3px;
}
.context-mode-control button {
  min-width: 0;
  padding: 0 3px;
  color: var(--ink-3);
  background: transparent;
  border: 0;
  border-left: var(--hair) solid var(--line);
  font-size: var(--fs-xs);
  cursor: pointer;
}
.context-mode-control button:first-child { border-left: 0; }
.context-mode-control button[aria-checked='true'] { color: var(--primary); background: var(--primary-soft); font-weight: 700; }
.context-mode-control button:focus-visible { position: relative; outline: 2px solid var(--primary); outline-offset: -2px; }
.quick-notes { padding: var(--u3); }
.quick-note-form { padding-bottom: var(--u4); border-bottom: var(--hair) solid var(--line-strong); }
.quick-note-form textarea { width: 100%; min-height: 118px; padding: var(--u3); resize: vertical; line-height: 1.7; }
.quick-note-form > div { display: flex; align-items: center; justify-content: space-between; gap: var(--u3); margin-top: var(--u2); }
.quick-note-form small { color: var(--ink-4); font-size: var(--fs-xs); }
.quick-note-state { margin: 0; padding: var(--u5) 0; color: var(--ink-3); font-size: var(--fs-sm); line-height: 1.7; }
.quick-note-state.is-error { color: var(--alert-ink); }
.quick-note-list { border-top: var(--hair) solid var(--line); }
.quick-note-row { padding: var(--u3) 0; border-bottom: var(--hair) solid var(--line); }
.quick-note-row > p { margin: 0; color: var(--ink-2); font-family: var(--font-prose); font-size: 14px; line-height: 1.72; white-space: pre-wrap; overflow-wrap: anywhere; }
.quick-note-row footer { display: flex; align-items: center; justify-content: space-between; gap: var(--u2); margin-top: var(--u2); color: var(--ink-4); font: 10px/1.4 var(--font-mono); }
.quick-note-row footer span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.quick-note-row footer button { width: 26px; height: 26px; flex: none; display: grid; place-items: center; padding: 0; border: 0; color: var(--ink-4); background: transparent; cursor: pointer; }
.quick-note-row footer button:hover { color: var(--alert-ink); background: var(--alert-soft); }
.reference-tools { display: grid; gap: var(--u2); padding: var(--u3); border-bottom: var(--hair) solid var(--line); }
.reference-tools .wk-input { width: 100%; }
.reference-scope { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); height: 27px; border: var(--hair) solid var(--line-strong); border-radius: 3px; overflow: hidden; }
.reference-scope button { min-width: 0; padding: 0 var(--u2); border: 0; border-left: var(--hair) solid var(--line); color: var(--ink-3); background: transparent; font-size: var(--fs-xs); cursor: pointer; }
.reference-scope button:first-child { border-left: 0; }
.reference-scope button[aria-pressed='true'] { color: var(--ink); background: var(--panel-sunken); font-weight: 700; }
.reference-row { width: 100%; min-width: 0; display: grid; gap: 5px; padding: 11px var(--u3); border: 0; border-bottom: var(--hair) solid var(--line); color: var(--ink-3); background: transparent; text-align: left; cursor: pointer; }
.reference-row:hover { background: var(--panel-sunken); }
.reference-row > span:last-child { display: -webkit-box; overflow: hidden; font-size: var(--fs-sm); line-height: 1.55; white-space: normal; -webkit-box-orient: vertical; -webkit-line-clamp: 2; }
.reference-row-title { min-width: 0; display: flex; align-items: center; gap: 5px; }
.reference-row-title strong { overflow: hidden; color: var(--ink); font-size: var(--fs); text-overflow: ellipsis; white-space: nowrap; }
.reference-row-title span, .reference-row-title small { flex: none; padding: 1px 4px; border: var(--hair) solid var(--line); color: var(--ink-4); font-size: 9px; }
.reference-row-title small { border-color: var(--primary-line); color: var(--primary); }
.reference-empty { margin: 0; padding: var(--u5) var(--u3); color: var(--ink-3); font-size: var(--fs-sm); line-height: 1.7; }
.reference-detail { min-width: 0; padding-bottom: var(--u6); }
.reference-detail-bar { min-height: 36px; display: flex; align-items: center; justify-content: space-between; gap: var(--u2); padding: 0 var(--u3); border-bottom: var(--hair) solid var(--line); }
.reference-detail-bar button { padding: 0; border: 0; color: var(--ink-3); background: transparent; font-size: var(--fs-xs); cursor: pointer; }
.reference-detail-bar button:hover { color: var(--primary); }
.reference-identity { padding: var(--u4) var(--u3) var(--u3); }
.reference-identity h2 { margin: 5px 0 0; font-family: var(--font-prose); font-size: 24px; font-weight: 600; }
.reference-identity p { margin: 4px 0 0; color: var(--ink-4); font-size: var(--fs-xs); }
.reference-summary { margin: 0; padding: 0 var(--u3) var(--u4); color: var(--ink-2); font-family: var(--font-prose); font-size: 14px; line-height: 1.75; overflow-wrap: anywhere; }
.reference-section { padding: var(--u3); border-top: var(--hair) solid var(--line-strong); }
.reference-section > .row-between small { color: var(--ink-4); font: 9px/1.4 var(--font-mono); }
.reference-section dl { margin: var(--u2) 0 0; }
.reference-section dl > div { padding: 8px 0; border-bottom: var(--hair) solid var(--line); }
.reference-section dt { color: var(--ink-4); font-size: 9px; font-weight: 700; }
.reference-section dd { margin: 3px 0 0; color: var(--ink-2); font-size: var(--fs-sm); line-height: 1.55; overflow-wrap: anywhere; }
.reference-states dt { color: var(--primary); }
.reference-states dt small { margin-left: 4px; color: var(--ink-4); font-family: var(--font-mono); font-weight: 400; }
.reference-state-message { margin: var(--u2) 0 0; color: var(--ink-3); font-size: var(--fs-sm); line-height: 1.6; }
.reference-state-message.is-error { color: var(--alert-ink); }
.reference-relation { width: 100%; min-width: 0; display: flex; align-items: center; justify-content: space-between; gap: var(--u2); padding: 8px 0; border: 0; border-bottom: var(--hair) solid var(--line); color: var(--ink-3); background: transparent; text-align: left; cursor: pointer; }
.reference-relation > span:first-child { min-width: 0; display: grid; gap: 2px; }
.reference-relation strong { color: var(--ink); font-size: var(--fs-sm); }
.reference-relation small { color: var(--ink-4); font-size: 9px; }
.reference-relation:hover { color: var(--primary); }
.reference-relation:disabled { cursor: default; opacity: .6; }
.reference-row:focus-visible, .reference-detail-bar button:focus-visible, .reference-relation:focus-visible, .reference-scope button:focus-visible { outline: 2px solid var(--primary); outline-offset: -2px; }
</style>
