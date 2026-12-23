<script setup lang="ts">
/** 文档 / 导入笔记主面板：标题、自动保存、编辑/阅读、导入进度、反向链接。 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch, watchEffect } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useNotesStore, type NoteOut, type NoteSummary } from '@/stores/notes'
import { useKbsStore } from '@/stores/kbs'
import KiwiEditor from '@/components/editor/KiwiEditor.vue'
import type { ParagraphFormatRecord } from '@/components/editor/extensions/paragraphFormat'
import type { TextFormatRecord } from '@/components/editor/extensions/textFormat'
import EditorModeMenu from '@/components/editor/EditorModeMenu.vue'
import {
  resolveOrderedListStyle,
  type OrderedListStyleKey,
} from '@/components/editor/orderedListStyles'
import EditorPageSettings from '@/components/editor/EditorPageSettings.vue'
import NoteAgentPanel from '@/components/editor/NoteAgentPanel.vue'
import NoteReadingTools from '@/components/notes/reading/NoteReadingTools.vue'
import OriginalFileViewer from '@/components/notes/OriginalFileViewer.vue'
import NoteHistoryDialog from '@/components/notes/NoteHistoryDialog.vue'
import NoteLockDialog from '@/components/notes/NoteLockDialog.vue'
import WordPreview from '@/components/editor/WordPreview.vue'
import MarkdownView from '@/components/editor/MarkdownView.vue'
import KiwiIcon from '@/components/ui/KiwiIcon.vue'
import KiwiProgress from '@/components/ui/KiwiProgress.vue'
import NoteTitleBreadcrumb from '@/components/notes/NoteTitleBreadcrumb.vue'
import NoteEmojiButton from '@/components/notes/NoteEmojiButton.vue'
import NoteTagButton from '@/components/notes/NoteTagButton.vue'
import { useAutosave } from '@/composables/useAutosave'
import { useSaveShortcut } from '@/composables/useSaveShortcut'
import { useCitationAnchor } from '@/composables/useCitationAnchor'
import { useFindHighlight } from '@/composables/useFindHighlight'
import { useNoteFindStore } from '@/stores/noteFind'
import { useNotePanesStore } from '@/stores/notePanes'
import { stripLeadingTitleHeading } from '@/lib/wikiMarkdown'
import {
  resolveDocxPrefs,
  resolveEditorMode,
  resolvePagePrefs,
  type DocxPrefs,
  type EditorMode,
  type PagePrefs,
} from '@/components/editor/modes'
import { downloadNoteDocx } from '@/components/editor/docx'
import { request } from '@/api/client'
import { toast } from '@/components/ui/toast'

const props = withDefaults(
  defineProps<{
    note: NoteOut
    /** 位于分栏窗口内：不再提供「分栏」入口，避免嵌套。 */
    inPane?: boolean
    /** 是否为活动窗口：Ctrl/⌘+S 只保存活动窗口。 */
    active?: boolean
  }>(),
  { inPane: false, active: true },
)
const emit = defineEmits<{
  (e: 'open-info'): void
  (e: 'open-backlink', noteId: string, mentionId?: string): void
}>()
const notes = useNotesStore()
const panes = useNotePanesStore()
const kbs = useKbsStore()
const router = useRouter()
const route = useRoute()
const paneRef = ref<HTMLElement | null>(null)

const title = ref(props.note.title)
const body = ref(props.note.body_md || '')

// ---------- 多视图：编辑 / 大纲 / 分栏 / 阅读（按笔记 ID 持久化） ----------
type DocView = 'edit' | 'outline' | 'read'
type ViewButtonId = DocView | 'panes'

const VIEW_KEY = `kiwi.note.view.${props.note.id}`
const DOC_VIEWS: { id: ViewButtonId; label: string; icon: string; hint: string }[] = [
  { id: 'edit', label: '编辑', icon: 'edit', hint: '全宽编辑，聚焦写作' },
  { id: 'outline', label: '大纲', icon: 'listTree', hint: '左侧大纲，滚动高亮、点击跳转' },
  { id: 'panes', label: '分栏', icon: 'columns', hint: '并列打开多个笔记' },
  { id: 'read', label: '阅读', icon: 'bookOpen', hint: '纯渲染阅读，适合长文回顾' },
]

function initialView(): DocView {
  try {
    const saved = localStorage.getItem(VIEW_KEY)
    // 旧的「分屏」已由分栏替代：历史值回退到编辑态。
    if (saved === 'split') {
      localStorage.setItem(VIEW_KEY, 'edit')
      return 'edit'
    }
    if (saved === 'edit' || saved === 'outline' || saved === 'read') {
      return saved
    }
  } catch {
    /* 隐私模式下忽略 */
  }
  // 待办收件箱的核心操作是勾选任务；阅读态会禁用复选框，因此默认进入可编辑态。
  if (props.note.props_json?.todo_hub) return 'edit'
  return props.note.view_mode === 'read' ? 'read' : 'edit'
}

const viewMode = ref<DocView>(initialView())
const readMode = computed(() => viewMode.value === 'read')
const showOutline = computed(() => viewMode.value === 'outline')
/** 阅读模式内的目录开关：不切换到「大纲」视图也能临时看目录。 */
const readOutlineOpen = ref(false)
const editorOutline = computed(
  () => showOutline.value || (readMode.value && readOutlineOpen.value),
)

// 头部已经展示标题，阅读态与分屏预览不再重复渲染正文的首个同名一级标题。
const previewBody = computed(() => stripLeadingTitleHeading(body.value, title.value))
const readBody = computed(() => (readMode.value ? previewBody.value : body.value))

/** 栏内不显示「分栏」按钮：进入分栏会卸载当前窗口，语义上递归。 */
const viewButtons = computed(() =>
  props.inPane ? DOC_VIEWS.filter((view) => view.id !== 'panes') : DOC_VIEWS,
)

function setView(mode: ViewButtonId) {
  if (mode === 'panes') {
    if (window.matchMedia('(max-width: 767px)').matches) {
      toast.info('窄屏不支持分栏，请加宽窗口后重试')
      return
    }
    // 先落盘未保存正文，再切换到工作区分栏（本组件随外层视图切换卸载）。
    // 每次从单篇视图进入都从当前笔记重新开始，不复用上一次的分栏内容。
    void autosave.flushNow()
    panes.startFresh(props.note.kb_id, props.note.id)
    return
  }
  if (viewMode.value === mode) return
  try {
    localStorage.setItem(VIEW_KEY, mode)
  } catch {
    /* 隐私模式下忽略 */
  }
  viewMode.value = mode
  agentOpen.value = false
  if (mode !== 'read') {
    readZoom.value = 1
    readZen.value = false
    showPageSettings.value = false
  }
  void autosave.flushNow()
}

const backlinks = ref<NoteSummary[]>([])
const editorRef = ref<InstanceType<typeof KiwiEditor> | null>(null)
const noteFind = useNoteFindStore()

// 页内查找：正文命中交给编辑器装饰，查找条负责计数与滚动。
useFindHighlight(editorRef, () => props.note.id, () => props.note.body_md)

// ---------- 历史版本 ----------
const historyOpen = ref(false)
const lockOpen = ref(false)

async function openHistory() {
  // 先把待保存内容落库，手动检查点才能包含最新编辑。
  await autosave.flushNow()
  historyOpen.value = true
}

function onHistoryRestored(note: NoteOut) {
  title.value = note.title
  body.value = note.body_md || ''
  paragraphFormats.value = Array.isArray(note.props_json?.paragraph_formats)
    ? (note.props_json?.paragraph_formats as ParagraphFormatRecord[])
    : []
  textFormats.value = Array.isArray(note.props_json?.text_formats)
    ? (note.props_json?.text_formats as TextFormatRecord[])
    : []
  lastSentTitle = note.title
  lastSentBody = note.body_md || ''
  void loadBacklinks()
}

// ---------- 反向链接浮层：直接展示列表，不再打开右侧信息面板 ----------
const backlinkOpen = ref(false)
const backlinkTrigger = ref<HTMLElement | null>(null)
const backlinkPos = ref({ left: '0px', top: '0px' })

/**
 * 浮层挂到 <html> 下：外层用视口坐标定位，内层单独应用 --ui-scale。
 * 若把 zoom 加在定位元素本身，left/top 会一起被放大，在 4K 下会飘到右下方。
 */
