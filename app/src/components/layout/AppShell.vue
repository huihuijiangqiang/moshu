<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from '@/components/ui/AppIcon.vue'
import type { IconName } from '@/components/ui/icons'
import { useProjectStore } from '@/stores/project'
import { useCodexStore } from '@/stores/codex'
import { useGuardStore } from '@/stores/guard'
import { useShellStore } from '@/stores/shell'
import { useUsageStore } from '@/stores/usage'
import { useOrgStore } from '@/stores/orgs'
import { projectPath, routeProjectId } from '@/router/project-route'
import { authApi } from '@/api/auth'
import { getSessionUser } from '@/api/session'

// 全局页展开文字导航，书内给正文留出阅读宽度。各页动作仍挂到 #topbar-actions。
const route = useRoute()
const router = useRouter()
const project = useProjectStore()
const codex = useCodexStore()
const guard = useGuardStore()
const shell = useShellStore()
const usage = useUsageStore()
const orgs = useOrgStore()
const sessionUser = getSessionUser()
const isSystemAdmin = ['admin', 'super_admin'].includes(sessionUser?.system_role ?? 'user')

interface RailEntry {
  to: string
  icon: IconName
  label: string
  shortLabel: string
  dot?: boolean
}

const projectId = computed(() => routeProjectId(route))
const inProject = computed(() => route.meta.scope === 'project' && !!projectId.value)

const rail = computed<RailEntry[]>(() => {
  const entries: RailEntry[] = [{ to: '/workspace', icon: 'shelf', label: '作品库', shortLabel: '作品' }]
  if (!projectId.value) {
    entries.push({ to: '/deconstruct', icon: 'outline', label: '拆书分析', shortLabel: '拆书' })
    entries.push({ to: '/agent', icon: 'agent', label: 'AI 助手', shortLabel: '助手' })
    entries.push({ to: '/tasks', icon: 'history', label: '任务中心', shortLabel: '任务' })
    entries.push({ to: '/teams', icon: 'team', label: orgs.teamLabel, shortLabel: '团队' })
    entries.push({ to: '/usage', icon: 'usage', label: '用量与计费', shortLabel: '用量' })
    entries.push({ to: '/model-settings', icon: 'key', label: '我的模型服务', shortLabel: '模型' })
    entries.push({ to: '/account/security', icon: 'guard', label: '账户安全', shortLabel: '安全' })
    if (isSystemAdmin) entries.push({ to: '/admin', icon: 'tools', label: '系统管理', shortLabel: '系统' })
    return entries
  }
  const bookEntries: RailEntry[] = [
    { to: projectPath(projectId.value, 'write'), icon: 'write', label: '写作台', shortLabel: '正文' },
    { to: projectPath(projectId.value, 'outline'), icon: 'outline', label: '大纲', shortLabel: '大纲' },
    { to: projectPath(projectId.value, 'codex'), icon: 'codex', label: '设定库', shortLabel: '设定', dot: codex.pending.length > 0 },
    { to: projectPath(projectId.value, 'timeline'), icon: 'timeline', label: '故事时间线', shortLabel: '时间' },
    { to: projectPath(projectId.value, 'storyboard'), icon: 'storyboard', label: '漫剧分镜', shortLabel: '漫剧' },
    { to: projectPath(projectId.value, 'guard'), icon: 'guard', label: '一致性守卫', shortLabel: '守卫', dot: guard.open.length > 0 },
    { to: projectPath(projectId.value, 'export'), icon: 'export', label: '导出', shortLabel: '导出' },
    { to: projectPath(projectId.value, 'style'), icon: 'style', label: '风格档', shortLabel: '风格' },
    { to: projectPath(projectId.value, 'ai-ratio'), icon: 'ratio', label: 'AI 来源账本', shortLabel: 'AI 来源' },
    { to: projectPath(projectId.value, 'tools'), icon: 'tools', label: '写作工具箱', shortLabel: '工具' }
  ]
  return entries.concat(bookEntries.filter(item => item.icon !== 'export' || project.can('export')))
})

