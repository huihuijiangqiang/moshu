<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { contentApi } from '@/api/content'
import { shelfApi, type ShelfBook } from '@/api/shelf'
import type { WritingProgressDay } from '@/types'
import { getSessionUser } from '@/api/session'
import { readManuscriptPosition, readRecentProjectId } from '@/composables/useManuscriptPosition'
import BookCover from '@/components/shelf/BookCover.vue'
import AppIcon from '@/components/ui/AppIcon.vue'
import { useShellStore } from '@/stores/shell'
import { projectPath } from '@/router/project-route'

type StatusFilter = 'all' | ShelfBook['status']
type SortKey = 'updated' | 'words' | 'issues'
type ViewMode = 'list' | 'grid'

const router = useRouter()
const shell = useShellStore()
const books = ref<ShelfBook[]>([])
const query = ref('')
const status = ref<StatusFilter>('all')
const sort = ref<SortKey>('updated')
const userId = getSessionUser()?.id
const recentId = readRecentProjectId(userId)
const view = ref<ViewMode>('grid')
const busy = ref(true)
const failed = ref(false)
const mobile = ref(window.innerWidth <= 700)
const updateWidth = () => { mobile.value = window.innerWidth <= 700 }
const settings = ref<HTMLDialogElement>()
const settingsBook = ref<ShelfBook | null>(null)
const settingsForm = ref({ title: '', genre: '', status: 'ongoing' as 'ongoing' | 'finished' | 'archived', dailyGoal: 3000 })
const settingsBusy = ref(false)
const settingsError = ref('')
const writingProgress = ref<WritingProgressDay[]>([])
const progressBusy = ref(false)

async function loadBooks() {
  busy.value = true
  failed.value = false
  try {
    books.value = await shelfApi.listBooks()
  } catch {
    failed.value = true
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  shell.setCrumb('作品库')
  try { if (localStorage.getItem('moshu.shelf.view') === 'list') view.value = 'list' } catch { /* 私密浏览 */ }
  window.addEventListener('resize', updateWidth)
  void loadBooks()
})
onUnmounted(() => window.removeEventListener('resize', updateWidth))
watch(view, (mode) => {
  try { localStorage.setItem('moshu.shelf.view', mode) } catch { /* 当前页面仍可切换 */ }
})

const statusItems = computed(() => [
  { key: 'all' as const, label: '全部作品', count: books.value.length },
  { key: 'ongoing' as const, label: '正在写', count: books.value.filter((b) => b.status === 'ongoing').length },
  { key: 'planning' as const, label: '构思中', count: books.value.filter((b) => b.status === 'planning').length },
  { key: 'finished' as const, label: '已完稿', count: books.value.filter((b) => b.status === 'finished').length },
  { key: 'archived' as const, label: '已归档', count: books.value.filter((b) => b.status === 'archived').length }
])

const filtered = computed(() => {
  const q = query.value.trim().toLowerCase()
  const rows = books.value.filter((book) => {
    const matchStatus = status.value === 'all' || book.status === status.value
    const matchQuery = !q || `${book.title} ${book.genre} ${book.lastTouched}`.toLowerCase().includes(q)
    return matchStatus && matchQuery
  })

  return [...rows].sort((a, b) => {
    if (sort.value === 'words') return b.words - a.words
    if (sort.value === 'issues') return b.guardOpen - a.guardOpen
    return (Date.parse(b.updatedAt ?? '') || 0) - (Date.parse(a.updatedAt ?? '') || 0)
  })
})

// 搜索、排序和状态只改变下方书架，不应把继续入口或日更统计切换到别的书。
const currentBook = computed(() => books.value.find(book => book.id === recentId)
  ?? books.value.find(book => book.status === 'ongoing' && book.words > 0)
  ?? books.value.find(book => book.status === 'ongoing')
  ?? books.value.find(book => book.status !== 'archived') ?? books.value[0])
const position = computed(() => readManuscriptPosition(userId, currentBook.value?.id))
const primaryBookId = computed(() => currentBook.value?.status === 'ongoing' ? currentBook.value.id : undefined)
const showChart = ref(false)
const progressFailed = ref(false)
const recentProgress = computed(() => writingProgress.value.slice(-7))
const progressPeak = computed(() => Math.max(currentBook.value?.dailyGoal ?? 0, ...recentProgress.value.map((day) => day.wordsAdded), 1))

