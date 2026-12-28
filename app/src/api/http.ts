import { assertCurrentLogin, clearSession, getAccessToken, getLoginId, getBrowserSessionId, legacyRefreshToken, rotateSession, watchTransferLogin, type SessionTokens } from './session'

const BASE = import.meta.env.VITE_API_BASE ?? '/api'
// Real HTTP is the safe default. Demo data remains available only when the
// caller explicitly opts in with VITE_USE_MOCK=true (tests still use mocks).
export const USE_MOCK = import.meta.env.MODE === 'test' || import.meta.env.VITE_USE_MOCK === 'true'
let refreshInFlight: { login: string | null; promise: Promise<string | null> } | null = null

async function browserPost(action: 'login' | 'register' | 'refresh' | 'upgrade' | 'logout', body: object) {
  const path = new URL(BASE + '/auth/browser', window.location.href).pathname
  return fetch(BASE + '/auth/browser/' + action, {
    method: 'POST', credentials: 'include', cache: 'no-store', redirect: 'error',
    headers: { 'Content-Type': 'application/json', 'X-Moshu-Browser': path },
    body: JSON.stringify(body)
  })
}

export async function browserLogin(action: 'login' | 'register', body: object) {
  const login = getLoginId()
  const response = await browserPost(action, body)
  if (!response.ok) throw new ApiError(response.status, await response.text())
  const session = await response.json() as SessionTokens
  assertCurrentLogin(login)
  return session
}

async function withSessionLock<T>(work: () => Promise<T>): Promise<T> {
  if (navigator.locks) return await navigator.locks.request('moshu:auth-refresh', work)
  return work()
}

async function refreshAccessToken(login: string | null, expired: string | null) {
  assertCurrentLogin(login)
  if (getAccessToken() !== expired) return getAccessToken()
  if (refreshInFlight?.login === login) return refreshInFlight.promise

  async function renew() {
    assertCurrentLogin(login)
    if (getAccessToken() !== expired) return getAccessToken()
    const id = getBrowserSessionId()
    const legacy = legacyRefreshToken()
    if (!id && !legacy) return null
    const response = id
      ? await browserPost('refresh', { session_id: id })
      : await browserPost('upgrade', { refresh_token: legacy })
    assertCurrentLogin(login)
    if (response.status === 401 || response.status === 403) return null
    if (!response.ok) throw new ApiError(response.status, '登录续期暂时不可用，请稍后重试。')
    return rotateSession(await response.json() as SessionTokens, login)
  }

  // The rotated cookie is shared between tabs. Each tab keeps only its own access token.
  const promise = withSessionLock(renew).finally(() => { if (refreshInFlight?.promise === promise) refreshInFlight = null })
  refreshInFlight = { login, promise }
  return promise
}

export async function browserLogout() {
  const login = getLoginId()
  try {
    if (legacyRefreshToken()) await refreshAccessToken(login, null)
    await withSessionLock(async () => {
      assertCurrentLogin(login)
      const id = getBrowserSessionId()
      if (!id) return
      const response = await browserPost('logout', { session_id: id })
      assertCurrentLogin(login)
      if (!response.ok && response.status !== 401) throw new ApiError(response.status, '退出登录失败')
    })
  } finally {
    if (getLoginId() === login) clearSession()
  }
}

function expire(login: string | null) {
  assertCurrentLogin(login)
  clearSession('expired')
  window.dispatchEvent(new CustomEvent('moshu:unauthorized'))
}

/** JSON、文件下载与生成流共用会话边界。保留原始响应供生成流解析业务错误。 */
export async function fetchWithSession(path: string, init?: RequestInit, retryAuth = true): Promise<Response> {
  const login = getLoginId()
  const isFormData = typeof FormData !== 'undefined' && init?.body instanceof FormData
  const send = (token: string | null) => {
    assertCurrentLogin(login)
    return fetch(BASE + path, {
      ...init,
      headers: {
        ...(!isFormData ? { 'Content-Type': 'application/json' } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(init?.headers ?? {})
      }
    })
  }
  let token = getAccessToken()
  if (!token && login && retryAuth) {
    token = await refreshAccessToken(login, null)
    if (!token) {
      expire(login)
      return new Response(null, { status: 401 })
    }
  }
  let res = await send(token)
  assertCurrentLogin(login)
  if (res.status === 401 && retryAuth && login) {
    const refreshed = await refreshAccessToken(login, token)
    assertCurrentLogin(login)
    if (refreshed) {
      res = await send(refreshed)
      assertCurrentLogin(login)
    }
    if (res.status === 401) expire(login)
  }
  return res
}

export async function requestResponse(path: string, init?: RequestInit, retryAuth = true): Promise<Response> {
  const res = await fetchWithSession(path, init, retryAuth)
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res
}

export async function requestBlob(path: string) {
  const login = getLoginId()
  const controller = new AbortController()
  const stop = watchTransferLogin(login, controller)
  try {
    const response = await requestResponse(path, { signal: controller.signal })
    const blob = await response.blob()
    assertCurrentLogin(login)
    return { blob, response }
  } finally {
    stop()
  }
}

export async function request<T>(path: string, init?: RequestInit, retryAuth = true): Promise<T> {
  const login = getLoginId()
  const res = await requestResponse(path, init, retryAuth)
  const data = res.status === 204 ? undefined : await res.json()
  assertCurrentLogin(login)
  return data as T
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
    this.name = 'ApiError'
  }
}

/** mock 用：模拟网络延迟，暴露真实的 loading 状态，别让 UI 假装瞬时 */
export const delay = (ms = 260) => new Promise<void>((r) => setTimeout(r, ms))
