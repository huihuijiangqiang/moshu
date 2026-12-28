import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { modelConfigApi, type UserModelConfig } from '@/api/model-config'
import ModelSettingsView from './ModelSettingsView.vue'

vi.mock('@/api/model-config', () => ({
  modelConfigApi: {
    get: vi.fn(),
    save: vi.fn(),
    test: vi.fn(),
    listModels: vi.fn(),
    remove: vi.fn()
  }
}))

const empty: UserModelConfig = {
  configured: false,
  providerName: '',
  baseUrl: '',
  model: '',
  contextWindowTokens: 32768,
  maxOutputTokens: 4096,
  contextSafetyMarginTokens: 2048,
  keyHint: null,
  enabled: false,
  revision: 0,
  lastTestStatus: 'untested',
  lastTestedAt: null,
  lastErrorCode: null
}

const saved: UserModelConfig = {
  configured: true,
  providerName: '作者中转站',
  baseUrl: 'https://gateway.example.com/v1',
  model: 'novel-model',
  contextWindowTokens: 256000,
  maxOutputTokens: 32000,
  contextSafetyMarginTokens: 16000,
  keyHint: '****cret',
  enabled: true,
  revision: 1,
  lastTestStatus: 'untested',
  lastTestedAt: null,
  lastErrorCode: null
}

