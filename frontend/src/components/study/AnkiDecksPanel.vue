<script setup lang="ts">
// AnkiDecksPanel：导入的 Anki 牌组列表、卡片查看与管理，并按牌组开始练习。
import { computed, onMounted, ref, watch } from 'vue'
import { useKbsStore } from '@/stores/kbs'
import {
  useStudyStore,
  QUESTION_TYPE_LABEL,
  type AnkiCard,
  type AnkiDeck,
  type QuestionType,
} from '@/stores/study'
import KiwiIcon from '@/components/ui/KiwiIcon.vue'
import KiwiEmpty from '@/components/ui/KiwiEmpty.vue'
import KiwiConfirm from '@/components/ui/KiwiConfirm.vue'
import { toast } from '@/components/ui/toast'

const emit = defineEmits<{ (e: 'practice', deck: string): void }>()

const kbs = useKbsStore()
const study = useStudyStore()

const importing = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)

const expandedDeck = ref<string | null>(null)
const cards = ref<AnkiCard[]>([])
const cardsLoading = ref(false)

const renamingDeck = ref<string | null>(null)
const renameValue = ref('')
const savingRename = ref(false)
const removingDeck = ref<AnkiDeck | null>(null)
const removingCard = ref<AnkiCard | null>(null)
const removingBusy = ref(false)

const totalCards = computed(() =>
  study.ankiDecks.reduce((sum, deck) => sum + deck.count, 0),
)

function typeLabel(type: string) {
  return QUESTION_TYPE_LABEL[type as QuestionType] || type
}

function typeEntries(deck: AnkiDeck) {
  return Object.entries(deck.types || {}).sort((a, b) => b[1] - a[1])
}

function pickAnkiFile() {
  if (!importing.value) fileInput.value?.click()
}

async function onAnkiFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  importing.value = true
  try {
    const result = await study.importAnki(file)
    const updated = result.updated || 0
    if (result.imported || updated) {
      const parts = []
      if (result.imported) parts.push(`新增 ${result.imported} 张`)
      if (updated) parts.push(`更新 ${updated} 张`)
      toast.success(
        `已${parts.join('，')}${result.skipped ? `，跳过 ${result.skipped} 张重复卡片` : ''}`,
      )
    } else {
      toast.info(`没有新卡片，${result.skipped} 张已在题库中`)
    }
    await study.loadAnkiDecks()
  } catch (e: any) {
    toast.error(e.message || '导入 Anki 牌组失败')
  } finally {
    importing.value = false
  }
}

async function toggleCards(deck: AnkiDeck) {
  if (expandedDeck.value === deck.name) {
    expandedDeck.value = null
    cards.value = []
    return
  }
  expandedDeck.value = deck.name
  cards.value = []
  cardsLoading.value = true
  try {
    cards.value = await study.listAnkiCards(deck.name, 200, 0)
  } catch (e: any) {
    toast.error(e.message || '读取牌组卡片失败')
    expandedDeck.value = null
  } finally {
    cardsLoading.value = false
  }
}

function startRename(deck: AnkiDeck) {
  renamingDeck.value = deck.name
  renameValue.value = deck.name
}

function cancelRename() {
  renamingDeck.value = null
  renameValue.value = ''
}

async function saveRename(deck: AnkiDeck) {
  const name = renameValue.value.trim()
  if (!name) {
    toast.error('牌组名不能为空')
    return
  }
  if (savingRename.value) return
  savingRename.value = true
  try {
    await study.renameAnkiDeck(deck.name, name)
    if (expandedDeck.value === deck.name) expandedDeck.value = name
    if (name !== deck.name) toast.success('牌组已重命名')
    cancelRename()
  } catch (e: any) {
    toast.error(e.message || '重命名失败')
  } finally {
    savingRename.value = false
  }
}

function removeDeck(deck: AnkiDeck) {
  if (removingBusy.value) return
  removingDeck.value = deck
}

function removeCard(card: AnkiCard) {
  if (removingBusy.value) return
  removingCard.value = card
}

function closeRemoveDeck(open: boolean) {
  if (!open && !removingBusy.value) removingDeck.value = null
}

function closeRemoveCard(open: boolean) {
  if (!open && !removingBusy.value) removingCard.value = null
}

async function confirmRemoveDeck() {
  const deck = removingDeck.value
  if (!deck || removingBusy.value) return
  removingBusy.value = true
  try {
    const result = await study.deleteAnkiDeck(deck.name)
    if (expandedDeck.value === deck.name) {
      expandedDeck.value = null
      cards.value = []
    }
    toast.success(`已删除牌组「${deck.name}」及 ${result.deleted} 张卡片`)
    removingDeck.value = null
  } catch (e: any) {
    toast.error(e.message || '删除牌组失败')
  } finally {
    removingBusy.value = false
  }
}

async function confirmRemoveCard() {
  const card = removingCard.value
  if (!card || removingBusy.value) return
  removingBusy.value = true
  try {
    await study.deleteAnkiCard(card.id)
    cards.value = cards.value.filter((item) => item.id !== card.id)
    toast.success('卡片已删除')
    removingCard.value = null
  } catch (e: any) {
    toast.error(e.message || '删除卡片失败')
  } finally {
    removingBusy.value = false
  }
}

