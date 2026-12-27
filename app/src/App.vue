<script setup lang="ts">
import { computed, onMounted, onUnmounted, watch } from 'vue'
import { RouterView, useRoute, useRouter } from 'vue-router'
import { ApiError } from '@/api/http'
import { getSessionUser } from '@/api/session'
import { readManuscriptPosition } from '@/composables/useManuscriptPosition'
import AppShell from '@/components/layout/AppShell.vue'
import CommandPalette from '@/components/layout/CommandPalette.vue'
import { useProjectStore } from '@/stores/project'
import { useCodexStore } from '@/stores/codex'
import { useGuardStore } from '@/stores/guard'
import { useShellStore } from '@/stores/shell'
import { unauthorizedRedirect } from '@/router'

const route = useRoute()
const router = useRouter()
const project = useProjectStore()
const codex = useCodexStore()
const guard = useGuardStore()
const shell = useShellStore()

/** 登录与开书向导是全屏的，不套外壳；其余每一屏都继承图标轨与状态条 */
const bare = computed(() => route.meta.bare === true)

// 设定库与守卫在应用级预载：图标轨计数、⌘K 搜索、@ 引用在任意页面都要可用
shell.initTheme()

const onUnauthorized = () => {
  const redirect = unauthorizedRedirect(route)
  if (redirect) void router.replace(redirect)
}
onMounted(() => window.addEventListener('moshu:unauthorized', onUnauthorized))
onUnmounted(() => window.removeEventListener('moshu:unauthorized', onUnauthorized))

// Returning from the editor can change body revisions without changing projectId.
watch([() => route.name, () => route.params.projectId], ([name, id], [from, previousId]) => {
  if (name === 'guard' && from !== name && id === previousId && typeof id === 'string') {
    void guard.load(id, true)
  }
})

watch(
  () => route.params.projectId,
  async (value) => {
    if (typeof value !== 'string' || route.meta.scope !== 'project') return
    // WorkspaceView consumes the chapter query after it positions the
    // editor, so capture the deep-link target before any async preload can
    // let that query disappear.
    const requestedChapterId = typeof route.query.chapter === 'string' ? route.query.chapter
      : route.meta.section === 'write' && !route.query.scene && !route.query.paragraph && !route.query.autoGenerate
        ? readManuscriptPosition(getSessionUser()?.id, value)?.chapterId : null
    const codexLoad = codex.load(value)
    const guardLoad = guard.load(value)
    try {
      // The editor only needs the project structure and active body for first paint.
      // Sidebar counts and guard data continue in the background.
      await project.load(value)
      if (route.params.projectId !== value || project.loadedProjectId !== value) return
      // A deep link may target a specific chapter (new-book creation does
      // this for the first chapter). Respect it so the app-level preload does
      // not race WorkspaceView and replace the requested body with the last
      // chapter chosen by the project list.
      const requestedChapter = requestedChapterId && project.chapters.some((chapter) => chapter.id === requestedChapterId)
        ? requestedChapterId
        : project.activeId
      if (requestedChapter) await project.openChapter(requestedChapter)
      await Promise.allSettled([codexLoad, guardLoad])
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) {
        await router.replace({ name: 'shelf' })
        return
      }
      if (error instanceof ApiError && error.status === 401) {
        onUnauthorized()
        return
      }
      console.error('加载作品失败', error)
    }
  },
  { immediate: true }
)

</script>

<template>
  <RouterView v-slot="{ Component }">
    <template v-if="bare">
      <component :is="Component" :key="`bare:${String(route.name)}`" />
    </template>
    <AppShell v-else key="app-shell">
      <KeepAlive :include="['WorkspaceView']">
        <component :is="Component" :key="String(route.name)" />
      </KeepAlive>
    </AppShell>
  </RouterView>

  <CommandPalette />
</template>