describe('user model settings', () => {
  beforeEach(() => {
    vi.mocked(modelConfigApi.get).mockReset().mockResolvedValue(empty)
    vi.mocked(modelConfigApi.save).mockReset().mockResolvedValue(saved)
    vi.mocked(modelConfigApi.test).mockReset().mockResolvedValue({
      ...saved, lastTestStatus: 'ok', lastTestedAt: '2026-09-07T00:00:00Z'
    })
    vi.mocked(modelConfigApi.listModels).mockReset().mockResolvedValue({ code: 'ok', models: ['novel-a', 'novel-b'] })
    vi.mocked(modelConfigApi.remove).mockReset().mockResolvedValue(undefined)
  })

  it('keeps the active route visible until save and never reuses a key for a changed address', async () => {
    vi.mocked(modelConfigApi.get).mockResolvedValue(saved)
    const wrapper = mount(ModelSettingsView, { global: { plugins: [createPinia()] } })
    await flushPromises()
    const inputs = wrapper.findAll('.model-form input')
    expect((wrapper.get('form').element as HTMLFormElement).checkValidity()).toBe(true)
    await wrapper.get('#text-model').setValue('new-model')
    expect(wrapper.get('.route-strip').text()).toContain('novel-model')
    expect(wrapper.get('.route-strip').text()).not.toContain('new-model')
    const testButton = wrapper.findAll('button').find(button => button.text() === '测试连接')!
    expect(testButton.attributes('disabled')).toBeDefined()
    await inputs[1]!.setValue('https://second.example.com/v1')
    expect(wrapper.text()).toContain('原密钥不会发给新地址')
    expect(wrapper.get('input[type=password]').attributes('required')).toBeDefined()
    await wrapper.get('form').trigger('submit')
    expect(modelConfigApi.save).not.toHaveBeenCalled()
    expect(modelConfigApi.test).not.toHaveBeenCalled()
    await wrapper.get('input[type=password]').setValue('private-test-key')
    await wrapper.get('form').trigger('submit')
    expect(modelConfigApi.save).toHaveBeenCalledWith(expect.objectContaining({
      apiKey: 'private-test-key', baseUrl: 'https://second.example.com/v1', model: 'new-model'
    }))
  })

  it('saves, masks, tests, and removes an author-owned model route', async () => {
    const wrapper = mount(ModelSettingsView, { global: { plugins: [createPinia()] } })
    await flushPromises()

    const inputs = wrapper.findAll('.model-form input')
    await inputs[0]!.setValue('作者中转站')
    await inputs[1]!.setValue('https://gateway.example.com/v1')
    await wrapper.get('#text-model').setValue('novel-model')
    await wrapper.get('input[type=password]').setValue('sk-personal-secret')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(modelConfigApi.save).toHaveBeenCalledWith({
      providerName: '作者中转站',
      baseUrl: 'https://gateway.example.com/v1',
      model: 'novel-model',
      contextWindowTokens: 32768,
      maxOutputTokens: 4096,
      contextSafetyMarginTokens: 2048,
      apiKey: 'sk-personal-secret',
      enabled: true,
      revision: 0
    })
    expect((wrapper.get('input[type=password]').element as HTMLInputElement).value).toBe('')
    expect(wrapper.text()).toContain('****cret')
    expect(wrapper.text()).not.toContain('sk-personal-secret')

    const testButton = wrapper.findAll('button').find(button => button.text() === '测试连接')
    if (!testButton) throw new Error('test connection button not found')
    await testButton.trigger('click')
    await flushPromises()
    expect(modelConfigApi.test).toHaveBeenCalledWith(1)
    expect(wrapper.text()).toContain('连接正常')

    const deleteButton = wrapper.findAll('.danger-zone button')[0]!
    await deleteButton.trigger('click')
    expect(deleteButton.text()).toContain('确认删除')
    vi.mocked(modelConfigApi.get).mockResolvedValueOnce(empty)
    await deleteButton.trigger('click')
    await flushPromises()
    expect(modelConfigApi.remove).toHaveBeenCalledWith(1)
    expect(wrapper.text()).toContain('生成已切回平台模型')
    wrapper.unmount()
  })

  it('loads the saved directory explicitly without copying the stored key and lets the author choose', async () => {
    vi.mocked(modelConfigApi.get).mockResolvedValue(saved)
    const wrapper = mount(ModelSettingsView, { global: { plugins: [createPinia()] } })
    await flushPromises()
    expect(modelConfigApi.listModels).not.toHaveBeenCalled()
    await wrapper.get('[data-catalog]').trigger('click')
    await flushPromises()
    expect(modelConfigApi.listModels).toHaveBeenCalledWith({ baseUrl: saved.baseUrl, revision: 1 })
    expect((wrapper.get('#text-model').element as HTMLInputElement).value).toBe('novel-model')
    await wrapper.get('select[name=catalog]').setValue('novel-b')
    expect((wrapper.get('#text-model').element as HTMLInputElement).value).toBe('novel-b')
    await wrapper.get('input[type=password]').setValue('example-only')
    await wrapper.get('select[name=protocol]').setValue('responses')
    expect(wrapper.find('select[name=catalog]').exists()).toBe(false)
    expect((wrapper.get('input[type=password]').element as HTMLInputElement).value).toBe('')
    expect(wrapper.get('[data-catalog]').attributes('disabled')).toBeDefined()
    await wrapper.get('input[type=password]').setValue('for-new-address')
    await wrapper.get('[data-catalog]').trigger('click')
    await flushPromises()
    expect(modelConfigApi.listModels).toHaveBeenLastCalledWith({
      baseUrl: saved.baseUrl + '/responses', revision: 1, apiKey: 'for-new-address'
    })
    expect(modelConfigApi.save).not.toHaveBeenCalled()
  })

  it('keeps manual input when listing fails and only shows known error messages', async () => {
    vi.mocked(modelConfigApi.get).mockResolvedValue({
      ...saved, baseUrl: saved.baseUrl + '/responses', lastTestStatus: 'failed', lastErrorCode: 'not_streaming'
    })
    vi.mocked(modelConfigApi.listModels).mockResolvedValue({ code: 'untrusted-message', models: [] })
    const wrapper = mount(ModelSettingsView, { global: { plugins: [createPinia()] } })
    await flushPromises()
    expect((wrapper.get('select[name=protocol]').element as HTMLSelectElement).value).toBe('responses')
    expect(wrapper.text()).toContain('服务未返回流式响应')
    await wrapper.get('[data-catalog]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('手动填写模型名')
    expect(wrapper.text()).not.toContain('untrusted-message')
    await wrapper.get('#text-model').setValue('manual-id')
    await wrapper.get('form').trigger('submit')
    expect(modelConfigApi.save).toHaveBeenCalledWith(expect.objectContaining({ model: 'manual-id' }))
  })

  it('flags an overcommitted context window before submitting', async () => {
    vi.mocked(modelConfigApi.get).mockResolvedValue(saved)
    const wrapper = mount(ModelSettingsView, { global: { plugins: [createPinia()] } })
    await flushPromises()
    await wrapper.findAll('input[type=number]')[0]!.setValue(48000)
    await wrapper.get('form').trigger('submit')
    expect(wrapper.text()).toContain('至少保留 1,024')
    expect(modelConfigApi.save).not.toHaveBeenCalled()
  })
})
