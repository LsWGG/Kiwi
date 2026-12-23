<script setup lang="ts">
/**
 * 「贴一贴」浮窗：独立于工作区的便签窗口。
 *
 * 直接按 noteId 拉取 / 保存笔记，不读写 notesStore.currentNote，因此可以在
 * 主窗口操作其他笔记时同时打开多个浮窗；位置与尺寸持久化到 localStorage。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { request } from '@/api/client'
import { useKbsStore } from '@/stores/kbs'
import { useNotesStore, type NoteOut } from '@/stores/notes'
import { useStickyNotesStore, type StickyWindow } from '@/stores/stickyNotes'
import MarkdownView from '@/components/editor/MarkdownView.vue'
import NoteStickyPreview from '@/components/notes/NoteStickyPreview.vue'
import KiwiIcon from '@/components/ui/KiwiIcon.vue'
import { toast } from '@/components/ui/toast'
import { useFloatingWindowDrag } from '@/composables/useFloatingWindowDrag'
import {
  playWorkspaceExpand,
  revealWhenPageEnters,
  WORKSPACE_EXPAND_DURATION,
  type WorkspaceExpandHandle,
} from '@/utils/workspaceExpand'

const props = defineProps<{ win: StickyWindow }>()

const notes = useNotesStore()
const sticky = useStickyNotesStore()
const kbs = useKbsStore()
const router = useRouter()

const note = ref<NoteOut | null>(null)
const loading = ref(true)
const error = ref('')
const draft = ref('')
const editing = ref(false)
const saving = ref(false)
const dirty = ref(false)
/** 点击「在主窗口打开」时卡片淡出，底板从身后铺开成主窗口。 */
const expanding = ref(false)
const windowEl = ref<HTMLElement | null>(null)
let closeTimer: number | null = null

/** 从其他便签后面升到最前时给一个回弹，让「当前操作的是哪一张」更明确。 */
function pulseWindow() {
  const node = windowEl.value
  if (!node || expanding.value) return
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
  node.animate(
    [
      { transform: 'scale(1)' },
      { transform: 'scale(1.05)', offset: 0.35 },
      { transform: 'scale(0.985)', offset: 0.7 },
      { transform: 'scale(1)' },
    ],
    { duration: 460, easing: 'cubic-bezier(0.2, 1.2, 0.3, 1)' },
  )
}

function onWindowPointerDown() {
  const topZ = Math.max(0, ...sticky.windows.map((item) => item.z))
  const rising = props.win.z < topZ
  sticky.focus(props.win.id)
  if (rising) pulseWindow()
}
let hydrating = false
let saveTimer: number | null = null

const KIND_META: Record<string, { label: string; icon: string }> = {
  doc: { label: '文档', icon: 'fileText' },
  import: { label: '导入文档', icon: 'fileImport' },
  link: { label: '链接', icon: 'link2' },
  sheet: { label: '表格', icon: 'table' },
  database: { label: '数据表', icon: 'database' },
  canvas: { label: '画布', icon: 'pen' },
  notebook: { label: 'Notebook', icon: 'notebook' },
}

const kind = computed(() => String(note.value?.kind || props.win.kind || 'doc'))
const kindMeta = computed(
  () => KIND_META[kind.value] || { label: '笔记', icon: 'note' },
)
const locked = computed(() => !!note.value?.is_locked)
/** 数据表 / 画布 / Notebook / 表格结构复杂，只做摘要展示，编辑回主窗口。 */
const textKind = computed(() => ['doc', 'import', 'link'].includes(kind.value))
const structuredKind = computed(() =>
  ['sheet', 'database', 'canvas', 'notebook'].includes(kind.value),
)
const title = computed(() => note.value?.title || props.win.title || '无标题')
const emptyBody = computed(() => !(note.value?.body_md || '').trim())