function backlinkScale(): number {
  const raw = getComputedStyle(document.documentElement).getPropertyValue('--ui-scale')
  const value = Number.parseFloat(raw)
  return Number.isFinite(value) && value > 0 ? value : 1
}

function placeBacklinks() {
  if (!backlinkOpen.value) return
  const rect = backlinkTrigger.value?.getBoundingClientRect()
  if (!rect) return
  const scale = backlinkScale()
  const width = 320 * scale
  const height = 340 * scale
  backlinkPos.value = {
    left: `${Math.max(8, Math.min(rect.right - width, window.innerWidth - width - 8))}px`,
    top: `${Math.max(8, Math.min(rect.bottom + 6, window.innerHeight - height))}px`,
  }
}

function toggleBacklinks() {
  backlinkOpen.value = !backlinkOpen.value
}

function closeBacklinks() {
  backlinkOpen.value = false
}

function onBacklinkKey(event: KeyboardEvent) {
  if (event.key === 'Escape') closeBacklinks()
}

function openBacklink(link: NoteSummary) {
  closeBacklinks()
  emit('open-backlink', link.id, props.note.id)
}

/** 引用上下文是正文切片，去掉 Markdown 标记后只保留可读摘要。 */
function backlinkContext(raw?: string): string {
  if (!raw) return ''
  const text = raw
    .replace(/!\[([^\]]*)\]\([^)\n]*(?:\)|$)/g, '$1')
    .replace(/\[@([^\]]+)\]\([^)\n]*(?:\)|$)/g, '@$1')
    .replace(/\[([^\]]+)\]\([^)\n]*(?:\)|$)/g, '$1')
    .replace(/\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?/g, ' ')
    .replace(/(^|\s)[-+]\s+/g, ' ')
    .replace(/[#>*_`|]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
  return text.length > 150 ? `${text.slice(0, 150)}…` : text
}

watch(backlinkOpen, (value) => {
  if (value) {
    placeBacklinks()
    window.addEventListener('keydown', onBacklinkKey)
  } else {
    window.removeEventListener('keydown', onBacklinkKey)
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onBacklinkKey)
  window.clearTimeout(hubRefreshTimer)
})

// ---------- 阅读演示层 ----------
const readingAreaRef = ref<HTMLElement | null>(null)
/** 阅读模式下的实际滚动容器：演示层覆盖其上，需要把滚轮事件转发给它。 */
const readingScrollRef = ref<HTMLElement | null>(null)
const readZoom = ref(1)
const readZen = ref(false)

useCitationAnchor(readingScrollRef)

// ---------- 编辑器模式 ----------
const modeOverride = ref<EditorMode | null>(null)
const editorMode = computed(
  () => modeOverride.value ?? resolveEditorMode(props.note.kind, props.note.props_json),
)
// Agent 底部指令栏：Simple 由工具栏 Agent 按钮控制，Notion 通过 /ai 唤起
const agentOpen = ref(false)
const agentMode = computed(
  () =>
    (editorMode.value === 'simple' || editorMode.value === 'notion') &&
    agentOpen.value &&
    !readMode.value,
)
watch(editorMode, () => {
  agentOpen.value = false
})
const exporting = ref(false)
const docxPrefs = computed(() => resolveDocxPrefs(props.note.props_json?.docx_prefs))
/** 内置演示库默认全宽阅读；笔记里显式保存过纸宽时仍按用户设置显示。 */
const isBuiltinKb = computed(
  () => kbs.kbs.find((kb) => kb.id === props.note.kb_id)?.is_builtin === true,
)
const pagePrefs = computed(() =>
  resolvePagePrefs(props.note.props_json?.page_prefs, isBuiltinKb.value ? 'full' : 'wide'),
)
/** 多级有序列表编号样式按笔记持久化，编辑 / 阅读 / 分屏共用。 */
const orderedListStyle = computed(() =>
  resolveOrderedListStyle(props.note.props_json?.ordered_list_style),
)

/** DOCX 段落级排版：编辑器回传、随自动保存写入 props_json.paragraph_formats。 */
const paragraphFormats = ref<ParagraphFormatRecord[]>(
  Array.isArray(props.note.props_json?.paragraph_formats)
    ? (props.note.props_json?.paragraph_formats as ParagraphFormatRecord[])
    : [],
)
/** 字符级字体 / 字号：只记录选中的文字片段。 */
const textFormats = ref<TextFormatRecord[]>(
  Array.isArray(props.note.props_json?.text_formats)
    ? (props.note.props_json?.text_formats as TextFormatRecord[])
    : [],
)

const showPageSettings = ref(false)

// 退出阅读模式时收起演示工具与页面设置
watch(readMode, (on) => {
  if (on) return
  readZoom.value = 1
  readZen.value = false
  showPageSettings.value = false
})

async function onDocxPrefs(prefs: DocxPrefs) {
  try {
    await notes.updateNote(props.note.id, { props_json: { docx_prefs: prefs } })
  } catch (e: any) {
    toast.error(e.message || '保存页面设置失败')
  }
}

async function onPagePrefs(prefs: PagePrefs) {
  try {
    await notes.updateNote(props.note.id, { props_json: { page_prefs: prefs } })
  } catch (e: any) {
    toast.error(e.message || '保存页面设置失败')
  }
}

/** 页面设置里的快捷入口：关闭侧栏后直接把光标放到纸张页眉 / 页脚 */
async function editHeaderOnPage() {
  showPageSettings.value = false
  await nextTick()
  editorRef.value?.startHeaderEdit()
}

async function editFooterOnPage() {
  showPageSettings.value = false
  await nextTick()
  editorRef.value?.startFooterEdit()
}

async function setEditorMode(mode: EditorMode) {
  modeOverride.value = mode
  try {
    await notes.updateNote(props.note.id, { props_json: { editor_mode: mode } })
  } catch (e: any) {
    modeOverride.value = null
    toast.error(e.message || '保存编辑器模式失败')
  }
}

function onAgentApply(payload: {
  text: string
  range: { from: number; to: number } | null
}) {
  editorRef.value?.insertMarkdown(payload.text, payload.range)
}

async function exportDocx() {
  exporting.value = true
  try {
    await downloadNoteDocx(
      props.note.id,
      kbs.currentKbId,
      title.value,
      notes.noteHeaders(props.note.id),
    )
    toast.success('Word 文档已导出')
  } catch (e: any) {
    toast.error(e.message || '导出失败')
  } finally {
    exporting.value = false
  }
}

let lastSentTitle = ''
let lastSentBody = ''

const autosave = useAutosave(async () => {
  const patch = {
    title: title.value.trim() || '无标题文档',
    body_md: body.value,
    view_mode: readMode.value ? 'read' : 'edit',
    props_json: {
      paragraph_formats: paragraphFormats.value,
      text_formats: textFormats.value,
    },
  }
  lastSentTitle = patch.title
  lastSentBody = patch.body_md
  await notes.updateNote(props.note.id, patch)
  void loadBacklinks()
  scheduleHubRefresh()
})

useSaveShortcut(
  () => autosave.flushNow(),
  () => props.active,
)

/** 切换编号样式：先落盘未保存的正文，避免 props 回写覆盖正在输入的内容。 */
async function setOrderedListStyle(key: OrderedListStyleKey) {
  if (key === orderedListStyle.value) return
  try {
    await autosave.flush()
    await notes.updateNote(props.note.id, {
      props_json: { ordered_list_style: key },
    })
  } catch (e: any) {
    toast.error(e.message || '保存编号样式失败')
  }
}

const liveStatus = computed(() =>
  notes.importNoteId === props.note.id ? notes.importStatus : null,
)
interface ImportMeta {
  status?: string
  progress?: number
  error?: string | null
  readonly?: boolean
  filename?: string
  content_type?: string
  size?: number
  media_url?: string
}
const importInfo = computed<ImportMeta | null>(() => {
  const fromNote = (props.note.props_json?.import as ImportMeta | undefined) ?? null
  return liveStatus.value ?? fromNote
})
const isImport = computed(() => props.note.kind === 'import')
/** 只读导入：不渲染编辑器，直接展示原始文件。 */
const readonlyImport = computed(
  () => isImport.value && (!!props.note.props_json?.readonly || !!importInfo.value?.readonly),
)
const importFilename = computed(() => importInfo.value?.filename || props.note.title || '原始文件')
const importContentType = computed(() => importInfo.value?.content_type || '')
const importSize = computed(() => Number(importInfo.value?.size) || 0)

// ---------- 待办收件箱：正向汇总 / 逆向追溯 ----------
const isTodoHub = computed(() => !!props.note.props_json?.todo_hub)
const todoHubNoteId = computed(() => String(props.note.props_json?.todo_hub_note_id || ''))
const todoHubTitle = computed(() => String(props.note.props_json?.todo_hub_title || '收件箱'))
const todoOpenCount = computed(() => Number(props.note.props_json?.todo_open_count) || 0)
const todoDoneCount = computed(() => Number(props.note.props_json?.todo_done_count) || 0)
const todoLastSync = computed(() => String(props.note.props_json?.todo_last_sync_at || ''))
const todoSyncLabel = computed(() => {
  const raw = todoLastSync.value
  if (!raw) return '尚未同步'
  const time = new Date(raw).getTime()
  if (Number.isNaN(time)) return '尚未同步'
  const diff = Date.now() - time
  if (diff < 60_000) return '刚刚同步'
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前同步`
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前同步`
  return `${Math.floor(diff / 86_400_000)} 天前同步`
})
const syncingTodos = ref(false)

async function syncTodosNow() {
  const kbId = kbs.currentKbId
  if (!kbId || syncingTodos.value) return
  syncingTodos.value = true
  try {
    const result = await request<{
      ok: boolean
      open?: number
      done?: number
      created?: number
      updated?: number
      error?: string
    }>(`/kbs/${kbId}/todos/sync`, { method: 'POST' })
    if (!result.ok) throw new Error(result.error || '同步失败')
    await notes.fetchNote(props.note.id, { force: true })
    if (todoHubNoteId.value && todoHubNoteId.value !== props.note.id) {
      // 来源笔记：刷新树以更新收件箱入口状态。
      await notes.fetchTree()
    }
    toast.success(
      `待办已同步：${result.open ?? 0} 项待办，${result.done ?? 0} 项已完成`,
    )
  } catch (e: any) {
    toast.error(e.message || '同步待办失败')
  } finally {
    syncingTodos.value = false
  }
}

function openTodoHub() {
  if (!todoHubNoteId.value) return
  void router.push(`/notes/${todoHubNoteId.value}`)
}

/**
 * 勾选收件箱后，后端会在约 2.5s 后重新汇总并回写来源。
 * 这里延迟刷新一次，让完成数 / 排序和来源同步结果自动落到界面上。
 * 用序号防止连续勾选时旧请求覆盖新内容。
 */
let hubRefreshTimer: number | undefined
let hubRefreshSeq = 0
function scheduleHubRefresh() {
  if (!isTodoHub.value) return
  hubRefreshSeq += 1
  const seq = hubRefreshSeq
  window.clearTimeout(hubRefreshTimer)
  hubRefreshTimer = window.setTimeout(async () => {
    if (seq !== hubRefreshSeq) return
    try {
      const fresh = await notes.fetchNote(props.note.id, { force: true })
      if (seq !== hubRefreshSeq) return
      title.value = fresh.title
      body.value = fresh.body_md || ''
      lastSentTitle = fresh.title
      lastSentBody = fresh.body_md || ''
    } catch {
      /* 后台同步可能稍晚；用户仍可点「立即同步」 */
    }
  }, 3200)
}
const sourceOpen = ref(false)
const importing = computed(() => {
  if (!isImport.value) return false
  const status = importInfo.value?.status
  return status === 'parsing' || status === 'importing' || (!status && !body.value)
})
const importFailed = computed(() => isImport.value && importInfo.value?.status === 'failed')
const progressPct = computed(() =>
  Math.round((importInfo.value?.progress ?? 0) * 100),
)

// 页内替换：只有可编辑的正文才注册执行器，替换走编辑器事务并进入撤销历史。
watchEffect(() => {
  const available = !readMode.value && !importing.value && !readonlyImport.value
  noteFind.registerReplaceHandler(
    props.note.id,
    available
      ? (replacement, all) =>
          editorRef.value?.replaceSearchMatches(
            noteFind.query.trim(),
            replacement,
            noteFind.activeIndex,
            all,
          ) ?? 0
      : null,
  )
})
onBeforeUnmount(() => noteFind.registerReplaceHandler(props.note.id, null))

// 阅读模式使用演示层，原始文件分栏在阅读态下收起。
watch(readMode, (on) => {
  if (on) sourceOpen.value = false
})

const updatedText = computed(() => {
  const raw = props.note.updated_at
  if (!raw) return ''
  const d = new Date(raw)
  return `更新于 ${d.toLocaleDateString('zh-CN')} ${d.toLocaleTimeString('zh-CN', {
    hour: '2-digit',
    minute: '2-digit',
  })}`
})

/** 超长文档阅读时改用轻量 Markdown 渲染：ProseMirror 解析整篇正文在平板
 * 上会明显卡顿，只读预览不需要编辑器节点树。 */
const HUGE_READ_CHARS = 120_000
const liteRead = computed(
  () =>
    readMode.value &&
    !importing.value &&
    editorMode.value !== 'docx' &&
    readBody.value.length > HUGE_READ_CHARS,
)
const liteReadChars = computed(() => readBody.value.length.toLocaleString('zh-CN'))

watch(
  () => props.note.body_md,
  (val) => {
    if (val === body.value || val === lastSentBody) return
    if (autosave.saving.value) return
    body.value = val
  },
)
watch(
  () => props.note.title,
  (val) => {
    if (val === title.value || val === lastSentTitle) return
    if (autosave.saving.value) return
    title.value = val
  },
)

function onBody(md: string) {
  body.value = md
  autosave.schedule()
}
function onParagraphFormats(formats: ParagraphFormatRecord[]) {
  paragraphFormats.value = formats
  autosave.schedule()
}
function onTextFormats(formats: TextFormatRecord[]) {
  textFormats.value = formats
  autosave.schedule()
}
function onTitleInput() {
  autosave.schedule()
}

// ---------- Word 预览（DOCX 模式，右侧分栏展示导出后的分页效果） ----------
const wordPreview = ref(false)
const wordPreviewVersion = ref(0)
const wordPreviewRef = ref<InstanceType<typeof WordPreview> | null>(null)
/** Word 分栏时工具栏移到分栏上方，横跨正文与预览两栏。 */
const docxToolbarExternal = computed(
  () => !readMode.value && editorMode.value === 'docx' && !agentMode.value,
)
/** 预览页与正文纸张顶部对齐：按正文纸张在滚动内容中的偏移计算。 */
const previewTop = ref(24)
let previewResizeObserver: ResizeObserver | null = null

/** 4K 缩放下 getBoundingClientRect 被放大，换算成未缩放的 CSS 像素。 */
function uiScale(): number {
  const raw = getComputedStyle(document.documentElement).getPropertyValue('--ui-scale')
  const value = Number.parseFloat(raw)
  return Number.isFinite(value) && value > 0 ? value : 1
}

function syncPreviewTop() {
  const area = readingAreaRef.value
  const scroller = readingScrollRef.value
  const pane = area?.querySelector('.word-preview-pane') as HTMLElement | null
  const sheet = scroller?.querySelector('.editor-sheet') as HTMLElement | null
  if (!area || !scroller || !sheet || !pane) {
    previewTop.value = 24
    return
  }
  const header = pane.querySelector('header') as HTMLElement | null
  const wrapper = pane.querySelector('.kiwi-docx-wrapper') as HTMLElement | null
  const sheetOffset =
    (sheet.getBoundingClientRect().top - scroller.getBoundingClientRect().top) / uiScale() +
    scroller.scrollTop
  const chrome =
    (header?.offsetHeight ?? 0) +
    (wrapper ? Number.parseFloat(getComputedStyle(wrapper).paddingTop) || 0 : 0)
  previewTop.value = Math.max(0, Math.round(sheetOffset - chrome))
}

/* ---------- 正文与预览同步滚动（按可滚动高度比例对齐） ---------- */
let scrollSyncLock = 0

function scrollRatio(el: HTMLElement): number {
  const max = el.scrollHeight - el.clientHeight
  return max > 0 ? el.scrollTop / max : 0
}

function syncScrollTo(el: HTMLElement | null | undefined, ratio: number) {
  if (!el) return
  const max = el.scrollHeight - el.clientHeight
  if (max <= 0) return
  const target = ratio * max
  if (Math.abs(el.scrollTop - target) < 2) return
  scrollSyncLock = Date.now() + 120
  el.scrollTop = target
}

function onEditorScroll() {
  if (!wordPreview.value || Date.now() < scrollSyncLock) return
  const preview = wordPreviewRef.value?.scrollEl
  if (!preview) return
  syncScrollTo(preview, scrollRatio(readingScrollRef.value as HTMLElement))
}

function onPreviewScroll(ratio: number) {
  if (!wordPreview.value || Date.now() < scrollSyncLock) return
  syncScrollTo(readingScrollRef.value, ratio)
}

function onPreviewRendered() {
  void nextTick(() => {
    syncPreviewTop()
    // 打开预览时按正文当前位置对齐
    const preview = wordPreviewRef.value?.scrollEl
    if (preview && readingScrollRef.value) {
      const ratio = scrollRatio(readingScrollRef.value)
      const max = preview.scrollHeight - preview.clientHeight
      if (max > 0) preview.scrollTop = ratio * max
    }
  })
}

async function toggleWordPreview() {
  if (wordPreview.value) {
    wordPreview.value = false
    return
  }
  await autosave.flushNow()
  wordPreview.value = true
  wordPreviewVersion.value += 1
}

// 预览打开后按正文纸张顶部对齐；窗口尺寸变化时重新对齐。
watch(wordPreview, async (open) => {
  previewResizeObserver?.disconnect()
  previewResizeObserver = null
  if (!open) return
  await nextTick()
  syncPreviewTop()
  const area = readingAreaRef.value
  if (area && typeof ResizeObserver !== 'undefined') {
    previewResizeObserver = new ResizeObserver(syncPreviewTop)
    previewResizeObserver.observe(area)
  }
})

function onWindowResize() {
  if (wordPreview.value) syncPreviewTop()
}

onMounted(() => window.addEventListener('resize', onWindowResize))
onBeforeUnmount(() => {
  window.removeEventListener('resize', onWindowResize)
  previewResizeObserver?.disconnect()
  if (prefsPreviewTimer !== null) window.clearTimeout(prefsPreviewTimer)
  clearCiteTimers()
  searchSeq += 1
  if (searchRetry !== null) window.clearTimeout(searchRetry)
  releaseSearchHighlight()
})

// 自动保存完成后刷新预览，保证预览与正文同步
watch(
  () => autosave.revision.value,
  () => {
    if (wordPreview.value) wordPreviewVersion.value += 1
  },
)

// 纸张 / 页眉页脚设置变化时刷新预览（滑杆连续触发，做一次防抖）
let prefsPreviewTimer: number | null = null
watch(
  docxPrefs,
  () => {
    if (!wordPreview.value) return
    if (prefsPreviewTimer !== null) window.clearTimeout(prefsPreviewTimer)
    prefsPreviewTimer = window.setTimeout(() => {
      prefsPreviewTimer = null
      wordPreviewVersion.value += 1
    }, 500)
  },
  { deep: true },
)

// 离开阅读模式 / 切换编辑器模式时收起预览
watch([readMode, editorMode], () => {
  wordPreview.value = false
})

function focusBody() {
  if (!readMode.value) editorRef.value?.focus()
}

async function loadBacklinks() {
  try {
    backlinks.value = await notes.getBacklinks(props.note.id)
  } catch {
    backlinks.value = []
  }
}

/* ---------- 反向链接跳转：定位并高亮正文中的引用位置 ---------- */
let citeSeq = 0
let citeRetry: number | null = null
let citeFlashTimer: number | null = null

function clearCiteTimers() {
  if (citeRetry !== null) {
    window.clearTimeout(citeRetry)
    citeRetry = null
  }
  if (citeFlashTimer !== null) {
    window.clearTimeout(citeFlashTimer)
    citeFlashTimer = null
  }
}

function locateMention(raw: string, attempt = 0) {
  const id = raw.trim()
  if (!id) return
  const seq = ++citeSeq
  if (citeRetry !== null) {
    window.clearTimeout(citeRetry)
    citeRetry = null
  }
  const find = () => {
    if (seq !== citeSeq) return
    const root = paneRef.value
    const target = root?.querySelector<HTMLElement>(
      `[data-type="mention"][data-id="${CSS.escape(id)}"]`,
    )
    if (target) {
      root
        ?.querySelectorAll('.kiwi-cite-flash')
        .forEach((el) => el.classList.remove('kiwi-cite-flash'))
      target.classList.add('kiwi-cite-flash')
      target.scrollIntoView({ block: 'center', behavior: 'smooth' })
      if (citeFlashTimer !== null) window.clearTimeout(citeFlashTimer)
      citeFlashTimer = window.setTimeout(() => {
        target.classList.remove('kiwi-cite-flash')
        citeFlashTimer = null
      }, 2300)
      return
    }
    // 编辑器 / 只读渲染尚未完成时短暂重试，避免跳转落空。
    if (attempt < 26) {
      citeRetry = window.setTimeout(() => {
        citeRetry = null
        locateMention(id, attempt + 1)
      }, 150)
    }
  }
  void nextTick(find)
}

watch(
  () => [route.query.mention, route.query.t, props.note.id],
  () => {
    const mention = route.query.mention
    if (typeof mention === 'string' && mention) locateMention(mention)
  },
  { immediate: true },
)

/* ---------- 搜索结果跳转：定位关键词并高亮命中位置 ---------- */
const SEARCH_HIGHLIGHT = 'kiwi-search-hit'
const SEARCH_HIGHLIGHT_MS = 4200
let searchSeq = 0
let searchRetry: number | null = null
let searchFlashTimer: number | null = null
let searchKeepAlive: number | null = null
let searchScrollRetry: number | null = null
let searchTerm = ''
let searchSelectionUsed = false

type HighlightRegistry = {
  set: (name: string, highlight: unknown) => void
  delete: (name: string) => void
}
type HighlightCtor = new (...ranges: Range[]) => unknown

/** CSS Custom Highlight API；旧浏览器返回 null，走原生选区降级。 */
function highlightRegistry(): HighlightRegistry | null {
  const css = window.CSS as unknown as { highlights?: HighlightRegistry } | undefined
  const HighlightImpl = (window as unknown as { Highlight?: HighlightCtor }).Highlight
  return css?.highlights && HighlightImpl ? css.highlights : null
}

function releaseSearchHighlight() {
  if (searchFlashTimer !== null) {
    window.clearTimeout(searchFlashTimer)
    searchFlashTimer = null
  }
  if (searchKeepAlive !== null) {
    window.clearInterval(searchKeepAlive)
    searchKeepAlive = null
  }
  if (searchScrollRetry !== null) {
    window.clearTimeout(searchScrollRetry)
    searchScrollRetry = null
  }
  searchTerm = ''
  highlightRegistry()?.delete(SEARCH_HIGHLIGHT)
  editorRef.value?.clearSearchHighlight()
  if (searchSelectionUsed) {
    window.getSelection()?.removeAllRanges()
    searchSelectionUsed = false
  }
}

function scheduleSearchClear() {
  if (searchFlashTimer !== null) window.clearTimeout(searchFlashTimer)
  searchFlashTimer = window.setTimeout(releaseSearchHighlight, SEARCH_HIGHLIGHT_MS)
}

/**
 * 编辑器挂载晚于路由切换时，装饰节点会先出现在尚未连接的编辑器 DOM 里；
 * 因此从实时面板重新查询，等节点真正插入页面后再滚动。
 */
function scrollToSearchHit(attempt = 0) {
  if (searchScrollRetry !== null) {
    window.clearTimeout(searchScrollRetry)
    searchScrollRetry = null
  }
  const hit = paneRef.value?.querySelector<HTMLElement>('.kiwi-search-hit')
  if (hit) {
    hit.scrollIntoView({ block: 'center', behavior: 'smooth' })
    return
  }
  if (attempt >= 20) return
  searchScrollRetry = window.setTimeout(() => {
    searchScrollRetry = null
    scrollToSearchHit(attempt + 1)
  }, 80)
}

/** 正文中查找关键词：先按完整搜索词匹配，没有再逐个词匹配。 */
function findTermRanges(root: HTMLElement, raw: string): Range[] {
  const keyword = raw.trim()
  const candidates = [keyword, ...keyword.split(/\s+/)].filter(
    (term, index, list) => !!term && list.indexOf(term) === index,
  )
  const nodes: Text[] = []
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      const parent = (node as Text).parentElement
      if (!parent) return NodeFilter.FILTER_REJECT
      // 提及、分页符等自定义节点内部不是可读正文。
      if (parent.closest('[contenteditable="false"], .kiwi-page-break, script, style')) {
        return NodeFilter.FILTER_REJECT
      }
      return node.nodeValue?.trim() ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT
    },
  })
  while (walker.nextNode()) nodes.push(walker.currentNode as Text)

  for (const term of candidates) {
    const needle = term.toLocaleLowerCase()
    const ranges: Range[] = []
    for (const node of nodes) {
      const haystack = (node.nodeValue || '').toLocaleLowerCase()
      let from = 0
      while (ranges.length < 200) {
        const index = haystack.indexOf(needle, from)
        if (index < 0) break
        const range = document.createRange()
        range.setStart(node, index)
        range.setEnd(node, index + term.length)
        ranges.push(range)
        from = index + needle.length
      }
      if (ranges.length >= 200) break
    }
    if (ranges.length) return ranges
  }
  return []
}

