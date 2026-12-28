<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import QRCode from 'qrcode'
import { billingApi, type BillingOrder, type BillingProduct, type BillingStatus } from '@/api/billing'
import { useShellStore } from '@/stores/shell'
import { useUsageStore } from '@/stores/usage'

const shell = useShellStore()
const usage = useUsageStore()
const products = ref<BillingProduct[]>([])
const billingStatus = ref<BillingStatus | null>(null)
const billingLoading = ref(false)
const billingLoadError = ref('')
const orders = ref<BillingOrder[]>([])
const activeOrder = ref<BillingOrder | null>(null)
const checkoutQr = ref('')
const billingBusy = ref('')
const billingError = ref('')
let paymentPollTimer: ReturnType<typeof setTimeout> | null = null
const PAYMENT_POLL_MS = 4000

function stopPaymentPolling() {
  if (paymentPollTimer !== null) clearTimeout(paymentPollTimer)
  paymentPollTimer = null
}

function schedulePaymentPolling() {
  stopPaymentPolling()
  if (activeOrder.value?.status !== 'pending') return
  paymentPollTimer = setTimeout(() => { void pollActiveOrder() }, PAYMENT_POLL_MS)
}

function applyUpdatedOrder(updated: BillingOrder) {
  orders.value = orders.value.map((item) => item.id === updated.id ? updated : item)
  if (activeOrder.value?.id === updated.id) activeOrder.value = updated
  if (updated.status !== 'pending') stopPaymentPolling()
}

async function pollActiveOrder() {
  paymentPollTimer = null
  const order = activeOrder.value
  if (!order || order.status !== 'pending') return
  if (document.visibilityState === 'hidden' || billingBusy.value) {
    schedulePaymentPolling()
    return
  }
  try {
    const updated = await billingApi.syncOrder(order.id)
    applyUpdatedOrder(updated)
    if (updated.status === 'paid') await usage.load(true)
  } catch {
    // 自动查单失败不打断扫码；保留手动查询入口并在下一周期重试。
  } finally {
    if (activeOrder.value?.status === 'pending') schedulePaymentPolling()
  }
}

async function loadBilling() {
  billingLoading.value = true
  billingLoadError.value = ''
  const [productResult, statusResult, orderResult] = await Promise.allSettled([
    billingApi.products(), billingApi.status(), billingApi.orders()
  ])
  if (productResult.status === 'fulfilled') products.value = productResult.value
  if (statusResult.status === 'fulfilled') billingStatus.value = statusResult.value
  if (orderResult.status === 'fulfilled') orders.value = orderResult.value
  const failed = [productResult, statusResult, orderResult].filter((result) => result.status === 'rejected')
  if (failed.length) {
    billingLoadError.value = failed.length === 3
      ? '支付商品、渠道状态和订单暂时无法读取。'
      : '部分支付信息暂时无法读取。'
  }
  billingLoading.value = false
}

onMounted(() => {
  shell.setCrumb('用量与计费')
  void usage.load(true).catch(() => undefined)
  void loadBilling()
})

const data = computed(() => usage.summary)
const remainingPct = computed(() => {
  if (!data.value?.quota) return 0
  return Math.max(0, Math.min(100, Math.round(data.value.remaining / data.value.quota * 100)))
})
const maxDaily = computed(() => Math.max(1, ...(data.value?.daily.map((item) => item.credits) ?? [1])))
const configuredProviders = computed(() => (['wechat', 'alipay'] as const).filter((provider) => billingStatus.value?.providers[provider].configured))
const recentOrders = computed(() => orders.value.slice(0, 5))
const platformTokens = computed(() => data.value?.platform_usage?.reduce(
  (total, row) => total + row.prompt_tokens + row.completion_tokens, 0
) ?? 0)

function signedWords(delta: number) {
  return (delta > 0 ? '+' : '') + delta.toLocaleString('zh-CN')
}

function averageDifference(total: number, count: number) {
  const average = total / count
  return average > 0 && average < 0.1 ? '不足 0.1' : average.toLocaleString('zh-CN', { maximumFractionDigits: 1 })
}