const railFoot = computed<RailEntry[]>(() => projectId.value ? [
  { to: '/deconstruct', icon: 'outline', label: '拆书分析', shortLabel: '拆书' },
  { to: projectPath(projectId.value, 'access'), icon: 'team', label: orgs.teamLabel, shortLabel: '团队' },
  { to: '/usage', icon: 'usage', label: '用量与计费', shortLabel: '用量' },
  { to: '/tasks', icon: 'history', label: '任务中心', shortLabel: '任务' },
  { to: `/agent?project=${encodeURIComponent(projectId.value)}`, icon: 'agent', label: 'AI 助手 · 受控任务', shortLabel: '助手' },
  { to: '/model-settings', icon: 'key', label: '我的模型服务', shortLabel: '模型' },
  { to: '/account/security', icon: 'key', label: '账户安全', shortLabel: '安全' },
  ...(isSystemAdmin ? [{ to: '/admin', icon: 'guard' as IconName, label: '系统管理', shortLabel: '系统' }] : [])
] : [])

const library = computed(() => route.name === 'shelf')
const writingGoal = computed(() => inProject.value && project.project?.status !== 'finished' &&
  project.project?.status !== 'archived' && project.project?.dailyGoal)

const focused = computed(() => route.name === 'workspace' && shell.zen)
const menu = ref<HTMLDialogElement>()
const mobile = ref(window.innerWidth <= 760)
const updateWidth = () => { mobile.value = window.innerWidth <= 760 }
const mainItems = computed(() => rail.value.slice(0, mobile.value ? 4 : inProject.value ? 8 : undefined))
const moreItems = computed(() => [...rail.value.slice(mainItems.value.length), ...railFoot.value])
const themeLabel = computed(() => shell.theme === 'light' ? '深色模式' : '浅色模式')
const shortcut = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘K' : 'Ctrl K'
const pageLabel = computed(() => rail.value.find(r => isCurrent(r.to))?.label
  ?? (route.path === '/projects/new' ? '新建作品' : '工作台'))
watch(() => route.fullPath, () => menu.value?.close())
watch(() => route.path, () => shell.setCrumb(''), { flush: 'sync' })

const goalPct = computed(() => {
  const p = project.project
  if (!p || !p.dailyGoal) return 0
  return Math.min(100, Math.round((p.dailyWords / p.dailyGoal) * 100))
})

const remaining = computed(() =>
  Math.max(0, (project.project?.dailyGoal ?? 0) - (project.project?.dailyWords ?? 0))
)

const refreshUsage = () => { void usage.load(true).catch(() => undefined) }
let disposed = false
onMounted(() => {
  window.addEventListener('resize', updateWidth)
  // The shell can mount for one render before the router resolves a public
  // landing route. Wait for the final route before touching private APIs;
  // otherwise a normal anonymous 401 redirects the public homepage to login.
  void (async () => {
    await router.isReady()
    if (disposed || route.meta.public === true || route.meta.bare === true) return
    void usage.load().catch(() => undefined)
    void orgs.load().catch(() => undefined)
    window.addEventListener('moshu:usage-changed', refreshUsage)
  })()
})
onUnmounted(() => {
  window.removeEventListener('resize', updateWidth)
  disposed = true
  window.removeEventListener('moshu:usage-changed', refreshUsage)
})

function isCurrent(to: string) {
  const path = to.split('?')[0]
  return route.path === path || route.path.startsWith(path + '/')
}

async function signOut() {
  try {
    await authApi.logout()
  } finally {
    await router.replace({ name: 'login' })
  }
}
</script>

