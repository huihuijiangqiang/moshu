import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { BillingOrder } from '@/api/billing'
import type { UsageSummary } from '@/api/usage'

const { billing, usage, qr } = vi.hoisted(() => ({
  billing: {
    products: vi.fn(), status: vi.fn(), orders: vi.fn(), createOrder: vi.fn(),
    syncOrder: vi.fn(), closeOrder: vi.fn(), refundOrder: vi.fn()
  },
  usage: { summary: vi.fn() },
  qr: { toDataURL: vi.fn() }
}))

vi.mock('@/api/billing', () => ({ billingApi: billing }))
vi.mock('@/api/usage', () => ({ usageApi: usage }))
vi.mock('qrcode', () => ({ default: qr }))
vi.mock('@/stores/shell', () => ({ useShellStore: () => ({ setCrumb: vi.fn() }) }))

import UsageView from './UsageView.vue'

const summary: UsageSummary = {
  plan: 'author', plan_label: '作者版', remaining: 5000, quota: 5000,
  purchased_remaining: 0, available: 5000, spent: 0,
  period_start: '2026-09-01T00:00:00Z', resets_at: null,
  rates: { basic_input: 1, basic_output: 2, advanced_input: 4, advanced_output: 8, cached_percent: 20 },
  items: [], daily: [], recent: []
}

const pendingOrder: BillingOrder = {
  id: 'ord-1', product_code: 'starter', product_name: '入门积分包', provider: 'wechat',
  status: 'pending', amount_minor: 990, currency: 'CNY', credits: 1000,
  provider_order_id: null, provider_refund_id: null, refunded_amount_minor: 0,
  paid_at: null, refunded_at: null, provider_synced_at: null, expires_at: null,
  created_at: '2026-09-08T00:00:00Z', failure_code: null
}