function providerStateLabel(state: string, configured: boolean) {
  if (configured || state === 'ready') return '已就绪'
  return ({
    credentials_required: '待配置商户凭证',
    invalid_configuration: '商户配置无效',
    invalid_credentials: '商户凭证无效',
    unavailable: '渠道暂不可用',
    disabled: '渠道已停用'
  } as Record<string, string>)[state] ?? '未就绪'
}

function orderStatus(status: BillingOrder['status']) {
  return ({ pending: '待支付', paid: '已到账', cancelled: '已关闭', failed: '失败', refund_pending: '退款处理中', refunded: '已退款', partially_refunded: '部分退款' })[status]
}

function providerLabel(provider: BillingOrder['provider']) {
  return provider === 'wechat' ? '微信支付' : '支付宝'
}

async function buy(product: BillingProduct, provider: BillingOrder['provider']) {
  billingBusy.value = `${product.id}:${provider}`
  billingError.value = ''
  try {
    const result = await billingApi.createOrder({
      product_code: product.code,
      provider,
      idempotency_key: crypto.randomUUID()
    })
    activeOrder.value = result
    orders.value = [result, ...orders.value.filter((order) => order.id !== result.id)]
    checkoutQr.value = result.payment.checkout_url
      ? await QRCode.toDataURL(result.payment.checkout_url, { width: 240, margin: 1, errorCorrectionLevel: 'M' })
      : ''
    schedulePaymentPolling()
  } catch {
    billingError.value = '支付订单创建失败，请确认渠道配置后重试。'
  } finally {
    billingBusy.value = ''
  }
}

async function updateOrder(order: BillingOrder, action: 'sync' | 'close' | 'refund') {
  billingBusy.value = `${action}:${order.id}`
  billingError.value = ''
  try {
    const updated = action === 'sync'
      ? await billingApi.syncOrder(order.id)
      : action === 'close'
        ? await billingApi.closeOrder(order.id)
        : await billingApi.refundOrder(order.id, '用户从用量页申请退款')
    applyUpdatedOrder(updated)
    if (updated.status === 'paid' || updated.status === 'refunded' || updated.status === 'partially_refunded') {
      await usage.load(true)
    }
  } catch {
    billingError.value = action === 'refund' ? '退款申请未完成，请稍后重试。' : '订单状态更新失败，请稍后重试。'
  } finally {
    billingBusy.value = ''
  }
}

function closeCheckout() {
  stopPaymentPolling()
  activeOrder.value = null
  checkoutQr.value = ''
}

onUnmounted(stopPaymentPolling)

function shortDate(value: string) {
  const date = new Date(`${value}T00:00:00`)
  return `${date.getMonth() + 1}/${date.getDate()}`
}

function fullTime(value: string) {
  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false
  }).format(new Date(value))
}

function resetDate(value: string | null) {
  if (!value) return '尚未安排'
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric', month: 'long', day: 'numeric'
  }).format(new Date(value))
}
</script>

