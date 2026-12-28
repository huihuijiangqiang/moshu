<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import AppIcon from '@/components/ui/AppIcon.vue'
import { projectPath } from '@/router/project-route'
import { openWritingAction } from '@/router/writing-intent'
import { getSessionUser } from '@/api/session'
import { shelfApi } from '@/api/shelf'
import { planWizard, type WizardPlan } from '@/api/wizard'
import { modelConfigApi } from '@/api/model-config'
import type { TargetPlatform } from '@/api/positioning'

type Audience = 'male' | 'female' | 'general'

interface Choice {
  id: string
  label: string
  note: string
  cue: string
}

interface GenreOption {
  id: string
  label: string
  note: string
}

interface GenreGroup {
  id: string
  label: string
  genres: GenreOption[]
}

interface VolumeDraft {
  title: string
  summary: string
}

interface ChapterDraft {
  title: string
  outline: string
  volumeIndex?: number
}

const account = getSessionUser()?.id
const DRAFT_KEY = account ? `moshu:new-project-draft:${account}` : 'moshu:new-project-draft'
const draftStorageError = ref(false)
const manual = ref(false)
const pendingCreation = ref<'manual' | 'generate' | null>(null)
const router = useRouter()
const wizardMain = ref<HTMLElement | null>(null)
const inspirationInput = ref<HTMLTextAreaElement | null>(null)
const focusOnEntry = window.matchMedia?.('(pointer: fine)').matches ?? false
const step = ref(1)
const highestStep = ref(1)
const inspiration = ref('')
const audience = ref<Audience>('general')
const targetPlatform = ref<TargetPlatform>('general')
const genreGroupId = ref('')
const genreId = ref('')
const tagIds = ref<string[]>([])
const customGenre = ref('')
const templateId = ref('')
const bookTitle = ref('')
const protagonist = ref('')
const coreHook = ref('')
const synopsis = ref('')
const firstPayoff = ref('')
const longTermArc = ref('')
const volumes = ref<VolumeDraft[]>([])
const expandedOutline = ref(false)
const creating = ref(false)
const createError = ref('')
const planning = ref(false)
const plannerState = ref<'loading' | 'ready' | 'unavailable' | 'failed'>('loading')
const plannerName = ref('')
const personalModel = ref<Parameters<typeof planWizard>[0]['personal_model']>()
const plannerHint = computed(() => {
  if (plannerState.value === 'loading') return '正在读取模型配置…'
  if (plannerState.value === 'failed') return '无法确认模型配置，暂不发送灵感。'
  if (plannerState.value === 'unavailable') return '尚未连接模型。可以自己填写设定，或先配置模型。'
  return personalModel.value ? '将使用个人模型 ' + plannerName.value + '，由服务商计费。' : '生成设定与总纲会调用平台模型，可能产生费用。'
})

async function readPlanner() {
  plannerState.value = 'loading'
  personalModel.value = undefined
  try {
    const config = await modelConfigApi.get()
    if (config.configured && config.enabled) {
      if (!config.configId) {
        plannerState.value = 'failed'
        return
      }
      personalModel.value = { config_id: config.configId, revision: config.revision }
      plannerName.value = config.model
    } else if (config.platformAvailable === false) {
      plannerState.value = 'unavailable'
      return
    }
    plannerState.value = 'ready'
  } catch {
    plannerState.value = 'failed'
  }
}
const planningError = ref('')
const planningNotice = ref('')
const chapters = ref<ChapterDraft[]>([])
type SkeletonSnapshot = {
  title: string
  protagonist: string
  coreHook: string
  synopsis: string
  firstPayoff: string
  longTermArc: string
  volumes: VolumeDraft[]
  chapters: ChapterDraft[]
}
const generatedSnapshot = ref<SkeletonSnapshot | null>(null)
const lastPlanSignature = ref('')
const planCache = new Map<string, WizardPlan>()
let planController: AbortController | null = null

const inspirations = [
  { genre: '荒年求生', text: '她穿越成荒年农家的长女，先要保住一亩薄田，再把一家人的日子过成自己的选择。' },
  { genre: '种田经营', text: '她醒来成了被退婚的农家女，带着一间空粮仓和一笔旧账，从种田开始翻身。' },
  { genre: '边关奇谭', text: '一个守关将军能听见兵器记忆，却发现佩剑一直在替师父撒谎。' },
  { genre: '悬疑探案', text: '所有人都忘记了昨夜，只有停尸房里的一具尸体记得。' },
  { genre: '古代言情', text: '她替姐姐嫁进敌国，婚书上却写着自己十年前用过的名字。' },
  { genre: '末日科幻', text: '末日后的城市按记忆缴税，欠税的人会忘掉最重要的人。' }
]

const genreGroups: GenreGroup[] = [
  {
    id: 'fantasy', label: '玄幻仙侠', genres: [
      { id: 'oriental-fantasy', label: '东方玄幻', note: '境界、血脉与宏大世界' },
      { id: 'xianxia', label: '传统仙侠', note: '修行、宗门与问道长生' },
      { id: 'cultivation', label: '现代修真', note: '现代社会中的修行秩序' },
      { id: 'high-martial', label: '高武世界', note: '武道体系与强者成长' },
      { id: 'western-fantasy', label: '西方奇幻', note: '魔法、种族与异域文明' },
      { id: 'aura-revival', label: '灵气复苏', note: '旧秩序下的超凡觉醒' }
    ]
  },
  {
    id: 'urban', label: '都市现实', genres: [
      { id: 'urban-superpower', label: '都市异能', note: '现代生活中的异常能力' },
      { id: 'urban-life', label: '都市生活', note: '职业、家庭与城市关系' },
      { id: 'business', label: '商战职场', note: '利益竞争与职业成长' },
      { id: 'entertainment', label: '娱乐明星', note: '行业生态与公众身份' },
      { id: 'realism', label: '现实题材', note: '真实处境与社会切面' },
      { id: 'medical', label: '医道', note: '诊疗现场与生命抉择' }
    ]
  },
  {
    id: 'history', label: '历史军事', genres: [
      { id: 'alternate-history', label: '架空历史', note: '重构时代与制度走向' },
      { id: 'historical-fiction', label: '历史正剧', note: '真实时代中的人物命运' },
      { id: 'court-strategy', label: '古代权谋', note: '朝堂、身份与政治博弈' },
      { id: 'military', label: '战争军事', note: '战场决策与阵营冲突' },
      { id: 'espionage', label: '谍战特工', note: '潜伏、情报与身份危机' },
      { id: 'wuxia', label: '传统武侠', note: '江湖秩序与侠义抉择' }
    ]
  },
  {
    id: 'suspense-scifi', label: '悬疑科幻', genres: [
      { id: 'mystery', label: '悬疑推理', note: '线索、误导与真相还原' },
      { id: 'folk-horror', label: '民俗怪谈', note: '地方传说与未知禁忌' },
      { id: 'space-mecha', label: '星际机甲', note: '舰队博弈、驾驶代价与战场抉择' },
      { id: 'future-scifi', label: '科幻未来', note: '技术变革与文明选择' },
      { id: 'apocalypse', label: '末世危机', note: '灾变生存与秩序重建' },
      { id: 'infinite-flow', label: '无限流', note: '多世界任务与规则求生' },
      { id: 'cyberpunk', label: '赛博朋克', note: '技术垄断与身份边界' }
    ]
  },
  {
    id: 'romance', label: '言情情感', genres: [
      { id: 'ancient-romance', label: '古代言情', note: '古代关系与身份约束' },
      { id: 'transmigration-farming', label: '穿越种田', note: '农事经营、家宅关系与逆境成长' },
      { id: 'ancient-house', label: '宅斗宫斗', note: '家族秩序、身份博弈与情感选择' },
      { id: 'ancient-business', label: '古代经商', note: '从小本经营到事业版图' },
      { id: 'modern-romance', label: '现代言情', note: '当代关系与个人选择' },
      { id: 'era-rebirth', label: '年代重生', note: '时代机遇、家庭经营与人生重启' },
      { id: 'sweet-romance', label: '先婚后爱', note: '契约关系中的信任与心动' },
      { id: 'campus', label: '青春校园', note: '成长阶段与青春关系' },
      { id: 'wealthy-family', label: '豪门世家', note: '家族利益与亲密关系' },
      { id: 'workplace-romance', label: '婚恋职场', note: '事业压力与情感协商' },
      { id: 'fantasy-romance', label: '幻想言情', note: '幻想规则中的情感命题' }
    ]
  },
  {
    id: 'game-light', label: '游戏轻小说', genres: [
      { id: 'gaming', label: '游戏竞技', note: '玩法规则与团队对抗' },
      { id: 'sports', label: '体育竞技', note: '训练、赛场与职业生涯' },
      { id: 'light-novel', label: '轻小说', note: '轻快表达与角色驱动' },
      { id: 'anime', label: '二次元', note: '亚文化语境与幻想冒险' },
      { id: 'fanfiction', label: '同人衍生', note: '基于既有世界的再创作' }
    ]
  },
  { id: 'custom', label: '自定义', genres: [] }
]

