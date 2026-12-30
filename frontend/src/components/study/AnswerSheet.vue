<script setup lang="ts">
// AnswerSheet：答题卡 —— 题号网格、已答/未答/正误状态、当前定位与标记。
import { computed, ref } from 'vue'
import KiwiIcon from '@/components/ui/KiwiIcon.vue'
import type { AnswerSheetEntry } from '@/stores/study'

const props = defineProps<{
  entries: AnswerSheetEntry[]
  answeredCount: number
  correctCount: number
  markedCount: number
  total: number
  loading?: boolean
}>()

const emit = defineEmits<{
  (e: 'select', entry: AnswerSheetEntry): void
  (e: 'toggle-mark', questionId: string): void
}>()

const markOnly = ref(false)

const visibleEntries = computed(() =>
  markOnly.value ? props.entries.filter((entry) => entry.marked) : props.entries,
)

const unansweredCount = computed(() =>
  Math.max(0, props.total - props.answeredCount),
)

function cellTitle(entry: AnswerSheetEntry) {
  const parts = [`第 ${entry.index} 题`]
  if (!entry.questionId) {
    parts.push('未答', '点击生成并定位')
  } else if (entry.answered) {
    parts.push(entry.correct ? '已答 · 正确' : '已答 · 错误')
  } else if (entry.current) {
    parts.push('当前题')
  } else {
    parts.push('未答', '点击定位')
  }
  if (entry.marked) parts.push('已标记')
  return parts.join(' · ')
}

function cellClass(entry: AnswerSheetEntry) {
  const base =
    'relative flex h-8 w-full items-center justify-center rounded-lg border text-[11.5px] font-medium tabular-nums transition-all'
  const pointer = `${base} cursor-pointer`
  if (!entry.questionId) {
    return `${pointer} border-dashed border-slate-200/80 bg-white/45 text-slate-400 hover:border-kiwi-300 hover:bg-kiwi-50/50 hover:text-kiwi-700`
  }
  if (entry.answered) {
    const tone = entry.correct
      ? 'border-emerald-300 bg-emerald-50 text-emerald-700'
      : 'border-rose-300 bg-rose-50 text-rose-700'
    const active = entry.active
      ? ' ring-2 ring-kiwi-400 ring-offset-1 ring-offset-white shadow-sm'
      : ''
    return `${pointer} ${tone}${active}`
  }
  if (entry.current) {
    return `${pointer} border-kiwi-400 bg-kiwi-50 text-kiwi-700 ring-2 ring-kiwi-300/70 ring-offset-1 shadow-sm`
  }
  return `${pointer} border-slate-300/90 bg-white/80 text-slate-600 hover:border-kiwi-300 hover:bg-kiwi-50/60 hover:text-kiwi-700`
}
</script>

