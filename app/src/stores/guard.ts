import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { contentApi } from '@/api/content'
import { ApiError } from '@/api/http'
import type { GuardIssue, GuardKind, GuardOverview, GuardResolutionAction, TemporalReviewItem, TimelineReflowResult } from '@/types'

export interface GuardResolutionRecord {
  action: GuardResolutionAction
  label: string
  message: string
  followUp?: string
  recordedAt: string
}

const RESOLUTION_RECORDS: Record<GuardResolutionAction, Omit<GuardResolutionRecord, 'action' | 'recordedAt'>> = {
  accept_old_fact: {
    label: '已采用原设定',
    message: '后续正文应以已有设定为准。',
    followUp: '如正文仍未修改，请打开对应章节并重新扫描。'
  },
  accept_new_fact: {
    label: '已采用本章新事实',
    message: '处置决定已记录，设定库需要按本章事实核对。',
    followUp: '请在设定库确认条目描述和状态，再重新扫描。'
  },
  intentional_exception: {
    label: '已标记为有意例外',
    message: '这处差异按作者意图保留，不会自动改动正文或设定。'
  },
  false_positive: {
    label: '已标记为误报',
    message: '这条告警已从待处理列表移出，仅保留处置记录用于复盘。'
  },
  fixed_in_body: {
    label: '已标记正文修正',
    message: '处置决定已记录，正文修改需要由作者完成。',
    followUp: '修改正文并保存后重新扫描，确认这条告警不再出现。'
  },
  defer: {
    label: '已暂缓处理',
    message: '这条告警已记录为稍后处理。'
  }
}

const EMPTY_OVERVIEW: GuardOverview = {
  status: 'idle', queued: 0, running: 0, completed: 0, failed: 0,
  outboxPending: 0, outboxDeadLetter: 0, runs: []
}

type ScanTarget = { chapterId: string; rev: number; retry: boolean } | { failed: Record<string, number> } | { relink: true }

