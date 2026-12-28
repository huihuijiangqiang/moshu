<script setup lang="ts">
import { ref, watch } from 'vue'
import { getEvidenceCoverage } from '@/api/content'

const props = defineProps<{ projectId: string; chapterId: string | null; updatedAt?: string; checking?: boolean }>()
const data = ref<Awaited<ReturnType<typeof getEvidenceCoverage>>>()
const failed = ref(false)
const retry = ref(0)
const number = new Intl.NumberFormat('zh-CN')

// Keep a snapshot during a scan. Fetch fresh counts when it ends, not on every status poll.
watch([() => props.projectId, () => props.chapterId, () => props.checking ? 'running' : props.updatedAt, retry], async (_, __, onCleanup) => {
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  failed.value = false
  data.value = undefined
  try {
    const result = await getEvidenceCoverage(props.projectId, props.chapterId, controller.signal)
    if (!controller.signal.aborted) data.value = result
  } catch {
    if (!controller.signal.aborted) failed.value = true
  }
}, { immediate: true })
</script>

<template>
  <section class="evidence-coverage" aria-label="正文证据范围">
    <div v-if="failed" role="status">
      暂时无法读取证据范围
      <button class="wk-btn wk-btn-xs" type="button" @click="retry++">重新读取</button>
    </div>
    <span v-else-if="!data">正在核对当前正文…</span>
    <template v-else-if="data.facts">
      <div class="facts">
        <strong>{{ chapterId ? '本章' : data.chapters + ' 章' }} · {{ number.format(data.facts) }} 条事实</strong>
        <span>{{ number.format(data.linked) }} 条关联了设定</span>
        <span>{{ number.format(data.ordered) }} 条有明确时序<template v-if="!chapterId && data.ordered">，涉及 {{ data.orderedChapters }} 章</template></span>
        <span v-if="checking">检查结束后更新统计</span>
      </div>
      <p v-if="!data.ordered">暂时没有能确定故事先后的时间证据。人物先获知秘密还是先使用秘密，仍需人工核对。</p>
      <p v-else-if="!chapterId && data.orderedChapters === 1">目前只有一章可确定时序，无法据此核对跨章先后。</p>
      <p v-else-if="data.ordered < data.facts">只有时序明确且处在同一时间线的事实，才能按先后关系核对。</p>
    </template>
    <span v-else>当前正文还没有可供比对的事实。</span>
  </section>
</template>

<style scoped>
.evidence-coverage { padding: 12px 20px; border-bottom: 1px solid var(--line); color: var(--ink-2); font-size: var(--fs-sm); line-height: 1.7; }
.facts { display: flex; flex-wrap: wrap; column-gap: 18px; font-variant-numeric: tabular-nums; }
.facts strong { color: var(--ink); }
.evidence-coverage p { margin: 4px 0 0; }
</style>
