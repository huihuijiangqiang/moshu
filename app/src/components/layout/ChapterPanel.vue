<script setup lang="ts">
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import AppIcon from '@/components/ui/AppIcon.vue'
import { useProjectStore } from '@/stores/project'
import type { Chapter } from '@/types'
import { shortTitle } from './manuscript-title'

// 卷章统一预留两行标题的高度，滚动时按下标截取视口附近的节点。
const ROW_HEIGHT = 40
const OVERSCAN_ROWS = 5
const DEFAULT_VIEWPORT_HEIGHT = 480

type LayoutItem =
  | { kind: 'group'; key: string; top: number; volumeIndex: number; title: string; total: number }
  | { kind: 'chapter'; key: string; top: number; position: number; chapter: Chapter }

/** 章节栏只负责作品结构导航；长篇按固定行高只挂载视口附近的节点。 */
const project = useProjectStore()
const props = defineProps<{ createChapterAction?: () => void; createDisabled?: boolean }>()
const filter = ref('')
const search = ref<HTMLInputElement | null>(null)
const viewport = ref<HTMLElement | null>(null)
const scrollTop = ref(0)
const viewportHeight = ref(DEFAULT_VIEWPORT_HEIGHT)
const focusIndex = ref(-1)
const emit = defineEmits<{ pick: []; 'create-chapter': [] }>()
let resizeObserver: ResizeObserver | null = null
let suspended = false

const groups = computed(() => {
  const q = filter.value.trim().toLowerCase()
  const number = q.match(/^(?:第\s*(\d+)\s*章?|(\d+)\s*章|(0\d+))$/)
  const exact = number ? Number(number[1] ?? number[2] ?? number[3]) : null
  return project.byVolume
    .map((group) => ({
      volume: group.volume,
      total: group.chapters.length,
      chapters: q && !group.volume.title.toLowerCase().includes(q)
        ? group.chapters.filter(
            (chapter) => chapter.title.toLowerCase().includes(q) ||
              (exact === null ? String(chapter.index).includes(q) : chapter.index === exact)
          )
        : group.chapters
    }))
    .filter((group) => group.chapters.length > 0)
})

const hits = computed(() => groups.value.reduce((sum, group) => sum + group.chapters.length, 0))
const filteredChapters = computed(() => groups.value.flatMap((group) => group.chapters))

const layoutItems = computed<LayoutItem[]>(() => {
  const items: LayoutItem[] = []
  let position = 0
  for (const group of groups.value) {
    items.push({
      kind: 'group',
      key: `volume-${group.volume.id}`,
      top: items.length * ROW_HEIGHT,
      volumeIndex: group.volume.index,
      title: shortTitle(group.volume.title, '卷'),
      total: group.total
    })
    for (const chapter of group.chapters) {
      position += 1
      items.push({ kind: 'chapter', key: chapter.id, top: items.length * ROW_HEIGHT, position, chapter })
    }
  }
  return items
})

const totalHeight = computed(() => layoutItems.value.length * ROW_HEIGHT)

const visibleItems = computed(() => {
  const start = Math.max(0, Math.floor(scrollTop.value / ROW_HEIGHT) - OVERSCAN_ROWS)
  const end = Math.ceil((scrollTop.value + viewportHeight.value) / ROW_HEIGHT) + OVERSCAN_ROWS
  return layoutItems.value.slice(start, end)
})

const tabStopId = computed(() => {
  const intendedId = focusIndex.value >= 0 ? filteredChapters.value[focusIndex.value]?.id : project.activeId
  const visibleChapters = visibleItems.value.filter(
    (item): item is Extract<LayoutItem, { kind: 'chapter' }> => item.kind === 'chapter'
  )
  const inView = visibleChapters.filter((item) => item.top >= scrollTop.value + ROW_HEIGHT &&
    item.top + ROW_HEIGHT <= scrollTop.value + viewportHeight.value)
  return inView.some((item) => item.chapter.id === intendedId)
    ? intendedId
    : (inView[0] ?? visibleChapters[0])?.chapter.id
})

