import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { request, requestResponse } from './http'
import { clearSession, getLoginId, rotateSession, setSession, watchSessionBoundary } from './session'
import { authApi } from './auth'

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

  it('attaches the runtime access token instead of a build-time credential', async () => {
    setSession({ access_token: 'runtime-access', refresh_token: 'runtime-refresh', user })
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
    setSession({ access_token: 'runtime-access', refresh_token: 'runtime-refresh', user })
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
    setSession({ access_token: 'expired', refresh_token: 'refresh-token', user })
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(response(401, 'expired'))
      .mockResolvedValueOnce(response(200, {
        access_token: 'renewed',
        refresh_token: 'rotated',
        user
      }))
      .mockResolvedValueOnce(response(200, { id: 'p1' }))

    await expect(request<{ id: string }>('/projects/p1')).resolves.toEqual({ id: 'p1' })

    expect(fetchMock).toHaveBeenCalledTimes(3)
    expect(fetchMock.mock.calls[1]?.[0]).toBe('/api/auth/refresh')
    expect(fetchMock.mock.calls[2]?.[1]?.headers).toMatchObject({ Authorization: 'Bearer renewed' })
    expect(storage.get('moshu:access-token')).toBe('renewed')
    expect(storage.get('moshu:refresh-token')).toBe('rotated')
  })

  it('clears the session and emits an unauthorized event when refresh fails', async () => {
    setSession({ access_token: 'expired', refresh_token: 'invalid-refresh', user })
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

  it('never replays a previous login’s write under a new session', async () => {
    setSession({ access_token: 'old', refresh_token: 'old-refresh', user })
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(response(401, 'expired'))
    const pending = request('/chapters/c1/body', { method: 'PUT', body: 'old text' })
    setSession({ access_token: 'new', refresh_token: 'new-refresh', user: { ...user, id: 'u2' } })
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(storage.get('moshu:access-token')).toBe('new')
  })

  it.each([200, 401])('discards a late refresh response (%s) after another login', async status => {
    setSession({ access_token: 'old', refresh_token: 'old-refresh', user })
    let finish!: (value: Response) => void
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(response(401, 'expired'))
      .mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    const first = request('/projects/p1')
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
    setSession({ access_token: 'new', refresh_token: 'new-refresh', user })
    finish(response(status, { user, access_token: 'late', refresh_token: 'late-rotated' }))
    await expect(first).rejects.toMatchObject({ name: 'AbortError' })
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(storage.get('moshu:access-token')).toBe('new')
    expect(storage.get('moshu:refresh-token')).toBe('new-refresh')
  })

  it('keeps the new account when an old logout finishes late', async () => {
    setSession({ access_token: 'old', refresh_token: 'old-refresh', user })
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(new Response(null, { status: 204 }))
    const pending = authApi.logout()
    setSession({ access_token: 'new', refresh_token: 'new-refresh', user: { ...user, id: 'u2' } })
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
    expect(storage.get('moshu:access-token')).toBe('new')
  })

  it('shares a refresh and reuses rotated tokens on a late 401 from the same login', async () => {
    setSession({ access_token: 'old', refresh_token: 'old-refresh', user })
    let finish!: (value: Response) => void
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
      .mockResolvedValueOnce(response(401, 'expired'))
      .mockResolvedValueOnce(response(401, 'expired'))
      .mockResolvedValueOnce(response(200, { user, access_token: 'rotated', refresh_token: 'rotate-again' }))
      .mockImplementation(async () => response(200, { ok: true }))
    const delayed = request('/projects/p1')
    await Promise.all([request('/projects/p1/chapters'), request('/projects/p1/codex')])
    finish(response(401, 'expired'))
    await expect(delayed).resolves.toEqual({ ok: true })
    expect(fetchMock.mock.calls.filter(([url]) => url === '/api/auth/refresh')).toHaveLength(1)
    expect(fetchMock.mock.calls.at(-1)?.[1]?.headers).toMatchObject({ Authorization: 'Bearer rotated' })
  })

  it('preserves the current login when the upstream refresh is temporarily unavailable', async () => {
    setSession({ access_token: 'old', refresh_token: 'old-refresh', user })
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(response(401, 'expired'))
      .mockResolvedValueOnce(response(502, 'upstream unavailable'))
    await expect(request('/projects')).rejects.toMatchObject({ status: 502 })
    expect(storage.get('moshu:refresh-token')).toBe('old-refresh')
  })

  it('ends a page on external sign-out, while allowing initial login and normal rotation', async () => {
    const end = vi.fn()
    const stop = watchSessionBoundary(end)
    try {
      setSession({ access_token: 'old', refresh_token: 'old-refresh', user })
      const login = getLoginId()
      rotateSession({ access_token: 'new', refresh_token: 'new-refresh', user }, login, 'old-refresh')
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
