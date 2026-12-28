<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useGuardStore } from '@/stores/guard'
import { useProjectStore } from '@/stores/project'
import { useShellStore } from '@/stores/shell'
import { guardResolutionAction } from '@/api/content'
import { USE_MOCK } from '@/api/http'
import type { GuardIssue, GuardKind } from '@/types'
import { useProjectNavigation } from '@/composables/use-project-navigation'
import { shortTitle } from '@/components/layout/manuscript-title'
import AppIcon from '@/components/ui/AppIcon.vue'
import GuardCoverage from '@/components/guard/GuardCoverage.vue'
import ChapterSummaryDialog from '@/components/guard/ChapterSummaryDialog.vue'

/**
 * 一致性守卫：主从布局。左列是按严重度排序的告警行，右侧是证据与处置。
 * 关键是「一眼看清冲突的两处原文」——所以证据用左边线对照排版，
 * 本次命中的那一条用红边标出，另一条是被它违反的旧文或设定。
 */
const guard = useGuardStore()
const project = useProjectStore()
const shell = useShellStore()
const route = useRoute()
const router = useRouter()
const { toProject } = useProjectNavigation()

const selectedId = ref<string | null>(null)
const selectedTemporalClaimId = ref<number | null>(null)
const selectedOffsetDays = ref(0)
const scopedChapterId = computed(() => typeof route.query.chapter === 'string' ? route.query.chapter : null)
const scopedChapter = computed(() => project.chapters.find((chapter) => chapter.id === scopedChapterId.value))

onMounted(() => {
  shell.setCrumb('一致性守卫')
})

const tabs: { key: GuardKind | 'resolved'; label: string; note: string }[] = [
  { key: 'conflict', label: '设定冲突', note: '需要你判断' },
  { key: 'foreshadow', label: '伏笔待回收', note: '超期会持续提醒' },
  { key: 'pending-entry', label: '新设定待确认', note: '自动抽取，确认后入库' },
  { key: 'resolved', label: '已处置', note: '已记录的判断' }
]

/** 高严重度排前面，这是唯一的优先级信号——不引入黄绿蓝色阶 */
const rows = computed<GuardIssue[]>(() =>
  guard.visible
    .filter((issue) => !scopedChapterId.value || issue.chapterId === scopedChapterId.value)
    .sort((a, b) => (a.severity === b.severity ? 0 : a.severity === 'high' ? -1 : 1))
)

const selected = computed(() => rows.value.find((i) => i.id === selectedId.value) ?? rows.value[0] ?? null)
const selectedResolution = computed(() => selected.value ? guard.resolutions[selected.value.id] ?? null : null)

type GuardEvidence = GuardIssue['evidence'][number] & {
  chapterId?: string
  paragraphId?: string
  startOffset?: number
  endOffset?: number
  sourceAnchor?: string
}

function evidenceWithAnchor(value: GuardIssue['evidence'][number]): GuardEvidence {
  return value as GuardEvidence
}

function hasEvidenceAnchor(value: GuardIssue['evidence'][number]) {
  const item = evidenceWithAnchor(value)
  return Boolean(item.chapterId || item.paragraphId || item.sourceAnchor)
}

const scopedRun = computed(() => guard.overview.runs.find((run) => run.chapterId === scopedChapterId.value))
const scopedRev = computed(() => scopedChapterId.value
  ? guard.overview.bodyRevisions?.[scopedChapterId.value] ?? scopedRun.value?.bodyRev
  : undefined)
const temporalReviews = computed(() => scopedChapterId.value
  ? guard.temporalReviews.filter((item) => item.chapterId === scopedChapterId.value)
  : guard.temporalReviews)
const failedRuns = computed(() => guard.overview.runs.filter((run) => run.status === 'failed'))
const failedBatch = computed(() => failedRuns.value.slice(0, 5))
const bodyCount = computed(() => Object.keys(guard.overview.bodyRevisions ?? {}).length)
const active = computed(() => scopedChapterId.value
  ? !!scopedRun.value && !['completed', 'failed'].includes(scopedRun.value.status)
  : guard.overview.queued + guard.overview.running + guard.overview.outboxPending > 0)
const scanStatus = computed(() => {
  if (guard.loadError) return '检查状态未知'
  if (!guard.loaded) return '正在读取检查记录…'
  if (scopedChapterId.value) {
    if (!scopedRev.value) return '本章暂无正文'
    if (!scopedRun.value) return '本章尚未扫描'
    if (active.value) return scopedRun.value.status === 'pending' ? '本章排队中' : '正在扫描本章'
    return scopedRun.value.status === 'failed' ? '本章扫描失败' : '本章扫描完成'
  }
  if (!bodyCount.value) return '暂无可扫描的正文'
  return `已完成 ${guard.overview.completed} / ${bodyCount.value} 章`
})
const scanDetail = computed(() => {
  if (guard.loadError || !guard.loaded) return ''
  if (scopedChapterId.value) return scopedRev.value ? `正文版本 ${scopedRev.value}` : ''
  const overview = guard.overview
  const pending = Math.max(overview.queued, overview.outboxPending)
  return [overview.running && `${overview.running} 运行`, pending && `${pending} 排队`,
    overview.failed && `${overview.failed} 失败`, overview.outboxDeadLetter && `${overview.outboxDeadLetter} 投递失败`]
    .filter(Boolean).join(' · ')
})
const incomplete = computed(() => Boolean(guard.loadError || !guard.loaded || active.value ||
  (scopedChapterId.value ? scopedRun.value?.status !== 'completed'
    : !bodyCount.value || guard.overview.completed < bodyCount.value || guard.overview.outboxDeadLetter)))
