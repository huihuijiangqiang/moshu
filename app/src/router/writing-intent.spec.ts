import { afterEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { consumeWritingAction, openWritingAction } from './writing-intent'
import * as session from '@/api/session'

function workspace() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/projects/:projectId/write', component: { template: '<div />' } }]
  })
}

const path = '/projects/p1/write?chapter=one&autoGenerate=1'

describe('跨页写作操作', () => {
  afterEach(() => { vi.restoreAllMocks(); vi.useRealTimers() })

  it('复制地址、重放同一操作和其他标签页只能定位章节', async () => {
    const router = workspace()
    const another = workspace()
    await openWritingAction(router, path)
    await another.push(path)
    expect(consumeWritingAction(another)).toBe(false)
    expect(consumeWritingAction(router)).toBe(true)
    expect(consumeWritingAction(router)).toBe(false)
  })

  it('切换账号、改变章节或错过有效期会取消操作', async () => {
    vi.useFakeTimers()
    const router = workspace()
    const user = vi.spyOn(session, 'getSessionUser').mockReturnValue({ id: 'a', name: 'A', email: null, plan: 'free' })
    await openWritingAction(router, path)
    user.mockReturnValue({ id: 'b', name: 'B', email: null, plan: 'free' })
    expect(consumeWritingAction(router)).toBe(false)
    await openWritingAction(router, path.replace('one', 'two'))
    await router.push(path)
    expect(consumeWritingAction(router)).toBe(false)
    await openWritingAction(router, '/projects/p1/write?chapter=one&paragraph=aa&rewrite=1')
    vi.advanceTimersByTime(121_000)
    expect(consumeWritingAction(router)).toBe(false)
  })
})
