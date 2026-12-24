<script setup lang="ts">
/**
 * 桌面宠物浮层：由「动作编排」驱动的自主小生命。
 *
 * - 动作完全数据化：触发时机（待机 / 点击 / 拖动 / 随机 / 学习 / 久坐 / 进入）、
 *   动画、文案与 SVG 都来自配置；组件只负责调度与渲染。
 * - “智能”行为：根据当前页面（学习模式）、空闲时长、互动能量与时间段在可用动作中
 *   加权选择；长时间无操作会打盹，点击唤醒；部分动作会小范围漫步。
 * - 位置以视口像素持久化；组件位于 body 内，随 --ui-scale 缩放并保持低于弹窗。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { usePetStore } from '@/stores/pet'
import type { PetAction, PetAnimation, PetMood, PetTrigger } from '@/api/pet'
import { uiScaleForWidth } from '@/utils/uiScale'
import { toast } from '@/components/ui/toast'
import PetSprite from './PetSprite.vue'

interface PetPos {
  x: number
  y: number
}

const POSITION_KEY = 'kiwi.pet.position.v1'
const ENERGY_KEY = 'kiwi.pet.energy.v1'
const MARGIN = 8
const IDLE_SLEEP_AFTER_MS = 90_000
const DEFAULT_CLICK_LINES = [
  '今天也要好好复习呀～',
  '要不要休息一下，喝口水？',
  '拖动我可以换个位置，右键还有小菜单。',
  '别担心，我会一直在这里陪你。',
  '又见面啦，今天想学点什么？',
]

const pet = usePetStore()
const route = useRoute()
const router = useRouter()

const pos = ref<PetPos | null>(null)
const scale = ref(typeof window === 'undefined' ? 1 : uiScaleForWidth(window.innerWidth))
const dragging = ref(false)
const roaming = ref(false)
const menuOpen = ref(false)
const bubbleVisible = ref(false)
const bubbleText = ref('')
const currentAction = ref<PetAction | null>(null)
const energy = ref(70)
const animationSeq = ref(0)

let phraseSeq = 0
let lastActiveAt = Date.now()
let lastContextAt = 0
let napShown = false
let arrived = false
let dragCleanup: (() => void) | null = null
let activeDragAction: PetAction | null = null
let actionTimer: number | undefined
let bubbleTimer: number | undefined
let autoTimer: number | undefined
let roamTimer: number | undefined
let arriveTimer: number | undefined
let contextTimer: number | undefined

const activePet = computed(() => pet.activePet)
const size = computed(() => Math.min(320, Math.max(64, Number(activePet.value?.size) || 120)))
const pixelSize = computed(() => size.value * scale.value)
const ready = computed(() => !!activePet.value)
const smart = computed(() => !!activePet.value && activePet.value.smart !== false)
const enabledActions = computed(() =>
  (activePet.value?.actions || []).filter((action) => action.enabled !== false),
)
const idleAction = computed(
  () => enabledActions.value.find((action) => action.trigger === 'idle') || null,
)
const displayName = computed(() => activePet.value?.name || '小猕猴桃')

const activeAnimation = computed<PetAnimation>(() => {
  if (dragging.value) return 'none'
  return currentAction.value?.animation || idleAction.value?.animation || 'float'
})
const activeSvg = computed(
  () => currentAction.value?.svg?.url || idleAction.value?.svg?.url || '',
)
const mood = computed<PetMood>(() => {
  if (dragging.value) return 'drag'
  const action = currentAction.value
  if (action) {
    if (action.trigger === 'idle_long' || action.animation === 'sleep') return 'sleep'
    if (
      action.trigger === 'click' ||
      ['bounce', 'hop', 'spin'].includes(action.animation)
    ) {
      return 'happy'
    }
  }
  return 'idle'
})

// ---------- 位置 ----------

function readSavedPosition(): PetPos | null {
  try {
    const raw = JSON.parse(window.localStorage.getItem(POSITION_KEY) || 'null')
    if (
      raw &&
      typeof raw === 'object' &&
      Number.isFinite(Number(raw.x)) &&
      Number.isFinite(Number(raw.y))
    ) {
      return { x: Number(raw.x), y: Number(raw.y) }
    }
  } catch {
    /* localStorage 不可用时使用默认位置 */
  }
  return null
}

