import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import AiSidePanel from './AiSidePanel.vue'
import ChapterCheck from './ChapterCheck.vue'
import { storyHooksApi } from '@/api/story-hooks'
import { contentApi } from '@/api/content'
import { modelConfigApi } from '@/api/model-config'
import { ApiError } from '@/api/http'
import { generationDraftApi, manuscriptApi } from '@/api/generation'
import * as generationApi from '@/api/generation'
import { useCodexStore } from '@/stores/codex'
import { useGuardStore } from '@/stores/guard'
import { useProjectStore } from '@/stores/project'
import type { CodexStateHistoryItem, GenerationDraftDetail, GenerationDraftSummary, GuardIssue, ProjectNote } from '@/types'

function authorState(id: string, chapterIndex: number, value: string): CodexStateHistoryItem {
  return {
    id,
    source: 'author',
    editable: true,
    stateKey: '兵器状态',
    value,
    polarity: 'positive',
    chapterId: `ch${chapterIndex}`,
    chapterIndex,
    chapterTitle: `第 ${chapterIndex} 章`,
    revision: 1,
    createdAt: '2026-08-14T10:20:00Z'
  }
}

async function mountPanel() {
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/projects/:projectId/write', component: { template: '<div />' } },
      { path: '/projects/:projectId/codex', component: { template: '<div />' } },
      { path: '/projects/:projectId/guard', component: { template: '<div />' } }
    ]
  })
  await router.push('/projects/p1/write')
  await router.isReady()
  await Promise.all([useProjectStore().load('p1'), useCodexStore().load('p1')])
  vi.spyOn(contentApi, 'getContextBudget').mockResolvedValue({ layers: [] })
  const wrapper = mount(AiSidePanel, {
    attachTo: document.body,
    props: { drafts: [], draftsLoading: false },
    global: { plugins: [pinia, router] }
  })
  await flushPromises()
  const referenceTab = wrapper.findAll('.wk-tab').find((button) => button.text() === '资料')
  if (!referenceTab) throw new Error('reference tab not found')
  await referenceTab.trigger('click')
  return { wrapper, router, pinia }
}

