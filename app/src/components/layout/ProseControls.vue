<script setup lang="ts">
import type { GenerationControls } from '@/types'

defineProps<{
  scope: 'chapter' | 'segment'
  styleName?: string
  disabled?: boolean
}>()
const dialogue = defineModel<GenerationControls['dialogueDensity']>('dialogue', { required: true })
const style = defineModel<boolean>('useStyle', { required: true })
const instruction = defineModel<string>('instruction', { required: true })
</script>

<template>
  <div class="prose-controls">
    <div class="prose-row">
      <label>对白密度
        <select v-model="dialogue" class="wk-input" :disabled="disabled">
          <option value="low">偏少</option>
          <option value="mid">均衡</option>
          <option value="high">偏多</option>
        </select>
      </label>
      <label v-if="styleName" class="prose-style">
        <span>使用风格档</span>
        <span class="prose-style-name">
          <input v-model="style" type="checkbox" :disabled="disabled" />
          <span :title="styleName">{{ styleName }}</span>
        </span>
      </label>
      <div v-else class="prose-unset"><span>风格档</span><span>作品未绑定</span></div>
    </div>
    <label class="prose-instruction">
      <span>{{ scope === 'chapter' ? '本章要求' : '本轮补充要求' }}（可选）</span>
      <textarea
        v-model="instruction" rows="3" maxlength="2000" :disabled="disabled" class="wk-input"
        :placeholder="scope === 'chapter'
          ? '例如，跟着女主的视角写，直到最后才让她认出对手。'
          : '例如，保留线索，先别揭开来信人的身份。'"
      />
    </label>
    <div v-if="instruction" class="prose-caption">
      <span>{{ scope === 'chapter' ? '切换章节后清空' : '本章连续生成时每段沿用' }}</span>
      <span>{{ instruction.length }} / 2000</span>
    </div>
  </div>
</template>

<style scoped>
.prose-controls { display: grid; gap: var(--u3); min-width: 0; color: var(--ink-2); font-size: var(--fs-sm); }
.prose-row { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--u3); }
.prose-controls label, .prose-unset { display: grid; min-width: 0; gap: var(--u1); }
.prose-style-name, .prose-unset > :last-child { display: flex; align-items: center; gap: 6px; min-width: 0; min-height: var(--ctl-h); }
.prose-style-name > span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.prose-style input { margin: 0; accent-color: var(--primary); }
.prose-controls .wk-input { min-width: 0; font: inherit; }
.prose-instruction textarea.wk-input { padding-block: 6px; height: auto; line-height: 1.65; resize: vertical; }
.prose-caption, .prose-unset > :last-child { color: var(--ink-3); font-size: var(--fs-xs); }
.prose-caption { display: flex; justify-content: space-between; gap: 4px; margin-top: calc(-1 * var(--u2)); font-variant-numeric: tabular-nums; }
</style>