const volumeHeadings = computed(() => layoutItems.value.filter(
  (item): item is Extract<LayoutItem, { kind: 'group' }> => item.kind === 'group'
))
const stickyGroup = computed(() => {
  const headings = volumeHeadings.value
  for (let i = headings.length - 1; i >= 0; i--) {
    const group = headings[i]
    if (group.top <= scrollTop.value) {
      const next = headings[i + 1]
      const offset = next ? Math.min(0, next.top - scrollTop.value - ROW_HEIGHT) : 0
      return { ...group, offset }
    }
  }
  return null
})

function chapterLabel(chapter: Chapter) {
  const status = chapter.status === 'outlined' ? (chapter.outline.length ? `章纲 ${chapter.outline.length} 条` : '待写')
    : `${chapter.words.toLocaleString()} 字符（含标点）`
  return `第${chapter.index}章 ${shortTitle(chapter.title, '章') || '未命名'} · ${status}${chapter.hasCandidate ? ' · 有候选' : ''}`
}

function measureViewport() {
  if (viewport.value?.clientHeight) viewportHeight.value = viewport.value.clientHeight
}

function handleScroll() {
  scrollTop.value = viewport.value?.scrollTop ?? 0
}

function chapterTop(id: string) {
  const item = layoutItems.value.find(
    (candidate): candidate is Extract<LayoutItem, { kind: 'chapter' }> =>
      candidate.kind === 'chapter' && candidate.chapter.id === id
  )
  return item?.top
}

function revealChapter(id: string, center = false) {
  const element = viewport.value
  const top = chapterTop(id)
  if (!element || top === undefined) return
  const visibleHeight = element.clientHeight || viewportHeight.value
  const visibleTop = element.scrollTop + ROW_HEIGHT
  const visibleBottom = element.scrollTop + visibleHeight
  if (center) element.scrollTop = Math.max(0, Math.min(totalHeight.value - visibleHeight, top - visibleHeight / 2))
  else if (top < visibleTop) element.scrollTop = Math.max(0, top - ROW_HEIGHT)
  else if (top + ROW_HEIGHT > visibleBottom) element.scrollTop = top + ROW_HEIGHT - visibleHeight
  handleScroll()
}

async function locateCurrent() {
  filter.value = ''
  await nextTick()
  const current = project.activeId
  if (!current) return
  revealChapter(current, true)
  const index = filteredChapters.value.findIndex((chapter) => chapter.id === current)
  if (index >= 0) await focusChapter(index)
}

function clearFilter() {
  filter.value = ''
  search.value?.focus()
}

function handleSearchKey(event: KeyboardEvent) {
  if (event.isComposing) return
  if (event.key === 'Escape' && filter.value) {
    event.stopPropagation()
    clearFilter()
  } else if (event.key === 'ArrowDown' && hits.value) {
    event.preventDefault()
    void focusChapter(0)
  }
}

async function focusChapter(index: number) {
  const chapters = filteredChapters.value
  if (!chapters.length) return
  focusIndex.value = Math.max(0, Math.min(index, chapters.length - 1))
  const chapter = chapters[focusIndex.value]
  if (!chapter) return
  revealChapter(chapter.id)
  await nextTick()
  viewport.value?.querySelector<HTMLElement>(`[data-chapter-id="${CSS.escape(chapter.id)}"]`)?.focus({ preventScroll: true })
}

function open(chapter: Chapter) {
  focusIndex.value = filteredChapters.value.findIndex((candidate) => candidate.id === chapter.id)
  // 工作台负责加载正文、切章失败提示和重试，目录只改变选中项。
  project.activeId = chapter.id
  emit('pick')
}

function handleChapterKeydown(event: KeyboardEvent, chapter: Chapter) {
  const currentIndex = filteredChapters.value.findIndex((candidate) => candidate.id === chapter.id)
  if (currentIndex < 0) return
  let nextIndex: number | null = null
  if (event.key === 'ArrowDown') nextIndex = currentIndex + 1
  else if (event.key === 'ArrowUp') nextIndex = currentIndex - 1
  else if (event.key === 'Home') nextIndex = 0
  else if (event.key === 'End') nextIndex = filteredChapters.value.length - 1
  else if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    open(chapter)
    return
  }
  if (nextIndex === null) return
  event.preventDefault()
  void focusChapter(nextIndex)
}

