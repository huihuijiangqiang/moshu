import { request } from './http'

export interface ChapterSummary {
  body_rev: number
  summary_revision: string
  summary: string
  language_warning?: boolean
  model: string
  state: 'ready' | 'queued' | 'running' | 'failed' | 'succeeded'
  queued: boolean
}

function summaryPath(projectId: string, chapterId: string) {
  return '/consistency/projects/' + encodeURIComponent(projectId) +
    '/chapters/' + encodeURIComponent(chapterId) + '/summary'
}

export const chapterSummaryApi = {
  read(projectId: string, chapterId: string, bodyRev: number, signal: AbortSignal) {
    return request<ChapterSummary>(summaryPath(projectId, chapterId) + '?body_rev=' + bodyRev, {
      signal, cache: 'no-store'
    })
  },
  refresh(projectId: string, chapterId: string, approved: ChapterSummary, signal: AbortSignal) {
    return request<ChapterSummary>(summaryPath(projectId, chapterId) + '/refresh', {
      method: 'POST', signal,
      body: JSON.stringify({
        body_rev: approved.body_rev,
        summary_revision: approved.summary_revision,
        confirm_model_usage: true
      })
    })
  }
}