describe('usage payment workflow', () => {
  beforeEach(() => {
    vi.useRealTimers()
    vi.clearAllMocks()
    setActivePinia(createPinia())
    usage.summary.mockResolvedValue(summary)
    billing.products.mockResolvedValue([{
      id: 'prd-1', code: 'starter', name: '入门积分包', description: null, plan: null,
      currency: 'CNY', amount_minor: 990, credits: 1000, billing_interval: 'one_time',
      is_active: true, sort_order: 1
    }])
    billing.status.mockResolvedValue({
      currency: 'CNY',
      providers: {
        wechat: { configured: true, state: 'ready' },
        alipay: { configured: false, state: 'credentials_required' }
      }
    })
    billing.orders.mockResolvedValue([])
    billing.createOrder.mockResolvedValue({
      ...pendingOrder,
      payment: { provider: 'wechat', checkout_url: 'weixin://wxpay/example', state: 'checkout_ready' }
    })
    billing.syncOrder.mockResolvedValue({ ...pendingOrder, status: 'paid', provider_order_id: 'wx-1' })
    qr.toDataURL.mockResolvedValue('data:image/png;base64,qr')
  })

  it('keeps interrupted requests separate and never presents missing receipts as zero usage', async () => {
    const base = {
      feature: 'generate_chapter', label: '一键成章', model: 'test', credits: 0,
      prompt_tokens: 0, cached_tokens: 0, completion_tokens: 0,
      billing_mode: 'platform' as const, timestamp: summary.period_start
    }
    usage.summary.mockResolvedValueOnce({
      ...summary, interrupted: { count: 2, unknown: 1, estimated: 1, prompt_tokens: 160, completion_tokens: 62 },
      recent: [
        { ...base, id: 1, interrupted: true, usage_source: 'unknown', attempts: 2 },
        { ...base, id: 2, interrupted: true, usage_source: 'estimated', prompt_tokens: 160, completion_tokens: 62, billing_mode: 'user_key' },
        { ...base, id: 3, usage_source: 'reported', output_limit: 80, completion_tokens: 90, over_output_limit: true }
      ]
    } satisfies UsageSummary)
    const wrapper = mount(UsageView, { global: { plugins: [createPinia()] } })
    await flushPromises()
    expect(wrapper.get('.interrupted-note').text()).toContain('1 笔用量未知')
    const [missing, estimated, reported] = wrapper.findAll('.recent-row')
    expect(missing.text()).toContain('用量未知')
    expect(missing.text()).toContain('尝试 2 次')
    expect(missing.text()).toContain('未扣分')
    expect(missing.text()).not.toContain('入 0')
    expect(estimated.text()).toContain('本地估算')
    expect(estimated.text()).toContain('自付')
    expect(reported.text()).toContain('服务商回执')
    expect(reported.text()).toContain('输出超过预留的 80 token')
    wrapper.unmount()
  })

  it('distinguishes net and per-request deviations and never guesses an output overrun', async () => {
    usage.summary.mockResolvedValueOnce({
      ...summary,
      chapter_models: [
        {
          model: 'model-a', count: 2, target_words: 2000, generated_words: 2100, word_delta: 100,
          absolute_word_error: 500, reported_output_count: 1, over_output_count: 1
        },
        {
          model: 'model-b', count: 1, target_words: 900, generated_words: 850, word_delta: -50,
          absolute_word_error: 50, reported_output_count: 0, over_output_count: 0
        }
      ]
    } satisfies UsageSummary)
    const wrapper = mount(UsageView, { global: { plugins: [createPinia()] } })
    await flushPromises()
    const [a, b] = wrapper.findAll('.model-usage li')
    expect(a.text()).toContain('新增 2,100 字')
    expect(a.text()).toContain('目标 2,000 字')
    expect(a.text()).toContain('合计 +100 字')
    expect(a.text()).toContain('平均每次相差 250 字')
    expect(a.text()).toContain('超预留 1 次')
    expect(a.text()).toContain('已核对 1 笔回执')
    expect(b.text()).toContain('合计 -50 字')
    expect(b.text()).toContain('无可核对回执')
    expect(b.text()).not.toContain('超预留 0 次')
    wrapper.unmount()
  })

  it('shows background receipts and estimates outside personal charges without counting cache twice', async () => {
    usage.summary.mockResolvedValueOnce({
      ...summary, spent: 3,
      platform_usage: [
        {
          feature: 'consistency_extract', label: '事实抽取', count: 3, requests: 4, reported: 1, estimated: 2,
          prompt_tokens: 1000, cached_tokens: 200, completion_tokens: 500
        },
        {
          feature: 'consistency_summary', label: '章节摘要', count: 1, requests: 1, reported: 0, estimated: 1,
          prompt_tokens: 300, cached_tokens: 0, completion_tokens: 200
        }
      ]
    } satisfies UsageSummary)
    const wrapper = mount(UsageView, { global: { plugins: [createPinia()] } })
    await flushPromises()
    const panel = wrapper.get('.platform-usage')
    expect(panel.text()).toContain('不扣个人积分')
    expect(panel.text()).toContain('2,000 token')
    expect(panel.text()).not.toContain('¥')
    expect(panel.text()).not.toContain('人民币')
    const [extract, digest] = panel.findAll('li')
    expect(extract.text()).toContain('事实抽取')
    expect(extract.text()).toContain('3 笔 · 请求 4 次')
    expect(extract.text()).toContain('回执 1 笔')
    expect(extract.text()).toContain('本地估算 2 笔')
    expect(extract.text()).toContain('含缓存 200')
    expect(digest.text()).toContain('章节摘要')
    expect(digest.text()).not.toContain('回执')
    expect(wrapper.text()).toContain('已结算 3 积分')
    expect(wrapper.findAll('.recent-row')).toHaveLength(0)
    wrapper.unmount()
  })

  it('does not manufacture statistics for an older ledger', async () => {
    const wrapper = mount(UsageView, { global: { plugins: [createPinia()] } })
    await flushPromises()
    expect(wrapper.find('.usage-analysis').exists()).toBe(false)
    wrapper.unmount()
  })

  it('creates a configured-channel order, renders its QR and synchronizes payment', async () => {
    const wrapper = mount(UsageView, { attachTo: document.body, global: { plugins: [createPinia()] } })
    await flushPromises()

    const wechat = wrapper.findAll('button').find((button) => button.text() === '微信支付')
    expect(wechat).toBeTruthy()
    await wechat!.trigger('click')
    await flushPromises()

    expect(billing.createOrder).toHaveBeenCalledWith(expect.objectContaining({
      product_code: 'starter', provider: 'wechat', idempotency_key: expect.any(String)
    }))
    expect(qr.toDataURL).toHaveBeenCalledWith('weixin://wxpay/example', expect.any(Object))
    expect(document.body.querySelector<HTMLImageElement>('.payment-dialog img')?.src).toContain('data:image/png')

    const sync = Array.from(document.body.querySelectorAll<HTMLButtonElement>('.payment-dialog button'))
      .find((button) => button.textContent === '我已完成支付')
    sync?.click()
    await flushPromises()
    expect(billing.syncOrder).toHaveBeenCalledWith('ord-1')
    expect(document.body.textContent).toContain('已到账')
    wrapper.unmount()
  })

  it('shows a retry action and keeps channel status visible when billing data partially fails', async () => {
    billing.products.mockRejectedValueOnce(new Error('商品服务不可用'))
    const wrapper = mount(UsageView, { attachTo: document.body, global: { plugins: [createPinia()] } })
    await flushPromises()

    expect(wrapper.find('.billing-load-error').text()).toContain('部分支付信息暂时无法读取')
    expect(wrapper.find('.billing-provider-list').text()).toContain('微信支付：已就绪')
    expect(wrapper.find('.billing-provider-list').text()).toContain('支付宝：待配置商户凭证')

    billing.products.mockResolvedValueOnce([{
      id: 'prd-1', code: 'starter', name: '入门积分包', description: null, plan: null,
      currency: 'CNY', amount_minor: 990, credits: 1000, billing_interval: 'one_time',
      is_active: true, sort_order: 1
    }])
    await wrapper.find('.billing-load-error button').trigger('click')
    await flushPromises()
    expect(wrapper.find('.billing-load-error').exists()).toBe(false)
    wrapper.unmount()
  })

  it('polls a pending checkout and stops after payment arrives', async () => {
    vi.useFakeTimers()
    const wrapper = mount(UsageView, { attachTo: document.body, global: { plugins: [createPinia()] } })
    await flushPromises()

    const wechat = wrapper.findAll('button').find((button) => button.text() === '微信支付')
    await wechat!.trigger('click')
    await flushPromises()
    expect(billing.syncOrder).not.toHaveBeenCalled()

    await vi.advanceTimersByTimeAsync(4000)
    await flushPromises()
    expect(billing.syncOrder).toHaveBeenCalledTimes(1)
    expect(document.body.textContent).toContain('已到账')

    await vi.advanceTimersByTimeAsync(8000)
    expect(billing.syncOrder).toHaveBeenCalledTimes(1)
    wrapper.unmount()
    vi.useRealTimers()
  })
})