function persistPosition() {
  if (!pos.value) return
  try {
    window.localStorage.setItem(POSITION_KEY, JSON.stringify(pos.value))
  } catch {
    /* 隐私模式下仅当前会话生效 */
  }
}

function clampPos(x: number, y: number): PetPos {
  const edge = pixelSize.value
  const maxX = Math.max(MARGIN, window.innerWidth - edge - MARGIN)
  const maxY = Math.max(MARGIN, window.innerHeight - edge - MARGIN)
  return {
    x: Math.min(Math.max(MARGIN, x), maxX),
    y: Math.min(Math.max(MARGIN, y), maxY),
  }
}

function defaultPosition(): PetPos {
  const edge = pixelSize.value
  return {
    x: Math.max(MARGIN, window.innerWidth - edge - 24),
    y: Math.max(MARGIN, window.innerHeight - edge - 24),
  }
}

function ensurePosition() {
  if (!pos.value) {
    const saved = readSavedPosition()
    const fallback = defaultPosition()
    pos.value = clampPos(saved?.x ?? fallback.x, saved?.y ?? fallback.y)
    return
  }
  pos.value = clampPos(pos.value.x, pos.value.y)
}

function resetPosition() {
  menuOpen.value = false
  roaming.value = false
  pos.value = defaultPosition()
  persistPosition()
}

// ---------- 能量 / 心情 ----------

function loadEnergy() {
  try {
    const raw = JSON.parse(window.localStorage.getItem(ENERGY_KEY) || 'null')
    if (raw && Number.isFinite(Number(raw.value))) {
      const elapsedMinutes = Math.max(
        0,
        (Date.now() - Number(raw.at || Date.now())) / 60_000,
      )
      energy.value = Math.max(0, Math.min(100, Number(raw.value) - elapsedMinutes * 0.4))
      return
    }
  } catch {
    /* 忽略损坏记录 */
  }
  energy.value = 70
}

function persistEnergy() {
  try {
    window.localStorage.setItem(
      ENERGY_KEY,
      JSON.stringify({ value: energy.value, at: Date.now() }),
    )
  } catch {
    /* ignore */
  }
}

function changeEnergy(delta: number) {
  energy.value = Math.max(0, Math.min(100, energy.value + delta))
  persistEnergy()
}

// ---------- 动作调度 ----------

function actionsFor(trigger: PetTrigger): PetAction[] {
  return enabledActions.value.filter((action) => action.trigger === trigger)
}

function energyBias(action: PetAction): number {
  const value = energy.value
  if (['bounce', 'hop', 'spin', 'wander'].includes(action.animation)) {
    return 0.55 + value / 100
  }
  if (action.animation === 'sleep') {
    return 1.6 - value / 100
  }
  return 1
}

function pickAction(list: PetAction[]): PetAction | null {
  if (!list.length) return null
  const weights = list.map(
    (action) => Math.max(1, action.weight || 1) * energyBias(action),
  )
  const total = weights.reduce((sum, item) => sum + item, 0)
  let roll = Math.random() * total
  for (let index = 0; index < list.length; index += 1) {
    roll -= weights[index]
    if (roll <= 0) return list[index]
  }
  return list[list.length - 1]
}

function pickLine(action: PetAction): string {
  const lines = action.lines || []
  if (!lines.length) return ''
  return lines[Math.floor(Math.random() * lines.length)]
}

function scheduleBubbleHide(ms: number) {
  if (bubbleTimer !== undefined) window.clearTimeout(bubbleTimer)
  bubbleTimer = window.setTimeout(() => {
    bubbleTimer = undefined
    bubbleVisible.value = false
  }, ms)
}

function runAction(
  action: PetAction | null,
  options: { bubble?: boolean; duration?: number } = {},
) {
  if (actionTimer !== undefined) {
    window.clearTimeout(actionTimer)
    actionTimer = undefined
  }
  if (!action) {
    currentAction.value = null
    return
  }
  currentAction.value = action
  animationSeq.value += 1
  if (action.animation === 'wander') wander()
  const line = options.bubble === false ? '' : pickLine(action)
  if (line) {
    bubbleText.value = line
    bubbleVisible.value = true
  } else {
    bubbleVisible.value = false
  }
  const duration = options.duration ?? action.duration_ms
  if (line && options.bubble !== false) {
    scheduleBubbleHide(Math.max(2400, duration + 600))
  }
  if (duration > 0) {
    actionTimer = window.setTimeout(() => {
      actionTimer = undefined
      if (currentAction.value === action) currentAction.value = null
    }, duration)
  }
}