const canScan = computed(() => guard.overview.canRunGuard && !guard.loadError && guard.loaded &&
  guard.loadedProjectId === route.params.projectId)
const scanMessage = computed(() => guard.loadError || guard.scanError || guard.scanNotice)
const showFailures = ref(false)
const scopedCounts = computed(() => {
  if (!scopedChapterId.value) return guard.counts
  const counts = { conflict: 0, foreshadow: 0, 'pending-entry': 0, resolved: 0 }
  for (const item of guard.issues) {
    if (item.chapterId === scopedChapterId.value) counts[item.resolved ? 'resolved' : item.kind]++
  }
  return counts
})

function askScan(mode: 'chapter' | 'all' | 'failed' | 'relink') {
  if (!canScan.value || guard.scanRequestPending) return
  if (mode === 'relink') {
    if (window.confirm('用已确认的设定名称和别名补齐当前正文中的事实关联？只处理唯一匹配，保留已有关系，不改正文，不调用模型。')) {
      void guard.rescan({ relink: true })
    }
    return
  }
  const cost = '会调用模型，可能产生费用。'
  if (mode === 'chapter') {
    const chapter = scopedChapter.value
    const rev = scopedRev.value
    if (!chapter || !rev) return
    const retry = scopedRun.value?.status === 'failed'
    if (!window.confirm(`只扫描第 ${chapter.index} 章当前正文？${cost}`)) return
    void guard.rescan({ chapterId: chapter.id, rev, retry })
    return
  }
  if (scopedChapterId.value) return
  if (mode === 'failed') {
    const batch = failedBatch.value
    if (!batch.length) return
    const numbers = batch.map(item => item.chapterIndex).join('、')
    if (!window.confirm(`只重试第 ${numbers} 章，共 ${batch.length} 章？已更新或完成的章节会跳过。${cost}`)) return
    void guard.rescan({ failed: Object.fromEntries(batch.map(run => [run.chapterId, run.bodyRev])) })
    return
  }
  if (window.confirm(`重新扫描全书 ${bodyCount.value} 章正文？已完成的章节也会重新检查。${cost}`)) {
    void guard.rescan()
  }
}

function openFailure(chapterId: string) {
  void router.push({ query: { chapter: chapterId } })
}

watch([scopedChapterId, () => route.params.projectId], () => {
  showFailures.value = false
  guard.scanNotice = ''
  guard.scanError = ''
})

const timelineStatus = computed(() => {
  if (guard.timelineReflowError) return guard.timelineReflowError
  const result = guard.timelineReflowResult
  if (!result) return null
  if (result.claimsChanged === 0) return `时间线已是最新 · 检查 ${result.claimsExamined} 条事实`
  const blocked = result.ambiguous + result.cyclic
  return [
    `已更新 ${result.claimsChanged} 条事实，涉及 ${result.affectedChapterIds.length} 章`,
    `${result.resolved} 条依赖已确定`,
    result.unresolved ? `${result.unresolved} 条模糊时间待确认` : '',
    blocked ? `${blocked} 条歧义或循环待处理` : '',
    result.rescansQueued ? `${result.rescansQueued} 章正在复检` : ''
  ].filter(Boolean).join(' · ')
})

const activeTemporalReview = computed(() =>
  temporalReviews.value.find((item) => item.claimId === selectedTemporalClaimId.value)
  ?? temporalReviews.value[0]
  ?? null
)

const temporalReviewCounts = computed(() => ({
  pending: temporalReviews.value.filter((item) => item.overrideSeconds == null).length,
  confirmed: temporalReviews.value.filter((item) => item.overrideSeconds != null).length
}))

const reviewRangeDays = computed(() => {
  const item = activeTemporalReview.value
  return item
    ? { min: item.offsetMinSeconds / 86400, max: item.offsetMaxSeconds / 86400 }
    : { min: 0, max: 0 }
})

const temporalValueValid = computed(() =>
  Number.isFinite(selectedOffsetDays.value)
  && selectedOffsetDays.value >= reviewRangeDays.value.min
  && selectedOffsetDays.value <= reviewRangeDays.value.max
)

