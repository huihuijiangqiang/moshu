import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { request, requestResponse } from './http'
import { clearSession, getAccessToken, getBrowserSessionId, getLoginId, rotateSession, setSession, watchSessionBoundary } from './session'
import { authApi } from './auth'
import { exportApi } from './exports'

const user = { id: 'u1', name: '作者', email: 'writer@example.com', plan: 'free' }
const storage = new Map<string, string>()
vi.stubGlobal('localStorage', {
  getItem: (key: string) => storage.get(key) ?? null,
  setItem: (key: string, value: string) => storage.set(key, value),
  removeItem: (key: string) => storage.delete(key),
  clear: () => storage.clear()
})

function response(status: number, body: unknown) {
  return new Response(typeof body === 'string' ? body : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' }
  })
}

describe('authenticated API requests', () => {
  beforeEach(() => {
    storage.clear()
    vi.restoreAllMocks()
  })

  afterEach(() => clearSession())

  it('keeps credentials out of local storage and scopes browser authentication to the API', async () => {
    const send = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(response(200, {
      session_id: 'browser-ref', access_token: 'memory-only', user
    }))
    await authApi.login(user.email, 'example')
    expect(send).toHaveBeenCalledWith('/api/auth/browser/login', expect.objectContaining({
      credentials: 'include', cache: 'no-store', redirect: 'error',
      headers: expect.objectContaining({ 'X-Moshu-Browser': '/api/auth/browser' })
    }))
    expect(getAccessToken()).toBe('memory-only')
    expect(storage.has('moshu:access-token')).toBe(false)
    expect(storage.has('moshu:refresh-token')).toBe(false)
    expect(JSON.stringify([...storage])).not.toContain('memory-only')
  })

  it('renews once on reload before sending concurrent requests, including the first write', async () => {
    storage.set('moshu:browser-session', 'session-1')
    storage.set('moshu:login-id', 'existing-login')
    storage.set('moshu:session-user', JSON.stringify(user))
    const send = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(response(200, { session_id: 'session-1', access_token: 'access', user }))
      .mockImplementation(async () => response(200, { ok: true }))
    await Promise.all([request('/chapters/c/body', {method: 'PUT', body: 'draft'}), request('/auth/me')])
    expect(send).toHaveBeenCalledTimes(3)
    expect(send.mock.calls[0]?.[0]).toBe('/api/auth/browser/refresh')
    expect(send.mock.calls[0]?.[1]?.body).toBe(JSON.stringify({ session_id: 'session-1' }))
    for (const [, options] of send.mock.calls.slice(1)) expect(options?.headers).toMatchObject({ Authorization: 'Bearer access' })
  })

  it('exchanges a pre-upgrade session once and erases the previous stored credentials', async () => {
    storage.set('moshu:access-token', 'previous')
    storage.set('moshu:refresh-token', 'previous-refresh')
    storage.set('moshu:session-user', JSON.stringify(user))
    const login = getLoginId()
    const send = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(response(200, { session_id: 'converted', access_token: 'renewed', user }))
      .mockResolvedValueOnce(response(200, {}))
    await request('/projects')
    expect(send.mock.calls[0]?.[0]).toBe('/api/auth/browser/upgrade')
    expect(getBrowserSessionId()).toBe('converted')
    expect(getLoginId()).toBe(login)
    expect(getAccessToken()).toBe('renewed')
    expect(storage.has('moshu:access-token') || storage.has('moshu:refresh-token')).toBe(false)
  })

  it('does not send the requested body when renewal cannot verify the active account', async () => {
    storage.set('moshu:browser-session', 'session-1')
    storage.set('moshu:session-user', JSON.stringify(user))
    const send = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(response(200, {
      session_id: 'session-2', access_token: 'new', user: { ...user, id: 'u2' }
    }))
    await expect(request('/chapters/c/body', { method: 'PUT', body: 'draft' })).rejects.toThrow('续期账号不匹配')
    expect(send).toHaveBeenCalledOnce()
    expect(getAccessToken()).toBeNull()
  })

  it('attaches the runtime access token instead of a build-time credential', async () => {
    setSession({ access_token: 'runtime-access', session_id: 'session-1', user })
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(response(200, { ok: true }))

    await request('/projects')

    expect(fetchMock).toHaveBeenCalledOnce()
    expect(fetchMock.mock.calls[0]?.[1]?.headers).toMatchObject({
      Authorization: 'Bearer runtime-access'
    })
  })

  it('accepts an empty 204 response for delete and logout requests', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 204 }))

    await expect(request<void>('/auth/logout', { method: 'POST' })).resolves.toBeUndefined()
  })

  it('returns an authenticated raw response for file downloads', async () => {
    setSession({ access_token: 'runtime-access', session_id: 'session-1', user })
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('manuscript', {
      status: 200,
      headers: { 'Content-Type': 'text/plain' }
    }))

    const result = await requestResponse('/projects/p1/export')

    await expect(result.text()).resolves.toBe('manuscript')
  })

  it('leaves multipart content type to the browser boundary generator', async () => {
    const body = new FormData()
    body.append('file', new Blob(['reference']), 'reference.txt')
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(response(200, { ok: true }))

    await requestResponse('/analysis/deconstruct', { method: 'POST', body })

    const headers = fetchMock.mock.calls[0]?.[1]?.headers as Record<string, string>
    expect(headers['Content-Type']).toBeUndefined()
  })

  it('refreshes once after a 401 and retries with the new access token', async () => {
    setSession({ access_token: 'expired', session_id: 'session-1', user })
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(response(401, 'expired'))
      .mockResolvedValueOnce(response(200, {
        access_token: 'renewed',
        session_id: 'session-1',
        user
      }))
      .mockResolvedValueOnce(response(200, { id: 'p1' }))

    await expect(request<{ id: string }>('/projects/p1')).resolves.toEqual({ id: 'p1' })

    expect(fetchMock).toHaveBeenCalledTimes(3)
    expect(fetchMock.mock.calls[1]?.[0]).toBe('/api/auth/browser/refresh')
    expect(fetchMock.mock.calls[2]?.[1]?.headers).toMatchObject({ Authorization: 'Bearer renewed' })
    expect(getAccessToken()).toBe('renewed')
    expect(getBrowserSessionId()).toBe('session-1')
  })

  it('clears the session and emits an unauthorized event when refresh fails', async () => {
    setSession({ access_token: 'expired', session_id: 'session-1', user })
    const unauthorized = vi.fn()
    window.addEventListener('moshu:unauthorized', unauthorized, { once: true })
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(response(401, 'expired'))
      .mockResolvedValueOnce(response(401, 'invalid refresh'))

    await expect(request('/projects/p1')).rejects.toMatchObject({ status: 401 })

    expect(unauthorized).toHaveBeenCalledOnce()
    expect(storage.get('moshu:access-token')).toBeUndefined()
    expect(storage.get('moshu:refresh-token')).toBeUndefined()
  })

  it.each(['logout', 'switch', 'other-tab'])('读取备份时登录状态变化会中止下载并丢弃旧文件 %s', async change => {
    setSession({ access_token: 'old', session_id: 'first', user })
    const file = new Response()
    let finish!: (value: Blob) => void
    const read = vi.spyOn(file, 'blob').mockReturnValue(new Promise(resolve => { finish = resolve }))
    const send = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(file)
    const pending = exportApi.backup('book')
    await vi.waitFor(() => expect(read).toHaveBeenCalled())
    const signal = send.mock.calls[0][1]?.signal
    expect(signal?.aborted).toBe(false)
    if (change === 'logout') clearSession()
    else if (change === 'other-tab') {
      storage.clear()
      window.dispatchEvent(new StorageEvent('storage', { key: null }))
    } else setSession({ access_token: 'new', session_id: 'second', user: { ...user, id: 'u2' } })
    expect(signal?.aborted).toBe(true)
    finish(new Blob(['private']))
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
  })

  it('正常续期不影响正文下载，完成后移除本次下载监听', async () => {
    setSession({ access_token: 'before', session_id: 'same', user })
    const file = new Response('正文')
    const send = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(file)
    const pending = exportApi.manuscript('book', {
      format: 'txt', split: 'single', includeOutline: false, includeCodex: false, includeEmpty: false
    })
    rotateSession({ access_token: 'after', session_id: 'same', user }, getLoginId())
    expect((await pending).filename).toBe('novel.txt')
    clearSession()
    expect(send.mock.calls[0][1]?.signal?.aborted).toBe(false)
  })

  it('never replays a previous login’s write under a new session', async () => {
    setSession({ access_token: 'old', session_id: 'session-1', user })
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(response(401, 'expired'))
    const pending = request('/chapters/c1/body', { method: 'PUT', body: 'old text' })
    setSession({ access_token: 'new', session_id: 'session-2', user: { ...user, id: 'u2' } })
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(getAccessToken()).toBe('new')
  })

  it.each([200, 401])('discards a late refresh response (%s) after another login', async status => {
    setSession({ access_token: 'old', session_id: 'session-1', user })
    let finish!: (value: Response) => void
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(response(401, 'expired'))
      .mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    const first = request('/projects/p1')
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
    setSession({ access_token: 'new', session_id: 'session-2', user })
    finish(response(status, { user, access_token: 'late', session_id: 'session-1' }))
    await expect(first).rejects.toMatchObject({ name: 'AbortError' })
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(getAccessToken()).toBe('new')
    expect(getBrowserSessionId()).toBe('session-2')
  })

  it('keeps the new account when an old logout finishes late', async () => {
    setSession({ access_token: 'old', session_id: 'session-1', user })
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(new Response(null, { status: 204 }))
    const pending = authApi.logout()
    setSession({ access_token: 'new', session_id: 'session-2', user: { ...user, id: 'u2' } })
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
    expect(getAccessToken()).toBe('new')
  })

  it('shares a refresh and reuses rotated tokens on a late 401 from the same login', async () => {
    setSession({ access_token: 'old', session_id: 'session-1', user })
    let finish!: (value: Response) => void
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
      .mockResolvedValueOnce(response(401, 'expired'))
      .mockResolvedValueOnce(response(401, 'expired'))
      .mockResolvedValueOnce(response(200, { user, access_token: 'rotated', session_id: 'session-1' }))
      .mockImplementation(async () => response(200, { ok: true }))
    const delayed = request('/projects/p1')
    await Promise.all([request('/projects/p1/chapters'), request('/projects/p1/codex')])
    finish(response(401, 'expired'))
    await expect(delayed).resolves.toEqual({ ok: true })
    expect(fetchMock.mock.calls.filter(([url]) => url === '/api/auth/browser/refresh')).toHaveLength(1)
    expect(fetchMock.mock.calls.at(-1)?.[1]?.headers).toMatchObject({ Authorization: 'Bearer rotated' })
  })

  it('preserves the current login when the upstream refresh is temporarily unavailable', async () => {
    setSession({ access_token: 'old', session_id: 'session-1', user })
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(response(401, 'expired'))
      .mockResolvedValueOnce(response(502, 'upstream unavailable'))
    await expect(request('/projects')).rejects.toMatchObject({ status: 502 })
    expect(getBrowserSessionId()).toBe('session-1')
  })

  it('ends a page on external sign-out, while allowing initial login and normal rotation', async () => {
    const end = vi.fn()
    const stop = watchSessionBoundary(end)
    try {
      setSession({ access_token: 'old', session_id: 'session-1', user })
      const login = getLoginId()
      rotateSession({ access_token: 'new', session_id: 'session-1', user }, login)
      window.dispatchEvent(new Event('pageshow'))
      expect(end).not.toHaveBeenCalled()
      storage.clear()
      const fetchMock = vi.spyOn(globalThis, 'fetch')
      await expect(request('/private')).rejects.toMatchObject({ name: 'AbortError' })
      expect(fetchMock).not.toHaveBeenCalled()
      window.dispatchEvent(new StorageEvent('storage', { key: null }))
      window.dispatchEvent(new Event('pageshow'))
      expect(end).toHaveBeenCalledExactlyOnceWith('external')
    } finally {
      stop()
    }
  })
})