// ---------- 链接笔记：书签卡片 / 正文 / 内嵌网页 ----------
const link = computed<Record<string, any>>(() => {
  const raw = note.value?.props_json?.link
  return raw && typeof raw === 'object' ? (raw as Record<string, any>) : {}
})
const isLink = computed(() => kind.value === 'link')
const isEmbedLink = computed(() => isLink.value && link.value.embed === true)
const canEdit = computed(() => textKind.value && !locked.value && !isEmbedLink.value)
const linkUrl = computed(() => String(link.value.final_url || link.value.url || ''))
const linkSite = computed(() => {
  const site = String(link.value.site || '').trim()
  if (site) return site
  try {
    return new URL(linkUrl.value).host
  } catch {
    return '外部链接'
  }
})
const linkFetchFailed = computed(() => link.value.fetch_status === 'failed')
const linkReadonly = computed(() => !!note.value?.props_json?.readonly)
const savingLabel = computed(() => {
  if (saving.value) return '保存中…'
  return dirty.value ? '未保存' : '已保存'
})

// ---------- 数据表：字段与记录按需加载 ----------
type DbField = { id: string; name?: string; type?: string }
type DbRow = { id: string; data: Record<string, any> }

const dbFields = ref<DbField[]>([])
const dbRows = ref<DbRow[]>([])
const dbLoading = ref(false)
const dbError = ref('')

async function loadDatabase(target: NoteOut) {
  dbLoading.value = true
  dbError.value = ''
  try {
    const [meta, rows] = await Promise.all([
      request<{ fields: DbField[] }>(`/notes/${target.id}/database`, {
        kbId: props.win.kbId,
        headers: notes.noteHeaders(target.id),
      }),
      request<DbRow[]>(`/notes/${target.id}/rows`, {
        kbId: props.win.kbId,
        headers: notes.noteHeaders(target.id),
      }),
    ])
    dbFields.value = Array.isArray(meta?.fields) ? meta.fields : []
    dbRows.value = Array.isArray(rows) ? rows : []
  } catch (e: any) {
    dbError.value = e.message || '数据表加载失败'
  } finally {
    dbLoading.value = false
  }
}

async function load() {
  loading.value = true
  error.value = ''
  dbFields.value = []
  dbRows.value = []
  dbError.value = ''
  try {
    const data = await request<NoteOut>(`/notes/${props.win.noteId}`, {
      kbId: props.win.kbId,
      headers: notes.noteHeaders(props.win.noteId),
    })
    note.value = data
    hydrating = true
    draft.value = data.body_md || ''
    sticky.rename(props.win.id, data.title)
    // 浮窗默认阅读：主要用来对照参考，需要改动时再点铅笔。
    editing.value = false
    queueMicrotask(() => {
      hydrating = false
    })
    if (data.kind === 'database' && !data.is_locked) void loadDatabase(data)
  } catch (e: any) {
    error.value = e.message || '笔记加载失败'
  } finally {
    loading.value = false
  }
}

function scheduleSave() {
  if (saveTimer !== null) window.clearTimeout(saveTimer)
  saveTimer = window.setTimeout(() => {
    saveTimer = null
    void save(true)
  }, 900)
}

watch(draft, () => {
  if (hydrating || !editing.value) return
  dirty.value = true
  scheduleSave()
})

async function save(silent = false) {
  if (!note.value || !canEdit.value || !dirty.value || saving.value) return
  saving.value = true
  try {
    const saved = await request<NoteOut>(`/notes/${note.value.id}`, {
      method: 'PATCH',
      kbId: props.win.kbId,
      headers: notes.noteHeaders(note.value.id),
      body: JSON.stringify({ body_md: draft.value }),
    })
    note.value = saved
    dirty.value = false
    // 便签可能属于其他知识库，只同步当前工作区的目录摘要。
    if (saved.kb_id === kbs.currentKbId) notes.upsertSummary(saved)
    if (!silent) toast.success('已保存')
  } catch (e: any) {
    toast.error(e.message || '保存失败')
  } finally {
    saving.value = false
  }
}

function toggleMode() {
  if (!canEdit.value) return
  if (editing.value) void save(true)
  editing.value = !editing.value
}

async function close() {
  if (saveTimer !== null) {
    window.clearTimeout(saveTimer)
    saveTimer = null
  }
  await save(true)
  sticky.close(props.win.id)
}

