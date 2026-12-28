import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { exportApi } from '@/api/exports'
import { ApiError } from '@/api/http'
import { useProjectStore } from '@/stores/project'
import ExportView from './ExportView.vue'

async function mountExport() {
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/projects/:projectId/export', name: 'export', component: ExportView }]
  })
  await router.push('/projects/p1/export')
  const store = useProjectStore()
  store.project = {
    id: 'p1', title: '测试书', volumes: [], styleProfile: null, dailyGoal: 0, dailyWords: 0, permissions: ['view', 'export']
  }
  store.loadedProjectId = 'p1'
  store.chapters = [1250, 0, 0].map((words, i) => ({
    id: 'c' + i, index: i + 1, title: '篇章', volumeId: 'v', words,
    status: words ? 'done' : 'outlined', outline: [], outlineNote: ''
  }))
  const wrapper = mount(ExportView, { global: { plugins: [pinia, router] } })
  return { wrapper, router, store }
}

describe('导出清单', () => {
  afterEach(() => vi.restoreAllMocks())
  it('访问直达链接时也根据当前团队权限隐藏下载和备份', async () => {
    const { wrapper, store } = await mountExport()
    store.project!.permissions = ['view']
    await flushPromises()
    expect(wrapper.text()).toContain('需要作品导出权限')
    expect(wrapper.find('.primary-action').exists()).toBe(false)
    expect(wrapper.find('.backup-band').exists()).toBe(false)
  })
  it('默认只导出已写章节，勾选的资料传到所有格式，切书后重置', async () => {
    const request = vi.spyOn(exportApi, 'manuscript').mockRejectedValue(new ApiError(409,
      JSON.stringify({ detail: { chapter_id: 'c0', message: 'untrusted' } })))
    const { wrapper, router } = await mountExport()
    const primary = wrapper.get('button.primary-action')
    expect(wrapper.get('.export-manifest').text()).toContain('跳过 2 个空章标题')
    await primary.trigger('click')
    await flushPromises()
    expect(request).toHaveBeenCalledWith('p1', {
      format: 'txt', split: 'single', includeEmpty: false, includeOutline: false, includeCodex: false
    })
    expect(wrapper.text()).toContain('第 1 章缺少正文')
    expect(wrapper.text()).not.toContain('untrusted')
    await wrapper.get('.split-control button:last-child').trigger('click')
    for (const input of wrapper.findAll('.check-line input')) await input.setValue(true)
    await wrapper.get('.format-list button:nth-child(3)').trigger('click')
    await primary.trigger('click')
    await flushPromises()
    expect(request).toHaveBeenLastCalledWith('p1', {
      format: 'docx', split: 'single', includeEmpty: true, includeOutline: true, includeCodex: true
    })
    await router.push('/projects/p2/export')
    await flushPromises()
    expect(wrapper.findAll('input:checked')).toHaveLength(0)
    expect(primary.attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })
  it('空书可以单独导出章纲，不能下载无内容的正文', async () => {
    const { wrapper, store } = await mountExport()
    store.chapters[0]!.words = 0
    await flushPromises()
    const primary = wrapper.get('button.primary-action')
    expect(primary.attributes('disabled')).toBeDefined()
    await wrapper.get('.check-line input').setValue(true)
    expect(primary.attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })
})