function applySearchHighlight(ranges: Range[], keyword: string) {
  const first = ranges[0]
  first.startContainer.parentElement?.scrollIntoView({ block: 'center', behavior: 'smooth' })
  const registry = highlightRegistry()
  const HighlightImpl = (window as unknown as { Highlight?: HighlightCtor }).Highlight
  if (registry && HighlightImpl) {
    registry.set(SEARCH_HIGHLIGHT, new HighlightImpl(...ranges))
    // 编辑器异步重渲染会替换文本节点，旧的 Range 随之折叠；持续按当前正文重算，
    // 保证高亮在整个展示窗口内都看得见。
    searchTerm = keyword
    if (searchKeepAlive !== null) window.clearInterval(searchKeepAlive)
    searchKeepAlive = window.setInterval(() => {
      if (!searchTerm) return
      const root = paneRef.value?.querySelector<HTMLElement>('.kiwi-editor .ProseMirror')
      if (!root) return
      const next = findTermRanges(root, searchTerm)
      if (next.length) highlightRegistry()?.set(SEARCH_HIGHLIGHT, new HighlightImpl(...next))
    }, 350)
  } else {
    // 不支持 Highlight API 时至少用原生选区标出第一处。
    const selection = window.getSelection()
    selection?.removeAllRanges()
    selection?.addRange(first)
    searchSelectionUsed = true
  }
  scheduleSearchClear()
}