const guardGridRows = computed(() => [
  'auto',
  scopedChapterId.value ? 'auto' : '',
  scanMessage.value ? 'auto' : '',
  showFailures.value && failedRuns.value.length && !scopedChapterId.value ? 'auto' : '',
  timelineStatus.value ? 'auto' : '',
  temporalReviews.value.length ? 'auto' : '',
  'minmax(0, 1fr)'
].filter(Boolean).join(' '))

function formatOffset(seconds: number) {
  const sign = seconds < 0 ? '前' : '后'
  const absolute = Math.abs(seconds)
  const days = Math.floor(absolute / 86400)
  const hours = Math.round((absolute % 86400) / 3600)
  const units = [days ? `${days} 日` : '', hours ? `${hours} 时` : ''].filter(Boolean).join(' ')
  return absolute === 0 ? '同一时刻' : `${units || '不足一小时'}${sign}`
}

async function saveTemporalDecision(action: 'confirm' | 'clear') {
  const item = activeTemporalReview.value
  if (!item) return
  if (action === 'confirm' && !temporalValueValid.value) return
  await guard.decideTemporalReview(
    item,
    action,
    action === 'confirm' ? Math.round(selectedOffsetDays.value * 86400) : undefined
  )
}

const arbitrationCopy = computed(() => {
  if (!selected.value) return null
  const confidence = selected.value.arbitrationConfidence == null
    ? ''
    : ` · ${Math.round(selected.value.arbitrationConfidence * 100)}%`
  const copy = {
    not_requested: null,
    pending: { label: '模型复核中', detail: '规则告警已经生效，模型正在核对上下文。' },
    supported: { label: `模型支持该告警${confidence}`, detail: selected.value.arbitrationRationale || '现有证据支持这处冲突。' },
    unsupported: { label: `模型认为可能是误报${confidence}`, detail: selected.value.arbitrationRationale || '规则告警仍然保留，需要你最终确认。' },
    uncertain: { label: `模型无法确定${confidence}`, detail: selected.value.arbitrationRationale || '现有证据不足，请按正文和设定自行判断。' },
    failed: { label: '模型复核失败', detail: '规则告警仍然保留，不影响你继续处置。' }
  } as const
  return copy[selected.value.arbitrationStatus]
})

watch(rows, (list) => {
  if (!list.some((i) => i.id === selectedId.value)) selectedId.value = list[0]?.id ?? null
}, { immediate: true })

watch(activeTemporalReview, (item) => {
  if (!item) return
  selectedTemporalClaimId.value = item.claimId
  selectedOffsetDays.value = (item.overrideSeconds
    ?? (item.offsetMinSeconds + item.offsetMaxSeconds) / 2) / 86400
}, { immediate: true })

watch(
  [() => route.query.temporalClaim, () => temporalReviews.value],
  ([value, reviews]) => {
    if (typeof value !== 'string') return
    const claimId = Number(value)
    if (reviews.some((item) => item.claimId === claimId)) selectedTemporalClaimId.value = claimId
  },
  { immediate: true }
)

async function act(issue: GuardIssue, action: string, index: number) {
  if (action.includes('查看时间线')) {
    router.push(toProject('timeline'))
    return
  }
  if (action.includes('改写') || action.includes('回到正文') || action.includes('补一段')) {
    openIssueChapter(issue, issue.evidence.find(hasEvidenceAnchor))
    return
  }

  // 中文 mock 标签和后端动作码都收敛到同一语义，并在详情页留下可验证记录。
  await guard.resolve(issue.id, issue.actionCodes?.[index] ?? guardResolutionAction(action))
  // Keep the resolved issue selected so the author can verify what was recorded.
  guard.tab = 'resolved'
}

function openIssueChapter(issue: GuardIssue, evidence?: GuardIssue['evidence'][number]) {
  const anchored = evidence ? evidenceWithAnchor(evidence) : undefined
  const targetChapterId = anchored?.chapterId ?? issue.chapterId
  const directChapter = targetChapterId
    ? project.chapters.find((item) => item.id === targetChapterId)
    : undefined
  // ``chapterRef`` may contain numbers in the title (for example “第 3 章 ·
  // 二十四节气”), so only the leading chapter number is a valid fallback.
  const chapterIndex = issue.chapterRef.match(/第\s*(\d+)\s*章/)?.[1]
  const chapter = directChapter ?? (chapterIndex
    ? project.chapters.find((item) => item.index === Number(chapterIndex))
    : undefined)

  const query: Record<string, string> = {}
  if (chapter) query.chapter = chapter.id
  if (anchored?.paragraphId) query.paragraph = anchored.paragraphId
  if (anchored && Number.isInteger(anchored.startOffset)) query.start = String(anchored.startOffset)
  if (anchored && Number.isInteger(anchored.endOffset)) query.end = String(anchored.endOffset)
  if (anchored?.sourceAnchor) query.anchor = anchored.sourceAnchor
  router.push({ path: toProject('write'), query })
}