function openInWorkspace() {
  if (expanding.value) return
  // 便签可能属于另一个知识库，先切过去再打开，避免主窗口找不到笔记。
  if (kbs.currentKbId !== props.win.kbId) kbs.currentKbId = props.win.kbId

  // 先把未保存内容发出去：PATCH 会早于主窗口的 getNote 到达服务端，
  // 避免切换后短暂读到旧正文。此时便签仍在，保存失败也不会丢失窗口。
  void save(true)

  // 便签里已经载入了这篇笔记，先交给工作区：主窗口挂载时即可直接渲染正文，
  // 不再先显示「加载中」，展开表面的淡出与真实内容同步完成。
  if (note.value && note.value.id === props.win.noteId && note.value.kb_id === props.win.kbId) {
    notes.currentNote = dirty.value ? { ...note.value, body_md: draft.value } : note.value
  }

  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  const card = windowEl.value
  const samePage = router.currentRoute.value.name === 'notes'
  let handle: WorkspaceExpandHandle | null = null
  if (!reduced && card) {
    const target = document.querySelector<HTMLElement>('[data-kiwi-main-content]')
    const to = target?.getBoundingClientRect()
    // 先克隆卡片接管画面，再把原卡片隐藏：切换过程始终是同一张卡片在变大，
    // 不会出现“卡片先淡出、白色空板再铺开”的断层。
    if (to) handle = playWorkspaceExpand({ card, to, zIndex: props.win.z + 1 })
  }
  expanding.value = true

  // 立即切换路由，让表面展开时目标页面已经在身后渲染；表面的形变只动
  // transform / opacity，路由挂载占用主线程时也不会卡住。
  // 便签延后到表面淡出结束再移除，避免动画被组件卸载打断。
  const navigation = router.push({ name: 'notes', params: { id: props.win.noteId } })
  if (handle) {
    if (samePage) {
      // 同一路由不触发页面过渡，导航确认后直接交还画面。
      void navigation.then(() => requestAnimationFrame(() => handle?.reveal()))
    } else {
      // 等新页面真正开始进场（含懒加载路由组件）再淡出表面，
      // 避免表面消失后露出空白或旧页面。
      revealWhenPageEnters(handle)
    }
  }
  if (reduced) {
    void close()
    return
  }
  closeTimer = window.setTimeout(() => {
    closeTimer = null
    void close()
  }, handle ? WORKSPACE_EXPAND_DURATION + 40 : 200)
}

// ---------- 拖动 / 缩放 ----------
const { onDragStart, onResizeStart } = useFloatingWindowDrag({
  bounds: props.win,
  minW: sticky.MIN_W,
  minH: sticky.MIN_H,
  onCommit: () =>
    sticky.updateBounds(props.win.id, {
      x: props.win.x,
      y: props.win.y,
      w: props.win.w,
      h: props.win.h,
    }),
})

onMounted(load)
watch(() => props.win.noteId, load)

onBeforeUnmount(() => {
  if (saveTimer !== null) window.clearTimeout(saveTimer)
  if (closeTimer !== null) window.clearTimeout(closeTimer)
  void save(true)
})
</script>