function locateSearchTerm(raw: string, attempt = 0) {
  const keyword = raw.trim()
  if (!keyword) return
  const seq = ++searchSeq
  if (searchRetry !== null) {
    window.clearTimeout(searchRetry)
    searchRetry = null
  }
  const retry = () => {
    if (attempt >= 26) return
    searchRetry = window.setTimeout(() => {
      searchRetry = null
      locateSearchTerm(keyword, attempt + 1)
    }, 150)
  }
  void nextTick(() => {
    if (seq !== searchSeq) return
    // 编辑器内优先走 ProseMirror 装饰：Firefox 对 contenteditable 里的
    // CSS Custom Highlight 不绘制，装饰节点则稳定可见。
    if (editorRef.value?.highlightSearchTerm(keyword)) {
      searchTerm = ''
      searchSelectionUsed = false
      scheduleSearchClear()
      scrollToSearchHit()
      return
    }
    const root = paneRef.value?.querySelector<HTMLElement>('.kiwi-editor .ProseMirror')
    if (!root) {
      retry()
      return
    }
    const ranges = findTermRanges(root, keyword)
    if (ranges.length) {
      applySearchHighlight(ranges, keyword)
      return
    }
    // 正文未命中时若标题包含关键词，选中标题里的对应片段。
    const needle = keyword.toLocaleLowerCase()
    const titleText = (title.value || '').toLocaleLowerCase()
    if (titleText.includes(needle)) {
      const input = paneRef.value?.querySelector<HTMLInputElement>(
        'input[placeholder="无标题文档"]',
      )
      if (input) {
        const at = input.value.toLocaleLowerCase().indexOf(needle)
        if (at >= 0) {
          input.focus()
          input.setSelectionRange(at, at + keyword.length)
        }
      }
    }
    // 编辑器 / 只读渲染尚未完成时短暂重试，避免跳转落空。
    retry()
  })
}