const contentTags = [
  { id: 'case-solving', label: '探案' },
  { id: 'ensemble', label: '群像' },
  { id: 'growth', label: '成长' },
  { id: 'revenge', label: '复仇' },
  { id: 'management', label: '经营' },
  { id: 'system', label: '系统' },
  { id: 'transmigration', label: '穿越' },
  { id: 'rebirth', label: '重生' },
  { id: 'survival', label: '求生' },
  { id: 'romance-line', label: '感情线' },
  { id: 'politics', label: '权谋' },
  { id: 'war', label: '战争' }
]

const templates: Choice[] = [
  { id: 'farming', label: '穿越种田', note: '从资源盘点到家业成长，事业线与感情线同步推进', cue: '强经营' },
  { id: 'growth', label: '升级闯关', note: '目标逐级抬高，每卷解决一个更大的阻碍', cue: '强推进' },
  { id: 'mystery', label: '谜团追索', note: '答案不断改写问题，真相分层揭露', cue: '强悬念' },
  { id: 'reversal', label: '身份翻转', note: '隐藏身份持续改变人物关系和选择', cue: '强反转' },
  { id: 'ensemble', label: '群像经营', note: '多人物目标交叉，靠关系变化推动剧情', cue: '强关系' },
  { id: 'romance-growth', label: '事业感情双线', note: '事业目标和关系推进互相制造选择与回报', cue: '强双线' },
  { id: 'revenge', label: '打脸复仇', note: '旧债逐层清算，每次反击都抬高新的目标', cue: '强爽点' }
]

const platformOptions: Array<{ id: TargetPlatform; label: string; note: string }> = [
  { id: 'fanqie', label: '番茄小说', note: '开篇抓人，节奏清晰，卖点前置' },
  { id: 'qimao', label: '七猫小说', note: '冲突密度高，追读与爽点明确' },
  { id: 'qidian', label: '起点读书', note: '世界观扎实，成长线和长期回报' },
  { id: 'general', label: '暂不设定', note: '先打磨故事，再决定发布平台' }
]

const selectedGenreGroup = computed(() => genreGroups.find((group) => group.id === genreGroupId.value))
const visibleGenres = computed(() => selectedGenreGroup.value?.genres ?? [])
const selectedGenre = computed<GenreOption | null>(() => {
  if (genreGroupId.value === 'custom') {
    const label = customGenre.value.trim()
    return label ? { id: 'custom', label, note: '作者自定义题材' } : null
  }
  return visibleGenres.value.find((item) => item.id === genreId.value) ?? null
})
const selectedTags = computed(() => contentTags.filter((tag) => tagIds.value.includes(tag.id)))
const selectedTemplate = computed(() => templates.find((item) => item.id === templateId.value) ?? null)
const audienceLabel = computed(() => audience.value === 'male' ? '男频' : audience.value === 'female' ? '女频' : '通用')
const planSignature = computed(() => JSON.stringify(planInput()))
const inspirationValid = computed(() => inspiration.value.trim().length >= 8 && inspiration.value.trim().length <= 180)
const choicesValid = computed(() => !!selectedGenre.value && !!selectedTemplate.value)
const validationIssue = computed(() => {
  if (!bookTitle.value.trim()) return '请填写暂定书名。'
  if (bookTitle.value.trim().length > 200) return '书名请控制在 200 字以内。'
  if (manual.value && !chapters.value.length && !volumes.value.length) return ''
  if (!protagonist.value.trim()) return '请填写主角设定。'
  if (!coreHook.value.trim()) return '请填写核心机制。'
  if (!firstPayoff.value.trim()) return '请填写首个兑现点。'
  if (!longTermArc.value.trim()) return '请填写长线承诺。'
  if (!synopsis.value.trim()) return '请填写故事总述。'
  if (chapters.value.length !== 3 || !volumes.value.length) return '请补齐故事骨架，或重新生成。'
  for (const [i, chapter] of chapters.value.entries()) {
    if (!chapter.title.trim() || chapter.title.length > 200) return '第 ' + (i + 1) + ' 章需要 1 到 200 字的标题。'
    const beats = chapter.outline.split(/\n+/).map(text => text.trim()).filter(Boolean)
    if (beats.length < 2 || beats.length > 8 || beats.some(beat => beat.length > 500)) {
      return '第 ' + (i + 1) + ' 章需要 2 到 8 个剧情节点，每行一个，不超过 500 字。'
    }
    if (chapter.volumeIndex !== undefined && !volumes.value[chapter.volumeIndex]) {
      return '第 ' + (i + 1) + ' 章缺少对应分卷，请重新选择。'
    }
    if (i && (chapter.volumeIndex ?? 0) < (chapters.value[i - 1]?.volumeIndex ?? 0)) {
      return '第 ' + (i + 1) + ' 章分卷顺序早于上一章，请按目录顺序选择。'
    }
  }
  for (const [i, volume] of volumes.value.entries()) {
    if (!volume.title.trim() || volume.title.length > 200) return '第 ' + (i + 1) + ' 卷需要 1 到 200 字的标题。'
  }
  return ''
})
const skeletonValid = computed(() => !validationIssue.value)
const currentPlan = computed(() => lastPlanSignature.value === planSignature.value)
const planningSeconds = ref(0)
let elapsedTimer: ReturnType<typeof setInterval> | undefined

const steps = computed(() => [
  { n: 1, title: '一句灵感', note: inspirationValid.value ? '已填写' : '等待输入' },
  { n: 2, title: '题材与模板', note: choicesValid.value ? `${selectedGenre.value?.label} · ${selectedTemplate.value?.label}` : '等待选择' },
  { n: 3, title: '设定与总纲', note: currentPlan.value ? '可继续修改' : '点击调用 AI 生成' },
  { n: 4, title: '创建作品', note: step.value === 4 ? '准备创建' : '待开始' }
])

const guidance = computed(() => {
  if (step.value === 2) return [
    ['题材决定读者预期', '题材控制世界材料和常见爽点，不会限制具体故事。'],
    ['模板决定推进方式', '同一句灵感用不同模板，会得到完全不同的卷结构和章节钩子。']
  ]
  if (step.value === 3) return [
    ['主角必须有挡路的缺陷', '能力解决外部问题，缺陷负责制造人物自己的问题。'],
    ['限制比能力更重要', '每次使用都要付出可感知的代价，战斗和选择才有张力。'],
    ['每卷只回答一层问题', '卷末给出阶段答案，同时把更大的问题推到下一卷。']
  ]
  return [
    ['创建后仍可修改', '书名、设定和总纲会进入对应页面，不会在这一步锁死。'],
    ['先核对故事方向', '确认灵感、题材和推进模板一致，再进入正式写作。']
  ]
})

function chooseInspiration(value: string) {
  inspiration.value = value
  if (wizardMain.value) wizardMain.value.scrollTop = 0
  if (focusOnEntry) inspirationInput.value?.focus({ preventScroll: true })
}

function chooseGenreGroup(groupId: string) {
  if (genreGroupId.value === groupId) return
  genreGroupId.value = groupId
  genreId.value = ''
}

function planInput(): Parameters<typeof planWizard>[0] {
  return {
    inspiration: inspiration.value.trim(),
    audience: audienceLabel.value,
    genre: selectedGenre.value?.label ?? '',
    tags: selectedTags.value.map((tag) => tag.label),
    template: selectedTemplate.value?.label ?? '',
    target_platform: targetPlatform.value
  }
}