<template>
  <!-- 外层由 NoteStickyLayer 挂到 <html> 下，用不受 body zoom 影响的视口坐标定位；
       内层单独按 --ui-scale 放大，与 2K / 4K 下整体 UI 的比例保持一致。 -->
  <div
    class="sticky-anchor fixed"
    :style="{ left: `${win.x}px`, top: `${win.y}px`, zIndex: win.z }"
    @pointerdown.capture="onWindowPointerDown"
  >
    <div
      ref="windowEl"
      class="sticky-window relative flex flex-col overflow-hidden rounded-2xl border border-slate-200/80 bg-white/95 shadow-lifted backdrop-blur-xl"
      :class="{ 'is-expanding': expanding }"
      :style="{ width: `${win.w}px`, height: `${win.h}px`, zoom: 'var(--ui-scale)' }"
      role="dialog"
      :aria-label="`便签：${title}`"
    >
      <!-- 标题栏：拖动区域 -->
      <header
        class="flex shrink-0 cursor-grab items-center gap-2 border-b border-slate-100 bg-gradient-to-b from-slate-50/90 to-white px-3 py-2 active:cursor-grabbing"
        @pointerdown="onDragStart"
        @dblclick.stop="openInWorkspace"
      >
        <KiwiIcon :name="kindMeta.icon" :size="14" class="shrink-0 text-kiwi-600" />
        <div class="min-w-0 flex-1">
          <p class="truncate text-[12.5px] font-medium text-slate-700" :title="title">
            {{ title }}
          </p>
          <p class="truncate text-[9.5px] text-slate-400">
            {{ kindMeta.label }} · {{ savingLabel }}
          </p>
        </div>
        <button
          v-if="canEdit"
          type="button"
          class="sticky-icon-button"
          :title="editing ? '预览' : '编辑'"
          @click.stop="toggleMode"
        >
          <KiwiIcon :name="editing ? 'eye' : 'edit'" :size="13" />
        </button>
        <button
          type="button"
          class="sticky-icon-button"
          title="在主窗口打开"
          @click.stop="openInWorkspace"
        >
          <KiwiIcon name="maximize" :size="13" />
        </button>
        <button
          type="button"
          class="sticky-icon-button hover:!bg-rose-50 hover:!text-rose-500"
          title="关闭便签"
          @click.stop="close"
        >
          <KiwiIcon name="close" :size="13" />
        </button>
      </header>

      <div class="min-h-0 flex-1 overflow-y-auto">
        <div v-if="loading" class="grid h-full place-items-center text-[11.5px] text-slate-400">
          <span class="flex items-center gap-1.5">
            <KiwiIcon name="loader" :size="14" :spin="true" /> 载入笔记…
          </span>
        </div>
        <div v-else-if="error" class="grid h-full place-items-center px-4 text-center">
          <div>
            <KiwiIcon name="alert" :size="20" class="mx-auto text-rose-300" />
            <p class="mt-2 text-[11.5px] text-slate-500">{{ error }}</p>
            <button class="kiwi-btn-secondary mt-3 !py-1 !text-[11px]" @click="load">重试</button>
          </div>
        </div>
        <div v-else-if="locked" class="grid h-full place-items-center px-5 text-center">
          <div>
            <KiwiIcon name="lock" :size="22" class="mx-auto text-amber-400" />
            <p class="mt-2 text-[12px] font-medium text-slate-600">笔记已上锁</p>
            <p class="mt-1 text-[10.5px] text-slate-400">请在主窗口解锁后查看与编辑。</p>
            <button class="kiwi-btn-secondary mt-3 !py-1 !text-[11px]" @click="openInWorkspace">
              打开主窗口
            </button>
          </div>
        </div>
        <template v-else-if="structuredKind">
          <div
            v-if="dbLoading"
            class="grid h-full place-items-center text-[11.5px] text-slate-400"
          >
            <span class="flex items-center gap-1.5">
              <KiwiIcon name="loader" :size="14" :spin="true" /> 载入内容…
            </span>
          </div>
          <div v-else-if="dbError" class="grid h-full place-items-center px-4 text-center">
            <div>
              <KiwiIcon name="alert" :size="20" class="mx-auto text-rose-300" />
              <p class="mt-2 text-[11.5px] text-slate-500">{{ dbError }}</p>
              <button class="kiwi-btn-secondary mt-3 !py-1 !text-[11px]" @click="load">
                重试
              </button>
            </div>
          </div>
          <NoteStickyPreview
            v-else-if="note"
            :note="note"
            :fields="dbFields"
            :rows="dbRows"
          />
        </template>
        <template v-else>
          <textarea
            v-if="editing"
            v-model="draft"
            class="sticky-editor h-full w-full resize-none border-0 bg-transparent px-4 py-3 font-mono text-[12.5px] leading-relaxed text-slate-700 outline-none"
            spellcheck="false"
            placeholder="写点什么…支持 Markdown"
            @pointerdown.stop
          />
          <!-- 链接笔记 · 内嵌网页 -->
          <div v-else-if="isEmbedLink" class="flex h-full min-h-0 flex-col">
            <iframe
              v-if="linkUrl"
              :key="linkUrl"
              :src="linkUrl"
              class="min-h-0 w-full flex-1 border-0 bg-white"
              title="内嵌网页"
              referrerpolicy="no-referrer"
              allow="clipboard-read; clipboard-write; fullscreen"
            />
            <div v-else class="grid flex-1 place-items-center px-4 text-center text-[11.5px] text-slate-400">
              链接缺少网页地址
            </div>
            <div
              v-if="linkUrl"
              class="shrink-0 border-t border-slate-100 px-3 py-1 text-[9.5px] text-slate-400"
            >
              部分网站禁止内嵌，空白时请在主窗口或新窗口打开。
            </div>
          </div>
          <!-- 链接笔记 · 书签卡片 + 抓取正文 -->
          <div v-else-if="isLink" class="pb-3">
            <div class="mx-3 mt-3 rounded-xl border border-slate-200/70 bg-gradient-to-br from-white/95 to-kiwi-50/60 p-3 shadow-soft">
              <div class="flex items-start gap-2.5">
                <span class="grid h-8 w-8 shrink-0 place-items-center rounded-lg border border-slate-200/70 bg-white text-sky-500">
                  <KiwiIcon name="link2" :size="14" />
                </span>
                <div class="min-w-0 flex-1">
                  <div class="flex items-center gap-1.5">
                    <span class="truncate text-[10.5px] font-medium text-slate-500">{{ linkSite }}</span>
                    <span
                      v-if="linkFetchFailed || linkReadonly"
                      class="shrink-0 rounded border border-amber-200 bg-amber-50 px-1 py-px text-[8.5px] text-amber-600"
                    >
                      仅书签
                    </span>
                  </div>
                  <a
                    v-if="linkUrl"
                    :href="linkUrl"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="mt-0.5 flex items-center gap-1 text-[12.5px] font-medium text-slate-700 transition-colors hover:text-kiwi-700"
                  >
                    <span class="truncate">{{ title || linkUrl }}</span>
                    <KiwiIcon name="external" :size="10" class="shrink-0 text-slate-400" />
                  </a>
                  <p v-if="linkUrl" class="mt-0.5 truncate text-[9.5px] text-slate-400">{{ linkUrl }}</p>
                </div>
              </div>
              <p
                v-if="link.excerpt && emptyBody"
                class="mt-2 line-clamp-3 text-[11.5px] leading-relaxed text-slate-500"
              >
                {{ link.excerpt }}
              </p>
              <p
                v-if="linkFetchFailed"
                class="mt-2 flex items-start gap-1.5 text-[10.5px] leading-relaxed text-amber-600"
              >
                <KiwiIcon name="alert" :size="11" class="mt-0.5 shrink-0" />
                {{ link.fetch_error || '网页抓取失败，已保存为书签。' }}
              </p>
            </div>
            <!-- MarkdownView 是 fragment 根节点，class 需由外层容器承载 -->
            <div v-if="!emptyBody" class="sticky-preview px-4 py-3">
              <MarkdownView :content="note?.body_md || ''" plugins />
            </div>
            <div v-else class="px-4 py-6 text-center">
              <p class="text-[11.5px] text-slate-400">
                {{ linkReadonly ? '只读书签，未保存正文' : '没有抓取到正文' }}
              </p>
              <p class="mt-0.5 text-[10px] text-slate-400">
                可点击右上角「在主窗口打开」查看完整链接页
              </p>
            </div>
          </div>
          <div v-else-if="emptyBody" class="grid h-full place-items-center px-4 text-center">
            <div>
              <p class="text-[11.5px] text-slate-400">这篇笔记还没有正文</p>
              <button
                v-if="canEdit"
                class="kiwi-btn-secondary mt-2 !py-1 !text-[11px]"
                @click="editing = true"
              >
                开始编辑
              </button>
            </div>
          </div>
          <!-- MarkdownView 是 fragment 根节点，class 需由外层容器承载 -->
          <div v-else class="sticky-preview px-4 py-3">
            <MarkdownView :content="note?.body_md || ''" plugins />
          </div>
        </template>
      </div>

      <footer
        v-if="canEdit && editing"
        class="flex shrink-0 items-center justify-between border-t border-slate-100 px-3 py-1.5"
      >
        <span class="text-[9.5px] text-slate-400">自动保存 · Markdown</span>
        <button
          class="kiwi-btn-secondary !px-2 !py-0.5 !text-[10.5px]"
          :disabled="!dirty || saving"
          @click="save(false)"
        >
          <KiwiIcon :name="saving ? 'loader' : 'check'" :size="11" :spin="saving" />
          保存
        </button>
      </footer>

      <!-- 缩放手柄 -->
      <span
        class="absolute bottom-0 right-0 h-4 w-4 cursor-nwse-resize"
        title="拖动调整大小"
        @pointerdown="onResizeStart"
      >
        <svg viewBox="0 0 16 16" class="h-4 w-4 text-slate-300" aria-hidden="true">
          <path d="M15 6L6 15M15 10l-5 5" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" />
        </svg>
      </span>
    </div>
  </div>
