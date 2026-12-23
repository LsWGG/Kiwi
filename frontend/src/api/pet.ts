/** 桌面宠物：多宠物库、可配置动作、SVG 矢量图与宠物包导入导出。 */
import { download, request, upload } from './client'

export type PetTrigger =
  | 'idle'
  | 'click'
  | 'drag'
  | 'auto'
  | 'idle_long'
  | 'study'
  | 'arrive'

export type PetAnimation =
  | 'none'
  | 'float'
  | 'bounce'
  | 'sway'
  | 'hop'
  | 'spin'
  | 'pulse'
  | 'shake'
  | 'sleep'
  | 'wander'
  | 'stretch'

export type PetMood = 'idle' | 'happy' | 'drag' | 'sleep'

export interface PetActionSvg {
  url: string
  filename: string
  size: number
  updated_at: string
}

export interface PetAction {
  id: string
  name: string
  trigger: PetTrigger
  animation: PetAnimation
  lines: string[]
  weight: number
  enabled: boolean
  duration_ms: number
  svg: PetActionSvg | null
}

export interface PetActionInput {
  id: string
  name: string
  trigger: PetTrigger
  animation: PetAnimation
  lines: string[]
  weight: number
  enabled: boolean
  duration_ms: number
}

export interface PetProfile {
  id: string
  key: string
  name: string
  description: string
  author: string
  version: string
  builtin: boolean
  size: number
  smart: boolean
  actions: PetAction[]
}

export interface PetLibrary {
  active_id: string | null
  pets: PetProfile[]
}

export interface PetUpdatePatch {
  name?: string
  description?: string
  author?: string
  version?: string
  size?: number
  smart?: boolean
  actions?: PetActionInput[]
}

export const PET_TRIGGER_OPTIONS: Array<{ value: PetTrigger; label: string; hint: string }> = [
  { value: 'idle', label: '待机', hint: '没有其他动作时一直展示' },
  { value: 'click', label: '点击', hint: '被点击时触发' },
  { value: 'drag', label: '拖动', hint: '被拖动时触发' },
  { value: 'auto', label: '随机自动', hint: '隔一段时间随机做一次' },
  { value: 'idle_long', label: '长时间无操作', hint: '闲置一段时间后触发' },
  { value: 'study', label: '学习模式', hint: '位于学习模式时触发' },
  { value: 'arrive', label: '进入页面', hint: '宠物应用或页面出现时触发' },
]

export const PET_ANIMATION_OPTIONS: Array<{ value: PetAnimation; label: string }> = [
  { value: 'float', label: '漂浮' },
  { value: 'bounce', label: '弹跳' },
  { value: 'sway', label: '摇摆' },
  { value: 'hop', label: '蹦跳' },
  { value: 'spin', label: '转圈' },
  { value: 'pulse', label: '呼吸' },
  { value: 'shake', label: '抖动' },
  { value: 'sleep', label: '打盹' },
  { value: 'wander', label: '漫步' },
  { value: 'stretch', label: '伸懒腰' },
  { value: 'none', label: '静止' },
]

export function getPetLibrary() {
  return request<PetLibrary>('/pet/config')
}

export function setActivePet(petId: string | null) {
  return request<PetLibrary>('/pet/active', {
    method: 'PUT',
    body: JSON.stringify({ pet_id: petId }),
  })
}

export function createPet(name?: string, copyFrom?: string) {
  return request<PetLibrary>('/pet/pets', {
    method: 'POST',
    body: JSON.stringify({ name: name || undefined, copy_from: copyFrom || undefined }),
  })
}

export function updatePet(petId: string, patch: PetUpdatePatch) {
  return request<PetLibrary>(`/pet/pets/${encodeURIComponent(petId)}`, {
    method: 'PUT',
    body: JSON.stringify(patch),
  })
}

export function deletePet(petId: string) {
  return request<PetLibrary>(`/pet/pets/${encodeURIComponent(petId)}`, {
    method: 'DELETE',
  })
}

export function resetPetActions(petId: string) {
  return request<PetLibrary>(`/pet/pets/${encodeURIComponent(petId)}/reset`, {
    method: 'POST',
  })
}

export function uploadPetActionSvg(petId: string, actionId: string, file: File) {
  const form = new FormData()
  form.append('file', file)
  return upload<PetLibrary>(
    `/pet/pets/${encodeURIComponent(petId)}/actions/${encodeURIComponent(actionId)}/svg`,
    form,
  )
}

export function deletePetActionSvg(petId: string, actionId: string) {
  return request<PetLibrary>(
    `/pet/pets/${encodeURIComponent(petId)}/actions/${encodeURIComponent(actionId)}/svg`,
    { method: 'DELETE' },
  )
}

export function importPetPackage(file: File, overwrite = false) {
  const form = new FormData()
  form.append('file', file)
  return upload<PetLibrary>(`/pet/import?overwrite=${overwrite ? 'true' : 'false'}`, form)
}

export function exportPetPackage(petId: string, fallbackName = 'kiwi-pet.zip') {
  return download(`/pet/pets/${encodeURIComponent(petId)}/export`, fallbackName)
}

export function downloadPetDevKit() {
  return download('/pet/dev-kit', 'kiwi-pet-dev-kit.zip')
}