watch(primaryBookId, async (bookId, _, onCleanup) => {
  let stale = false
  onCleanup(() => { stale = true })
  writingProgress.value = []
  progressFailed.value = false
  progressBusy.value = !!bookId
  if (!bookId) return
  try {
    const days = await contentApi.getWritingProgress(bookId, 7)
    if (!stale) writingProgress.value = days
  } catch {
    if (!stale) progressFailed.value = true
  } finally {
    if (!stale) progressBusy.value = false
  }
}, { immediate: true })

function progressLabel(day: WritingProgressDay) {
  return new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric' }).format(new Date(`${day.date}T00:00:00`))
}

const statusLabel: Record<ShelfBook['status'], string> = {
  ongoing: '正在写',
  planning: '构思中',
  finished: '已完稿',
  archived: '已归档'
}

function open(book: ShelfBook) {
  router.push(projectPath(book.id, book.status === 'planning' ? 'outline' : 'write'))
}

function openSettings(book: ShelfBook) {
  settingsBook.value = book
  settingsForm.value = {
    title: book.title,
    genre: book.genre,
    status: book.status === 'planning' ? 'ongoing' : book.status,
    dailyGoal: book.dailyGoal ?? 3000
  }
  settingsError.value = ''
  settings.value?.showModal()
}

async function saveSettings() {
  if (!settingsBook.value || !settingsForm.value.title.trim() || settingsBusy.value) return
  settingsBusy.value = true
  settingsError.value = ''
  try {
    const updated = await shelfApi.updateBook(settingsBook.value.id, {
      ...settingsForm.value,
      title: settingsForm.value.title.trim(),
      genre: settingsForm.value.genre.trim()
    })
    const index = books.value.findIndex((book) => book.id === updated.id)
    if (index >= 0) books.value[index] = updated
    settings.value?.close()
  } catch {
    settingsError.value = '作品设置没有保存，请检查内容后重试。'
  } finally {
    settingsBusy.value = false
  }
}

function actionLabel(book: ShelfBook) {
  if (book.status === 'planning') return '继续构思'
  if (mobile.value || book.status !== 'ongoing') return position.value ? '继续阅读' : '阅读正文'
  return book.words ? '继续写作' : '开始写作'
}

function clearFilters() {
  query.value = ''
  status.value = 'all'
}

function updatedLabel(book: ShelfBook) {
  if (!book.updatedAt) return book.lastTouched
  return new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric' }).format(new Date(book.updatedAt)) + ' 更新'
}
</script>

