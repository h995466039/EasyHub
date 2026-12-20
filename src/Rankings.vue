<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { Award, Building2, LoaderCircle, RefreshCw, Star, UserRound } from 'lucide-vue-next'
import { getRankings } from './api/client'
import type { ApiRankingEntry, ApiRankingResponse } from './api/types'
import { apiActiveView, apiDomainList, apiRankingsView, openHash, rankingsDomainId, rankingsEntity, rankingsMetric, savePrefs } from './store'

type Entity = 'tool' | 'person' | 'department'

const entity = ref<Entity>(rankingsEntity.value || 'tool')
const metric = ref(rankingsMetric.value || 'contribution')
const periodMode = ref<'current' | 'period'>('current')
const items = ref<ApiRankingEntry[]>([])
const payload = ref<ApiRankingResponse | null>(null)
const nextCursor = ref<string | null>(null)
const totalCount = ref<number | null>(null)
const loading = ref(false)
const loadingMore = ref(false)
const error = ref('')
let loadSequence = 0

const metricOptions: Record<Entity, { value: string; label: string }[]> = {
  tool: [
    { value: 'contribution', label: '综合积分' },
    { value: 'downloads', label: '下载次数' },
    { value: 'rating_avg', label: '评分' },
    { value: 'favorites', label: '收藏数' },
    { value: 'active_users', label: '有效使用人数' },
    { value: 'updated_at', label: '最近更新' },
  ],
  person: [{ value: 'contribution', label: '贡献积分' }],
  department: [
    { value: 'contribution', label: '积分贡献' },
    { value: 'coverage', label: '有效使用覆盖率' },
    { value: 'active_users', label: '有效使用人数' },
    { value: 'per_capita', label: '人均积分' },
  ],
}

const entities: { id: Entity; label: string }[] = [
  { id: 'tool', label: '工具榜' },
  { id: 'person', label: '贡献者榜' },
  { id: 'department', label: '部门榜' },
]

const currentMetricLabel = computed(() =>
  metricOptions[entity.value].find(option => option.value === metric.value)?.label || metric.value,
)
const definitionText = computed(() => {
  const definition = payload.value?.definition
  if (!definition) return ''
  if (typeof definition === 'string') return definition
  return definition.definition || definition.text || definition.label || ''
})

const supportsPeriod = computed(() =>
  metric.value === 'contribution',
)
const alwaysPeriod = computed(() =>
  ['downloads', 'active_users', 'coverage', 'per_capita'].includes(metric.value),
)
const effectiveDirection = computed<'provider' | 'consumer'>(() =>
  ['coverage', 'active_users'].includes(metric.value) ? 'consumer' : 'provider',
)
const assignmentId = computed(() => {
  const active = apiActiveView.value
  if (active?.actions?.includes('rankings.read')) return active.assignment_id
  return apiRankingsView.value?.assignment_id || ''
})

function formatWithZone(value: string, timeZone: string | undefined, options: Intl.DateTimeFormatOptions) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  try {
    return new Intl.DateTimeFormat('zh-CN', { ...options, timeZone }).format(date)
  } catch {
    return new Intl.DateTimeFormat('zh-CN', options).format(date)
  }
}

function formatDate(value?: string, timeZone?: string) {
  if (!value) return ''
  return formatWithZone(value, timeZone, {
    year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit',
  })
}

function formatDay(value?: string | null, timeZone?: string) {
  if (!value) return ''
  return formatWithZone(value, timeZone, { year: 'numeric', month: 'numeric', day: 'numeric' })
}

function formatPeriodEnd(value?: string | null, timeZone?: string) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return formatDay(new Date(date.getTime() - 1000).toISOString(), timeZone)
}

function formatValue(item: ApiRankingEntry) {
  if (item.data_status && item.data_status !== 'ok' && (item.value === null || item.value === undefined)) {
    return '样本不足，已隐藏'
  }
  const raw = item.value
  if (raw === null || raw === undefined) return '—'
  const numeric = Number(raw)
  if (entity.value === 'tool') {
    if (metric.value === 'updated_at') {
      const date = new Date(numeric * 1000)
      return Number.isNaN(date.getTime()) ? '—' : formatDay(date.toISOString(), payload.value?.time_zone)
    }
    if (metric.value === 'rating_avg') return `${numeric.toFixed(1)} 星`
    if (metric.value === 'contributions' || metric.value === 'contribution') return `${numeric} 积分`
    if (metric.value === 'downloads') return `${numeric} 次下载`
    if (metric.value === 'favorites') return `${numeric} 收藏`
    if (metric.value === 'active_users') return `${numeric} 人`
    return String(raw)
  }
  if (entity.value === 'person') return `${numeric} 积分`
  if (metric.value === 'coverage') return `${(numeric * 100).toFixed(1)}%`
  if (metric.value === 'per_capita') return `${numeric} 分/人`
  if (metric.value === 'active_users') return `${numeric} 人`
  return `${numeric} 积分`
}

