import { USE_MOCK, delay, request, requestResponse } from './http'

export type ModelTestStatus = 'untested' | 'ok' | 'failed'
export type ModelCapabilityStatus = 'supported' | 'unsupported' | 'unknown'

export interface ModelCapabilities {
  modelsEndpoint?: ModelCapabilityStatus
  chatCompletions?: ModelCapabilityStatus
  responses?: ModelCapabilityStatus
  usage?: ModelCapabilityStatus
  systemMessage?: ModelCapabilityStatus
  streaming?: ModelCapabilityStatus
  jsonMode?: ModelCapabilityStatus
  toolCalling?: ModelCapabilityStatus
}

export interface ModelDirectory {
  code: string
  models: string[]
}

type DirectoryRequest = Pick<UserModelConfigWrite, 'baseUrl' | 'revision' | 'apiKey'>

export interface UserModelConfig {
  configured: boolean
  configId?: string
  platformAvailable?: boolean
  providerName: string
  baseUrl: string
  model: string
  contextWindowTokens: number
  maxOutputTokens: number
  contextSafetyMarginTokens: number
  keyHint: string | null
  enabled: boolean
  revision: number
  lastTestStatus: ModelTestStatus
  lastTestedAt: string | null
  lastErrorCode: string | null
  capabilities?: ModelCapabilities
}

export interface UserModelConfigWrite {
  providerName: string
  baseUrl: string
  model: string
  contextWindowTokens: number
  maxOutputTokens: number
  contextSafetyMarginTokens: number
  apiKey?: string
  enabled: boolean
  revision: number
}

const emptyConfig = (): UserModelConfig => ({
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
  lastErrorCode: null,
  capabilities: {}
})

const realApi = {
  get: () => request<UserModelConfig>('/account/model-config'),
  listModels: (value: DirectoryRequest) => request<ModelDirectory>('/account/model-config/models', {
    method: 'POST', body: JSON.stringify(value)
  }),
  save: (value: UserModelConfigWrite) => request<UserModelConfig>('/account/model-config', {
    method: 'PUT', body: JSON.stringify(value)
  }),
  test: (revision: number) => request<UserModelConfig>('/account/model-config/test', {
    method: 'POST', body: JSON.stringify({ revision })
  }),
  async remove(revision: number) {
    await requestResponse(`/account/model-config?revision=${revision}`, { method: 'DELETE' })
  }
}

let mockConfig = emptyConfig()
const mockApi = {
  async get() { return { ...mockConfig } },
  async listModels(_value: DirectoryRequest): Promise<ModelDirectory> {
    return { code: 'preview_only', models: [] }
  },
  async save(value: UserModelConfigWrite) {
    await delay(100)
    mockConfig = {
      configured: true,
      providerName: value.providerName,
      baseUrl: value.baseUrl.replace(/\/$/, ''),
      model: value.model,
      contextWindowTokens: value.contextWindowTokens,
      maxOutputTokens: value.maxOutputTokens,
      contextSafetyMarginTokens: value.contextSafetyMarginTokens,
      keyHint: value.apiKey ? '****' + value.apiKey.slice(value.apiKey.length >= 16 ? -4 : -2) : mockConfig.keyHint,
      enabled: value.enabled,
      revision: mockConfig.revision + 1,
      lastTestStatus: 'untested',
      lastTestedAt: null,
      lastErrorCode: null,
      capabilities: {}
    }
    return { ...mockConfig }
  },
  async test() {
    await delay(100)
    mockConfig = { ...mockConfig, lastTestStatus: 'ok', lastTestedAt: new Date().toISOString(), lastErrorCode: null }
    return { ...mockConfig }
  },
  async remove() { await delay(80); mockConfig = emptyConfig() }
}

export const modelConfigApi = USE_MOCK ? mockApi : realApi