function interact() {
  lastActiveAt = Date.now()
  napShown = false
  menuOpen.value = false
  changeEnergy(7)
  const action = pickAction(actionsFor('click'))
  if (action) {
    runAction(action, { bubble: true })
    return
  }
  currentAction.value = null
  bubbleText.value = DEFAULT_CLICK_LINES[phraseSeq % DEFAULT_CLICK_LINES.length]
  phraseSeq += 1
  bubbleVisible.value = true
  scheduleBubbleHide(2800)
}

function wander() {
  if (!pos.value || dragging.value) return
  const angle = Math.random() * Math.PI * 2
  const distance = 34 + Math.random() * 58
  const target = clampPos(
    pos.value.x + Math.cos(angle) * distance,
    pos.value.y + Math.sin(angle) * distance * 0.65,
  )
  if (Math.hypot(target.x - pos.value.x, target.y - pos.value.y) < 10) return
  roaming.value = true
  if (roamTimer !== undefined) window.clearTimeout(roamTimer)
  window.requestAnimationFrame(() => {
    pos.value = target
  })
  persistPosition()
  roamTimer = window.setTimeout(() => {
    roaming.value = false
    roamTimer = undefined
  }, 1000)
}

function isTyping(): boolean {
  const element = document.activeElement as HTMLElement | null
  if (!element) return false
  return (
    element.isContentEditable ||
    ['INPUT', 'TEXTAREA', 'SELECT'].includes(element.tagName)
  )
}

function maybeArrive() {
  if (!smart.value) return
  if (arrived) return
  arrived = true
  const action = pickAction(actionsFor('arrive'))
  if (!action) return
  if (arriveTimer !== undefined) window.clearTimeout(arriveTimer)
  arriveTimer = window.setTimeout(() => {
    arriveTimer = undefined
    if (smart.value && !dragging.value && !isTyping()) {
      runAction(action, { bubble: true })
    }
  }, 900)
}

function runAuto() {
  autoTimer = undefined
  if (smart.value && !document.hidden && !dragging.value && !isTyping()) {
    let action: PetAction | null = null
    const idleFor = Date.now() - lastActiveAt
    if (idleFor > IDLE_SLEEP_AFTER_MS && !napShown && Math.random() < 0.65) {
      action = pickAction(actionsFor('idle_long'))
      if (action) napShown = true
    }
    if (!action && route.path.startsWith('/learn') && Math.random() < 0.45) {
      action = pickAction(actionsFor('study'))
    }
    if (!action) action = pickAction(actionsFor('auto'))
    if (!action && route.path.startsWith('/learn')) {
      action = pickAction(actionsFor('study'))
    }
    if (action) {
      changeEnergy(-2)
      runAction(action, { bubble: true })
    }
  }
  scheduleAuto()
}

function scheduleAuto(delay?: number) {
  if (autoTimer !== undefined) window.clearTimeout(autoTimer)
  const wait = delay ?? 9000 + Math.random() * 13000
  autoTimer = window.setTimeout(runAuto, wait)
}

function stopScheduled() {
  for (const key of ['autoTimer', 'actionTimer', 'bubbleTimer', 'roamTimer'] as const) {
    const value = (() => {
      if (key === 'autoTimer') return autoTimer
      if (key === 'actionTimer') return actionTimer
      if (key === 'bubbleTimer') return bubbleTimer
      return roamTimer
    })()
    if (value !== undefined) window.clearTimeout(value)
  }
  autoTimer = undefined
  actionTimer = undefined
  bubbleTimer = undefined
  roamTimer = undefined
}

// ---------- 交互 ----------

