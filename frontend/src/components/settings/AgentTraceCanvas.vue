<script setup lang="ts">
/**
 * Agent 轨迹画布：Vue Flow 驱动的可拖动节点图。
 *
 * 主链按真实时间排序，重叠事件作为并行组；规划节点会按 planner 输出展开成
 * 多个并行查询分支（知识库 / 联网），再汇入下一组（向量化 / 检索 / 模型），
 * 因此不是单纯的时间线列表。点击节点由父组件弹出输入 / 输出详情。
 */
import { computed } from 'vue'
import {
  Handle,
  Position,
  VueFlow,
  useVueFlow,
  type Edge,
} from '@vue-flow/core'
import '@vue-flow/core/dist/style.css'
import KiwiIcon from '@/components/ui/KiwiIcon.vue'
import type { AgentTrace, AgentTraceEvent } from '@/api/operations'

export interface TraceCanvasEvent extends AgentTraceEvent {
  start: number
  end: number
  synthetic?: boolean
}

const props = defineProps<{
  trace: AgentTrace
  events: TraceCanvasEvent[]
  selectedIndex: number
}>()

const emit = defineEmits<{ select: [index: number] }>()

const flowId = `agent-trace-${Math.random().toString(36).slice(2, 9)}`
const { fitView, zoomIn, zoomOut } = useVueFlow(flowId)

const TRACE_KIND: Record<string, { label: string; tone: string; icon: string }> = {
  request: { label: '请求', tone: 'info', icon: 'chat' },
  understand: { label: '理解', tone: 'info', icon: 'circle' },
  planner: { label: '规划', tone: 'info', icon: 'target' },
  query: { label: '查询', tone: 'info', icon: 'search' },
  embedding: { label: '向量', tone: 'info', icon: 'sparkle' },
  model: { label: '模型', tone: 'accent', icon: 'sparkle' },
  tool: { label: '工具', tone: 'success', icon: 'terminal' },
  approval: { label: '审批', tone: 'warning', icon: 'shield' },
  answer: { label: '回答', tone: 'accent', icon: 'check' },
  retry: { label: '重试', tone: 'warning', icon: 'refresh' },
  fallback: { label: '回退', tone: 'warning', icon: 'refresh' },
  error: { label: '错误', tone: 'danger', icon: 'alert' },
  fast_path: { label: '快路径', tone: 'warning', icon: 'trendingUp' },
}

function kindMeta(kind: string) {
  return TRACE_KIND[kind] || { label: kind || '事件', tone: 'muted', icon: 'circle' }
}

function toneToken(tone: string) {
  if (tone === 'success') return 'var(--theme-success)'
  if (tone === 'warning') return 'var(--theme-warning)'
  if (tone === 'danger') return 'var(--theme-danger)'
  if (tone === 'info') return 'var(--theme-info)'
  if (tone === 'accent') return 'var(--theme-accent)'
  return 'var(--theme-text-secondary, 100 116 139)'
}

function toneColor(tone: string, alpha = 1) {
  return `rgb(${toneToken(tone)} / ${alpha})`
}

