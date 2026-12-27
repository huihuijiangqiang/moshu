export interface SessionUser {
  id: string
  name: string
  email: string | null
  plan: string
  system_role?: 'user' | 'admin' | 'super_admin'
  is_active?: boolean
}

export interface SessionTokens {
  access_token: string
  refresh_token: string
  user: SessionUser
}

const ACCESS_KEY = 'moshu:access-token'
const REFRESH_KEY = 'moshu:refresh-token'
const USER_KEY = 'moshu:session-user'
const LOGIN_KEY = 'moshu:login-id'
const CHANGE_EVENT = 'moshu:session-changed'
type SessionChange = 'login' | 'logout' | 'expired' | 'external'
let pageLogin: string | null | undefined

function storageAvailable() {
  return typeof localStorage !== 'undefined' && typeof localStorage.getItem === 'function'
}

export function getAccessToken() {
  return storageAvailable() ? localStorage.getItem(ACCESS_KEY) : null
}

export function getRefreshToken() {
  return storageAvailable() ? localStorage.getItem(REFRESH_KEY) : null
}

export function hasSession() {
  return !!(getAccessToken() || getRefreshToken())
}

export function getSessionUser(): SessionUser | null {
  if (!storageAvailable()) return null
  try {
    const raw = localStorage.getItem(USER_KEY)
    return raw ? JSON.parse(raw) as SessionUser : null
  } catch {
    return null
  }
}

// 每次登录分配新标记，同一次登录内的令牌轮换保留标记。兼容升级前的会话。
export function getLoginId(): string | null {
  if (!hasSession()) return null
  return localStorage.getItem(LOGIN_KEY) ?? 'legacy:' + (getSessionUser()?.id ?? '')
}

export function assertCurrentLogin(login: string | null) {
  if ((pageLogin !== undefined && login !== pageLogin) || login !== getLoginId()) {
    throw new DOMException('登录状态已变更，请回到当前账号重试。', 'AbortError')
  }
}

export function watchSessionBoundary(onEnd: (reason: SessionChange) => void) {
  pageLogin = getLoginId()
  let ended = false
  const check = (event: Event) => {
    const next = getLoginId()
    if (ended || next === pageLogin) return
    const reason = event.type === CHANGE_EVENT ? (event as CustomEvent<SessionChange>).detail : 'external'
    if (!pageLogin && reason === 'login') {
      pageLogin = next
      return
    }
    ended = true
    onEnd(reason)
  }
  const storage = (event: StorageEvent) => {
    if (event.key === null || event.key === LOGIN_KEY || event.key === USER_KEY) check(event)
  }
  window.addEventListener('storage', storage)
  window.addEventListener(CHANGE_EVENT, check)
  window.addEventListener('pageshow', check)
  document.addEventListener('visibilitychange', check)
  return () => {
    pageLogin = undefined
    window.removeEventListener('storage', storage)
    window.removeEventListener(CHANGE_EVENT, check)
    window.removeEventListener('pageshow', check)
    document.removeEventListener('visibilitychange', check)
  }
}

function writeTokens(session: SessionTokens) {
  if (!storageAvailable()) return
  localStorage.setItem(ACCESS_KEY, session.access_token)
  localStorage.setItem(REFRESH_KEY, session.refresh_token)
  localStorage.setItem(USER_KEY, JSON.stringify(session.user))
}

export function setSession(session: SessionTokens) {
  if (!storageAvailable()) return
  writeTokens(session)
  localStorage.setItem(LOGIN_KEY, crypto.getRandomValues(new Uint32Array(4)).join('-'))
  window.dispatchEvent(new CustomEvent(CHANGE_EVENT, { detail: 'login' }))
}

export function rotateSession(session: SessionTokens, login: string | null, refresh: string) {
  assertCurrentLogin(login)
  if (getRefreshToken() !== refresh) return getAccessToken()
  if (getSessionUser()?.id !== session.user.id) throw new Error('续期账号不匹配')
  writeTokens(session)
  return session.access_token
}

export function clearSession(reason: 'logout' | 'expired' = 'logout') {
  if (!storageAvailable()) return
  localStorage.removeItem(ACCESS_KEY)
  localStorage.removeItem(REFRESH_KEY)
  localStorage.removeItem(USER_KEY)
  localStorage.removeItem(LOGIN_KEY)
  window.dispatchEvent(new CustomEvent(CHANGE_EVENT, { detail: reason }))
}
