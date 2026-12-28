<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { chapterSummaryApi, type ChapterSummary } from '@/api/consistency'
import { ApiError } from '@/api/http'
import type { ConsistencyRunOverview } from '@/types'
import { shortTitle } from '@/components/layout/manuscript-title'

const props = defineProps<{
  projectId: string
  chapterId: string | null
  runs: ConsistencyRunOverview[]
}>()
const emit = defineEmits<{ reload: [] }>()
const eligible = computed(() => props.runs.filter(run =>
  (!props.chapterId || props.chapterId === run.chapterId) &&
  run.status === 'completed' && run.phases.summary === 'succeeded'
))
const dialog = ref<HTMLDialogElement>()
const selected = ref('')
const current = computed(() => eligible.value.find(run => run.chapterId === selected.value))
const view = ref<ChapterSummary>()
const submitting = ref(false)
const error = ref('')
const stale = ref(false)
const pending = computed(() => view.value?.state === 'queued' || view.value?.state === 'running')
let controller: AbortController | undefined
let timer: ReturnType<typeof setTimeout> | undefined

function stop() {
  controller?.abort()
  clearTimeout(timer)
  submitting.value = false
}

function close() {
  stop()
  if (dialog.value?.open) dialog.value.close()
  view.value = undefined
  error.value = ''
  selected.value = ''
}

function open() {
  selected.value = eligible.value[0]?.chapterId || ''
  dialog.value?.showModal()
  void load()
}

async function load(approved?: ChapterSummary) {
  const run = current.value
  if (!run || !dialog.value?.open) return
  stop()
  const request = new AbortController()
  controller = request
  error.value = ''
  stale.value = false
  submitting.value = Boolean(approved)
  try {
    const next = approved
      ? await chapterSummaryApi.refresh(props.projectId, run.chapterId, approved, request.signal)
      : await chapterSummaryApi.read(props.projectId, run.chapterId, run.bodyRev, request.signal)
    if (request.signal.aborted) return
    view.value = next
    if (pending.value) timer = setTimeout(() => void load(), 3000)
  } catch (cause) {
    if (request.signal.aborted) return
    view.value = undefined
    stale.value = cause instanceof ApiError && (cause.status === 409 || cause.status === 403)
    error.value = stale.value
      ? '正文、摘要、模型或权限已变更，请刷新检查记录。'
      : '暂时无法确认摘要状态，请重新读取。重新读取不会调用模型。'
  } finally {
    if (!request.signal.aborted) submitting.value = false
  }
}

function selectChapter() {
  view.value = undefined
  void load()
}

function refresh() {
  const approved = view.value
  const run = current.value
  if (!run || !approved || approved.body_rev !== run.bodyRev || submitting.value || pending.value) return
  if (window.confirm(
    '仅重新生成第 ' + run.chapterIndex + ' 章已保存版本 ' + run.bodyRev + ' 的摘要？\n' +
    '将调用 ' + approved.model + '，长章可能分多次调用并产生上游费用。平台承担费用，不扣个人积分。\n' +
    '新摘要成功后替换旧摘要，失败保留原摘要。不会修改正文、重新提取事实或运行规则扫描。'
  )) void load(approved)
}

function reload() {
  if (stale.value) {
    close()
    emit('reload')
  } else {
    void load()
  }
}

watch([() => props.projectId, () => props.chapterId], close)
watch([() => current.value?.chapterId, () => current.value?.bodyRev], ([id, rev], [oldId, oldRev]) => {
  if (oldId && dialog.value?.open && (!id || (oldId === id && rev !== oldRev))) close()
})
onBeforeUnmount(stop)
</script>

<template>
  <button v-if="eligible.length" type="button" class="wk-btn" @click="open">
    {{ chapterId ? '本章摘要' : '章节摘要' }}
  </button>
  <dialog ref="dialog" class="chapter-summary" aria-labelledby="chapter-summary-title" @close="close">
    <header>
      <h2 id="chapter-summary-title">章节摘要</h2>
      <button class="wk-btn" type="button" aria-label="关闭摘要" @click="close">关闭</button>
    </header>
    <select v-model="selected" aria-label="选择已完成检查的章节" :disabled="submitting" @change="selectChapter">
      <option v-for="run in eligible" :key="run.chapterId" :value="run.chapterId">
        第 {{ run.chapterIndex }} 章 · {{ shortTitle(run.chapterTitle, '章') || '未命名' }}
      </option>
    </select>
    <template v-if="view">
      <p class="summary-meta">正文版本 {{ view.body_rev }} · 当前生效的摘要</p>
      <p v-if="view.language_warning" class="summary-warning">摘要可能为空或与正文语言不符。请对照原文核对人名、地名和称谓。</p>
      <div class="summary-text">{{ view.summary }}</div>
      <p v-if="pending" role="status">
        {{ view.state === 'queued' ? '摘要已排队' : '正在生成新摘要' }}，完成前仍使用原摘要。可以关闭窗口。
      </p>
      <p v-else-if="view.state === 'failed'" role="alert">上次更新未完成，原摘要已保留。你可以单独重试。</p>
      <p v-else-if="view.state === 'succeeded'" role="status">新摘要已生效。</p>
      <footer>
        <span>仅更新摘要，不修改正文或重扫事实。调用模型可能产生上游费用。</span>
        <button type="button" class="wk-btn" data-primary="true" :disabled="submitting || pending" @click="refresh">
          {{ submitting ? '正在提交…' : pending ? '更新中…' : '仅重新生成摘要' }}
        </button>
      </footer>
    </template>
    <div v-else-if="error" role="alert">
      <p>{{ error }}</p>
      <button class="wk-btn" type="button" @click="reload">{{ stale ? '刷新检查记录' : '重新读取' }}</button>
    </div>
    <p v-else role="status">正在读取已保存的摘要…</p>
  </dialog>
</template>

<style scoped>
.summary-warning { color: var(--alert); line-height: 1.7; }
.chapter-summary { width: min(36rem, calc(100vw - 2rem)); max-height: 86dvh; margin: auto; padding: 22px; box-sizing: border-box;
  overflow: auto; color: var(--ink); background: var(--panel); border: 1px solid var(--line-strong); border-radius: 14px; }
.chapter-summary::backdrop { background: rgb(12 24 34 / 38%); }
header, footer { display: flex; justify-content: space-between; gap: 14px; align-items: center; }
h2 { margin: 0; font-size: 18px; }
select { margin-top: 18px; padding: 9px; width: 100%; border: 1px solid var(--line-strong); border-radius: 7px;
  background: var(--panel); color: var(--ink); font: inherit; }
p, footer span { color: var(--ink-2); font-size: var(--fs-sm); line-height: 1.65; }
[role=alert], [role=alert] p { color: var(--alert-ink); }
.summary-meta { margin: 16px 0 6px; color: var(--ink-3); }
.summary-text { font: 16px/1.9 var(--font-prose); overflow-wrap: anywhere; white-space: pre-wrap; }
footer { border-top: 1px solid var(--line); margin-top: 18px; padding-top: 16px; }
footer button { flex: none; }
@media (max-width: 520px) { footer { flex-direction: column; align-items: stretch; } }
</style>
