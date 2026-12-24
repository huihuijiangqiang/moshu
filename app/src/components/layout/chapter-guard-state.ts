import type { Chapter, GuardIssue, GuardOverview } from '@/types'

interface GuardRecords {
  loadedProjectId: string | null
  overview: GuardOverview
  open: GuardIssue[]
}

export function chapterGuardState(
  chapter: Chapter | null,
  projectId: string | undefined,
  guard: GuardRecords,
  online: boolean
): { text: string; attention?: boolean } {
  if (!online) return { text: '离线，尚未检查' }
  if (!chapter || !projectId || guard.loadedProjectId !== projectId) return { text: '尚未检查' }
  if (!chapter.words) return { text: '正文为空，尚未检查' }

  // Project-wide counters include unrelated chapters. Use the latest run for this chapter only.
  const run = guard.overview.runs.find(item => item.chapterId === chapter.id)
  const count = guard.open.filter(issue => issue.chapterId === chapter.id).length
  const pending = count ? `${count} 条记录待核对` : ''
  const withPending = (label: string) => pending ? `${label} · ${pending}` : label

  if (run?.status === 'failed') return { text: withPending('上次检查失败'), attention: true }
  if (run?.status === 'pending') return { text: withPending('等待检查'), attention: !!count }
  if (run && ['extracting', 'summarizing', 'scanning', 'running'].includes(run.status)) {
    return { text: withPending('检查中…'), attention: !!count }
  }
  if (pending) return { text: pending, attention: true }
  if (run?.status === 'completed') return { text: `第 ${run.bodyRev} 版暂无待办` }
  return { text: '尚未检查' }
}
