<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ApiError } from '@/api/http'
import { manuscriptApi } from '@/api/generation'
import type { ManuscriptReview, OutlineDecision } from '@/types'
import EvidenceChecks from './EvidenceChecks.vue'

const props = defineProps<{
  chapterId: string
  revision?: number
  outlineRevision?: number
  outline: string[]
  online: boolean
}>()
const emit = defineEmits<{ locate: [chapterId: string, bodyRev: number, paragraph: number] }>()
const report = ref<ManuscriptReview | null>(null)
const busy = ref(false)
const saving = ref<number | null>(null)
const saved = ref<number | null>(null)
const error = ref('')
let pending: AbortController | undefined

const pendingPhases = computed(() => {
  const data = report.value
  if (!data) return ''
  return [
    ['人物事实', data.extractState],
    ['摘要', data.summaryState],
    ['守卫扫描', data.scanState]
  ].filter(([, value]) => value && value !== 'succeeded')
    .map(([label, value]) => label + (value === 'failed' ? '失败' : '未完成')).join('、')
})

function reset() {
  pending?.abort()
  pending = undefined
  report.value = null
  busy.value = false
  saving.value = null
  saved.value = null
  error.value = ''
}

watch(() => [props.chapterId, props.revision, props.outlineRevision, JSON.stringify(props.outline), props.online], reset)
onBeforeUnmount(reset)

async function review() {
  if (busy.value || saving.value !== null || !props.online) return
  saved.value = null
  const controller = new AbortController()
  pending = controller
  busy.value = true
  error.value = ''
  try {
    const data = await manuscriptApi.review(props.chapterId, controller.signal)
    if (controller.signal.aborted) return
    if (data.chapterId !== props.chapterId || (props.revision != null && props.revision !== data.bodyRev)
        || (data.outlineRevision != null && props.outlineRevision != null && props.outlineRevision !== data.outlineRevision)) {
      report.value = null
      error.value = '正文或章纲版本有变化，请同步后再核对。'
      return
    }
    report.value = data
  } catch (e) {
    if (controller.signal.aborted) return
    report.value = null
    error.value = e instanceof ApiError && e.status === 422 ? '请先保存本章正文。'
      : e instanceof ApiError && [401, 403].includes(e.status) ? '当前账号无法查看本章，请检查登录和项目权限。'
      : '读取失败，请稍后重试。'
  } finally {
    if (pending === controller) {
      busy.value = false
      pending = undefined
    }
  }
}

async function decide(order: number, choice: OutlineDecision) {
  const current = report.value
  const prior = current?.decisions
  if (!current || !prior?.editable || busy.value || saving.value !== null || !props.online) return
  const controller = new AbortController()
  pending = controller
  saving.value = order
  saved.value = null
  error.value = ''
  try {
    const updated = await manuscriptApi.decide(current.chapterId, prior, order, choice, controller.signal)
    if (controller.signal.aborted || current !== report.value) return
    if (updated.basis !== prior.basis || updated.version !== prior.version + 1 ||
        (updated.items[order] ?? 'pending') !== choice) {
      throw new Error('Unexpected decision revision')
    }
    current.decisions = updated
    saved.value = order
  } catch (e) {
    if (controller.signal.aborted) return
    // A lost response can hide a successful commit. Re-read before another change.
    report.value = null
    error.value = e instanceof ApiError && e.status === 409
      ? '正文、章纲或其他编辑的标记已变化，请重新核对。'
      : e instanceof ApiError && [401, 403].includes(e.status) ? '当前账号不能标记本章，请检查章节分工。'
        : '暂时无法确认标记是否保存，请重新核对。'
  } finally {
    if (pending === controller) {
      saving.value = null
      pending = undefined
    }
  }
}
</script>

<template>
  <section class="manuscript-check" aria-label="核对已保存正文">
    <div class="check-actions">
      <button type="button" :disabled="busy || !!saving || !online" @click="review">
        {{ busy ? '正在核对…' : report ? '重新核对' : '核对已保存正文' }}
      </button>
      <button v-if="report || busy" type="button" :disabled="!!saving" @click="reset">{{ busy ? '取消' : '收起' }}</button>
      <span v-else>{{ online ? '人物与细纲 · 不调用模型' : '联网后可核对' }}</span>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <template v-if="report">
      <p role="status">正文第 {{ report.bodyRev }} 版 · {{ report.checks.length }} 项核对记录</p>
      <p v-if="pendingPhases" class="notice">上一章{{ pendingPhases }}，本次直接核对已保存的原文。</p>
      <EvidenceChecks :checks="report.checks" mode="saved" :decisions="report.decisions"
        :saving="saving" :saved="saved" :disabled="busy" @decide="decide"
        @locate="paragraph => report && emit('locate', report.chapterId, report.bodyRev, paragraph)" />
      <p v-if="!report.checks.some(item => item.id.startsWith('continuity.'))" class="subtle">
        局部规则未发现明显的人物冲突，仍需核对人物动机和时间线。
      </p>
      <p v-if="!outline.length" class="subtle">添加章纲后可逐条对照。</p>
    </template>
  </section>
</template>

<style scoped>
.manuscript-check { margin-top: 10px; font-size: var(--fs-sm); overflow-wrap: anywhere; }
.check-actions { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 4px 8px; }
button { font: 550 var(--fs-sm)/1.6 var(--font-ui); padding: 5px 0; color: var(--primary); background: none; border: 0; cursor: pointer; }
button:disabled { color: var(--ink-3); cursor: default; }
button:hover:not(:disabled) { text-decoration: underline; text-underline-offset: 4px; }
button:focus-visible { outline: 2px solid var(--primary); outline-offset: 2px; }
span, .subtle { color: var(--ink-2); font-size: var(--fs-xs); }
p { color: var(--ink-2); line-height: 1.7; margin: 4px 0 8px; }
.notice { padding: 8px 10px; background: var(--panel-sunken); }
[role="alert"] { color: var(--alert); }
</style>
