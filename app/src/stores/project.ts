import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { contentApi } from '@/api/content'
import { ApiError, USE_MOCK } from '@/api/http'
import type { Chapter, ChapterPlanPatch, Project, ProjectPatch, ProjectPermission, ProjectTrash } from '@/types'

function initialChapterId(list: Chapter[]) {
  // 深链和本机阅读位置由工作台优先恢复。旧版目录未标注续写章节时，跳过预建的空章。
  return list.find(c => c.status === 'drafting')?.id
    ?? [...list].reverse().find(c => c.words > 0 || c.hasCandidate)?.id
    ?? list[0]?.id ?? null
}

export const useProjectStore = defineStore('project', () => {
  const project = ref<Project | null>(null)
  const chapters = ref<Chapter[]>([])
  const activeId = ref<string | null>(null)
  const loadedProjectId = ref<string | null>(null)
  const loading = ref(false)
  let loadGeneration = 0
  let structureGeneration = 0
  const pendingBodies = new Map<string, Promise<void>>()

  const active = computed(() => chapters.value.find((c) => c.id === activeId.value) ?? null)

  function can(permission: ProjectPermission) {
    const current = project.value
    if (!current) return false
    // Older personal books have no permissions array. Shared books must have
    // an explicit grant even when an older server omits the new field.
    return current.permissions?.includes(permission) ?? !current.orgId
  }
  const canEditChapter = computed(() => can('edit_body') && !active.value?.assignedElsewhere)
  const canGenerate = computed(() => canEditChapter.value && can('generate'))

  const byVolume = computed(() =>
    (project.value?.volumes ?? []).map((v) => ({
      volume: v,
      chapters: chapters.value.filter((c) => c.volumeId === v.id).sort((a, b) => a.index - b.index)
    }))
  )

  const totalWords = computed(() => project.value?.wordCount ?? chapters.value.reduce((s, c) => s + c.words, 0))
  const totalChapters = computed(() => project.value?.chapterCount ?? chapters.value.length)

  async function load(projectId = 'p1') {
    if (loadedProjectId.value === projectId && project.value) return
    const generation = ++loadGeneration
    loading.value = true
    if (loadedProjectId.value !== projectId) {
      pendingBodies.clear()
      project.value = null
      chapters.value = []
      activeId.value = null
      loadedProjectId.value = null
    }
    try {
      const [p, list] = await Promise.all([contentApi.getProject(projectId), contentApi.listChapters(projectId)])
      if (generation !== loadGeneration) return
      p.wordCount = list.reduce((sum, chapter) => sum + chapter.words, 0)
      p.chapterCount = list.length
      project.value = p
      chapters.value = list
      loadedProjectId.value = projectId
      activeId.value = initialChapterId(list)
    } finally {
      if (generation === loadGeneration) loading.value = false
    }
  }

  async function refreshStructure() {
    const projectId = loadedProjectId.value
    if (!projectId) throw new Error('project_not_loaded')
    const generation = loadGeneration
    const sequence = ++structureGeneration
    const [nextProject, list] = await Promise.all([
      contentApi.getProject(projectId),
      contentApi.listChapters(projectId)
    ])
    if (generation !== loadGeneration || sequence !== structureGeneration || loadedProjectId.value !== projectId) return
    // 列表接口没有正文。请求返回时再取本地稿，保留等待期间载入或编辑的正文及其版本。
    const previous = new Map(chapters.value.map(chapter => [chapter.id, chapter]))
    for (const chapter of list) {
      const local = previous.get(chapter.id)
      if (local?.content !== undefined) {
        Object.assign(chapter, { content: local.content, rev: local.rev, words: local.words })
      }
      previous.delete(chapter.id)
    }
    for (const removedId of previous.keys()) pendingBodies.delete(removedId)
    nextProject.wordCount = list.reduce((sum, chapter) => sum + chapter.words, 0)
    nextProject.chapterCount = list.length
    project.value = nextProject
    chapters.value = list
    if (!list.some((chapter) => chapter.id === activeId.value)) activeId.value = initialChapterId(list)
  }

  /** 首屏预取、工作台切章和其他视图共享同一章的读取；切换作品或正文被替换时使旧请求失效。 */
  async function openChapter(id: string) {
    const target = chapters.value.find((c) => c.id === id)
    if (!target) throw new Error('chapter_not_found')
    activeId.value = id
    if (typeof target.content === 'string') return
    const pending = pendingBodies.get(id)
    if (pending) return pending

    const projectId = loadedProjectId.value
    // 刷新目录可能替换对象，响应只能写入仍属于当前作品、尚无正文的对应章节。
    function currentTarget() {
      if (projectId !== loadedProjectId.value || pendingBodies.get(id) !== request) return
      return chapters.value.find(chapter => chapter.id === id && typeof chapter.content !== 'string')
    }
    const request: Promise<void> = contentApi.getChapter(id).then((full) => {
      const current = currentTarget()
      if (!current) return
      if (!full || full.id !== id) throw new Error('chapter_not_found')
      // 模拟数据的未开写章节没有正文属性。正式接口即便是空章也会返回字符串。
      const emptyMock = USE_MOCK && full.status === 'outlined' && full.words === 0 && full.rev === undefined
      const content = emptyMock && full.content === undefined ? '' : full.content
      if (typeof content !== 'string' || (full.words > 0 && !content.trim())) {
        throw new Error('chapter_body_missing')
      }
      Object.assign(current, { content, rev: full.rev })
    }).catch((error) => {
      if (activeId.value === id && currentTarget()) throw error
    }).finally(() => {
      if (pendingBodies.get(id) === request) pendingBodies.delete(id)
    })
    pendingBodies.set(id, request)
    return request
  }

  async function reloadReplacedChapters(ids: string[]) {
    const generation = loadGeneration
    const affected = new Set(ids)
    chapters.value.forEach((chapter) => {
      if (!affected.has(chapter.id)) return
      pendingBodies.delete(chapter.id)
      chapter.content = undefined
      chapter.rev = undefined
    })
    await refreshStructure()
    if (generation !== loadGeneration) return
    if (activeId.value && affected.has(activeId.value)) await openChapter(activeId.value)
    if (generation === loadGeneration && typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('moshu:chapter-replaced', { detail: { chapterIds: [...affected] } }))
    }
  }

  function setWords(id: string, words: number) {
    const c = chapters.value.find((x) => x.id === id)
    if (!c) return
    const delta = words - c.words
    c.words = words
    if (words > 0 && c.status === 'outlined') c.status = 'drafting'
    if (words === 0 && !c.hasCandidate) c.status = 'outlined'
    if (project.value?.wordCount !== undefined) project.value.wordCount += delta
  }

  function setContent(id: string, content: string, rev?: number) {
    const chapter = chapters.value.find((item) => item.id === id)
    if (!chapter) return
    chapter.content = content
    if (rev !== undefined) chapter.rev = rev
  }

  function setStyleProfile(id: string | null) {
    if (project.value) project.value.styleProfile = id
  }

  async function updateChapterPlan(id: string, patch: ChapterPlanPatch) {
    const updated = await contentApi.updateChapterPlan(id, patch)
    if (!updated) throw new Error('chapter_not_found')
    const index = chapters.value.findIndex((chapter) => chapter.id === id)
    if (index >= 0) {
      // 章纲响应可能晚于正文编辑，不能用请求前缓存的正文、序号或候选状态覆盖当前稿。
      const { title, outline, outlineNote, outlineRevision, outlineUpdatedAt, bodyNeedsRevision } = updated
      Object.assign(chapters.value[index], { title, outline, outlineNote, outlineRevision, outlineUpdatedAt, bodyNeedsRevision })
      return chapters.value[index]
    }
    return updated
  }

  async function updateChapterPov(id: string, entryId?: string) {
    const chapter = chapters.value.find((item) => item.id === id)
    if (!chapter) throw new Error('chapter_not_found')
    const result = await contentApi.updateChapterPov(id, entryId, chapter.povRevision ?? 0)
    chapter.povEntryId = result.entryId
    chapter.povRevision = result.revision
    return result
  }

  async function insertChapterAfter(volumeId: string, afterIndex: number) {
    const projectId = loadedProjectId.value
    if (!projectId) throw new Error('project_not_loaded')
    const generation = loadGeneration
    const order = structureGeneration
    const anchor = chapters.value.find(ch => ch.index === afterIndex && ch.volumeId === volumeId)
    if (afterIndex > 0 && !anchor) throw new Error('chapter_order_changed')
    let created: Chapter
    try {
      created = await contentApi.insertChapter(projectId, volumeId, afterIndex, {
        afterId: anchor?.id, count: chapters.value.length
      })
    } catch (error) {
      if (generation === loadGeneration && error instanceof ApiError && error.status === 409) {
        await refreshStructure()
        throw new Error('chapter_order_changed')
      }
      throw error
    }
    if (generation !== loadGeneration || projectId !== loadedProjectId.value) throw new Error('project_changed')
    if (order !== structureGeneration) {
      await refreshStructure()
      if (generation !== loadGeneration || !chapters.value.some(ch => ch.id === created.id)) throw new Error('project_changed')
      return created
    }
    // 目录、正文翻页和键盘导航共享同一顺序。以服务端给出的全书位置为准，
    // 空卷的 afterIndex 为 0，也可能位于其他卷之后。
    ++structureGeneration
    // 节选目录可能从第几十章开始，此时保持已有的全书章号。
    const offset = created.index > chapters.value.length + 1 && anchor
      ? afterIndex - chapters.value.indexOf(anchor) - 1 : 0
    chapters.value.splice(created.index - 1 - offset, 0, created)
    chapters.value.forEach((chapter, position) => { chapter.index = position + 1 + offset })
    if (project.value) project.value.chapterCount = chapters.value.length
    return created
  }

  async function updateProject(patch: ProjectPatch) {
    const projectId = loadedProjectId.value
    if (!projectId) throw new Error('project_not_loaded')
    const updated = await contentApi.updateProject(projectId, patch)
    project.value = { ...project.value, ...updated }
  }

  async function createVolume(title: string, summary = '') {
    const projectId = loadedProjectId.value
    if (!projectId) throw new Error('project_not_loaded')
    await contentApi.createVolume(projectId, title, summary)
    await refreshStructure()
  }

  async function updateVolume(volumeId: string, patch: { title?: string; summary?: string }) {
    const projectId = loadedProjectId.value
    if (!projectId) throw new Error('project_not_loaded')
    await contentApi.updateVolume(projectId, volumeId, patch)
    await refreshStructure()
  }

  async function reorderVolumes(volumeIds: string[]) {
    const projectId = loadedProjectId.value
    if (!projectId) throw new Error('project_not_loaded')
    await contentApi.reorderVolumes(projectId, volumeIds)
    await refreshStructure()
  }

  async function moveChapter(chapterId: string, volumeId: string, placement: 'first' | 'last' | 'after', afterChapterId?: string) {
    const projectId = loadedProjectId.value
    if (!projectId) throw new Error('project_not_loaded')
    await contentApi.moveChapter(projectId, chapterId, volumeId, placement, afterChapterId)
    await refreshStructure()
  }

  async function trashChapter(chapterId: string) {
    const projectId = loadedProjectId.value
    if (!projectId) throw new Error('project_not_loaded')
    await contentApi.trashChapter(projectId, chapterId)
    await refreshStructure()
  }

  async function trashVolume(volumeId: string, targetVolumeId?: string) {
    const projectId = loadedProjectId.value
    if (!projectId) throw new Error('project_not_loaded')
    await contentApi.trashVolume(projectId, volumeId, targetVolumeId)
    await refreshStructure()
  }

  async function getTrash(): Promise<ProjectTrash> {
    if (!loadedProjectId.value) throw new Error('project_not_loaded')
    return contentApi.getTrash(loadedProjectId.value)
  }

  async function restoreTrash(kind: 'volumes' | 'chapters', id: string, volumeId?: string) {
    const projectId = loadedProjectId.value
    if (!projectId) throw new Error('project_not_loaded')
    if (kind === 'volumes') await contentApi.restoreVolume(projectId, id)
    else await contentApi.restoreChapter(projectId, id, volumeId)
    await refreshStructure()
  }

  async function deleteTrash(kind: 'volumes' | 'chapters', id: string) {
    const projectId = loadedProjectId.value
    if (!projectId) throw new Error('project_not_loaded')
    await contentApi.deleteTrashItem(projectId, kind, id)
  }

  return {
    project, chapters, activeId, active, byVolume, totalWords, totalChapters, loading, loadedProjectId,
    can, canEditChapter, canGenerate,
    load, refreshStructure, openChapter, reloadReplacedChapters, setWords, setContent, setStyleProfile, updateChapterPlan,
    insertChapterAfter, updateProject, createVolume, updateVolume, reorderVolumes, moveChapter, updateChapterPov,
    trashChapter, trashVolume, getTrash, restoreTrash, deleteTrash
  }
})