async function buildSkeleton(force = false) {
  if (!force && currentPlan.value) return
  if (planning.value || !selectedGenre.value || !selectedTemplate.value) return
  if (plannerState.value !== 'ready') {
    if (!force && plannerState.value === 'unavailable') writeManually()
    else planningError.value = plannerHint.value
    return
  }
  const signature = planSignature.value
  planning.value = true
  planningError.value = ''
  planningNotice.value = ''
  planningSeconds.value = 0
  const start = Date.now()
  elapsedTimer = setInterval(() => { planningSeconds.value = Math.floor((Date.now() - start) / 1000) }, 1000)
  const controller = new AbortController()
  planController = controller
  try {
    const input = planInput()
    if (personalModel.value) input.personal_model = { ...personalModel.value }
    const cacheKey = JSON.stringify(input)
    let plan = force ? undefined : planCache.get(cacheKey)
    if (!plan) plan = await planWizard(input, controller.signal)
    if (controller.signal.aborted || signature !== planSignature.value) return
    planCache.set(cacheKey, plan)
    applyPlan(plan, true)
    manual.value = false
    lastPlanSignature.value = signature
  } catch (reason) {
    if (controller.signal.aborted) return
    let code = ''
    try { if (reason instanceof Error) code = JSON.parse(reason.message)?.detail?.code } catch { /* plain failure */ }
    if (code === 'WIZARD_MODEL_CHANGED' || code === 'WIZARD_MODEL_UNAVAILABLE') {
      planningError.value = code === 'WIZARD_MODEL_CHANGED'
        ? '模型配置已变化，本次没有发送灵感。重新确认服务后再生成。'
        : '模型服务未就绪，请检查模型配置或自己填写设定。'
      await readPlanner()
    } else planningError.value = '故事骨架生成失败。可重试，也可保留灵感，自己填写设定。'
  } finally {
    if (planController === controller) {
      clearInterval(elapsedTimer)
      planning.value = false
      planController = null
    }
  }
}

function stopPlanning() {
  planController?.abort()
  planController = null
  clearInterval(elapsedTimer)
  planning.value = false
}

function writeManually() {
  if (!choicesValid.value || creating.value) return
  const interrupted = planning.value
  stopPlanning()
  step.value = 3
  highestStep.value = Math.max(highestStep.value, 3)
  manual.value = true
  planningError.value = ''
  planningNotice.value = interrupted ? '已停止等待。上游可能已处理请求，不会自动重试。' : ''
  lastPlanSignature.value = planSignature.value
}

function applyPlan(plan: WizardPlan, preserveEdits = false) {
  const previous = generatedSnapshot.value
  const nextVolumes = plan.volumes.map((volume) => ({ ...volume }))
  const nextChapters = plan.chapters.map((chapter) => ({
    title: chapter.title,
    outline: chapter.outline.join('\n'),
    ...(chapter.volumeIndex === undefined ? {} : { volumeIndex: chapter.volumeIndex })
  }))
  const fallbackFirstPayoff = plan.chapters[0]?.outline.at(-1) ?? ''
  const fallbackLongTermArc = plan.volumes.map((volume) => volume.summary).join('；')
  const keep = (current: string, original: string | undefined) => preserveEdits && (original === undefined ? !!current.trim() : current !== original)
  const keptTitle = keep(bookTitle.value, previous?.title)
  const keptProtagonist = keep(protagonist.value, previous?.protagonist)
  const keptCoreHook = keep(coreHook.value, previous?.coreHook)
  const keptSynopsis = keep(synopsis.value, previous?.synopsis)
  const keptFirstPayoff = keep(firstPayoff.value, previous?.firstPayoff)
  const keptLongTermArc = keep(longTermArc.value, previous?.longTermArc)
  bookTitle.value = keptTitle ? bookTitle.value : plan.title
  protagonist.value = keptProtagonist ? protagonist.value : plan.protagonist
  coreHook.value = keptCoreHook ? coreHook.value : plan.coreHook
  synopsis.value = keptSynopsis ? synopsis.value : plan.synopsis
  firstPayoff.value = keptFirstPayoff ? firstPayoff.value : (plan.firstPayoff?.trim() || fallbackFirstPayoff)
  longTermArc.value = keptLongTermArc ? longTermArc.value : (plan.longTermArc?.trim() || fallbackLongTermArc)
  const volumesEdited = preserveEdits && volumes.value.length > 0 && JSON.stringify(volumes.value) !== JSON.stringify(previous?.volumes ?? [])
  const chaptersEdited = preserveEdits && chapters.value.length > 0 && JSON.stringify(chapters.value) !== JSON.stringify(previous?.chapters ?? [])
  if (!volumesEdited) volumes.value = nextVolumes
  if (!chaptersEdited) chapters.value = nextChapters
  generatedSnapshot.value = {
    title: plan.title,
    protagonist: plan.protagonist,
    coreHook: plan.coreHook,
    synopsis: plan.synopsis,
    firstPayoff: plan.firstPayoff?.trim() || fallbackFirstPayoff,
    longTermArc: plan.longTermArc?.trim() || fallbackLongTermArc,
    volumes: nextVolumes,
    chapters: nextChapters
  }
  if (preserveEdits && (keptTitle || keptProtagonist || keptCoreHook || keptSynopsis || keptFirstPayoff || keptLongTermArc || volumesEdited || chaptersEdited)) {
    planningNotice.value = '已生成新方案，保留了你手动修改的内容。'
  }
}

function canGoToStep(target: number) {
  if (planning.value || creating.value) return false
  if (target <= step.value) return true
  if (!inspirationValid.value) return false
  if (target >= 3 && !choicesValid.value) return false
  return target < 4 || (skeletonValid.value && lastPlanSignature.value === planSignature.value)
}

async function next() {
  await goToStep(Math.min(4, step.value + 1))
}

async function previous() {
  await goToStep(Math.max(1, step.value - 1))
}

async function goToStep(target: number) {
  if (!canGoToStep(target)) return
  step.value = target
  highestStep.value = Math.max(highestStep.value, target)
  // Show progress and failures on the editing step as soon as generation starts.
  if (target === 3) await buildSkeleton()
}

function resetDraft() {
  if (inspiration.value.trim() && !window.confirm('清空当前开书草稿并重新开始？')) return
  stopPlanning()
  manual.value = false
  createError.value = ''
  step.value = 1
  highestStep.value = 1
  inspiration.value = ''
  audience.value = 'general'
  targetPlatform.value = 'general'
  genreGroupId.value = ''
  genreId.value = ''
  tagIds.value = []
  customGenre.value = ''
  templateId.value = ''
  bookTitle.value = ''
  protagonist.value = ''
  coreHook.value = ''
  synopsis.value = ''
  firstPayoff.value = ''
  longTermArc.value = ''
  volumes.value = []
  chapters.value = []
  generatedSnapshot.value = null
  lastPlanSignature.value = ''
  planningError.value = ''
  planningNotice.value = ''
  expandedOutline.value = false
  planCache.clear()
  removeDraft()
}

watch(step, () => {
  if (wizardMain.value) wizardMain.value.scrollTop = 0
}, { flush: 'post' })

function removeDraft() {
  try { localStorage.removeItem(DRAFT_KEY) } catch { draftStorageError.value = true }
}

async function createProject(autoGenerate: boolean) {
  if (creating.value || !currentPlan.value || !skeletonValid.value || !selectedGenre.value) return
  pendingCreation.value = autoGenerate ? 'generate' : 'manual'
  creating.value = true
  createError.value = ''
  try {
    const book = await shelfApi.createBook({
      title: bookTitle.value.trim(),
      genre: [audienceLabel.value, selectedGenre.value.label, ...selectedTags.value.map((tag) => tag.label)].join(' · '),
      inspiration: inspiration.value,
      synopsis: synopsis.value,
      protagonist: protagonist.value,
      coreHook: coreHook.value,
      firstPayoff: firstPayoff.value,
      longTermArc: longTermArc.value,
      audience: audienceLabel.value,
      template: selectedTemplate.value?.label ?? '',
      tags: selectedTags.value.map((tag) => tag.label),
      volumes: volumes.value,
      chapters: chapters.value.map((chapter) => ({
        title: chapter.title,
        outline: chapter.outline.split(/\n+/).map((beat) => beat.trim()).filter(Boolean),
        ...(chapter.volumeIndex === undefined ? {} : { volumeIndex: chapter.volumeIndex })
      })),
      targetPlatform: targetPlatform.value
    })
    removeDraft()
    const firstChapterId = book.firstChapterId
    const target = {
      path: projectPath(book.id, 'write'),
      query: firstChapterId ? { chapter: firstChapterId, ...(autoGenerate ? { autoGenerate: '1' } : {}) } : undefined
    }
    if (autoGenerate && firstChapterId) await openWritingAction(router, target)
    else await router.push(target)
  } catch {
    createError.value = '创建失败，请保留当前草稿后重试。'
  } finally {
    creating.value = false
    pendingCreation.value = null
  }
}

onBeforeUnmount(stopPlanning)

