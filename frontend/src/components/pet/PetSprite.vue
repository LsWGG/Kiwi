<script setup lang="ts">
/** 桌面宠物矢量形象：优先展示动作自定义 SVG；未上传或加载失败时使用内置小猕猴桃。 */
import { computed, ref, watch } from 'vue'
import type { PetMood } from '@/api/pet'

const props = withDefaults(
  defineProps<{
    svgUrl?: string
    name?: string
    mood?: PetMood
  }>(),
  { svgUrl: '', name: '小猕猴桃', mood: 'idle' },
)

const uid = `kiwi-pet-${Math.random().toString(36).slice(2, 8)}`
const failed = ref(false)

watch(
  () => props.svgUrl,
  () => {
    failed.value = false
  },
)

const seeds = Array.from({ length: 14 }, (_, index) => {
  const angle = (index / 14) * Math.PI * 2
  const radius = 43
  const x = 100 + Math.cos(angle) * radius
  const y = 107 + Math.sin(angle) * radius
  return {
    x: x.toFixed(1),
    y: y.toFixed(1),
    rotate: ((angle * 180) / Math.PI + 90).toFixed(1),
  }
})

const isHappy = computed(() => props.mood === 'happy')
const isDrag = computed(() => props.mood === 'drag')
const isSleep = computed(() => props.mood === 'sleep')
</script>