watch(
  () => [route.query.hl, route.query.t, props.note.id],
  () => {
    // 页内查找打开时由它接管高亮，避免两套关键词互相覆盖。
    if (noteFind.open) return
    const keyword = route.query.hl
    if (typeof keyword === 'string' && keyword) locateSearchTerm(keyword)
    else releaseSearchHighlight()
  },
  { immediate: true },
)

/* ---------- 待办跳转：从「待办汇总」定位并高亮来源任务 ---------- */
let todoSeq = 0
let todoRetry: number | null = null
let todoFlashTimer: number | null = null

function flashTodoTarget(target: HTMLElement) {
  const root = paneRef.value
  root
    ?.querySelectorAll('.kiwi-cite-flash')
    .forEach((el) => el.classList.remove('kiwi-cite-flash'))
  target.classList.add('kiwi-cite-flash')
  target.scrollIntoView({ block: 'center', behavior: 'smooth' })
  if (todoFlashTimer !== null) window.clearTimeout(todoFlashTimer)
  todoFlashTimer = window.setTimeout(() => {
    target.classList.remove('kiwi-cite-flash')
    todoFlashTimer = null
  }, 2300)
}

async function locateTodo(todoId: string) {
  const kbId = kbs.currentKbId
  if (!kbId) return
  const seq = ++todoSeq
  if (todoRetry !== null) {
    window.clearTimeout(todoRetry)
    todoRetry = null
  }
  try {
    const data = await request<{
      source_note_id: string
      source_kind: string
      source_ref: string
      source_text: string
      task_index: number
      plugin_block_index?: number
      plugin_point_id?: string
      plugin_point_index?: number
      plugin_point_time?: string
      plugin_point_summary?: string
      plugin_task_index?: number
    }>(`/kbs/${kbId}/todos/${todoId}`)
    if (seq !== todoSeq) return
    // 镜像可能已随来源改动而归属别的笔记：以服务端结果为准重新跳转一次。
    if (data.source_note_id !== props.note.id) {
      void router.replace({
        path: `/notes/${data.source_note_id}`,
        query: { todo: todoId, t: String(Date.now()) },
      })
      return
    }
    if (data.source_kind === 'database_row' && data.source_ref.startsWith('row:')) {
      void router.replace({
        path: `/notes/${data.source_note_id}`,
        query: { row: data.source_ref.slice(4) },
      })
      return
    }
    if (data.source_kind === 'plugin_task') {
      // 组件插件里的任务（如时间轴时间点正文）：先找到区块，再展开时间点，
      // 最后定位到时间点里的任务复选框。编辑态与阅读态的 DOM 容器不同。
      const blockIndex = Number(data.plugin_block_index ?? 0)
      const pointId = String(data.plugin_point_id || '')
      const pointIndex = Number(data.plugin_point_index ?? -1)
      const taskIndex = Number(data.plugin_task_index ?? -1)
      let expandClicked = false
      function retryPlugin(attempt: number, delay = 150) {
        if (attempt >= 26 || seq !== todoSeq) return
        todoRetry = window.setTimeout(() => {
          todoRetry = null
          attemptPlugin(attempt + 1)
        }, delay)
      }
      function attemptPlugin(attempt = 0) {
        if (seq !== todoSeq) return
        const blocks = Array.from(
          paneRef.value?.querySelectorAll<HTMLElement>(
            '[data-type="kiwi-plugin-block"], [data-kiwi-plugin-embed]',
          ) || [],
        )
        const block = blocks[blockIndex]
        if (!block) {
          retryPlugin(attempt)
          return
        }
        let point: HTMLElement | null = null
        if (pointId) {
          point =
            Array.from(
              block.querySelectorAll<HTMLElement>('[data-kiwi-point-id]'),
            ).find((el) => el.dataset.kiwiPointId === pointId) || null
        }
        if (!point && pointIndex >= 0) {
          point =
            block.querySelectorAll<HTMLElement>('.kiwi-timeline__item')[
              pointIndex
            ] || null
        }
        if (!point) {
          // 插件运行时 / 组件尚未挂载完成时继续等待，避免只闪一下空区块。
          if (attempt < 26) retryPlugin(attempt)
          else flashTodoTarget(block)
          return
        }
        const tasks = Array.from(
          point.querySelectorAll<HTMLElement>(
            'ul[data-type="taskList"] > li, li[data-type="taskItem"], li.task-list-item',
          ),
        )
        const target =
          (taskIndex >= 0 ? tasks[taskIndex] : undefined) || tasks[0]
        if (target) {
          // 嵌套编辑器初始化时可能重建任务节点，任务本身的高亮会随之丢失；
          // 时间点卡片由 Vue 托管，稳定可见，两处一起闪。
          const card =
            point.querySelector<HTMLElement>('.kiwi-timeline__card') || point
          flashTodoTarget(card)
          target.classList.add('kiwi-cite-flash')
          target.scrollIntoView({ block: 'center', behavior: 'smooth' })
          return
        }
        const expander = point.querySelector<HTMLElement>(
          'button[title="展开时间点"]',
        )
        if (expander && !expandClicked) {
          expandClicked = true
          expander.click()
          retryPlugin(attempt, 80)
          return
        }
        // 展开后嵌套编辑器初始化需要一点时间。
        if (expandClicked && attempt < 12) {
          retryPlugin(attempt, 80)
          return
        }
        flashTodoTarget(point)
      }
      void nextTick(() => attemptPlugin())
      return
    }
    if (data.task_index < 0) return
    const attemptScroll = (attempt = 0) => {
      if (seq !== todoSeq) return
      const items = Array.from(
        paneRef.value?.querySelectorAll<HTMLElement>(
          'ul[data-type="taskList"] > li, li[data-type="taskItem"], li.task-list-item',
        ) || [],
      )
      const target = items[data.task_index]
      if (!target) {
        // 编辑器 / 只读渲染尚未完成时短暂重试，避免跳转落空。
        if (attempt < 26) {
          todoRetry = window.setTimeout(() => {
            todoRetry = null
            attemptScroll(attempt + 1)
          }, 150)
        }
        return
      }
      flashTodoTarget(target)
    }
    void nextTick(() => attemptScroll())
  } catch (e: any) {
    if (seq === todoSeq) toast.error(e.message || '找不到来源任务')
  }
}

