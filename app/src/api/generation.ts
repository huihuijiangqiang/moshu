import { fetchWithSession, request, requestResponse, USE_MOCK } from './http'
import { mockApi } from './mock'
import { assertCurrentLogin, getLoginId } from './session'
import { modelConfigApi, type UserModelConfig } from './model-config'
import type { HandoffStatus, ManuscriptReview, ManuscriptSource, ModelBinding, OutlineDecision, OutlineDecisions } from '@/types'
import type { ContextMode, GenerateOptions, GenerationCoverageReport, GenerationDraftDecision, GenerationDraftDetail, GenerationDraftSummary, GenerationMeta, InlineGenerateOptions } from '@/types'

export interface GenerationContextStats {
  mode?: ContextMode
  budgetTokens?: number
  usedTokens?: number
  modelWindowTokens?: number
  reservedOutputTokens?: number
  safetyMarginTokens?: number
  usableContextTokens?: number
  budget_tokens?: number
  used_tokens?: number
  model_window_tokens?: number
  reserved_output_tokens?: number
}

export interface GenerationContextSection {
  key?: string
  label?: string
  source?: string
  includedTokens?: number
  availableTokens?: number
  trimReason?: string | null
  included_tokens?: number
  available_tokens?: number
  trim_reason?: string | null
}

export interface GenerationPreview {
  chapterId: string
  projectId: string
  chapterTitle: string
  task: string
  targetWords: number
  model: { id: string; tier: string }
  provider: ModelBinding
  billing?: { mode: 'platform' | 'user_key'; estimatedReservedCredits: number; rateId?: string }
  tokenBudget: {
    total: number
    prompt: number
    context: number
    trimmedLayers: string[]
    mode?: ContextMode
    modelWindow?: number
    reservedOutput?: number
    safetyMargin?: number
    usableContext?: number
  }
  contextStats?: GenerationContextStats
  context_stats?: GenerationContextStats
  preflight: {
    status: 'ready' | 'attention' | 'blocked'
    blocking: boolean
    promptTokens: number
    budget: number
    warningCount: number
    checks: Array<{ id: string; status: string; message: string }>
  }
  skills: Array<{ id: string; version: string; category: string; priority: number }>
  scene: string
  coverage: GenerationCoverageReport
  handoffTokens?: number
  handoffItems?: Array<ManuscriptSource & Partial<HandoffStatus> & { id: string; name: string }>
  sections?: GenerationContextSection[]
  layers: Array<{
    key: string
    label?: string
    source?: string
    tokens: number
    budget?: number
    availableTokens?: number
    budgetTokens?: number
    trimReason?: string | null
    items: Array<Record<string, unknown>>
    content: string
  }>
  messages: Array<{ role: 'system' | 'user'; content: string }>
}

export interface StreamHandlers {
  onChunk: (text: string) => void
  onNode?: (nodeIndex: number) => void
  onMeta?: (meta: GenerationMeta) => void
  onDone?: (result?: Record<string, unknown>) => void
  onError?: (e: unknown) => void
}

export type LongGenerationSegmentStatus = 'pending' | 'running' | 'ready' | 'failed' | 'accepted' | 'skipped'

export interface LongGenerationSegment {
  id: string
  projectId?: string
  chapterId?: string
  index: number
  targetWords: number
  status: LongGenerationSegmentStatus
  revision: number
  generatedWords: number
  leaseOwner?: string | null
  leaseExpiresAt?: string | null
  heartbeatAt?: string | null
  errorCode?: string | null
  contentHash?: string
  validation?: {
    checks: Array<{ id: string; ok: boolean; actual?: number; target?: number; missing?: string[] }>
    effectivePolicy?: { maxRatio?: number }
  } | null
  manifest?: Record<string, unknown>
}

export interface LongGenerationPlan {
  chapterId: string
  projectId?: string
  targetWords?: number
  segmentWords?: number
  totalSegments: number
  acceptedSegments?: number
  nextSegment?: number | null
  segments: LongGenerationSegment[]
}

