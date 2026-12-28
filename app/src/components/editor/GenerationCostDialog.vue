<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, useId, watch } from 'vue'
import { generationCostApi, type GenerationEstimate } from '@/api/generation'
import { ApiError, USE_MOCK } from '@/api/http'
import { getLoginId } from '@/api/session'
import type { GenerateOptions, InlineGenerateOptions } from '@/types'

const props = defineProps<{ chapterId?: string | null; online: boolean }>()
const dialog = ref<HTMLDialogElement>()
const titleId = useId()
const title = ref('')
const quote = ref<GenerationEstimate | null>(null)
const problem = ref('')
type Confirmation = Pick<GenerateOptions, 'expectedBilling' | 'expectedProvider'>
let pending: { controller: AbortController; login: string | null; resolve: (value: Confirmation | null) => void } | undefined

function finish(value: Confirmation | null = null) {
  const active = pending
  if (!active) return
  pending = undefined
  active.controller.abort()
  if (dialog.value?.open) dialog.value.close()
  quote.value = null
  active.resolve(active.login === getLoginId() ? value : null)
}

function approve() {
  const current = quote.value
  if (!current || props.chapterId !== current.chapterId || !props.online) return finish()
  finish({
    expectedProvider: current.provider,
    ...(current.billing.mode === 'platform' && { expectedBilling: current.billing })
  })
}

function confirm(options: GenerateOptions | InlineGenerateOptions, draftId?: string): Promise<Confirmation | null> {
  if (pending || options.chapterId !== props.chapterId || !props.online) return Promise.resolve(null)
  const controller = new AbortController()
  const result = new Promise<Confirmation | null>(resolve => {
    pending = { controller, login: getLoginId(), resolve }
  })
  quote.value = null
  problem.value = ''
  title.value = draftId ? '从候选末尾继续' : 'action' in options ? options.action : '生成首章'
  void nextTick(() => {
    if (!controller.signal.aborted && dialog.value && !dialog.value.open) dialog.value.showModal()
  })
  void generationCostApi.estimate(options, draftId, controller.signal).then(data => {
    if (controller.signal.aborted) return
    if (USE_MOCK && data === null) return finish({ expectedProvider: options.expectedProvider })
    if (!data || data.chapterId !== options.chapterId || data.targetWords !== options.targetWords ||
        !Number.isSafeInteger(data.promptTokens) || !Number.isSafeInteger(data.reservedOutput) ||
        (data.provider.source === 'user' ? data.billing.mode !== 'user_key' :
          data.billing.mode !== 'platform' || !data.billing.rateId ||
          !Number.isSafeInteger(data.billing.estimatedReservedCredits) || data.billing.estimatedReservedCredits < 0)) {
      problem.value = '本次费用无法核对，未发起生成。'
      return
    }
    quote.value = data
  }).catch(error => {
    if (controller.signal.aborted) return
    problem.value = error instanceof ApiError && error.status === 409
      ? '正文、候选或模型配置已变化，请重新打开后核对。'
      : error instanceof ApiError && error.status === 403
        ? '当前账号没有本章的生成权限。'
        : error instanceof ApiError && error.status === 422
          ? '请检查上下文长度、选区和模型配置。未发起生成。'
          : '费用核对失败，请稍后重试。未发起生成。'
  })
  return result
}

watch(() => [props.chapterId, props.online], () => finish())
onBeforeUnmount(() => finish())
defineExpose({ confirm })
</script>

<template>
  <dialog ref="dialog" class="generation-cost" :aria-labelledby="titleId" @cancel.prevent="finish()">
    <h2 :id="titleId">{{ title }}</h2>
    <p v-if="problem" role="alert">{{ problem }}</p>
    <template v-else-if="quote">
      <p>{{ quote.modelId }} · {{ quote.targetWords.toLocaleString() }} 字</p>
      <dl>
        <div><dt>预计输入</dt><dd>{{ quote.promptTokens.toLocaleString() }} token</dd></div>
        <div><dt>预留输出</dt><dd>{{ quote.reservedOutput.toLocaleString() }} token</dd></div>
        <div v-if="quote.billing.mode === 'platform'">
          <dt>本次最多扣除</dt><dd>{{ quote.billing.estimatedReservedCredits.toLocaleString() }} 积分</dd>
        </div>
      </dl>
      <p>{{ quote.billing.mode === 'platform' ? '未使用的积分会退回。费率或预留上限变高时需重新确认。'
        : '使用个人模型，费用由服务商结算。站内不扣积分。' }}</p>
    </template>
    <p v-else role="status">正在核对用量，尚未生成正文…</p>
    <footer>
      <button class="wk-btn" type="button" autofocus @click="finish()">{{ problem ? '关闭' : '取消' }}</button>
      <button v-if="quote" class="wk-btn" data-primary="true" type="button" @click="approve">确认生成</button>
    </footer>
  </dialog>
</template>

<style scoped>
dialog { width: min(396px, calc(100vw - 32px)); border: 1px solid var(--line); border-radius: 12px; padding: 24px; background: var(--panel); color: var(--ink); box-shadow: 0 20px 65px #10273c24; }
dialog::backdrop { background: rgb(12 28 42 / 32%); }
h2 { font-size: 18px; margin: 0 0 6px; }
p { font-size: var(--fs-sm); color: var(--ink-2); margin: 0; line-height: 1.7; overflow-wrap: anywhere; }
dl { margin: 18px 0 12px; font-size: var(--fs-sm); }
dl div, footer { display: flex; gap: 8px; justify-content: space-between; flex-wrap: wrap; }
dl div { padding-block: 10px; border-bottom: var(--hair) solid var(--line); }
dd { margin: 0; font-variant-numeric: tabular-nums; font-weight: 600; }
dl div:last-child dd { color: var(--primary); }
footer { margin-top: 22px; justify-content: flex-end; }
[role="alert"] { color: var(--alert); }
</style>