watch(
  () => [route.query.todo, route.query.t, props.note.id],
  () => {
    const todo = route.query.todo
    if (typeof todo === 'string' && todo) void locateTodo(todo)
  },
  { immediate: true },
)

onMounted(loadBacklinks)

/** 一键复制为 Markdown：优先取编辑器序列化结果，阅读态回落到已保存正文。 */
async function copyMarkdown() {
  const markdown = editorRef.value?.getMarkdown?.() ?? body.value ?? ''
  if (!markdown.trim()) {
    toast.info('当前笔记还没有可复制的内容')
    return
  }
  try {
    await navigator.clipboard.writeText(markdown)
    toast.success('已复制 Markdown')
  } catch {
    // 非安全上下文 / 剪贴板权限受限时回落
    const area = document.createElement('textarea')
    area.value = markdown
    area.style.position = 'fixed'
    area.style.opacity = '0'
    document.body.appendChild(area)
    area.select()
    try {
      document.execCommand('copy')
      toast.success('已复制 Markdown')
    } catch {
      toast.error('复制失败，请手动选择正文复制')
    } finally {
      area.remove()
    }
  }
}
</script>

<template>
  <div ref="paneRef" class="h-full flex flex-col">
    <header class="shrink-0 h-11 flex items-center gap-2 px-4 border-b border-slate-200/50 bg-white/40 max-md:gap-1.5 max-md:overflow-x-auto max-md:px-2">
      <NoteTitleBreadcrumb
        v-model:title="title"
        :note-id="note.id"
        :emoji="note.props_json?.emoji"
        :kind="note.kind"
        :folder-id="note.folder_id"
        placeholder="无标题文档"
        @input="onTitleInput"
      />
      <span
        v-if="isImport"
        class="shrink-0 rounded-md bg-orange-50 px-1.5 py-0.5 text-[10px] text-orange-500 border border-orange-100"
      >
        导入
      </span>
      <button
        v-if="!readonlyImport"
        type="button"
        class="inline-flex shrink-0 items-center justify-center rounded-lg p-1.5 text-slate-400 transition-colors hover:bg-kiwi-50 hover:text-kiwi-700"
        title="复制整篇笔记的 Markdown"
        aria-label="复制 Markdown"
        @click="copyMarkdown"
      >
        <KiwiIcon name="copy" :size="13" />
      </button>
      <button
        v-if="!readonlyImport"
        type="button"
        class="inline-flex shrink-0 items-center justify-center rounded-lg p-1.5 transition-colors"
        :class="
          note.is_locked
            ? 'text-amber-500 hover:bg-amber-50 hover:text-amber-600'
            : 'text-slate-400 hover:bg-kiwi-50 hover:text-kiwi-700'
        "
        :title="note.is_locked ? '密码锁已开启，可修改或移除' : '设置密码锁，保护笔记内容'"
        aria-label="密码锁"
        @click="lockOpen = true"
      >
        <KiwiIcon :name="note.is_locked ? 'lock' : 'unlock'" :size="13" />
      </button>
      <button
        v-if="!readonlyImport"
        type="button"
        class="inline-flex shrink-0 items-center justify-center rounded-lg p-1.5 text-slate-400 transition-colors hover:bg-kiwi-50 hover:text-kiwi-700"
        title="查看历史版本并还原"
        aria-label="历史版本"
        @click="openHistory"
      >
        <KiwiIcon name="layers" :size="13" />
      </button>
      <div class="flex-1" />
      <span class="shrink-0 whitespace-nowrap text-[10px] text-slate-400 tabular-nums">
        <template v-if="autosave.saving.value">
          <KiwiIcon name="loader" :size="10" spin class="inline -mt-px mr-1" />保存中…
        </template>
        <template v-else-if="autosave.savedAt.value">已保存 {{ autosave.savedAt.value }}</template>
      </span>
      <NoteTagButton :note="note" />
      <button
        v-if="isImport && !readonlyImport"
        type="button"
        class="inline-flex shrink-0 items-center gap-1 rounded-lg px-2 py-1 text-[10.5px] transition-colors"
        :class="
          sourceOpen
            ? 'bg-kiwi-50 text-kiwi-700'
            : 'text-slate-500 hover:bg-kiwi-50 hover:text-kiwi-700'
        "
        title="查看导入前的原始文件"
        :aria-expanded="sourceOpen"
        @click="sourceOpen = !sourceOpen"
      >
        <KiwiIcon name="fileImport" :size="12" />
        原文
      </button>
      <button
        v-if="backlinks.length"
        ref="backlinkTrigger"
        type="button"
        class="inline-flex shrink-0 items-center gap-1 rounded-lg px-2 py-1 text-[10.5px] transition-colors"
        :class="
          backlinkOpen
            ? 'bg-kiwi-50 text-kiwi-700'
            : 'text-slate-500 hover:bg-kiwi-50 hover:text-kiwi-700'
        "
        title="查看引用本文的笔记"
        :aria-expanded="backlinkOpen"
        @click="toggleBacklinks"
      >
        <KiwiIcon name="link2" :size="12" />
        反向链接
        <span class="tabular-nums text-slate-400">{{ backlinks.length }}</span>
      </button>
      <!-- 编辑 / 大纲 / 分栏 / 阅读：分栏为工作区入口，按笔记持久化其余视图 -->
      <div
        v-if="!readonlyImport"
        class="flex shrink-0 items-center rounded-lg border border-slate-200/80 bg-white/70 p-0.5"
      >
        <button
          v-for="view in viewButtons"
          :key="view.id"
          type="button"
          class="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[10.5px] transition-colors"
          :class="[
            viewMode === view.id
              ? 'bg-kiwi-50 font-medium text-kiwi-700'
              : 'text-slate-500 hover:bg-slate-50 hover:text-slate-700',
            view.id === 'panes' ? 'max-md:hidden' : '',
          ]"
          :title="view.hint"
          @click="setView(view.id)"
        >
          <KiwiIcon :name="view.icon" :size="12" />
          {{ view.label }}
        </button>
      </div>
      <template v-if="!readMode && !readonlyImport">
        <button
          v-if="editorMode === 'docx'"
          class="kiwi-btn-ghost !py-1 !px-2 !text-[11px]"
          title="导出 Word"
          :disabled="exporting"
          @click="exportDocx"
        >
          <KiwiIcon :name="exporting ? 'loader' : 'fileExport'" :size="13" :spin="exporting" />
          Word
        </button>
        <button
          type="button"
          class="kiwi-btn-ghost whitespace-nowrap !py-1 !px-2 !text-[11px]"
          :class="showPageSettings ? 'bg-kiwi-50 text-kiwi-700' : ''"
          title="页面设置"
          @click="showPageSettings = !showPageSettings"
        >
          <KiwiIcon name="settings" :size="13" />
          页面设置
        </button>
        <EditorModeMenu :mode="editorMode" @change="setEditorMode" />
      </template>
    </header>

    <!-- 反向链接浮层：列表直接展示，点击条目跳到正文引用位置 -->
    <Teleport to="html">
      <div
        v-if="backlinkOpen"
        class="fixed inset-0 z-[95]"
        @mousedown="closeBacklinks"
        @contextmenu.prevent="closeBacklinks"
      >
        <div class="absolute" :style="backlinkPos">
          <div
            class="w-[320px] rounded-xl border border-slate-200/80 bg-white/95 p-2.5 shadow-lifted backdrop-blur-xl animate-scale-in"
            :style="{ zoom: 'var(--ui-scale)' }"
            @mousedown.stop
          >
          <div class="mb-1.5 flex items-center justify-between px-1">
            <p class="text-[11.5px] font-medium text-slate-600">
              反向链接
              <span class="ml-1 text-[10px] font-normal text-slate-400">
                {{ backlinks.length }} 篇笔记引用了本文
              </span>
            </p>
            <button
              type="button"
              class="rounded p-0.5 text-slate-400 transition-colors hover:text-slate-600"
              title="关闭"
              @click="closeBacklinks"
            >
              <KiwiIcon name="close" :size="11" />
            </button>
          </div>
          <div class="max-h-[300px] space-y-0.5 overflow-y-auto">
            <button
              v-for="link in backlinks"
              :key="link.id"
              type="button"
              class="group w-full rounded-lg px-2 py-1.5 text-left transition-colors hover:bg-kiwi-50/70"
              :title="backlinkContext(link.context) || link.title"
              @click="openBacklink(link)"
            >
              <div class="flex items-center gap-1.5">
                <KiwiIcon name="link2" :size="10" class="shrink-0 text-kiwi-300" />
                <span class="truncate text-[11px] text-slate-600 group-hover:text-kiwi-700">
                  {{ link.title || '无标题' }}
                </span>
                <KiwiIcon
                  name="arrowUpRight"
                  :size="10"
                  class="ml-auto shrink-0 text-kiwi-400 opacity-0 transition-opacity group-hover:opacity-100"
                />
              </div>
              <p
                v-if="backlinkContext(link.context)"
                class="mt-0.5 line-clamp-2 pl-[17px] text-[9.5px] leading-relaxed text-slate-400"
              >
                {{ backlinkContext(link.context) }}
              </p>
            </button>
          </div>
          <p class="mt-1.5 border-t border-slate-100 px-1 pt-1.5 text-[9.5px] text-slate-300">
            点击条目打开来源笔记，并定位到引用位置
          </p>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- Word 分栏预览：工具栏横跨正文与预览两栏 -->
    <div v-if="docxToolbarExternal" class="shrink-0">
      <div class="w-full px-6 pt-6">
        <div id="note-docx-toolbar-slot" />
      </div>
    </div>

    <div
      ref="readingAreaRef"
      class="flex-1 min-h-0 relative flex"
      :class="{ 'reading-zen': readMode && readZen }"
    >
      <div
        ref="readingScrollRef"
        class="h-full min-w-0 flex-1 overflow-auto bg-slate-50/50"
        :class="readMode ? 'cursor-none' : ''"
        @scroll.passive="onEditorScroll"
      >
        <div v-if="readonlyImport" class="min-h-full">
          <OriginalFileViewer
            :note-id="note.id"
            :kb-id="kbs.currentKbId"
            :filename="importFilename"
            :content-type="importContentType"
            :size="importSize"
            embedded
            :zoom="readZoom"
          />
        </div>
        <div
          v-else
          class="mx-auto flex min-h-full w-full max-w-[1480px] flex-col px-6 max-md:px-1.5"
          :class="readMode ? 'pt-6 pb-28' : docxToolbarExternal ? 'pt-0 pb-6' : 'py-6'"
          :style="readMode ? { zoom: readZoom } : undefined"
        >
          <!-- 待办收件箱：自动汇总结果与来源追溯 -->
          <div
            v-if="isTodoHub || todoHubNoteId"
            class="mb-3 flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-xl border border-kiwi-200/70 bg-kiwi-50/60 px-3.5 py-2 text-[11.5px] text-slate-600"
          >
            <span class="flex items-center gap-1.5 font-medium text-kiwi-700">
              <KiwiIcon name="checkSquare" :size="13" />
              {{ isTodoHub ? '待办收件箱' : '待办已汇总' }}
            </span>
            <template v-if="isTodoHub">
              <span class="tabular-nums">{{ todoOpenCount }} 项待办</span>
              <span class="text-slate-300">·</span>
              <span class="tabular-nums text-slate-400">{{ todoDoneCount }} 项已完成</span>
              <span class="text-slate-300">·</span>
              <span class="text-slate-400">{{ todoSyncLabel }}</span>
            </template>
            <template v-else>
              <span class="text-slate-400">来源笔记的待办已收入</span>
              <button
                type="button"
                class="rounded px-1 font-medium text-kiwi-700 underline-offset-2 hover:underline"
                @click="openTodoHub"
              >
                {{ todoHubTitle }}
              </button>
            </template>
            <button
              type="button"
              class="ml-auto flex items-center gap-1 rounded-lg px-2 py-1 text-[10.5px] text-kiwi-600 transition-colors hover:bg-white/80 disabled:opacity-50"
              :disabled="syncingTodos"
              @click="syncTodosNow"
            >
              <KiwiIcon :name="syncingTodos ? 'loader' : 'refresh'" :size="11" :spin="syncingTodos" />
              {{ syncingTodos ? '同步中…' : '立即同步' }}
            </button>
          </div>

          <!-- 导入进度 -->
          <div
            v-if="importing || importFailed"
            class="mb-4 rounded-xl border px-3.5 py-3"
            :class="importFailed ? 'border-rose-200 bg-rose-50/70' : 'border-amber-200 bg-amber-50/60'"
          >
            <div class="flex items-center gap-2 text-[12px]">
              <KiwiIcon
                :name="importFailed ? 'alert' : 'loader'"
                :size="14"
                :spin="!importFailed"
                :class="importFailed ? 'text-rose-500' : 'text-amber-500'"
              />
              <span :class="importFailed ? 'text-rose-600' : 'text-amber-700'">
                {{
                  importFailed
                    ? '解析失败'
                    : importInfo?.status === 'ready'
                      ? '解析完成'
                      : '正在解析文档…'
                }}
              </span>
              <span v-if="!importFailed" class="ml-auto tabular-nums text-[11px] text-amber-600">
                {{ progressPct }}%
              </span>
            </div>
            <p v-if="importFailed" class="mt-1.5 text-[11px] leading-relaxed text-rose-500">
              {{ importInfo?.error || '未知错误' }}
            </p>
            <p v-else class="mt-1 text-[11px] text-amber-600/80">
              解析、切分与向量化在后台进行，完成后正文会自动填充；期间正文只读。
            </p>
            <KiwiProgress
              v-if="!importFailed"
              class="mt-2"
              :value="importInfo?.progress ?? 0"
              :status="importInfo?.status === 'ready' ? 'done' : 'running'"
            />
          </div>

          <div v-if="liteRead" class="mx-auto w-full max-w-[920px] flex-1 px-3 pb-24 pt-1">
            <div class="note-reading-sheet">
              <div class="flex items-center gap-1.5">
                <span
                  v-if="note.props_json?.emoji"
                  class="w-9 shrink-0 text-center text-[24px] leading-none"
                >{{ note.props_json.emoji }}</span>
                <h1
                  class="min-w-0 flex-1 text-[27px] leading-[1.22] font-semibold tracking-[-0.022em] text-slate-900"
                >
                  {{ title || '无标题文档' }}
                </h1>
              </div>
              <p class="mb-4 mt-3 flex items-center gap-1.5 text-[11px] text-slate-500">
                <span
                  class="h-1.5 w-1.5 shrink-0 rounded-full bg-gradient-to-br from-kiwi-300 to-kiwi-500"
                  aria-hidden="true"
                />
                {{ updatedText }}
              </p>
              <div
                class="mb-5 flex flex-wrap items-center gap-2 rounded-xl border border-amber-200/70 bg-amber-50/60 px-3 py-2 text-[11.5px] leading-relaxed text-amber-700"
              >
                <KiwiIcon name="alert" :size="12" />
                <span>
                  超长正文（{{ liteReadChars }} 字符）已启用轻量阅读模式，优先保证打开速度。
                </span>
                <button
                  type="button"
                  class="ml-auto rounded-md border border-amber-300/80 px-2 py-0.5 text-[11px] font-medium text-amber-800 transition hover:bg-amber-100"
                  @click="setView('edit')"
                >
                  切换编辑视图
                </button>
              </div>
              <MarkdownView :content="readBody" :plugins="true" pane-actions />
            </div>
          </div>

          <KiwiEditor
            v-else
            :key="editorMode"
            ref="editorRef"
            class="flex-1"
            :content="readBody"
            :note-id="note.id"
            :readonly="readMode || importing"
            :mode="editorMode"
            :docx-prefs="docxPrefs"
            :page-prefs="pagePrefs"
            :paragraph-formats="note.props_json?.paragraph_formats"
            :text-formats="note.props_json?.text_formats"
            :ordered-list-style="orderedListStyle"
            :doc-title="title"
            :show-outline="editorOutline"
            :agent-open="agentMode"
            :toolbar-host="docxToolbarExternal ? '#note-docx-toolbar-slot' : null"
            @update="onBody"
            @attachment-inserted="autosave.flushNow()"
            @paragraph-formats="onParagraphFormats"
            @text-formats="onTextFormats"
            @ordered-list-style="setOrderedListStyle"
            @docx-prefs="onDocxPrefs"
            @word-preview="toggleWordPreview"
            @toggle-agent="agentOpen = !agentOpen"
          >
            <template #header>
              <div class="flex items-center gap-1.5">
                <NoteEmojiButton
                  v-if="!readMode"
                  :note-id="note.id"
                  :emoji="note.props_json?.emoji"
                  :kind="note.kind"
                  :size="22"
                />
                <span
                  v-else-if="note.props_json?.emoji"
                  class="w-9 shrink-0 text-center text-[24px] leading-none"
                >{{ note.props_json.emoji }}</span>
                <h1
                  v-if="readMode"
                  class="min-w-0 flex-1 text-[27px] leading-[1.22] font-semibold tracking-[-0.022em] text-slate-900"
                >
                  {{ title || '无标题文档' }}
                </h1>
                <input
                  v-else
                  v-model="title"
                  class="min-w-0 flex-1 bg-transparent text-[27px] leading-[1.22] font-semibold tracking-[-0.022em] text-slate-900 outline-none placeholder:text-slate-300"
                  placeholder="无标题文档"
                  @input="onTitleInput"
                  @keydown.enter.prevent="focusBody"
                />
              </div>
              <p class="mt-2.5 mb-4 flex items-center gap-1.5 text-[11px] text-slate-500">
                <span
                  class="h-1.5 w-1.5 shrink-0 rounded-full bg-gradient-to-br from-kiwi-300 to-kiwi-500"
                  aria-hidden="true"
                />
                {{ updatedText }}
              </p>
            </template>
          </KiwiEditor>
        </div>
      </div>

      <!-- 导入笔记：右侧原始文件对照（PDF / 图片 / 文本） -->
      <div
        v-if="sourceOpen && !readonlyImport && !readMode"
        class="flex min-h-0 w-[48%] min-w-[320px] shrink-0 flex-col border-l border-slate-200/70"
        data-find-skip
      >
        <OriginalFileViewer
          :note-id="note.id"
          :kb-id="kbs.currentKbId"
          :filename="importFilename"
          :content-type="importContentType"
          :size="importSize"
        />
      </div>

      <!-- DOCX 模式：右侧 Word 导出预览，与正文画布同高 -->
      <div
        v-if="wordPreview && !readMode && editorMode === 'docx'"
        class="flex min-h-0 w-[47%] min-w-[360px] shrink-0 pb-6 pr-6"
        :style="{ paddingTop: `${previewTop}px` }"
        data-find-skip
      >
        <WordPreview
          ref="wordPreviewRef"
          :note-id="note.id"
          :kb-id="kbs.currentKbId ?? ''"
          :docx-prefs="docxPrefs"
          :doc-title="title"
          active
          :version="wordPreviewVersion"
          @close="wordPreview = false"
          @rendered="onPreviewRendered"
          @scroll="onPreviewScroll"
        />
      </div>

      <!-- 阅读模式：激光点 + 演示笔 + 缩放 / 全屏 -->
      <NoteReadingTools
        v-if="readMode"
        :area-el="readingAreaRef"
        :scroller-el="readingScrollRef"
        :outline-open="readOutlineOpen"
        :outline-available="!liteRead"
        @toggle-outline="readOutlineOpen = !readOutlineOpen"
        :zoom="readZoom"
        :zen="readZen"
        @update:zoom="readZoom = $event"
        @update:zen="readZen = $event"
      />

      <!-- 页面设置抽屉 -->
      <EditorPageSettings
        v-if="showPageSettings && !readMode"
        docked
        :mode="editorMode"
        :docx-prefs="docxPrefs"
        :page-prefs="pagePrefs"
        @docx-prefs="onDocxPrefs"
        @page-prefs="onPagePrefs"
        @edit-header="editHeaderOnPage"
        @edit-footer="editFooterOnPage"
        @close="showPageSettings = false"
      />

      <!-- Simple 模式的 Agent 组件：悬浮 AI 指令栏 -->
      <div
        v-if="agentMode"
        class="pointer-events-none absolute inset-x-0 bottom-0 z-30 flex justify-center bg-gradient-to-t from-slate-50/90 via-slate-50/55 to-transparent px-6 pb-4 pt-12"
        data-find-skip
      >
        <div class="pointer-events-auto w-full max-w-2xl">
          <NoteAgentPanel
            :note-id="note.id"
            :get-selection="() => editorRef?.getSelectionText() ?? ''"
            :get-selection-range="() => editorRef?.getSelectionRange() ?? null"
            :get-document-text="() => editorRef?.getDocumentText() ?? ''"
            @apply="onAgentApply"
            @close="agentOpen = false"
          />
        </div>
      </div>
    </div>

    <NoteLockDialog
      :open="lockOpen"
      :note="note"
      @close="lockOpen = false"
      @changed="lockOpen = false"
    />

    <NoteHistoryDialog
      :open="historyOpen"
      :note-id="note.id"
      :current-body="editorRef?.getMarkdown() ?? note.body_md"
      :current-title="note.title"
      @close="historyOpen = false"
      @restored="onHistoryRestored"
    />
  </div>
</template>

<style scoped>
.note-reading-sheet {
  min-height: 60vh;
  border: 1px solid rgb(var(--theme-border) / 0.8);
  border-radius: 12px;
  padding: 2.2rem 2.4rem 2.8rem;
  color: rgb(var(--theme-text-primary));
  background-color: rgb(var(--theme-surface));
  box-shadow:
    0 0 0 1px rgb(var(--theme-border) / 0.55),
    0 1px 2px rgb(15 23 42 / 0.06),
    0 18px 44px -28px rgb(15 23 42 / 0.3);
}
@media (max-width: 767px) {
  .note-reading-sheet {
    padding: 1.25rem 1rem 1.8rem;
    border-radius: 10px;
  }
}
.reading-zen {
  position: fixed;
  inset: 0;
  z-index: 100;
  overflow: hidden;
  background: rgb(var(--theme-app));
}
</style>