export interface LongGenerationOptions {
  model?: GenerateOptions['model']
  providerModel?: string
  expectedProvider?: ModelBinding
  expectedRateId?: string
  expectedBilling?: GenerateOptions['expectedBilling']
  expectedRevision?: number
  useStyleProfile?: boolean
  dialogueDensity?: GenerateOptions['dialogueDensity']
  contextMode?: ContextMode
  instruction?: string
}

export function longGenerationPayload(options: LongGenerationOptions = {}) {
  return {
    model: options.model ?? 'basic',
    modelId: options.providerModel,
    expectedProvider: options.expectedProvider,
    expectedRateId: options.expectedRateId,
    ...(options.expectedBilling && { expectedBilling: options.expectedBilling }),
    ...(options.expectedRevision != null && { expectedRevision: options.expectedRevision }),
    useStyleProfile: options.useStyleProfile ?? true,
    dialogueDensity: options.dialogueDensity ?? 'mid',
    contextMode: options.contextMode ?? 'smart',
    instruction: options.instruction ?? ''
  }
}

export class GenerationError extends Error {
  constructor(public code: string, message: string, public status?: number) {
    super(message)
    this.name = 'GenerationError'
  }
}

export function streamChapter(opts: GenerateOptions, h: StreamHandlers): () => void {
  return startStream('/generate/chapter', opts, h)
}

export function streamInline(opts: InlineGenerateOptions, h: StreamHandlers): () => void {
  return startStream('/generate/inline', opts, h)
}

export async function previewGeneration(opts: GenerateOptions | InlineGenerateOptions, signal?: AbortSignal): Promise<GenerationPreview> {
  if (USE_MOCK) {
    const mockBudget = opts.contextMode === 'fast'
      ? 64000
      : opts.contextMode === 'deep'
        ? 208000
        : 128000
    return {
      chapterId: opts.chapterId,
      projectId: 'mock-project',
      chapterTitle: '当前章节',
      task: 'chapter',
      targetWords: opts.targetWords,
      model: { id: 'mock', tier: opts.model },
      provider: { source: 'platform', configId: null },
      tokenBudget: {
        total: mockBudget,
        prompt: 0,
        context: 0,
        trimmedLayers: [],
        mode: opts.contextMode ?? 'smart',
        modelWindow: 256000,
        reservedOutput: 32000,
        safetyMargin: 16000,
        usableContext: 208000
      },
      preflight: { status: 'ready', blocking: false, promptTokens: 0, budget: mockBudget, warningCount: 0, checks: [] },
      skills: [],
      scene: 'general',
      coverage: {
        stage: 'prompt',
        blocking: false,
        status: 'ready',
        summary: { total: 0, confirmed: 0, attention: 0, message: '模拟模式没有可核对的生成依据。' },
        checks: []
      },
      layers: [],
      messages: [
        { role: 'system', content: '模拟模式不会调用模型。' },
        { role: 'user', content: '请切换到真实 API 后查看完整提示词。' }
      ]
    }
  }
  return request<GenerationPreview>('/generate/preview', {
    signal,
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(opts)
  })
}

export const manuscriptApi = {
  review(chapterId: string, signal?: AbortSignal): Promise<ManuscriptReview> {
    return request<ManuscriptReview>(`/generate/chapters/${encodeURIComponent(chapterId)}/manuscript-review`, { signal })
  },
  decide(chapterId: string, prior: OutlineDecisions, order: number, decision: OutlineDecision, signal?: AbortSignal) {
    return request<OutlineDecisions>(`/generate/chapters/${encodeURIComponent(chapterId)}/manuscript-review/outline`, {
      method: 'PATCH', signal, headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ order, decision, basis: prior.basis, baseVersion: prior.version })
    })
  }
}

export interface GenerationEstimate {
  chapterId: string
  modelId: string
  provider: ModelBinding
  targetWords: number
  segmentId?: string
  revision?: number
  validateOnly?: boolean
  promptTokens: number
  reservedOutput: number
  billing: NonNullable<GenerateOptions['expectedBilling']> | { mode: 'user_key'; estimatedReservedCredits: 0 }
}

