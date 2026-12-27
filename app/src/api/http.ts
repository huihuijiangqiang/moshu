import { assertCurrentLogin, clearSession, getAccessToken, getLoginId, getRefreshToken, rotateSession, type SessionTokens } from './session'

const BASE = import.meta.env.VITE_API_BASE ?? '/api'
// Real HTTP is the safe default. Demo data remains available only when the
// caller explicitly opts in with VITE_USE_MOCK=true (tests still use mocks).
export const USE_MOCK = import.meta.env.MODE === 'test' || import.meta.env.VITE_USE_MOCK === 'true'
let refreshInFlight: { login: string | null; promise: Promise<string | null> } | null = null

async function refreshAccessToken(login: string | null, expired: string | null) {
  assertCurrentLogin(login)
  if (getAccessToken() !== expired) return getAccessToken()
  if (refreshInFlight?.login === login) return refreshInFlight.promise

  async function renew() {
    assertCurrentLogin(login)
    if (getAccessToken() !== expired) return getAccessToken()
    const refreshToken = getRefreshToken()
    if (!refreshToken) return null
    const response = await fetch(BASE + '/auth/refresh', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: refreshToken })
    })
    assertCurrentLogin(login)
    if (getRefreshToken() !== refreshToken) return getAccessToken()
    if (response.status === 401 || response.status === 403) return null
    if (!response.ok) throw new ApiError(response.status, '登录续期暂时不可用，请稍后重试。')
    return rotateSession(await response.json() as SessionTokens, login, refreshToken)
  }

  // 服务端每次刷新都会轮换令牌。其他标签页拿到锁后先复用已更新的令牌。
  const run = async () => navigator.locks ? await navigator.locks.request('moshu:auth-refresh', renew) : renew()
  const promise = run().finally(() => { if (refreshInFlight?.promise === promise) refreshInFlight = null })
  refreshInFlight = { login, promise }
  return promise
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
  const token = getAccessToken()
  let res = await send(token)
  assertCurrentLogin(login)
  if (res.status === 401 && retryAuth && !path.startsWith('/auth/')) {
    const refreshed = await refreshAccessToken(login, token)
    assertCurrentLogin(login)
    if (refreshed) {
      res = await send(refreshed)
      assertCurrentLogin(login)
    }
    if (res.status === 401) {
      clearSession('expired')
      window.dispatchEvent(new CustomEvent('moshu:unauthorized'))
    }
  }
  return res
}

export async function requestResponse(path: string, init?: RequestInit, retryAuth = true): Promise<Response> {
  const res = await fetchWithSession(path, init, retryAuth)
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res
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