<template>
  <div class="usage-page">
    <div v-if="usage.loading && !data" class="usage-state">正在核对用量台账…</div>
    <div v-else-if="usage.error && !data" class="usage-state" data-error>
      <strong>用量台账读取失败</strong><span>{{ usage.error }}</span>
      <button type="button" @click="usage.load(true)">重新读取</button>
    </div>
    <template v-else-if="data">
      <header class="usage-statement">
        <div class="statement-title">
          <span>MONTHLY MODEL LEDGER</span>
          <h1>{{ data.plan_label }}用量单</h1>
          <p>中断的写作请求不扣平台积分。自带模型的费用以服务商账单为准。</p>
        </div>
        <div class="balance-block">
          <span>当前可用</span>
          <strong>{{ data.available.toLocaleString() }}</strong>
          <small>月度 {{ data.remaining.toLocaleString() }} · 充值 {{ data.purchased_remaining.toLocaleString() }}</small>
        </div>
      </header>

      <div class="quota-rule" role="progressbar" :aria-valuenow="remainingPct" aria-valuemin="0" aria-valuemax="100">
        <span :style="{ width: remainingPct + '%' }" />
      </div>

      <main class="usage-ledger">
        <section class="ledger-main">
          <div class="section-line"><h2>本期去向</h2><span>已结算 {{ data.spent.toLocaleString() }} 积分</span></div>
          <div v-if="data.items.length" class="breakdown-table">
            <div class="table-head"><span>功能</span><span>调用</span><span>输入 / 输出</span><span>积分</span></div>
            <div v-for="item in data.items" :key="item.feature" class="table-row">
              <strong>{{ item.label }}</strong>
              <span>{{ item.count }} 次<small v-if="item.user_key_count"> · 自带 {{ item.user_key_count }}</small></span>
              <span class="mono">{{ item.prompt_tokens.toLocaleString() }} / {{ item.completion_tokens.toLocaleString() }}</span>
              <b>{{ item.credits.toLocaleString() }}</b>
            </div>
          </div>
          <div v-else class="empty-ledger">本期还没有已结算的模型调用。</div>

          <div v-if="data.interrupted?.count" class="interrupted-note">
            <strong>另有 {{ data.interrupted.count }} 笔写作中断</strong>
            <span v-if="data.interrupted.unknown < data.interrupted.count">
              已记录输入 {{ data.interrupted.prompt_tokens.toLocaleString() }}、输出 {{ data.interrupted.completion_tokens.toLocaleString() }} token<span v-if="data.interrupted.estimated">，含 {{ data.interrupted.estimated }} 笔估算</span>。
            </span>
            <span v-if="data.interrupted.unknown">{{ data.interrupted.unknown }} 笔用量未知。</span>
          </div>

          <section v-if="data.chapter_models?.length" class="usage-analysis model-usage" aria-labelledby="chapter-metrics">
            <div class="section-line">
              <h2 id="chapter-metrics">整章字数偏差</h2><span>本期 · 按模型</span>
            </div>
            <p>只统计有目标字数和新增字数的已完成请求。续写不重复计算已有正文。</p>
            <ul>
              <li v-for="item in data.chapter_models" :key="item.model">
                <div><strong>{{ item.model }}</strong><small>完成 {{ item.count.toLocaleString() }} 次</small></div>
                <div>
                  <span>新增 {{ item.generated_words.toLocaleString() }} 字</span>
                  <small>目标 {{ item.target_words.toLocaleString() }} 字</small>
                </div>
                <div>
                  <span>合计 {{ signedWords(item.word_delta) }} 字</span>
                  <small>平均每次相差 {{ averageDifference(item.absolute_word_error, item.count) }} 字</small>
                </div>
                <div>
                  <template v-if="item.reported_output_count">
                    <span :class="{ 'over-budget': item.over_output_count }">超预留 {{ item.over_output_count }} 次</span>
                    <small>已核对 {{ item.reported_output_count }} 笔回执</small>
                  </template>
                  <template v-else><span>超预留未知</span><small>无可核对回执</small></template>
                </div>
              </li>
            </ul>
            <p>超预留指服务商回执中的输出 token 超过本次预留量。字数偏差与 token 分开计算。</p>
          </section>

          <section v-if="data.platform_usage?.length" class="usage-analysis platform-usage" aria-labelledby="platform-metrics">
            <div class="section-line">
              <h2 id="platform-metrics">后台用量</h2><span>平台承担 · 不扣个人积分</span>
            </div>
            <p>本期名下作品共用 {{ platformTokens.toLocaleString() }} token，缓存已计入输入。请求次数包含重试。</p>
            <ul>
              <li v-for="item in data.platform_usage" :key="item.feature">
                <div>
                  <strong>{{ item.label }}</strong>
                  <small>{{ item.count.toLocaleString() }} 笔 · 请求 {{ item.requests.toLocaleString() }} 次</small>
                </div>
                <div>
                  <span>输入 {{ item.prompt_tokens.toLocaleString() }}</span>
                  <small v-if="item.cached_tokens">含缓存 {{ item.cached_tokens.toLocaleString() }}</small>
                </div>
                <div><span>输出 {{ item.completion_tokens.toLocaleString() }}</span></div>
                <div>
                  <span v-if="item.reported">回执 {{ item.reported.toLocaleString() }} 笔</span>
                  <small v-if="item.estimated">本地估算 {{ item.estimated.toLocaleString() }} 笔</small>
                </div>
              </li>
            </ul>
          </section>

          <div class="section-line recent-head"><h2>逐笔明细</h2><span>最近 20 笔</span></div>
          <div v-if="data.recent.length" class="recent-list">
            <div v-for="item in data.recent" :key="item.id" class="recent-row">
              <time>{{ fullTime(item.timestamp) }}</time>
              <div class="usage-event">
                <strong>{{ item.label }}<em v-if="item.interrupted">已中断</em></strong>
                <small>{{ item.model ?? '未记录模型' }}{{ item.billing_mode === 'user_key' ? ' · 自带模型' : '' }}</small>
              </div>
              <div class="event-amount">
                <span v-if="item.usage_source === 'unknown'">用量未知</span>
                <span v-else class="mono">入 {{ item.prompt_tokens.toLocaleString() }} · 出 {{ item.completion_tokens.toLocaleString() }}</span>
                <small>
                  <template v-if="item.usage_source === 'reported'">服务商回执</template>
                  <template v-else-if="item.usage_source === 'estimated'">本地估算</template>
                  <template v-else-if="item.usage_source === 'unknown'">未收到回执</template>
                  <template v-else>历史记录</template>
                  <template v-if="(item.attempts ?? 0) > 1"> · 尝试 {{ item.attempts }} 次</template>
                </small>
                <small v-if="item.over_output_limit && item.output_limit" class="over-budget">
                  输出超过预留的 {{ item.output_limit.toLocaleString() }} token
                </small>
              </div>
              <b>{{ item.billing_mode === 'user_key' ? '自付' : item.interrupted ? '未扣分' : item.credits ? `-${item.credits}` : '0' }}</b>
            </div>
          </div>
          <div v-else class="empty-ledger">生成正文后，可在这里核对每笔用量和积分。</div>
        </section>

        <aside class="ledger-side">
          <section>
            <div class="section-line"><h2>近 14 天</h2><span>每日积分</span></div>
            <div class="daily-chart" aria-label="近 14 天积分用量">
              <div v-for="item in data.daily" :key="item.date" class="day-column" :title="`${item.date} · ${item.credits} 积分`">
                <span class="day-value">{{ item.credits || '' }}</span>
                <i :style="{ height: Math.max(2, item.credits / maxDaily * 100) + '%' }" />
                <small>{{ shortDate(item.date) }}</small>
              </div>
            </div>
          </section>

          <section class="pricing-section">
            <div class="section-line"><h2>当前计价</h2><span>积分 / 千 token</span></div>
            <dl>
              <div><dt>基础档</dt><dd>输入 {{ data.rates.basic_input }} · 输出 {{ data.rates.basic_output }}</dd></div>
              <div><dt>高级档</dt><dd>输入 {{ data.rates.advanced_input }} · 输出 {{ data.rates.advanced_output }}</dd></div>
              <div><dt>缓存输入</dt><dd>按输入价 {{ data.rates.cached_percent }}% 折算</dd></div>
            </dl>
            <p>下次额度重置：{{ resetDate(data.resets_at) }}</p>
          </section>

          <section class="recharge-section">
            <div class="section-line"><h2>充值积分</h2><span>人民币 / 一次性</span></div>
            <div v-if="billingLoading" class="billing-note">正在读取商品…</div>
            <div v-if="!billingLoading && billingLoadError" class="billing-load-error" role="alert">
              <span>{{ billingLoadError }}</span>
              <button class="wk-btn wk-btn-xs" type="button" @click="loadBilling">重试</button>
            </div>
            <template v-if="!billingLoading && products.length">
              <div v-for="product in products" :key="product.id" class="product-row">
                <div><strong>{{ product.name }}</strong><small>{{ product.credits.toLocaleString() }} 积分</small></div>
                <div class="product-purchase">
                  <b>¥{{ (product.amount_minor / 100).toFixed(2) }}</b>
                  <button
                    v-for="provider in configuredProviders"
                    :key="provider"
                    class="wk-btn wk-btn-xs"
                    type="button"
                    :disabled="Boolean(billingBusy)"
                    @click="buy(product, provider)"
                  >{{ billingBusy === `${product.id}:${provider}` ? '创建中…' : providerLabel(provider) }}</button>
                </div>
              </div>
              <p class="billing-note">支付渠道：{{ billingStatus?.providers.wechat.configured ? '微信支付' : '' }}{{ billingStatus?.providers.wechat.configured && billingStatus?.providers.alipay.configured ? '、' : '' }}{{ billingStatus?.providers.alipay.configured ? '支付宝' : '' }}{{ !billingStatus?.providers.wechat.configured && !billingStatus?.providers.alipay.configured ? '待管理员配置' : '' }}</p>
            </template>
            <p v-else-if="!billingLoading" class="billing-note">充值商品尚未发布。管理员配置微信支付或支付宝后，这里会显示可购买的积分包。</p>
            <div v-if="billingStatus" class="billing-provider-list" aria-label="支付渠道状态">
              <span v-for="provider in (['wechat', 'alipay'] as const)" :key="provider" :data-ready="billingStatus.providers[provider].configured">
                {{ providerLabel(provider) }}：{{ providerStateLabel(billingStatus.providers[provider].state, billingStatus.providers[provider].configured) }}
              </span>
            </div>
            <p v-if="billingError" class="billing-error" role="alert">{{ billingError }}</p>
            <div v-if="recentOrders.length" class="order-history">
              <div class="section-line"><h2>最近订单</h2><span>{{ recentOrders.length }} 笔</span></div>
              <div v-for="order in recentOrders" :key="order.id" class="order-row">
                <div><strong>{{ order.product_name || '积分充值' }}</strong><small>{{ providerLabel(order.provider) }} · {{ orderStatus(order.status) }}</small></div>
                <span>¥{{ (order.amount_minor / 100).toFixed(2) }}</span>
                <div class="order-actions">
                  <button v-if="order.status === 'pending' || order.status === 'refund_pending'" class="wk-btn wk-btn-xs" type="button" :disabled="Boolean(billingBusy)" @click="updateOrder(order, 'sync')">同步</button>
                  <button v-if="order.status === 'pending'" class="wk-btn wk-btn-xs" type="button" :disabled="Boolean(billingBusy)" @click="updateOrder(order, 'close')">关闭</button>
                  <button v-if="order.status === 'paid'" class="wk-btn wk-btn-xs" type="button" :disabled="Boolean(billingBusy)" @click="updateOrder(order, 'refund')">退款</button>
                </div>
              </div>
            </div>
          </section>
        </aside>
      </main>
    </template>

    <Teleport to="body">
      <div v-if="activeOrder" class="payment-dialog-backdrop" @click.self="closeCheckout">
        <section class="payment-dialog" role="dialog" aria-modal="true" aria-labelledby="payment-title">
          <header>
            <div><span>{{ providerLabel(activeOrder.provider) }}</span><h2 id="payment-title">{{ activeOrder.product_name || '积分充值' }}</h2></div>
            <button type="button" aria-label="关闭支付窗口" title="关闭" @click="closeCheckout">×</button>
          </header>
          <div class="payment-dialog-body">
            <img v-if="checkoutQr && activeOrder.status === 'pending'" :src="checkoutQr" alt="支付二维码">
            <div v-else class="payment-state"><strong>{{ orderStatus(activeOrder.status) }}</strong><span>订单 {{ activeOrder.id }}</span></div>
            <strong class="payment-amount">¥{{ (activeOrder.amount_minor / 100).toFixed(2) }}</strong>
            <p>{{ activeOrder.status === 'pending' ? `请使用${providerLabel(activeOrder.provider)}扫码完成支付` : '订单状态已经更新' }}</p>
          </div>
          <footer>
            <button v-if="activeOrder.status === 'pending' || activeOrder.status === 'refund_pending'" class="wk-btn" type="button" :disabled="Boolean(billingBusy)" @click="updateOrder(activeOrder, 'sync')">{{ billingBusy ? '正在查询…' : '我已完成支付' }}</button>
            <button class="wk-btn" type="button" @click="closeCheckout">关闭</button>
          </footer>
        </section>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.usage-page { container-type: inline-size; height: 100%; overflow: auto; background: var(--panel); color: var(--ink); }
