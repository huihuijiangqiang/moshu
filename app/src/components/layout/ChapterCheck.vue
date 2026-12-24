<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue'
import { storyHooksApi } from '@/api/story-hooks'
import AppIcon from '@/components/ui/AppIcon.vue'
import { useGuardStore } from '@/stores/guard'
import { useProjectStore } from '@/stores/project'
import type { GenerationDraftSummary, ReviewWorkspace, StoryHook } from '@/types'

type Target = 'outline' | 'drafts' | 'hooks' | 'guard' | 'review'
type RecordState = { text: string; attention?: boolean }

const props = defineProps<{
  saveLabel: string
  online: boolean
  drafts?: GenerationDraftSummary[]
  draftsLoading?: boolean
  draftsError?: string | boolean
  reviewWorkspace?: ReviewWorkspace
  reviewLoading?: boolean
  reviewError?: string
}>()
const emit = defineEmits<{ open: [target: Target] }>()

const project = useProjectStore()
const guard = useGuardStore()
const projectId = computed(() => project.project?.id)
const chapter = computed(() => project.active)
const panelId = useId()
const expanded = ref(false)
const hooks = ref<StoryHook[]>()
const hooksFailed = ref(false)

watch([projectId, () => chapter.value?.id], () => { expanded.value = false })

// Only the ledger isn't already loaded by the writing workspace.
watch([expanded, projectId, () => props.online], async ([show, id, online], _, onCleanup) => {
  hooks.value = undefined
  hooksFailed.value = false
  if (!show || !id || !online) return
  let current = true
  onCleanup(() => { current = false })
  try {
    const rows = await storyHooksApi.list(id, ['open', 'deferred'])
    if (current) hooks.value = rows
  } catch {
    if (current) hooksFailed.value = true
  }
})

const unchecked = { text: '尚未检查' }
const offline = { text: '离线，尚未检查' }
const loading = { text: '读取中…' }
const unavailable = { text: '读取失败，尚未检查' }

const outlineState = computed<RecordState>(() => {
  if (chapter.value?.bodyNeedsRevision) return { text: '章纲已更新，正文待调整', attention: true }
  const count = chapter.value?.outline.length
  return { text: count ? `${count} 个节点` : '尚未填写' }
})

const draftState = computed<RecordState>(() => {
  if (!props.online) return offline
  if (props.draftsLoading) return loading
  if (props.draftsError) return unavailable
  if (!props.drafts) return unchecked
  const drafts = props.drafts.filter(d => d.chapterId === chapter.value?.id && d.projectId === projectId.value)
  if (!drafts.length && props.drafts.length) return unchecked
  const waiting = drafts.filter(d => d.status === 'ready' || d.status === 'failed').length
  const streaming = drafts.filter(d => d.status === 'streaming').length
  if (waiting) return { text: `${waiting} 份待处理${streaming ? ` · ${streaming} 份生成中` : ''}`, attention: true }
  return { text: streaming ? `${streaming} 份生成中` : '暂无待处理候选' }
})

const reviewState = computed<RecordState>(() => {
  if (!props.online) return offline
  if (props.reviewLoading) return loading
  if (props.reviewError) return unavailable
  const workspace = props.reviewWorkspace
  if (!workspace || workspace.chapterId !== chapter.value?.id) return unchecked
  const round = workspace.rounds[0]
  if (!round) return { text: '尚未送审' }
  const count = round.comments.filter(comment => comment.status === 'open').length
  const status = { submitted: '审稿中', approved: '已通过', changes_requested: '需修改', superseded: '已被替代' }
  const label = round.stale ? '旧版意见' : `第 ${round.submittedBodyRevision} 版${status[round.status]}`
  return {
    text: count ? `${label} · ${count} 条批注待处理` : label,
    attention: count > 0 || round.stale || round.status === 'changes_requested'
  }
})