export const useGuardStore = defineStore('guard', () => {
  const issues = ref<GuardIssue[]>([])
  const tab = ref<GuardKind | 'resolved'>('conflict')
  const scanning = ref(false)
  const scanRequestPending = ref(false)
  const scanNotice = ref('')
  const scanError = ref('')
  const loadError = ref('')
  const timelineReflowPending = ref(false)
  const timelineReflowResult = ref<TimelineReflowResult | null>(null)
  const timelineReflowError = ref<string | null>(null)
  const temporalReviews = ref<TemporalReviewItem[]>([])
  const temporalDecisionPendingId = ref<number | null>(null)
  const temporalDecisionError = ref<string | null>(null)
  const loaded = ref(false)
  const loadedProjectId = ref<string | null>(null)
  const resolutions = ref<Record<string, GuardResolutionRecord>>({})
  const overview = ref<GuardOverview>({ ...EMPTY_OVERVIEW })
  let polling: Promise<void> | null = null
  let pollingProjectId: string | null = null
  let pollingGeneration = 0
  let refreshGeneration = 0
  let scanGeneration = 0
  let timelineReflowGeneration = 0
  let temporalDecisionGeneration = 0

  const open = computed(() => issues.value.filter((i) => !i.resolved))
  const counts = computed(() => ({
    conflict: open.value.filter((i) => i.kind === 'conflict').length,
    foreshadow: open.value.filter((i) => i.kind === 'foreshadow').length,
    'pending-entry': open.value.filter((i) => i.kind === 'pending-entry').length,
    resolved: issues.value.filter((i) => i.resolved).length
  }))

  const visible = computed(() =>
    tab.value === 'resolved'
      ? issues.value.filter((i) => i.resolved)
      : open.value.filter((i) => i.kind === tab.value)
  )

  /** 侧栏提醒：只取最紧要的三条，不要把整份报告塞进写作界面 */
  const topThree = computed(() =>
    [...open.value].sort((a, b) => (a.severity === b.severity ? 0 : a.severity === 'high' ? -1 : 1)).slice(0, 3)
  )

  function hasActiveWork(value: GuardOverview) {
    return value.outboxPending > 0 || value.queued > 0 || value.running > 0
  }

  async function refresh(projectId: string) {
    const version = ++refreshGeneration
    try {
      const [nextIssues, nextOverview, nextReviews] = await Promise.all([
        contentApi.listGuardIssues(projectId),
        contentApi.getGuardOverview(projectId),
        contentApi.listTemporalReviews(projectId)
      ])
      if (version !== refreshGeneration || loadedProjectId.value !== projectId) return
      issues.value = nextIssues
      overview.value = nextOverview
      temporalReviews.value = nextReviews
      loadError.value = ''
      loaded.value = true
    } catch {
      if (version === refreshGeneration && loadedProjectId.value === projectId) {
        loadError.value = '未能读取最新检查结果，请刷新。'
      }
    }
  }

  function pollUntilSettled(projectId: string, firstDelay = 250) {
    if (polling && pollingProjectId === projectId) return polling
    if (polling) {
      polling = null
      pollingProjectId = null
    }
    const generation = ++pollingGeneration
    scanning.value = true
    const current = (async () => {
      let first = true
      while (true) {
        await new Promise((resolve) => setTimeout(resolve, first ? firstDelay : 2000))
        first = false
        if (generation !== pollingGeneration || loadedProjectId.value !== projectId) return
        await refresh(projectId)
        if (loadError.value || !hasActiveWork(overview.value)) return
      }
    })()
    polling = current
    pollingProjectId = projectId
    void current
      .finally(() => {
        if (polling === current) {
          polling = null
          pollingProjectId = null
          scanning.value = false
        }
      })
      .catch(() => undefined)
    return current
  }

  async function load(projectId = 'p1', force = false) {
    if (!force && loaded.value && loadedProjectId.value === projectId) {
      if (hasActiveWork(overview.value)) void pollUntilSettled(projectId).catch(() => undefined)
      return
    }
    if (loadedProjectId.value !== projectId) {
      ++pollingGeneration
      ++scanGeneration
      polling = null
      pollingProjectId = null
      scanning.value = false
      scanRequestPending.value = false
      loaded.value = false
      loadError.value = ''
      scanError.value = ''
      scanNotice.value = ''
      issues.value = []
      overview.value = { ...EMPTY_OVERVIEW }
      tab.value = 'conflict'
      ++timelineReflowGeneration
      ++temporalDecisionGeneration
      timelineReflowPending.value = false
      timelineReflowResult.value = null
      timelineReflowError.value = null
      temporalReviews.value = []
      temporalDecisionPendingId.value = null
      temporalDecisionError.value = null
      resolutions.value = {}
      // Mark the route target before I/O so a late request from the previous
      // project cannot refresh its data back into this shared store.
      loadedProjectId.value = projectId
    }
    await refresh(projectId)
    if (projectId === loadedProjectId.value && !loadError.value && hasActiveWork(overview.value)) {
      void pollUntilSettled(projectId).catch(() => undefined)
    }
  }

  async function rescan(target?: ScanTarget) {
    const projectId = loadedProjectId.value
    if (!projectId || scanRequestPending.value || overview.value.canRunGuard === false) return
    const version = ++scanGeneration
    scanRequestPending.value = true
    scanNotice.value = ''
    scanError.value = ''
    try {
      if (target && 'relink' in target) {
        const result = await contentApi.relinkCodex(projectId)
        if (version !== scanGeneration) return
        scanNotice.value = result.claims_changed
          ? `已为 ${result.chapters_changed} 章的 ${result.claims_changed} 条事实补齐设定关联。` +
            (result.rescans_queued ? `已安排 ${result.rescans_queued} 章进行本地规则检查。` : '')
          : result.claims_examined
            ? '没有新的唯一匹配。请确认设定名称和别名，重名条目不会自动关联。'
            : '当前没有待关联的正文事实。'
      } else if (target && 'chapterId' in target) {
        await contentApi.scanChapter(target.chapterId, target.rev, target.retry)
        if (version !== scanGeneration) return
        scanNotice.value = '本章扫描已提交，可在任务中心查看进度。'
      } else {
        const result = target ? await contentApi.scanProject(projectId, target.failed) : await contentApi.scanProject(projectId)
        if (version !== scanGeneration) return
        scanNotice.value = result.queued ? `已将 ${result.queued} 章加入扫描队列。` : '没有可加入队列的新任务。'
      }
    } catch (error) {
      if (version !== scanGeneration) return
      scanError.value = error instanceof ApiError && error.status === 409
        ? '正文或任务状态已变化，请核对最新版本。'
        : error instanceof ApiError && error.status === 422
          ? '当前版本没有可扫描的正文。'
          : '未能确认下发结果，请先检查任务状态。'
    } finally {
      if (version === scanGeneration) {
        await load(projectId, true)
        if (version === scanGeneration) scanRequestPending.value = false
      }
    }
  }

  async function reflowTimeline() {
    const projectId = loadedProjectId.value
    if (!projectId || timelineReflowPending.value) return
    const generation = ++timelineReflowGeneration
    timelineReflowPending.value = true
    timelineReflowError.value = null
    try {
      const result = await contentApi.reflowProjectTimeline(projectId)
      if (generation !== timelineReflowGeneration || loadedProjectId.value !== projectId) return
      timelineReflowResult.value = result
      await refresh(projectId)
      if (hasActiveWork(overview.value)) {
        void pollUntilSettled(projectId).catch(() => undefined)
      }
    } catch {
      if (generation === timelineReflowGeneration && loadedProjectId.value === projectId) {
        timelineReflowError.value = '时间线重算失败，请稍后重试。'
      }
    } finally {
      if (generation === timelineReflowGeneration) timelineReflowPending.value = false
    }
  }

  async function decideTemporalReview(
    item: TemporalReviewItem,
    action: 'confirm' | 'clear',
    offsetSeconds?: number
  ) {
    const projectId = loadedProjectId.value
    if (!projectId || temporalDecisionPendingId.value !== null) return false
    const generation = ++temporalDecisionGeneration
    temporalDecisionPendingId.value = item.claimId
    temporalDecisionError.value = null
    try {
      const result = await contentApi.decideTemporalReview(
        projectId,
        item.claimId,
        action,
        item.overrideVersion,
        offsetSeconds
      )
      if (generation !== temporalDecisionGeneration || loadedProjectId.value !== projectId) return false
      const index = temporalReviews.value.findIndex((row) => row.claimId === item.claimId)
      if (index >= 0) temporalReviews.value[index] = result.item
      timelineReflowResult.value = result.reflow
      await refresh(projectId)
      if (hasActiveWork(overview.value)) void pollUntilSettled(projectId).catch(() => undefined)
      return true
    } catch (error) {
      if (generation !== temporalDecisionGeneration || loadedProjectId.value !== projectId) return false
      temporalDecisionError.value = error instanceof ApiError && error.status === 409
        ? '这条时间已被其他编辑修改，已重新载入最新值。'
        : '时间确认未保存，请检查取值后重试。'
      await refresh(projectId).catch(() => undefined)
      return false
    } finally {
      if (generation === temporalDecisionGeneration && loadedProjectId.value === projectId) {
        temporalDecisionPendingId.value = null
      }
    }
  }

  async function resolve(id: string, action: GuardResolutionAction = 'defer') {
    const projectId = loadedProjectId.value
    const i = issues.value.find((item) => item.id === id)
    if (!projectId || !i) return
    await contentApi.resolveGuardIssue(projectId, id, i.issueRev ?? 1, action)
    i.resolved = true
    resolutions.value[id] = {
      action,
      ...RESOLUTION_RECORDS[action],
      recordedAt: new Date().toISOString()
    }
  }

  return {
    issues, tab, loaded, loadError, scanning, scanRequestPending, scanNotice, scanError, timelineReflowPending,
    timelineReflowResult, timelineReflowError, temporalReviews,
    temporalDecisionPendingId, temporalDecisionError, overview, open, counts, visible, resolutions,
    topThree, load, rescan, reflowTimeline, decideTemporalReview, resolve, loadedProjectId
  }
})