.usage-state { min-height: 100%; display: grid; place-content: center; justify-items: center; gap: 10px; color: var(--ink-3); }
.usage-state[data-error] strong { color: var(--alert-ink); }
.usage-state button { height: 34px; padding: 0 14px; border: 1px solid var(--line-strong); background: var(--paper); color: var(--ink); cursor: pointer; }
.usage-statement { min-height: 188px; padding: 34px clamp(24px, 5vw, 72px) 28px; display: flex; align-items: flex-end; justify-content: space-between; gap: 36px; border-bottom: var(--hair) solid var(--line); background: var(--paper); }
.statement-title > span { color: var(--ink-3); font: 700 10px/1 var(--font-mono); }
.statement-title h1 { margin: 10px 0 9px; font: 600 clamp(25px, 3vw, 35px)/1.2 var(--font-prose); letter-spacing: 0; }
.statement-title p { margin: 0; color: var(--ink-2); }
.balance-block { min-width: 220px; text-align: right; }
.balance-block span, .balance-block small { display: block; color: var(--ink-3); }
.balance-block strong { display: block; margin: 4px 0; font: 700 44px/1 var(--font-mono); }
.balance-block small { font-family: var(--font-mono); }
.quota-rule { height: 5px; background: var(--panel-sunken); }
.quota-rule span { display: block; height: 100%; background: var(--primary); transition: width .2s ease; }
.usage-ledger { display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(330px, .55fr); max-width: 1240px; margin: 0 auto; }
.ledger-main, .ledger-side { min-width: 0; padding: 32px clamp(24px, 4vw, 48px) 56px; }
.ledger-main { border-right: var(--hair) solid var(--line); }
.ledger-side { background: var(--panel-sunken); }
.ledger-side section + section { margin-top: 40px; }
.section-line { min-height: 34px; display: flex; align-items: baseline; justify-content: space-between; gap: 16px; border-bottom: 2px solid var(--ink); }
.section-line h2 { margin: 0; font-size: 15px; }
.section-line span { color: var(--ink-3); font-size: 11px; }
.table-head, .table-row { display: grid; grid-template-columns: minmax(150px, 1.2fr) 70px minmax(130px, 1fr) 64px; align-items: center; gap: 12px; }
.table-head { min-height: 34px; color: var(--ink-3); font-size: 10px; border-bottom: var(--hair) solid var(--line); }
.table-head span:last-child, .table-row b { text-align: right; }
.table-row { min-height: 55px; border-bottom: var(--hair) solid var(--line); }
.table-row strong { font-size: 13px; }
.table-row b { font-family: var(--font-mono); }
.mono { font-family: var(--font-mono); font-size: 11px; color: var(--ink-2); }
.empty-ledger { min-height: 90px; display: grid; place-items: center; border-bottom: var(--hair) solid var(--line); color: var(--ink-3); }
.recent-head { margin-top: 38px; }
.interrupted-note { padding: 12px; margin-top: 16px; background: var(--panel-sunken); color: var(--ink-2); font-size: 12px; line-height: 1.75; }
.interrupted-note strong { display: block; color: var(--ink); }
.usage-analysis { container-type: inline-size; margin-top: 32px; }
.usage-analysis p { margin: 10px 0 0; color: var(--ink-2); font-size: 12px; line-height: 1.7; }
.usage-analysis ul { margin: 4px 0 0; padding: 0; list-style: none; }
.usage-analysis li { display: grid; grid-template-columns: 1.2fr 1fr 1.15fr 1fr; gap: 10px; align-items: baseline; padding: 14px 0; border-bottom: var(--hair) solid var(--line); }
.usage-analysis li > div { min-width: 0; overflow-wrap: anywhere; font-size: 12px; line-height: 1.6; font-variant-numeric: tabular-nums; }
.usage-analysis li > div:last-child { text-align: right; }
.usage-analysis strong { font-size: 13px; }
.usage-analysis small { display: block; margin-top: 3px; color: var(--ink-2); font-size: 11px; }
.usage-analysis .over-budget { color: var(--alert-ink); }
@container (max-width: 540px) {
  .usage-analysis li { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .usage-analysis li > div:nth-child(even) { text-align: right; }
  .usage-analysis .section-line { flex-wrap: wrap; gap: 4px 12px; padding-bottom: 6px; }
}
.recent-row { min-height: 62px; padding: 10px 0; display: grid; grid-template-columns: 82px minmax(0, 1fr) minmax(130px, auto) minmax(46px, max-content); align-items: center; gap: 12px; border-bottom: var(--hair) solid var(--line); }
.recent-row time { color: var(--ink-3); font: 10px/1 var(--font-mono); }
.recent-row div { min-width: 0; }
.recent-row strong, .recent-row small { display: block; overflow-wrap: anywhere; }
.recent-row small { margin-top: 3px; color: var(--ink-2); line-height: 1.5; }
.recent-row em, .recent-row .over-budget { color: var(--alert); font-size: 11px; font-style: normal; font-weight: 500; }
.recent-row em { margin-left: 6px; }
.event-amount { text-align: right; }
.recent-row b { text-align: right; font-family: var(--font-mono); }
.daily-chart { height: 182px; padding-top: 24px; display: grid; grid-template-columns: repeat(14, 1fr); align-items: end; gap: 4px; border-bottom: var(--hair) solid var(--line-strong); }
.day-column { height: 100%; display: grid; grid-template-rows: 18px 1fr 22px; align-items: end; text-align: center; }
.day-column i { width: min(14px, 70%); min-height: 2px; justify-self: center; background: var(--primary); }
.day-column small, .day-value { color: var(--ink-3); font: 8px/1 var(--font-mono); }
.day-column small { writing-mode: vertical-rl; justify-self: center; padding-top: 4px; }
.pricing-section dl { margin: 0; }
.pricing-section dl div { min-height: 46px; display: flex; align-items: center; justify-content: space-between; gap: 16px; border-bottom: var(--hair) solid var(--line); }
.pricing-section dt { color: var(--ink-2); }
.pricing-section dd { margin: 0; font: 11px/1 var(--font-mono); }
.pricing-section p { margin: 14px 0 0; color: var(--ink-3); font-size: 11px; }
.recharge-section { padding-top: 2px; }
.recharge-section .section-line { margin-bottom: 2px; }
.product-row { min-height: 52px; display: flex; align-items: center; justify-content: space-between; gap: 16px; border-bottom: var(--hair) solid var(--line); }
.product-row strong, .product-row small { display: block; }
.product-row small { margin-top: 3px; color: var(--ink-3); font: 10px/1 var(--font-mono); }
.product-row b { font: 700 13px/1 var(--font-mono); }
.product-purchase { display: flex; align-items: center; justify-content: flex-end; gap: 6px; flex-wrap: wrap; }
.product-purchase b { margin-right: 4px; }
.billing-note { margin: 12px 0 0; color: var(--ink-3); font-size: 11px; line-height: 1.6; }
.billing-load-error { margin: 12px 0 0; display: flex; align-items: center; justify-content: space-between; gap: 12px; color: var(--alert-ink); font-size: 11px; line-height: 1.6; }
.billing-provider-list { display: flex; flex-wrap: wrap; gap: 6px 14px; margin-top: 10px; color: var(--ink-3); font-size: 11px; }
.billing-provider-list span[data-ready="true"] { color: var(--ink-2); }
.billing-error { margin: 12px 0 0; color: var(--alert-ink); font-size: 11px; line-height: 1.6; }
.order-history { margin-top: 28px; }
.order-row { min-height: 58px; display: grid; grid-template-columns: minmax(100px, 1fr) auto auto; align-items: center; gap: 10px; border-bottom: var(--hair) solid var(--line); }
.order-row strong, .order-row small { display: block; }
.order-row small { margin-top: 3px; color: var(--ink-3); font-size: 10px; }
.order-row > span { font: 700 11px/1 var(--font-mono); }
.order-actions { display: flex; gap: 4px; }
.payment-dialog-backdrop { position: fixed; inset: 0; z-index: 80; display: grid; place-items: center; padding: 20px; background: rgb(20 18 16 / .42); }
.payment-dialog { width: min(390px, 100%); border: var(--rule) solid var(--ink); border-radius: 4px; background: var(--paper); box-shadow: 0 16px 48px rgb(20 18 16 / .22); }
.payment-dialog header { min-height: 70px; display: flex; align-items: center; justify-content: space-between; gap: 20px; padding: 14px 18px; border-bottom: var(--hair) solid var(--line-strong); }
.payment-dialog header span { color: var(--ink-3); font: 700 9px/1 var(--font-mono); }
.payment-dialog header h2 { margin: 5px 0 0; font: 600 19px/1.2 var(--font-prose); }
.payment-dialog header > button { width: 30px; height: 30px; border: 0; background: transparent; color: var(--ink-2); font-size: 22px; cursor: pointer; }
.payment-dialog-body { display: grid; justify-items: center; gap: 12px; padding: 26px 22px 22px; }
.payment-dialog-body img { width: 240px; height: 240px; border: 8px solid white; }
.payment-amount { font: 700 25px/1 var(--font-mono); }
.payment-dialog-body p { margin: 0; color: var(--ink-3); font-size: 12px; text-align: center; }
.payment-state { min-height: 160px; display: grid; place-content: center; gap: 8px; text-align: center; }
.payment-state strong { font: 600 22px/1.2 var(--font-prose); }
.payment-state span { color: var(--ink-3); font: 9px/1 var(--font-mono); }
.payment-dialog footer { min-height: 58px; display: flex; align-items: center; justify-content: flex-end; gap: 8px; padding: 10px 18px; border-top: var(--hair) solid var(--line-strong); }
button:focus-visible { outline: 2px solid var(--primary); outline-offset: 2px; }
@container (max-width: 900px) {
  .usage-statement { align-items: flex-start; flex-direction: column; }
  .balance-block { text-align: left; }
  .usage-ledger { grid-template-columns: minmax(0, 1fr); }
  .ledger-main { border-right: 0; border-bottom: var(--hair) solid var(--line); }
}
@container (max-width: 560px) {
  .table-head { display: none; }
  .table-row { grid-template-columns: 1fr auto; padding: 9px 0; }
  .table-row span { font-size: 11px; }
  .table-row b { grid-column: 2; grid-row: 2; }
  .table-row span:not(.mono) { text-align: right; }
  .recent-row { grid-template-columns: minmax(0, 1fr) auto; gap: 6px 12px; }
  .recent-row time { grid-column: 1 / -1; }
  .recent-row b { grid-column: 2; grid-row: 2; }
  .event-amount { grid-column: 1 / -1; text-align: left; display: flex; flex-wrap: wrap; align-items: baseline; gap: 0 8px; }
  .order-row { grid-template-columns: 1fr auto; padding: 8px 0; }
  .order-actions { grid-column: 1 / -1; justify-content: flex-end; }
}
@media (prefers-reduced-motion: reduce) { .quota-rule span { transition: none; } }
</style>