onMounted(() => {
  void readPlanner()
  let saved: string | null
  try { saved = localStorage.getItem(DRAFT_KEY) } catch { draftStorageError.value = true; return }
  if (!saved) return
  try {
    const draft = JSON.parse(saved)
    step.value = Math.min(4, Math.max(1, Number(draft.step) || 1))
    highestStep.value = Math.min(4, Math.max(step.value, Number(draft.highestStep) || 1))
    inspiration.value = typeof draft.inspiration === 'string' ? draft.inspiration : ''
    audience.value = ['male', 'female', 'general'].includes(draft.audience) ? draft.audience : 'general'
    targetPlatform.value = ['fanqie', 'qimao', 'qidian', 'general'].includes(draft.targetPlatform) ? draft.targetPlatform : 'general'
    const legacyGenres: Record<string, [string, string]> = {
      fantasy: ['fantasy', 'oriental-fantasy'],
      urban: ['urban', 'urban-superpower'],
      suspense: ['suspense-scifi', 'mystery'],
      court: ['history', 'court-strategy'],
      romance: ['romance', 'modern-romance'],
      scifi: ['suspense-scifi', 'apocalypse']
    }
    const legacyGenre = typeof draft.genreId === 'string' ? legacyGenres[draft.genreId] : undefined
    genreGroupId.value = legacyGenre?.[0] ?? (typeof draft.genreGroupId === 'string' ? draft.genreGroupId : '')
    genreId.value = legacyGenre?.[1] ?? (typeof draft.genreId === 'string' ? draft.genreId : '')
    tagIds.value = Array.isArray(draft.tagIds)
      ? draft.tagIds.filter((id: unknown): id is string => typeof id === 'string').slice(0, 3)
      : []
    customGenre.value = typeof draft.customGenre === 'string' ? draft.customGenre : ''
    templateId.value = typeof draft.templateId === 'string' ? draft.templateId : ''
    bookTitle.value = typeof draft.bookTitle === 'string' ? draft.bookTitle : ''
    protagonist.value = typeof draft.protagonist === 'string' ? draft.protagonist : ''
    coreHook.value = typeof draft.coreHook === 'string' ? draft.coreHook : ''
    synopsis.value = typeof draft.synopsis === 'string' ? draft.synopsis : ''
    manual.value = draft.manual === true
    generatedSnapshot.value = draft.generatedSnapshot && typeof draft.generatedSnapshot === 'object' ? draft.generatedSnapshot : null
    volumes.value = Array.isArray(draft.volumes)
      ? draft.volumes.filter((v: VolumeDraft) => typeof v?.title === 'string' && typeof v?.summary === 'string').slice(0, 8)
      : []
    chapters.value = Array.isArray(draft.chapters)
      ? draft.chapters.flatMap((item: unknown): ChapterDraft[] => {
        if (!item || typeof item !== 'object') return []
        const value = item as { title?: unknown; outline?: unknown; volumeIndex?: unknown }
        if (typeof value.title !== 'string') return []
        const outline = typeof value.outline === 'string' ? value.outline
          : Array.isArray(value.outline) && value.outline.every((beat: unknown) => typeof beat === 'string')
            ? value.outline.join('\n') : null
        if (outline === null) return []
        return [{
          title: value.title,
          outline,
          ...(typeof value.volumeIndex === 'number' && Number.isInteger(value.volumeIndex) && value.volumeIndex >= 0
            ? { volumeIndex: value.volumeIndex } : {})
        }]
      }).slice(0, 3)
      : []
    firstPayoff.value = typeof draft.firstPayoff === 'string'
      ? draft.firstPayoff : (chapters.value[0]?.outline.split('\n').at(-1)?.trim() ?? '')
    longTermArc.value = typeof draft.longTermArc === 'string'
      ? draft.longTermArc : volumes.value
        .map((volume) => typeof volume?.summary === 'string' ? volume.summary : '')
        .filter(Boolean).join('；')
    lastPlanSignature.value = typeof draft.lastPlanSignature === 'string'
      ? draft.lastPlanSignature : skeletonValid.value ? planSignature.value : ''
    // A draft saved while a request was in flight must remain recoverable.
    if (!inspirationValid.value) step.value = 1
    else if (!choicesValid.value) step.value = Math.min(step.value, 2)
    else if (step.value >= 3 && (!currentPlan.value || !skeletonValid.value)) {
      step.value = 3
      if (!currentPlan.value) planningError.value = '故事骨架尚未完成，重试生成或自己填写设定。'
    }
  } catch {
    draftStorageError.value = true
  }
})

watch(
  () => ({
    step: step.value,
    highestStep: highestStep.value,
    inspiration: inspiration.value,
    audience: audience.value,
    targetPlatform: targetPlatform.value,
    genreGroupId: genreGroupId.value,
    genreId: genreId.value,
    tagIds: tagIds.value,
    customGenre: customGenre.value,
    templateId: templateId.value,
    bookTitle: bookTitle.value,
    protagonist: protagonist.value,
    coreHook: coreHook.value,
    synopsis: synopsis.value,
    firstPayoff: firstPayoff.value,
    longTermArc: longTermArc.value,
    volumes: volumes.value,
    chapters: chapters.value,
    lastPlanSignature: lastPlanSignature.value,
    manual: manual.value,
    generatedSnapshot: generatedSnapshot.value
  }),
  (draft) => {
    try {
      if (!draft.inspiration.trim() && !draft.bookTitle.trim()) removeDraft()
      else localStorage.setItem(DRAFT_KEY, JSON.stringify(draft))
      draftStorageError.value = false
    } catch { draftStorageError.value = true }
  },
  { deep: true }
)
</script>

