<script setup lang="ts">
// MistakesView：错题本 —— 覆盖客观题与主观题，支持按题型筛选、展开解析与评分维度。
import { computed, onMounted, ref, watch } from 'vue'
import {
  useStudyStore,
  QUESTION_TYPE_LABEL,
  type Mistake,
  type MistakeGroup,
  type MistakePracticeFilters,
  type QuestionType,
} from '@/stores/study'
import KiwiIcon from '@/components/ui/KiwiIcon.vue'
import KiwiSelect from '@/components/ui/KiwiSelect.vue'
import KiwiEmpty from '@/components/ui/KiwiEmpty.vue'

const emit = defineEmits<{
  (e: 'cite', slug: string): void
  (e: 'practice', filters: MistakePracticeFilters): void
}>()

const study = useStudyStore()
const expanded = ref<Set<string>>(new Set())
const filterType = ref<'all' | QuestionType>('all')
const filterTopic = ref<'all' | string>('all')
const viewMode = ref<'list' | 'deck' | 'date'>('list')
const filterDeck = ref<string | null>(null)
const filterDate = ref<string | null>(null)

const VIEW_MODES: Array<{ value: 'list' | 'deck' | 'date'; label: string }> = [
  { value: 'list', label: '题目列表' },
  { value: 'deck', label: '按 Anki 牌组' },
  { value: 'date', label: '按时间' },
]

const viewLoading = computed(() =>
  viewMode.value === 'list' ? study.mistakesLoading : study.mistakeGroupsLoading,
)
const hasDrillFilter = computed(
  () => viewMode.value === 'list' && (filterDeck.value !== null || filterDate.value !== null),
)
const maxGroupCount = computed(() =>
  Math.max(1, ...study.mistakeGroups.map((group) => group.count)),
)
const practiceDisabled = computed(() =>
  viewMode.value === 'list'
    ? !filtered.value.length
    : !study.mistakeGroupsTotal,
)

const filters: Array<{ value: 'all' | QuestionType; label: string }> = [
  { value: 'all', label: '全部' },
  { value: 'single_choice', label: '单选' },
  { value: 'multiple_choice', label: '多选' },
  { value: 'true_false', label: '判断' },
  { value: 'fill_blank', label: '填空' },
  { value: 'short_answer', label: '简答' },
  { value: 'case_analysis', label: '案例' },
  { value: 'essay', label: '论文' },
]

const filtered = computed(() =>
  study.mistakes.filter(
    (m) =>
      (filterType.value === 'all' || m.question_type === filterType.value) &&
      (filterTopic.value === 'all' || m.cite_slug === filterTopic.value),
  ),
)

// 知识点筛选项从已加载错题中归纳，按出现次数降序。
const topicOptions = computed(() => {
  const counts = new Map<string, { slug: string; title: string; count: number }>()
  for (const m of study.mistakes) {
    if (!m.cite_slug) continue
    const entry = counts.get(m.cite_slug)
    if (entry) entry.count += 1
    else
      counts.set(m.cite_slug, {
        slug: m.cite_slug,
        title: m.cite_title || m.cite_slug,
        count: 1,
      })
  }
  return [...counts.values()].sort((a, b) => b.count - a.count)
})

const topicFilterOptions = computed(() => [
  { value: 'all', label: '全部知识点' },
  ...topicOptions.value.map((t) => ({
    value: t.slug,
    label: `${t.title}（${t.count}）`,
  })),
])

function setFilterTopic(value: string | number) {
  filterTopic.value = String(value)
}

function difficultyTone(d?: string) {
  return d === 'hard'
    ? 'bg-rose-100/80 text-rose-700'
    : d === 'medium'
      ? 'bg-amber-100/80 text-amber-700'
      : 'bg-emerald-100/80 text-emerald-700'
}
const difficultyText: Record<string, string> = { basic: '基础', medium: '进阶', hard: '挑战' }

function toggle(id: string) {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
}