</template>

<style scoped>
.sticky-window {
  min-width: 300px;
  min-height: 220px;
  transform-origin: 85% 8%;
  animation: sticky-pop 0.52s cubic-bezier(0.2, 1.45, 0.32, 1) both;
  transition:
    transform 0.16s ease-in,
    opacity 0.16s ease-in;
}
/* 弹入时沿卡片边缘连续扩散两圈主题色光晕。
   卡片本身 overflow-hidden 会裁掉外扩阴影，所以挂在未裁切的外层锚点上。 */
.sticky-anchor::before,
.sticky-anchor::after {
  content: '';
  position: absolute;
  inset: 0;
  border-radius: calc(1rem * var(--ui-scale, 1));
  pointer-events: none;
}
.sticky-anchor::after {
  animation: sticky-halo 0.8s cubic-bezier(0.16, 1, 0.3, 1) 0.12s;
}
.sticky-anchor::before {
  animation: sticky-halo 0.8s cubic-bezier(0.16, 1, 0.3, 1) 0.3s;
}
/* 从明显缩小并下沉的状态弹入，中途过冲再回弹。 */
@keyframes sticky-pop {
  0% {
    opacity: 0;
    transform: translateY(26px) scale(0.46) rotate(-1.5deg);
  }
  45% {
    opacity: 1;
  }
  62% {
    transform: translateY(-4px) scale(1.07) rotate(0.4deg);
  }
  80% {
    transform: translateY(1px) scale(0.985);
  }
  100% {
    opacity: 1;
    transform: translateY(0) scale(1);
  }
}
@keyframes sticky-halo {
  0% {
    opacity: 0.9;
    box-shadow:
      0 0 0 2px rgb(var(--kiwi-400) / 0.55),
      0 0 22px 5px rgb(var(--kiwi-300) / 0.35);
  }
  100% {
    opacity: 0;
    box-shadow:
      0 0 0 30px rgb(var(--kiwi-400) / 0),
      0 0 40px 20px rgb(var(--kiwi-300) / 0);
  }
}
/* 切换主窗口：克隆表面已经覆盖卡片并开始放大，原卡片立即退场，
   避免展开过程中在克隆边缘露出第二张卡。 */