watch(filter, async () => {
  focusIndex.value = filteredChapters.value.findIndex((chapter) => chapter.id === project.activeId)
  if (viewport.value) viewport.value.scrollTop = 0
  scrollTop.value = 0
  await nextTick()
  if (!filter.value && project.activeId) revealChapter(project.activeId, true)
})

watch(
  () => project.activeId,
  async (id) => {
    if (!id || suspended) return
    if (filter.value && !filteredChapters.value.some((chapter) => chapter.id === id)) filter.value = ''
    focusIndex.value = filteredChapters.value.findIndex((chapter) => chapter.id === id)
    await nextTick()
    revealChapter(id)
  }
)

function restoreViewport() {
  measureViewport()
  handleScroll()
  if (project.activeId) {
    focusIndex.value = filteredChapters.value.findIndex((chapter) => chapter.id === project.activeId)
    revealChapter(project.activeId, true)
  }
}

onMounted(async () => {
  await nextTick()
  if (!viewport.value) return
  restoreViewport()
  if (typeof ResizeObserver !== 'undefined' && viewport.value) {
    resizeObserver = new ResizeObserver(measureViewport)
    resizeObserver.observe(viewport.value)
  } else {
    window.addEventListener('resize', measureViewport)
  }
})

// KeepAlive 重新插入节点时浏览器可能将 scrollTop 清零，却不会派发 scroll。
// 首次挂载也会执行 onActivated，仅在实际离开并返回后重新同步。
onDeactivated(() => { suspended = true })
onActivated(async () => {
  if (!suspended) return
  suspended = false
  if (filter.value && project.activeId && !filteredChapters.value.some(chapter => chapter.id === project.activeId)) {
    filter.value = ''
  }
  await nextTick()
  if (!suspended && viewport.value) restoreViewport()
})

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  window.removeEventListener('resize', measureViewport)
})
</script>