<template>
  <div class="wizard-page" :class="{ 'wizard-intro': step === 1 }">
    <header class="wizard-header">
      <button class="wizard-brand" type="button" @click="router.push('/workspace')">
        <img :src="'/brand/moshu-icon.svg'" alt="" />
        <AppIcon name="chevron" :size="16" class="back-arrow" />
        <span>返回作品库</span>
      </button>
      <span v-if="draftStorageError" role="alert">草稿未能保存，请保留此页</span>
      <span v-else>{{ inspiration ? '草稿已自动保留' : '自动保存草稿' }}</span>
      <button class="wk-btn wk-btn-xs" type="button" :disabled="planning || creating" @click="resetDraft">重新开始</button>
    </header>

    <nav class="wizard-steps" aria-label="创建作品步骤">
      <button
        v-for="item in steps"
        :key="item.n"
        type="button"
        :disabled="!canGoToStep(item.n)"
        :aria-current="item.n === step ? 'step' : undefined"
        :data-complete="item.n < highestStep"
        @click="goToStep(item.n)"
      >
        <span class="wizard-step-number" aria-hidden="true">{{ item.n }}</span>
        <span><strong>{{ item.title }}</strong><small>{{ item.note }}</small></span>
      </button>
    </nav>

    <div class="wizard-workspace">
      <main ref="wizardMain" class="wizard-main">
        <section v-if="step === 1" class="wizard-stage" aria-labelledby="inspiration-title">
          <header class="wizard-stage-head">
            <h1 id="inspiration-title">先写下一句灵感</h1>
            <p>主角想做什么？哪件意外打乱了计划？留一点悬念，后面再展开。</p>
          </header>

          <div class="wizard-field">
            <textarea
              ref="inspirationInput"
              v-model="inspiration"
              rows="4"
              aria-label="一句话灵感"
              aria-describedby="inspiration-length"
              minlength="8"
              maxlength="180"
              :autofocus="focusOnEntry"
              placeholder="例如：一个守关将军能听见兵器记忆，却发现佩剑一直在替师父撒谎。"
            />
          </div>
        </section>

        <section v-else-if="step === 2" class="wizard-stage" aria-labelledby="genre-title">
          <header class="wizard-stage-head">
            <span class="wk-label">读者预期</span>
            <h1 id="genre-title">先定题材，再补充故事元素</h1>
            <p>主题材决定读者的第一预期；内容标签可以叠加，表达一本书真正的混合味道。</p>
          </header>

          <fieldset class="wizard-choice-group wizard-audience">
            <legend>读者方向</legend>
            <label v-for="item in ([['male', '男频'], ['female', '女频'], ['general', '通用']] as const)" :key="item[0]">
              <input v-model="audience" type="radio" name="audience" :value="item[0]">
              <span>{{ item[1] }}</span>
            </label>
          </fieldset>

          <fieldset class="wizard-choice-group wizard-platform-picker">
            <legend>目标平台 <small>用于校准简介、卖点和开篇节奏，可随时调整</small></legend>
            <div class="wizard-platform-grid">
              <label v-for="item in platformOptions" :key="item.id" :data-selected="targetPlatform === item.id">
                <input v-model="targetPlatform" type="radio" name="target-platform" :value="item.id">
                <strong>{{ item.label }}</strong><span>{{ item.note }}</span>
              </label>
            </div>
          </fieldset>

          <fieldset class="wizard-choice-group wizard-genre-picker">
            <legend>题材分类</legend>
            <div class="wizard-genre-tabs" role="group" aria-label="题材分类">
              <button
                v-for="group in genreGroups"
                :key="group.id"
                type="button"
                :aria-pressed="genreGroupId === group.id"
                @click="chooseGenreGroup(group.id)"
              >{{ group.label }}</button>
            </div>

            <div class="wizard-subgenre-head">
              <strong>{{ genreGroupId === 'custom' ? '写下你的题材' : '选择细分题材' }}</strong>
              <span v-if="selectedGenre">已选：{{ selectedGenre.label }}</span>
            </div>
            <div class="wizard-genre-grid">
              <label v-for="item in visibleGenres" :key="item.id" :data-selected="genreId === item.id">
                <input v-model="genreId" type="radio" name="genre" :value="item.id">
                <strong>{{ item.label }}</strong><span>{{ item.note }}</span>
              </label>
            </div>
            <label v-if="genreGroupId === 'custom'" class="wizard-custom-genre">
              <span>自定义题材</span>
              <input v-model="customGenre" type="text" maxlength="20" placeholder="例如：民国工业探险">
              <small>{{ customGenre.trim().length }} / 20 字</small>
            </label>
          </fieldset>

          <fieldset class="wizard-choice-group wizard-tag-picker">
            <legend>内容标签 <small>可选，最多 3 个</small></legend>
            <div class="wizard-tag-list">
              <label v-for="item in contentTags" :key="item.id" :data-selected="tagIds.includes(item.id)">
                <input
                  v-model="tagIds"
                  type="checkbox"
                  :value="item.id"
                  :disabled="tagIds.length >= 3 && !tagIds.includes(item.id)"
                >
                <span>{{ item.label }}</span>
              </label>
            </div>
          </fieldset>

          <fieldset class="wizard-choice-group">
            <legend>故事模板</legend>
            <div class="wizard-template-list">
              <label v-for="item in templates" :key="item.id" :data-selected="templateId === item.id">
                <input v-model="templateId" type="radio" name="template" :value="item.id">
                <span><strong>{{ item.label }}</strong><small>{{ item.cue }}</small></span>
                <p>{{ item.note }}</p>
              </label>
            </div>
          </fieldset>
        </section>

        <section v-else-if="step === 3" class="wizard-stage" aria-labelledby="skeleton-title">
          <header class="wizard-stage-head">
            <span class="wk-label">{{ selectedGenre?.label }} · {{ selectedTemplate?.label }}</span>
            <h1 id="skeleton-title">{{ manual ? '自己填写设定' : planning ? '正在构思故事' : planningError ? '设定与总纲' : '这是根据你的选择搭出的骨架' }}</h1>
            <p>{{ manual && !chapters.length ? '只需书名即可开书。其余信息可在设定库和大纲中继续完善。' : '这些内容会进入设定库和大纲，现在都可以直接修改。' }}</p>
          </header>

          <div v-if="planning" class="wizard-plan-status">
            <span role="status">正在根据你的选择生成故事骨架…</span>
            <span>{{ planningSeconds }} 秒</span>
            <button type="button" @click="writeManually">停止等待，自己写</button>
          </div>
          <div v-else-if="planningError" class="wizard-plan-status" data-error role="alert">
            {{ planningError }}
            <button type="button" @click="writeManually">自己填写设定</button>
            <button v-if="plannerState === 'ready'" type="button" @click="void buildSkeleton(true)">重试生成</button>
          </div>
          <div v-else-if="planningNotice" class="wizard-plan-status" role="status">{{ planningNotice }}</div>

          <fieldset v-show="!planning && (currentPlan || bookTitle)" class="wizard-skeleton-fields" :disabled="planning">
            <label class="wizard-field wizard-field-short"><span>暂定书名</span><input v-model="bookTitle" type="text" maxlength="200" placeholder="写下书名，之后还可以改"></label>

            <div class="wizard-edit-section">
              <div class="wizard-edit-head"><span>主角</span><button v-if="generatedSnapshot?.protagonist && protagonist !== generatedSnapshot.protagonist" type="button" @click="protagonist = generatedSnapshot.protagonist">恢复生成稿</button></div>
              <textarea v-model="protagonist" rows="4" maxlength="20000" aria-label="主角设定" placeholder="第一行写姓名，换行写身份、目标与困境。" />
            </div>

            <div v-if="chapters.length" class="wizard-edit-section wizard-chapter-plans">
              <div class="wizard-edit-head"><span>前三章章纲</span><small>每行一个节点，创建后可继续修改</small></div>
              <div v-for="(chapter, index) in chapters" :key="index" class="wizard-chapter-plan">
                <span>{{ String(index + 1).padStart(2, '0') }}</span>
                <input v-model="chapter.title" maxlength="200" :aria-label="`第 ${index + 1} 章标题`">
                <textarea v-model="chapter.outline" rows="3" :aria-label="`第 ${index + 1} 章章纲`" />
                <select v-if="volumes.length > 1" v-model="chapter.volumeIndex" :aria-label="`第 ${index + 1} 章所属卷`">
                  <option v-if="chapter.volumeIndex === undefined" :value="undefined">默认归入第一卷</option>
                  <option v-for="(volume, n) in volumes" :key="n" :value="n">{{ volume.title }}</option>
                </select>
              </div>
            </div>

            <div class="wizard-edit-section">
              <div class="wizard-edit-head"><span>核心机制</span><button v-if="generatedSnapshot?.coreHook && coreHook !== generatedSnapshot.coreHook" type="button" @click="coreHook = generatedSnapshot.coreHook">恢复生成稿</button></div>
              <textarea v-model="coreHook" rows="4" maxlength="20000" aria-label="核心机制" placeholder="第一行写机制名称，换行写规则、限制和代价。" />
            </div>

            <label class="wizard-field"><span>首个兑现点</span><textarea v-model="firstPayoff" rows="3" placeholder="前三章内，主角最早拿到什么具体回报，又付出了什么代价？" /></label>

            <label class="wizard-field"><span>长线承诺</span><textarea v-model="longTermArc" rows="3" placeholder="中后期持续升级的目标、关系或秩序变化是什么？" /></label>

            <label class="wizard-field"><span>故事总述</span><textarea v-model="synopsis" rows="5" /></label>

            <div v-if="volumes.length" class="wizard-edit-section">
              <div class="wizard-edit-head">
                <span>分卷总纲 · {{ volumes.length }} 卷</span>
                <button type="button" @click="expandedOutline = !expandedOutline">{{ expandedOutline ? '收起细纲' : '展开细纲' }}</button>
              </div>
              <div class="wizard-volumes">
                <label v-for="(volume, index) in volumes" :key="index">
                  <span>{{ String(index + 1).padStart(2, '0') }}</span>
                  <input v-model="volume.title" :aria-label="`第 ${index + 1} 卷标题`">
                  <textarea v-if="expandedOutline" v-model="volume.summary" rows="2" :aria-label="`第 ${index + 1} 卷细纲`" />
                  <p v-else>{{ volume.summary }}</p>
                </label>
              </div>
            </div>
          </fieldset>
          <p v-if="!planning && currentPlan && validationIssue" class="wizard-validation" role="status">{{ validationIssue }}</p>
        </section>

        <section v-else class="wizard-stage wizard-review" aria-labelledby="review-title">
          <header class="wizard-stage-head">
            <span class="wk-label">创建前核对</span>
            <h1 id="review-title">{{ bookTitle }}</h1>
            <p>{{ inspiration }}</p>
          </header>

          <dl>
            <div><dt>读者方向</dt><dd>{{ audienceLabel }}</dd></div>
            <div><dt>题材</dt><dd>{{ selectedGenre?.label }}</dd></div>
            <div><dt>目标平台</dt><dd>{{ platformOptions.find((item) => item.id === targetPlatform)?.label }}</dd></div>
            <div><dt>故事模板</dt><dd>{{ selectedTemplate?.label }}</dd></div>
            <div><dt>初始目录</dt><dd>{{ volumes.length || 1 }} 卷 · {{ chapters.length || 1 }} 章</dd></div>
          </dl>

          <div v-if="selectedTags.length" class="wizard-review-tags">
            <strong>内容标签</strong>
            <span v-for="tag in selectedTags" :key="tag.id">{{ tag.label }}</span>
          </div>

          <div v-if="synopsis" class="wizard-review-copy">
            <strong>故事总述</strong><p>{{ synopsis }}</p>
          </div>
          <p v-if="createError" class="wizard-create-error">{{ createError }}</p>
          <div class="wizard-create-options">
            <button class="btn btn-secondary wizard-create" type="button" :disabled="creating" @click="createProject(false)">
              {{ pendingCreation === 'manual' ? '创建中…' : '仅创建作品' }}
            </button>
            <button class="btn btn-primary wizard-create" type="button" :disabled="creating" @click="createProject(true)">
              {{ pendingCreation === 'generate' ? '创建并准备正文…' : '创建作品并生成第一章' }}
            </button>
          </div>
          <p class="wizard-cost">仅创建会直接进入写作台。生成第一章会调用模型并消耗额度，正文由你审阅后采纳。</p>
        </section>

        <footer class="wizard-actions">
          <small v-if="step === 1" id="inspiration-length" :data-alert="inspiration.length > 0 && !inspirationValid">
            {{ inspiration.length }} / 180 字{{ inspirationValid ? '' : ' · 至少写 8 个字' }}
          </small>
          <small v-if="(step === 2 && !currentPlan) || (step === 3 && !planning)" class="wizard-cost" aria-live="polite">
            {{ plannerHint }}
            <button v-if="plannerState === 'failed'" type="button" @click="readPlanner">重新读取</button>
            <RouterLink v-if="plannerState === 'unavailable' || plannerState === 'failed'" to="/model-settings">配置模型</RouterLink>
          </small>
          <button v-if="step > 1" class="btn btn-secondary" type="button" :disabled="planning || creating" @click="previous">上一步</button>
          <button v-if="step === 2 && !currentPlan && plannerState !== 'unavailable'" class="btn btn-secondary" type="button" :disabled="!choicesValid" @click="writeManually">自己填写设定</button>
          <button v-if="step === 3 && !planningError && plannerState === 'ready'" class="btn btn-secondary" type="button" :disabled="planning" @click="buildSkeleton(true)">{{ manual && !chapters.length ? '用 AI 补全骨架' : '重新生成骨架' }}</button>
          <button
            v-if="step < 4"
            class="btn btn-primary"
            type="button"
            :disabled="!canGoToStep(step + 1) || (step === 2 && !currentPlan && (plannerState === 'loading' || plannerState === 'failed'))"
            @click="next"
          >{{ planning ? '正在生成…' : step === 3 ? '确认故事骨架' : step === 2 && !currentPlan ? (plannerState === 'unavailable' ? '自己填写设定' : '生成设定与总纲') : '继续' }}<AppIcon v-if="step === 1" name="chevron" :size="16" /></button>
        </footer>

        <section v-if="step === 1" class="wizard-examples" aria-labelledby="examples-title">
          <h2 id="examples-title">也可以选一句，改成你的故事</h2>
          <button
            v-for="item in inspirations"
            :key="item.genre"
            type="button"
            :aria-pressed="inspiration === item.text"
            @click="chooseInspiration(item.text)"
          >
            <strong>{{ item.genre }}</strong>
            <span>{{ item.text }}</span>
          </button>
        </section>
      </main>

      <aside v-if="step > 1" class="wizard-aside">
        <span class="wk-label">当前选择</span>
        <blockquote v-if="inspiration">{{ inspiration }}</blockquote>
        <p v-else class="wizard-aside-empty">写下一句话后，它会一直留在这里作为后续选择的判断标准。</p>

        <div v-if="selectedGenre || selectedTemplate" class="wizard-selection-summary">
          <span v-if="selectedGenre">{{ selectedGenre.label }}</span>
          <span v-if="selectedTemplate">{{ selectedTemplate.label }}</span>
          <span v-for="tag in selectedTags" :key="tag.id" class="is-tag">{{ tag.label }}</span>
        </div>

        <div class="wizard-guidance">
          <article v-for="([title, body], index) in guidance" :key="title" :data-index="String(index + 1).padStart(2, '0')">
            <strong>{{ title }}</strong><p>{{ body }}</p>
          </article>
        </div>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.wizard-page { --intro-width: 900px; height: 100%; display: grid; grid-template-rows: 56px auto minmax(0, 1fr); overflow: hidden; color: var(--ink); background: var(--paper); }