function clearChapterScope() {
  const query = { ...route.query }
  delete query.chapter
  router.replace({ query })
}
</script>

<template>
  <div class="guard-view" :style="{ display: 'grid', gridTemplateRows: guardGridRows, height: '100%', background: 'var(--canvas)' }">
    <!-- 顶部四个计数。数字大、标签小，扫一眼就知道要不要进来处理 -->
    <div
      class="guard-summary"
      :style="{
        display: 'grid', gridTemplateColumns: 'repeat(4, 1fr) auto',
        gap: 'var(--rule)', background: 'var(--line-strong)',
        borderBottom: 'var(--rule) solid var(--line-strong)'
      }"
    >
      <button
        v-for="t in tabs"
        :key="t.key"
        type="button"
        class="guard-summary-item"
        :aria-selected="guard.tab === t.key"
        :style="{
          textAlign: 'left', border: 0, cursor: 'pointer', padding: 'var(--u3) var(--u4)',
          background: guard.tab === t.key ? 'var(--panel)' : 'var(--panel-sunken)',
          boxShadow: guard.tab === t.key ? 'inset 0 -2px 0 var(--alert)' : 'none'
        }"
        @click="guard.tab = t.key"
      >
        <span
          :style="{
            display: 'block', fontFamily: 'var(--font-mono)', fontSize: '30px', fontWeight: 700, lineHeight: 1,
            color: t.key === 'conflict' && scopedCounts[t.key] ? 'var(--alert)' : 'var(--ink)'
          }"
        >{{ scopedCounts[t.key] }}</span>
        <span :style="{ display: 'block', marginTop: '6px', fontSize: 'var(--fs)', fontWeight: 700 }">{{ t.label }}</span>
        <span :style="{ display: 'block', marginTop: '2px', fontSize: 'var(--fs-sm)', color: 'var(--ink-3)' }">{{ t.note }}</span>
      </button>

      <div class="guard-scan">
        <div class="guard-status" role="status">
          <strong>{{ scanStatus }}</strong>
          <span v-if="scanDetail">{{ scanDetail }}</span>
        </div>
        <div class="guard-controls">
          <ChapterSummaryDialog
            v-if="!USE_MOCK && canScan && guard.loadedProjectId && project.loadedProjectId === guard.loadedProjectId &&
              project.can('generate') && project.can('run_guard') && !guard.scanRequestPending"
            :project-id="guard.loadedProjectId" :chapter-id="scopedChapterId" :runs="guard.overview.runs"
            @reload="guard.load(guard.loadedProjectId, true)"
          />
          <button v-if="!scopedChapterId && failedRuns.length" class="wk-btn" type="button"
            :aria-expanded="showFailures" @click="showFailures = !showFailures">
            {{ showFailures ? '收起失败章节' : '查看失败章节' }}
          </button>
          <button v-if="canScan && scopedChapterId && scopedRev" class="wk-btn" type="button"
            :disabled="guard.scanRequestPending || active" @click="askScan('chapter')">
            {{ guard.scanRequestPending ? '正在下发…' : scopedRun?.status === 'failed' ? '重试本章' : '扫描本章' }}
          </button>
          <button v-if="canScan && !scopedChapterId && bodyCount" class="wk-btn" type="button"
            :disabled="guard.scanRequestPending" @click="askScan('all')">扫描全书</button>
          <button v-if="canScan && !scopedChapterId && bodyCount && !USE_MOCK" class="wk-btn" type="button"
            :disabled="guard.scanRequestPending || guard.timelineReflowPending" @click="askScan('relink')"
            title="复用当前正文已提取的事实，仅关联名称唯一的已确认设定，不调用模型">补齐设定关联</button>
          <button v-if="canScan && !scopedChapterId"
            class="wk-btn"
            type="button"
            :disabled="guard.timelineReflowPending"
            title="重新计算跨章节相对时间"
            @click="guard.reflowTimeline()"
          >
            <AppIcon name="history" :size="14" />
            {{ guard.timelineReflowPending ? '重算中…' : '重算时间线' }}
          </button>
        </div>
      </div>
    </div>

    <div v-if="scopedChapterId" class="guard-chapter-scope">
      <span><strong>本章守卫</strong>{{ scopedChapter ? `第 ${scopedChapter.index} 章 · ${shortTitle(scopedChapter.title, '章') || '未命名'}` : '当前章节' }}</span>
      <button class="wk-btn wk-btn-xs" type="button" @click="clearChapterScope">查看全书</button>
    </div>

    <div v-if="scanMessage" class="guard-notice" :role="guard.loadError || guard.scanError ? 'alert' : 'status'">
      {{ scanMessage }}
      <button v-if="guard.loadError && guard.loadedProjectId" class="wk-btn" type="button"
        @click="guard.load(guard.loadedProjectId, true)">刷新</button>
    </div>

    <section v-if="showFailures && failedRuns.length && !scopedChapterId" class="failed-chapters" aria-label="失败章节">
      <div class="failed-title">
        <strong>当前正文有 {{ failedRuns.length }} 章未通过扫描</strong>
        <button v-if="canScan" class="wk-btn" type="button" :disabled="guard.scanRequestPending"
          @click="askScan('failed')">重试{{ failedRuns.length > 5 ? '前' : '失败的' }} {{ failedBatch.length }} 章</button>
      </div>
      <div class="failed-list">
        <button v-for="run in failedRuns" :key="run.chapterId" type="button" @click="openFailure(run.chapterId)">
          <span>第 {{ run.chapterIndex }} 章 · {{ shortTitle(run.chapterTitle, '章') || '未命名' }}</span>
          <span>{{ run.errorDetail || '检查未能完成。' }}</span>
          <span>查看本章 ›</span>
        </button>
      </div>
    </section>

    <div
      v-if="timelineStatus"
      role="status"
      aria-live="polite"
      :style="{
        minHeight: '36px', display: 'flex', alignItems: 'center', gap: 'var(--u2)',
        padding: '7px var(--u4)', borderBottom: 'var(--hair) solid var(--line)',
        background: guard.timelineReflowError ? 'var(--alert-soft)' : 'var(--panel)',
        color: guard.timelineReflowError ? 'var(--alert-ink)' : 'var(--ink-2)',
        fontSize: 'var(--fs-sm)'
      }"
    >
      <AppIcon name="history" :size="15" />
      <span>{{ timelineStatus }}</span>
    </div>

    <section v-if="temporalReviews.length" class="temporal-review" aria-label="模糊时间确认">
      <div class="temporal-review-head">
        <span class="wk-label">时间校对</span>
        <span>未确认 {{ temporalReviewCounts.pending }} 条 · 已定点 {{ temporalReviewCounts.confirmed }} 条</span>
        <span v-if="guard.temporalDecisionError" class="temporal-review-error" role="alert">
          {{ guard.temporalDecisionError }}
        </span>
      </div>
      <div class="temporal-review-body">
        <div class="temporal-review-list" role="listbox" aria-label="待确认时间表达">
          <button
            v-for="item in temporalReviews"
            :key="item.claimId"
            type="button"
            :aria-selected="item.claimId === activeTemporalReview?.claimId"
            @click="selectedTemporalClaimId = item.claimId"
          >
            <span>{{ item.chapterIndex ? `第 ${item.chapterIndex} 章` : '全书设定' }}</span>
            <strong>{{ item.original }}</strong>
            <small>{{ item.overrideSeconds == null ? '待确认' : '已定点' }}</small>
          </button>
        </div>

        <div v-if="activeTemporalReview" class="temporal-review-editor">
          <div class="temporal-review-copy">
            <strong>{{ activeTemporalReview.eventRef || activeTemporalReview.original }}</strong>
            <span>
              相对“{{ activeTemporalReview.relationRef || '参照事件' }}” ·
              {{ formatOffset(activeTemporalReview.offsetMinSeconds) }} 至
              {{ formatOffset(activeTemporalReview.offsetMaxSeconds) }}
            </span>
          </div>
          <div class="temporal-scale">
            <span>{{ formatOffset(activeTemporalReview.offsetMinSeconds) }}</span>
            <input
              v-model.number="selectedOffsetDays"
              type="range"
              :min="reviewRangeDays.min"
              :max="reviewRangeDays.max"
              :step="1 / 24"
              aria-label="在解析范围内选择准确时间"
            >
            <span>{{ formatOffset(activeTemporalReview.offsetMaxSeconds) }}</span>
          </div>
          <div class="temporal-review-actions">
            <label>
              <span>确认偏移</span>
              <input
                v-model.number="selectedOffsetDays"
                type="number"
                :min="reviewRangeDays.min"
                :max="reviewRangeDays.max"
                :step="1 / 24"
              >
              <span>天</span>
            </label>
            <span class="temporal-picked">{{ formatOffset(selectedOffsetDays * 86400) }}</span>
            <button
              class="wk-btn"
              type="button"
              :disabled="!temporalValueValid || guard.temporalDecisionPendingId !== null"
              data-primary="true"
              @click="saveTemporalDecision('confirm')"
            >
              <AppIcon name="check" :size="14" />
              {{ guard.temporalDecisionPendingId === activeTemporalReview.claimId ? '保存中…' : '确认时间' }}
            </button>
            <button
              v-if="activeTemporalReview.overrideSeconds != null"
              class="wk-btn"
              type="button"
              :disabled="guard.temporalDecisionPendingId !== null"
              @click="saveTemporalDecision('clear')"
            >撤销定点</button>
          </div>
        </div>
      </div>
    </section>

    <div class="wk-cols guard-workspace" :style="{ gridTemplateColumns: '340px minmax(0, 1fr)' }">
      <!-- 告警列表 -->
      <div class="wk-pane" aria-label="告警列表">
        <div class="wk-head">
          <span>{{ tabs.find((t) => t.key === guard.tab)?.label }}</span>
          <span class="wk-head-push">{{ rows.length }} 条</span>
        </div>

        <button
          v-for="i in rows"
          :key="i.id"
          class="wk-row"
          type="button"
          role="option"
          :aria-selected="i.id === selected?.id"
          :style="{ minHeight: 'auto', padding: '7px var(--u3)', display: 'grid', gap: '3px', alignItems: 'start' }"
          @click="selectedId = i.id"
        >
          <span class="row" :style="{ gap: '6px', width: '100%' }">
            <span class="pill" :class="i.severity === 'high' ? 'pill-alert' : ''">
              {{ i.severity === 'high' ? '高' : '中' }}
            </span>
            <span :style="{ fontWeight: 700, color: 'var(--ink)' }">{{ i.category }}</span>
            <span class="wk-row-meta" :style="{ marginLeft: 'auto' }">{{ i.chapterRef }}</span>
          </span>
          <span :style="{ fontSize: 'var(--fs-sm)', color: 'var(--ink-2)', lineHeight: 1.55, whiteSpace: 'normal' }">
            {{ i.title }}
          </span>
        </button>

        <p v-if="!rows.length" :style="{ padding: 'var(--u5) var(--u3)', color: 'var(--ink-3)', lineHeight: 1.7 }">
          {{ guard.tab === 'resolved' ? '还没有处置记录。' : '当前分类暂时没有告警。' }}
        </p>
      </div>

      <!-- 证据与处置 -->
      <main class="wk-pane wk-pane-paper guard-detail" aria-label="告警详情">
        <GuardCoverage
          v-if="!USE_MOCK && guard.loaded && !guard.loadError && guard.loadedProjectId && guard.loadedProjectId === route.params.projectId &&
            !guard.scanRequestPending && !guard.timelineReflowPending && (scopedChapterId ? scopedRev : bodyCount)"
          :project-id="guard.loadedProjectId" :chapter-id="scopedChapterId" :checking="active"
          :updated-at="scopedChapterId ? scopedRun?.updatedAt : guard.overview.latestActivityAt"
        />
        <template v-if="selected">
          <div class="paper-bar">
            <span class="pill" :class="selected.severity === 'high' ? 'pill-alert' : ''">
              {{ selected.severity === 'high' ? '高' : '中' }}
            </span>
            <span :style="{ fontWeight: 700, color: 'var(--ink)', fontSize: 'var(--fs)' }">{{ selected.category }}</span>
            <span :style="{ color: 'var(--ink-3)' }">{{ selected.chapterRef }}</span>
            <span :style="{ marginLeft: 'auto' }" />
            <button class="wk-btn wk-btn-xs" type="button" @click="openIssueChapter(selected)">打开对应章节</button>
          </div>

          <div :style="{ maxWidth: '820px', padding: 'var(--u6)' }">
            <h2 :style="{ fontSize: 'var(--fs-xl)', fontWeight: 700, margin: '0 0 var(--u3)', lineHeight: 1.45 }">
              {{ selected.title }}
            </h2>
            <p
              v-if="selected.detail"
              :style="{ margin: '0 0 var(--u5)', fontSize: 'var(--fs-md)', lineHeight: 1.9, color: 'var(--ink-2)' }"
            >{{ selected.detail }}</p>

            <!-- 两处原文对照。本次命中用红边，被违反的旧文/设定用灰边 -->
            <template v-if="selected.evidence.length">
              <div class="wk-label" :style="{ marginBottom: 'var(--u3)' }">证据对照</div>
              <div
                v-for="(ev, n) in selected.evidence"
                :key="n"
                :style="{
                  borderLeft: '3px solid ' + (ev.accent ? 'var(--alert)' : 'var(--line-strong)'),
                  background: ev.accent ? 'var(--alert-soft)' : 'var(--panel-sunken)',
                  padding: 'var(--u3) var(--u4)', marginBottom: 'var(--u3)'
                }"
              >
                <div
                  :style="{
                    fontSize: 'var(--fs-xs)', fontWeight: 700, letterSpacing: '0.06em', marginBottom: '6px',
                    color: ev.accent ? 'var(--alert-ink)' : 'var(--ink-3)'
                  }"
                >{{ ev.label }}</div>
                <p :style="{ margin: 0, fontFamily: 'var(--font-prose)', fontSize: 'var(--fs-lg)', lineHeight: 1.95, color: 'var(--ink)' }">
                  {{ ev.text }}
                </p>
                <button
                  v-if="hasEvidenceAnchor(ev)"
                  class="wk-btn wk-btn-xs"
                  type="button"
                  :style="{ marginTop: 'var(--u2)' }"
                  @click="openIssueChapter(selected, ev)"
                >定位此证据</button>
              </div>
            </template>

            <div
              v-if="selectedResolution"
              class="guard-resolution-note"
              role="status"
              aria-live="polite"
            >
              <div class="guard-resolution-head">
                <strong>{{ selectedResolution.label }}</strong>
                <span>{{ new Date(selectedResolution.recordedAt).toLocaleString('zh-CN', { hour12: false }) }}</span>
              </div>
              <p>{{ selectedResolution.message }}</p>
              <p v-if="selectedResolution.followUp" class="guard-resolution-follow-up">{{ selectedResolution.followUp }}</p>
            </div>

            <div
              v-if="arbitrationCopy"
              :style="{
                marginTop: 'var(--u4)', padding: 'var(--u3) var(--u4)',
                borderLeft: '3px solid var(--line-strong)', background: 'var(--panel-sunken)'
              }"
              aria-live="polite"
            >
              <div :style="{ fontSize: 'var(--fs-sm)', fontWeight: 700, color: 'var(--ink)' }">
                {{ arbitrationCopy.label }}
              </div>
              <p :style="{ margin: '4px 0 0', fontSize: 'var(--fs-sm)', lineHeight: 1.7, color: 'var(--ink-2)' }">
                {{ arbitrationCopy.detail }}
              </p>
            </div>

            <!-- 处置。第一项是推荐动作，误报单独一条，用于持续调准 -->
            <div :style="{ marginTop: 'var(--u6)', paddingTop: 'var(--u4)', borderTop: 'var(--hair) solid var(--line)' }">
              <div class="wk-label" :style="{ marginBottom: 'var(--u3)' }">处置</div>
              <div class="row" :style="{ flexWrap: 'wrap', gap: 'var(--u2)' }">
                <button
                  v-for="(a, n) in selected.actions"
                  :key="a"
                  class="wk-btn"
                  type="button"
                  :data-primary="n === 0"
                  @click="act(selected, a, n)"
                >{{ a }}</button>
                <button
                  class="wk-btn"
                  type="button"
                  :style="{ marginLeft: 'auto', borderColor: 'transparent', color: 'var(--ink-3)' }"
                  @click="guard.resolve(selected.id, 'false_positive')"
                >这是误报</button>
              </div>
              <p :style="{ margin: 'var(--u3) 0 0', fontSize: 'var(--fs-sm)', color: 'var(--ink-3)', lineHeight: 1.7 }">
                处置只记录你的判断，不会替你静默改写正文或设定；需要后续动作时，状态会显示在上方。
              </p>
            </div>
          </div>
        </template>

        <section v-else class="guard-coverage">
          <h2>{{ incomplete ? scanStatus : '当前分类没有待处理项' }}</h2>
          <p v-if="guard.loadError">获取结果失败，请先刷新。</p>
          <p v-else-if="scopedRun?.status === 'failed'">{{ scopedRun.errorDetail || '这次扫描未能完成。' }}</p>
          <p v-else-if="!scopedChapterId && failedRuns.length">还有 {{ failedRuns.length }} 章扫描失败，当前结果未覆盖全书。</p>
          <p v-else-if="active">扫描仍在进行，结果会自动更新。</p>
          <p v-else-if="incomplete && guard.loaded">检查尚未覆盖当前正文，暂时无法判断是否存在冲突。</p>
          <p v-else-if="guard.loaded">本次检查已结束。没有告警时，仍需留意缺少时间证据的情节。</p>
          <button v-if="!scopedChapterId && failedRuns.length && !showFailures" class="wk-btn" type="button"
            @click="showFailures = true">选择要重试的章节</button>
        </section>
      </main>
    </div>
  </div>