describe('writing reference side panel', () => {
  beforeEach(() => { document.body.innerHTML = '' })
  afterEach(() => {
    vi.restoreAllMocks()
    document.body.innerHTML = ''
  })

  it('opens drafts and reviews from the chapter footer and supports keyboard navigation', async () => {
    const { wrapper } = await mountPanel()
    expect(wrapper.findAll('[role="tab"]')).toHaveLength(6)
    wrapper.vm.openTab('drafts')
    await flushPromises()
    expect(wrapper.get('[role="tab"][aria-selected="true"]').text()).toBe('候选')
    await wrapper.setProps({ draftsError: true })
    expect(wrapper.get('[role="alert"]').text()).toContain('刷新重试')
    expect(wrapper.text()).not.toContain('0 条')
    wrapper.vm.openTab('review')
    await flushPromises()
    expect(wrapper.get('[role="tab"][aria-selected="true"]').text()).toBe('审稿')
    await wrapper.get('[role="tablist"]').trigger('keydown', { key: 'ArrowRight' })
    expect(wrapper.get('[role="tab"][aria-selected="true"]').text()).toBe('笔记')
    await wrapper.get('[role="tablist"]').trigger('keydown', { key: 'Home' })
    expect(wrapper.get('[role="tab"][aria-selected="true"]').text()).toBe('AI')
    await wrapper.setProps({ mobileReadOnly: true })
    expect(wrapper.get('[role="tab"][aria-selected="true"]').text()).toBe('笔记')
    wrapper.vm.openTab('drafts')
    await flushPromises()
    expect(wrapper.get('[role="tab"][aria-selected="true"]').text()).toBe('候选')
    wrapper.vm.openTab('ai')
    await flushPromises()
    expect(wrapper.get('[role="tab"][aria-selected="true"]').text()).toBe('候选')
    expect(wrapper.emitted('generate')).toBeUndefined()
    wrapper.unmount()
  })

  it('keeps the chapter plan readable and restores the compact view on a chapter change', async () => {
    const { wrapper } = await mountPanel()
    const project = useProjectStore()
    const beats = ['雪停了。'.repeat(35), '沈砚入兵器坊', '老周头拒修', '拿出半块玄铁令', '城头信号又亮了']
    project.active!.outline = [...beats]
    wrapper.vm.openTab('ai')
    await flushPromises()
    expect(wrapper.get('.generation-settings').attributes('open')).toBeUndefined()
    expect(wrapper.get('.generation-settings summary').text()).toContain('3,000 字')
    expect(wrapper.findAll('.plan-beats li')).toHaveLength(4)
    expect(wrapper.get('.plan-beats').text()).not.toContain(beats[0])
    await wrapper.get('.plan-expand').trigger('click')
    expect(wrapper.get('.plan-expand').attributes('aria-expanded')).toBe('true')
    expect(wrapper.get('.plan-beats').text()).toContain(beats[0])
    expect(wrapper.get('.plan-beats').text()).toContain(beats[4])
    await wrapper.get('.assistant-plan header button').trigger('click')
    expect(wrapper.emitted('editOutline')).toHaveLength(1)
    expect(project.active!.outline).toEqual(beats)
    project.activeId = 'ch88'
    project.active!.outline = [...beats]
    await flushPromises()
    expect(wrapper.get('.plan-expand').attributes('aria-expanded')).toBe('false')
    expect(wrapper.emitted('generate')).toBeUndefined()
    wrapper.unmount()
  })

  it('keeps the assistant and footer in sync when the current chapter fails but other chapters pass', async () => {
    const { wrapper, pinia } = await mountPanel()
    vi.spyOn(storyHooksApi, 'list').mockResolvedValue([])
    const footer = mount(ChapterCheck, {
      props: { saveLabel: '就绪', online: true },
      global: { plugins: [pinia] }
    })
    const guard = useGuardStore()
    guard.loadedProjectId = 'p1'
    guard.overview.completed = 3
    guard.overview.failed = 1
    const run = {
      chapterId: 'ch87', chapterIndex: 87, chapterTitle: '', bodyRev: 8, status: 'failed', updatedAt: '',
      phases: { scan: 'failed', extract: 'succeeded', summary: 'succeeded' }
    }
    guard.overview.runs = [{ ...run, chapterId: 'ch86', status: 'completed' }]
    wrapper.vm.openTab('ai')
    await footer.get('button[aria-expanded]').trigger('click')
    async function expectBoth(text: string) {
      await flushPromises()
      expect(wrapper.get('.guard-status span').text()).toBe(text)
      expect(footer.get('[data-target="guard"] .check-status').text()).toBe(text)
    }
    await expectBoth('尚未检查')
    guard.overview.runs.push(run)
    await expectBoth('上次检查失败')
    guard.overview.runs[1]!.status = 'pending'
    await expectBoth('等待检查')
    guard.overview.runs[1]!.status = 'scanning'
    await expectBoth('检查中…')
    guard.overview.runs[1]!.status = 'completed'
    await expectBoth('第 8 版暂无待办')
    await wrapper.setProps({ online: false })
    await footer.setProps({ online: false })
    await expectBoth('离线，尚未检查')
    footer.unmount()
    wrapper.unmount()
  })

  it('prioritizes the active chapter and opens its specific guard category', async () => {
    const { wrapper, router } = await mountPanel()
    const guard = useGuardStore()
    guard.loadedProjectId = 'p1'
    const conflict: GuardIssue = {
      id: 'g1', kind: 'conflict', severity: 'high', category: '人物能力', title: '越级使用第七境手段',
      chapterRef: '第 84 章', chapterId: 'ch84', evidence: [], actions: [], resolved: false,
      arbitrationStatus: 'not_requested'
    }
    guard.issues = [conflict, {
      ...conflict, id: 'g2', severity: 'mid', kind: 'pending-entry', category: '新设定',
      title: '师父尚未入库', chapterId: 'ch87', chapterRef: '第 87 章'
    }]
    wrapper.vm.openTab('ai')
    await flushPromises()
    expect(wrapper.get('.issue-row').text()).toContain('师父尚未入库')
    await wrapper.get('.issue-row').trigger('click')
    await flushPromises()
    expect(guard.tab).toBe('pending-entry')
    expect(router.currentRoute.value.fullPath).toBe('/projects/p1/guard?chapter=ch87')
    wrapper.unmount()
  })

  it('keeps the manuscript visible while inspecting only states effective for the active chapter', async () => {
    vi.spyOn(contentApi, 'listCodexStateHistory').mockResolvedValue([
      authorState('state-85', 85, '残锋已经折断，只剩半截'),
      authorState('state-88', 88, '残锋已重铸')
    ])
    const { wrapper, router } = await mountPanel()

    await wrapper.get('[data-reference-id="c-shenyan"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('.reference-detail').text()).toContain('沈砚')
    expect(wrapper.get('.reference-states').text()).toContain('残锋已经折断，只剩半截')
    expect(wrapper.get('.reference-states').text()).not.toContain('残锋已重铸')

    await wrapper.findAll('.reference-detail-bar button')[1]!.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/projects/p1/codex')
    expect(useCodexStore().query).toBe('沈砚')
    wrapper.unmount()
  })

  it('ignores a slow state response after another reference is opened', async () => {
    let resolveFirst!: (value: CodexStateHistoryItem[]) => void
    let resolveSecond!: (value: CodexStateHistoryItem[]) => void
    vi.spyOn(contentApi, 'listCodexStateHistory').mockImplementation((_projectId, entryId) => new Promise((resolve) => {
      if (entryId === 'c-shenyan') resolveFirst = resolve
      else resolveSecond = resolve
    }))
    const { wrapper } = await mountPanel()

    await wrapper.get('[data-reference-id="c-shenyan"]').trigger('click')
    await wrapper.get('.reference-detail-bar button').trigger('click')
    await wrapper.findAll('.reference-scope button')[1]!.trigger('click')
    await wrapper.get('[data-reference-id="c-zhoutou"]').trigger('click')
    resolveSecond([authorState('state-zhou', 86, '守在城南兵器坊')])
    await flushPromises()
    expect(wrapper.get('.reference-detail').text()).toContain('守在城南兵器坊')

    resolveFirst([authorState('state-shen', 85, '不应覆盖新档案')])
    await flushPromises()
    expect(wrapper.get('.reference-detail').text()).toContain('守在城南兵器坊')
    expect(wrapper.get('.reference-detail').text()).not.toContain('不应覆盖新档案')
    wrapper.unmount()
  })

  it('assembles context only on demand, keeps the elastic limit and invalidates it on chapter changes', async () => {
    const { wrapper, pinia } = await mountPanel()
    const store = useProjectStore(pinia)
    const budget = vi.mocked(contentApi.getContextBudget).mockResolvedValue({
      layers: [{ key: 'resident', label: '常驻设定', tokens: 1600, detail: '1 项' }],
      contextBudget: 64000
    })
    const ai = wrapper.findAll('.wk-tab').find(button => button.text() === 'AI')!
    await ai.trigger('click')
    const first = store.activeId
    store.activeId = store.chapters.find(c => c.id !== first)!.id
    await flushPromises()
    const details = wrapper.get<HTMLDetailsElement>('.context-budget')
    expect(budget).not.toHaveBeenCalled()
    expect(details.text()).toContain('展开查看')
    details.element.open = true
    await details.trigger('toggle')
    await flushPromises()
    expect(budget).toHaveBeenCalledTimes(1)
    expect(details.text()).toContain('1.6k / 64.0k')
    details.element.open = false
    await details.trigger('toggle')
    details.element.open = true
    await details.trigger('toggle')
    store.activeId = first
    await flushPromises()
    expect(details.element.open).toBe(false)
    expect(details.text()).not.toContain('1.6k')
    expect(budget).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('cancels pending checks on chapter switches and never starts generation for a different chapter', async () => {
    const { wrapper, pinia } = await mountPanel()
    const store = useProjectStore(pinia)
    const result = await generationApi.previewGeneration({
      chapterId: store.activeId!, targetWords: 3000, model: 'basic', useStyleProfile: true, dialogueDensity: 'high'
    })
    let finish!: (preview: generationApi.GenerationPreview) => void
    const preview = vi.spyOn(generationApi, 'previewGeneration').mockReturnValue(new Promise(resolve => { finish = resolve }))
    await wrapper.findAll('.wk-tab').find(button => button.text() === 'AI')!.trigger('click')
    await wrapper.get('button[data-primary="true"]').trigger('click')
    store.activeId = store.chapters.find(c => c.id !== store.activeId)!.id
    await flushPromises()
    expect(preview.mock.calls[0][1]?.aborted).toBe(true)
    finish(result)
    await flushPromises()
    expect(wrapper.emitted('generate')).toBeUndefined()
    expect(wrapper.find('.prompt-preview').exists()).toBe(false)
    expect(contentApi.getContextBudget).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it.each(['cancel', 'offline', 'editing', 'settings', 'another-stream'])('does not generate from a superseded check (%s)', async action => {
    const { wrapper } = await mountPanel()
    await wrapper.findAll('.wk-tab').find(button => button.text() === 'AI')!.trigger('click')
    const result = await generationApi.previewGeneration({
      chapterId: 'ch87', targetWords: 3000, model: 'basic', useStyleProfile: true, dialogueDensity: 'high'
    })
    let resolve!: (value: generationApi.GenerationPreview) => void
    const preview = vi.spyOn(generationApi, 'previewGeneration').mockReturnValue(new Promise(done => { resolve = done }))
    await wrapper.get('.assistant-generation button[data-primary="true"]').trigger('click')
    expect(wrapper.get('.preflight-progress').text()).toContain('取消检查')
    if (action === 'cancel') await wrapper.get('.preflight-progress button').trigger('click')
    if (action === 'offline') await wrapper.setProps({ online: false })
    if (action === 'editing') await wrapper.setProps({ generationDisabledReason: '正在同步' })
    if (action === 'settings') await wrapper.get('input[type="number"]').setValue('4500')
    if (action === 'another-stream') await wrapper.setProps({ generating: true })
    expect(preview.mock.calls[0][1]?.aborted).toBe(true)
    resolve(result)
    await flushPromises()
    expect(wrapper.emitted('generate')).toBeUndefined()
    expect(wrapper.find('.preflight-progress').exists()).toBe(false)
    if (action === 'cancel') expect(wrapper.text()).toContain('检查已取消，未提交正文生成')
    if (action === 'editing') expect(wrapper.get('.assistant-generation button[data-primary="true"]').attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })

  it('shows personal model billing on both panels without a fictitious platform tier', async () => {
    const config = await modelConfigApi.get()
    vi.spyOn(modelConfigApi, 'get').mockResolvedValue({
      ...config, configured: true, enabled: true, configId: 'config-1', revision: 2, model: 'writer-1'
    })
    const { wrapper } = await mountPanel()
    await wrapper.findAll('.wk-tab').find(button => button.text() === 'AI')!.trigger('click')
    expect(wrapper.get('.generation-settings').text()).toContain('个人模型')
    expect(wrapper.get('.personal-model').text()).toContain('writer-1')
    expect(wrapper.get('.model-billing').text()).toContain('站内不扣积分')
    expect(wrapper.text()).not.toContain('模型档位')
    vi.spyOn(generationApi.longGenerationApi, 'getPlan').mockRejectedValue(new Error('404'))
    await wrapper.findAll('.wk-tab').find(button => button.text() === '长篇')!.trigger('click')
    expect(wrapper.get('.long-generation-fields').text()).toContain('writer-1')
    expect(wrapper.get('.model-billing').text()).toContain('按段计费')
    expect(wrapper.text()).not.toContain('模型档位')
    wrapper.unmount()
  })

  it('个人模型预览与下发绑定同一版本，不携带地址和密钥提示', async () => {
    const config = await modelConfigApi.get()
    vi.spyOn(modelConfigApi, 'get').mockResolvedValue({
      ...config, configured: true, enabled: true, configId: 'mine', revision: 3, model: 'writer',
      keyHint: 'do-not-forward', baseUrl: 'https://service.example.org/v1'
    })
    const { wrapper } = await mountPanel()
    const initial = await generationApi.previewGeneration({
      chapterId: 'ch87', model: 'basic', useStyleProfile: true, dialogueDensity: 'mid', targetWords: 3000
    })
    const provider = { source: 'user' as const, configId: 'mine', revision: 3, modelId: 'writer' }
    const check = vi.spyOn(generationApi, 'previewGeneration').mockResolvedValue({
      ...initial, provider, model: { id: 'writer', tier: 'custom' },
      billing: { mode: 'user_key', estimatedReservedCredits: 0 }
    })
    await wrapper.findAll('.wk-tab').find(button => button.text() === 'AI')!.trigger('click')
    await wrapper.get('button[data-primary="true"]').trigger('click')
    await flushPromises()
    expect(check.mock.calls[0][0].expectedProvider).toEqual(provider)
    expect(wrapper.emitted('generate')![0][0]).toMatchObject({ expectedProvider: provider })
    expect(wrapper.emitted('generate')![0][0]).not.toHaveProperty('expectedBilling')
    expect(JSON.stringify(wrapper.emitted('generate'))).not.toMatch(/do-not-forward|service\.example/)
    wrapper.unmount()
  })

  it.each([
    ['预留上升', 'a', 48, true],
    ['仅费率变化', 'b', 40, true],
    ['预留降低', 'a', 32, false]
  ] as const)('关闭预览后再生成，%s 时核对费用并只回传最新报价', async (_, id, amount, needsConfirm) => {
    const { wrapper } = await mountPanel()
    const initial = await generationApi.previewGeneration({
      chapterId: 'ch87', model: 'basic', useStyleProfile: true, dialogueDensity: 'mid', targetWords: 3000
    })
    const first = { mode: 'platform' as const, rateId: 'a'.repeat(64), estimatedReservedCredits: 40 }
    const second = { ...first, rateId: id.repeat(64), estimatedReservedCredits: amount }
    vi.spyOn(generationApi, 'previewGeneration')
      .mockResolvedValueOnce({ ...initial, billing: first }).mockResolvedValue({ ...initial, billing: second })
    await wrapper.findAll('.wk-tab').find(button => button.text() === 'AI')!.trigger('click')
    await wrapper.findAll('button').find(button => button.text() === '预览提示词')!.trigger('click')
    await flushPromises()
    expect(wrapper.get('.prompt-preview').text()).toContain('最多预留 40 积分')
    await wrapper.get('.prompt-preview-close').trigger('click')
    const submit = () => wrapper.get('.assistant-generation button[data-primary="true"]').trigger('click')
    await submit()
    await flushPromises()
    if (needsConfirm) {
      expect(wrapper.emitted('generate')).toBeUndefined()
      expect(wrapper.text()).toContain('请核对新费用')
      expect(wrapper.text()).toContain(`确认生成 · 最多 ${amount} 积分`)
      await submit()
      await flushPromises()
    }
    expect(wrapper.emitted('generate')).toHaveLength(1)
    expect(wrapper.emitted('generate')![0][0]).toMatchObject({ expectedBilling: second })
    wrapper.unmount()
  })

  it('首次自动检查先展示积分上限，服务端拒绝旧报价时清空价格并只能重新预览', async () => {
    const { wrapper } = await mountPanel()
    const opts = { model: 'basic' as const, useStyleProfile: true, dialogueDensity: 'mid' as const, targetWords: 3000 }
    const initial = await generationApi.previewGeneration({ ...opts, chapterId: 'ch87' })
    const billing = { mode: 'platform' as const, rateId: 'a'.repeat(64), estimatedReservedCredits: 37 }
    const check = vi.spyOn(generationApi, 'previewGeneration').mockResolvedValue({ ...initial, billing })
    await wrapper.findAll('.wk-tab').find(button => button.text() === 'AI')!.trigger('click')
    await wrapper.get('.assistant-generation button[data-primary="true"]').trigger('click')
    await flushPromises()
    expect(wrapper.emitted('generate')).toBeUndefined()
    expect(wrapper.text()).toContain('确认生成 · 最多 37 积分')
    await wrapper.setProps({ generationError: '费用变动', generationErrorCode: 'GENERATION_QUOTE_CHANGED',
      lastGenerationOptions: { ...opts, expectedBilling: billing } })
    expect(wrapper.text()).not.toContain('37 积分')
    const actions = wrapper.findAll('.generation-recovery-actions button')
    expect(actions.map(button => button.text())).toEqual(['重新预览费用', '查看已保留片段'])
    check.mockResolvedValue({ ...initial, billing: { ...billing, estimatedReservedCredits: 51 } })
    await actions[0]!.trigger('click')
    await flushPromises()
    expect(wrapper.get('.prompt-preview').text()).toContain('最多预留 51 积分')
    expect(wrapper.emitted('generate')).toBeUndefined()
    wrapper.unmount()
  })

  it('从已报价的高级档降档时先读基础档费用，不沿用原报价重试', async () => {
    const { wrapper } = await mountPanel()
    const opts = { model: 'advanced' as const, useStyleProfile: true, dialogueDensity: 'mid' as const, targetWords: 3000 }
    const billing = { mode: 'platform' as const, rateId: 'a'.repeat(64), estimatedReservedCredits: 138 }
    const check = vi.spyOn(generationApi, 'previewGeneration')
    await wrapper.findAll('.wk-tab').find(button => button.text() === 'AI')!.trigger('click')
    await wrapper.get('.generation-settings select').setValue('advanced')
    await wrapper.setProps({ generationError: '积分不足', generationErrorCode: 'INSUFFICIENT_CREDITS',
      lastGenerationOptions: { ...opts, expectedBilling: billing } })
    await wrapper.findAll('.generation-recovery-actions button').find(button => button.text() === '预览基础档费用')!.trigger('click')
    await flushPromises()
    expect(check.mock.calls[0][0]).toMatchObject({ model: 'basic' })
    expect(check.mock.calls[0][0]).not.toHaveProperty('expectedBilling')
    expect(wrapper.get('.prompt-preview').text()).toContain('本次提示词')
    expect(wrapper.emitted('generate')).toBeUndefined()
    expect(wrapper.emitted('downgradeGeneration')).toBeUndefined()
    wrapper.unmount()
  })

  it('预览阶段发现模型变化时只刷新配置，不自动按新价格发起生成', async () => {
    const config = await modelConfigApi.get()
    const read = vi.spyOn(modelConfigApi, 'get').mockResolvedValueOnce(config).mockResolvedValue({
      ...config, enabled: true, configured: true, configId: 'new', model: 'new-writer', revision: 4
    })
    const { wrapper } = await mountPanel()
    vi.spyOn(generationApi, 'previewGeneration').mockRejectedValue(
      new ApiError(409, JSON.stringify({ detail: { code: 'MODEL_CONFIG_CHANGED' } }))
    )
    await wrapper.findAll('.wk-tab').find(button => button.text() === 'AI')!.trigger('click')
    await wrapper.get('button[data-primary="true"]').trigger('click')
    await flushPromises()
    expect(read).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('重新确认模型和计费来源')
    expect(wrapper.text()).toContain('new-writer')
    expect(wrapper.emitted('generate')).toBeUndefined()
    wrapper.unmount()
  })

  it('uses the same author choices for preview and writing and clears the note on chapter change', async () => {
    const { wrapper, pinia } = await mountPanel()
    const store = useProjectStore(pinia)
    await wrapper.findAll('.wk-tab').find(button => button.text() === 'AI')!.trigger('click')
    const preview = vi.spyOn(generationApi, 'previewGeneration')
    const density = wrapper.get<HTMLSelectElement>('.prose-controls select')
    const style = wrapper.get<HTMLInputElement>('.prose-style input')
    const note = wrapper.get<HTMLTextAreaElement>('.prose-instruction textarea')
    expect(density.element.value).toBe('mid')
    expect(style.element.checked).toBe(true)
    expect(note.element.maxLength).toBe(2000)
    await style.setValue(false)
    const mode = wrapper.get<HTMLSelectElement>('.chapter-mode select')
    await mode.setValue('finale')
    expect(wrapper.get('.chapter-mode').text()).toContain('不再要求下章悬念')
    await density.setValue('low')
    await note.setValue('  先写她放下扳手。  ')
    await wrapper.findAll('button').find(button => button.text() === '预览提示词')!.trigger('click')
    await flushPromises()
    const settings = { chapterMode: 'finale', dialogueDensity: 'low', useStyleProfile: false, instruction: '先写她放下扳手。' }
    expect(preview.mock.calls[0][0]).toMatchObject(settings)
    await note.setValue('她用左手。')
    expect(wrapper.text()).toContain('生成参数已变化')
    await wrapper.get('button[data-primary="true"]').trigger('click')
    await flushPromises()
    expect(preview).toHaveBeenCalledTimes(2)
    const { chapterId, ...sent } = preview.mock.calls[1][0]
    expect(chapterId).toBe(store.activeId)
    expect(sent).toMatchObject({ ...settings, instruction: '她用左手。' })
    expect(wrapper.emitted('generate')).toEqual([[sent]])
    await wrapper.setProps({ generating: true })
    expect([density, style, note].every(control => control.element.disabled)).toBe(true)
    await wrapper.setProps({ generating: false })
    store.activeId = store.chapters.find(c => c.id !== store.activeId)!.id
    await flushPromises()
    expect(note.element.value).toBe('')
    expect(mode.element.value).toBe('serial')
    expect(wrapper.find('.prompt-preview').exists()).toBe(false)
    wrapper.unmount()
  })

  it('previews the assembled prompt without starting generation', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:projectId/write', component: { template: '<div />' } }]
    })
    await router.push('/projects/p1/write')
    await router.isReady()
    await Promise.all([useProjectStore().load('p1'), useCodexStore().load('p1')])
    vi.spyOn(contentApi, 'getContextBudget').mockResolvedValue({ layers: [] })
    const wrapper = mount(AiSidePanel, {
      attachTo: document.body,
      props: { drafts: [], draftsLoading: false },
      global: { plugins: [pinia, router] }
    })
    await flushPromises()

    const previewButton = wrapper.findAll('button').find((button) => button.text() === '预览提示词')
    if (!previewButton) throw new Error('prompt preview button not found')
    await previewButton.trigger('click')
    await flushPromises()

    expect(wrapper.get('[role="region"]').text()).toContain('本次提示词')
    expect(wrapper.get('[role="region"]').text()).toContain('模拟模式不会调用模型')
    expect(wrapper.emitted('generate')).toBeUndefined()

    await wrapper.get('input[type="number"]').setValue('4500')
    expect(wrapper.get('[role="region"]').text()).toContain('生成参数已变化')
    wrapper.unmount()
  })

  it('sends the selected elastic context mode and explains preview usage', async () => {
    const basePreview = await generationApi.previewGeneration({
      chapterId: 'ch87',
      targetWords: 3000,
      model: 'basic',
      useStyleProfile: true,
      dialogueDensity: 'high',
      contextMode: 'smart'
    })
    const previewSpy = vi.spyOn(generationApi, 'previewGeneration').mockResolvedValue({
      ...basePreview,
      billing: { mode: 'platform', rateId: 'c'.repeat(64), estimatedReservedCredits: 153 },
      skills: ['genre.science-fiction', 'task.aftermath'].map(id => ({ id, category: 'task', priority: 20, version: '1' })),
      tokenBudget: {
        ...basePreview.tokenBudget,
        mode: 'deep',
        total: 208000,
        context: 156000,
        modelWindow: 256000,
        reservedOutput: 32000,
        safetyMargin: 16000,
        usableContext: 208000
      },
      sections: [{
        key: 'remote-evidence',
        label: '远距正文证据',
        source: '正文向量召回',
        includedTokens: 48000,
        availableTokens: 52000,
        trimReason: '低相关内容已省略'
      }]
    })
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:projectId/write', component: { template: '<div />' } }]
    })
    await router.push('/projects/p1/write')
    await router.isReady()
    await Promise.all([useProjectStore().load('p1'), useCodexStore().load('p1')])
    vi.spyOn(contentApi, 'getContextBudget').mockResolvedValue({ layers: [] })
    const wrapper = mount(AiSidePanel, {
      attachTo: document.body,
      props: { drafts: [], draftsLoading: false },
      global: { plugins: [pinia, router] }
    })
    await flushPromises()

    const deepMode = wrapper.findAll('.context-mode-control button').find((button) => button.text() === '深度')
    if (!deepMode) throw new Error('deep context mode not found')
    await deepMode.trigger('click')
    expect(deepMode.attributes('aria-checked')).toBe('true')

    const previewButton = wrapper.findAll('button').find((button) => button.text() === '预览提示词')
    if (!previewButton) throw new Error('prompt preview button not found')
    await previewButton.trigger('click')
    await flushPromises()

    expect(previewSpy).toHaveBeenLastCalledWith(expect.objectContaining({ contextMode: 'deep' }), expect.any(AbortSignal))
    expect(wrapper.get('.assistant-generation .model-billing').text()).toContain('最多预留 153 积分')
    expect(wrapper.findAll('.prompt-skill').map(skill => skill.text())).toEqual(['科幻', '事件余波'])
    const region = wrapper.get('[role="region"]')
    expect(region.text()).toContain('上下文用量 · 深度')
    expect(region.text()).toContain('156,000 / 208,000')
    expect(region.text()).toContain('正文向量召回')
    expect(region.text()).toContain('低相关内容已省略')

    const details = wrapper.get<HTMLDetailsElement>('.context-budget')
    details.element.open = true
    await details.trigger('toggle')
    expect(details.text()).toContain('156.0k / 208.0k')
    expect(contentApi.getContextBudget).not.toHaveBeenCalled()
    await wrapper.get('button[data-primary="true"]').trigger('click')
    await flushPromises()
    expect(wrapper.emitted('generate')?.[0]?.[0]).toMatchObject({ contextMode: 'deep' })
    expect(previewSpy).toHaveBeenCalledTimes(1)
    const active = useProjectStore(pinia).active!
    active.outlineRevision = (active.outlineRevision ?? 0) + 1
    await flushPromises()
    expect(region.text()).toContain('请重新检查')
    expect(details.text()).toContain('展开查看')
    expect(contentApi.getContextBudget).not.toHaveBeenCalled()
    await wrapper.get('button[data-primary="true"]').trigger('click')
    await flushPromises()
    expect(previewSpy).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })

  it('groups linked evidence by prior chapter and hides uncertain sources after trimming', async () => {
    const { wrapper, pinia } = await mountPanel()
    useProjectStore(pinia).activeId = 'ch87'
    await wrapper.findAll('.wk-tab').find(button => button.text() === 'AI')!.trigger('click')
    const result = await generationApi.previewGeneration({
      chapterId: 'ch87', targetWords: 3000, model: 'basic', useStyleProfile: true, dialogueDensity: 'high'
    })
    result.layers = [{
      key: 'summary', tokens: 96, content: '远距原文与前情摘要',
      items: ['ch86', 'ch85', 'ch86', 'ch87', 'ch88', 'other-book'].map(chapterId => ({
        kind: 'chapter_chunk', chapterId, bodyRev: 4, source: chapterId === 'ch85' ? 'local_phrase' : 'chapter_chunk'
      }))
    }]
    vi.spyOn(generationApi, 'previewGeneration')
      .mockResolvedValueOnce(result)
      .mockResolvedValueOnce({ ...result, tokenBudget: { ...result.tokenBudget, trimmedLayers: ['summary'] } })
    const preview = wrapper.findAll('button').find(button => button.text() === '预览提示词')!
    await preview.trigger('click')
    await flushPromises()
    expect(wrapper.get('.prompt-reference').text()).toContain('2 章的 3 段远距原文')
    const links = wrapper.findAll('.prompt-sources a')
    expect(links.map(a => a.text())).toEqual(['第 85 章 · 1 段 · 字词匹配', '第 86 章 · 2 段'])
    expect(links[0].attributes('href')).toBe('/projects/p1/write?chapter=ch85')
    expect(links[0].attributes('target')).toBe('_blank')
    expect(links[0].attributes('title')).toContain('第 4 版')
    await preview.trigger('click')
    await flushPromises()
    expect(wrapper.find('.prompt-sources').exists()).toBe(false)
    expect(wrapper.get('.prompt-reference').text()).toContain('已按预算裁剪')
    wrapper.unmount()
  })

  it('keeps legacy prompt previews usable without elastic context metadata', async () => {
    const basePreview = await generationApi.previewGeneration({
      chapterId: 'ch87', targetWords: 3000, model: 'basic', useStyleProfile: true, dialogueDensity: 'high'
    })
    const { mode, modelWindow, reservedOutput, safetyMargin, usableContext, ...legacyBudget } = basePreview.tokenBudget
    vi.spyOn(generationApi, 'previewGeneration').mockResolvedValue({
      ...basePreview,
      tokenBudget: legacyBudget,
      sections: undefined,
      contextStats: undefined,
      context_stats: undefined
    })
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:projectId/write', component: { template: '<div />' } }]
    })
    await router.push('/projects/p1/write')
    await router.isReady()
    await Promise.all([useProjectStore().load('p1'), useCodexStore().load('p1')])
    vi.spyOn(contentApi, 'getContextBudget').mockResolvedValue({ layers: [] })
    const wrapper = mount(AiSidePanel, {
      attachTo: document.body,
      props: { drafts: [], draftsLoading: false },
      global: { plugins: [pinia, router] }
    })
    await flushPromises()

    const previewButton = wrapper.findAll('button').find((button) => button.text() === '预览提示词')
    if (!previewButton) throw new Error('prompt preview button not found')
    await previewButton.trigger('click')
    await flushPromises()

    expect(wrapper.get('[role="region"]').text()).toContain('上下文用量 · 智能')
    expect(wrapper.get('[role="region"]').text()).toContain('0 / 128,000')
    wrapper.unmount()
  })

  it('blocks generation when the preflight reports a hard failure', async () => {
    const basePreview = await generationApi.previewGeneration({
      chapterId: 'ch87', targetWords: 3000, model: 'basic', useStyleProfile: true, dialogueDensity: 'high'
    })
    vi.spyOn(generationApi, 'previewGeneration').mockResolvedValue({
      ...basePreview,
      preflight: {
        ...basePreview.preflight,
        status: 'blocked',
        blocking: true,
        warningCount: 1,
        checks: [{ id: 'token_budget', status: 'blocked', message: '提示词超过模型硬预算。' }]
      }
    })
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:projectId/write', component: { template: '<div />' } }]
    })
    await router.push('/projects/p1/write')
    await router.isReady()
    await Promise.all([useProjectStore().load('p1'), useCodexStore().load('p1')])
    vi.spyOn(contentApi, 'getContextBudget').mockResolvedValue({ layers: [] })
    const wrapper = mount(AiSidePanel, {
      attachTo: document.body,
      props: { drafts: [], draftsLoading: false },
      global: { plugins: [pinia, router] }
    })
    await flushPromises()

    await wrapper.get('button[data-primary="true"]').trigger('click')
    await flushPromises()

    expect(wrapper.emitted('generate')).toBeUndefined()
    expect(wrapper.get('[role="region"]').text()).toContain('提示词超过硬预算')
    expect(wrapper.get('[role="region"]').text()).toContain('提示词超过模型硬预算')
    wrapper.unmount()
  })

  it('offers retry and downgrade actions for a failed generation', async () => {
    const { wrapper } = await mountPanel()
    await wrapper.setProps({
      generationError: '积分不足：本次最多需要 35，当前剩余 2。',
      generationErrorCode: 'INSUFFICIENT_CREDITS',
      lastGenerationOptions: {
        targetWords: 3000,
        model: 'advanced',
        useStyleProfile: true,
        dialogueDensity: 'high'
      }
    })
    const aiTab = wrapper.findAll('.wk-tab').find((button) => button.text() === 'AI')
    if (!aiTab) throw new Error('AI tab not found')
    await aiTab.trigger('click')
    expect(wrapper.get('.generation-recovery').text()).toContain('积分不足')
    const actions = wrapper.findAll('.generation-recovery-actions button')
    expect(actions.map((button) => button.text())).toEqual(['重试', '切换基础档重试', '查看已保留片段'])

    await actions[0]!.trigger('click')
    await actions[1]!.trigger('click')
    expect(wrapper.emitted('retryGeneration')).toHaveLength(1)
    expect(wrapper.emitted('downgradeGeneration')).toHaveLength(1)

    await actions[2]!.trigger('click')
    expect(wrapper.find('.wk-tab[aria-selected="true"]').text()).toContain('候选')
    wrapper.unmount()
  })

  it('切章后立即读取新计划，回到原章也不会采纳第一次读取的迟到结果', async () => {
    const plan = (id: string, targetWords: number): generationApi.LongGenerationPlan => ({
      chapterId: id, targetWords, totalSegments: 1, acceptedSegments: 0,
      segments: [{ id: id + '-' + targetWords, index: 0, status: 'pending', targetWords, revision: 0, generatedWords: 0 }]
    })
    let delayed!: (value: generationApi.LongGenerationPlan) => void
    const get = vi.spyOn(generationApi.longGenerationApi, 'getPlan')
      .mockImplementationOnce(() => new Promise(resolve => { delayed = resolve }))
      .mockImplementation(async id => plan(id, id === 'ch87' ? 6300 : 7200))
    const { wrapper, pinia } = await mountPanel()
    const store = useProjectStore(pinia)
    await wrapper.findAll('.wk-tab').find(button => button.text() === '长篇')!.trigger('click')
    store.activeId = 'ch88'
    await flushPromises()
    const target = () => wrapper.get<HTMLInputElement>('.long-generation-fields input').element.value
    expect(target()).toBe('7200')
    store.activeId = 'ch87'
    await flushPromises()
    expect(target()).toBe('6300')
    delayed(plan('ch87', 4000))
    await flushPromises()
    expect(get).toHaveBeenCalledTimes(3)
    expect(target()).toBe('6300')
    wrapper.unmount()
  })

  it.each([
    undefined,
    { mode: 'platform', estimatedReservedCredits: 1 },
    { mode: 'platform', rateId: 'invalid', estimatedReservedCredits: 1 },
    { mode: 'platform', rateId: 'a'.repeat(64), estimatedReservedCredits: -2 },
    { mode: 'platform', rateId: 'b'.repeat(64), estimatedReservedCredits: 2.5 },
    { mode: 'user_key', estimatedReservedCredits: 0 },
  ] as const)('正式作品的报价不完整或模型不匹配时禁止整章生成 %#', async billing => {
    const { wrapper } = await mountPanel()
    const initial = await generationApi.previewGeneration({
      chapterId: 'ch87', model: 'basic', useStyleProfile: true, dialogueDensity: 'mid', targetWords: 3000
    })
    vi.spyOn(generationApi, 'previewGeneration').mockResolvedValue({ ...initial, projectId: 'p1', billing })
    await wrapper.findAll('.wk-tab').find(button => button.text() === 'AI')!.trigger('click')
    await wrapper.get('.assistant-generation button[data-primary="true"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('未能核对本章模型和费用')
    expect(wrapper.emitted('generate')).toBeUndefined()
    wrapper.unmount()
  })

  it('排队失败会暂停连续生成，切章前的失败不会污染当前面板', async () => {
    vi.spyOn(generationApi.longGenerationApi, 'getPlan').mockImplementation(async chapterId => ({
      chapterId, totalSegments: 1, acceptedSegments: 0, segments: [
        { id: chapterId + '-1', index: 0, targetWords: 2500, status: 'pending' as const, revision: 0, generatedWords: 0 }
      ]
    }))
    let rejectOld!: (reason: Error) => void
    const queue = vi.spyOn(generationApi.longGenerationApi, 'queueSegment')
      .mockImplementationOnce(() => new Promise((_, reject) => { rejectOld = reject }))
      .mockRejectedValueOnce(new Error('模型配置已变更'))
    const { wrapper, pinia } = await mountPanel()
    await wrapper.findAll('.wk-tab').find(button => button.text() === '长篇')!.trigger('click')
    await flushPromises()
    const start = () => wrapper.findAll('.long-generation-actions button').find(button => button.text() === '连续生成剩余')!
    await start().trigger('click')
    await flushPromises()
    useProjectStore(pinia).activeId = 'ch88'
    await flushPromises()
    expect(start().attributes('disabled')).toBeUndefined()
    rejectOld(new Error('旧章节失败'))
    await flushPromises()
    expect(wrapper.text()).not.toContain('旧章节失败')
    await start().trigger('click')
    await flushPromises()
    expect(queue.mock.calls.map(call => call[0])).toEqual(['ch87-1', 'ch88-1'])
    expect(wrapper.text()).not.toContain('连续生成已开启')
    expect(wrapper.text()).toContain('模型配置已变更')
    wrapper.unmount()
  })

  it('can queue long-generation segments continuously without bypassing review', async () => {
    const plan = {
      chapterId: 'ch87',
      projectId: 'p1',
      targetWords: 4800,
      segmentWords: 2400,
      totalSegments: 2,
      acceptedSegments: 0,
      nextSegment: 0,
      segments: [
        { id: 'segment-1', index: 0, targetWords: 2400, status: 'pending' as const, revision: 0, generatedWords: 0 },
        { id: 'segment-2', index: 1, targetWords: 2400, status: 'pending' as const, revision: 0, generatedWords: 0 }
      ]
    }
    const getPlan = vi.spyOn(generationApi.longGenerationApi, 'getPlan').mockResolvedValue(plan)
    const queueSegment = vi.spyOn(generationApi.longGenerationApi, 'queueSegment').mockResolvedValue({
      ...plan.segments[0], status: 'running', leaseOwner: 'test-owner'
    })
    const { wrapper } = await mountPanel()
    const longTab = wrapper.findAll('.wk-tab').find((button) => button.text() === '长篇')
    if (!longTab) throw new Error('long-generation tab not found')
    await longTab.trigger('click')
    await flushPromises()

    expect(getPlan).toHaveBeenCalledWith('ch87')
    await wrapper.get('.prose-controls select').setValue('high')
    await wrapper.get('.prose-style input').setValue(false)
    await wrapper.get('.prose-instruction textarea').setValue(' 敌人只通过电台说话。 ')
    const autoButton = wrapper.findAll('.long-generation-actions button').find((button) => button.text() === '连续生成剩余')
    if (!autoButton) throw new Error('continuous generation button not found')
    await autoButton.trigger('click')
    await flushPromises()

    expect(queueSegment).toHaveBeenCalledWith('segment-1', expect.objectContaining({
      expectedProvider: { source: 'platform', configId: null },
      contextMode: 'smart', dialogueDensity: 'high', useStyleProfile: false, instruction: '敌人只通过电台说话。'
    }))
    expect(wrapper.get<HTMLTextAreaElement>('.prose-instruction textarea').element.disabled).toBe(true)
    expect(wrapper.text()).toContain('连续生成已开启')
    expect(wrapper.text()).toContain('合并已完成段落')
    wrapper.unmount()
  })

  it('连续生成沿用首段费率，下一段变价未排队时停止自动下发', async () => {
    const segments = ['one', 'two'].map((id, index) => ({
      id, index, targetWords: 1200, status: 'pending' as const, revision: 0, generatedWords: 0
    }))
    const plan = { chapterId: 'ch87', totalSegments: 2, segments }
    const rateId = 'f'.repeat(64)
    vi.spyOn(generationApi.longGenerationApi, 'getPlan').mockResolvedValueOnce(plan)
      .mockResolvedValue({ ...plan, segments: [{ ...segments[0], status: 'ready' }, segments[1]] })
    const queue = vi.spyOn(generationApi.longGenerationApi, 'queueSegment')
      .mockResolvedValueOnce({ ...segments[0], status: 'running', rateId })
      .mockRejectedValue(new ApiError(409, JSON.stringify({ detail: { code: 'GENERATION_QUOTE_CHANGED' } })))
    const { wrapper } = await mountPanel()
    await wrapper.findAll('.wk-tab').find(button => button.text() === '长篇')!.trigger('click')
    await flushPromises()
    await wrapper.findAll('.long-generation-actions button').find(button => button.text() === '连续生成剩余')!.trigger('click')
    await flushPromises()
    expect(queue.mock.calls[0][1]?.expectedRateId).toBeUndefined()
    expect(wrapper.get('.long-generation-fields select').attributes('disabled')).toBeDefined()
    const refresh = () => wrapper.get('[aria-label="刷新长篇计划"]').trigger('click')
    await refresh()
    await flushPromises()
    expect(queue).toHaveBeenCalledWith('two', expect.objectContaining({ expectedRateId: rateId }))
    expect(wrapper.text()).toContain('平台费率已变化，已暂停连续生成')
    expect(wrapper.text()).not.toContain('连续生成已开启')
    await refresh()
    await flushPromises()
    expect(queue).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })

  it.each(['按计划', '版本变化', '新增段落', '取消', '换章'] as const)('连续生成只复用本次同意的分段与积分上限，%s', async scenario => {
    const segments = ['one', 'two'].map((id, index) => ({
      id, index, targetWords: 1200, status: 'pending' as const, revision: index + 1, generatedWords: 0
    }))
    const plan = { chapterId: 'ch87', totalSegments: 2, segments }
    const rateId = 'a'.repeat(64)
    const quote = vi.spyOn(generationApi.generationCostApi, 'estimate').mockResolvedValue({
      chapterId: 'ch87', segmentId: 'one', revision: 1, modelId: 'novel', targetWords: 1200,
      promptTokens: 800, reservedOutput: 2400, provider: { source: 'platform', configId: null },
      billing: { mode: 'platform', rateId, estimatedReservedCredits: 16 }
    })
    vi.spyOn(generationApi.longGenerationApi, 'getPlan').mockResolvedValueOnce(plan)
      .mockResolvedValue({ ...plan, segments: [{ ...segments[0], status: 'ready' },
        { ...segments[1], id: scenario === '新增段落' ? 'new' : 'two', revision: scenario === '版本变化' ? 3 : 2 }] })
    const queue = vi.spyOn(generationApi.longGenerationApi, 'queueSegment')
      .mockResolvedValueOnce({ ...segments[0], status: 'running', rateId })
      .mockResolvedValueOnce({ ...segments[1], status: 'running', rateId })
    const { wrapper, pinia } = await mountPanel()
    await wrapper.findAll('.wk-tab').find(button => button.text() === '长篇')!.trigger('click')
    await flushPromises()
    await wrapper.findAll('.long-generation-actions button').find(button => button.text() === '连续生成剩余')!.trigger('click')
    await flushPromises()
    expect(quote.mock.calls[0][3]).toBe('one')
    expect(queue).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('连续生成已开启')
    const actions = wrapper.get('.long-generation-actions').text()
    expect(actions).toContain('待确认费用')
    expect(actions).not.toContain('排队中')
    expect(actions).not.toContain('暂停连续生成')
    await wrapper.get('dialog input').setValue('24')
    expect(wrapper.get('dialog').text()).toContain('本轮最多 48 积分')
    if (scenario === '换章' || scenario === '取消') {
      if (scenario === '换章') useProjectStore(pinia).activeId = 'ch88'
      else await wrapper.get('dialog button').trigger('click')
      await flushPromises()
      expect(wrapper.find('dialog').exists()).toBe(false)
      expect(queue).not.toHaveBeenCalled()
      wrapper.unmount()
      return
    }
    await wrapper.get('dialog [data-primary]').trigger('click')
    await flushPromises()
    await wrapper.get('[aria-label="刷新长篇计划"]').trigger('click')
    await flushPromises()
    expect(quote).toHaveBeenCalledTimes(1)
    expect(queue).toHaveBeenCalledTimes(scenario === '按计划' ? 2 : 1)
    for (const [i, [id, options]] of queue.mock.calls.entries()) {
      expect(id).toBe(segments[i].id)
      expect(options).toMatchObject({
        expectedRateId: rateId, expectedRevision: i + 1,
        expectedBilling: { mode: 'platform', rateId, estimatedReservedCredits: 24 }
      })
    }
    if (scenario !== '按计划') expect(wrapper.text()).toContain('已暂停连续生成')
    wrapper.unmount()
  })

  it('offers a fenced rewrite when a failed long segment is already over length', async () => {
    const failed = {
      id: 'segment-overflow', index: 0, targetWords: 12000, status: 'failed' as const,
      revision: 4, generatedWords: 20172, contentHash: 'a'.repeat(64), errorCode: 'validation_failed',
      validation: { checks: [{ id: 'length', ok: false, actual: 20172, target: 12000 }] }
    }
    vi.spyOn(generationApi.longGenerationApi, 'getPlan').mockResolvedValue({
      chapterId: 'ch87', totalSegments: 1, acceptedSegments: 0, segments: [failed]
    })
    const reset = vi.spyOn(generationApi.longGenerationApi, 'resetSegment').mockResolvedValue({
      ...failed, status: 'pending', revision: 5, generatedWords: 0
    })
    const confirm = vi.fn(() => true)
    ;(window as unknown as { confirm: typeof confirm }).confirm = confirm
    const { wrapper } = await mountPanel()
    const longTab = wrapper.findAll('.wk-tab').find((button) => button.text() === '长篇')
    if (!longTab) throw new Error('long-generation tab not found')
    await longTab.trigger('click')
    await flushPromises()
    const retry = wrapper.findAll('.long-generation-actions button').find((button) => button.text() === '重试当前段')
    expect(retry?.attributes('disabled')).toBeDefined()
    expect(wrapper.find('.long-generation-actions').text()).not.toContain('更新计划')
    expect(wrapper.get('.long-generation-fields input').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('失败段已保存文字')
    const rewrite = wrapper.findAll('.long-generation-actions button').find((button) => button.text() === '清空并重写')
    if (!rewrite) throw new Error('rewrite button not found')
    await rewrite.trigger('click')
    await flushPromises()
    expect(confirm).toHaveBeenCalledOnce()
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('不会自动生成'))
    expect(reset).toHaveBeenCalledWith(failed)
    wrapper.unmount()
  })

  it('checks the saved manuscript on demand, quotes the sources and invalidates changed outlines', async () => {
    const { wrapper } = await mountPanel()
    const chapter = useProjectStore().active!
    const check = vi.spyOn(manuscriptApi, 'review').mockResolvedValue({
      chapterId: chapter.id, bodyRev: chapter.rev ?? 2, handoffState: 'failed',
      extractState: 'succeeded', summaryState: 'failed', scanState: 'pending',
      checks: [
        { id: 'continuity.age.body.1', checkType: 'input', sourceType: 'continuity',
          sourceId: 'ch12', label: '年龄', status: 'attention', severity: 'warning', message: '请核对年龄。',
          expected: [], evidence: [], sourceRefs: [
            { source: 'body', chapterId: 'ch12', chapterIndex: 12, sourceAnchor: 'P4', bodyRev: 3,
              quote: '<b>今年满二十</b>' }
          ]
        },
        { id: 'outline.1', checkType: 'requirement', sourceType: 'outline', sourceId: chapter.id,
          label: '细纲 1', status: 'author_review', severity: 'info', message: '', matchLevel: 'partial',
          expected: ['接过来信'], evidence: ['第 2 段 · 她接过信封。'] }
      ]
    })
    wrapper.vm.openTab('ai')
    await flushPromises()
    expect(check).not.toHaveBeenCalled()
    await wrapper.get('.manuscript-check button').trigger('click')
    await flushPromises()
    const panel = wrapper.get('.manuscript-check')
    expect(check).toHaveBeenCalledWith(chapter.id, expect.any(AbortSignal))
    expect(panel.text()).toContain('摘要失败')
    expect(panel.text()).toContain('第 12 章 · 第 5 段 · 第 3 版')
    expect(panel.get('blockquote a').attributes('href')).toContain('chapter=ch12')
    expect(panel.get('blockquote a').attributes('href')).toContain('sourceParagraph=5')
    expect(panel.get('blockquote a').attributes('href')).toContain('sourceRev=3')
    expect(panel.text()).toContain('部分命中')
    expect(panel.text()).toContain('她接过信封')
    expect(panel.find('blockquote b').exists()).toBe(false)
    chapter.outline = ['新的章纲']
    await flushPromises()
    expect(panel.text()).not.toContain('她接过信封')
    check.mockResolvedValueOnce({ chapterId: 'other', bodyRev: 90, checks: [], handoffState: 'none',
      extractState: null, summaryState: null, scanState: null })
    await panel.get('button').trigger('click')
    await flushPromises()
    expect(panel.text()).toContain('请同步后再核对')
    check.mockRejectedValueOnce(new ApiError(422, 'internal'))
    await panel.get('button').trigger('click')
    await flushPromises()
    expect(panel.text()).toContain('请先保存本章正文')
    wrapper.unmount()
  })

  it.each(['保存', '只读', '改纲', '冲突', '切章'] as const)('按版本核对每条细纲，保留字面证据并防止旧状态覆盖 · %s', async scenario => {
    const { wrapper } = await mountPanel()
    const chapter = useProjectStore().active!
    const prior = { editable: scenario !== '只读', version: 2, basis: 'c'.repeat(64), items: { '1': 'missing' as const } }
    vi.spyOn(manuscriptApi, 'review').mockResolvedValue({
      chapterId: chapter.id, bodyRev: chapter.rev ?? 2, outlineRevision: chapter.outlineRevision ?? 0,
      decisions: prior, handoffState: 'none', extractState: null, summaryState: null, scanState: null,
      checks: [{ id: 'outline.1', checkType: 'requirement', sourceType: 'outline', sourceId: chapter.id,
        label: '细纲 1', status: 'author_review', severity: 'info', message: '', matchLevel: 'partial',
        outlineOrder: 1, expected: ['接过来信'], evidence: ['第 2 段 · 她接过信封。'] }]
    })
    const save = vi.spyOn(manuscriptApi, 'decide').mockResolvedValue({ ...prior, version: 3, items: { '1': 'replanned' } })
    if (scenario === '冲突') save.mockRejectedValueOnce(new ApiError(409, 'private info'))
    if (scenario === '切章') save.mockImplementationOnce(() => new Promise(() => {}))
    wrapper.vm.openTab('ai')
    await flushPromises()
    await wrapper.get('.manuscript-check button').trigger('click')
    await flushPromises()
    const panel = wrapper.get('.manuscript-check')
    expect(panel.text()).toContain('人工已核对 1 / 1')
    if (scenario === '只读') {
      expect(panel.find('select').exists()).toBe(false)
      expect(panel.text()).toContain('人工判断 · 漏写')
      expect(save).not.toHaveBeenCalled()
    } else if (scenario === '改纲') {
      chapter.outlineRevision = (chapter.outlineRevision ?? 0) + 1
      await flushPromises()
      expect(panel.find('select').exists()).toBe(false)
      expect(save).not.toHaveBeenCalled()
    } else {
      expect(panel.get<HTMLSelectElement>('select').element.value).toBe('missing')
      await panel.get('select').setValue('replanned')
      await flushPromises()
      expect(save).toHaveBeenCalledWith(chapter.id, prior, 1, 'replanned', expect.any(AbortSignal))
      if (scenario === '切章') {
        useProjectStore().activeId = 'ch88'
        await flushPromises()
        expect(save.mock.calls[0][4]?.aborted).toBe(true)
      } else if (scenario === '冲突') {
        expect(panel.get('[role=alert]').text()).toContain('请重新核对')
        expect(panel.text()).not.toContain('private info')
        expect(panel.find('select').exists()).toBe(false)
      } else {
        expect(panel.text()).toContain('原章纲未变')
        expect(panel.text()).toContain('部分命中')
        expect(panel.get<HTMLSelectElement>('select').element.value).toBe('replanned')
        expect(panel.get('.decision a').attributes('href')).toContain('chapter=' + chapter.id)
      }
    }
    wrapper.unmount()
  })

  it('cancels a pending manuscript check after a switch without displaying the old chapter', async () => {
    const { wrapper } = await mountPanel()
    const check = vi.spyOn(manuscriptApi, 'review').mockImplementation(() => new Promise(() => {}))
    wrapper.vm.openTab('ai')
    await flushPromises()
    await wrapper.get('.manuscript-check button').trigger('click')
    const store = useProjectStore()
    const signal = check.mock.calls[0][1]!
    store.activeId = store.chapters.find(item => item.id !== store.activeId)!.id
    await flushPromises()
    expect(signal.aborted).toBe(true)
    expect(wrapper.text()).not.toContain('正在核对…')
    wrapper.unmount()
  })

  it('uses the optional length limit in preview and can undo only the proposed tail', async () => {
    const { wrapper } = await mountPanel()
    wrapper.vm.openTab('ai')
    await flushPromises()
    const preview = vi.spyOn(generationApi, 'previewGeneration')
    const lengthOption = wrapper.get('.length-toggle input')
    expect((lengthOption.element as HTMLInputElement).checked).toBe(false)
    await lengthOption.setValue(true)
    await wrapper.findAll('button').find(button => button.text() === '预览提示词')!.trigger('click')
    await flushPromises()
    expect(preview.mock.calls[0][0]).toMatchObject({ stopAtParagraph: true, targetWords: 3000 })
    const detail: GenerationDraftDetail = {
      id: 'long-candidate', runId: 'test', projectId: 'p1', chapterId: 'ch87', kind: 'chapter',
      status: 'ready', generatedWords: 300, excerpt: '', requestSummary: {}, errorCode: null,
      createdAt: '2026-09-07T10:00:00Z', updatedAt: '2026-09-07T10:00:00Z', acceptedAt: null,
      reviewVersion: 3, review: { total: 3, accepted: 1, pending: 1, rejected: 1 }, content: '结尾。\n原来拒绝的。\n超出的。',
      segments: [
        { id: 'p1', text: '结尾。', decision: 'accepted' },
        { id: 'p2', text: '原来拒绝的。', decision: 'rejected' },
        { id: 'p3', text: '超出的。', decision: 'pending' }
      ],
      length: { target: 200, words: 290, lower: 180, upper: 220, state: 'long', paragraphStop: false,
        suggestion: { throughId: 'p1', throughParagraph: 1, words: 200, ending: '结尾。', remaining: 1 } }
    }
    vi.spyOn(generationDraftApi, 'get').mockResolvedValue(detail)
    const review = vi.spyOn(generationDraftApi, 'review')
      .mockResolvedValueOnce({ ...detail, reviewVersion: 4,
        length: { ...detail.length!, words: 200, state: 'within', suggestion: undefined } })
      .mockResolvedValueOnce({ ...detail, reviewVersion: 5 })
    await wrapper.setProps({ drafts: [detail] })
    await wrapper.vm.openDraft(detail)
    await flushPromises()
    expect(wrapper.get('.draft-length').text()).toContain('结尾。')
    await wrapper.get('.draft-length button').trigger('click')
    await flushPromises()
    expect(review).toHaveBeenCalledWith(detail.id, ['p3'], 'rejected', 3)
    expect(wrapper.get('.draft-length').text()).toContain('撤销本次分段')
    await wrapper.get('.draft-length button').trigger('click')
    await flushPromises()
    expect(review).toHaveBeenLastCalledWith(detail.id, ['p3'], 'pending', 4)
    expect(wrapper.emitted('insertDraft')).toBeUndefined()
    wrapper.unmount()
  })

  it('persists paragraph decisions and inserts only accepted draft text', async () => {
    const summary: GenerationDraftSummary = {
      id: 'draft-review', runId: 'run-review', projectId: 'p1', chapterId: 'ch87', kind: 'chapter',
      status: 'ready', generatedWords: 4, excerpt: '甲。乙。', requestSummary: {}, errorCode: null,
      createdAt: '2026-09-07T10:00:00Z', updatedAt: '2026-09-07T10:00:00Z', acceptedAt: null,
      reviewVersion: 0, review: { total: 2, pending: 2, accepted: 0, rejected: 0 }
    }
    let detail: GenerationDraftDetail = {
      ...summary,
      content: '甲。\n乙。',
      coverage: {
        stage: 'draft', blocking: false, status: 'needs_attention',
        summary: { total: 2, confirmed: 0, attention: 2, message: '2 项需要作者复核' },
        checks: [
          { id: 'outline.first', checkType: 'requirement', sourceType: 'outline', sourceId: 'ch87',
            label: '细纲 1', status: 'evidence_found', severity: 'info', message: '', matchLevel: 'supported',
            expected: ['第二段'], paragraphNumbers: [2], evidence: ['第 2 段 · 乙。'] },
          {
            id: 'quality.procedural_density', checkType: 'quality', sourceType: 'quality', sourceId: null,
            label: '戏剧张力', status: 'author_review', severity: 'warning',
            message: '流程说明可能挤占故事篇幅。', expected: [], evidence: ['每千字流程词约 22.0 次']
          },
          {
            id: 'quality.report_ending', checkType: 'quality', sourceType: 'quality', sourceId: null,
            label: '章末钩子', status: 'author_review', severity: 'warning',
            message: '章末可能没有落在人物行动上。', expected: [], evidence: []
          },
          {
            id: 'scene', checkType: 'input', sourceType: 'scene', sourceId: null,
            label: '未创建场景', status: 'attention', severity: 'warning',
            message: '回退到章纲节点。', expected: [], evidence: []
          }
        ]
      },
      segments: [
        { id: 'p1', text: '甲。', decision: 'pending' },
        { id: 'p2', text: '乙。', decision: 'pending' }
      ]
    }
    vi.spyOn(generationDraftApi, 'get').mockImplementation(async () => detail)
    const review = vi.spyOn(generationDraftApi, 'review').mockImplementation(async (_id, segmentIds, decision) => {
      const segments = detail.segments.map((segment) => segmentIds.includes(segment.id) ? { ...segment, decision } : segment)
      detail = {
        ...detail,
        segments,
        reviewVersion: detail.reviewVersion + 1,
        review: {
          total: segments.length,
          pending: segments.filter((segment) => segment.decision === 'pending').length,
          accepted: segments.filter((segment) => segment.decision === 'accepted').length,
          rejected: segments.filter((segment) => segment.decision === 'rejected').length
        }
      }
      return detail
    })
    const { wrapper } = await mountPanel()
    await wrapper.setProps({ drafts: [summary] })
    const draftsTab = wrapper.findAll('.wk-tab').find((button) => button.text().includes('候选'))
    if (!draftsTab) throw new Error('draft tab not found')
    await draftsTab.trigger('click')
    await wrapper.get('.draft-row').trigger('click')
    await flushPromises()

    expect(wrapper.get('.draft-quality').text()).toContain('2 项需复核')
    expect(wrapper.get('.draft-quality').text()).toContain('戏剧张力')
    expect(wrapper.get('.draft-quality').text()).toContain('每千字流程词约 22.0 次')
    expect(wrapper.get('.draft-quality').text()).toContain('章末钩子')
    expect(wrapper.get('.evidence-checks').text()).toContain('按生成时章纲核对')
    await wrapper.get('.evidence-checks blockquote button').trigger('click')
    await flushPromises()
    expect(document.activeElement?.getAttribute('data-segment-id')).toBe('p2')

    const firstAccept = wrapper.findAll('.draft-segment')[0]!.findAll('button').find((button) => button.text() === '接受')
    if (!firstAccept) throw new Error('accept paragraph button not found')
    await firstAccept.trigger('click')
    await flushPromises()
    expect(wrapper.get('.draft-review-tools').text()).toContain('拒绝待定')
    await wrapper.get('.draft-review-tools input').setValue(true)
    expect(wrapper.findAll('.draft-segment')).toHaveLength(1)
    expect(wrapper.get('.draft-segment').text()).toContain('乙。')
    await wrapper.get('.draft-review-tools input').setValue(false)
    const secondReject = wrapper.findAll('.draft-segment')[1]!.findAll('button').find((button) => button.text() === '拒绝')
    if (!secondReject) throw new Error('reject paragraph button not found')
    await secondReject.trigger('click')
    await flushPromises()

    expect(review.mock.calls.map((call) => call.slice(1))).toEqual([
      [['p1'], 'accepted', 0],
      [['p2'], 'rejected', 1]
    ])
    expect(wrapper.text()).toContain('1 接受 / 1 拒绝 / 0 待定')
    const insert = wrapper.findAll('.draft-actions button').find((button) => button.text() === '采纳到正文')
    if (!insert) throw new Error('insert reviewed draft button not found')
    await insert.trigger('click')
    expect(wrapper.emitted('insertDraft')?.[0]?.[0]).toMatchObject({ content: '甲。' })
    wrapper.unmount()
  })

  it('chunks bulk paragraph review requests for long candidates', async () => {
    const segments = Array.from({ length: 401 }, (_, index) => ({
      id: `long-p${index}`,
      text: `段落 ${index}。`,
      decision: 'pending' as const
    }))
    const summary: GenerationDraftSummary = {
      id: 'draft-long-review', runId: 'run-long-review', projectId: 'p1', chapterId: 'ch87', kind: 'chapter',
      status: 'ready', generatedWords: 12000, excerpt: '长篇候选', requestSummary: {}, errorCode: null,
      createdAt: '2026-09-07T10:00:00Z', updatedAt: '2026-09-07T10:00:00Z', acceptedAt: null,
      reviewVersion: 0, review: { total: segments.length, pending: segments.length, accepted: 0, rejected: 0 }
    }
    let detail = {
      ...summary,
      content: segments.map((segment) => segment.text).join('\n'),
      segments
    } as unknown as GenerationDraftDetail
    vi.spyOn(generationDraftApi, 'get').mockResolvedValue(detail)
    const review = vi.spyOn(generationDraftApi, 'review').mockImplementation(async (_id, ids, decision, baseVersion) => {
      detail = {
        ...detail,
        reviewVersion: baseVersion + 1,
        segments: detail.segments.map((segment) => ids.includes(segment.id) ? { ...segment, decision } : segment),
        review: {
          ...detail.review,
          pending: detail.segments.filter((segment) => !ids.includes(segment.id) && segment.decision === 'pending').length,
          accepted: detail.segments.filter((segment) => ids.includes(segment.id) || segment.decision === 'accepted').length
        }
      }
      return detail
    })
    const { wrapper } = await mountPanel()
    await wrapper.setProps({ drafts: [summary] })
    const draftsTab = wrapper.findAll('.wk-tab').find((button) => button.text().includes('候选'))
    if (!draftsTab) throw new Error('draft tab not found')
    await draftsTab.trigger('click')
    await wrapper.get('.draft-row').trigger('click')
    await flushPromises()

    await wrapper.get('.draft-review-tools button').trigger('click')
    await flushPromises()

    expect(review).toHaveBeenCalledTimes(2)
    expect(review.mock.calls.map((call) => [call[1].length, call[3]])).toEqual([[400, 0], [1, 1]])
    expect(wrapper.get('.draft-actions button[data-primary="true"]').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })

  it('turns the mobile panel into persistent private quick notes', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:projectId/write', component: { template: '<div />' } }]
    })
    await router.push('/projects/p1/write')
    await router.isReady()
    await Promise.all([useProjectStore().load('p1'), useCodexStore().load('p1')])
    const existing: ProjectNote = {
      id: 'pn-1', projectId: 'p1', chapterId: 'ch87', chapterIndex: 87,
      chapterTitle: '断刃', content: '让老周头先认出剑穗。', createdAt: '2026-09-07T10:00:00Z'
    }
    vi.spyOn(contentApi, 'getContextBudget').mockResolvedValue({ layers: [] })
    vi.spyOn(contentApi, 'listProjectNotes').mockResolvedValue([existing])
    const create = vi.spyOn(contentApi, 'createProjectNote').mockResolvedValue({
      ...existing, id: 'pn-2', content: '雨停后再揭示玄铁令。'
    })
    const remove = vi.spyOn(contentApi, 'deleteProjectNote').mockResolvedValue()
    const wrapper = mount(AiSidePanel, {
      attachTo: document.body,
      props: { drafts: [], draftsLoading: false, mobileReadOnly: true },
      global: { plugins: [pinia, router] }
    })
    await flushPromises()

    expect(wrapper.findAll('.wk-tab').map((button) => button.text())).toEqual(['笔记', '候选'])
    expect(wrapper.get('.quick-note-list').text()).toContain('让老周头先认出剑穗。')
    await wrapper.get('.quick-note-form textarea').setValue('雨停后再揭示玄铁令。')
    await wrapper.get('.quick-note-form').trigger('submit')
    await flushPromises()
    expect(create).toHaveBeenCalledWith('p1', '雨停后再揭示玄铁令。', useProjectStore().activeId)
    expect(wrapper.get('.quick-note-list').text()).toContain('雨停后再揭示玄铁令。')

    await wrapper.findAll('.quick-note-row footer button')[1]!.trigger('click')
    await flushPromises()
    expect(remove).toHaveBeenCalledWith('p1', 'pn-1')
    wrapper.unmount()
  })

  it('does not let notes from a previous project replace the active project list', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:projectId/write', component: { template: '<div />' } }]
    })
    await router.push('/projects/p1/write')
    await router.isReady()
    const project = useProjectStore()
    await Promise.all([project.load('p1'), useCodexStore().load('p1')])
    let resolveP1!: (value: ProjectNote[]) => void
    let resolveP2!: (value: ProjectNote[]) => void
    vi.spyOn(contentApi, 'getContextBudget').mockResolvedValue({ layers: [] })
    vi.spyOn(contentApi, 'listProjectNotes').mockImplementation((projectId) => new Promise((resolve) => {
      if (projectId === 'p1') resolveP1 = resolve
      else resolveP2 = resolve
    }))
    const wrapper = mount(AiSidePanel, {
      attachTo: document.body,
      props: { drafts: [], draftsLoading: false, mobileReadOnly: true },
      global: { plugins: [pinia, router] }
    })
    await Promise.resolve()

    await project.load('p2')
    await Promise.resolve()
    resolveP2([{ id: 'pn-p2', projectId: 'p2', content: '新作品的速记', createdAt: '2026-09-07T10:00:00Z' }])
    await flushPromises()
    expect(wrapper.get('.quick-note-list').text()).toContain('新作品的速记')

    resolveP1([{ id: 'pn-p1', projectId: 'p1', content: '不应覆盖当前作品', createdAt: '2026-09-07T09:00:00Z' }])
    await flushPromises()
    expect(wrapper.get('.quick-note-list').text()).toContain('新作品的速记')
    expect(wrapper.get('.quick-note-list').text()).not.toContain('不应覆盖当前作品')
    wrapper.unmount()
  })
})
