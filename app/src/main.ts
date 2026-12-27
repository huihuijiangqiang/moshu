import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import { router, unauthorizedRedirect } from './router'
import { hasSession, watchSessionBoundary } from './api/session'
import './styles/modernist.css'
import './styles/tokens.css'
import './styles/app.css'
import './styles/shell.css'

const app = createApp(App).use(createPinia()).use(router)
watchSessionBoundary((reason) => {
  // 退出或切换账号后销毁编辑器、后台轮询和内存中的作品缓存。
  // 只有本页续期失败需要保留目标，主动退出不能向后续登录者暴露书稿地址。
  const redirect = reason === 'expired' && unauthorizedRedirect(router.currentRoute.value)
  app.unmount()
  window.location.replace(redirect ? router.resolve(redirect).href : hasSession() ? '/workspace' : '/login')
})
app.mount('#app')