/** A missing or mismatched quote must never be interpreted as free generation. */
export function validGenerationQuote(
  { provider, billing }: Pick<GenerationPreview, 'provider' | 'billing'>, expected?: ModelBinding
): boolean {
  if (!provider || !billing || !Number.isSafeInteger(billing.estimatedReservedCredits) ||
      billing.estimatedReservedCredits < 0) return false
  if (expected && (provider.source !== expected.source || provider.configId !== expected.configId ||
      (provider.revision ?? null) !== (expected.revision ?? null) ||
      (expected.modelId && provider.modelId !== expected.modelId))) return false
  if (provider.source === 'user') {
    return !!provider.configId && Number.isSafeInteger(provider.revision) && provider.revision > 0
      && billing.mode === 'user_key' && billing.estimatedReservedCredits === 0
  }
  return provider.source === 'platform' && provider.configId === null && provider.revision == null
    && billing.mode === 'platform' && typeof billing.rateId === 'string' && /^[a-f0-9]{64}$/.test(billing.rateId)
}

export const generationCostApi = {
  async estimate(options: GenerateOptions | InlineGenerateOptions, draftId?: string, signal?: AbortSignal, segmentId?: string) {
    if (USE_MOCK) return null
    const { chapterId, ...continuation } = options
    if (segmentId) {
      return request<GenerationEstimate>(`/generate/long-segments/${encodeURIComponent(segmentId)}/estimate`, {
        method: 'POST', signal, headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(longGenerationPayload({ ...options, providerModel: options.modelId }))
      })
    }
    return request<GenerationEstimate>(
      draftId ? `/generate/drafts/${encodeURIComponent(draftId)}/continue/estimate` : '/generate/estimate',
      { method: 'POST', signal, headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(draftId ? continuation : { chapterId, ...continuation }) }
    )
  }
}

export const generationDraftApi = {
  async list(chapterId: string): Promise<GenerationDraftSummary[]> {
    if (USE_MOCK) return []
    const result = await request<{ items: GenerationDraftSummary[] }>(
      `/generate/drafts?chapterId=${encodeURIComponent(chapterId)}`
    )
    return result.items
  },

  async get(id: string): Promise<GenerationDraftDetail> {
    if (USE_MOCK) throw new GenerationError('mock_draft_missing', '模拟模式没有已保存候选')
    return request<GenerationDraftDetail>(`/generate/drafts/${encodeURIComponent(id)}`)
  },

  async accept(id: string): Promise<GenerationDraftDetail> {
    return request<GenerationDraftDetail>(`/generate/drafts/${encodeURIComponent(id)}/accept`, { method: 'POST' })
  },

  async review(
    id: string,
    segmentIds: string[],
    decision: GenerationDraftDecision,
    baseVersion: number
  ): Promise<GenerationDraftDetail> {
    return request<GenerationDraftDetail>(`/generate/drafts/${encodeURIComponent(id)}/review`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ segmentIds, decision, baseVersion })
    })
  },

  async reject(id: string): Promise<void> {
    await requestResponse(`/generate/drafts/${encodeURIComponent(id)}`, { method: 'DELETE' })
  },

  continue(id: string, options: {
    targetWords: number
    model?: GenerateOptions['model']
    modelId?: string
    expectedProvider?: ModelBinding
    expectedBilling?: GenerateOptions['expectedBilling']
    stopAtParagraph?: boolean
    contextMode?: ContextMode
    useStyleProfile?: boolean
    dialogueDensity?: GenerateOptions['dialogueDensity']
    instruction?: string
  }, handlers: StreamHandlers): () => void {
    if (USE_MOCK) throw new GenerationError('continuation_not_available', '当前演示数据没有可继续的候选')
    return startStream(`/generate/drafts/${encodeURIComponent(id)}/continue`, options as GenerateOptions, handlers)
  }
}