</template>

<style scoped>
.guard-scan { display: grid; align-content: center; gap: 9px; background: var(--panel-sunken); padding: 12px 16px; }
.guard-status, .guard-controls, .guard-notice, .failed-title { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.guard-controls { max-width: 380px; }
.guard-status strong { font-size: 14px; }
.guard-status span, .failed-list button span:nth-child(2) { color: var(--ink-3); font-size: 13px; }
.guard-coverage { max-width: 560px; padding: 56px 24px; }
.guard-coverage h2 { margin: 0; font: 600 22px/1.5 var(--font-prose); }
.guard-coverage p { color: var(--ink-2); line-height: 1.8; margin: 12px 0 18px; }
.guard-notice, .failed-chapters { padding: 10px 16px; background: var(--panel); border-bottom: 1px solid var(--line); }
.guard-notice[role=alert] { color: var(--alert-ink); background: var(--alert-soft); }
.failed-title { justify-content: space-between; margin-bottom: 8px; }
.failed-list { max-height: min(28vh, 260px); overflow: auto; }
.failed-list button { width: 100%; display: grid; grid-template-columns: minmax(115px, 1fr) 2fr auto; text-align: left; align-items: center;
  gap: 6px 18px; padding: 11px 4px; border: 0; border-top: 1px solid var(--line); background: transparent; color: var(--ink); cursor: pointer; line-height: 1.6; }
.failed-list button:hover { background: var(--panel-sunken); }
.failed-list button span:last-child { color: var(--primary); }
@media (max-width: 760px) {
  .failed-list button { grid-template-columns: 1fr auto; }
  .failed-list button span:nth-child(2) { grid-column: 1 / -1; grid-row: 2; }
  .guard-coverage { padding: 26px 16px; }
}
.guard-chapter-scope { min-height: 38px; display: flex; align-items: center; justify-content: space-between; gap: var(--u3); padding: 6px var(--u4); border-bottom: var(--hair) solid var(--line-strong); background: var(--panel); color: var(--ink-3); font-size: var(--fs-sm); }
.guard-chapter-scope span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.guard-chapter-scope strong { margin-right: 8px; color: var(--alert-ink); }
.temporal-review {
  border-bottom: var(--rule) solid var(--line-strong);
  background: var(--panel);
}

.temporal-review-head {
  min-height: 34px;
  display: flex;
  align-items: center;
  gap: var(--u3);
  padding: 6px var(--u4);
  border-bottom: var(--hair) solid var(--line);
  color: var(--ink-3);
  font-size: var(--fs-sm);
}

.temporal-review-error { margin-left: auto; color: var(--alert-ink); }
.temporal-review-body { display: grid; grid-template-columns: 230px minmax(0, 1fr); min-height: 126px; }
.temporal-review-list { border-right: var(--hair) solid var(--line-strong); overflow: auto; max-height: 164px; }
.temporal-review-list button {
  width: 100%; min-height: 42px; display: grid; grid-template-columns: auto 1fr auto; align-items: center;
  gap: var(--u2); padding: 7px var(--u3); border: 0; border-bottom: var(--hair) solid var(--line);
  background: transparent; color: var(--ink-2); text-align: left; cursor: pointer;
}
.temporal-review-list button[aria-selected="true"] { background: var(--panel-sunken); box-shadow: inset 2px 0 var(--alert); }
.temporal-review-list strong { color: var(--ink); font-size: var(--fs-sm); overflow: hidden; text-overflow: ellipsis; }
.temporal-review-list small { color: var(--ink-3); }
.temporal-review-editor { padding: var(--u3) var(--u4); display: grid; align-content: center; gap: var(--u3); }
.temporal-review-copy { display: flex; align-items: baseline; gap: var(--u3); }
.temporal-review-copy strong { color: var(--ink); }
.temporal-review-copy span { color: var(--ink-3); font-size: var(--fs-sm); }
.temporal-scale { display: grid; grid-template-columns: 78px minmax(160px, 1fr) 78px; align-items: center; gap: var(--u2); }
.temporal-scale span { color: var(--ink-3); font-family: var(--font-mono); font-size: var(--fs-xs); white-space: nowrap; }
.temporal-scale span:last-child { text-align: right; }
.temporal-scale input { width: 100%; accent-color: var(--alert); }
.temporal-review-actions { display: flex; align-items: center; gap: var(--u2); }
.temporal-review-actions label { display: flex; align-items: center; gap: 6px; color: var(--ink-3); font-size: var(--fs-sm); }
.temporal-review-actions input[type="number"] { width: 88px; min-height: 30px; border: var(--hair) solid var(--line-strong); background: var(--canvas); color: var(--ink); padding: 4px 7px; }
.temporal-picked { margin-right: auto; color: var(--ink-2); font-family: var(--font-mono); font-size: var(--fs-sm); }
.guard-resolution-note { margin-top: var(--u4); padding: var(--u3) var(--u4); border-left: 3px solid var(--primary); background: var(--primary-soft); color: var(--ink-2); }
.guard-resolution-head { display: flex; align-items: baseline; gap: var(--u3); }
.guard-resolution-head strong { color: var(--ink); }
.guard-resolution-head span { color: var(--ink-3); font-size: var(--fs-xs); }
.guard-resolution-note p { margin: 5px 0 0; font-size: var(--fs-sm); line-height: 1.65; }
.guard-resolution-note .guard-resolution-follow-up { color: var(--primary-ink, var(--ink-2)); }

@media (max-width: 760px) {
  .temporal-review-head { flex-wrap: wrap; }
  .temporal-review-error { width: 100%; margin-left: 0; }
  .temporal-review-body { grid-template-columns: 1fr; }
  .temporal-review-list { display: flex; max-height: none; overflow-x: auto; border-right: 0; border-bottom: var(--hair) solid var(--line-strong); }
  .temporal-review-list button { min-width: 210px; border-right: var(--hair) solid var(--line); border-bottom: 0; }
  .temporal-review-copy { align-items: flex-start; flex-direction: column; gap: 3px; }
  .temporal-scale { grid-template-columns: 64px minmax(120px, 1fr) 64px; }
  .temporal-review-actions { flex-wrap: wrap; }
  .temporal-picked { width: 100%; order: 3; }
}
</style>