function itemTitle(item: ApiRankingEntry) {
  if (entity.value === 'tool') return item.tool?.name || '未命名工具'
  if (entity.value === 'person') return item.person?.display_name || item.person?.name || '员工'
  return item.department?.name || '部门'
}

function itemSubtitle(item: ApiRankingEntry) {
  if (entity.value === 'tool') {
    const parts = [item.tool?.owner_department?.name, item.tool?.domain?.display_name].filter(Boolean)
    return parts.join(' · ') || item.tool?.kind || ''
  }
  if (entity.value === 'person') return `${item.tool_count || 0} 个工具`
  if (item.data_status && item.data_status !== 'ok') return '低样本，数值、名次与样本已隐藏'
  const parts: string[] = []
  if (item.sample_size != null) parts.push(`样本 ${item.sample_size}`)
  if (item.denominator != null) parts.push(`人数 ${item.denominator}`)
  return parts.join(' · ')
}

async function load(reset = true) {
  const sequence = ++loadSequence
  if (reset) {
    loading.value = true
    nextCursor.value = null
    totalCount.value = null
  } else {
    loadingMore.value = true
  }
  error.value = ''
  try {
    const response = await getRankings({
      entity: entity.value,
      metric: metric.value,
      period_mode: alwaysPeriod.value ? 'period' : supportsPeriod.value ? periodMode.value : 'current',
      ...(entity.value === 'department' ? { direction: effectiveDirection.value } : {}),
      ...(rankingsDomainId.value ? { domain_id: rankingsDomainId.value } : {}),
      cursor: reset ? undefined : nextCursor.value || undefined,
      limit: 50,
    }, assignmentId.value || undefined)
    if (sequence !== loadSequence) return
    if (reset) {
      payload.value = response
      items.value = response.items || []
    } else {
      items.value = [...items.value, ...(response.items || [])]
      if (payload.value && response.total !== undefined) payload.value = { ...payload.value, total: response.total }
    }
    nextCursor.value = response.next_cursor || null
    totalCount.value = typeof response.total === 'number' ? response.total : null
  } catch (err) {
    if (sequence !== loadSequence) return
    error.value = err instanceof Error ? err.message : '排行榜加载失败'
  } finally {
    if (sequence === loadSequence) {
      loading.value = false
      loadingMore.value = false
    }
  }
}

async function loadMore() {
  if (!nextCursor.value || loadingMore.value) return
  await load(false)
}

function selectEntity(next: Entity) {
  if (entity.value === next) return
  entity.value = next
  metric.value = metricOptions[next][0].value
  periodMode.value = 'current'
}

async function openRow(item: ApiRankingEntry) {
  if (entity.value === 'tool' && item.tool?.id) {
    location.hash = `#tool/${encodeURIComponent(item.tool.id)}`
    await openHash()
  }
}

onMounted(() => { void load(true) })
watch([entity, metric, periodMode, assignmentId, rankingsDomainId], () => {
  rankingsEntity.value = entity.value
  rankingsMetric.value = metric.value
  savePrefs()
  void load(true)
})
watch([rankingsEntity, rankingsMetric], ([nextEntity, nextMetric]) => {
  if (nextEntity && nextEntity !== entity.value) {
    entity.value = nextEntity
    return
  }
  if (nextMetric && metricOptions[nextEntity || entity.value].some(option => option.value === nextMetric)) {
    metric.value = nextMetric
  }
})
</script>