<template>
  <div class="shell" :data-book="inProject" :data-focused="focused">
    <nav class="rail" aria-label="主导航">
      <RouterLink to="/workspace" class="rail-mark" aria-label="书架">
        <img src="/brand/moshu-icon.svg" alt="" /><strong v-if="!inProject">墨枢</strong>
      </RouterLink>
      <div class="rail-nav">
        <template v-for="(r, index) in mainItems" :key="r.to">
          <span v-if="!inProject && (index === 0 || index === 4)" class="rail-group">{{ index ? '账户与管理' : '创作空间' }}</span>
          <button class="rail-item" type="button" :aria-current="isCurrent(r.to)" :aria-label="r.label"
            :title="r.label" @click="router.push(r.to)">
            <AppIcon :name="r.icon" :size="20" />
            <span v-if="r.dot" class="rail-dot" />
            <span class="rail-long">{{ r.label }}</span><span class="rail-short">{{ r.shortLabel }}</span>
          </button>
        </template>
        <button v-if="moreItems.length" class="rail-item" type="button" aria-label="更多功能" aria-haspopup="dialog"
          :aria-current="moreItems.some(r => isCurrent(r.to))" @click="menu?.showModal()">
          <AppIcon name="more" :size="20" />更多
        </button>
      </div>
      <div v-if="!inProject" class="rail-foot">
        <button class="rail-item" type="button" :title="themeLabel" :aria-label="themeLabel" @click="shell.toggleTheme()">
          <AppIcon :name="shell.theme === 'light' ? 'moon' : 'sun'" :size="19" />
          <span class="rail-long">{{ themeLabel }}</span><span class="rail-short">{{ themeLabel.slice(0, 2) }}</span>
        </button>
        <button class="rail-item" type="button" title="退出登录" aria-label="退出登录" @click="signOut">
          <AppIcon name="logout" :size="19" /><span class="rail-long">退出登录</span><span class="rail-short">退出</span>
        </button>
      </div>
    </nav>
    <dialog ref="menu" class="rail-menu" aria-label="更多功能" @click.self="menu?.close()">
      <div>
        <header>更多功能<button class="icon-button" type="button" aria-label="关闭" @click="menu?.close()"><AppIcon name="close" /></button></header>
        <div class="menu-links">
          <button v-for="r in moreItems" :key="r.to" type="button" :aria-current="isCurrent(r.to)"
            @click="menu?.close(); router.push(r.to)"><AppIcon :name="r.icon" />{{ r.label }}</button>
          <button type="button" @click="shell.toggleTheme()"><AppIcon :name="shell.theme === 'light' ? 'moon' : 'sun'" />{{ themeLabel }}</button>
          <button type="button" @click="signOut"><AppIcon name="logout" />退出登录</button>
        </div>
      </div>
    </dialog>

    <div class="shell-main" :data-library="library" :data-project="inProject">
      <header v-if="!library" class="topbar">
        <span class="topbar-title" :title="inProject ? project.project?.title : pageLabel">{{ inProject ? (project.project?.title ?? '加载作品…') : pageLabel }}</span>
        <template v-if="inProject && shell.crumb">
          <span class="topbar-sep" />
          <span class="topbar-crumb">{{ shell.crumb }}</span>
        </template>
        <div id="topbar-actions" class="topbar-right" />
        <div class="topbar-tools">
          <template v-if="writingGoal && project.project">
            <span class="topbar-goal" title="本书今日新增字符与目标，含标点（UTC）">今日 <b>{{ project.project.dailyWords.toLocaleString() }}</b> / {{ project.project.dailyGoal.toLocaleString() }} 字符</span>
            <span class="meter" :data-hit="goalPct >= 100" role="img" :aria-label="`今日目标完成 ${goalPct}%`">
              <span :style="{ width: goalPct + '%' }" />
            </span>
          </template>
          <button class="topbar-btn" type="button" :title="'命令面板 ' + shortcut" aria-label="命令面板" @click="shell.paletteOpen = true">
            <AppIcon name="search" :size="17" /><span class="kbd">{{ shortcut }}</span>
          </button>
          <button v-if="inProject" class="icon-button" type="button" :aria-label="themeLabel" :title="themeLabel" @click="shell.toggleTheme()">
            <AppIcon :name="shell.theme === 'light' ? 'moon' : 'sun'" :size="19" />
          </button>
        </div>
      </header>

      <div class="shell-body">
        <slot />
      </div>

      <footer v-if="inProject" class="statusbar">
        <span>{{ project.totalChapters }} 章</span>
        <span title="全书已保存的正文字符数，含标点">全书 {{ project.totalWords.toLocaleString() }} 字符</span>
        <span v-if="codex.loadedProjectId === projectId && codex.entries.length">设定 {{ codex.entries.length }}</span>
        <span v-if="codex.pending.length">待确认 {{ codex.pending.length }}</span>
        <span v-if="guard.loadedProjectId === projectId && guard.open.length" class="statusbar-alert">
          <span class="dot" /> 守卫 {{ guard.open.length }} 条待处理
        </span>
        <span id="statusbar-slot" class="row" :style="{ gap: 'var(--u4)' }" />
        <span class="statusbar-push"><template v-if="writingGoal">{{ remaining ? `距今日目标 ${remaining.toLocaleString()} 字符` : '今日目标已达成' }}</template></span>
        <span>积分 <b>{{ usage.remaining.toLocaleString() }}</b> / {{ usage.quota.toLocaleString() }}</span>
      </footer>
    </div>
  </div>
</template>
