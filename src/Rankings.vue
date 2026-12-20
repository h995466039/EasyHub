<script setup lang="ts">
import { computed, onMounted, ref, watch, type Component } from 'vue'
import { Award, Building2, LoaderCircle, RefreshCw, Star, UserRound, Wrench } from 'lucide-vue-next'
import { getRankings, reportPeriodQuery, type RankingQuery } from './api/client'
import type { ApiRankingEntry, ApiRankingResponse, ApiTrendMeta } from './api/types'
import { apiActiveView, apiDomainList, apiMe, apiRankingsView, openHash, rankingsDomainId, rankingsEntity, rankingsMetric, savePrefs } from './store'

type Entity = 'tool' | 'person' | 'department'
type PeriodMode = 'current' | 'period' | 'natural_week' | 'natural_month' | 'natural_quarter' | 'natural_year' | 'custom'
type RankingResponseWithTrend = ApiRankingResponse & {
  trend_metric?: string
  trend_meta?: ApiTrendMeta | null
}

const entity = ref<Entity>(rankingsEntity.value || 'tool')
const metric = ref(rankingsMetric.value || 'contribution')
const periodMode = ref<PeriodMode>('current')
const periodFrom = ref('')
const periodTo = ref('')
const items = ref<ApiRankingEntry[]>([])
const payload = ref<RankingResponseWithTrend | null>(null)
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

const entities: { id: Entity; label: string; description: string; icon: Component }[] = [
  { id: 'tool', label: '工具榜', description: '按积分、评分、下载等排工具', icon: Wrench },
  { id: 'person', label: '贡献者榜', description: '按贡献积分排同事', icon: UserRound },
  { id: 'department', label: '部门榜', description: '看部门贡献、覆盖率与对标', icon: Building2 },
]