<template>
  <div class="chapter-panel" :style="{ '--chapter-height': `${ROW_HEIGHT}px` }">
    <div class="wk-head">
      <span>章节</span>
      <span class="chapter-count" aria-live="polite">{{ filter ? `${hits} / ` : '' }}{{ project.chapters.length }}</span>
      <button class="chapter-action chapter-locate" type="button" title="定位当前章节" aria-label="定位当前章节" :disabled="!project.active" @click="locateCurrent">
        <svg width="17" height="17" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" aria-hidden="true">
          <circle cx="10" cy="10" r="6.3" /><circle cx="10" cy="10" r="1.5" fill="currentColor" stroke="none" />
          <path d="M10 1.7v3M10 15.3v3M1.7 10h3M15.3 10h3" />
        </svg>
      </button>
      <button class="chapter-action chapter-create" type="button" :disabled="props.createDisabled" title="新建章节" aria-label="新建章节" @click="props.createChapterAction?.(); emit('create-chapter')">
        <AppIcon name="plus" :size="17" />
      </button>
    </div>

    <div class="chapter-filter">
      <AppIcon name="search" :size="15" />
      <input ref="search" v-model="filter" class="wk-input" placeholder="搜章号、章名或卷名" aria-label="筛选章节" @keydown="handleSearchKey">
      <button v-if="filter" class="chapter-action" type="button" aria-label="清除筛选" title="清除筛选" @click="clearFilter">
        <AppIcon name="close" :size="14" />
      </button>
    </div>

    <div v-show="groups.length" class="chapter-list-shell">
      <div
        ref="viewport"
        class="chapter-viewport"
        role="listbox"
        aria-label="章节列表"
        @scroll="handleScroll"
      >
        <div class="chapter-virtual-canvas" role="presentation" :style="{ height: `${totalHeight}px` }">
          <div
            v-if="stickyGroup"
            class="wk-group chapter-sticky-group"
            aria-hidden="true"
            :title="`第${stickyGroup.volumeIndex}卷 · ${stickyGroup.title}`"
            :style="{ transform: `translateY(${stickyGroup.offset}px)` }"
          >
            <span class="chapter-volume-index">第{{ stickyGroup.volumeIndex }}卷</span>
            <span class="chapter-group-title">{{ stickyGroup.title }}</span>
            <span class="chapter-group-total">{{ stickyGroup.total }} 章</span>
          </div>
          <template v-for="item in visibleItems" :key="item.key">
            <div
              v-if="item.kind === 'group'"
              class="wk-group chapter-virtual-item"
              :title="`第${item.volumeIndex}卷 · ${item.title}`"
              :style="{ transform: `translateY(${item.top}px)` }"
              role="presentation"
            >
              <span class="chapter-volume-index">第{{ item.volumeIndex }}卷</span>
              <span class="chapter-group-title">{{ item.title }}</span>
              <span class="chapter-group-total">{{ item.total }} 章</span>
            </div>

            <button
              v-else
              :id="`chapter-option-${item.chapter.id}`"
              class="wk-row chapter-virtual-item"
              type="button"
              role="option"
              :title="chapterLabel(item.chapter)"
              :aria-label="chapterLabel(item.chapter)"
              :data-chapter-id="item.chapter.id"
              :style="{ transform: `translateY(${item.top}px)` }"
              :aria-selected="item.chapter.id === project.activeId"
              :aria-posinset="item.position"
              :aria-setsize="filteredChapters.length"
              :tabindex="tabStopId === item.chapter.id ? 0 : -1"
              @click="open(item.chapter)"
              @focus="focusIndex = filteredChapters.findIndex((chapter) => chapter.id === item.chapter.id)"
              @keydown="handleChapterKeydown($event, item.chapter)"
            >
              <span class="wk-row-num">{{ String(item.chapter.index).padStart(3, '0') }}</span>
              <span class="wk-row-name">{{ shortTitle(item.chapter.title, '章') || '未命名' }}</span>
              <span v-if="item.chapter.hasCandidate" class="wk-row-meta chapter-candidate">有候选</span>
              <span v-else-if="item.chapter.status === 'outlined'" class="wk-row-meta chapter-outline">{{ item.chapter.outline.length ? `章纲 ${item.chapter.outline.length}` : '待写' }}</span>
              <span v-else class="wk-row-meta chapter-words">{{ item.chapter.words < 1000 ? item.chapter.words : (item.chapter.words / 1000).toFixed(1) + 'k' }}</span>
            </button>
          </template>
        </div>
      </div>
    </div>

    <p v-if="!groups.length && !project.loading" class="chapter-empty" role="status">
      {{ filter ? '没有匹配的章节，换个章号或标题试试。' : '还没有章节。' }}
    </p>
  </div>
</template>