<template>
  <main class="library">
    <div class="library-inner">
      <header class="library-head">
        <h1>我的作品</h1>
        <label class="book-search">
          <AppIcon name="search" :size="18" />
          <input v-model="query" type="search" placeholder="搜索书名、题材或最近章节" aria-label="搜索作品">
        </label>
        <button class="wk-btn" data-primary="true" type="button" @click="router.push('/projects/new')">
          <AppIcon name="plus" :size="18" />新建作品
        </button>
      </header>

      <div v-if="busy" class="empty" role="status">正在打开作品库…</div>
      <div v-else-if="failed" class="empty" role="alert">
        <h2>作品库暂时无法加载</h2><button type="button" class="wk-btn" @click="loadBooks">重新加载</button>
      </div>
      <div v-else-if="!books.length" class="empty">
        <AppIcon name="shelf" :size="36" /><h2>写下第一本书</h2>
        <p>用一句灵感开书，也可以从已有大纲开始。</p>
        <button type="button" class="wk-btn" data-primary="true" @click="router.push('/projects/new')">创建第一部作品</button>
      </div>
      <template v-else>
        <section v-if="currentBook && !query.trim() && status === 'all'" class="resume" aria-label="最近作品">
          <div class="resume-main">
            <button type="button" class="resume-cover" :aria-label="`打开《${currentBook.title}》`" @click="open(currentBook)">
              <BookCover :book="currentBook" />
            </button>
            <div class="resume-copy">
              <div class="resume-label"><AppIcon name="bookmark" :size="16" />{{ position ? '最近打开' : primaryBookId ? '最近创作' : '最近更新' }}
                <span>{{ statusLabel[currentBook.status] }}</span>
              </div>
              <h2>{{ currentBook.title }}</h2>
              <p class="resume-info">{{ currentBook.chapters }} 章　{{ currentBook.words.toLocaleString() }} 字符</p>
              <p class="resume-last" :title="currentBook.lastTouched">
                {{ position ? `上次读到第 ${position.chapterIndex} 章` : currentBook.lastTouched }}
              </p>
              <div class="resume-actions">
                <button class="wk-btn" type="button" data-primary="true" @click="open(currentBook)">{{ actionLabel(currentBook) }}<AppIcon name="chevron" :size="15" /></button>
                <button v-if="currentBook.status !== 'planning'" class="wk-btn" type="button" @click="router.push(projectPath(currentBook.id, 'outline'))">查看大纲</button>
                <button v-else class="wk-btn" type="button" @click="router.push(projectPath(currentBook.id, 'codex'))">设定库</button>
              </div>
            </div>
          </div>
          <aside v-if="primaryBookId" class="trend" :data-expanded="showChart" aria-label="本书近七日新增字符数">
            <div class="trend-head"><span>本书今日新增</span><button type="button" class="goal-edit" title="设置每日目标" @click="openSettings(currentBook)">调整目标</button></div>
            <div class="trend-total"><strong>{{ currentBook.todayWords.toLocaleString() }}</strong><span v-if="currentBook.dailyGoal"> / {{ currentBook.dailyGoal.toLocaleString() }}</span> 字符</div>
            <button class="trend-toggle" type="button" :aria-expanded="showChart" @click="showChart = !showChart">{{ showChart ? '收起' : '近七日' }}</button>
            <div v-if="recentProgress.length" class="trend-chart">
              <div v-for="day in recentProgress" :key="day.date" :title="`${progressLabel(day)} · ${day.wordsAdded.toLocaleString()} 字符`">
                <span :aria-label="`${day.wordsAdded.toLocaleString()} 字符`" role="img"><i :data-met="day.targetMet" :style="{height: (day.wordsAdded / progressPeak * 100) + '%'}" /></span>
                {{ progressLabel(day) }}
              </div>
            </div>
            <p v-else>{{ progressBusy ? '读取中…' : progressFailed ? '日更记录暂时无法加载' : '暂无日更记录' }}</p>
            <small>按 UTC 日统计，删减不扣回</small>
          </aside>
          <aside v-else class="book-info" aria-label="作品资料">
            <span>最近更新</span>
            <strong>{{ currentBook.lastTouched }}</strong>
            <div>
              <button type="button" @click="router.push(projectPath(currentBook.id, 'codex'))"><AppIcon name="codex" />设定 {{ currentBook.codexCount }} 条</button>
              <button v-if="currentBook.chapters" type="button" @click="router.push(projectPath(currentBook.id, 'export'))"><AppIcon name="export" />导出作品</button>
            </div>
          </aside>
        </section>

        <section class="library-books" aria-label="作品书架">
          <header class="books-tools">
            <nav aria-label="作品状态">
              <button v-for="item in statusItems" :key="item.key" type="button" :aria-pressed="status === item.key" @click="status = item.key">
                {{ item.label }}<span>{{ item.count }}</span>
              </button>
            </nav>
            <select v-model="sort" aria-label="作品排序">
              <option value="updated">最近更新</option><option value="words">字符数最多</option><option value="issues">待处理最多</option>
            </select>
            <div class="view-switch" aria-label="显示方式">
              <button v-for="mode in (['grid', 'list'] as const)" :key="mode" type="button" :title="mode === 'grid' ? '网格视图' : '列表视图'" :aria-pressed="view === mode" @click="view = mode"><AppIcon :name="mode" :size="18" /></button>
            </div>
          </header>
          <div v-if="filtered.length" class="books" :data-view="view">
            <article v-for="book in filtered" :key="book.id">
              <button type="button" class="book-open" :aria-label="`打开《${book.title}》`" @click="open(book)">
                <BookCover :book="book" :compact="view === 'list'" />
                <span class="book-name"><strong>{{ book.title }}</strong><span class="genre" :title="book.genre">{{ book.genre }}</span></span>
                <span class="book-stats">{{ book.chapters }} 章 · {{ book.words.toLocaleString() }} 字符</span>
                <span class="book-time" :title="book.lastTouched">{{ updatedLabel(book) }}</span>
              </button>
              <div class="book-tools">
                <span class="book-state" :data-status="book.status">{{ statusLabel[book.status] }}</span>
                <button v-if="book.guardOpen" type="button" class="issues" :aria-label="`《${book.title}》${book.guardOpen} 条待处理`" @click="router.push(projectPath(book.id, 'guard'))">{{ book.guardOpen }} 待处理</button>
                <button class="icon-button" type="button" title="作品设置" :aria-label="`设置《${book.title}》`" @click="openSettings(book)"><AppIcon name="edit" /></button>
              </div>
            </article>
          </div>
          <div v-else class="empty" role="status">
            <h2>没有符合条件的作品</h2><button class="wk-btn" type="button" @click="clearFilters">清除筛选</button>
          </div>
        </section>
      </template>
    </div>

    <dialog ref="settings" class="shelf-settings" aria-labelledby="shelf-settings-title" @close="settingsBook = null" @cancel="settingsBusy && $event.preventDefault()">
      <form v-if="settingsBook" @submit.prevent="saveSettings">
        <header><div><h2 id="shelf-settings-title">作品设置</h2></div><button type="button" aria-label="关闭" :disabled="settingsBusy" @click="settings?.close()">×</button></header>
        <div class="shelf-settings-body">
          <label><span>书名</span><input v-model="settingsForm.title" maxlength="200"></label>
          <label><span>题材</span><input v-model="settingsForm.genre" maxlength="100" placeholder="例如：女频 · 穿越种田"></label>
          <label><span>每日目标</span><input v-model.number="settingsForm.dailyGoal" type="number" min="100" max="100000" step="100"><small>字</small></label>
          <fieldset><legend>创作状态</legend><button v-for="item in ([['ongoing', '正在写'], ['finished', '已完稿'], ['archived', '已归档']] as const)" :key="item[0]" type="button" :aria-pressed="settingsForm.status === item[0]" @click="settingsForm.status = item[0]">{{ item[1] }}</button></fieldset>
          <p v-if="settingsError" role="alert">{{ settingsError }}</p>
        </div>
        <footer><span>归档作品仍会保留全部正文与设定。</span><div><button class="wk-btn" type="button" :disabled="settingsBusy" @click="settings?.close()">取消</button><button class="wk-btn" data-primary="true" type="submit" :disabled="settingsBusy || !settingsForm.title.trim()">{{ settingsBusy ? '保存中…' : '保存设置' }}</button></div></footer>
      </form>
    </dialog>
  </main>