.sticky-window.is-expanding {
  animation: none;
  opacity: 0;
  visibility: hidden;
  pointer-events: none;
  transition: none;
}
@media (prefers-reduced-motion: reduce) {
  .sticky-window {
    animation: none;
    transition: none;
  }
  .sticky-anchor::before,
  .sticky-anchor::after {
    display: none;
  }
}
.sticky-icon-button {
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  border-radius: 7px;
  color: rgb(var(--theme-text-muted));
  transition: background 0.15s ease, color 0.15s ease;
}
.sticky-icon-button:hover {
  background: rgb(var(--theme-surface-muted));
  color: rgb(var(--theme-text-primary));
}
.sticky-editor {
  tab-size: 2;
}
.sticky-preview {
  min-height: 100%;
}
/* 便签空间有限：正文与标题整体缩小一档，长文仍可滚动阅读。 */
.sticky-preview :deep(.prose-wiki) {
  font-size: 12.5px;
  line-height: 1.7;
}
.sticky-preview :deep(.prose-wiki) > * + * {
  margin-top: 0.6em;
}
.sticky-preview :deep(h1) {
  margin: 0.3em 0 0.35em;
  font-size: 1.35rem;
  line-height: 1.3;
}
.sticky-preview :deep(h2) {
  margin: 0.4em 0 0.3em;
  font-size: 1.15rem;
}
.sticky-preview :deep(h3) {
  margin: 0.4em 0 0.25em;
  font-size: 1rem;
}
.sticky-preview :deep(pre) {
  font-size: 11px;
}
.sticky-preview :deep(img) {
  border-radius: 8px;
}
</style>
