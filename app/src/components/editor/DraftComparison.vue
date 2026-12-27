<script setup lang="ts">
import { computed, ref } from 'vue'
import { saveFile } from '@/api/exports'
import { compareDrafts } from '@/editor/draft-comparison'

const props = defineProps<{ cloud: string; local: string; chapter?: number; revision?: number }>()
const comparison = computed(() => compareDrafts(props.cloud, props.local))
const expanded = ref(false)
function download() {
  const blob = new Blob([comparison.value.local], { type: 'text/plain;charset=utf-8' })
  saveFile(blob, `第${props.chapter ?? ''}章-本地草稿-${Date.now()}.txt`)
}
</script>

<template>
  <div class="draft-compare">
    <div class="compare-tools">
      <span>{{ comparison.hint }}</span>
      <button class="wk-btn wk-btn-xs" type="button" :aria-expanded="expanded" @click="expanded = !expanded">
        {{ expanded ? '收起全文' : '全文对照' }}
      </button>
      <button v-if="comparison.local" class="wk-btn wk-btn-xs" type="button" @click="download">下载本地稿 TXT</button>
    </div>
    <div class="compare-text" :class="{ expanded }" aria-live="polite">
      <div>
        <b>云端正文{{ revision !== undefined ? ' · 第 ' + revision + ' 版' : '' }}</b>
        <p>{{ expanded ? comparison.cloud || '空白正文' : comparison.cloudExcerpt }}</p>
      </div>
      <div>
        <b>本地草稿</b>
        <p>{{ expanded ? comparison.local || '空白正文' : comparison.localExcerpt }}</p>
      </div>
    </div>
  </div>
</template>

<style scoped>
.draft-compare { width: 100%; min-width: 0; font-size: var(--fs-sm); color: var(--ink-2); }
.compare-tools { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin: 10px 0; }
.compare-tools span { margin-right: auto; }
.compare-text { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(190px, 100%), 1fr)); gap: 12px; margin-bottom: 12px; }
.compare-text > div { border-left: 2px solid var(--line-strong); padding-left: 10px; min-width: 0; }
.compare-text > div:last-child { border-left-color: var(--primary); }
.compare-text p { font-family: var(--font-serif); margin: 4px 0 0; font-size: 15px; line-height: 1.7; overflow-wrap: anywhere; white-space: pre-wrap; max-height: 10em; overflow: auto; }
.compare-text.expanded p { max-height: 45vh; }
</style>