<style scoped>
.chapter-panel {
  --bookmark: var(--accent, var(--primary));
  --selected: color-mix(in srgb, var(--bookmark) 11%, var(--panel));
  container-type: inline-size;
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  overflow: hidden;
}
.chapter-panel .wk-head {
  position: static;
  flex: none;
  gap: 6px;
  height: var(--row-h-md);
  padding: 0 12px 0 16px;
  border: 0;
  background: transparent;
  color: var(--ink);
  font-size: var(--fs-md);
  font-weight: 650;
}
.chapter-panel .chapter-candidate { color: var(--bookmark); font-weight: 600; }
.chapter-count {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  margin-right: auto;
  color: var(--ink-3);
  font: 500 var(--fs-sm)/1.4 var(--font-ui);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.chapter-action {
  flex: none;
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  padding: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ink-3);
  cursor: pointer;
}
.chapter-create { background: var(--selected); color: var(--bookmark); }
.chapter-action:hover:enabled { background: var(--selected); color: var(--bookmark); }
.chapter-create:hover:enabled { background: var(--bookmark); color: var(--panel); }
.chapter-action:disabled { opacity: .45; cursor: default; }
.chapter-action:focus-visible { outline: 2px solid var(--bookmark); outline-offset: 1px; }
.chapter-filter {
  flex: none;
  display: flex;
  align-items: center;
  gap: 7px;
  height: var(--ctl-h);
  margin: 2px 12px 6px;
  padding: 0 3px 0 9px;
  background: var(--panel-sunken);
  border-radius: 7px;
  color: var(--ink-3);
}
.chapter-filter:focus-within {
  background: var(--panel);
  box-shadow: inset 0 0 0 1px var(--bookmark);
  color: var(--bookmark);
}
.chapter-filter .wk-input {
  flex: 1;
  min-width: 0;
  height: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  font-size: var(--fs-sm);
  caret-color: var(--bookmark);
}
.chapter-filter .wk-input::placeholder { color: var(--ink-3); }
.chapter-list-shell {
  position: relative;
  flex: 1;
  min-height: 0;
  overflow: hidden;
}
.chapter-viewport {
  height: 100%;
  overflow-x: hidden;
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-gutter: stable;
  scrollbar-width: thin;
  scrollbar-color: var(--line-strong) transparent;
  scroll-padding-top: var(--chapter-height);
}
.chapter-virtual-canvas { position: relative; width: 100%; }
.chapter-virtual-item {
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
}
.chapter-panel .wk-group {
  height: var(--chapter-height);
  gap: 8px;
  padding: 0 12px 0 14px;
  border: 0;
  background: var(--panel);
  color: var(--ink-2);
}
.wk-group.chapter-sticky-group {
  position: sticky;
  top: 0;
  z-index: 3;
}
.chapter-volume-index,
.chapter-group-total {
  flex: none;
  white-space: nowrap;
  color: var(--ink-3);
  font: 500 var(--fs-xs)/1.5 var(--font-ui);
  font-variant-numeric: tabular-nums;
}
.chapter-group-title {
  font: 650 var(--fs-md)/18px var(--font-prose);
  color: var(--ink);
}
.chapter-group-total { margin-left: auto; }
.chapter-panel .wk-row {
  left: 6px;
  width: calc(100% - 12px);
  min-height: 0;
  height: var(--chapter-height);
  gap: 8px;
  padding: 0 7px 0 13px;
  border: 0;
  border-radius: 7px;
  color: var(--ink-2);
  font: 400 var(--fs)/18px var(--font-ui);
  box-shadow: none;
}
.chapter-panel .wk-row:hover { background: var(--panel-sunken); color: var(--ink); }
.chapter-panel .wk-row[aria-selected='true'] {
  background: var(--selected);
  box-shadow: none;
  color: var(--ink);
  font-weight: 600;
}
/* 书签贴着章号，双行标题也保持对齐。 */
.chapter-panel .wk-row[aria-selected='true']::before {
  content: '';
  position: absolute;
  top: 0;
  left: 3px;
  width: 5px;
  height: 19px;
  background: var(--bookmark);
  clip-path: polygon(0 0, 100% 0, 100% 100%, 50% 82%, 0 100%);
}
.chapter-group-title,
.chapter-panel .wk-row-name {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  overflow: hidden;
  min-width: 0;
  max-height: 36px;
  white-space: normal;
  overflow-wrap: anywhere;
  line-break: strict;
}
.chapter-panel .wk-row-num,
.chapter-panel .wk-row-meta {
  color: var(--ink-3);
  font-size: var(--fs-xs);
  font-weight: 400;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.chapter-panel .wk-row[aria-selected='true'] .wk-row-num { color: var(--bookmark); font-weight: 600; }
.chapter-panel .wk-row-meta { font-family: var(--font-ui); }
.chapter-empty {
  margin: 0;
  padding: var(--u5) var(--u3);
  color: var(--ink-3);
  font-size: var(--fs-sm);
  line-height: 1.7;
}
.wk-row:focus-visible {
  position: absolute;
  z-index: 2;
  outline: 2px solid var(--bookmark);
  outline-offset: -2px;
}
@container (max-width: 220px) {
  .chapter-panel .wk-group { gap: 6px; padding: 0 9px; }
  .chapter-panel .wk-row { left: 3px; width: calc(100% - 6px); gap: 6px; padding-right: 5px; }
  .chapter-filter { margin-inline: 8px; }
}
@container (max-width: 190px) {
  .chapter-group-total, .chapter-words { display: none; }
}
@media (max-width: 840px) {
  .chapter-panel .wk-head { padding-right: 44px; }
  .chapter-action { width: 32px; height: 32px; }
}
@media (max-width: 700px) {
  /* 写作台在手机上只提供阅读和速记。 */
  .chapter-create { display: none; }
}
</style>