const hookState = computed<RecordState>(() => {
  if (!props.online) return offline
  if (hooksFailed.value) return unavailable
  if (!chapter.value || !projectId.value) return unchecked
  if (!hooks.value) return loading
  // The ledger stores a one-based chapter number. Chapter.index is a sparse sort key.
  const index = chapter.value.index
  const number = project.chapters.filter(c => c.index <= index).length
  const due = hooks.value.filter(h => h.projectId === projectId.value
    && (h.status === 'open' || h.status === 'deferred') && h.payoffByChapter === number)
  return due.length
    ? { text: `${due.length} 条计划本章回收`, attention: true }
    : { text: '本章没有到期伏笔' }
})

const guardState = computed<RecordState>(() => {
  if (!props.online) return offline
  if (!chapter.value?.words) return { text: '正文为空，尚未检查' }
  if (guard.loadedProjectId !== projectId.value) return unchecked
  const count = guard.open.filter(issue => issue.chapterId === chapter.value?.id).length
  if (count) return { text: `${count} 条记录待核对`, attention: true }
  const run = guard.overview.runs.find(r => r.chapterId === chapter.value?.id)
  if (!run) return unchecked
  if (run.status === 'failed') return { text: '上次检查失败' }
  if (run.status !== 'completed') return { text: '检查中…' }
  return { text: `第 ${run.bodyRev} 版暂无待办` }
})

const rows = computed<Array<{ target: Target; label: string } & RecordState>>(() => [
  { target: 'outline', label: '章纲', ...outlineState.value },
  { target: 'drafts', label: '候选稿', ...draftState.value },
  { target: 'hooks', label: '伏笔', ...hookState.value },
  { target: 'guard', label: '一致性', ...guardState.value },
  { target: 'review', label: '审稿', ...reviewState.value }
])
</script>

<template>
  <section v-if="chapter" class="chapter-check" aria-label="本章检查">
    <button
      class="check-toggle" type="button" :aria-expanded="expanded" :aria-controls="expanded ? panelId : undefined"
      @click="expanded = !expanded"
    >
      <AppIcon name="list" :size="16" />
      <strong>本章检查</strong>
      <span class="check-save">{{ saveLabel }}</span>
      <AppIcon class="check-arrow" name="chevron" :size="14" />
    </button>
    <div v-if="expanded" :id="panelId" class="check-records" aria-live="polite">
      <button
        v-for="row in rows" :key="row.target" class="check-row" type="button"
        :data-target="row.target" :data-attention="row.attention" @click="emit('open', row.target)"
      >
        <span>{{ row.label }}</span>
        <span class="check-status">{{ row.text }}</span>
        <AppIcon name="chevron" :size="13" />
      </button>
    </div>
  </section>
</template>

<style scoped>
.chapter-check {
  margin-top: var(--u6);
  border-top: var(--hair) solid var(--primary-line);
  font: var(--fs)/1.55 var(--font-ui);
  background: var(--paper);
}
.check-toggle, .check-row {
  display: flex;
  align-items: center;
  gap: var(--u2);
  width: 100%;
  min-height: 40px;
  padding: var(--u2);
  border: 0;
  background: transparent;
  font: inherit;
  text-align: left;
  color: var(--primary);
  cursor: pointer;
}
.check-toggle strong, .check-row > :first-child, .chapter-check svg { flex-shrink: 0; }
.check-toggle[aria-expanded="true"] .check-arrow { transform: rotate(90deg); }
.check-save, .check-status {
  margin-left: auto;
  text-align: right;
  color: var(--ink-2);
  font-size: var(--fs-sm);
  font-variant-numeric: tabular-nums;
}
.check-row { border-top: var(--hair) solid var(--line); color: var(--ink); }
.check-row svg { color: var(--ink-3); }
.check-row[data-attention="true"] .check-status { font-weight: 600; color: var(--primary); }
.check-row:hover, .check-toggle:hover { background: var(--primary-soft); }
.check-row:focus-visible, .check-toggle:focus-visible { outline: 2px solid var(--primary); outline-offset: -2px; }
</style>