.wizard-header { display: flex; align-items: center; gap: var(--u3); padding: 0 clamp(16px, 3vw, 40px); border-bottom: var(--hair) solid var(--line); background: var(--chrome-bg); color: var(--chrome-ink-dim); font-size: var(--fs-sm); }
.wizard-brand { display: inline-flex; align-items: center; gap: 4px; margin-right: auto; min-height: 44px; padding: 0; border: 0; background: none; color: var(--ink); font-size: var(--fs); font-weight: 600; cursor: pointer; }
.wizard-brand:hover { color: var(--primary); }
.wizard-brand img { width: 28px; height: 28px; margin-right: 8px; border-radius: 7px; }
.back-arrow { transform: rotate(180deg); }
.wizard-header .wk-btn { min-height: 32px; border-radius: 7px; }
.wizard-steps { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); padding-inline: max(16px, (100% - var(--intro-width)) / 2); border-bottom: var(--hair) solid var(--line); }
.wizard-steps button { min-width: 0; min-height: 62px; display: grid; grid-template-columns: 28px minmax(0, 1fr); align-items: center; gap: 10px; padding: 8px var(--u3); border: 0; text-align: left; background: none; color: var(--ink); cursor: pointer; }
.wizard-steps button:enabled:hover { background: var(--panel-sunken); }
.wizard-steps button[aria-current='step'] { color: var(--primary); box-shadow: inset 0 -3px 0 var(--primary); }
.wizard-steps button:disabled { color: var(--ink-3); cursor: default; }
.wizard-step-number { display: grid; place-items: center; width: 28px; aspect-ratio: 1; border-radius: 50%; background: var(--chrome-bg-raised); color: var(--ink-3); font-family: var(--font-mono); font-size: var(--fs-sm); font-weight: 600; }
.wizard-steps button:enabled .wizard-step-number { background: var(--primary-soft); color: var(--primary); }
.wizard-steps button[aria-current='step'] .wizard-step-number { background: var(--primary); color: var(--on-primary); }
.wizard-steps button > span:last-child { min-width: 0; }
.wizard-steps strong, .wizard-steps small { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.wizard-steps strong { font-size: var(--fs-sm); }
.wizard-steps small { margin-top: 2px; color: var(--ink-3); font-size: var(--fs-xs); font-weight: 400; }
.wizard-workspace { min-height: 0; display: grid; grid-template-columns: minmax(0, 1fr) 320px; }
.wizard-main, .wizard-aside { min-height: 0; overflow: auto; }
.wizard-main { padding: 38px clamp(28px, 5vw, 72px) 48px; background: var(--paper); }
.wizard-stage { width: min(820px, 100%); margin: 0 auto; }
.wizard-stage-head { margin-bottom: 30px; }
.wizard-stage-head h1 { margin: 7px 0 8px; font-family: var(--font-prose); font-size: 30px; font-weight: 600; letter-spacing: 0; }
.wizard-stage-head p { max-width: 66ch; margin: 0; color: var(--ink-3); line-height: 1.7; }
.wizard-field { display: grid; gap: 8px; }
.wizard-field > span, .wizard-choice-group legend, .wizard-edit-head > span { color: var(--ink-3); font-size: var(--fs-xs); font-weight: 700; }
.wizard-field textarea, .wizard-field input, .wizard-edit-section textarea, .wizard-volumes input, .wizard-volumes textarea { width: 100%; border: var(--hair) solid var(--line-strong); border-radius: 4px; background: var(--paper); color: var(--ink); font: inherit; line-height: 1.75; resize: vertical; }
.wizard-field textarea { min-height: 130px; padding: var(--u4); font-family: var(--font-prose); font-size: 18px; }
.wizard-field input { height: 42px; padding: 0 var(--u3); }
.wizard-field-short { max-width: 440px; margin-bottom: var(--u5); }
.wizard-intro .wizard-workspace { grid-template-columns: minmax(0, 1fr); }
.wizard-intro .wizard-main { padding: clamp(22px, 4vh, 48px) clamp(16px, 4vw, 38px) max(24px, env(safe-area-inset-bottom)); }
.wizard-intro .wizard-stage, .wizard-intro .wizard-actions, .wizard-examples { width: min(var(--intro-width), 100%); }
.wizard-intro .wizard-stage-head { margin-bottom: var(--u5); }
.wizard-intro .wizard-stage-head p, .wizard-examples button span { text-wrap: balance; }
.wizard-intro h1 { margin: 0 0 10px; font-weight: 700; line-height: 1.25; }
.wizard-intro .wizard-field textarea { height: clamp(126px, 18vh, 176px); min-height: 110px; border-radius: 12px; background: var(--panel-sunken); line-height: 1.65; }
.wizard-intro textarea::placeholder { color: var(--ink-4); }
.wizard-intro textarea:focus { background: var(--paper); border-color: var(--primary); outline: 3px solid var(--primary-soft); outline-offset: 0; }
.wizard-intro .wizard-actions { margin-top: 12px; padding: 0; border: 0; align-items: center; justify-content: space-between; }
.wizard-intro .wizard-actions small { font-size: var(--fs-sm); color: var(--ink-3); font-variant-numeric: tabular-nums; }
.wizard-intro .wizard-actions [data-alert='true'] { color: var(--alert-ink); }
.wizard-intro .wizard-actions .btn { height: 44px; border-radius: 9px; color: var(--on-primary); }
.wizard-intro .wizard-actions .btn:disabled { background: var(--primary-soft); color: var(--primary); opacity: 1; }
.wizard-examples { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 14px; margin: clamp(20px, 3.6vh, 38px) auto 0; }
.wizard-examples h2 { grid-column: 1 / -1; margin: 0 0 4px; font-size: 16px; font-weight: 600; line-height: 1.5; }
.wizard-examples button { display: grid; grid-template-columns: auto 1fr; gap: 12px; align-items: baseline; padding: 12px 14px; border: var(--hair) solid var(--line); border-radius: 10px; background: var(--paper); color: var(--ink-2); text-align: left; font: inherit; line-height: 1.65; cursor: pointer; }
.wizard-examples strong { font-size: var(--fs-sm); font-weight: 600; color: var(--primary); }
.wizard-examples button:hover, .wizard-examples button[aria-pressed='true'] { border-color: var(--primary-line); background: var(--primary-soft); color: var(--ink); }
.wizard-choice-group { margin: 0 0 30px; padding: 0; border: 0; }
.wizard-choice-group legend { margin-bottom: var(--u3); }
.wizard-audience { display: flex; align-items: center; gap: 0; }
.wizard-audience legend { margin: 0 var(--u4) 0 0; }
.wizard-audience label { position: relative; }
.wizard-audience input { position: absolute; opacity: 0; }
.wizard-audience span { min-width: 76px; height: 32px; display: grid; place-items: center; padding: 0 var(--u3); border: var(--hair) solid var(--line-strong); border-left: 0; background: var(--panel); font-size: var(--fs-sm); cursor: pointer; }
.wizard-audience label:first-of-type span { border-left: var(--hair) solid var(--line-strong); border-radius: 4px 0 0 4px; }
.wizard-audience label:last-of-type span { border-radius: 0 4px 4px 0; }
.wizard-audience input:checked + span { color: var(--paper); background: var(--primary); }
.wizard-genre-picker { padding-top: var(--u4); border-top: var(--hair) solid var(--line); }
.wizard-genre-tabs { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: var(--u4); }
.wizard-genre-tabs button { min-height: 34px; padding: 0 12px; border: var(--hair) solid var(--line-strong); border-radius: 3px; background: var(--paper); color: var(--ink-3); font: inherit; font-size: var(--fs-sm); cursor: pointer; }
.wizard-genre-tabs button:hover { border-color: var(--ink-4); color: var(--ink); }
.wizard-genre-tabs button[aria-pressed='true'] { border-color: var(--primary); background: var(--primary); color: var(--paper); font-weight: 700; }
.wizard-genre-tabs button:focus-visible, .wizard-genre-grid input:focus-visible + strong, .wizard-tag-list input:focus-visible + span { outline: 2px solid var(--primary); outline-offset: 2px; }
.wizard-subgenre-head { min-height: 28px; display: flex; align-items: start; justify-content: space-between; gap: var(--u3); margin-bottom: var(--u2); }
.wizard-subgenre-head strong { font-size: var(--fs-sm); }
.wizard-subgenre-head span { color: var(--primary); font-size: var(--fs-xs); }
.wizard-genre-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.wizard-genre-grid:empty { display: none; }
.wizard-genre-grid label { position: relative; min-height: 68px; display: grid; align-content: start; gap: 4px; padding: 11px var(--u3); border: var(--hair) solid var(--line-strong); border-radius: 4px; background: var(--panel); cursor: pointer; }
.wizard-genre-grid label[data-selected='true'] { border-color: var(--primary); background: var(--primary-soft); box-shadow: inset 3px 0 0 var(--primary); }
.wizard-platform-picker legend { display: flex; align-items: baseline; gap: var(--u2); }
.wizard-platform-picker legend small { color: var(--ink-4); font-weight: 400; }
.wizard-platform-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
.wizard-platform-grid label { min-height: 76px; display: grid; align-content: start; gap: 5px; padding: 11px var(--u3); border: var(--hair) solid var(--line-strong); border-radius: 4px; background: var(--panel); cursor: pointer; }
.wizard-platform-grid label[data-selected='true'] { border-color: var(--primary); background: var(--primary-soft); box-shadow: inset 3px 0 0 var(--primary); }
.wizard-platform-grid input { position: absolute; opacity: 0; pointer-events: none; }
.wizard-platform-grid strong { font-size: var(--fs-sm); }
.wizard-platform-grid span { color: var(--ink-3); font-size: var(--fs-xs); line-height: 1.45; }
.wizard-genre-grid input, .wizard-template-list input { position: absolute; opacity: 0; pointer-events: none; }
.wizard-genre-grid strong { font-size: var(--fs); }
.wizard-genre-grid span { color: var(--ink-3); font-size: var(--fs-sm); }
.wizard-custom-genre { max-width: 520px; display: grid; grid-template-columns: 92px minmax(0, 1fr) auto; align-items: center; gap: var(--u3); }
.wizard-custom-genre > span { color: var(--ink-3); font-size: var(--fs-sm); font-weight: 700; }
.wizard-custom-genre input { min-width: 0; height: 40px; padding: 0 var(--u3); border: var(--hair) solid var(--line-strong); border-radius: 4px; background: var(--paper); color: var(--ink); font: inherit; }
.wizard-custom-genre small { color: var(--ink-4); font-family: var(--font-mono); font-size: var(--fs-xs); }
.wizard-tag-picker legend { display: flex; align-items: baseline; gap: var(--u2); }
.wizard-tag-picker legend small { color: var(--ink-4); font-weight: 400; }
.wizard-tag-list { display: flex; flex-wrap: wrap; gap: 7px; }
.wizard-tag-list label { position: relative; }
.wizard-tag-list input { position: absolute; opacity: 0; }
.wizard-tag-list span { min-height: 30px; display: grid; place-items: center; padding: 0 11px; border: var(--hair) solid var(--line-strong); border-radius: 3px; background: var(--paper); color: var(--ink-3); font-size: var(--fs-sm); cursor: pointer; }
.wizard-tag-list label[data-selected='true'] span { border-color: var(--primary); background: var(--primary-soft); color: var(--primary); font-weight: 700; }
.wizard-tag-list input:disabled + span { cursor: not-allowed; opacity: .38; }
.wizard-template-list { border-top: var(--hair) solid var(--line-strong); }
.wizard-template-list label { position: relative; display: grid; grid-template-columns: 150px minmax(0, 1fr); gap: var(--u4); align-items: center; min-height: 62px; padding: var(--u2) var(--u3); border-bottom: var(--hair) solid var(--line); cursor: pointer; }
.wizard-template-list label[data-selected='true'] { background: var(--primary-soft); box-shadow: inset 3px 0 0 var(--primary); }
.wizard-template-list span { display: flex; align-items: center; gap: var(--u2); }
.wizard-template-list small { color: var(--primary); font-size: 10px; }
.wizard-template-list p { margin: 0; color: var(--ink-3); font-size: var(--fs-sm); line-height: 1.55; }
.wizard-edit-section { margin-top: var(--u4); border-top: var(--hair) solid var(--line-strong); }
.wizard-skeleton-fields { min-width: 0; margin: 0; padding: 0; border: 0; }
.wizard-plan-status { margin: -10px 0 var(--u4); padding: 10px 12px; border-left: 3px solid var(--primary); color: var(--primary); background: var(--primary-soft); font-size: var(--fs-sm); }
.wizard-plan-status[data-error] { display: flex; align-items: center; justify-content: space-between; gap: var(--u3); color: var(--alert-ink); border-left-color: var(--alert); background: var(--alert-soft); }
.wizard-plan-status button { flex: none; padding: 0; color: inherit; border: 0; background: transparent; font-weight: 700; cursor: pointer; }
.wizard-chapter-plans { margin-top: var(--u5); }
.wizard-chapter-plans .wizard-edit-head small { color: var(--ink-4); font-size: var(--fs-xs); font-weight: 400; }
.wizard-chapter-plan { display: grid; grid-template-columns: 34px minmax(0, 1fr); gap: var(--u2); padding: var(--u3) 0; border-bottom: var(--hair) solid var(--line); }
.wizard-chapter-plan > span { padding-top: 8px; color: var(--ink-4); font-family: var(--font-mono); font-size: var(--fs-sm); }
.wizard-chapter-plan input, .wizard-chapter-plan textarea { grid-column: 2; width: 100%; box-sizing: border-box; border: var(--hair) solid var(--line-strong); border-radius: 4px; background: var(--paper); color: var(--ink); font: inherit; }
.wizard-chapter-plan input { height: 34px; padding: 0 var(--u2); font-weight: 700; }
.wizard-chapter-plan textarea { min-height: 72px; padding: var(--u2); line-height: 1.65; resize: vertical; }
.wizard-edit-head { min-height: 42px; display: flex; align-items: center; justify-content: space-between; }
.wizard-edit-head button { border: 0; background: none; color: var(--primary); font-size: var(--fs-sm); font-weight: 700; cursor: pointer; }
.wizard-edit-section > textarea { padding: var(--u3); }
.wizard-volumes { border-top: var(--hair) solid var(--line); }
.wizard-volumes label { display: grid; grid-template-columns: 34px minmax(0, 1fr); gap: var(--u2); padding: var(--u3) 0; border-bottom: var(--hair) solid var(--line); }
.wizard-volumes label > span { padding-top: 7px; color: var(--ink-4); font-family: var(--font-mono); font-size: var(--fs-sm); }
.wizard-volumes input { height: 34px; padding: 0 var(--u2); font-weight: 700; }
.wizard-volumes textarea, .wizard-volumes p { grid-column: 2; margin: 0; }
.wizard-volumes textarea { padding: var(--u2); }
.wizard-volumes p { color: var(--ink-3); font-size: var(--fs-sm); line-height: 1.65; }
.wizard-actions { width: min(820px, 100%); display: flex; justify-content: flex-end; gap: var(--u2); margin: 34px auto 0; padding-top: var(--u4); border-top: var(--hair) solid var(--line); }
.wizard-actions .btn, .wizard-create { min-width: 112px; height: 40px; }
.wizard-actions .btn:disabled { cursor: not-allowed; opacity: .45; }
.wizard-aside { padding: 34px var(--u5); border-left: var(--hair) solid var(--line-strong); background: var(--panel-sunken); }
.wizard-aside blockquote { margin: var(--u4) 0 0; padding: 0 0 0 var(--u3); border-left: 3px solid var(--primary); font-family: var(--font-prose); font-size: 16px; line-height: 1.8; }
.wizard-aside-empty { margin: var(--u4) 0 0; color: var(--ink-4); line-height: 1.7; }
.wizard-selection-summary { display: flex; flex-wrap: wrap; gap: 5px; margin-top: var(--u4); }
.wizard-selection-summary span { padding: 3px 7px; border: var(--hair) solid var(--line-strong); color: var(--ink-2); background: var(--panel); font-size: var(--fs-xs); }
.wizard-selection-summary .is-tag { border-color: var(--primary); color: var(--primary); background: var(--primary-soft); }
.wizard-guidance { margin-top: 32px; border-top: var(--hair) solid var(--line-strong); }
.wizard-guidance article { position: relative; padding: var(--u4) 0 var(--u4) 34px; border-bottom: var(--hair) solid var(--line); }
.wizard-guidance article::before { content: attr(data-index); position: absolute; top: var(--u4); left: 0; color: var(--ink-4); font-family: var(--font-mono); font-size: var(--fs-xs); }
.wizard-guidance strong { font-size: var(--fs-sm); }
.wizard-guidance p { margin: 6px 0 0; color: var(--ink-3); font-size: var(--fs-sm); line-height: 1.65; }
.wizard-review dl { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); margin: 0; border-block: var(--hair) solid var(--line-strong); }
.wizard-review dl > div { padding: var(--u3); border-left: var(--hair) solid var(--line); }
.wizard-review dl > div:first-child { border-left: 0; padding-left: 0; }
.wizard-review dt { color: var(--ink-4); font-size: var(--fs-xs); }
.wizard-review dd { margin: 5px 0 0; font-weight: 700; }
.wizard-review-tags { display: flex; align-items: center; flex-wrap: wrap; gap: 7px; padding: var(--u3) 0; border-bottom: var(--hair) solid var(--line); }
.wizard-review-tags strong { margin-right: var(--u2); color: var(--ink-3); font-size: var(--fs-xs); }
.wizard-review-tags span { padding: 3px 8px; border: var(--hair) solid var(--primary); color: var(--primary); background: var(--primary-soft); font-size: var(--fs-xs); }
.wizard-review-copy { margin: var(--u5) 0; }
.wizard-review-copy p { color: var(--ink-2); line-height: 1.8; }
.wizard-create-error { color: var(--alert); font-size: var(--fs-sm); }
.wizard-validation { font-size: 14px; color: var(--alert-ink); margin: 12px 0; line-height: 1.7; }
.wizard-chapter-plan select { grid-column: 2; width: min(100%, 300px); padding: 8px; background: var(--paper); color: var(--ink-2); border: 1px solid var(--line-strong); border-radius: 5px; }
.wizard-plan-status, .wizard-create-options { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; line-height: 1.65; }
.wizard-plan-status button:first-of-type { margin-left: auto; }
.wizard-cost { margin-right: auto; color: var(--ink-3); font-size: 13px; line-height: 1.65; overflow-wrap: anywhere; }
.wizard-cost :is(a, button) { color: var(--primary); margin-left: 5px; background: none; border: 0; cursor: pointer; text-decoration: underline; }
.wizard-actions { align-items: center; flex-wrap: wrap; }
@media (max-width: 760px) {
  .wizard-actions .wizard-cost { flex-basis: 100%; }
  .wizard-actions .btn { min-width: 0; padding-inline: 10px; }
  .wizard-create-options .btn { width: 100%; }
}