function onPointerDown(event: PointerEvent) {
  if (event.button !== 0 || !ready.value || !pos.value) return
  lastActiveAt = Date.now()
  napShown = false
  menuOpen.value = false
  bubbleVisible.value = false
  roaming.value = false
  if (roamTimer !== undefined) {
    window.clearTimeout(roamTimer)
    roamTimer = undefined
  }
  const startX = event.clientX
  const startY = event.clientY
  const originX = pos.value.x
  const originY = pos.value.y
  let moved = false

  const onMove = (ev: PointerEvent) => {
    const dx = ev.clientX - startX
    const dy = ev.clientY - startY
    if (!moved && Math.hypot(dx, dy) > 4) {
      moved = true
      dragging.value = true
      if (bubbleTimer !== undefined) window.clearTimeout(bubbleTimer)
      bubbleVisible.value = false
      activeDragAction = pickAction(actionsFor('drag'))
      if (activeDragAction) {
        runAction(activeDragAction, { bubble: false, duration: 0 })
      } else {
        currentAction.value = null
      }
    }
    if (moved) pos.value = clampPos(originX + dx, originY + dy)
  }
  const onUp = () => {
    if (dragCleanup) {
      dragCleanup()
      dragCleanup = null
    }
    if (moved) {
      dragging.value = false
      persistPosition()
      if (activeDragAction) {
        runAction(activeDragAction, {
          bubble: true,
          duration: Math.min(activeDragAction.duration_ms, 1200),
        })
      } else {
        currentAction.value = null
      }
      activeDragAction = null
    } else {
      interact()
    }
  }
  dragCleanup = () => {
    window.removeEventListener('pointermove', onMove)
    window.removeEventListener('pointerup', onUp)
    window.removeEventListener('pointercancel', onUp)
  }
  window.addEventListener('pointermove', onMove)
  window.addEventListener('pointerup', onUp)
  window.addEventListener('pointercancel', onUp)
  event.preventDefault()
}

function openMenu(event: MouseEvent) {
  event.preventDefault()
  bubbleVisible.value = false
  lastActiveAt = Date.now()
  napShown = false
  menuOpen.value = true
}

function onGlobalPointerDown(event: PointerEvent) {
  lastActiveAt = Date.now()
  napShown = false
  if (!menuOpen.value) return
  const target = event.target as HTMLElement | null
  if (target?.closest?.('.desktop-pet-menu')) return
  menuOpen.value = false
}

function onGlobalActivity() {
  lastActiveAt = Date.now()
  napShown = false
}

function onVisibilityChange() {
  if (!document.hidden && smart.value) scheduleAuto(3200)
}

function onResize() {
  scale.value = uiScaleForWidth(window.innerWidth)
  if (ready.value) ensurePosition()
}

function goSettings() {
  menuOpen.value = false
  void router.push('/settings/pet')
}

async function disablePet() {
  menuOpen.value = false
  // setActive(null) 后 activePet 会变为空，先记住当前应用宠物的名称。
  const restName = displayName.value
  try {
    await pet.setActive(null)
    toast.success(`${restName} 去休息了`)
  } catch (e: any) {
    toast.error(e?.message || '关闭桌面宠物失败')
  }
}

// ---------- 气泡 / 菜单位置 ----------

const bubbleStyle = computed(() => {
  if (!pos.value) return {}
  const center = pos.value.x + pixelSize.value / 2
  const edge = 118 * scale.value
  const horizontal =
    center < edge + 8
      ? { left: '0px', right: 'auto', transform: 'none' }
      : center > window.innerWidth - edge - 8
        ? { right: '0px', left: 'auto', transform: 'none' }
        : { left: '50%', right: 'auto', transform: 'translateX(-50%)' }
  const nearTop = pos.value.y < 64 * scale.value
  const vertical = nearTop
    ? { top: `${size.value + 6}px`, bottom: 'auto' }
    : { bottom: `${size.value + 6}px`, top: 'auto' }
  return { ...horizontal, ...vertical }
})

const menuStyle = computed(() => {
  if (!pos.value) return {}
  const center = pos.value.x + pixelSize.value / 2
  const horizontal =
    center > window.innerWidth / 2
      ? { right: '0px', left: 'auto' }
      : { left: '0px', right: 'auto' }
  const nearBottom =
    pos.value.y + pixelSize.value > window.innerHeight - 140 * scale.value
  const vertical = nearBottom
    ? { bottom: `${size.value + 6}px`, top: 'auto' }
    : { top: `${size.value + 6}px`, bottom: 'auto' }
  return { ...horizontal, ...vertical }
})

