<script setup lang="ts">
/** 桌面宠物设置：宠物库管理（导入 / 导出 / 应用 / 关闭）、智能互动与动作编排。 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import KiwiIcon from '@/components/ui/KiwiIcon.vue'
import KiwiSelect from '@/components/ui/KiwiSelect.vue'
import SettingsTabs from '@/components/settings/SettingsTabs.vue'
import PetSprite from '@/components/pet/PetSprite.vue'
import { toast } from '@/components/ui/toast'
import { usePetStore, toPetActionInput } from '@/stores/pet'
import {
  PET_ANIMATION_OPTIONS,
  PET_TRIGGER_OPTIONS,
  type PetAction,
  type PetActionInput,
  type PetAnimation,
  type PetMood,
  type PetProfile,
  type PetTrigger,
} from '@/api/pet'

const pet = usePetStore()

const selectedPetId = ref('')
const selectedPet = computed<PetProfile | null>(
  () =>
    pet.pets.find((item) => item.id === selectedPetId.value) ||
    pet.activePet ||
    pet.pets.find((item) => item.builtin) ||
    pet.pets[0] ||
    null,
)

const loading = computed(() => pet.loading && !pet.loaded)
const libraryBusy = ref(false)
const savingMeta = ref(false)
const savingActions = ref(false)
const uploadingActionId = ref('')
const importing = ref(false)
const exportingId = ref('')
const devKitBusy = ref(false)
const sizeDraft = ref(120)
const fileInput = ref<HTMLInputElement | null>(null)
const importInput = ref<HTMLInputElement | null>(null)

let targetActionId = ''
let previewBubbleTimer: number | undefined

const triggerOptions = PET_TRIGGER_OPTIONS
const animationOptions = PET_ANIMATION_OPTIONS.map((item) => ({
  value: item.value,
  label: item.label,
}))
const selectTrigger =
  '!h-8 !w-full !justify-between !rounded-lg !border !border-slate-200/80 !bg-white/80 !px-2 !text-[11.5px] !text-slate-600'

const actionOptions = computed(() =>
  (selectedPet.value?.actions || []).map((action) => ({
    value: action.id,
    label: `${action.name} · ${triggerLabel(action.trigger)}`,
  })),
)
const previewActionId = ref('')
const previewSeq = ref(0)
const previewBubble = ref('')
const previewBubbleVisible = ref(false)
const previewAction = computed(
  () =>
    selectedPet.value?.actions.find((action) => action.id === previewActionId.value) ||
    selectedPet.value?.actions.find((action) => action.trigger === 'idle') ||
    selectedPet.value?.actions[0] ||
    null,
)
const previewMood = computed<PetMood>(() => actionMood(previewAction.value))

watch(
  () => selectedPet.value?.id,
  () => {
    if (selectedPet.value) sizeDraft.value = selectedPet.value.size
    syncPreviewAction()
  },
  { immediate: true },
)

watch(
  () => selectedPet.value?.actions,
  () => {
    syncPreviewAction()
  },
  { deep: true },
)

watch(
  () => pet.pets,
  (pets) => {
    if (!pets.some((item) => item.id === selectedPetId.value)) {
      selectedPetId.value =
        pet.activeId || pets.find((item) => item.builtin)?.id || pets[0]?.id || ''
    }
  },
  { immediate: true, deep: true },
)

watch(
  () => selectedPet.value?.size,
  (size) => {
    if (typeof size === 'number' && !savingMeta.value) sizeDraft.value = size
  },
)

function syncPreviewAction() {
  const actions = selectedPet.value?.actions || []
  if (!actions.some((action) => action.id === previewActionId.value)) {
    previewActionId.value =
      (actions.find((action) => action.trigger === 'idle') || actions[0])?.id || ''
  }
}

function triggerLabel(value: PetTrigger): string {
  return PET_TRIGGER_OPTIONS.find((item) => item.value === value)?.label || value
}

function actionMood(action: PetAction | null): PetMood {
  if (!action) return 'idle'
  if (action.trigger === 'idle_long' || action.animation === 'sleep') return 'sleep'
  if (
    action.trigger === 'click' ||
    ['bounce', 'hop', 'spin'].includes(action.animation)
  ) {
    return 'happy'
  }
  return 'idle'
}

function formatBytes(size: number): string {
  if (!size || size < 1024) return `${size || 0} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / (1024 * 1024)).toFixed(1)} MB`
}

function petPreviewUrl(profile: PetProfile): string {
  const idle = profile.actions.find((action) => action.trigger === 'idle' && action.svg)
  if (idle?.svg) return idle.svg.url
  const any = profile.actions.find((action) => action.svg)
  return any?.svg?.url || ''
}

function selectPet(profile: PetProfile) {
  selectedPetId.value = profile.id
}

// ---------- 宠物库操作 ----------

async function applyPet(profile: PetProfile) {
  if (libraryBusy.value) return
  libraryBusy.value = true
  try {
    await pet.setActive(profile.id)
    selectedPetId.value = profile.id
    toast.success(`已应用桌面宠物「${profile.name}」`)
  } catch (e: any) {
    toast.error(e?.message || '应用桌面宠物失败')
  } finally {
    libraryBusy.value = false
  }
}

async function closePet() {
  if (libraryBusy.value) return
  libraryBusy.value = true
  try {
    await pet.setActive(null)
    toast.success('已关闭桌面宠物')
  } catch (e: any) {
    toast.error(e?.message || '关闭桌面宠物失败')
  } finally {
    libraryBusy.value = false
  }
}

async function createNewPet() {
  if (libraryBusy.value) return
  libraryBusy.value = true
  try {
    const before = new Set(pet.pets.map((item) => item.id))
    await pet.createPet('新宠物')
    const created = pet.pets.find((item) => !before.has(item.id))
    if (created) selectedPetId.value = created.id
    toast.success('已创建新宠物，可继续编辑形象与动作')
  } catch (e: any) {
    toast.error(e?.message || '新建宠物失败')
  } finally {
    libraryBusy.value = false
  }
}

async function deleteSelectedPet(profile: PetProfile) {
  if (libraryBusy.value) return
  if (!window.confirm(`确定删除宠物「${profile.name}」？其自定义 SVG 也会一并清除。`)) return
  libraryBusy.value = true
  try {
    await pet.deletePet(profile.id)
    toast.success('宠物已删除')
  } catch (e: any) {
    toast.error(e?.message || '删除宠物失败')
  } finally {
    libraryBusy.value = false
  }
}

async function exportPet(profile: PetProfile) {
  if (exportingId.value) return
  exportingId.value = profile.id
  try {
    const filename = await pet.exportPet(profile.id, `${profile.key}-${profile.version}.zip`)
    toast.success(`已导出 ${filename}`)
  } catch (e: any) {
    toast.error(e?.message || '导出宠物失败')
  } finally {
    exportingId.value = ''
  }
}

async function downloadDevKit() {
  if (devKitBusy.value) return
  devKitBusy.value = true
  try {
    const filename = await pet.downloadDevKit()
    toast.success(`已下载 ${filename}`)
  } catch (e: any) {
    toast.error(e?.message || '下载开发套件失败')
  } finally {
    devKitBusy.value = false
  }
}

function pickImportFile() {
  if (importing.value) return
  importInput.value?.click()
}

async function onImportFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (!file.name.toLowerCase().endsWith('.zip')) {
    toast.error('宠物包必须是 .zip 文件')
    return
  }
  if (file.size > 8 * 1024 * 1024) {
    toast.error('宠物包不能超过 8 MB')
    return
  }
  importing.value = true
  const before = new Set(pet.pets.map((item) => item.id))
  try {
    try {
      await pet.importPet(file, false)
    } catch (err: any) {
      const message = String(err?.message || '导入失败')
      if (/已存在|覆盖/.test(message)) {
        if (!window.confirm(`${message}\n\n是否覆盖导入？`)) return
        await pet.importPet(file, true)
      } else {
        throw err
      }
    }
    const fresh = pet.pets.find((item) => !before.has(item.id))
    if (fresh) selectedPetId.value = fresh.id
    toast.success('宠物包已导入，可在宠物库中应用或继续编辑')
  } catch (e: any) {
    toast.error(e?.message || '导入宠物包失败')
  } finally {
    importing.value = false
  }
}

// ---------- 当前宠物基础资料 ----------

async function patchPet(patch: Parameters<typeof pet.updatePet>[1], message?: string) {
  const profile = selectedPet.value
  if (!profile || savingMeta.value) return
  savingMeta.value = true
  try {
    await pet.updatePet(profile.id, patch)
    if (message) toast.success(message)
  } catch (e: any) {
    toast.error(e?.message || '保存宠物设置失败')
  } finally {
    savingMeta.value = false
  }
}

function onNameChange(event: Event) {
  const input = event.target as HTMLInputElement
  const value = input.value.trim()
  if (!value) {
    input.value = selectedPet.value?.name || ''
    return
  }
  if (value === selectedPet.value?.name) return
  void patchPet({ name: value.slice(0, 40) })
}

function onDescriptionChange(event: Event) {
  const value = (event.target as HTMLTextAreaElement).value
  if (value === (selectedPet.value?.description || '')) return
  void patchPet({ description: value.slice(0, 600) })
}

function onAuthorChange(event: Event) {
  const value = (event.target as HTMLInputElement).value
  if (value === (selectedPet.value?.author || '')) return
  void patchPet({ author: value.slice(0, 80) })
}

function onVersionChange(event: Event) {
  const input = event.target as HTMLInputElement
  const value = input.value.trim() || '1.0.0'
  input.value = value
  if (value === selectedPet.value?.version) return
  void patchPet({ version: value.slice(0, 32) })
}

function toggleSmart() {
  if (!selectedPet.value) return
  void patchPet(
    { smart: !selectedPet.value.smart },
    selectedPet.value.smart ? '已关闭智能互动' : '已开启智能互动',
  )
}

function saveSize() {
  const profile = selectedPet.value
  if (!profile) return
  const value = Math.min(320, Math.max(64, Math.round(Number(sizeDraft.value) || 120)))
  sizeDraft.value = value
  if (value === profile.size) return
  void patchPet({ size: value })
}

// ---------- 动作编排 ----------

async function commitActions(next: PetAction[], successMessage?: string) {
  const profile = selectedPet.value
  if (!profile || savingActions.value) return
  savingActions.value = true
  try {
    await pet.saveActions(profile.id, next.map(toPetActionInput))
    if (successMessage) toast.success(successMessage)
  } catch (e: any) {
    toast.error(e?.message || '保存动作失败')
  } finally {
    savingActions.value = false
  }
}

function patchAction(action: PetAction, patch: Partial<PetActionInput>) {
  const profile = selectedPet.value
  if (!profile) return
  const next = profile.actions.map((item) =>
    item.id === action.id ? { ...item, ...patch } : item,
  )
  void commitActions(next)
}

function onActionName(action: PetAction, event: Event) {
  const input = event.target as HTMLInputElement
  const value = input.value.trim()
  if (!value) {
    input.value = action.name
    return
  }
  if (value === action.name) return
  patchAction(action, { name: value.slice(0, 40) })
}

function onActionLines(action: PetAction, event: Event) {
  const raw = (event.target as HTMLTextAreaElement).value
  const lines = raw
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .slice(0, 12)
  if (JSON.stringify(lines) === JSON.stringify(action.lines)) return
  patchAction(action, { lines })
}

function onActionWeight(action: PetAction, event: Event) {
  const input = event.target as HTMLInputElement
  const value = Math.min(10, Math.max(1, Math.round(Number(input.value) || 1)))
  input.value = String(value)
  if (value === action.weight) return
  patchAction(action, { weight: value })
}

function onActionDuration(action: PetAction, event: Event) {
  const input = event.target as HTMLInputElement
  const seconds = Math.min(8, Math.max(0.6, Number(input.value) || 1.6))
  const value = Math.round(seconds * 1000)
  input.value = seconds.toFixed(1)
  if (value === action.duration_ms) return
  patchAction(action, { duration_ms: value })
}

function setActionTrigger(action: PetAction, value: string | number) {
  if (String(value) === action.trigger) return
  patchAction(action, { trigger: String(value) as PetTrigger })
}

function setActionAnimation(action: PetAction, value: string | number) {
  if (String(value) === action.animation) return
  patchAction(action, { animation: String(value) as PetAnimation })
}

function addAction() {
  const profile = selectedPet.value
  if (!profile || savingActions.value) return
  if (profile.actions.length >= 24) {
    toast.info('最多添加 24 个动作')
    return
  }
  const id = `act-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 5)}`
  const action: PetAction = {
    id,
    name: '新动作',
    trigger: 'auto',
    animation: 'bounce',
    lines: ['你好呀～'],
    weight: 1,
    enabled: true,
    duration_ms: 1600,
    svg: null,
  }
  void commitActions([...profile.actions, action], '已添加动作').then(() => {
    if (selectedPet.value?.actions.some((item) => item.id === id)) {
      previewActionId.value = id
    }
  })
}

function removeAction(action: PetAction) {
  const profile = selectedPet.value
  if (!profile || savingActions.value) return
  if (!window.confirm(`确定删除动作「${action.name}」？`)) return
  void commitActions(
    profile.actions.filter((item) => item.id !== action.id),
    '动作已删除',
  )
}

function resetActions() {
  const profile = selectedPet.value
  if (!profile || savingActions.value) return
  if (!window.confirm('恢复该宠物的默认动作编排？自定义动作和已上传的 SVG 会被清除。')) return
  savingActions.value = true
  void pet
    .resetActions(profile.id)
    .then(() => {
      syncPreviewAction()
      toast.success('已恢复默认动作')
    })
    .catch((e: any) => toast.error(e?.message || '恢复默认动作失败'))
    .finally(() => {
      savingActions.value = false
    })
}

function pickFile(actionId: string) {
  if (uploadingActionId.value || !selectedPet.value) return
  targetActionId = actionId
  fileInput.value?.click()
}

async function onSvgPicked(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  const profile = selectedPet.value
  if (!profile) return
  const actionId = targetActionId
  if (!file.name.toLowerCase().endsWith('.svg')) {
    toast.error('仅支持上传 .svg 矢量图文件')
    return
  }
  if (file.size > 512 * 1024) {
    toast.error('SVG 文件不能超过 512 KB')
    return
  }
  uploadingActionId.value = actionId
  try {
    await pet.uploadSvg(profile.id, actionId, file)
    toast.success('动作 SVG 已更新')
  } catch (e: any) {
    toast.error(e?.message || '上传 SVG 失败')
  } finally {
    uploadingActionId.value = ''
  }
}

async function removeSvg(action: PetAction) {
  const profile = selectedPet.value
  if (!profile || uploadingActionId.value) return
  uploadingActionId.value = action.id
  try {
    await pet.removeSvg(profile.id, action.id)
    toast.success('已清除自定义 SVG')
  } catch (e: any) {
    toast.error(e?.message || '清除 SVG 失败')
  } finally {
    uploadingActionId.value = ''
  }
}

// ---------- 预览 ----------

function previewInteract() {
  previewSeq.value += 1
  const action = previewAction.value
  if (!action?.lines?.length) {
    previewBubbleVisible.value = false
    return
  }
  previewBubble.value = action.lines[Math.floor(Math.random() * action.lines.length)]
  previewBubbleVisible.value = true
  if (previewBubbleTimer !== undefined) window.clearTimeout(previewBubbleTimer)
  previewBubbleTimer = window.setTimeout(() => {
    previewBubbleVisible.value = false
  }, 2400)
}

onMounted(() => {
  void pet.load(true)
})

onBeforeUnmount(() => {
  if (previewBubbleTimer !== undefined) window.clearTimeout(previewBubbleTimer)
})
</script>

<template>
  <div class="page-wrap-slim px-4 py-6 sm:px-8 sm:py-8">
    <div class="mb-5 flex flex-wrap items-end justify-between gap-3 animate-fade-up">
      <div class="flex items-center gap-3">
        <span class="grid h-10 w-10 place-items-center rounded-xl bg-gradient-to-br from-kiwi-400 to-kiwi-600 text-white shadow-glow">
          <KiwiIcon name="smile" :size="20" />
        </span>
        <div>
          <h1 class="text-2xl font-semibold text-slate-800">桌面宠物</h1>
          <p class="mt-1 text-sm text-slate-500">
            养一只或一群住在 Kiwi 里的小伙伴：自由编排动作与 SVG 矢量图，导入导出不同风格的宠物包。
          </p>
        </div>
      </div>
      <div class="grid w-full grid-cols-3 gap-1.5 sm:flex sm:w-auto sm:flex-wrap sm:items-center sm:gap-2">
        <button
          type="button"
          class="kiwi-btn-ghost justify-center whitespace-nowrap !px-1 sm:!px-3.5"
          :disabled="devKitBusy"
          title="下载开发规范、skill 与示例宠物"
          @click="downloadDevKit"
        >
          <span class="hidden sm:inline-flex">
            <KiwiIcon :name="devKitBusy ? 'loader' : 'download'" :size="14" :spin="devKitBusy" />
          </span>
          开发套件
        </button>
        <button
          type="button"
          class="kiwi-btn-ghost justify-center whitespace-nowrap !px-1 sm:!px-3.5"
          :disabled="importing || libraryBusy"
          @click="pickImportFile"
        >
          <span class="hidden sm:inline-flex">
            <KiwiIcon :name="importing ? 'loader' : 'fileImport'" :size="14" :spin="importing" />
          </span>
          {{ importing ? '解析中…' : '导入宠物' }}
        </button>
        <button
          type="button"
          class="kiwi-btn-ghost justify-center whitespace-nowrap !px-1 sm:!px-3.5"
          :disabled="libraryBusy"
          @click="createNewPet"
        >
          <span class="hidden sm:inline-flex">
            <KiwiIcon name="plus" :size="14" />
          </span>
          新建宠物
        </button>
      </div>
    </div>

    <SettingsTabs />

    <div v-if="loading" class="py-16 text-center text-sm text-slate-400">
      <KiwiIcon name="loader" :size="18" :spin="true" class="mx-auto mb-2" />
      正在读取桌面宠物配置…
    </div>

    <div v-else class="space-y-4">
      <!-- 宠物库 -->
      <section class="animate-fade-up rounded-2xl glass-strong p-4 sm:p-5">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="flex min-w-0 flex-wrap items-center gap-2">
            <h2 class="text-[14px] font-semibold text-slate-800">宠物库</h2>
            <span class="rounded-full bg-slate-100/80 px-2 py-0.5 text-[10px] text-slate-500">
              {{ pet.pets.length }} 只
            </span>
            <span
              v-if="pet.activePet"
              class="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-700"
            >
              <span class="h-1.5 w-1.5 rounded-full bg-emerald-500" />
              当前应用：{{ pet.activePet.name }}
            </span>
            <span
              v-else
              class="inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-2 py-0.5 text-[10px] text-slate-500"
            >
              桌宠已关闭
            </span>
          </div>
          <button
            v-if="pet.activePet"
            type="button"
            class="kiwi-btn-ghost !px-2.5 !py-1.5 !text-[11px]"
            :disabled="libraryBusy"
            @click="closePet"
          >
            <KiwiIcon name="close" :size="12" />
            关闭桌宠
          </button>
        </div>
        <p class="mt-1 text-[11px] leading-relaxed text-slate-500">
          可以同时保存多只宠物，点击「应用」切换当前桌宠，或「关闭」隐藏桌宠；每只宠物都可以单独编辑、导出或删除。
        </p>

        <input
          ref="importInput"
          type="file"
          accept=".zip,application/zip"
          class="hidden pet-import-input"
          @change="onImportFile"
        />

        <div class="mt-4 grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          <article
            v-for="item in pet.pets"
            :key="item.id"
            class="pet-card relative flex cursor-pointer gap-3 rounded-2xl border p-3 transition-all"
            :class="
              selectedPet?.id === item.id
                ? 'border-kiwi-300 bg-kiwi-50/50 shadow-soft'
                : 'border-slate-200/70 bg-white/55 hover:border-kiwi-200'
            "
            :data-pet-id="item.id"
            @click="selectPet(item)"
          >
            <div class="grid h-16 w-16 shrink-0 place-items-center rounded-xl border border-slate-200/60 bg-slate-50/80 p-1.5">
              <img
                v-if="petPreviewUrl(item)"
                :src="petPreviewUrl(item)"
                :alt="item.name"
                class="h-full w-full object-contain"
              />
              <div v-else class="h-12 w-12">
                <PetSprite :name="item.name" mood="idle" />
              </div>
            </div>
            <div class="flex min-w-0 flex-1 flex-col">
              <div class="flex items-center gap-1.5">
                <p class="min-w-0 flex-1 truncate text-[13px] font-semibold text-slate-800">
                  {{ item.name }}
                </p>
                <span
                  v-if="pet.activeId === item.id"
                  class="shrink-0 rounded-full bg-emerald-100 px-1.5 py-0.5 text-[9px] font-medium text-emerald-700"
                >
                  使用中
                </span>
                <span
                  v-if="item.builtin"
                  class="shrink-0 rounded-full bg-slate-100 px-1.5 py-0.5 text-[9px] text-slate-500"
                >
                  内置
                </span>
              </div>
              <p class="mt-0.5 line-clamp-2 text-[10.5px] leading-relaxed text-slate-400">
                {{ item.description || '还没有简介' }}
              </p>
              <p class="mt-1 truncate text-[9.5px] text-slate-400">
                {{ item.key }} · v{{ item.version }} · {{ item.actions.length }} 个动作
              </p>
              <div class="mt-2 flex flex-wrap items-center gap-1">
                <button
                  type="button"
                  class="kiwi-btn-primary !px-2 !py-1 !text-[10.5px]"
                  :disabled="libraryBusy"
                  @click.stop="pet.activeId === item.id ? closePet() : applyPet(item)"
                >
                  <KiwiIcon :name="pet.activeId === item.id ? 'close' : 'play'" :size="10" />
                  {{ pet.activeId === item.id ? '关闭' : '应用' }}
                </button>
                <button
                  type="button"
                  class="kiwi-btn-ghost !px-2 !py-1 !text-[10.5px]"
                  :disabled="!!exportingId"
                  title="导出为宠物包 zip"
                  @click.stop="exportPet(item)"
                >
                  <KiwiIcon
                    :name="exportingId === item.id ? 'loader' : 'fileExport'"
                    :size="11"
                    :spin="exportingId === item.id"
                  />
                  导出
                </button>
                <button
                  v-if="!item.builtin"
                  type="button"
                  class="kiwi-btn-ghost !p-1 text-slate-400 hover:text-rose-500"
                  title="删除宠物"
                  :disabled="libraryBusy"
                  @click.stop="deleteSelectedPet(item)"
                >
                  <KiwiIcon name="trash" :size="11" />
                </button>
              </div>
            </div>
          </article>
        </div>
      </section>

      <!-- 编辑当前选中的宠物 -->
      <section v-if="selectedPet" class="animate-fade-up rounded-2xl glass-strong p-4 sm:p-5">
        <div class="flex flex-wrap items-start justify-between gap-3">
          <div class="flex min-w-0 items-center gap-2.5">
            <span class="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-kiwi-50 text-kiwi-600">
              <KiwiIcon name="edit" :size="15" />
            </span>
            <div class="min-w-0">
              <div class="flex flex-wrap items-center gap-2">
                <h2 class="truncate text-[14px] font-semibold text-slate-800">
                  编辑宠物：{{ selectedPet.name }}
                </h2>
                <span
                  v-if="pet.activeId === selectedPet.id"
                  class="rounded-full bg-emerald-50 px-1.5 py-0.5 text-[9.5px] font-medium text-emerald-700"
                >
                  使用中
                </span>
              </div>
              <p class="mt-0.5 text-[10.5px] text-slate-400">
                标识 {{ selectedPet.key }} · v{{ selectedPet.version }} · 修改后自动保存
              </p>
            </div>
          </div>
          <div class="flex items-center gap-2">
            <button
              v-if="pet.activeId !== selectedPet.id"
              type="button"
              class="kiwi-btn-secondary !px-2.5 !py-1.5 !text-[11px]"
              :disabled="libraryBusy"
              @click="applyPet(selectedPet)"
            >
              <KiwiIcon name="play" :size="11" />
              应用这只宠物
            </button>
            <button
              v-else
              type="button"
              class="kiwi-btn-ghost !px-2.5 !py-1.5 !text-[11px]"
              :disabled="libraryBusy"
              @click="closePet"
            >
              <KiwiIcon name="close" :size="11" />
              关闭桌宠
            </button>
          </div>
        </div>

        <div class="mt-4 grid gap-5 lg:grid-cols-[minmax(0,1fr)_260px]">
          <div class="min-w-0 space-y-3">
            <div class="grid gap-3 sm:grid-cols-2">
              <label class="block">
                <span class="mb-1.5 block text-[11px] font-medium text-slate-500">宠物名称</span>
                <input
                  :value="selectedPet.name"
                  class="kiwi-input !py-2 text-[13px]"
                  maxlength="40"
                  placeholder="小猕猴桃"
                  :disabled="savingMeta"
                  @change="onNameChange"
                />
              </label>
              <div class="grid grid-cols-2 gap-3">
                <label class="block">
                  <span class="mb-1.5 block text-[11px] font-medium text-slate-500">作者</span>
                  <input
                    :value="selectedPet.author"
                    class="kiwi-input !py-2 text-[12.5px]"
                    maxlength="80"
                    placeholder="作者"
                    :disabled="savingMeta"
                    @change="onAuthorChange"
                  />
                </label>
                <label class="block">
                  <span class="mb-1.5 block text-[11px] font-medium text-slate-500">版本</span>
                  <input
                    :value="selectedPet.version"
                    class="kiwi-input !py-2 text-[12.5px]"
                    maxlength="32"
                    placeholder="1.0.0"
                    :disabled="savingMeta"
                    @change="onVersionChange"
                  />
                </label>
              </div>
            </div>

            <label class="block">
              <span class="mb-1.5 block text-[11px] font-medium text-slate-500">简介</span>
              <textarea
                :value="selectedPet.description"
                rows="2"
                class="kiwi-input resize-y !py-2 text-[12.5px] leading-relaxed"
                maxlength="600"
                placeholder="写一句关于这只宠物的介绍…"
                :disabled="savingMeta"
                @change="onDescriptionChange"
              />
            </label>

            <div class="flex flex-wrap items-center gap-x-6 gap-y-3">
              <div class="min-w-[180px] flex-1">
                <div class="mb-1.5 flex items-center justify-between text-[11.5px]">
                  <span class="font-medium text-slate-500">默认大小</span>
                  <span class="tabular-nums text-kiwi-600">{{ sizeDraft }}px</span>
                </div>
                <input
                  v-model.number="sizeDraft"
                  type="range"
                  min="64"
                  max="320"
                  step="4"
                  class="h-9 w-full accent-kiwi-500"
                  aria-label="宠物大小"
                  :disabled="savingMeta"
                  @change="saveSize"
                />
              </div>
              <div class="flex items-center justify-between gap-3 rounded-xl border border-slate-200/70 bg-white/50 px-3 py-2">
                <div class="min-w-0">
                  <p class="text-[12px] font-medium text-slate-700">智能互动</p>
                  <p class="mt-0.5 max-w-md text-[10px] leading-relaxed text-slate-400">
                    自动做随机动作、学习陪伴、久坐打盹，并按互动多少调整活跃度；关闭后只响应点击与拖动。
                  </p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-label="智能互动"
                  :aria-checked="selectedPet.smart"
                  :disabled="savingMeta"
                  class="relative h-6 w-11 shrink-0 rounded-full transition-colors duration-200 disabled:opacity-50"
                  :class="selectedPet.smart ? 'bg-kiwi-500' : 'bg-slate-200'"
                  @click="toggleSmart"
                >
                  <span
                    class="absolute top-0.5 h-5 w-5 rounded-full bg-white shadow-sm transition-all duration-200"
                    :class="selectedPet.smart ? 'left-[22px]' : 'left-0.5'"
                  />
                </button>
              </div>
            </div>
          </div>

          <div class="flex flex-col items-center justify-center rounded-2xl border border-slate-200/70 bg-slate-50/60 px-4 py-4">
            <div class="pet-settings-preview relative flex h-44 w-full items-center justify-center">
              <div
                v-if="previewBubbleVisible"
                class="absolute left-1/2 top-1 z-10 w-max max-w-[220px] -translate-x-1/2 rounded-2xl border border-slate-200/80 bg-white/95 px-3 py-1.5 text-center text-[11px] leading-relaxed text-slate-700 shadow-soft"
                role="status"
              >
                {{ previewBubble }}
              </div>
              <button
                type="button"
                :key="previewSeq"
                class="desktop-pet-figure-preview h-36 w-36"
                :class="
                  previewAction ? `pet-anim-${previewAction.animation}` : 'pet-anim-float'
                "
                :aria-label="`预览 ${previewAction?.name || selectedPet.name}`"
                title="点击预览动作与互动文案"
                @click="previewInteract"
              >
                <PetSprite
                  :svg-url="previewAction?.svg?.url || ''"
                  :name="previewAction?.name || selectedPet.name"
                  :mood="previewMood"
                />
              </button>
            </div>
            <div class="mt-1 w-full">
              <KiwiSelect
                :model-value="previewAction?.id || ''"
                :options="actionOptions"
                width="w-full"
                :trigger-class="selectTrigger"
                aria-label="选择预览动作"
                @update:model-value="(value) => (previewActionId = String(value))"
              />
            </div>
            <p class="mt-2 text-center text-[10.5px] text-slate-400">
              {{ selectedPet.name }} · 点击预览动作
            </p>
          </div>
        </div>

        <!-- 动作编排 -->
        <div class="mt-6 border-t border-slate-200/70 pt-4">
          <div class="flex flex-wrap items-start justify-between gap-3">
            <div class="min-w-0">
              <h3 class="text-[13.5px] font-semibold text-slate-800">动作编排</h3>
              <p class="mt-1 max-w-3xl text-[11px] leading-relaxed text-slate-500">
                每个动作可自定义触发时机、动画、对话气泡与 SVG 矢量图；未上传 SVG 时使用内置小猕猴桃。
                「随机自动 / 学习模式 / 长时间无操作」等触发让宠物在不同情境下自动表演；多个动作按权重轮换。
              </p>
            </div>
            <div class="flex shrink-0 items-center gap-2">
              <button
                type="button"
                class="kiwi-btn-ghost !px-2.5 !py-1.5 !text-[11px]"
                :disabled="savingActions"
                @click="resetActions"
              >
                <KiwiIcon name="refresh" :size="12" />
                恢复默认动作
              </button>
              <button
                type="button"
                class="kiwi-btn-primary !px-3 !py-1.5 !text-[11px]"
                :disabled="savingActions || uploadingActionId !== ''"
                @click="addAction"
              >
                <KiwiIcon name="plus" :size="12" />
                新增动作
              </button>
            </div>
          </div>

          <input
            ref="fileInput"
            type="file"
            accept=".svg,image/svg+xml"
            class="hidden pet-file-input"
            @change="onSvgPicked"
          />

          <div
            v-if="!selectedPet.actions.length"
            class="mt-4 rounded-xl border border-dashed border-slate-200 px-4 py-10 text-center text-[12px] text-slate-400"
          >
            当前宠物没有动作，点击「新增动作」或「恢复默认动作」开始编排。
          </div>

          <div v-else class="mt-4 grid gap-3 lg:grid-cols-2">
            <div
              v-for="action in selectedPet.actions"
              :key="action.id"
              class="pet-action-card flex min-w-0 flex-col rounded-xl border border-slate-200/70 bg-white/60 p-3"
              :data-action-id="action.id"
            >
              <div class="flex items-start gap-2.5">
                <div class="grid h-16 w-16 shrink-0 place-items-center rounded-xl border border-slate-200/70 bg-slate-50/80 p-1">
                  <img
                    v-if="action.svg?.url"
                    :src="action.svg.url"
                    :alt="action.name"
                    class="h-full w-full object-contain"
                  />
                  <div v-else class="h-12 w-12">
                    <PetSprite :name="action.name" :mood="actionMood(action)" />
                  </div>
                </div>
                <div class="min-w-0 flex-1">
                  <div class="flex items-center gap-2">
                    <input
                      :value="action.name"
                      class="kiwi-input !h-8 min-w-0 flex-1 !py-1 !text-[12.5px] !font-medium"
                      maxlength="40"
                      aria-label="动作名称"
                      :disabled="savingActions"
                      @change="onActionName(action, $event)"
                    />
                    <button
                      type="button"
                      role="switch"
                      :aria-label="`启用动作 ${action.name}`"
                      :aria-checked="action.enabled"
                      :disabled="savingActions"
                      class="relative h-5 w-9 shrink-0 rounded-full transition-colors duration-200 disabled:opacity-50"
                      :class="action.enabled ? 'bg-kiwi-500' : 'bg-slate-200'"
                      @click="patchAction(action, { enabled: !action.enabled })"
                    >
                      <span
                        class="absolute top-0.5 h-4 w-4 rounded-full bg-white shadow-sm transition-all duration-200"
                        :class="action.enabled ? 'left-[18px]' : 'left-0.5'"
                      />
                    </button>
                  </div>
                  <div class="mt-1.5 grid grid-cols-2 gap-2">
                    <KiwiSelect
                      :model-value="action.trigger"
                      :options="triggerOptions"
                      width="w-full"
                      :disabled="savingActions"
                      :trigger-class="selectTrigger"
                      aria-label="触发时机"
                      @update:model-value="(value) => setActionTrigger(action, value)"
                    />
                    <KiwiSelect
                      :model-value="action.animation"
                      :options="animationOptions"
                      width="w-full"
                      :disabled="savingActions"
                      :trigger-class="selectTrigger"
                      aria-label="动作效果"
                      @update:model-value="(value) => setActionAnimation(action, value)"
                    />
                  </div>
                </div>
              </div>

              <textarea
                :value="action.lines.join('\n')"
                rows="3"
                class="kiwi-input mt-2.5 resize-y !py-1.5 !text-[11.5px] leading-relaxed"
                placeholder="每行一句互动文案；留空则不显示气泡"
                aria-label="互动文案"
                :disabled="savingActions"
                @change="onActionLines(action, $event)"
              />

              <div class="mt-2 flex flex-wrap items-center gap-x-3 gap-y-2">
                <label class="flex shrink-0 items-center gap-1 whitespace-nowrap text-[10.5px] text-slate-500">
                  权重
                  <input
                    type="number"
                    min="1"
                    max="10"
                    :value="action.weight"
                    class="kiwi-input !h-7 w-14 !px-1.5 !py-0 text-center !text-[11px]"
                    aria-label="动作权重"
                    :disabled="savingActions"
                    @change="onActionWeight(action, $event)"
                  />
                </label>
                <label class="flex shrink-0 items-center gap-1 whitespace-nowrap text-[10.5px] text-slate-500">
                  时长
                  <input
                    type="number"
                    min="0.6"
                    max="8"
                    step="0.2"
                    :value="(action.duration_ms / 1000).toFixed(1)"
                    class="kiwi-input !h-7 w-14 !px-1.5 !py-0 text-center !text-[11px]"
                    aria-label="动作时长（秒）"
                    :disabled="savingActions"
                    @change="onActionDuration(action, $event)"
                  />
                  <span class="whitespace-nowrap">秒</span>
                </label>
                <span class="flex-1" />
                <button
                  type="button"
                  class="kiwi-btn-secondary shrink-0 whitespace-nowrap !px-2.5 !py-1 !text-[10.5px]"
                  :disabled="savingActions || uploadingActionId !== ''"
                  @click="pickFile(action.id)"
                >
                  <KiwiIcon
                    :name="uploadingActionId === action.id ? 'loader' : 'upload'"
                    :size="11"
                    :spin="uploadingActionId === action.id"
                  />
                  {{ uploadingActionId === action.id ? '上传中…' : '上传 SVG' }}
                </button>
                <button
                  v-if="action.svg"
                  type="button"
                  class="kiwi-btn-ghost !p-1.5 text-slate-400 hover:text-rose-500"
                  title="清除自定义 SVG"
                  :disabled="!!uploadingActionId"
                  @click="removeSvg(action)"
                >
                  <KiwiIcon name="trash" :size="12" />
                </button>
              </div>

              <div class="mt-1.5 flex items-center gap-2">
                <p
                  v-if="action.svg"
                  class="min-w-0 flex-1 truncate text-[10px] text-slate-400"
                  :title="action.svg.filename"
                >
                  SVG：{{ action.svg.filename }} · {{ formatBytes(action.svg.size) }}
                </p>
                <p v-else class="min-w-0 flex-1 text-[10px] text-slate-400">
                  未上传 SVG：使用内置形象
                </p>
                <button
                  type="button"
                  class="shrink-0 rounded-md p-1 text-slate-400 transition-colors hover:bg-rose-50 hover:text-rose-500 disabled:opacity-40"
                  title="删除动作"
                  :disabled="savingActions"
                  @click="removeAction(action)"
                >
                  <KiwiIcon name="trash" :size="12" />
                </button>
              </div>
            </div>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.desktop-pet-figure-preview {
  filter: drop-shadow(0 8px 14px rgb(15 23 42 / 0.16));
  transform-origin: 50% 85%;
  will-change: transform;
}
.pet-anim-none {
  animation: none;
}
.pet-anim-float {
  animation: pet-preview-float 4.2s ease-in-out infinite;
}
.pet-anim-pulse {
  animation: pet-preview-pulse 2.6s ease-in-out infinite;
}
.pet-anim-sway {
  animation: pet-preview-sway 2.6s ease-in-out infinite;
}
.pet-anim-sleep {
  animation: pet-preview-sleep 3.6s ease-in-out infinite;
}
.pet-anim-wander {
  animation: pet-preview-pulse 2.2s ease-in-out infinite;
}
.pet-anim-bounce {
  animation: pet-preview-bounce 0.78s cubic-bezier(0.2, 1.3, 0.3, 1);
}
.pet-anim-hop {
  animation: pet-preview-bounce 0.74s cubic-bezier(0.2, 1.25, 0.3, 1);
}
.pet-anim-spin {
  animation: pet-preview-spin 0.9s ease-in-out;
}
.pet-anim-shake {
  animation: pet-preview-shake 0.6s ease-in-out;
}
.pet-anim-stretch {
  animation: pet-preview-stretch 1.1s ease-in-out;
}
@keyframes pet-preview-float {
  0%,
  100% {
    transform: translateY(0);
  }
  50% {
    transform: translateY(-4px);
  }
}
@keyframes pet-preview-pulse {
  0%,
  100% {
    transform: scale(1);
  }
  50% {
    transform: scale(1.045);
  }
}
@keyframes pet-preview-sway {
  0%,
  100% {
    transform: rotate(-3.5deg);
  }
  50% {
    transform: rotate(3.5deg);
  }
}
@keyframes pet-preview-sleep {
  0%,
  100% {
    transform: translateY(0) scale(1);
  }
  50% {
    transform: translateY(4px) scale(0.975);
  }
}
@keyframes pet-preview-bounce {
  0% {
    transform: scale(1) rotate(0);
  }
  25% {
    transform: scale(1.16) rotate(-4deg) translateY(-7px);
  }
  48% {
    transform: scale(0.96) rotate(3deg) translateY(0);
  }
  70% {
    transform: scale(1.08) rotate(-2deg) translateY(-2px);
  }
  100% {
    transform: scale(1) rotate(0);
  }
}
@keyframes pet-preview-spin {
  0% {
    transform: rotate(0) scale(1);
  }
  50% {
    transform: rotate(180deg) scale(1.06);
  }
  100% {
    transform: rotate(360deg) scale(1);
  }
}
@keyframes pet-preview-shake {
  0%,
  100% {
    transform: translateX(0) rotate(0);
  }
  20% {
    transform: translateX(-5px) rotate(-3deg);
  }
  40% {
    transform: translateX(5px) rotate(3deg);
  }
  60% {
    transform: translateX(-4px) rotate(-2deg);
  }
  80% {
    transform: translateX(3px) rotate(2deg);
  }
}
@keyframes pet-preview-stretch {
  0%,
  100% {
    transform: scale(1, 1);
  }
  35% {
    transform: scale(0.92, 1.12) translateY(-4px) rotate(-2deg);
  }
  65% {
    transform: scale(1.06, 0.94) translateY(1px) rotate(2deg);
  }
}
@media (prefers-reduced-motion: reduce) {
  .desktop-pet-figure-preview {
    animation: none !important;
  }
}
</style>
