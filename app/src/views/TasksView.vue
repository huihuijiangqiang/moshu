<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import AppIcon from '@/components/ui/AppIcon.vue'
import { shortTitle } from '@/components/layout/manuscript-title'
import { ApiError } from '@/api/http'
import { tasksApi, type TaskItem, type TaskState, type TaskFilter, type TaskKind, type TaskOverview } from '@/api/tasks'

const router = useRouter()
const limit = 25
const overview = ref<TaskOverview | null>(null)
const refreshing = ref(false)
const changingPage = ref(true)
const error = ref('')
const retryError = ref('')
const feedback = ref('')
const search = ref('')
const kind = ref<TaskKind | ''>('')
const filter = ref<TaskFilter>('all')
const offset = ref(0)
const retrying = ref<string | null>(null)
const pendingRetry = ref<TaskItem | null>(null)
const heading = ref<HTMLElement>()
let timer: number | undefined
let debounce: number | undefined
let request: AbortController | undefined
let disposed = false

const stateLabel: Record<TaskState, string> = {
  queued: '排队中', running: '运行中', review: '待采纳', succeeded: '已完成', failed: '失败', cancelled: '已撤回'
}
const kindLabel: Record<TaskKind, string> = {
  generation: '正文生成', consistency: '一致性扫描', embedding: '设定索引', outbox: '后台投递'
}
const tabs = computed(() => {
  const counts = overview.value?.counts
  if (!counts) return []
  return [
    { id: 'all', title: '全部活动', count: counts.total },
    { id: 'active', title: '进行中', count: counts.queued + counts.running },
    { id: 'review', title: '待采纳', count: counts.review ?? 0 },
    { id: 'failed', title: '需要处理', count: counts.failed },
    { id: 'finished', title: '已结束', count: counts.succeeded + counts.cancelled }
  ] as const
})
const canReset = computed(() => !!(search.value || kind.value || filter.value !== 'all'))
const total = computed(() => overview.value?.total_matching ?? 0)
const pages = computed(() => Math.ceil(total.value / limit))
const pageNumber = computed(() => Math.floor(offset.value / limit) + 1)

function cancelLoad() {
  window.clearTimeout(debounce)
  debounce = undefined
  request?.abort()
  request = undefined
  refreshing.value = false
}

async function load(): Promise<void> {
  if (disposed) return
  cancelLoad()
  const controller = new AbortController()
  request = controller
  refreshing.value = true
  try {
    const result = await tasksApi.overview({
      limit, offset: offset.value, state: filter.value, kind: kind.value, q: search.value.trim()
    }, controller.signal)
    if (controller.signal.aborted) return
    if (offset.value > 0 && offset.value >= result.total_matching) {
      offset.value = Math.max(0, (Math.ceil(result.total_matching / limit) - 1) * limit)
      return load()
    }
    overview.value = result
    error.value = ''
  } catch {
    if (controller.signal.aborted) return
    if (changingPage.value) overview.value = null
    error.value = '暂时无法获取任务状态，请检查连接后重试。'
  } finally {
    if (controller === request) {
      refreshing.value = false
      changingPage.value = false
      request = undefined
    }
  }
}

function reset() {
  filter.value = 'all'
  search.value = ''
  kind.value = ''
}

watch([search, filter, kind], ([text], [oldText]) => {
  cancelLoad()
  pendingRetry.value = null
  offset.value = 0
  changingPage.value = true
  feedback.value = ''
  retryError.value = ''
  if (text !== oldText && text.trim()) debounce = window.setTimeout(() => void load(), 300)
  else void load()
})

function goToPage(number: number) {
  if (number < 1 || number > pages.value || changingPage.value) return
  pendingRetry.value = null
  offset.value = (number - 1) * limit
  changingPage.value = true
  heading.value?.scrollIntoView?.({ block: 'start' })
  void load()
}