watch(
  () => route.path,
  (path) => {
    if (!smart.value || !path.startsWith('/learn')) return
    const now = Date.now()
    if (now - lastContextAt < 20_000) return
    const action = pickAction(actionsFor('study'))
    if (!action) return
    lastContextAt = now
    if (contextTimer !== undefined) window.clearTimeout(contextTimer)
    contextTimer = window.setTimeout(() => {
      contextTimer = undefined
      if (smart.value && !dragging.value && !isTyping()) {
        changeEnergy(-1)
        runAction(action, { bubble: true })
      }
    }, 700)
  },
)

watch(
  () => activePet.value?.id,
  (id, oldId) => {
    if (id === oldId) return
    if (id) {
      stopScheduled()
      currentAction.value = null
      bubbleVisible.value = false
      bubbleText.value = ''
      menuOpen.value = false
      roaming.value = false
      dragging.value = false
      dragCleanup?.()
      dragCleanup = null
      ensurePosition()
      loadEnergy()
      lastActiveAt = Date.now()
      napShown = false
      arrived = false
      maybeArrive()
      scheduleAuto(5200)
    } else {
      arrived = false
      menuOpen.value = false
      bubbleVisible.value = false
      currentAction.value = null
      dragging.value = false
      roaming.value = false
      dragCleanup?.()
      dragCleanup = null
      stopScheduled()
    }
  },
)

watch(
  () => activePet.value?.size,
  () => {
    if (ready.value) ensurePosition()
  },
)

watch(
  smart,
  (value) => {
    if (value && ready.value) scheduleAuto(3000)
    else if (!value && autoTimer !== undefined) {
      window.clearTimeout(autoTimer)
      autoTimer = undefined
    }
  },
)

watch(
  () => activePet.value?.actions,
  () => {
    if (
      currentAction.value &&
      !(activePet.value?.actions || []).some(
        (action) => action.id === currentAction.value?.id,
      )
    ) {
      currentAction.value = null
    }
  },
  { deep: true },
)

onMounted(() => {
  scale.value = uiScaleForWidth(window.innerWidth)
  loadEnergy()
  void pet.load()
  if (ready.value) {
    ensurePosition()
    maybeArrive()
    scheduleAuto(4200)
  }
  window.addEventListener('resize', onResize)
  window.addEventListener('pointerdown', onGlobalPointerDown, true)
  window.addEventListener('keydown', onGlobalActivity, true)
  window.addEventListener('wheel', onGlobalActivity, { passive: true, capture: true })
  document.addEventListener('visibilitychange', onVisibilityChange)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  window.removeEventListener('pointerdown', onGlobalPointerDown, true)
  window.removeEventListener('keydown', onGlobalActivity, true)
  window.removeEventListener('wheel', onGlobalActivity, true)
  document.removeEventListener('visibilitychange', onVisibilityChange)
  dragCleanup?.()
  stopScheduled()
  for (const timer of [arriveTimer, contextTimer]) {
    if (timer !== undefined) window.clearTimeout(timer)
  }
})
</script>

<template>
  <div
    v-if="ready && pos"
    class="desktop-pet fixed z-40 select-none"
    :class="{ 'is-roaming': roaming }"
    data-testid="desktop-pet"
    :style="{
      left: `${pos.x / scale}px`,
      top: `${pos.y / scale}px`,
      width: `${size}px`,
      height: `${size}px`,
    }"
  >
    <div
      v-if="bubbleVisible"
      class="desktop-pet-bubble absolute z-10 w-max max-w-[190px] rounded-2xl border border-slate-200/80 bg-white/95 px-3 py-2 text-[11.5px] leading-relaxed text-slate-700 shadow-lifted backdrop-blur"
      :style="bubbleStyle"
      role="status"
    >
      {{ bubbleText }}
    </div>

    <div
      :key="animationSeq"
      class="desktop-pet-figure h-full w-full cursor-grab touch-none"
      :class="[`pet-anim-${activeAnimation}`, { 'is-dragging': dragging }]"
      :data-animation="activeAnimation"
      :data-action="currentAction?.id || idleAction?.id || 'builtin'"
      role="img"
      :aria-label="`桌面宠物：${displayName}`"
      :title="`${displayName} · 点击互动 / 拖动移动 / 右键菜单`"
      @pointerdown="onPointerDown"
      @contextmenu.prevent="openMenu"
    >
      <PetSprite :svg-url="activeSvg" :name="displayName" :mood="mood" />
    </div>

    <div
      v-if="menuOpen"
      class="desktop-pet-menu absolute z-20 w-36 rounded-xl border border-slate-200/80 bg-white/95 p-1 text-[11.5px] shadow-lifted backdrop-blur"
      :style="menuStyle"
      @pointerdown.stop
    >
      <button type="button" class="pet-menu-item" @click="goSettings">
        桌面宠物设置
      </button>
      <button type="button" class="pet-menu-item" @click="resetPosition">
        回到默认位置
      </button>
      <button type="button" class="pet-menu-item pet-menu-danger" @click="disablePet">
        让 TA 休息
      </button>
    </div>
  </div>