function formatShortMs(ms: number) {
  if (!ms) return '0ms'
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${Math.round(ms)}ms`
}

function messageList(event: TraceCanvasEvent) {
  const input = event.input as any
  if (!input || !Array.isArray(input.messages)) return []
  return input.messages.filter(
    (item: any) => item && typeof item.content === 'string',
  )
}

function modelPreview(output: unknown) {
  if (typeof output !== 'string') return ''
  try {
    const data = JSON.parse(output)
    if (data && typeof data === 'object') {
      if (typeof data.answer === 'string' && data.answer.trim()) {
        return `回答：${data.answer}`
      }
      if (typeof data.thought === 'string' && data.thought.trim()) {
        return `思考：${data.thought}`
      }
      if (data.action && typeof data.action.summary === 'string') {
        return `动作：${data.action.summary}`
      }
    }
  } catch {
    // 普通文本。
  }
  return output
}

function nodePreview(event: TraceCanvasEvent) {
  if (event.kind === 'request') return event.detail || ''
  if (event.kind === 'understand') {
    const output = event.output as any
    const count = Array.isArray(output?.kb_ids) ? output.kb_ids.length : 0
    return count ? `范围：${count} 个知识库` : event.detail
  }
  if (event.kind === 'planner') {
    const output = event.output as any
    if (output && typeof output === 'object') {
      const reason = String(output.reason || '').trim()
      const queries = Array.isArray(output.queries) ? output.queries.length : 0
      const steps = Array.isArray(output.plan) ? output.plan.length : 0
      const parts = [reason]
      if (queries) parts.push(`${queries} 条查询`)
      if (steps) parts.push(`${steps} 步计划`)
      const text = parts.filter(Boolean).join(' · ')
      if (text) return text
    }
    return event.detail
  }
  if (event.kind === 'model') {
    const text = modelPreview(event.output)
    if (text) return text.replace(/\s+/g, ' ').slice(0, 140)
    const messages = messageList(event)
    return messages.length
      ? String(messages[messages.length - 1].content).replace(/\s+/g, ' ').slice(0, 140)
      : event.detail
  }
  if (event.kind === 'tool') {
    const input = event.input as any
    const args = input?.args ? JSON.stringify(input.args) : ''
    return `${args.slice(0, 80)}${args ? ' → ' : ''}${event.detail || ''}`
  }
  return String(event.detail || '').slice(0, 140)
}

function eventTokens(event: TraceCanvasEvent) {
  const usage = (event.meta as any)?.usage || {}
  return Number(usage.total_tokens || 0)
}

function isQuery(event: TraceCanvasEvent) {
  return event.kind === 'query'
}

const TRACE_EDGE_COLOR = 'rgb(var(--theme-text-secondary, 71 85 105))'
const PHASE_WIDTH = 272
const PHASE_GAP = 72
/** 阶段卡片左右连接点的垂直位置（与 Handle 的 top: 30px 对齐）。 */
const HANDLE_TOP = 30

/** 阶段之间只画一条直线箭头；自定义边保证线身与箭头使用同一颜色。 */
function makeEdge(
  id: string,
  source: string,
  target: string,
  _dashed = false,
): Edge {
  return { id, source, target, type: 'trace' }
}

interface TraceEdgeGeometry {
  sourceX: number
  sourceY: number
  lineX2: number
  lineY2: number
  arrowPoints: string
}

/**
 * 根据节点布局坐标推导连线锚点，而不使用 Vue Flow 预计算的 sourceX/targetX。
 *
 * 大屏（4K）通过 body 的 CSS zoom 放大界面后，getBoundingClientRect 返回的
 * 坐标会被 zoom 放大，Vue Flow 的 handleBounds 在除以自身 zoom 时少了这一层，
 * 导致连接点偏移、甚至 sourceX 跑到 targetX 右侧而箭头反向。节点位置
 * computedPosition 是流量坐标（不受 CSS zoom 影响），这里直接按固定阶段宽度
 * 与 Handle 位置计算，缩放后依然贴合节点。
 */
function traceEdgeGeometry(edge: any): TraceEdgeGeometry {
  const sourcePos = edge?.sourceNode?.computedPosition
  const targetPos = edge?.targetNode?.computedPosition
  const hasPositions =
    sourcePos &&
    targetPos &&
    Number.isFinite(Number(sourcePos.x)) &&
    Number.isFinite(Number(targetPos.x))

  const sourceX = hasPositions
    ? Number(sourcePos.x) + PHASE_WIDTH
    : Number(edge?.sourceX || 0)
  const sourceY = hasPositions
    ? Number(sourcePos.y) + HANDLE_TOP
    : Number(edge?.sourceY || 0)
  const targetX = hasPositions
    ? Number(targetPos.x)
    : Number(edge?.targetX || 0)
  const targetY = hasPositions
    ? Number(targetPos.y) + HANDLE_TOP
    : Number(edge?.targetY || 0)

  const dx = targetX - sourceX
  const dy = targetY - sourceY
  const length = Math.hypot(dx, dy) || 1
  const ux = dx / length
  const uy = dy / length
  const lineX2 = targetX - ux * 8
  const lineY2 = targetY - uy * 8
  const baseX = targetX - ux * 11
  const baseY = targetY - uy * 11
  // 箭头沿连线方向绘制：节点被拖动到反向时也不会指向错误一侧。
  const half = 5.5
  const normalX = -uy * half
  const normalY = ux * half
  return {
    sourceX,
    sourceY,
    lineX2,
    lineY2,
    arrowPoints: `${targetX},${targetY} ${baseX + normalX},${baseY + normalY} ${baseX - normalX},${baseY - normalY}`,
  }
}

interface TracePhaseChild {
  index: number
  kind: string
  label: string
  icon: string
  tone: string
  name: string
  preview: string
  ms: number
  tokens: number
  ok: boolean
  synthetic: boolean
}

interface TracePhaseData {
  phase: true
  index: number
  label: string
  meta: string
  icon: string
  tone: string
  children: TracePhaseChild[]
}

function phaseChild(
  event: TraceCanvasEvent,
  index: number,
): TracePhaseChild {
  const meta = kindMeta(event.kind)
  return {
    index,
    kind: event.kind,
    label: meta.label,
    icon: meta.icon,
    tone: meta.tone,
    name: event.name,
    preview: nodePreview(event),
    ms: event.ms,
    tokens: eventTokens(event),
    ok: event.ok,
    synthetic: Boolean(event.synthetic),
  }
}

const layout = computed(() => {
  const events = props.events
  if (!events.length) return { nodes: [], edges: [] }

  const requestIndex = 0
  const plannerIndex = events.findIndex((event) => event.kind === 'planner')
  const queryIndexes = events
    .map((event, index) => (isQuery(event) ? index : -1))
    .filter((index) => index >= 0)
  const phaseId = (index: number) => `trace-phase-${index}`

  // 主链按真实时间分组：重叠事件属于同一个并行阶段。
  const mainIndexes = events
    .map((event, index) => ({ event, index }))
    .filter(({ index }) => index !== requestIndex && !isQuery(events[index]))
    .map(({ index }) => index)

  const spans = mainIndexes
    .map((index) => ({
      index,
      start: Math.max(0, events[index].start),
      end: Math.max(0, events[index].end),
    }))
    .sort((a, b) => a.start - b.start || a.end - b.end)

  const groups: number[][] = []
  let groupEnd = -1
  for (const span of spans) {
    const current = groups[groups.length - 1]
    if (!current || span.start >= groupEnd) {
      groups.push([span.index])
      groupEnd = span.end
    } else {
      current.push(span.index)
      groupEnd = Math.max(groupEnd, span.end)
    }
  }

  const phases: TracePhaseData[] = [
    {
      phase: true,
      index: 0,
      label: '请求',
      meta: '用户消息',
      icon: 'chat',
      tone: 'info',
      children: [phaseChild(events[requestIndex], requestIndex)],
    },
  ]

  groups.forEach((members, groupIndex) => {
    const children = members.map((index) => phaseChild(events[index], index))
    let label = ''
    let icon = ''
    let tone = 'muted'
    let meta = ''
    const hasPlanner = members.includes(plannerIndex)
    if (hasPlanner && queryIndexes.length) {
      queryIndexes.forEach((index) => {
        children.push(phaseChild(events[index], index))
      })
      label = '规划'
      icon = 'target'
      tone = 'info'
      meta = `${queryIndexes.length} 条查询`
    } else if (members.length > 1) {
      const retrieval = members.every((index) =>
        ['tool', 'embedding', 'query'].includes(events[index].kind),
      )
      if (retrieval) {
        const preparing = members.some(
          (index) =>
            events[index].kind === 'embedding' ||
            /索引|向量化/.test(events[index].name),
        )
        const finding = members.some((index) =>
          /检索|wiki/i.test(events[index].name),
        )
        label = preparing && !finding
          ? '检索准备'
          : finding && !preparing
            ? '检索资料'
            : '检索'
        icon = preparing && !finding ? 'layers' : 'search'
      } else {
        label = '并行步骤'
        icon = 'layers'
      }
      tone = 'info'
      meta = `${members.length} 个并行步骤`
    } else {
      const metaOfKind = kindMeta(events[members[0]].kind)
      label = metaOfKind.label
      icon = metaOfKind.icon
      tone = metaOfKind.tone
    }
    phases.push({
      phase: true,
      index: groupIndex + 1,
      label,
      meta,
      icon,
      tone,
      children,
    })
  })

  const nodes = phases.map((phase, index) => ({
    id: phaseId(index),
    type: 'trace-phase',
    position: {
      x: index * (PHASE_WIDTH + PHASE_GAP),
      y: 0,
    },
    draggable: true,
    selectable: false,
    data: phase,
    style: { width: `${PHASE_WIDTH}px` },
    sourcePosition: Position.Right,
    targetPosition: Position.Left,
  }))

  const edges = phases.slice(1).map((_, index) =>
    makeEdge(`edge-phase-${index}`, phaseId(index), phaseId(index + 1)),
  )

  return { nodes, edges }
})

function onNodeClick({ node }: { node: any }) {
  // 阶段节点只是容器，具体事件由阶段内的子卡片触发选择。
  if (node?.data?.phase) return
  emit('select', Number(node?.data?.index ?? -1))
}

/** 新节点完成尺寸测量后再 fit，避免用零尺寸计算出错误视口。 */
function onNodesInitialized() {
  fitView({ padding: 0.08 })
}
</script>

<template>
  <div
    class="relative h-full w-full overflow-hidden rounded-xl border border-slate-200/70 bg-white/40"
    :style="{
      backgroundImage:
        'radial-gradient(rgb(var(--theme-border, 226 232 240) / 0.7) 1px, transparent 1px)',
      backgroundSize: '18px 18px',
    }"
  >
    <VueFlow
      :id="flowId"
      :nodes="layout.nodes"
      :edges="layout.edges"
      :min-zoom="0.2"
      :max-zoom="1"
      :nodes-draggable="true"
      :nodes-connectable="false"
      :elements-selectable="false"
      :zoom-on-scroll="true"
      :pan-on-drag="true"
      :fit-view-on-init="true"
      :fit-view-options="{ padding: 0.08 }"
      class="h-full w-full"
      :style="{ background: 'transparent' }"
      @node-click="onNodeClick"
      @nodes-initialized="onNodesInitialized"
    >
      <template #edge-trace="edgeProps">
        <g>
          <line
            :x1="traceEdgeGeometry(edgeProps).sourceX"
            :y1="traceEdgeGeometry(edgeProps).sourceY"
            :x2="traceEdgeGeometry(edgeProps).lineX2"
            :y2="traceEdgeGeometry(edgeProps).lineY2"
            :stroke="TRACE_EDGE_COLOR"
            stroke-width="2.5"
            stroke-linecap="round"
          />
          <polygon
            :points="traceEdgeGeometry(edgeProps).arrowPoints"
            :fill="TRACE_EDGE_COLOR"
          />
        </g>
      </template>

      <template #node-trace-phase="nodeProps">
        <div
          class="relative w-full cursor-grab rounded-2xl border border-slate-200/70 bg-white/55 p-2.5 shadow-sm backdrop-blur-sm"
          :style="{ borderColor: toneColor(nodeProps.data.tone, 0.26) }"
        >
          <Handle
            type="target"
            :position="Position.Left"
            style="top: 30px"
            class="!h-1.5 !w-1.5 !border-2 !border-white !bg-kiwi-400"
          />
          <div class="mb-2 flex items-center gap-2 px-0.5">
            <span
              class="grid h-6 w-6 shrink-0 place-items-center rounded-lg"
              :style="{
                backgroundColor: toneColor(nodeProps.data.tone, 0.13),
                color: toneColor(nodeProps.data.tone),
              }"
            >
              <KiwiIcon :name="nodeProps.data.icon" :size="12" />
            </span>
            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-1.5">
                <span class="text-[11.5px] font-semibold text-slate-700">
                  {{ nodeProps.data.label }}
                </span>
                <span class="rounded-full bg-slate-100/70 px-1.5 py-0.5 font-mono text-[8px] tabular-nums text-slate-400">
                  {{ String(nodeProps.data.index + 1).padStart(2, '0') }}
                </span>
              </div>
              <p v-if="nodeProps.data.meta" class="text-[9px] text-slate-400">
                {{ nodeProps.data.meta }}
              </p>
            </div>
            <span
              v-if="nodeProps.data.children.length > 1"
              class="shrink-0 text-[8.5px] tabular-nums text-slate-400"
            >
              {{ nodeProps.data.children.length }} 步
            </span>
          </div>

          <div class="space-y-1.5">
            <button
              v-for="child in nodeProps.data.children"
              :key="child.index"
              type="button"
              class="nodrag flex h-[78px] w-full flex-col rounded-xl border px-2.5 py-1.5 text-left transition-colors"
              :class="
                props.selectedIndex === child.index
                  ? 'border-kiwi-300 bg-kiwi-50/90 ring-2 ring-kiwi-100'
                  : 'border-slate-200/80 bg-white/90 hover:border-kiwi-200/80 hover:bg-white'
              "
              @click.stop="emit('select', child.index)"
            >
              <div class="flex items-center gap-1.5">
                <span
                  class="grid h-5 w-5 shrink-0 place-items-center rounded-md"
                  :style="{
                    backgroundColor: toneColor(child.tone, 0.13),
                    color: toneColor(child.tone),
                  }"
                >
                  <KiwiIcon :name="child.icon" :size="10" />
                </span>
                <span
                  v-if="nodeProps.data.children.length > 1"
                  class="shrink-0 text-[10px] font-medium text-slate-700"
                >
                  {{ child.label }}
                </span>
                <span class="min-w-0 flex-1 truncate text-[9px] text-slate-400">
                  {{ child.name }}
                </span>
                <span
                  class="shrink-0 font-mono text-[8.5px] text-slate-400"
                  :style="child.ok ? undefined : { color: toneColor('danger') }"
                >
                  {{ formatShortMs(Number(child.ms || 0)) }}
                </span>
              </div>
              <p class="mt-1 line-clamp-2 text-[9px] leading-relaxed text-slate-500">
                {{ child.preview || '—' }}
              </p>
              <div class="mt-auto flex items-center gap-1.5 text-[8px] text-slate-400">
                <span v-if="child.tokens">{{ child.tokens }} tokens</span>
                <span v-if="child.synthetic && child.kind === 'query'">查询分支</span>
                <span v-if="!child.ok" :style="{ color: toneColor('danger') }">异常</span>
              </div>
            </button>
          </div>

          <Handle
            type="source"
            :position="Position.Right"
            style="top: 30px"
            class="!h-1.5 !w-1.5 !border-2 !border-white !bg-kiwi-400"
          />
        </div>
      </template>
    </VueFlow>

    <div class="absolute left-2 top-2 flex items-center gap-1 rounded-lg border border-slate-200/70 bg-white/85 p-1 text-slate-500 shadow-sm backdrop-blur">
      <button
        type="button"
        class="grid h-6 w-6 place-items-center rounded-md transition-colors hover:bg-slate-100"
        title="缩小"
        aria-label="缩小"
        @click="zoomOut()"
      >
        <KiwiIcon name="minus" :size="12" />
      </button>
      <button
        type="button"
        class="grid h-6 w-6 place-items-center rounded-md transition-colors hover:bg-slate-100"
        title="放大"
        aria-label="放大"
        @click="zoomIn()"
      >
        <KiwiIcon name="plus" :size="12" />
      </button>
      <button
        type="button"
        class="grid h-6 w-6 place-items-center rounded-md transition-colors hover:bg-slate-100"
        title="适应画布"
        aria-label="适应画布"
        @click="fitView({ padding: 0.08 })"
      >
        <KiwiIcon name="maximize" :size="12" />
      </button>
    </div>
  </div>
</template>

<style scoped>
:deep(.vue-flow__node) {
  font-family: inherit;
}

:deep(.vue-flow__edge-path) {
  transition: stroke 0.2s ease;
}

:deep(.vue-flow__node.dragging) {
  cursor: grabbing;
}
</style>
