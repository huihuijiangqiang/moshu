<script setup lang="ts">
import { computed } from 'vue'
import { useProjectNavigation } from '@/composables/use-project-navigation'
import type { GenerationCoverageCheck, ManuscriptSource } from '@/types'

const props = defineProps<{
  checks: GenerationCoverageCheck[]
  mode: 'saved' | 'candidate' | 'prompt'
}>()
const emit = defineEmits<{ locate: [paragraph: number] }>()
const { toProject } = useProjectNavigation()
const continuity = computed(() => props.checks.filter(item => item.id.startsWith('continuity.')))
const outline = computed(() => props.mode === 'prompt' ? [] : props.checks.filter(
  item => item.sourceType === 'outline' && item.checkType === 'requirement'
))
const supported = computed(() => outline.value.filter(item => item.matchLevel === 'supported').length)

function sourceLabel(source: ManuscriptSource) {
  const base = source.source === 'body' ? `第 ${source.chapterIndex} 章`
    : { outline: '章纲', candidate: '候选', codex: '人物设定', instruction: '作者备注' }[source.source]
  const anchor = /^P(\d+)$/.exec(source.sourceAnchor ?? '')
  return [base, anchor ? `第 ${Number(anchor[1]) + 1} 段` : '', source.bodyRev ? `第 ${source.bodyRev} 版` : '']
    .filter(Boolean).join(' · ')
}
</script>

<template>
  <div v-if="continuity.length || outline.length" class="evidence-checks">
    <details v-if="continuity.length" class="continuity" open>
      <summary>前情待核对 <span>{{ continuity.length }} 项</span></summary>
      <article v-for="check in continuity" :key="check.id">
        <h4>{{ check.label }}</h4>
        <p>{{ check.message }}</p>
        <blockquote v-for="(source, i) in check.sourceRefs" :key="i">
          <RouterLink
            v-if="source.source === 'body' && source.chapterId"
            :to="{ path: toProject('write'), query: { chapter: source.chapterId } }"
            target="_blank" rel="noopener" title="在新标签页核对当前正文"
          >{{ sourceLabel(source) }} ↗</RouterLink>
          <small v-else>{{ sourceLabel(source) }}</small>
          <p v-if="source.quote">{{ source.quote }}</p>
        </blockquote>
      </article>
    </details>
    <details v-if="outline.length" :open="mode === 'saved'">
      <summary>细纲对照 <span>{{ supported }} / {{ outline.length }} 条有较完整的字面证据</span></summary>
      <p class="hint">
        {{ mode === 'saved' ? '按当前章纲核对已保存正文。' : '按生成时章纲核对，段号按未拒绝的文字重排。' }}
        改写和隐喻可能漏检，请结合原文判断。
      </p>
      <article v-for="(item, i) in outline" :key="item.id">
        <h4>
          第 {{ item.outlineOrder ?? i + 1 }} 条
          <span :class="{ supported: item.matchLevel === 'supported' }">
            {{ item.matchLevel === 'supported' ? '有字面证据' : item.matchLevel === 'partial' ? '部分命中' : '待核对' }}
          </span>
        </h4>
        <p>{{ item.expected.join(' · ') }}</p>
        <small v-if="item.expectedTruncated">这里只显示细纲节选</small>
        <blockquote v-for="(excerpt, j) in item.evidence" :key="j">
          <button v-if="mode === 'candidate' && item.paragraphNumbers?.[j]" type="button"
            @click="emit('locate', item.paragraphNumbers[j])">{{ excerpt }} ↘</button>
          <p v-else>{{ excerpt }}</p>
        </blockquote>
        <small v-if="!item.evidence.length">未找到足够的字面证据</small>
      </article>
    </details>
  </div>
</template>

<style scoped>
.evidence-checks { min-width: 0; color: var(--ink); font-size: var(--fs-sm); overflow-wrap: anywhere; }
details { border-block-start: var(--hair) solid var(--line); }
summary { padding: 10px 0; cursor: pointer; font-weight: 620; line-height: 1.75; }
summary span, small, .hint { color: var(--ink-2); font-size: var(--fs-xs); font-weight: 400; }
summary span { margin-left: 4px; }
.continuity summary { color: var(--alert); }
article { padding: 10px 0; display: grid; gap: 6px; }
article + article { border-top: var(--hair) dashed var(--line-strong); }
h4 { display: flex; gap: 8px; align-items: baseline; margin: 0; font-size: var(--fs-sm); }
h4 span { margin-left: auto; font-size: var(--fs-xs); font-weight: 500; color: var(--ink-2); }
h4 .supported, a { color: var(--primary); }
p { margin: 0; line-height: 1.75; }
blockquote { margin: 0; padding: 6px 10px; border-left: 2px solid var(--line-strong); background: var(--panel-sunken); }
blockquote p, button { color: var(--ink-2); font: 400 var(--fs-sm)/1.8 var(--font-serif); }
a { font-size: var(--fs-xs); text-decoration: none; }
button { border: 0; padding: 0; background: transparent; text-align: left; cursor: pointer; }
button:hover, a:hover { color: var(--primary); text-decoration: underline; text-underline-offset: 3px; }
:is(summary,button,a):focus-visible { outline: 2px solid var(--primary); outline-offset: 2px; }
</style>