</template>

<style scoped>
.desktop-pet.is-roaming {
  transition: left 0.9s ease, top 0.9s ease;
}
.desktop-pet-figure {
  filter: drop-shadow(0 10px 16px rgb(15 23 42 / 0.2));
  transform-origin: 50% 85%;
  will-change: transform;
}
.pet-anim-none {
  animation: none;
}
.pet-anim-float {
  animation: pet-float 4.2s ease-in-out infinite;
}
.pet-anim-pulse {
  animation: pet-pulse 2.6s ease-in-out infinite;
}
.pet-anim-sway {
  animation: pet-sway 2.6s ease-in-out infinite;
}
.pet-anim-sleep {
  animation: pet-sleep 3.6s ease-in-out infinite;
}
.pet-anim-wander {
  animation: pet-pulse 2.2s ease-in-out infinite;
}
.pet-anim-bounce {
  animation: pet-bounce 0.78s cubic-bezier(0.2, 1.3, 0.3, 1);
}
.pet-anim-hop {
  animation: pet-hop 0.74s cubic-bezier(0.2, 1.25, 0.3, 1);
}
.pet-anim-spin {
  animation: pet-spin 0.9s ease-in-out;
}
.pet-anim-shake {
  animation: pet-shake 0.6s ease-in-out;
}
.pet-anim-stretch {
  animation: pet-stretch 1.1s ease-in-out;
}
.desktop-pet-figure.is-dragging {
  animation: none !important;
  cursor: grabbing;
  transform: scale(1.06) rotate(-2deg);
}
.desktop-pet-bubble {
  pointer-events: none;
  animation: pet-bubble-in 0.18s ease-out;
}
.pet-menu-item {
  display: flex;
  width: 100%;
  align-items: center;
  border-radius: 8px;
  padding: 6px 9px;
  text-align: left;
  color: rgb(var(--theme-text-secondary));
  transition: background-color 0.15s ease, color 0.15s ease;
}
.pet-menu-item:hover {
  background: rgb(var(--theme-accent) / 0.1);
  color: rgb(var(--theme-text-primary));
}
.pet-menu-danger {
  color: rgb(var(--theme-danger));
}
.pet-menu-danger:hover {
  background: rgb(var(--theme-danger) / 0.1);
  color: rgb(var(--theme-danger));
}
@keyframes pet-float {
  0%,
  100% {
    transform: translateY(0);
  }
  50% {
    transform: translateY(-5px);
  }
}
@keyframes pet-pulse {
  0%,
  100% {
    transform: scale(1);
  }
  50% {
    transform: scale(1.045);
  }
}
@keyframes pet-sway {
  0%,
  100% {
    transform: rotate(-3.5deg);
  }
  50% {
    transform: rotate(3.5deg);
  }
}
@keyframes pet-sleep {
  0%,
  100% {
    transform: translateY(0) scale(1);
  }
  50% {
    transform: translateY(4px) scale(0.975);
  }
}
@keyframes pet-bounce {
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
@keyframes pet-hop {
  0% {
    transform: translateY(0) scale(1, 1);
  }
  20% {
    transform: translateY(0) scale(1.08, 0.92);
  }
  55% {
    transform: translateY(-18px) scale(0.96, 1.05);
  }
  80% {
    transform: translateY(0) scale(1.05, 0.95);
  }
  100% {
    transform: translateY(0) scale(1, 1);
  }
}
@keyframes pet-spin {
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
@keyframes pet-shake {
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
@keyframes pet-stretch {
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
@keyframes pet-bubble-in {
  from {
    opacity: 0;
  }
  to {
    opacity: 1;
  }
}
@media (prefers-reduced-motion: reduce) {
  .desktop-pet-figure,
  .desktop-pet-bubble {
    animation: none !important;
  }
  .desktop-pet.is-roaming {
    transition: none;
  }
}
</style>
