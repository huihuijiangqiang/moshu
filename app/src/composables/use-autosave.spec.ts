import { defineComponent, h, nextTick, ref } from 'vue'
import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { get as idbGet, update as idbUpdate } from 'idb-keyval'
import { BodyConflictError, contentApi } from '@/api/content'
import { useAutosave } from './use-autosave'
import * as session from '@/api/session'

vi.mock('idb-keyval', () => ({ get: vi.fn(), update: vi.fn() }))
const local = new Map<IDBValidKey, unknown>()

describe('useAutosave', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.clearAllMocks()
    local.clear()
    vi.mocked(idbGet).mockImplementation(async key => local.get(key))
    vi.mocked(idbUpdate).mockImplementation(async (key, updater) => {
      local.set(key, updater(local.get(key)))
    })
  })
  afterEach(() => {
    vi.restoreAllMocks()
    vi.useRealTimers()
  })

  function setup() {
    const chapterId = ref<string | null>('ch-1')
    const html = ref('')
    let autosave!: ReturnType<typeof useAutosave>
    const wrapper = mount(defineComponent({
      setup() {
        autosave = useAutosave(chapterId, html, 10)
        return () => h('div')
      }
    }))
    return { chapterId, html, autosave, wrapper }
  }

  it('treats hydrated server content as clean and saves the first user edit', async () => {
    const save = vi.spyOn(contentApi, 'saveChapter').mockResolvedValue({ rev: 1 })
    const { html, autosave, wrapper } = setup()

    autosave.markClean('ch-1', '<p>server</p>')
    html.value = '<p>server</p>'
    await nextTick()
    await vi.runAllTimersAsync()
    expect(save).not.toHaveBeenCalled()
    expect(autosave.state.value).toBe('idle')

    html.value = '<p>edited</p>'
    await nextTick()
    await vi.runAllTimersAsync()
    expect(save).toHaveBeenCalledWith('ch-1', { content: '<p>edited</p>' })
    expect(autosave.state.value).toBe('saved')
    expect(local.get('draft:ch-1')).toBeUndefined()
    wrapper.unmount()
  })

  it('cancels a queued edit when undo reaches the saved body', async () => {
    const save = vi.spyOn(contentApi, 'saveChapter').mockResolvedValue({ rev: 1 })
    const { html, autosave, wrapper } = setup()
    autosave.markClean('ch-1', '<p>原文</p>')
    html.value = '<p>临时改动</p>'
    await nextTick()
    html.value = '<p>原文</p>'
    await nextTick()
    await vi.runAllTimersAsync()
    expect(save).not.toHaveBeenCalled()
    expect(local.get('draft:ch-1')).toBeUndefined()
    expect(autosave.state.value).toBe('idle')
    wrapper.unmount()
  })

  it('flushAll waits for in-flight changes and then persists an undo', async () => {
    let release!: (value: { rev: number }) => void
    const save = vi.spyOn(contentApi, 'saveChapter').mockImplementationOnce(
      () => new Promise(resolve => { release = resolve })
    ).mockResolvedValue({ rev: 3 })
    const { html, autosave, wrapper } = setup()
    autosave.markClean('ch-1', '<p>原文</p>')
    html.value = '<p>临时改动</p>'
    await nextTick()
    await vi.advanceTimersByTimeAsync(11)
    html.value = '<p>原文</p>'
    await nextTick()
    const saved = autosave.flushAll()
    release({ rev: 2 })
    expect(await saved).toBe(true)
    expect(save).toHaveBeenNthCalledWith(2, 'ch-1', { content: '<p>原文</p>' })
    expect(autosave.savedRevision.value?.rev).toBe(3)
    wrapper.unmount()
  })

  it('忽略撤销后空段落的编号变化，同时允许删除正文和保留空行', async () => {
    const save = vi.spyOn(contentApi, 'saveChapter').mockResolvedValue({ rev: 1 })
    const { html, autosave, wrapper } = setup()
    const blank = '<p data-paragraph-id="p-4e2158e5-1097-4841-a583-9eab188f8933"></p>'
    vi.mocked(idbGet).mockResolvedValueOnce({ html: blank, at: 10 })
    await autosave.prepareChapter('ch-1', '')
    expect(autosave.recoveryDraft.value).toBeNull()
    html.value = '<p>临时文字</p>'
    await nextTick()
    html.value = blank
    await nextTick()
    await vi.runAllTimersAsync()
    expect(save).not.toHaveBeenCalled()
    html.value = blank + '<p></p>'
    await nextTick()
    await autosave.flushAll()
    expect(save).toHaveBeenCalledTimes(1)
    autosave.markClean('ch-1', '<p>旧稿</p>')
    html.value = blank
    await nextTick()
    await autosave.flushAll()
    expect(save).toHaveBeenLastCalledWith('ch-1', { content: blank })
    expect(save).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })

  it('keeps local drafts scoped to the author and does not upload after switching accounts', async () => {
    const user = vi.spyOn(session, 'getSessionUser').mockReturnValue({ id: 'alice', name: 'A', email: null, plan: 'free' })
    const save = vi.spyOn(contentApi, 'saveChapter').mockResolvedValue({ rev: 1 })
    const { html, autosave, wrapper } = setup()
    await autosave.prepareChapter('ch-1', '')
    expect(idbGet).toHaveBeenCalledWith('draft:alice:ch-1')
    html.value = '<p>本地未发布内容</p>'
    await nextTick()
    expect(local.get('draft:alice:ch-1')).toMatchObject({ copies: [{ html: html.value }] })
    user.mockReturnValue({ id: 'bob', name: 'B', email: null, plan: 'free' })
    await vi.runAllTimersAsync()
    expect(save).not.toHaveBeenCalled()
    expect(autosave.state.value).toBe('error')
    wrapper.unmount()
  })

  it('keeps a pending draft bound to the chapter where it was edited', async () => {
    const save = vi.spyOn(contentApi, 'saveChapter').mockResolvedValue({ rev: 1 })
    const { chapterId, html, autosave, wrapper } = setup()

    autosave.markClean('ch-1', '<p>one</p>')
    html.value = '<p>one edited</p>'
    await nextTick()
    chapterId.value = 'ch-2'
    autosave.markClean('ch-2', '<p>two</p>')
    html.value = '<p>two</p>'
    await nextTick()
    await vi.runAllTimersAsync()

    expect(save).toHaveBeenCalledTimes(1)
    expect(save).toHaveBeenCalledWith('ch-1', { content: '<p>one edited</p>' })
    wrapper.unmount()
  })

  it('queues edits from multiple chapters instead of replacing the older draft', async () => {
    const save = vi.spyOn(contentApi, 'saveChapter').mockResolvedValue({ rev: 1 })
    const { chapterId, html, autosave, wrapper } = setup()

    autosave.markClean('ch-1', '<p>one</p>')
    html.value = '<p>one edited</p>'
    await nextTick()
    chapterId.value = 'ch-2'
    autosave.markClean('ch-2', '<p>two</p>')
    html.value = '<p>two edited</p>'
    await nextTick()
    await vi.runAllTimersAsync()

    expect(save).toHaveBeenNthCalledWith(1, 'ch-1', { content: '<p>one edited</p>' })
    expect(save).toHaveBeenNthCalledWith(2, 'ch-2', { content: '<p>two edited</p>' })
    wrapper.unmount()
  })

  it('flushes every queued chapter before a project-wide operation', async () => {
    const save = vi.spyOn(contentApi, 'saveChapter').mockResolvedValue({ rev: 1 })
    const { chapterId, html, autosave, wrapper } = setup()

    autosave.markClean('ch-1', '<p>one</p>')
    html.value = '<p>one edited</p>'
    await nextTick()
    chapterId.value = 'ch-2'
    autosave.markClean('ch-2', '<p>two</p>')
    html.value = '<p>two edited</p>'
    await nextTick()

    expect(await autosave.flushAll()).toBe(true)
    expect(save).toHaveBeenNthCalledWith(1, 'ch-1', { content: '<p>one edited</p>' })
    expect(save).toHaveBeenNthCalledWith(2, 'ch-2', { content: '<p>two edited</p>' })
    wrapper.unmount()
  })

  it('does not mark an unsynced draft clean when switching back to its chapter', async () => {
    const save = vi.spyOn(contentApi, 'saveChapter').mockResolvedValue({ rev: 1 })
    const { chapterId, html, autosave, wrapper } = setup()

    autosave.markClean('ch-1', '<p>one server</p>')
    html.value = '<p>one local</p>'
    await nextTick()
    chapterId.value = 'ch-2'
    autosave.markClean('ch-2', '<p>two server</p>')
    html.value = '<p>two server</p>'
    await nextTick()

    chapterId.value = 'ch-1'
    await autosave.prepareChapter('ch-1', '<p>one local</p>')
    await vi.runAllTimersAsync()

    expect(save).toHaveBeenCalledWith('ch-1', { content: '<p>one local</p>' })
    expect(local.get('draft:ch-1')).toBeUndefined()
    wrapper.unmount()
  })

  it('分别保存同章的离线副本，撤销和保存均不删除其他窗口的新稿', async () => {
    const a = setup(), b = setup()
    window.dispatchEvent(new Event('offline'))
    a.autosave.markClean('ch-1', '')
    b.autosave.markClean('ch-1', '')
    a.html.value = '<p>A</p>'
    b.html.value = '<p>B</p>'
    await nextTick()
    expect(local.get('draft:ch-1')).toMatchObject({ copies: [{ html: '<p>A</p>' }, { html: '<p>B</p>' }] })
    b.html.value = ''
    await nextTick()
    expect(local.get('draft:ch-1')).toMatchObject({ copies: [{ html: '<p>A</p>' }] })
    const c = setup()
    await c.autosave.prepareChapter('ch-1', '')
    expect(c.autosave.recoveryDraft.value?.html).toBe('<p>A</p>')
    a.html.value = '<p>A2</p>'
    await nextTick()
    await c.autosave.discardLocalDraft()
    expect(local.get('draft:ch-1')).toMatchObject({ copies: [{ html: '<p>A2</p>' }] })
    await c.autosave.prepareChapter('ch-1', '')
    c.autosave.restoreLocalDraft()
    c.html.value = '<p>A3</p>'
    await nextTick()
    a.html.value = '<p>A4</p>'
    await nextTick()
    vi.spyOn(contentApi, 'saveChapter').mockResolvedValue({ rev: 2 })
    await c.autosave.flushAll()
    expect(local.get('draft:ch-1')).toMatchObject({ copies: [{ html: '<p>A4</p>' }] })
    a.wrapper.unmount(); b.wrapper.unmount(); c.wrapper.unmount()
  })

  it('恢复选择的本地稿，不覆盖另一份，也能识别旧版草稿', async () => {
    const { autosave, wrapper } = setup()
    const other = { owner: 'other', at: 222, html: '<p>另一份</p>' }
    local.set('draft:ch-1', { copies: [{ owner: 'first', at: 101, html: '<p>早稿</p>' }, other] })
    await autosave.prepareChapter('ch-1', '')
    expect(autosave.recoveryDraft.value?.html).toBe(other.html)
    autosave.recoveryIndex.value = 1
    expect(autosave.restoreLocalDraft()?.html).toBe('<p>早稿</p>')
    vi.spyOn(contentApi, 'saveChapter').mockResolvedValue({ rev: 4 })
    await autosave.flushAll()
    expect(local.get('draft:ch-1')).toEqual({ copies: [other] })
    await autosave.prepareChapter('ch-1', '<p>早稿</p>')
    await autosave.discardLocalDraft()
    expect(local.get('draft:ch-1')).toBeUndefined()
    local.set('draft:ch-1', { html: '<p>旧稿</p>', at: 42 })
    await autosave.prepareChapter('ch-1', '<p>早稿</p>')
    expect(autosave.recoveryDraft.value?.html).toBe('<p>旧稿</p>')
    wrapper.unmount()
  })

  it('offers a newer local draft for explicit recovery', async () => {
    vi.mocked(idbGet).mockResolvedValue({ html: '<p>local</p>', at: 123 })
    vi.spyOn(contentApi, 'saveChapter').mockResolvedValue({ rev: 2 })
    const { autosave, wrapper } = setup()

    await autosave.prepareChapter('ch-1', '<p>server</p>')
    expect(autosave.recoveryDraft.value?.html).toBe('<p>local</p>')

    const restored = autosave.restoreLocalDraft()
    expect(restored?.chapterId).toBe('ch-1')
    expect(autosave.state.value).toBe('dirty')
    wrapper.unmount()
  })

  it('keeps a 409 draft local until the author chooses a version', async () => {
    const save = vi.spyOn(contentApi, 'saveChapter')
      .mockRejectedValueOnce(new BodyConflictError({
        chapterId: 'ch-1',
        serverContentHtml: '<p>server newer</p>',
        serverRev: 7,
        clientContentHtml: '<p>local edit</p>'
      }))
      .mockResolvedValueOnce({ rev: 8 })
    const { html, autosave, wrapper } = setup()

    autosave.markClean('ch-1', '<p>old server</p>')
    html.value = '<p>local edit</p>'
    await nextTick()
    await vi.runAllTimersAsync()

    expect(autosave.state.value).toBe('conflict')
    expect(autosave.conflict.value?.serverRev).toBe(7)
    expect(idbUpdate).toHaveBeenCalled()

    await autosave.keepLocalVersion()
    expect(save).toHaveBeenCalledTimes(2)
    expect(autosave.state.value).toBe('saved')
    wrapper.unmount()
  })

  it('continues cloud autosave when IndexedDB writes fail', async () => {
    vi.mocked(idbUpdate).mockRejectedValueOnce(new Error('storage unavailable'))
    const save = vi.spyOn(contentApi, 'saveChapter').mockResolvedValue({ rev: 2 })
    const { html, autosave, wrapper } = setup()

    autosave.markClean('ch-1', '<p>server</p>')
    html.value = '<p>edited</p>'
    await nextTick()
    await vi.runAllTimersAsync()

    expect(save).toHaveBeenCalledWith('ch-1', { content: '<p>edited</p>' })
    expect(autosave.state.value).toBe('saved')
    expect(autosave.storageWarning.value).toBe(true)
    wrapper.unmount()
  })

  it('keeps a successful cloud save successful when IndexedDB cleanup fails', async () => {
    vi.mocked(idbUpdate).mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error('storage unavailable'))
    vi.spyOn(contentApi, 'saveChapter').mockResolvedValue({ rev: 2 })
    const { html, autosave, wrapper } = setup()

    autosave.markClean('ch-1', '<p>server</p>')
    html.value = '<p>edited</p>'
    await nextTick()
    await vi.runAllTimersAsync()

    expect(autosave.state.value).toBe('saved')
    expect(autosave.storageWarning.value).toBe(true)
    wrapper.unmount()
  })

  it('accepts the server version and clears the conflict and local draft', async () => {
    vi.spyOn(contentApi, 'saveChapter').mockRejectedValueOnce(new BodyConflictError({
      chapterId: 'ch-1',
      serverContentHtml: '<p>server newer</p>',
      serverRev: 7,
      clientContentHtml: '<p>local edit</p>'
    }))
    const { html, autosave, wrapper } = setup()

    autosave.markClean('ch-1', '<p>old server</p>')
    html.value = '<p>local edit</p>'
    await nextTick()
    await vi.runAllTimersAsync()
    const accepted = await autosave.acceptServerVersion()

    expect(accepted).toEqual({ chapterId: 'ch-1', html: '<p>server newer</p>', rev: 7 })
    expect(autosave.conflict.value).toBeNull()
    expect(autosave.state.value).toBe('idle')
    expect(local.get('draft:ch-1')).toBeUndefined()
    wrapper.unmount()
  })

  it('does not upload edits made during a conflict until the author chooses', async () => {
    const save = vi.spyOn(contentApi, 'saveChapter')
      .mockRejectedValueOnce(new BodyConflictError({
        chapterId: 'ch-1',
        serverContentHtml: '<p>server newer</p>',
        serverRev: 7,
        clientContentHtml: '<p>local edit</p>'
      }))
      .mockResolvedValueOnce({ rev: 8 })
    const { html, autosave, wrapper } = setup()

    autosave.markClean('ch-1', '<p>old server</p>')
    html.value = '<p>local edit</p>'
    await nextTick()
    await vi.runAllTimersAsync()
    html.value = '<p>latest local edit</p>'
    await nextTick()
    await vi.runAllTimersAsync()

    expect(save).toHaveBeenCalledTimes(1)
    expect(autosave.state.value).toBe('conflict')
    expect(autosave.conflict.value?.clientContentHtml).toBe('<p>latest local edit</p>')

    await autosave.keepLocalVersion()
    expect(save).toHaveBeenNthCalledWith(2, 'ch-1', { content: '<p>latest local edit</p>' })
    wrapper.unmount()
  })

  it('drains drafts queued behind an active save when the workspace unmounts', async () => {
    let finishFirst!: (result: { rev: number }) => void
    const firstSave = new Promise<{ rev: number }>((resolve) => { finishFirst = resolve })
    const save = vi.spyOn(contentApi, 'saveChapter')
      .mockReturnValueOnce(firstSave)
      .mockResolvedValueOnce({ rev: 2 })
    const { chapterId, html, autosave, wrapper } = setup()

    autosave.markClean('ch-1', '<p>one</p>')
    html.value = '<p>one edited</p>'
    await nextTick()
    await vi.advanceTimersByTimeAsync(10)
    expect(save).toHaveBeenCalledTimes(1)

    chapterId.value = 'ch-2'
    autosave.markClean('ch-2', '<p>two</p>')
    html.value = '<p>two edited</p>'
    await nextTick()
    wrapper.unmount()
    finishFirst({ rev: 1 })
    await vi.runAllTimersAsync()

    expect(save).toHaveBeenNthCalledWith(2, 'ch-2', { content: '<p>two edited</p>' })
    expect(vi.getTimerCount()).toBe(0)
  })
})