function formatTime(value: string) {
  const date = new Date(value)
  if (Number.isNaN(date.valueOf())) return '时间未知'
  return date.toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

function chapterName(item: TaskItem) {
  if (!item.chapter_index) return '作品级任务'
  const name = shortTitle(item.chapter_title || '', '章')
  return `第 ${item.chapter_index} 章${name ? ' · ' + name : ''}`
}

function openTask(item: TaskItem) {
  if (item.open_path) void router.push(item.open_path)
}

function askRetry(item: TaskItem) {
  if (!item.retry || retrying.value) return
  if (item.kind === 'generation') return openTask(item)
  feedback.value = ''
  retryError.value = ''
  pendingRetry.value = item
}

async function retryTask() {
  const item = pendingRetry.value
  if (!item?.retry || retrying.value) return
  pendingRetry.value = null
  retrying.value = item.id
  try {
    await tasksApi.trigger(item.retry)
    feedback.value = `《${item.project_title}》${chapterName(item)}已提交。可在“进行中”或“已结束”查看。`
  } catch (reason) {
    retryError.value = reason instanceof ApiError && reason.status === 409
      ? '正文版本或任务状态已变化，已刷新列表，无需重复提交。'
      : '未能确认重试结果，请刷新后查看任务状态。'
  } finally {
    await load()
    retrying.value = null
  }
}

onMounted(() => {
  void load()
  timer = window.setInterval(() => {
    if (!document.hidden && !changingPage.value && !request && !pendingRetry.value && !retrying.value && !offset.value) void load()
  }, 12000)
})
onUnmounted(() => {
  disposed = true
  cancelLoad()
  window.clearInterval(timer)
})
</script>

<template>
  <main class="tasks-page">
    <header class="tasks-heading">
      <div>
        <h1>任务中心</h1>
        <p>查看作品的生成、扫描和索引进度。旧稿的扫描记录归入“已结束”。</p>
      </div>
      <button class="wk-btn tasks-refresh" type="button" :disabled="refreshing" @click="load">
        <AppIcon name="restore" :size="15" />{{ refreshing ? '刷新中' : '刷新' }}
      </button>
    </header>

    <form class="tasks-search" role="search" @submit.prevent="load">
      <input v-model="search" type="search" maxlength="200" aria-label="搜索作品或章节" placeholder="搜索书名、章名或章号，如「第 1 章」">
      <select v-model="kind" aria-label="任务类型">
        <option value="">全部类型</option>
        <option v-for="(label, value) in kindLabel" :key="value" :value="value">{{ label }}</option>
      </select>
      <button class="text-button" type="button" :disabled="!canReset" @click="reset">清空筛选</button>
    </form>
    <div v-if="error" class="tasks-alert" role="alert">
      <span>{{ error }}</span>
      <button class="text-button" type="button" @click="load">再试一次</button>
    </div>
    <section v-if="overview" class="tasks-counts" aria-label="任务统计">
      <button v-for="tab in tabs" :key="tab.id" class="count-block" :class="{ 'count-warn': tab.id === 'failed' && tab.count }"
        :aria-pressed="filter === tab.id" type="button" @click="filter = tab.id">
        <span>{{ tab.title }}</span><strong>{{ tab.count }}</strong>
      </button>
    </section>

    <section ref="heading" class="tasks-list" aria-labelledby="tasks-list-title">
      <div class="tasks-list-heading">
        <h2 id="tasks-list-title">活动记录</h2>
        <span v-if="overview && !changingPage" class="muted" role="status">
          {{ total ? (offset + 1) + '–' + (offset + overview.items.length) + ' / ' : '' }}共 {{ total }} 条
        </span>
      </div>
      <div v-if="retryError" class="tasks-alert" role="alert">{{ retryError }}</div>
      <div v-if="feedback" class="tasks-feedback" role="status">{{ feedback }}</div>
      <div v-if="changingPage" class="tasks-empty" role="status">正在读取任务…</div>
      <div v-else-if="overview && !overview.items.length" class="tasks-empty">
        <strong>{{ canReset ? '没有符合条件的任务' : '还没有任务记录' }}</strong>
        <button v-if="canReset" class="text-button" type="button" @click="reset">查看全部活动</button>
        <span v-else>生成正文或保存章节后，进度会出现在这里。</span>
      </div>
      <template v-else-if="overview">
        <ol class="task-rows">
          <li v-for="item in overview.items" :key="item.id" class="task-row">
            <button class="task-location" type="button" :disabled="!item.open_path" @click="openTask(item)">
              <strong>{{ item.project_title }}</strong>
              <span>{{ chapterName(item) }}</span>
            </button>
            <div class="task-details">
              <div class="task-title">
                <strong :title="item.id">{{ item.title }}</strong>
                <span class="task-state" :data-state="item.state">
                  {{ item.state === 'cancelled' && item.kind === 'consistency' ? '旧稿' : stateLabel[item.state] }}
                </span>
              </div>
              <template v-if="item.state !== 'cancelled'">
                <progress v-if="item.progress !== null && ['running', 'queued'].includes(item.state)"
                  :value="item.progress" max="100" :aria-label="`进度 ${item.progress}%`" />
                <span v-if="item.progress_label" class="task-progress">{{ item.progress_label }}</span>
                <span v-if="item.error_detail" class="task-error">{{ item.error_detail }}</span>
                <span v-else-if="item.state === 'failed' && item.kind === 'generation'" class="task-error">
                  {{ item.open_path?.includes('&draft=') ? '生成中断，已保留部分候选。' : '生成未完成，当前没有可审阅的残稿。' }}
                </span>
              </template>
            </div>
            <time class="task-time" :datetime="item.updated_at">{{ formatTime(item.updated_at) }}</time>
            <div class="task-actions">
              <button v-if="item.retry" class="text-button" type="button" :disabled="!!retrying" @click="askRetry(item)">
                {{ retrying === item.id ? '处理中…' : item.retry.label }}
              </button>
              <button v-else-if="item.open_path" class="text-button" type="button" @click="openTask(item)">{{ item.state === 'review' ? '审阅候选' : '打开' }}</button>
            </div>
            <div v-if="pendingRetry?.id === item.id" class="retry-confirm" role="group" aria-label="确认重试" @keydown.esc="pendingRetry = null">
              <span>{{ item.retry?.label }}会调用模型，可能产生费用。</span>
              <button class="wk-btn" type="button" @click="pendingRetry = null">取消</button>
              <button class="wk-btn wk-btn-primary" type="button" @click="retryTask">确认重试</button>
            </div>
          </li>
        </ol>
        <nav v-if="pages > 1" class="tasks-pages" aria-label="任务分页">
          <button class="wk-btn" type="button" :disabled="!offset" @click="goToPage(pageNumber - 1)">上一页</button>
          <span>第 {{ pageNumber }} / {{ pages }} 页</span>
          <button class="wk-btn" type="button" :disabled="!overview.has_more" @click="goToPage(pageNumber + 1)">下一页</button>
        </nav>
      </template>
    </section>
  </main>
</template>

<style scoped>
.tasks-page { max-width: 1080px; margin: 0 auto; padding: 42px 46px 80px; color: var(--ink); font-size: 14px; }
.tasks-heading, .tasks-list-heading, .tasks-pages, .retry-confirm, .task-title, .tasks-alert {
  display: flex; align-items: center; justify-content: space-between; gap: 16px;
}
.tasks-heading h1, h2 { margin: 0; font: 600 31px/1.2 var(--font-prose); }
.tasks-heading p { margin: 8px 0 0; color: var(--ink-3); font-size: 13px; line-height: 1.7; }
.tasks-refresh { flex: none; }
.tasks-search { margin-top: 26px; display: grid; grid-template-columns: 1fr auto auto; gap: 12px; }
.tasks-search input, .tasks-search select {
  min-width: 0; padding: 0 12px; height: 40px; border: 1px solid var(--line-strong);
  border-radius: 6px; background: var(--paper); color: var(--ink); font: inherit;
}
.tasks-page :is(input, select, button):focus-visible { outline: 2px solid var(--primary); outline-offset: 3px; }
.tasks-alert, .tasks-feedback, .retry-confirm {
  margin: 12px 0; padding: 12px 14px; background: var(--primary-soft); color: var(--ink); font-size: 13px;
}
.tasks-alert { background: var(--alert-soft); color: var(--alert-ink); }
.tasks-counts {
  display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); margin: 20px 0 32px;
  border-block: 1px solid var(--line);
}
.count-block {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; min-height: 58px;
  padding: 12px 16px; border: 0; background: transparent; color: var(--ink-2); cursor: pointer;
}
.count-block strong { color: var(--ink); font: 600 20px/1 var(--font-mono); }
.count-block[aria-pressed="true"] { background: var(--primary-soft); color: var(--ink); box-shadow: inset 0 -2px var(--primary); }
.count-block:hover { background: var(--panel-sunken); }
.count-warn strong, .task-state[data-state="failed"], .task-error { color: var(--alert-ink); }
.tasks-list { scroll-margin-top: 24px; }
.tasks-list-heading { margin-bottom: 12px; }
.tasks-list-heading h2 { font-size: 19px; }
.task-rows { margin: 0; padding: 0; border-top: 1px solid var(--line-strong); list-style: none; }
.task-row {
  display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.2fr) 110px 92px;
  gap: 12px 24px; align-items: center; padding: 17px 4px; border-bottom: 1px solid var(--line);
}
.task-location, .task-details { display: grid; gap: 5px; min-width: 0; line-height: 1.55; overflow-wrap: anywhere; }
.task-location { padding: 0; border: 0; background: transparent; color: var(--ink); font: inherit; text-align: left; cursor: pointer; }
.task-location:hover strong { color: var(--primary); }
.task-location span, .task-progress, .task-time, .muted { color: var(--ink-3); font-size: 13px; }
.task-title { justify-content: flex-start; gap: 12px; }
.task-title strong, .task-location strong { font-weight: 600; }
.task-state { color: var(--ink-3); font-size: 13px; white-space: nowrap; }
.task-state[data-state="running"] { color: var(--primary); }
.task-state[data-state="succeeded"] { color: var(--success); }
.task-details progress { width: 100%; height: 5px; accent-color: var(--primary); }
.task-error { font-size: 13px; }
.task-time { font-variant-numeric: tabular-nums; white-space: nowrap; }
.task-actions { text-align: right; }
.text-button { padding: 8px 2px; border: 0; background: transparent; color: var(--primary); font-size: 13px; cursor: pointer; }
.text-button:hover { text-decoration: underline; }
.text-button:disabled { opacity: .55; cursor: default; }
.tasks-empty { display: grid; justify-items: center; gap: 10px; padding: 68px 12px; color: var(--ink-3); }
.tasks-empty strong { color: var(--ink); font: 600 17px/1.2 var(--font-prose); }
.retry-confirm { grid-column: 1 / -1; margin: 0; flex-wrap: wrap; justify-content: flex-end; gap: 8px; }
.retry-confirm span { margin-right: auto; }
.tasks-pages { margin-top: 22px; font-size: 13px; }
@media (max-width: 900px) {
  .tasks-page { padding: 28px 20px 56px; }
  .task-row { grid-template-columns: minmax(0, 1fr) auto; }
  .task-details { grid-row: 2; }
  .task-time { grid-row: 1; grid-column: 2; text-align: right; }
}
@media (max-width: 900px) {
  .count-block { padding: 10px 8px; gap: 4px; }
  .count-block strong { font-size: 17px; }
}
@media (max-width: 720px) {
  .tasks-page { padding: 22px 16px 52px; }
  .tasks-heading { align-items: flex-start; }
  .tasks-heading h1 { font-size: 26px; }
  .tasks-search { margin-top: 16px; grid-template-columns: 1fr auto; gap: 8px 14px; }
  .tasks-search input { grid-column: 1 / -1; font-size: 16px; }
  .tasks-counts { grid-template-columns: 1fr 1fr; margin: 14px 0 24px; }
  .count-block { min-height: 46px; padding: 10px; }
  .count-block:first-child { grid-column: 1 / -1; border-bottom: 1px solid var(--line); }
  .task-row { gap: 10px; }
  .task-time { font-size: 12px; }
  .task-title { gap: 8px; flex-wrap: wrap; }
  .retry-confirm span { flex-basis: 100%; }
}
</style>