const metricMeta = computed<ApiTrendMeta | null>(() => {
  const meta = payload.value?.trend_meta
  if (!meta) return null
  if (meta.key && meta.key !== metric.value) return null
  return meta
})
const currentMetricLabel = computed(() =>
  metricMeta.value?.label
  || metricOptions[entity.value].find(option => option.value === metric.value)?.label
  || metric.value,
)
const currentMetricUnit = computed(() => {
  const unit = metricMeta.value?.unit || ''
  return unit === 'ratio' ? '%' : unit
})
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
const usesPeriod = computed(() => supportsPeriod.value || alwaysPeriod.value)
const selectedPeriodMode = computed<PeriodMode>({
  get: () => {
    if (!usesPeriod.value) return 'current'
    if (alwaysPeriod.value && periodMode.value === 'current') return 'period'
    return periodMode.value
  },
  set: (next) => {
    periodMode.value = next
  },
})
const customIncomplete = computed(() =>
  usesPeriod.value
  && selectedPeriodMode.value === 'custom'
  && (!periodFrom.value || !periodTo.value || periodTo.value < periodFrom.value),
)
const PERIOD_MODE_LABELS: Record<string, string> = {
  current: '当前累计',
  period: '近 30 天本期',
  natural_week: '本周',
  natural_month: '本月',
  natural_quarter: '本季度',
  natural_year: '本年',
  custom: '自定义期间',
}
const POPULATION_LABELS: Record<string, string> = {
  managed_history: '管理历史口径',
  visible_listed: '当前可见上架范围',
  own_tools: '本人作品',
  self_ledger: '本人流水',
}
const effectiveDirection = computed<'provider' | 'consumer'>(() =>
  ['coverage', 'active_users'].includes(metric.value) ? 'consumer' : 'provider',
)
const assignmentId = computed(() => {
  const active = apiActiveView.value
  if (active?.actions?.includes('rankings.read')) return active.assignment_id
  return apiRankingsView.value?.assignment_id || ''
})
const populationText = computed(() => {
  const value = payload.value?.population
  if (!value) return ''
  if (typeof value === 'string') return POPULATION_LABELS[value] || value
  return value.label || (value.key ? POPULATION_LABELS[value.key] || value.key : '')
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
  const unit = currentMetricUnit.value
  if (entity.value === 'tool') {
    if (metric.value === 'updated_at') {
      const date = new Date(numeric * 1000)
      return Number.isNaN(date.getTime()) ? '—' : formatDay(date.toISOString(), payload.value?.time_zone)
    }
    if (metric.value === 'rating_avg') return `${numeric.toFixed(1)} ${unit || '星'}`
    if (metric.value === 'contributions' || metric.value === 'contribution') return `${numeric} ${unit || '积分'}`
    if (metric.value === 'downloads') return `${numeric} ${unit || '次下载'}`
    if (metric.value === 'favorites') return `${numeric} ${unit || '收藏'}`
    if (metric.value === 'active_users') return `${numeric} ${unit || '人'}`
    return unit ? `${numeric} ${unit}` : String(raw)
  }
  if (entity.value === 'person') return `${numeric} ${unit || '积分'}`
  if (metric.value === 'coverage') return `${(numeric * 100).toFixed(1)}%`
  if (metric.value === 'per_capita') return `${numeric} ${unit || '分/人'}`
  if (metric.value === 'active_users') return `${numeric} ${unit || '人'}`
  return `${numeric} ${unit || '积分'}`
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
  if (reset && usesPeriod.value && customIncomplete.value) {
    loadSequence += 1
    payload.value = null
    items.value = []
    nextCursor.value = null
    totalCount.value = null
    loading.value = false
    loadingMore.value = false
    error.value = ''
    return
  }
  const sequence = ++loadSequence
  if (reset) {
    loading.value = true
    payload.value = null
    items.value = []
    nextCursor.value = null
    totalCount.value = null
    error.value = ''
  } else {
    loadingMore.value = true
    error.value = ''
  }
  const periodPreset = usesPeriod.value && selectedPeriodMode.value !== 'current'
    ? selectedPeriodMode.value
    : null
  const period = periodPreset
    ? reportPeriodQuery(
      periodPreset,
      periodFrom.value,
      periodTo.value,
      apiMe.value?.organization?.time_zone,
    )
    : { periodMode: 'current' as const, from: undefined, to: undefined }
  try {
    const query: RankingQuery & { trend_metric?: string } = {
      entity: entity.value,
      metric: metric.value,
      trend_metric: metric.value,
      period_mode: period.periodMode,
      ...(period.from ? { from: period.from } : {}),
      ...(period.to ? { to: period.to } : {}),
      ...(entity.value === 'department' ? { direction: effectiveDirection.value } : {}),
      ...(rankingsDomainId.value ? { domain_id: rankingsDomainId.value } : {}),
      cursor: reset ? undefined : nextCursor.value || undefined,
      limit: 50,
    }
    const response = await getRankings(query, assignmentId.value || undefined) as RankingResponseWithTrend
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
watch([entity, metric, selectedPeriodMode, periodFrom, periodTo, assignmentId, rankingsDomainId], () => {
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
    <aside class="ranking-nav" aria-label="切换榜单类型">
      <p class="ranking-nav-title">榜单类型</p>
      <button
        v-for="tab in entities"
        :key="tab.id"
        type="button"
        :class="{ active: entity === tab.id }"
        :aria-current="entity === tab.id ? 'page' : undefined"
        @click="selectEntity(tab.id)"
      >
        <component :is="tab.icon" :size="18"/>
        <span>
          <strong>{{ tab.label }}</strong>
          <small>{{ tab.description }}</small>
        </span>
      </button>
    </aside>
    <div class="ranking-main">
    <div class="row page-title">
      <h1>排行榜</h1>
      <div class="row period-summary">
        <span v-if="payload?.from && payload?.to" class="minor">统计期：{{ formatDay(payload.from, payload.time_zone) }} 至 {{ formatPeriodEnd(payload.to, payload.time_zone) }}</span>
        <span v-else-if="payload?.period_mode === 'current'" class="minor">当前累计快照</span>
        <span v-if="payload?.as_of" class="minor">数据截至 {{ formatDate(payload.as_of, payload.time_zone) }}</span>
      </div>
      <button class="row refresh" type="button" :disabled="loading" @click="load(true)">
        <RefreshCw :size="16" :class="{ spin: loading }"/>刷新
      </button>
    </div>

    <div class="ranking-filters">
      <label>指标
        <select v-model="metric" aria-label="排行指标">
          <option v-for="option in metricOptions[entity]" :key="option.value" :value="option.value">
            {{ option.label }}
          </option>
        </select>
      </label>
      <label v-if="usesPeriod">统计周期
        <select v-model="selectedPeriodMode" aria-label="统计周期">
          <option v-if="!alwaysPeriod" value="current">当前累计</option>
          <option value="period">近 30 天本期</option>
          <option value="natural_week">本周（自然周）</option>
          <option value="natural_month">本月（自然月）</option>
          <option value="natural_quarter">本季度</option>
          <option value="natural_year">本年</option>
          <option value="custom">自定义期间</option>
        </select>
      </label>
      <template v-if="usesPeriod && selectedPeriodMode === 'custom'">
        <label>开始日期
          <input v-model="periodFrom" type="date" :max="periodTo || undefined" aria-label="排行开始日期"/>
        </label>
        <label>结束日期（含）
          <input v-model="periodTo" type="date" :min="periodFrom || undefined" aria-label="排行结束日期"/>
        </label>
      </template>
      <label>业务领域
        <select v-model="rankingsDomainId" aria-label="业务领域筛选">
          <option value="">全部领域</option>
          <option v-for="domain in apiDomainList" :key="domain.id" :value="domain.id">{{ domain.display_name }}</option>
        </select>
      </label>
    </div>

    <div class="row ranking-meta">
      <span v-if="payload?.scope?.label" class="meta-chip">范围：{{ payload.scope.label }}</span>
      <span v-if="payload?.period_mode" class="meta-chip">周期：{{ PERIOD_MODE_LABELS[payload.period_mode] || payload.period_mode }}</span>
      <span v-if="populationText" class="meta-chip">口径：{{ populationText }}</span>
      <span v-if="payload?.direction" class="meta-chip">{{ payload.direction === 'provider' ? '提供方口径' : '消费方口径' }}</span>
      <span v-if="metricMeta" class="meta-chip">
        指标口径：{{ metricMeta.label }}<template v-if="currentMetricUnit">（{{ currentMetricUnit }}）</template>
      </span>
      <span v-if="payload?.breakdown_status && payload.breakdown_status !== 'complete'" class="meta-chip warn">
        低样本：{{ payload.breakdown_status === 'suppressed' ? '整榜数值与名次已隐藏' : '部分项已隐藏' }}
      </span>
      <span v-if="payload?.rule_version" class="meta-chip">规则 {{ payload.rule_version }}</span>
    </div>

    <p v-if="definitionText" class="definition minor">
      {{ currentMetricLabel }}<template v-if="currentMetricUnit">（{{ currentMetricUnit }}）</template>：{{ definitionText }}
      <template v-if="payload?.scope?.label"> · 范围 {{ payload.scope.label }}</template>
      <template v-if="populationText"> · {{ populationText }}</template>
    </p>

    <div v-if="error" class="error-banner" role="alert">
      {{ error }} <button type="button" @click="load(true)">重试</button>
    </div>

    <div v-if="usesPeriod && customIncomplete" class="empty">请选择完整且有效的自定义期间（结束日期不得早于开始日期）</div>
    <div v-else-if="loading && !items.length && !error" class="empty"><LoaderCircle class="spin" :size="20"/>正在加载排行榜…</div>

    <template v-else>
      <p v-if="totalCount !== null && items.length" class="count-line minor">当前页 {{ items.length }} 项 · 条件内共 {{ totalCount }} 项</p>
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
    </div>
  </main>
</template>

<style scoped>
.rankings{max-width:1180px;margin-top:36px;padding-bottom:48px;display:grid;grid-template-columns:216px minmax(0,1fr);gap:24px;align-items:start}
.ranking-main{min-width:0}
.ranking-nav{position:sticky;top:22px;display:grid;gap:5px;padding:12px;border:1px solid var(--line);border-radius:14px;background:#fff}
.ranking-nav-title{margin:2px 8px 8px;color:var(--muted);font-size:12px;font-weight:650}
.ranking-nav button{display:flex;align-items:flex-start;gap:9px;width:100%;padding:10px 9px;border:0;border-radius:9px;background:transparent;color:#586373;text-align:left;cursor:pointer}
.ranking-nav button:hover{background:#f6f8fa}
.ranking-nav button.active{background:#fff3ea;color:var(--orange)}
.ranking-nav button>span{display:grid;gap:2px;min-width:0;flex:1}
.ranking-nav strong{font-size:13px;color:inherit}.ranking-nav small{font-size:11px;color:var(--muted);line-height:1.45;overflow-wrap:anywhere}.ranking-nav button.active small{color:inherit;opacity:.78}
.page-title{gap:16px;margin-bottom:16px;flex-wrap:wrap}.page-title h1{font-size:26px}.page-title .minor{color:var(--muted)}
.period-summary{gap:8px 14px;flex-wrap:wrap}.period-summary .minor{white-space:nowrap}
.refresh{margin-left:auto;color:var(--muted);gap:6px}.refresh:hover{color:var(--orange)}
.ranking-filters{display:flex;flex-wrap:wrap;gap:10px 14px;padding:12px 14px;margin-bottom:12px;border:1px solid var(--line);border-radius:12px;background:#fff}
.ranking-filters label{display:flex;align-items:center;gap:6px;font-size:12px;color:var(--muted);white-space:nowrap}
.ranking-filters select,.ranking-filters input{height:34px;border:1px solid var(--line);border-radius:9px;padding:0 10px;background:#fff;color:#3f4a5a;font-size:13px}
.ranking-meta{display:flex;gap:7px;flex-wrap:wrap;margin:0 0 10px}.meta-chip{padding:4px 9px;border-radius:999px;background:#f3f5f8;color:#5a6474;font-size:12px}.meta-chip.warn{background:#fff4e5;color:#9a4b06}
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
@media(max-width:960px){.rankings{grid-template-columns:1fr;gap:14px}.ranking-nav{position:static;grid-template-columns:repeat(auto-fit,minmax(180px,1fr))}.ranking-nav-title{display:none}}
@media(max-width:680px){.rankings{margin-top:19px}.page-title h1{font-size:22px}.page-title .minor,.hide-small{display:none}.record{gap:10px;padding:13px 0}.record b{min-width:auto;font-size:13px}}
.night .ranking-nav,.night .ranking-filters{background:var(--panel);border-color:var(--line)}.night .ranking-nav button{color:var(--soft)}.night .ranking-nav button:hover{background:#252c39}.night .ranking-nav button.active{background:#ff8c3817;color:var(--orange)}.night .ranking-filters select,.night .ranking-filters input{background:#222936;color:var(--soft);border-color:var(--line)}
</style>