function fmtTime(s?: string) {
  if (!s) return ''
  const d = new Date(s)
  return d.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

const letter = (i: number) => String.fromCharCode(65 + i)

function chosenLabels(m: Mistake) {
  const set = m.selected_indexes?.length
    ? m.selected_indexes
    : m.selected_index >= 0
      ? [m.selected_index]
      : []
  return set.map(letter)
}
function correctLabels(m: Mistake) {
  const set = m.correct_indexes?.length
    ? m.correct_indexes
    : m.correct_index >= 0
      ? [m.correct_index]
      : []
  return set.map(letter)
}

const isChoice = (m: Mistake) =>
  ['single_choice', 'multiple_choice', 'true_false'].includes(m.question_type)
const isSubjective = (m: Mistake) =>
  ['short_answer', 'case_analysis', 'essay'].includes(m.question_type)

function reload() {
  if (viewMode.value === 'list') {
    // 牌组 / 日期下钻走服务端过滤；题型与知识点在本地组合筛选。
    void study.loadMistakes({
      deck: filterDeck.value,
      date: filterDate.value,
    })
    return
  }
  void study.loadMistakeGroups(viewMode.value, {
    questionType: filterType.value === 'all' ? undefined : filterType.value,
    topicSlug: filterTopic.value === 'all' ? undefined : filterTopic.value,
  })
}

function setViewMode(mode: 'list' | 'deck' | 'date') {
  if (viewMode.value === mode) return
  viewMode.value = mode
  filterDeck.value = null
  filterDate.value = null
  reload()
}

function openGroup(group: MistakeGroup) {
  if (viewMode.value === 'deck') {
    filterDeck.value = group.key
    filterDate.value = null
  } else {
    filterDate.value = group.key
    filterDeck.value = null
  }
  viewMode.value = 'list'
  reload()
}

function clearDrillFilter() {
  filterDeck.value = null
  filterDate.value = null
  reload()
}

function clearAllFilters() {
  const shouldReload = viewMode.value !== 'list' || hasDrillFilter.value
  filterType.value = 'all'
  filterTopic.value = 'all'
  filterDeck.value = null
  filterDate.value = null
  if (shouldReload) reload()
}

function practiceMistakes() {
  const filters: MistakePracticeFilters = {}
  if (filterType.value !== 'all') filters.questionType = filterType.value
  if (filterTopic.value !== 'all') filters.topicSlug = filterTopic.value
  if (viewMode.value === 'list') {
    if (filterDeck.value !== null) filters.deck = filterDeck.value
    if (filterDate.value !== null) filters.date = filterDate.value
  }
  emit('practice', filters)
}

function typeLabel(type: string) {
  return QUESTION_TYPE_LABEL[type as QuestionType] || type
}

function groupTypeEntries(group: MistakeGroup) {
  return Object.entries(group.question_types || {}).sort((a, b) => b[1] - a[1])
}

function formatGroupLabel(group: MistakeGroup) {
  if (viewMode.value !== 'date') return group.label || '普通练习'
  const parts = String(group.key || '').split('-').map(Number)
  if (parts.length !== 3 || parts.some((item) => Number.isNaN(item))) {
    return group.label || group.key
  }
  const [year, month, day] = parts
  const moment = new Date(year, month - 1, day)
  const weekdays = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']
  return `${year}年${String(month).padStart(2, '0')}月${String(day).padStart(2, '0')}日 ${weekdays[moment.getDay()]}`
}

function formatDateKey(key: string) {
  const parts = String(key || '').split('-').map(Number)
  if (parts.length !== 3 || parts.some((item) => Number.isNaN(item))) return key
  const [year, month, day] = parts
  return `${year}年${String(month).padStart(2, '0')}月${String(day).padStart(2, '0')}日`
}

watch([filterType, filterTopic], () => {
  if (viewMode.value !== 'list') reload()
})

onMounted(reload)
</script>

<template>
  <div class="space-y-3 animate-fade-up">
    <div class="mb-1 flex flex-wrap items-center justify-between gap-2">
      <div class="flex min-w-0 items-center gap-2">
        <span class="w-9 h-9 rounded-xl bg-gradient-to-br from-rose-400 to-rose-600 text-white grid place-items-center shadow-sm">
          <KiwiIcon name="bookOpen" :size="16" />
        </span>
        <div>
          <h3 class="font-semibold text-slate-800">错题本</h3>
          <p class="text-xs text-slate-400">
            <template v-if="viewMode === 'list'">
              {{ study.mistakesTotal }} 道曾答错的题 · 覆盖主客观题型
            </template>
            <template v-else>
              {{ study.mistakeGroupsTotal }} 道错题 ·
              {{ viewMode === 'deck' ? '按 Anki 牌组聚合' : '按日期聚合' }}
            </template>
          </p>
        </div>
      </div>
      <div class="flex shrink-0 items-center gap-1.5">
        <button
          type="button"
          class="kiwi-btn-primary !px-3 !py-1.5 !text-[11.5px]"
          :disabled="practiceDisabled || study.questionLoading"
          title="按当前筛选随机抽取错题练习"
          @click="practiceMistakes"
        >
          <KiwiIcon name="play" :size="13" />
          随机练习错题
        </button>
        <button class="kiwi-btn-ghost !p-1.5" title="刷新" :disabled="viewLoading" @click="reload">
          <KiwiIcon name="refresh" :size="15" :spin="viewLoading" />
        </button>
      </div>
    </div>

    <!-- 聚合视图 / 题型 / 知识点筛选 -->
    <div class="flex flex-wrap items-center gap-1.5">
      <div class="inline-flex items-center rounded-xl bg-slate-100/80 p-1">
        <button
          v-for="item in VIEW_MODES"
          :key="item.value"
          type="button"
          class="rounded-lg px-2.5 py-1 text-[11px] font-medium transition-colors"
          :class="
            viewMode === item.value
              ? 'bg-white text-kiwi-700 shadow-sm'
              : 'text-slate-500 hover:text-slate-700'
          "
          @click="setViewMode(item.value)"
        >
          {{ item.label }}
        </button>
      </div>

      <span class="mx-0.5 h-4 w-px bg-slate-200/80" />

      <button
        v-for="f in filters"
        :key="f.value"
        class="px-2.5 py-1 rounded-lg text-[11px] border transition-colors"
        :class="
          filterType === f.value
            ? 'border-kiwi-300 bg-kiwi-50 text-kiwi-700 font-medium'
            : 'border-slate-200/70 bg-white/60 text-slate-400 hover:border-kiwi-200'
        "
        @click="filterType = f.value"
      >
        {{ f.label }}
      </button>

      <span class="mx-0.5 h-4 w-px bg-slate-200/80" />

      <KiwiSelect
        class="w-[180px] max-w-[220px]"
        :model-value="filterTopic"
        :options="topicFilterOptions"
        title="按知识点筛选"
        width="w-56"
        trigger-class="!h-[26px] !w-full !justify-between !rounded-lg !border !border-slate-200/70 !bg-white/60 !px-1.5 !text-[11px] !text-slate-500"
        @update:model-value="setFilterTopic"
      />

      <button
        v-if="filterType !== 'all' || filterTopic !== 'all' || hasDrillFilter"
        class="px-2 py-1 rounded-lg text-[11px] text-slate-400 hover:text-slate-600 underline underline-offset-2"
        @click="clearAllFilters"
      >
        清除筛选
      </button>
    </div>

    <!-- 当前下钻条件 -->
    <div v-if="hasDrillFilter" class="flex flex-wrap items-center gap-1.5">
      <span class="text-[11px] text-slate-400">当前聚合：</span>
      <span
        v-if="filterDeck !== null"
        class="inline-flex items-center gap-1.5 rounded-lg border border-violet-200/70 bg-violet-50/70 px-2 py-1 text-[11px] text-violet-700"
      >
        <KiwiIcon name="layers" :size="11" />
        牌组：{{ filterDeck || '普通练习' }}
        <button
          type="button"
          class="grid h-4 w-4 place-items-center rounded-full text-violet-400 hover:bg-white hover:text-violet-700"
          title="取消牌组筛选"
          @click="clearDrillFilter"
        >
          <KiwiIcon name="close" :size="9" />
        </button>
      </span>
      <span
        v-if="filterDate !== null"
        class="inline-flex items-center gap-1.5 rounded-lg border border-amber-200/70 bg-amber-50/70 px-2 py-1 text-[11px] text-amber-700"
      >
        <KiwiIcon name="calendar" :size="11" />
        日期：{{ formatDateKey(filterDate) }}
        <button
          type="button"
          class="grid h-4 w-4 place-items-center rounded-full text-amber-500 hover:bg-white hover:text-amber-700"
          title="取消日期筛选"
          @click="clearDrillFilter"
        >
          <KiwiIcon name="close" :size="9" />
        </button>
      </span>
    </div>

    <!-- 加载中 -->
    <div v-if="viewLoading" class="grid md:grid-cols-2 2xl:grid-cols-3 gap-3">
      <div v-for="i in 4" :key="i" class="kiwi-card p-4 space-y-2">
        <div class="h-3 rounded bg-slate-200/60 animate-pulse w-3/4" />
        <div class="h-2.5 rounded bg-slate-200/40 animate-pulse w-1/2" />
        <div class="h-2.5 rounded bg-slate-200/40 animate-pulse w-2/3" />
      </div>
    </div>

    <!-- 聚合视图：按 Anki 牌组 / 时间 -->
    <template v-else-if="viewMode !== 'list'">
      <KiwiEmpty
        v-if="!study.mistakeGroups.length"
        :icon="viewMode === 'deck' ? 'layers' : 'calendar'"
        title="没有可聚合的错题"
        :desc="
          filterType === 'all' && filterTopic === 'all'
            ? '答题中答错的题目会按牌组或日期汇总到这里'
            : '当前筛选条件下没有错题记录'
        "
      />
      <div v-else class="grid md:grid-cols-2 2xl:grid-cols-3 gap-3">
        <button
          v-for="group in study.mistakeGroups"
          :key="group.key || '__plain__'"
          type="button"
          class="kiwi-card group flex flex-col gap-3 p-4 text-left transition-all hover:border-kiwi-200 hover:shadow-soft"
          @click="openGroup(group)"
        >
          <div class="flex items-start gap-3">
            <span
              class="grid h-9 w-9 shrink-0 place-items-center rounded-xl border"
              :class="
                viewMode === 'deck'
                  ? 'border-violet-100 bg-violet-50/80 text-violet-600'
                  : 'border-amber-100 bg-amber-50/80 text-amber-600'
              "
            >
              <KiwiIcon :name="viewMode === 'deck' ? 'layers' : 'calendar'" :size="16" />
            </span>
            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-2">
                <p class="truncate text-sm font-medium text-slate-800" :title="formatGroupLabel(group)">
                  {{ formatGroupLabel(group) }}
                </p>
                <span class="ml-auto shrink-0 rounded-full bg-kiwi-50 px-2 py-0.5 text-[10.5px] font-semibold tabular-nums text-kiwi-700">
                  {{ group.count }} 题
                </span>
              </div>
              <p class="mt-0.5 text-[10.5px] text-slate-400">
                {{ viewMode === 'deck' ? (group.key ? 'Anki 牌组' : '非 Anki 牌组题目') : '错题日期' }}
                <template v-if="group.last_at"> · 最近 {{ fmtTime(group.last_at) }}</template>
              </p>
            </div>
          </div>

          <div class="h-1.5 w-full overflow-hidden rounded-full bg-slate-100/80">
            <div
              class="h-full rounded-full bg-gradient-to-r from-kiwi-400 to-rose-400 transition-all"
              :style="{ width: `${Math.max(8, Math.round((group.count / maxGroupCount) * 100))}%` }"
            />
          </div>

          <div class="flex flex-wrap items-center gap-1.5">
            <span
              v-for="[type, count] in groupTypeEntries(group)"
              :key="type"
              class="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500"
            >
              {{ typeLabel(type) }} {{ count }}
            </span>
            <span class="ml-auto inline-flex items-center gap-0.5 text-[10.5px] font-medium text-kiwi-600 group-hover:text-kiwi-700">
              查看错题
              <KiwiIcon name="chevronRight" :size="10" />
            </span>
          </div>
        </button>
      </div>
    </template>

    <!-- 空态 -->
    <KiwiEmpty
      v-else-if="!filtered.length"
      icon="check"
      title="还没有错题"
      :desc="
        filterType === 'all' && filterTopic === 'all' && !hasDrillFilter
          ? '答题中答错的题目会沉淀到这里，方便集中回顾弱点'
          : '当前筛选条件下没有错题记录'
      "
    />

    <!-- 错题列表 -->
    <div v-else class="grid md:grid-cols-2 2xl:grid-cols-3 gap-3">
      <div v-for="m in filtered" :key="m.attempt_id" class="kiwi-card p-4 flex flex-col">
        <div class="flex items-start gap-2 mb-2">
          <div class="flex-1 min-w-0">
            <div class="flex items-center gap-1.5 mb-1">
              <span class="px-1.5 py-0.5 rounded bg-slate-100 text-[10px] text-slate-500">
                {{ QUESTION_TYPE_LABEL[m.question_type] || '题目' }}
              </span>
              <span
                class="px-1.5 py-0.5 rounded-full text-[10px] font-medium"
                :class="difficultyTone(m.difficulty)"
              >
                {{ difficultyText[m.difficulty] || m.difficulty }}
              </span>
              <span
                v-if="m.cite_title"
                class="max-w-[150px] truncate px-1.5 py-0.5 rounded bg-kiwi-50/80 text-[10px] text-kiwi-600"
                :title="m.cite_title"
              >
                {{ m.cite_title }}
              </span>
              <span
                v-if="m.deck"
                class="inline-flex max-w-[170px] items-center gap-1 truncate rounded bg-violet-50 px-1.5 py-0.5 text-[10px] text-violet-600"
                :title="m.deck"
              >
                <KiwiIcon name="layers" :size="9" class="shrink-0" />
                <span class="truncate">{{ m.deck }}</span>
              </span>
            </div>
            <p class="text-sm text-slate-700 leading-relaxed line-clamp-3">{{ m.question }}</p>
          </div>
        </div>

        <!-- 作答情况 -->
        <div v-if="isChoice(m)" class="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs mb-2.5">
          <span class="text-rose-500 flex items-center gap-1">
            <KiwiIcon name="close" :size="12" />
            你选了 {{ chosenLabels(m).join('、') || '未选' }}
          </span>
          <span class="text-emerald-600 flex items-center gap-1">
            <KiwiIcon name="check" :size="12" />
            正确 {{ correctLabels(m).join('、') || '见解析' }}
          </span>
        </div>
        <div v-else-if="isSubjective(m)" class="text-xs mb-2.5 flex items-center gap-2">
          <span class="text-slate-400">得分</span>
          <span class="font-semibold tabular-nums text-slate-600">
            {{ m.score ?? '—' }} / 100
          </span>
          <span class="text-slate-300">·</span>
          <span class="text-slate-400">{{ fmtTime(m.created_at) }}</span>
        </div>
        <div v-else class="text-xs mb-2.5">
          <span class="text-slate-400">你的答案：</span>
          <span class="text-rose-500">{{ m.user_answer || '未作答' }}</span>
        </div>

        <!-- 展开 -->
        <button
          class="inline-flex items-center gap-1 text-xs text-kiwi-600 hover:text-kiwi-700 font-medium mt-auto self-start"
          @click="toggle(m.attempt_id)"
        >
          <KiwiIcon name="chevron" :size="13" :class="expanded.has(m.attempt_id) ? 'rotate-180' : ''" />
          {{ expanded.has(m.attempt_id) ? '收起解析' : '查看解析与作答' }}
        </button>

        <div v-if="expanded.has(m.attempt_id)" class="mt-3 pt-3 border-t border-slate-100 animate-fade-in space-y-3">
          <!-- 主观题作答 -->
          <div v-if="m.user_answer && !isChoice(m)">
            <p class="text-[11px] font-medium text-slate-500 mb-1">你的作答</p>
            <p class="text-xs text-slate-600 leading-relaxed whitespace-pre-wrap max-h-40 overflow-y-auto rounded-lg bg-slate-50/70 px-3 py-2">
              {{ m.user_answer }}
            </p>
          </div>

          <!-- 评分维度 -->
          <div v-if="m.dimensions?.length" class="space-y-1.5">
            <p class="text-[11px] font-medium text-slate-500">评分维度</p>
            <div
              v-for="d in m.dimensions"
              :key="d.key"
              class="flex items-center gap-2 text-[11px]"
            >
              <span class="w-16 shrink-0 text-slate-500">{{ d.label }}</span>
              <div class="flex-1 h-1.5 rounded-full bg-slate-200/60 overflow-hidden">
                <div
                  class="h-full rounded-full bg-kiwi-500"
                  :style="{ width: `${d.max_score ? (d.score / d.max_score) * 100 : 0}%` }"
                />
              </div>
              <span class="text-slate-400 tabular-nums shrink-0">{{ d.score }} / {{ d.max_score }}</span>
            </div>
          </div>

          <div>
            <p class="text-[11px] font-medium text-slate-500 mb-1">解析</p>
            <p class="text-xs text-slate-500 leading-relaxed whitespace-pre-wrap">
              {{ m.explanation || '暂无解析' }}
            </p>
          </div>

          <button
            v-if="m.cite_slug"
            class="text-[11px] text-slate-400 hover:text-kiwi-600 flex items-center gap-1 transition-colors"
            @click="emit('cite', m.cite_slug || '')"
          >
            <KiwiIcon name="wiki" :size="11" />
            出自：{{ m.cite_slug }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
