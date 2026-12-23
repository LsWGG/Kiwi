import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import {
  createPet as createPetApi,
  deletePet as deletePetApi,
  deletePetActionSvg,
  downloadPetDevKit,
  exportPetPackage,
  getPetLibrary,
  importPetPackage,
  resetPetActions,
  setActivePet as setActivePetApi,
  updatePet as updatePetApi,
  uploadPetActionSvg,
  type PetAction,
  type PetActionInput,
  type PetActionSvg,
  type PetAnimation,
  type PetLibrary,
  type PetProfile,
  type PetTrigger,
  type PetUpdatePatch,
} from '@/api/pet'

const TRIGGERS: PetTrigger[] = [
  'idle',
  'click',
  'drag',
  'auto',
  'idle_long',
  'study',
  'arrive',
]
const ANIMATIONS: PetAnimation[] = [
  'none',
  'float',
  'bounce',
  'sway',
  'hop',
  'spin',
  'pulse',
  'shake',
  'sleep',
  'wander',
  'stretch',
]

function normalizeSvg(raw: unknown): PetActionSvg | null {
  if (!raw || typeof raw !== 'object') return null
  const item = raw as Partial<PetActionSvg>
  if (typeof item.url !== 'string' || !item.url.startsWith('/media/pet/')) return null
  return {
    url: item.url,
    filename: typeof item.filename === 'string' ? item.filename : '',
    size: typeof item.size === 'number' ? item.size : 0,
    updated_at: typeof item.updated_at === 'string' ? item.updated_at : '',
  }
}

function normalizeAction(raw: unknown): PetAction | null {
  if (!raw || typeof raw !== 'object') return null
  const item = raw as Partial<PetAction>
  if (typeof item.id !== 'string' || !item.id) return null
  const trigger = TRIGGERS.includes(item.trigger as PetTrigger)
    ? (item.trigger as PetTrigger)
    : 'auto'
  const animation = ANIMATIONS.includes(item.animation as PetAnimation)
    ? (item.animation as PetAnimation)
    : 'bounce'
  return {
    id: item.id,
    name: typeof item.name === 'string' && item.name.trim() ? item.name.slice(0, 40) : '动作',
    trigger,
    animation,
    lines: Array.isArray(item.lines)
      ? item.lines.map((line) => String(line).trim()).filter(Boolean).slice(0, 12)
      : [],
    weight: Math.min(10, Math.max(1, Math.round(Number(item.weight) || 1))),
    enabled: item.enabled !== false,
    duration_ms: Math.min(8000, Math.max(600, Math.round(Number(item.duration_ms) || 1600))),
    svg: normalizeSvg(item.svg),
  }
}

function normalizePet(raw: unknown): PetProfile | null {
  if (!raw || typeof raw !== 'object') return null
  const item = raw as Partial<PetProfile>
  if (typeof item.id !== 'string' || !item.id) return null
  return {
    id: item.id,
    key: typeof item.key === 'string' && item.key ? item.key : item.id,
    name: typeof item.name === 'string' && item.name.trim() ? item.name.slice(0, 40) : '未命名宠物',
    description: typeof item.description === 'string' ? item.description : '',
    author: typeof item.author === 'string' ? item.author : '',
    version: typeof item.version === 'string' && item.version ? item.version : '1.0.0',
    builtin: item.builtin === true,
    size: Math.min(320, Math.max(64, Math.round(Number(item.size) || 120))),
    smart: item.smart !== false,
    actions: Array.isArray(item.actions)
      ? item.actions.map(normalizeAction).filter((action): action is PetAction => action !== null)
      : [],
  }
}

function normalizeLibrary(raw: Partial<PetLibrary> | null | undefined): PetLibrary {
  const pets = Array.isArray(raw?.pets)
    ? raw!.pets.map(normalizePet).filter((pet): pet is PetProfile => pet !== null)
    : []
  const activeId =
    typeof raw?.active_id === 'string' && pets.some((pet) => pet.id === raw.active_id)
      ? raw.active_id
      : null
  return { active_id: activeId, pets }
}

export function toPetActionInput(action: PetAction): PetActionInput {
  return {
    id: action.id,
    name: action.name,
    trigger: action.trigger,
    animation: action.animation,
    lines: [...action.lines],
    weight: action.weight,
    enabled: action.enabled,
    duration_ms: action.duration_ms,
  }
}

export const usePetStore = defineStore('pet', () => {
  const library = ref<PetLibrary>(normalizeLibrary(null))
  const loading = ref(false)
  const loaded = ref(false)
  const error = ref('')

  const pets = computed(() => library.value.pets)
  const activeId = computed(() => library.value.active_id)
  const activePet = computed(
    () => library.value.pets.find((pet) => pet.id === library.value.active_id) || null,
  )

  function apply(data: PetLibrary) {
    library.value = normalizeLibrary(data)
    loaded.value = true
    error.value = ''
  }

  async function load(force = false) {
    if (loaded.value && !force) return
    loading.value = true
    try {
      apply(await getPetLibrary())
    } catch (e: any) {
      error.value = e?.message || '读取桌面宠物配置失败'
    } finally {
      loading.value = false
    }
  }

  async function setActive(petId: string | null) {
    apply(await setActivePetApi(petId))
    return library.value
  }

  async function createPet(name?: string, copyFrom?: string) {
    apply(await createPetApi(name, copyFrom))
    return library.value
  }

  async function updatePet(petId: string, patch: PetUpdatePatch) {
    apply(await updatePetApi(petId, patch))
    return library.value
  }

  async function saveActions(petId: string, actions: PetActionInput[]) {
    return updatePet(petId, { actions })
  }

  async function deletePet(petId: string) {
    apply(await deletePetApi(petId))
    return library.value
  }

  async function resetActions(petId: string) {
    apply(await resetPetActions(petId))
    return library.value
  }

  async function uploadSvg(petId: string, actionId: string, file: File) {
    apply(await uploadPetActionSvg(petId, actionId, file))
    return library.value
  }

  async function removeSvg(petId: string, actionId: string) {
    apply(await deletePetActionSvg(petId, actionId))
    return library.value
  }

  async function importPet(file: File, overwrite = false) {
    apply(await importPetPackage(file, overwrite))
    return library.value
  }

  function exportPet(petId: string, fallbackName?: string) {
    return exportPetPackage(petId, fallbackName)
  }

  function downloadDevKit() {
    return downloadPetDevKit()
  }

  return {
    library,
    pets,
    activeId,
    activePet,
    loading,
    loaded,
    error,
    load,
    setActive,
    createPet,
    updatePet,
    saveActions,
    deletePet,
    resetActions,
    uploadSvg,
    removeSvg,
    importPet,
    exportPet,
    downloadDevKit,
  }
})