@media (max-width: 900px) {
  .wizard-workspace { grid-template-columns: minmax(0, 1fr); }
  .wizard-aside { display: none; }
  .wizard-steps button { padding-inline: 8px; }
  .wizard-examples button { grid-template-columns: 1fr; gap: 4px; }
}

@media (max-width: 620px) {
  .wizard-page { grid-template-rows: 48px auto minmax(0, 1fr); }
  .wizard-header > span { display: none; }
  .wizard-header .wk-btn { min-height: 36px; }
  .wizard-steps { padding-inline: 4px; }
  .wizard-steps button { min-height: 60px; grid-template-columns: 1fr; gap: 3px; justify-items: center; padding: 6px 0 8px; }
  .wizard-steps small { display: none; }
  .wizard-steps strong { font-size: var(--fs-xs); }
  .wizard-step-number { width: 22px; font-size: var(--fs-xs); }
  .wizard-intro .wizard-main { padding-top: 22px; }
  .wizard-intro .wizard-stage-head { margin-bottom: var(--u4); }
  .wizard-intro .wizard-field textarea { padding: 12px; font-size: 16px; }
  .wizard-intro .wizard-actions .btn { min-width: 94px; }
  .wizard-intro .wizard-actions small { font-size: var(--fs-xs); }
  .wizard-examples { grid-template-columns: 1fr; }
  .wizard-examples button { grid-template-columns: auto 1fr; gap: 10px; }
  .wizard-main { padding: 28px var(--u4) 40px; }
  .wizard-stage-head h1 { font-size: 25px; }
  .wizard-genre-tabs { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .wizard-genre-tabs button { padding-inline: var(--u2); }
  .wizard-genre-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .wizard-platform-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .wizard-custom-genre { grid-template-columns: minmax(0, 1fr) auto; }
  .wizard-custom-genre > span { grid-column: 1 / -1; }
  .wizard-template-list label { grid-template-columns: minmax(0, 1fr); gap: 4px; padding-block: var(--u3); }
  .wizard-review dl { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .wizard-review dl > div:nth-child(3) { border-top: var(--hair) solid var(--line); border-left: 0; padding-left: 0; }
  .wizard-review dl > div:nth-child(4) { border-top: var(--hair) solid var(--line); }
  .wizard-actions { flex-wrap: wrap; }
}
</style>