</template>

<style scoped>
.library {
  height: 100%;
  overflow-y: auto;
  background: var(--panel);
  color: var(--ink);
  container-type: inline-size;
}
.library-inner { width: min(1140px, 90%); margin: 0 auto; padding: 36px 0 72px; }
.library-head, .resume-actions, .resume-label, .trend-head, .books-tools, .books-tools nav,
.view-switch, .book-tools, .book-search { display: flex; align-items: center; }
.library-head { gap: 14px; margin-bottom: 26px; }
.library-head h1 { margin: 0 auto 0 0; font: 700 27px/1.45 var(--font-ui); }
.library .wk-btn { min-height: 38px; padding: 0 16px; border-radius: 8px; font-size: 14px; font-weight: 550; white-space: nowrap; }
.book-search { width: clamp(230px, 28%, 308px); background: var(--panel-sunken); border-radius: 9px; height: 39px; padding: 0 12px; gap: 8px; color: var(--ink-3); }
.book-search input { width: 100%; min-width: 0; padding: 0; border: 0; color: var(--ink); background: transparent; font: inherit; font-size: var(--fs-sm); }
.book-search input::placeholder { color: var(--ink-3); }
.book-search:focus-within { box-shadow: 0 0 0 2px var(--primary); }
.book-search input:focus { outline: 0; }
.resume {
  display: grid;
  grid-template-columns: minmax(0, 1fr) clamp(282px, 31%, 340px);
  align-items: center;
  gap: 24px;
  background: linear-gradient(110deg, var(--primary-soft), color-mix(in srgb, var(--panel-sunken), var(--primary-soft) 28%));
  border-radius: 18px;
  padding: 26px clamp(24px, 3cqw, 38px);
  margin-bottom: 32px;
}
.resume-main { display: grid; align-items: center; grid-template-columns: 135px minmax(0, 1fr); gap: clamp(22px, 2.6cqw, 34px); }
.resume-cover, .book-open, .books-tools button, .trend-head button, .issues {
  padding: 0;
  border: none;
  background: transparent;
  font: inherit;
  color: inherit;
  cursor: pointer;
}
.resume-cover { width: 100%; border-radius: 6px; box-shadow: 0 12px 20px -8px #17334a42; }
.resume-label { gap: 6px; color: var(--primary); font-size: 13px; font-weight: 600; }
.resume-label span { border-left: 1px solid var(--primary-line); padding-left: 12px; margin-left: 6px; color: var(--ink-2); font-size: 12px; font-weight: 450; line-height: 1; }
.resume h2 { margin: 9px 0 8px; font: 750 clamp(23px, 2.45cqw, 31px)/1.4 var(--font-prose); overflow-wrap: anywhere; text-wrap: balance; }
.resume p { font-size: 13px; line-height: 1.7; color: var(--ink-2); margin: 0; }
.resume .resume-last { margin-top: 2px; overflow-wrap: anywhere; }
.resume-actions { gap: 10px; margin-top: 20px; }
.resume-actions .wk-btn:not([data-primary]) { background: transparent; border-color: var(--primary-line); color: var(--primary); }
.resume-actions .wk-btn:not([data-primary]):hover { background: var(--panel); }
.trend, .book-info { border-left: 1px solid var(--primary-line); padding-left: clamp(20px, 2.5cqw, 36px); }
.book-info { display: grid; gap: 10px; font-size: 13px; color: var(--ink-2); }
.book-info strong { color: var(--ink); font-size: 16px; overflow-wrap: anywhere; }
.book-info div { display: flex; gap: 22px; margin-top: 12px; }
.book-info button, .trend-toggle { display: flex; align-items: center; gap: 6px; color: var(--primary); cursor: pointer; background: none; border: 0; padding: 4px 0; font: inherit; }
.book-info button:hover { text-decoration: underline; }
.trend-toggle { display: none; }
.trend-head { justify-content: space-between; color: var(--ink-2); font-size: 13px; }
.trend-head button { color: var(--primary); font-size: 12px; }
.trend-head button:hover, .issues:hover { text-decoration: underline; }
.trend-total { color: var(--ink-2); margin-top: 3px; font-size: 13px; font-variant-numeric: tabular-nums; }
.trend-total strong { color: var(--ink); font-size: 25px; font-weight: 650; }
.trend-chart { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 5px; margin-top: 10px; text-align: center; font: 11px/1.2 var(--font-ui); color: var(--ink-2); }
.trend-chart span { height: 48px; display: flex; justify-content: center; align-items: end; border-bottom: 1px solid var(--primary-line); margin-bottom: 6px; }
.trend-chart i { display: block; width: 58%; max-width: 22px; background: var(--primary-line); border-radius: 4px 4px 0 0; }
.trend-chart i[data-met='true'] { background: var(--primary); }
.trend small { display: block; color: var(--ink-3); font-size: 11px; margin-top: 10px; }
.books-tools { gap: 14px; border-bottom: 1px solid var(--line); margin-bottom: 24px; }
.books-tools nav { margin-right: auto; gap: clamp(16px, 2.5cqw, 32px); }
.books-tools button, .books-tools select { color: var(--ink-2); white-space: nowrap; }
.books-tools nav button { height: 54px; border-bottom: 2px solid transparent; display: flex; gap: 6px; align-items: center; }
.books-tools nav button:hover, .view-switch button:hover { color: var(--primary); }
.books-tools nav button[aria-pressed='true'] { color: var(--primary); font-weight: 700; border-bottom-color: currentColor; }
.books-tools nav span { font-size: 12px; font-variant-numeric: tabular-nums; }
.books-tools select { border: 0; background: var(--panel); font: inherit; font-size: 13px; padding: 6px; cursor: pointer; }
.view-switch { padding: 3px; background: var(--panel-sunken); border-radius: 8px; }
.view-switch button { display: grid; place-items: center; width: 34px; height: 28px; border-radius: 6px; }
.view-switch button[aria-pressed='true'] { background: var(--panel); color: var(--primary); box-shadow: 0 1px 3px #20375026; }
.books { display: grid; }
.books article { min-width: 0; }
.book-open { display: grid; width: 100%; min-width: 0; text-align: left; align-items: center; }
.book-open:hover strong { color: var(--primary); }
.book-name { display: grid; gap: 4px; min-width: 0; }
.book-name strong { font-size: 16px; font-weight: 650; line-height: 1.55; overflow-wrap: anywhere; }
.genre, .book-time, .book-stats { font-size: 13px; color: var(--ink-3); min-width: 0; }
.genre, .book-time { text-overflow: ellipsis; overflow: hidden; white-space: nowrap; }
.book-stats { color: var(--ink-2); font-variant-numeric: tabular-nums; }
.book-tools { gap: 10px; font-size: 12px; color: var(--ink-3); }
.book-tools .icon-button { margin-left: auto; border-radius: 6px; }
.book-state { display: inline-flex; align-items: center; gap: 6px; white-space: nowrap; }
.book-state::before { content: ''; width: 6px; height: 6px; border-radius: 50%; background: var(--ink-4); }
.book-state[data-status='ongoing'] { color: var(--primary); }
.book-state[data-status='ongoing']::before { background: var(--primary); }
.book-state[data-status='planning']::before { background: #bc8740; }
.issues { color: var(--alert-ink); }
.books[data-view='grid'] { grid-template-columns: repeat(auto-fill, minmax(175px, 1fr)); gap: 32px clamp(18px, 2.7cqw, 34px); }
.books[data-view='grid'] article { display: flex; flex-direction: column; }
.books[data-view='grid'] .book-open { gap: 6px; }
.books[data-view='grid'] .book-jacket { margin-bottom: 7px; transition: transform 160ms ease; }
.books[data-view='grid'] .book-open:hover .book-jacket { transform: translateY(-3px); }
.books[data-view='grid'] .book-time { display: none; }
.books[data-view='grid'] .book-tools { padding-top: 6px; margin-top: auto; }
.books[data-view='list'] article { display: flex; gap: 20px; padding: 15px 0; border-bottom: 1px solid var(--line); }
.books[data-view='list'] .book-open { grid-template-columns: 52px minmax(0, 1fr) 20% 15%; gap: 18px; }
.books[data-view='list'] .book-tools { width: 174px; flex: none; }
.empty { text-align: center; color: var(--ink-3); margin-top: 7vh; }
.empty h2 { font: 650 21px/1.5 var(--font-prose); color: var(--ink); margin: 14px 0; }
.empty p { margin: 0 0 18px; }
@container (max-width: 940px) {
  .library-inner { width: 93%; }
  .resume-main { grid-template-columns: 110px minmax(0, 1fr); }
  .resume { gap: 16px; padding: 22px; grid-template-columns: minmax(0, 1fr) 260px; }
  .books[data-view='list'] .book-open { grid-template-columns: 48px minmax(0, 1fr) 26%; }
  .books[data-view='list'] .book-time { display: none; }
}
@container (max-width: 790px) {
  .resume { grid-template-columns: 1fr; }
  .trend, .book-info { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; padding: 14px 0 0; border: 0; border-top: 1px solid var(--primary-line); }
  .book-info div { margin: 0; width: 100%; justify-content: space-between; }
  .book-info > span, .book-info > strong { display: none; }
  .trend-total { margin: 0; }
  .trend-total strong { font-size: 16px; }
  .trend-head .goal-edit { display: none; }
  .trend-toggle { display: block; margin-left: auto; font-size: 13px; }
  .trend-chart, .trend small { width: 100%; }
  .trend:not([data-expanded="true"]) :is(.trend-chart, small) { display: none; }
  .books-tools { flex-wrap: wrap; justify-content: end; gap: 4px; margin-bottom: 18px; }
  .books-tools nav { width: 100%; justify-content: space-between; gap: 12px; overflow-x: auto; }
  .books-tools nav button { height: 42px; }
  .books-tools { border: 0; }
}
@container (max-width: 620px) {
  .library-inner { width: calc(100% - 32px); padding: 20px 0 36px; }
  .library-head { flex-wrap: wrap; gap: 12px; margin-bottom: 16px; }
  .library-head h1 { font-size: 22px; }
  .book-search { width: 100%; order: 3; }
  .resume { padding: 18px 16px 12px; margin-bottom: 14px; border-radius: 12px; }
  .resume-main { grid-template-columns: clamp(68px, 21cqw, 105px) minmax(0, 1fr); gap: 14px; }
  .resume h2 { margin: 6px 0; font-size: 19px; }
  .resume p { font-size: 12px; }
  .resume-actions { gap: 8px; margin-top: 12px; flex-wrap: wrap; }
  .resume-actions .wk-btn { min-height: 34px; padding: 0 10px; font-size: 13px; }
  .resume-actions svg { display: none; }
  .trend { padding-top: 10px; justify-content: space-between; }
  .books-tools nav { margin-bottom: 4px; border-bottom: 1px solid var(--line); }
  .books-tools nav button { font-size: 13px; gap: 4px; }
  .books-tools nav button:not([aria-pressed='true']) span { display: none; }
  .books[data-view='grid'] { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 20px 18px; }
  .book-name strong { font-size: 15px; }
  .book-tools { gap: 4px; flex-wrap: wrap; }
  .book-tools .icon-button { width: 30px; height: 32px; }
  .genre, .book-stats { font-size: 12px; }
  .books[data-view='list'] article { display: grid; gap: 0; }
  .books[data-view='list'] .book-open { grid-template-columns: 52px minmax(0, 1fr); gap: 4px 14px; }
  .books[data-view='list'] .book-jacket { grid-row: span 2; }
  .books[data-view='list'] .book-tools { margin-left: 66px; width: auto; gap: 12px; }
}
@media (prefers-reduced-motion: reduce) {
  .books[data-view='grid'] .book-jacket { transition: none; }
}
.shelf-settings::backdrop { background: #0b223061; }

.shelf-settings { width: min(520px, 94vw); margin: auto; padding: 0; color: var(--ink); max-height: 90dvh; overflow: auto; border: var(--hair) solid var(--line-strong); border-radius: 14px; background: var(--paper); box-shadow: 0 18px 56px rgb(0 0 0 / 24%); }
.shelf-settings header { min-height: 72px; display: flex; align-items: center; justify-content: space-between; padding: 14px 20px; border-bottom: 1px solid var(--line); }
.shelf-settings header span { color: var(--ink-4); font: 9px/1 var(--font-mono); }
.shelf-settings h2 { margin: 5px 0 0; font-size: 20px; }
.shelf-settings header button { width: 30px; height: 30px; border: 0; background: transparent; color: var(--ink-2); font-size: 22px; cursor: pointer; }
.shelf-settings-body { display: grid; gap: 16px; padding: 20px; }
.shelf-settings-body > label { position: relative; display: grid; gap: 7px; color: var(--ink-3); font-size: var(--fs-sm); font-weight: 500; }
.shelf-settings-body input { width: 100%; height: 40px; padding: 0 11px; border: var(--hair) solid var(--line-strong); border-radius: 3px; background: var(--paper); color: var(--ink); font: inherit; }
.shelf-settings-body label small { position: absolute; right: 11px; bottom: 12px; color: var(--ink-4); }
.shelf-settings-body fieldset { display: grid; grid-template-columns: repeat(3, 1fr); padding: 0; border: var(--hair) solid var(--line-strong); }
.shelf-settings-body legend { margin-left: 8px; padding: 0 5px; color: var(--ink-4); font-size: var(--fs-xs); }
.shelf-settings-body fieldset button { min-height: 38px; border: 0; border-right: var(--hair) solid var(--line); background: var(--paper); color: var(--ink-3); font: inherit; cursor: pointer; }
.shelf-settings-body fieldset button:last-child { border-right: 0; }
.shelf-settings-body fieldset button[aria-pressed="true"] { background: var(--primary-soft); color: var(--primary); font-weight: 700; }
.shelf-settings-body > p { margin: 0; color: var(--alert-ink); font-size: var(--fs-sm); }
.shelf-settings footer { min-height: 60px; display: flex; align-items: center; justify-content: space-between; gap: 14px; padding: 10px 20px; border-top: var(--hair) solid var(--line); color: var(--ink-4); font-size: var(--fs-xs); }
.shelf-settings footer > div { display: flex; gap: 7px; }
@media (max-width: 620px) {

  .shelf-settings footer { align-items: flex-start; flex-direction: column; }
  .shelf-settings footer > div { align-self: stretch; }
  .shelf-settings footer .wk-btn { flex: 1; }
}
</style>