<template>
  <div class="answer-sheet rounded-2xl border border-slate-200/70 bg-white/70 p-3.5 backdrop-blur-xl">
    <div class="flex items-center justify-between gap-2">
      <div class="flex min-w-0 items-center gap-1.5">
        <span class="grid h-7 w-7 shrink-0 place-items-center rounded-lg bg-kiwi-50 text-kiwi-600">
          <KiwiIcon name="listOrdered" :size="14" />
        </span>
        <h3 class="text-[13px] font-semibold text-slate-800">答题卡</h3>
      </div>
      <span class="inline-flex shrink-0 items-center gap-1 rounded-full bg-slate-100/80 px-2 py-0.5 text-[10.5px] font-semibold tabular-nums text-slate-500">
        <KiwiIcon v-if="loading" name="loader" :size="11" spin class="text-kiwi-500" />
        {{ answeredCount }} / {{ total }}
      </span>
    </div>

    <div class="mt-2 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10px] text-slate-400">
      <span>已答 {{ answeredCount }}</span>
      <span class="text-slate-200">·</span>
      <span>未答 {{ unansweredCount }}</span>
      <span class="text-slate-200">·</span>
      <span>正确 {{ correctCount }}</span>
      <span class="text-slate-200">·</span>
      <span>标记 {{ markedCount }}</span>
    </div>

    <div class="mt-3 flex items-center justify-between gap-2">
      <div class="inline-flex items-center rounded-lg bg-slate-100/80 p-0.5">
        <button
          type="button"
          class="rounded-md px-2 py-0.5 text-[10.5px] font-medium transition-colors"
          :class="
            !markOnly
              ? 'bg-white text-kiwi-700 shadow-sm'
              : 'text-slate-500 hover:text-slate-700'
          "
          @click="markOnly = false"
        >
          全部
        </button>
        <button
          type="button"
          class="rounded-md px-2 py-0.5 text-[10.5px] font-medium transition-colors"
          :class="
            markOnly
              ? 'bg-white text-kiwi-700 shadow-sm'
              : 'text-slate-500 hover:text-slate-700'
          "
          @click="markOnly = true"
        >
          标记 {{ markedCount }}
        </button>
      </div>
      <span class="text-[10px] text-slate-400">点击题号定位 / 生成</span>
    </div>

    <div
      v-if="!visibleEntries.length"
      class="mt-3 rounded-xl border border-dashed border-slate-200/80 px-2 py-5 text-center text-[10.5px] text-slate-400"
    >
      {{ markOnly ? '还没有标记的题目' : '题目准备中…' }}
    </div>
    <div
      v-else
      class="answer-sheet-grid mt-2.5 grid max-h-[min(46vh,420px)] grid-cols-5 gap-1.5 overflow-y-auto overscroll-contain pr-0.5"
    >
      <div v-for="entry in visibleEntries" :key="entry.index" class="group relative">
        <button
          type="button"
          class="answer-cell"
          :class="cellClass(entry)"
          :title="cellTitle(entry)"
          :aria-label="cellTitle(entry)"
          :aria-current="entry.active ? 'step' : undefined"
          :disabled="loading"
          @click="emit('select', entry)"
        >
          {{ entry.index }}
        </button>
        <button
          v-if="entry.questionId"
          type="button"
          class="absolute -right-1 -top-1 z-10 grid h-4 w-4 place-items-center rounded-full border transition-all"
          :class="
            entry.marked
              ? 'border-amber-500 bg-amber-500 text-white shadow-sm'
              : entry.active || entry.current
                ? 'border-slate-200 bg-white/95 text-slate-300 hover:border-amber-400 hover:text-amber-500'
                : 'border-slate-200 bg-white/95 text-slate-300 opacity-0 hover:border-amber-400 hover:text-amber-500 group-hover:opacity-100 group-focus-within:opacity-100'
          "
          :title="entry.marked ? '取消标记' : '标记本题'"
          :aria-label="entry.marked ? `取消标记第 ${entry.index} 题` : `标记第 ${entry.index} 题`"
          :aria-pressed="entry.marked"
          @click.stop="emit('toggle-mark', entry.questionId)"
        >
          <KiwiIcon name="flag" :size="10" />
        </button>
      </div>
    </div>

    <div class="mt-3 grid grid-cols-2 gap-x-3 gap-y-1 text-[10px] text-slate-400">
      <span class="flex items-center gap-1.5">
        <i class="h-2.5 w-2.5 rounded-sm border border-emerald-300 bg-emerald-50" />
        已答正确
      </span>
      <span class="flex items-center gap-1.5">
        <i class="h-2.5 w-2.5 rounded-sm border border-rose-300 bg-rose-50" />
        已答错误
      </span>
      <span class="flex items-center gap-1.5">
        <i class="h-2.5 w-2.5 rounded-sm border border-kiwi-400 bg-kiwi-50" />
        当前题目
      </span>
      <span class="flex items-center gap-1.5">
        <i class="h-2.5 w-2.5 rounded-sm border border-slate-300 bg-white/80" />
        未答（可点击）
      </span>
      <span class="flex items-center gap-1.5">
        <i class="flex h-2.5 w-2.5 items-center justify-center rounded-full bg-amber-500 text-white"><KiwiIcon name="flag" :size="6" /></i>
        已标记
      </span>
    </div>
  </div>
</template>