<template>
  <main class="frame workspace rankings">
    <div class="row page-title">
      <h1>排行榜</h1>
      <span v-if="payload?.from && payload?.to" class="minor">统计期：{{ formatDay(payload.from, payload.time_zone) }} 至 {{ formatPeriodEnd(payload.to, payload.time_zone) }}</span>
      <span v-if="payload?.as_of" class="minor">数据截至 {{ formatDate(payload.as_of, payload.time_zone) }}</span>
      <button class="row refresh" type="button" :disabled="loading" @click="load(true)">
        <RefreshCw :size="16" :class="{ spin: loading }"/>刷新
      </button>
    </div>

    <div class="row toolbar">
      <div class="tabs row">
        <button
          v-for="tab in entities"
          :key="tab.id"
          type="button"
          :class="{ current: entity === tab.id }"
          @click="selectEntity(tab.id)"
        >{{ tab.label }}</button>
      </div>
      <select v-model="metric" aria-label="排行指标">
        <option v-for="option in metricOptions[entity]" :key="option.value" :value="option.value">
          {{ option.label }}
        </option>
      </select>
      <select v-if="supportsPeriod" v-model="periodMode" aria-label="统计周期">
        <option value="current">当前累计</option>
        <option value="period">近 30 天本期净增</option>
      </select>
      <select v-model="rankingsDomainId" aria-label="业务领域筛选">
        <option value="">全部领域</option>
        <option v-for="domain in apiDomainList" :key="domain.id" :value="domain.id">{{ domain.display_name }}</option>
      </select>
    </div>

    <p v-if="definitionText" class="definition minor">
      {{ currentMetricLabel }}：{{ definitionText }}
      <template v-if="payload?.rule_version"> · 规则 {{ payload.rule_version }}</template>
      <template v-if="payload?.direction"> · {{ payload.direction === 'provider' ? '提供方' : '消费方' }}口径</template>
    </p>

    <div v-if="error" class="error-banner" role="alert">
      {{ error }} <button type="button" @click="load(true)">重试</button>
    </div>

    <div v-if="loading && !items.length && !error" class="empty"><LoaderCircle class="spin" :size="20"/>正在加载排行榜…</div>

    <template v-else>
      <button
        v-for="item in items"
        :key="`${entity}-${item.rank ?? 'x'}-${itemTitle(item)}-${item.tool?.id || item.person?.id || item.department?.id || ''}`"
        type="button"
        class="row record"
        :class="{ clickable: entity === 'tool' }"
        @click="openRow(item)"
      >
        <span class="rank" :class="{ top: (item.rank || 99) <= 3 }">{{ item.rank ?? '—' }}</span>
        <span class="entity-icon">
          <Award v-if="entity === 'tool'" :size="18"/>
          <UserRound v-else-if="entity === 'person'" :size="18"/>
          <Building2 v-else :size="18"/>
        </span>
        <span class="grow">
          <strong>{{ itemTitle(item) }}</strong>
          <small>{{ itemSubtitle(item) }}</small>
        </span>
        <span v-if="entity === 'tool' && item.review_count" class="extra hide-small">
          <Star :size="14"/>{{ item.review_count }} 条评价
        </span>
        <b>{{ formatValue(item) }}</b>
      </button>
      <div v-if="!items.length && !error" class="empty">
        <Award :size="22"/>
        <p>暂无符合条件的排行数据</p>
      </div>
      <div v-if="nextCursor" class="load-more-wrap">
        <button type="button" class="secondary" :disabled="loadingMore" @click="loadMore">
          <LoaderCircle v-if="loadingMore" class="spin" :size="15"/>{{ loadingMore ? '正在加载…' : '加载更多' }}
        </button>
      </div>
    </template>
  </main>
</template>

<style scoped>
.rankings{max-width:1080px;margin-top:40px;padding-bottom:48px}
.page-title{gap:16px;margin-bottom:20px}.page-title h1{font-size:26px}.page-title .minor{color:var(--muted)}
.refresh{margin-left:auto;color:var(--muted);gap:6px}.refresh:hover{color:var(--orange)}
.toolbar{gap:10px;flex-wrap:wrap;margin-bottom:12px}.tabs{gap:6px}.tabs button{padding:7px 14px;border-radius:999px;border:1px solid var(--line);background:#fff;color:#5a6474;cursor:pointer}
.tabs button.current{background:#fff4ec;border-color:#f3c7ac;color:var(--orange);font-weight:600}
.toolbar select{height:34px;border:1px solid var(--line);border-radius:9px;padding:0 10px;background:#fff;color:#3f4a5a;font-size:13px}
.definition{margin:0 0 14px;color:var(--muted);line-height:1.7}.count-line{margin:0 0 10px}.load-more-wrap{display:flex;justify-content:center;padding:16px 0}
.record{padding:17px 14px;width:100%;gap:16px;border-bottom:1px solid var(--line);text-align:left;color:#646b79;align-items:center;background:transparent}
.record.clickable{cursor:pointer}.record.clickable:hover{background:#fafafa}
.rank{width:30px;height:30px;border-radius:50%;display:grid;place-items:center;background:#f3f5f8;color:#667080;font-weight:700;font-size:13px;flex:none}
.rank.top{background:#fff1e5;color:#d96325}
.entity-icon{width:36px;height:36px;border-radius:10px;background:#f7f8fa;display:grid;place-items:center;color:var(--orange);flex:none}
.record .grow{display:grid;gap:4px;flex:1;min-width:0}.record strong{font-size:15px;color:var(--ink);overflow-wrap:anywhere}.record small{font-size:12px;color:var(--muted)}
.extra{display:flex;align-items:center;gap:4px;font-size:12px;color:var(--muted)}
.record b{min-width:110px;text-align:right;color:var(--ink);font-weight:650}
.empty{padding:38px 12px;display:grid;justify-items:center;gap:8px;color:var(--muted)}
.error-banner{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 14px;border-radius:10px;background:#fff1ef;color:#9c3424;margin-bottom:14px}
.spin{animation:spin 1s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
@media(max-width:680px){.rankings{margin-top:19px}.page-title h1{font-size:22px}.page-title .minor,.hide-small{display:none}.record{gap:10px;padding:13px 0}.record b{min-width:auto;font-size:13px}}
</style>
