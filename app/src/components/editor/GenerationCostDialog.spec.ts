import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { generationCostApi, type GenerationEstimate } from '@/api/generation'
import { ApiError } from '@/api/http'
import GenerationCostDialog from './GenerationCostDialog.vue'

const input = {
  chapterId: 'c1', action: '润色' as const, selectedText: '旧信', nearbyText: '一封旧信。',
  targetWords: 800, model: 'basic' as const, useStyleProfile: false, dialogueDensity: 'mid' as const
}
const estimate: GenerationEstimate = {
  chapterId: 'c1', targetWords: 800, modelId: 'novel', promptTokens: 2200, reservedOutput: 1440,
  provider: { source: 'platform', configId: null },
  billing: { mode: 'platform', rateId: 'f'.repeat(64), estimatedReservedCredits: 28 }
}
const mountDialog = () => mount(GenerationCostDialog, {
  attachTo: document.body, props: { chapterId: 'c1', online: true }
})

afterEach(() => {
  vi.restoreAllMocks()
  document.body.innerHTML = ''
})

it('returns only the explicitly confirmed model and hold, without retaining the selection in the dialog', async () => {
  vi.spyOn(generationCostApi, 'estimate').mockResolvedValue(estimate)
  const wrapper = mountDialog()
  const call = wrapper.vm.confirm(input)
  await flushPromises()
  expect(wrapper.text()).toContain('28 积分')
  expect(wrapper.text()).not.toContain('旧信')
  await wrapper.get('[data-primary]').trigger('click')
  expect(await call).toEqual({ expectedProvider: estimate.provider, expectedBilling: estimate.billing })
  wrapper.unmount()
})

it('requires an explicit personal-model choice and cancels an in-flight request when switching chapters', async () => {
  const estimateRequest = vi.spyOn(generationCostApi, 'estimate').mockResolvedValue({
    ...estimate, provider: { source: 'user', configId: 'c', revision: 2 },
    billing: { mode: 'user_key', estimatedReservedCredits: 0 }
  })
  const wrapper = mountDialog()
  const call = wrapper.vm.confirm(input, 'resume')
  await flushPromises()
  expect(wrapper.text()).toContain('费用由服务商结算')
  expect(estimateRequest.mock.calls[0][1]).toBe('resume')
  await wrapper.get('button').trigger('click')
  expect(await call).toBeNull()
  estimateRequest.mockImplementationOnce(() => new Promise(() => {}))
  const another = wrapper.vm.confirm(input)
  await wrapper.setProps({ chapterId: 'c2' })
  expect(await another).toBeNull()
  expect(estimateRequest.mock.calls[1][2]?.aborted).toBe(true)
  wrapper.unmount()
})

it('a mismatched response or stale model cannot be confirmed', async () => {
  vi.spyOn(generationCostApi, 'estimate').mockResolvedValueOnce({ ...estimate, chapterId: 'c2' })
    .mockRejectedValueOnce(new ApiError(409, 'internal-only'))
  const wrapper = mountDialog()
  for (let index = 0; index < 2; index++) {
    const call = wrapper.vm.confirm(input)
    await flushPromises()
    expect(wrapper.find('[data-primary]').exists()).toBe(false)
    expect(wrapper.get('[role=alert]').text()).not.toContain('internal-only')
    await wrapper.get('button').trigger('click')
    expect(await call).toBeNull()
  }
  wrapper.unmount()
})

it('limits a batch to safe integer credits and displays the sum for exactly the approved segments', async () => {
  const segment = { id: 's1', revision: 2, count: 3 }
  vi.spyOn(generationCostApi, 'estimate').mockResolvedValue({
    ...estimate, segmentId: segment.id, revision: 2, targetWords: 650
  })
  const wrapper = mountDialog()
  const call = wrapper.vm.confirm(input, undefined, segment)
  await flushPromises()
  expect(wrapper.text()).toContain('首段 650 字')
  for (const amount of ['', '27', '30.5', String(Number.MAX_SAFE_INTEGER)]) {
    await wrapper.get('input').setValue(amount)
    expect(wrapper.get('[data-primary]').attributes('disabled')).toBeDefined()
  }
  await wrapper.get('input').setValue('40')
  expect(wrapper.text()).toContain('本轮最多 120 积分')
  await wrapper.get('[data-primary]').trigger('click')
  expect(await call).toEqual({ expectedProvider: estimate.provider,
    expectedBilling: { ...estimate.billing, estimatedReservedCredits: 40 } })
  wrapper.unmount()
})

it('blocks a different checkpoint, invalid rates, and a change to a personal model', async () => {
  const segment = { id: 's1', revision: 2, count: 1 }
  const data = { ...estimate, segmentId: 's1', revision: 2 }
  vi.spyOn(generationCostApi, 'estimate').mockResolvedValueOnce({ ...data, revision: 3 })
    .mockResolvedValueOnce({ ...data, billing: { mode: 'platform', rateId: 'a', estimatedReservedCredits: 8 } })
    .mockResolvedValueOnce({ ...data, provider: { source: 'user', configId: 'private', revision: 1 },
      billing: { mode: 'user_key', estimatedReservedCredits: 0 } })
  const wrapper = mountDialog()
  for (let i = 0; i < 3; i++) {
    const call = wrapper.vm.confirm({ ...input, expectedProvider: estimate.provider }, undefined, segment)
    await flushPromises()
    expect(wrapper.find('[data-primary]').exists()).toBe(false)
    await wrapper.get('button').trigger('click')
    expect(await call).toBeNull()
  }
  wrapper.unmount()
})