async function reloadForKb() {
  expandedDeck.value = null
  cards.value = []
  cancelRename()
  await study.loadAnkiDecks()
}

watch(
  () => kbs.activeLearnKbId,
  () => {
    void reloadForKb()
  },
)

onMounted(() => {
  void study.loadAnkiDecks()
})
</script>

<template>
  <div class="space-y-4 animate-fade-up">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <div class="flex min-w-0 items-center gap-2">
        <span
          class="grid h-9 w-9 place-items-center rounded-xl bg-gradient-to-br from-kiwi-400 to-kiwi-600 text-white shadow-sm"
        >
          <KiwiIcon name="layers" :size="16" />
        </span>
        <div>
          <h3 class="font-semibold text-slate-800">Anki 牌组</h3>
          <p class="text-xs text-slate-400">
            {{ study.ankiDecks.length }} 个牌组 · {{ totalCards }} 张卡片 · 按牌组练习与管理
          </p>
        </div>
      </div>
      <div class="flex items-center gap-1">
        <button
          class="kiwi-btn-primary !px-3 !py-1.5 !text-xs"
          :disabled="importing"
          @click="pickAnkiFile"
        >
          <KiwiIcon :name="importing ? 'loader' : 'fileImport'" :size="13" :spin="importing" />
          {{ importing ? '导入中…' : '导入 Anki 牌组' }}
        </button>
        <input
          ref="fileInput"
          type="file"
          accept=".apkg,.colpkg"
          class="hidden"
          @change="onAnkiFile"
        />
        <button
          class="kiwi-btn-ghost !p-1.5"
          title="刷新"
          :disabled="study.ankiDecksLoading"
          @click="study.loadAnkiDecks()"
        >
          <KiwiIcon name="refresh" :size="15" :spin="study.ankiDecksLoading" />
        </button>
      </div>
    </div>

    <div v-if="study.ankiDecksLoading && !study.ankiDecks.length" class="space-y-2.5">
      <div v-for="i in 3" :key="i" class="kiwi-card flex items-center gap-3 p-4">
        <div class="h-9 w-9 animate-pulse rounded-xl bg-slate-200/60" />
        <div class="flex-1 space-y-2">
          <div class="h-3 w-1/2 animate-pulse rounded bg-slate-200/60" />
          <div class="h-2 w-1/3 animate-pulse rounded bg-slate-200/40" />
        </div>
      </div>
    </div>

    <KiwiEmpty
      v-else-if="!study.ankiDecks.length"
      icon="layers"
      title="还没有导入的 Anki 牌组"
      desc="导入 .apkg / .colpkg 牌组后，可在这里按牌组练习、查看卡片、重命名或删除。"
    >
      <button class="kiwi-btn-primary" :disabled="importing" @click="pickAnkiFile">
        <KiwiIcon :name="importing ? 'loader' : 'fileImport'" :size="14" :spin="importing" />
        {{ importing ? '导入中…' : '导入 Anki 牌组…' }}
      </button>
    </KiwiEmpty>

    <div v-else class="space-y-2.5">
      <div v-for="deck in study.ankiDecks" :key="deck.name" class="kiwi-card p-4">
        <div class="flex flex-wrap items-start gap-3">
          <span
            class="grid h-9 w-9 shrink-0 place-items-center rounded-xl border border-kiwi-100 bg-gradient-to-br from-kiwi-100 to-white text-kiwi-600"
          >
            <KiwiIcon name="layers" :size="15" />
          </span>

          <div class="min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-2">
              <template v-if="renamingDeck === deck.name">
                <input
                  v-model="renameValue"
                  class="h-8 min-w-0 flex-1 rounded-lg border border-kiwi-200 bg-white/90 px-2.5 text-[12.5px] text-slate-700 outline-none focus:border-kiwi-300 focus:ring-2 focus:ring-kiwi-200/60"
                  maxlength="120"
                  autofocus
                  @keydown.enter.prevent="saveRename(deck)"
                  @keydown.esc.prevent="cancelRename"
                />
                <button
                  class="kiwi-btn-primary !px-2.5 !py-1 !text-[11px]"
                  :disabled="savingRename"
                  @click="saveRename(deck)"
                >
                  保存
                </button>
                <button
                  class="kiwi-btn-ghost !px-2 !py-1 !text-[11px]"
                  :disabled="savingRename"
                  @click="cancelRename"
                >
                  取消
                </button>
              </template>
              <template v-else>
                <p class="break-all text-sm font-medium text-slate-700">{{ deck.name }}</p>
                <span class="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] tabular-nums text-slate-500">
                  {{ deck.count }} 张
                </span>
                <span
                  v-if="deck.due_count > 0"
                  class="rounded bg-amber-50 px-1.5 py-0.5 text-[10px] tabular-nums text-amber-700"
                >
                  待复习 {{ deck.due_count }}
                </span>
              </template>
            </div>
            <div class="mt-1.5 flex flex-wrap gap-1.5">
              <span
                v-for="[type, count] in typeEntries(deck)"
                :key="type"
                class="rounded bg-kiwi-50/80 px-1.5 py-0.5 text-[10px] text-kiwi-700"
              >
                {{ typeLabel(type) }} {{ count }}
              </span>
            </div>
          </div>

          <div class="flex shrink-0 items-center gap-1">
            <button
              class="kiwi-btn-primary !px-2.5 !py-1.5 !text-xs"
              @click="emit('practice', deck.name)"
            >
              <KiwiIcon name="play" :size="12" />
              开始练习
            </button>
            <button
              class="kiwi-btn-ghost !px-2 !py-1.5 !text-xs"
              :title="expandedDeck === deck.name ? '收起卡片' : '查看卡片'"
              @click="toggleCards(deck)"
            >
              <KiwiIcon
                name="chevron"
                :size="12"
                class="transition-transform"
                :class="expandedDeck === deck.name ? 'rotate-180' : ''"
              />
              {{ expandedDeck === deck.name ? '收起' : '卡片' }}
            </button>
            <button
              class="kiwi-btn-ghost !p-1.5"
              title="重命名牌组"
              @click="startRename(deck)"
            >
              <KiwiIcon name="edit" :size="13" />
            </button>
            <button
              class="kiwi-btn-ghost !p-1.5 text-rose-500 hover:text-rose-600"
              title="删除牌组"
              @click="removeDeck(deck)"
            >
              <KiwiIcon name="trash" :size="13" />
            </button>
          </div>
        </div>

        <div
          v-if="expandedDeck === deck.name"
          class="mt-3 border-t border-slate-200/60 pt-3"
        >
          <div v-if="cardsLoading" class="flex items-center gap-2 py-3 text-xs text-slate-400">
            <KiwiIcon name="loader" :size="13" spin />
            正在读取卡片…
          </div>
          <KiwiEmpty
            v-else-if="!cards.length"
            icon="layers"
            title="牌组里没有卡片"
            desc="卡片可能已被删除。"
          />
          <template v-else>
            <div class="max-h-[360px] space-y-2 overflow-y-auto overscroll-contain pr-1">
              <div
                v-for="card in cards"
                :key="card.id"
                class="rounded-xl border border-slate-200/70 bg-white/70 px-3 py-2.5"
              >
                <div class="flex items-start gap-2">
                  <div class="min-w-0 flex-1">
                    <p class="whitespace-pre-wrap text-[12.5px] leading-relaxed text-slate-700">
                      {{ card.question }}
                    </p>
                    <div v-if="card.options.length" class="mt-1 space-y-0.5">
                      <p
                        v-for="(option, index) in card.options"
                        :key="index"
                        class="flex gap-1.5 text-[11.5px] leading-relaxed text-slate-600"
                      >
                        <span class="shrink-0 font-medium text-slate-400">
                          {{ String.fromCharCode(65 + index) }}.
                        </span>
                        <span class="min-w-0 whitespace-pre-wrap">{{ option }}</span>
                      </p>
                    </div>
                    <p
                      v-if="card.answer"
                      class="mt-1 whitespace-pre-wrap text-[11.5px] leading-relaxed text-slate-500"
                    >
                      答案：{{ card.answer }}
                    </p>
                    <p
                      v-if="card.explanation"
                      class="mt-1 whitespace-pre-wrap text-[11px] leading-relaxed text-slate-400"
                    >
                      解析：{{ card.explanation }}
                    </p>
                    <div class="mt-1.5 flex flex-wrap items-center gap-1.5">
                      <span class="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500">
                        {{ typeLabel(card.question_type) }}
                      </span>
                      <span
                        v-for="tag in card.tags"
                        :key="tag"
                        class="rounded bg-slate-100/80 px-1.5 py-0.5 text-[10px] text-slate-400"
                      >
                        {{ tag }}
                      </span>
                    </div>
                  </div>
                  <button
                    class="kiwi-btn-ghost !p-1 text-slate-400 hover:text-rose-500"
                    title="删除卡片"
                    @click="removeCard(card)"
                  >
                    <KiwiIcon name="trash" :size="12" />
                  </button>
                </div>
              </div>
            </div>
            <p v-if="cards.length >= 200" class="mt-2 text-[10px] text-slate-400">
              仅展示前 200 张卡片。
            </p>
          </template>
        </div>
      </div>
    </div>

    <KiwiConfirm
      :model-value="!!removingDeck"
      title="删除 Anki 牌组"
      :message="
        removingDeck
          ? `确定删除牌组「${removingDeck.name}」的 ${removingDeck.count} 张卡片？删除后不可恢复。`
          : ''
      "
      confirm-text="删除牌组"
      danger
      @update:model-value="closeRemoveDeck"
      @confirm="confirmRemoveDeck"
    />
    <KiwiConfirm
      :model-value="!!removingCard"
      title="删除卡片"
      message="确定删除这张卡片？删除后不可恢复。"
      confirm-text="删除卡片"
      danger
      @update:model-value="closeRemoveCard"
      @confirm="confirmRemoveCard"
    />
  </div>
</template>
