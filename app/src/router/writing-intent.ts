import type { RouteLocationRaw, Router } from 'vue-router'
import { getSessionUser } from '@/api/session'

// URL 只负责定位。付费操作还需要当前标签页内一次明确点击，与账号和完整目标绑定。
type Intent = { target: string; user: string | undefined; expires: number }
const intents = new WeakMap<Router, Intent>()

export async function openWritingAction(router: Router, to: RouteLocationRaw) {
  const intent = { target: router.resolve(to).fullPath, user: getSessionUser()?.id, expires: Date.now() + 120_000 }
  intents.set(router, intent)
  try {
    const failure = await router.push(to)
    if ((failure || router.currentRoute.value.fullPath !== intent.target) && intents.get(router) === intent) {
      intents.delete(router)
    }
    return failure
  } catch (error) {
    if (intents.get(router) === intent) intents.delete(router)
    throw error
  }
}

export function consumeWritingAction(router: Router) {
  const intent = intents.get(router)
  intents.delete(router)
  return !!intent && intent.target === router.currentRoute.value.fullPath &&
    intent.user === getSessionUser()?.id && Date.now() < intent.expires
}