<template>
  <img
    v-if="svgUrl && !failed"
    :src="svgUrl"
    :alt="name"
    class="h-full w-full select-none object-contain"
    draggable="false"
    @error="failed = true"
  />
  <svg
    v-else
    viewBox="0 0 200 200"
    class="h-full w-full overflow-visible"
    role="img"
    :aria-label="name"
  >
    <defs>
      <radialGradient :id="`${uid}-skin`" cx="38%" cy="28%" r="85%">
        <stop offset="0" stop-color="#b08a5b" />
        <stop offset="0.55" stop-color="#8a6841" />
        <stop offset="1" stop-color="#6d5030" />
      </radialGradient>
      <radialGradient :id="`${uid}-flesh`" cx="42%" cy="34%" r="78%">
        <stop offset="0" stop-color="#c8e889" />
        <stop offset="0.68" stop-color="#9ccf5b" />
        <stop offset="1" stop-color="#78b346" />
      </radialGradient>
      <linearGradient :id="`${uid}-leaf`" x1="0" y1="0" x2="1" y2="1">
        <stop offset="0" stop-color="#78b957" />
        <stop offset="1" stop-color="#3f7f3c" />
      </linearGradient>
    </defs>

    <!-- 叶子与小梗 -->
    <path d="M100 42 C100 30 100 24 101 16" fill="none" stroke="#6f5233" stroke-width="6" stroke-linecap="round" />
    <path
      d="M103 26 C114 10 137 12 148 20 C139 35 118 40 103 26 Z"
      :fill="`url(#${uid}-leaf)`"
      stroke="#356b34"
      stroke-width="2"
    />
    <path d="M108 25 C119 23 131 22 141 21" fill="none" stroke="#d6efb4" stroke-width="1.6" stroke-linecap="round" opacity="0.8" />

    <!-- 毛茸茸外皮 + 果肉 -->
    <ellipse cx="100" cy="108" rx="78" ry="73" :fill="`url(#${uid}-skin)`" stroke="#5c4228" stroke-width="3" />
    <ellipse cx="100" cy="108" rx="67" ry="62" :fill="`url(#${uid}-flesh)`" />
    <ellipse cx="100" cy="108" rx="55" ry="50" fill="#d8efb0" opacity="0.55" />

    <!-- 果籽 -->
    <ellipse
      v-for="(seed, index) in seeds"
      :key="index"
      :cx="seed.x"
      :cy="seed.y"
      rx="2.6"
      ry="4.4"
      fill="#2e2a23"
      :transform="`rotate(${seed.rotate} ${seed.x} ${seed.y})`"
    />

    <!-- 果心 -->
    <ellipse cx="100" cy="108" rx="35" ry="33" fill="#fbf6df" stroke="#eadfbd" stroke-width="2.5" />

    <!-- 腮红 -->
    <ellipse cx="64" cy="116" rx="9" ry="5" fill="#f39b9b" :opacity="isHappy ? 0.75 : 0.48" />
    <ellipse cx="136" cy="116" rx="9" ry="5" fill="#f39b9b" :opacity="isHappy ? 0.75 : 0.48" />

    <!-- 待机 -->
    <g v-if="!isHappy && !isDrag && !isSleep">
      <circle cx="84" cy="101" r="9" fill="#ffffff" stroke="#3c3328" stroke-width="1.8" />
      <circle cx="116" cy="101" r="9" fill="#ffffff" stroke="#3c3328" stroke-width="1.8" />
      <circle cx="85.5" cy="102" r="4.3" fill="#2f2921" />
      <circle cx="117.5" cy="102" r="4.3" fill="#2f2921" />
      <circle cx="83.8" cy="100" r="1.5" fill="#ffffff" />
      <circle cx="115.8" cy="100" r="1.5" fill="#ffffff" />
      <path d="M92 114 Q100 122 108 114" fill="none" stroke="#3c3328" stroke-width="3.2" stroke-linecap="round" />
    </g>

    <!-- 开心 -->
    <g v-else-if="isHappy">
      <path d="M74 102 Q84 90 94 102" fill="none" stroke="#3c3328" stroke-width="4" stroke-linecap="round" />
      <path d="M106 102 Q116 90 126 102" fill="none" stroke="#3c3328" stroke-width="4" stroke-linecap="round" />
      <path d="M88 113 Q100 129 112 113 Z" fill="#e87878" stroke="#3c3328" stroke-width="2.6" stroke-linejoin="round" />
      <g fill="#ffe38a">
        <path d="M34 58 l3.5 8 8 3.5 -8 3.5 -3.5 8 -3.5 -8 -8 -3.5 8 -3.5 z" />
        <path d="M168 78 l2.8 6.2 6.2 2.8 -6.2 2.8 -2.8 6.2 -2.8 -6.2 -6.2 -2.8 6.2 -2.8 z" />
        <path d="M152 36 l2 4.5 4.5 2 -4.5 2 -2 4.5 -2 -4.5 -4.5 -2 4.5 -2 z" />
      </g>
    </g>

    <!-- 拖动中 -->
    <g v-else-if="isDrag">
      <circle cx="84" cy="100" r="10.5" fill="#ffffff" stroke="#3c3328" stroke-width="1.8" />
      <circle cx="116" cy="100" r="10.5" fill="#ffffff" stroke="#3c3328" stroke-width="1.8" />
      <circle cx="84" cy="101" r="5" fill="#2f2921" />
      <circle cx="116" cy="101" r="5" fill="#2f2921" />
      <circle cx="82.2" cy="99" r="1.8" fill="#ffffff" />
      <circle cx="114.2" cy="99" r="1.8" fill="#ffffff" />
      <ellipse cx="100" cy="117" rx="4" ry="5" fill="#3c3328" />
      <path d="M132 70 q7 8 0 14" fill="none" stroke="#6aaee0" stroke-width="3" stroke-linecap="round" />
      <path d="M62 60 l-8 -5 M66 50 l-5 -9" stroke="#8a6841" stroke-width="3" stroke-linecap="round" opacity="0.75" />
    </g>

    <!-- 打盹 -->
    <g v-else>
      <path d="M74 102 Q84 109 94 102" fill="none" stroke="#3c3328" stroke-width="4" stroke-linecap="round" />
      <path d="M106 102 Q116 109 126 102" fill="none" stroke="#3c3328" stroke-width="4" stroke-linecap="round" />
      <path d="M94 117 Q100 112 106 117" fill="none" stroke="#3c3328" stroke-width="3" stroke-linecap="round" />
      <g fill="#4b6b8f" font-family="ui-rounded, system-ui, sans-serif" font-weight="700">
        <text x="132" y="66" font-size="17">Z</text>
        <text x="148" y="48" font-size="20">z</text>
        <text x="166" y="34" font-size="14">z</text>
      </g>
    </g>
  </svg>
</template>