export const longGenerationApi = {
  async createPlan(options: {
    chapterId: string
    targetWords: number
    segmentWords: number
    scenePurposes?: string[]
    requiredBeats?: string[]
  }): Promise<LongGenerationPlan> {
    if (USE_MOCK) throw new GenerationError('long_generation_requires_real_service', '长篇分段需要连接真实服务')
    return request<LongGenerationPlan>('/generate/long-plan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        chapterId: options.chapterId,
        targetWords: options.targetWords,
        segmentWords: options.segmentWords,
        scenePurposes: options.scenePurposes ?? [],
        requiredBeats: options.requiredBeats ?? []
      })
    })
  },

  async getPlan(chapterId: string): Promise<LongGenerationPlan> {
    if (USE_MOCK) throw new GenerationError('long_generation_requires_real_service', '长篇分段需要连接真实服务')
    return request<LongGenerationPlan>(`/generate/long-plan/${encodeURIComponent(chapterId)}`)
  },

  async queueSegment(segmentId: string, options: LongGenerationOptions = {}): Promise<LongGenerationSegment & { taskId?: string; rateId?: string }> {
    if (USE_MOCK) throw new GenerationError('long_generation_requires_real_service', '长篇分段需要连接真实服务')
    return request<LongGenerationSegment & { taskId?: string }>(`/generate/long-segments/${encodeURIComponent(segmentId)}/generate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(longGenerationPayload(options))
    })
  },

  async resetSegment(segment: LongGenerationSegment): Promise<LongGenerationSegment> {
    if (USE_MOCK) throw new GenerationError('long_generation_requires_real_service', '长篇分段需要连接真实服务')
    if (!segment.contentHash) throw new GenerationError('segment_hash_missing', '刷新计划后再重写这段')
    return request<LongGenerationSegment>(`/generate/long-segments/${encodeURIComponent(segment.id)}/reset`, {
      method: 'POST',
      body: JSON.stringify({ expectedRevision: segment.revision, expectedCheckpointHash: segment.contentHash })
    })
  },

  async merge(chapterId: string): Promise<GenerationDraftDetail> {
    if (USE_MOCK) throw new GenerationError('long_generation_requires_real_service', '长篇分段需要连接真实服务')
    return request<GenerationDraftDetail>(`/generate/long-plan/${encodeURIComponent(chapterId)}/merge`, { method: 'POST' })
  }
}

/** Only a configuration reference goes on the request. Never spread the account form. */
export function bindingFromConfig(config: UserModelConfig): ModelBinding | undefined {
  if (config.configured && config.enabled) {
    if (!config.configId || !config.revision) return undefined
    return { source: 'user', configId: config.configId, revision: config.revision, modelId: config.model }
  }
  return config.platformAvailable === false ? undefined : { source: 'platform', configId: null }
}

// The chapter toolbar and first-chapter shortcut can be used with the side panel closed.
async function streamWithCurrentModel(
  path: string, opts: GenerateOptions | InlineGenerateOptions, signal: AbortSignal, h: StreamHandlers
) {
  let expectedProvider = opts.expectedProvider
  if (!expectedProvider) {
    try {
      const login = getLoginId()
      expectedProvider = bindingFromConfig(await modelConfigApi.get())
      assertCurrentLogin(login)
      if (signal.aborted) return
      if (!expectedProvider) throw new Error('missing configuration')
    } catch {
      if (!signal.aborted) h.onError?.(new GenerationError(
        'MODEL_CONFIG_UNAVAILABLE', '未能确认模型和计费来源，请检查账户中的模型配置。本次没有下发。'
      ))
      return
    }
  }
  await sseStream(path, { ...opts, expectedProvider }, signal, h)
}

function startStream(path: string, opts: GenerateOptions | InlineGenerateOptions, h: StreamHandlers): () => void {
  const ctrl = new AbortController()
  if (USE_MOCK) void mockStream(ctrl.signal, h)
  else void streamWithCurrentModel(path, opts, ctrl.signal, h)
  return () => ctrl.abort()
}

async function mockStream(signal: AbortSignal, h: StreamHandlers) {
  try {
    const paras = mockApi.draftParagraphs
    for (let p = 0; p < paras.length; p++) {
      if (p > 0) h.onChunk('\n')
      h.onNode?.(p)
      for (const ch of paras[p]) {
        if (signal.aborted) return
        h.onChunk(ch)
        await new Promise((resolve) => setTimeout(resolve, 26))
      }
    }
    h.onDone?.()
  } catch (error) {
    if (!signal.aborted) h.onError?.(error)
  }
}

export async function responseError(res: Response): Promise<GenerationError> {
  const text = await res.text()
  const statusCode = res.status === 401
    ? 'AUTH_REQUIRED'
    : res.status === 402
      ? 'INSUFFICIENT_CREDITS'
      : res.status === 409
        ? 'GENERATION_CONFLICT'
        : undefined
  try {
    const payload = JSON.parse(text) as {
      detail?: string | { code?: string; message?: string; required?: number; remaining?: number }
    }
    const detail = payload.detail
    if (typeof detail === 'object' && (detail?.code === 'INSUFFICIENT_CREDITS' || statusCode === 'INSUFFICIENT_CREDITS')) {
      return new GenerationError(
        detail.code ?? statusCode ?? 'INSUFFICIENT_CREDITS',
        `积分不足：本次最多需要 ${detail.required ?? 0}，当前剩余 ${detail.remaining ?? 0}。`,
        res.status
      )
    }
    const message = typeof detail === 'string' ? detail : detail?.message
    return new GenerationError(
      typeof detail === 'object' && detail?.code ? detail.code : statusCode ?? 'http_error',
      message || `生成请求失败（${res.status}）`,
      res.status
    )
  } catch {
    return new GenerationError(statusCode ?? 'http_error', text || `生成请求失败（${res.status}）`, res.status)
  }
}

export function normalizeGenerationError(error: unknown): GenerationError | Error {
  if (error instanceof GenerationError) return error
  if (error instanceof TypeError) return new GenerationError('network_error', '网络连接失败，请检查网络后重试。')
  return error instanceof Error ? error : new Error('生成失败，请重试')
}

/** @internal Exported for the stream transport contract test. */
export async function sseStream(
  path: string,
  opts: GenerateOptions | InlineGenerateOptions,
  signal: AbortSignal,
  h: StreamHandlers
) {
  let completed = false
  try {
    const login = getLoginId()
    const res = await fetchWithSession(path, { method: 'POST', body: JSON.stringify(opts), signal })
    if (!res.ok) throw await responseError(res)
    if (!res.body) throw new GenerationError('empty_stream', '生成服务没有返回数据流')

    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    for (;;) {
      const { value, done } = await reader.read()
      assertCurrentLogin(login)
      buffer += decoder.decode(value, { stream: !done }).replace(/\r\n/g, '\n')
      const frames = buffer.split('\n\n')
      buffer = frames.pop() ?? ''
      for (const frame of frames) {
        const payload = frame.split('\n')
          .filter((line) => line.startsWith('data:'))
          .map((line) => line.slice(5).trimStart())
          .join('\n')
        if (!payload) continue
        if (payload === '[DONE]') {
          if (!completed) throw new GenerationError('missing_done_event', '生成流缺少完成信息')
          return
        }
        const event = JSON.parse(payload) as Record<string, unknown>
        if (event.type === 'chunk' && typeof event.text === 'string') h.onChunk(event.text)
        else if (event.type === 'meta') h.onMeta?.(event as unknown as GenerationMeta)
        else if (event.type === 'done') {
          completed = true
          h.onDone?.(event)
          window.dispatchEvent(new CustomEvent('moshu:usage-changed'))
        } else if (event.type === 'error') {
          throw new GenerationError(
            typeof event.code === 'string' ? event.code : 'stream_error',
            typeof event.message === 'string' ? event.message : '生成失败'
          )
        } else if (typeof event.node === 'number') h.onNode?.(event.node)
      }
      if (done) break
    }
    if (!completed) throw new GenerationError('incomplete_stream', '生成连接提前结束，请重试')
  } catch (error) {
    if (!signal.aborted) {
      h.onError?.(normalizeGenerationError(error))
    }
  }
}
