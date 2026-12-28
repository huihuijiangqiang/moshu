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
  billing: { mode: 'platform', rateId: 'test-rate', estimatedReservedCredits: 28 }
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
