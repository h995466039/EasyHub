<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { BarChart3, LoaderCircle, Play, RefreshCw } from 'lucide-vue-next'
import { apiMe, statisticsPreset } from './store'
import { formatMetricValue } from './model'
import {
  addCalendarDays,
  calendarDateInZone,
  getStatistics,
  listDepartmentOptions,
  listDomains,
  listTools,
  listToolVersions,
  reportPeriodQuery,
} from './api/client'
import type { ApiStatisticsPreset, ApiStatisticsResponse, ApiStatisticsRow, ApiTrendMeta } from './api/types'

const METRICS = [
  { key: 'effective_runs', label: '有效使用次数' },
  { key: 'active_users', label: '有效使用人数' },
  { key: 'adopted_tools', label: '采用工具数' },
  { key: 'coverage', label: '应用覆盖率' },
  { key: 'cross_dept_rate', label: '跨部门复用率' },
  { key: 'contribution', label: '贡献积分' },
  { key: 'per_capita', label: '人均贡献' },
  { key: 'downloads', label: '成功下载次数' },
  { key: 'downloaders', label: '下载人数' },
  { key: 'link_opens', label: '外链访问次数' },
  { key: 'first_releases', label: '首次上架工具数' },
  { key: 'automation_runs', label: '自动化运行次数' },
  { key: 'review_count', label: '当前评分人数' },
  { key: 'rating_avg', label: '当前平均评分' },
  { key: 'app_requests', label: '应用请求数' },
  { key: 'success_rate', label: '应用成功率' },
  { key: 'p95_ms', label: '应用 P95 耗时' },
  { key: 'stats_delay_minutes', label: '统计延迟' },
  { key: 'queue_depth', label: '待处理队列' },
  { key: 'service_status', label: '服务状态' },
  { key: 'tracked_tools', label: '纳管工具' },
]
const PERIOD_PRESETS = [
  { value: '7', label: '近 7 天' },
  { value: '14', label: '近 14 天' },
  { value: '30', label: '近 30 天' },
  { value: 'natural_week', label: '本周' },
  { value: 'natural_month', label: '本月' },
  { value: 'natural_quarter', label: '本季度' },
  { value: 'natural_year', label: '本年' },
  { value: 'custom', label: '自定义期间' },
]
const APP_METRICS = new Set(['app_requests', 'success_rate', 'p95_ms'])
const FLOW_METRICS = new Set(['effective_runs', 'active_users'])
const POPULATION_LABELS: Record<string, string> = {
  managed_history: '管理历史口径',
  visible_listed: '当前可见已上架作品',
  own_tools: '本人作品',
  self_ledger: '本人流水',
}
const PERIOD_MODE_LABELS: Record<string, string> = {
  period: '滚动或指定期间',
  natural_week: '自然周',
  natural_month: '自然月',
  natural_quarter: '自然季度',
  natural_year: '自然年',
  custom: '自定义期间',
  current: '当前累计',
}
const STATUS_LABELS: Record<string, string> = {
  ok: '正常',
  suppressed: '低样本隐藏',
  partial: '部分隐藏',
  not_connected: '未接入',
  not_applicable: '不适用',
}

const requestedAssignmentId = ref<string | null>(null)
const assignment = computed(() => {
  const candidates = (apiMe.value?.contexts || []).filter(context =>
    context.capabilities.includes('statistics.read'),
  )
  if (requestedAssignmentId.value) {
    return candidates.find(context => context.assignment_id === requestedAssignmentId.value) || null
  }
  return candidates[0] || null
})
const requestedAssignmentRejected = computed(() =>
  Boolean(requestedAssignmentId.value && !assignment.value),
)
const inheritedPreset = ref(false)
const form = ref({
  metric: 'effective_runs',
  direction: 'provider',
  periodPreset: '7',
  from: '',
  to: '',
  group_by: '',
  department_id: '',
  tool_id: '',
  version_id: '',
  domain_id: '',
  flow_only: false,
})
type FilterOption = { id: string; label: string }
const departmentOptions = ref<FilterOption[]>([])
const domainOptions = ref<FilterOption[]>([])
const toolOptions = ref<FilterOption[]>([])
const versionOptions = ref<FilterOption[]>([])
const optionsLoading = ref(false)
const optionsError = ref('')
type StatisticsResponseWithTrend = ApiStatisticsResponse & {
  trend_metric?: string
  trend_meta?: ApiTrendMeta | null
}
const result = ref<StatisticsResponseWithTrend | null>(null)
const loading = ref(false)
const error = ref('')
let runSequence = 0
let versionSequence = 0

const trendMeta = computed(() => result.value?.trend_meta || null)
const trendMetaLabel = computed(() => trendMeta.value?.label || result.value?.label || '—')
const trendMetaUnit = computed(() => {
  const unit = trendMeta.value?.unit
  return unit === 'ratio' ? '%' : unit || ''
})
const trendMatchesMetric = computed(() =>
  !result.value?.trend_metric || result.value.trend_metric === result.value.metric,
)
const tableValueLabel = computed(() => {
  if (!trendMatchesMetric.value || !trendMeta.value) return '数值'
  return `${trendMeta.value.label}${trendMetaUnit.value ? `（${trendMetaUnit.value}）` : ''}`
})

const isAppMetric = computed(() => APP_METRICS.has(form.value.metric))
const isFlowGroup = computed(() => form.value.group_by === 'flow')
const customIncomplete = computed(() =>
  form.value.periodPreset === 'custom'
  && (!form.value.from || !form.value.to || form.value.to < form.value.from),
)
const availableGroupOptions = computed(() => {
  if (isAppMetric.value) {
    return [
      { value: '', label: '仅汇总' },
      { value: 'department', label: '按部门' },
      { value: 'day', label: '按日' },
    ]
  }
  return [
    { value: '', label: '仅汇总' },
    { value: 'department', label: '按部门' },
    { value: 'domain', label: '按领域' },
    { value: 'tool', label: '按工具' },
    { value: 'day', label: '按日' },
    { value: 'flow', label: '按流向（提供 → 使用）' },
  ]
})
const availableMetrics = computed(() => {
  if (isFlowGroup.value) return METRICS.filter(metric => FLOW_METRICS.has(metric.key))
  return METRICS
})
const showFlowColumns = computed(() => Boolean(
  result.value?.flow_note
  || result.value?.rows?.some(row => row.provider_department || row.consumer_department),
))

watch(() => form.value.metric, () => {
  if (isAppMetric.value) {
    form.value.direction = 'consumer'
    if (!['', 'department', 'day'].includes(form.value.group_by)) form.value.group_by = ''
    form.value.flow_only = false
  }
})
watch(() => form.value.group_by, (next) => {
  if (next === 'flow') {
    if (!FLOW_METRICS.has(form.value.metric)) form.value.metric = 'effective_runs'
    if (isAppMetric.value) form.value.group_by = ''
  } else {
    form.value.flow_only = false
  }
})
watch(() => form.value.periodPreset, (next) => {
  if (next !== 'custom') {
    form.value.from = ''
    form.value.to = ''
  }
})

function includeCurrentOption(options: FilterOption[], id: string, label = '当前筛选条件') {
  if (!id || options.some(option => option.id === id)) return
  options.push({ id, label })
}

function applyPreset(preset: ApiStatisticsPreset) {
  const timeZone = preset.time_zone || apiMe.value?.organization?.time_zone
  let periodPreset = preset.periodPreset || '7'
  let from = ''
  let to = ''
  if (preset.from && preset.to) {
    const start = new Date(preset.from)
    const end = new Date(preset.to)
    if (!Number.isNaN(start.getTime()) && !Number.isNaN(end.getTime())) {
      periodPreset = 'custom'
      from = calendarDateInZone(start, timeZone)
      to = addCalendarDays(calendarDateInZone(end, timeZone), -1)
    }
  } else {
    from = preset.from || ''
    to = preset.to || ''
  }
  form.value = {
    metric: preset.metric || form.value.metric,
    direction: preset.direction === 'consumer' ? 'consumer' : preset.direction === 'provider' ? 'provider' : form.value.direction,
    periodPreset,
    from,
    to,
    group_by: preset.groupBy || '',
    department_id: preset.departmentId || '',
    tool_id: preset.toolId || '',
    version_id: preset.versionId || '',
    domain_id: preset.domainId || '',
    flow_only: Boolean(preset.flowOnly),
  }
  includeCurrentOption(departmentOptions.value, form.value.department_id)
  includeCurrentOption(domainOptions.value, form.value.domain_id)
  includeCurrentOption(toolOptions.value, form.value.tool_id)
  includeCurrentOption(versionOptions.value, form.value.version_id)
  inheritedPreset.value = true
}

async function loadFilterOptions() {
  const current = assignment.value
  if (!current) return
  optionsLoading.value = true
  optionsError.value = ''
  const [departments, domains, tools] = await Promise.allSettled([
    listDepartmentOptions(),
    listDomains(),
    listTools({ limit: 100 }),
  ])
  const failures: string[] = []
  if (departments.status === 'fulfilled') {
    const rows = departments.value.items || []
    const byId = new Map(rows.map(item => [item.id, item]))
    const pathLabel = (item: typeof rows[number]) => {
      const path = (item.path_ids || []).map(id => byId.get(id)?.name).filter(Boolean)
      return path.length ? path.join(' / ') : item.name
    }
    const scoped = rows.filter(item => {
      if (current.scope_kind === 'ROOT') return true
      if (current.scope_kind !== 'DEPARTMENT') return false
      if (item.id === current.scope_id) return true
      return Boolean(current.include_descendants && (item.path_ids || []).includes(current.scope_id))
    })
    departmentOptions.value = (scoped.length ? scoped : rows).map(item => ({
      id: item.id,
      label: pathLabel(item),
    }))
  } else {
    failures.push('部门')
  }
  if (domains.status === 'fulfilled') {
    domainOptions.value = (domains.value.items || []).map(item => ({
      id: item.id,
      label: item.display_name,
    }))
  } else {
    failures.push('领域')
  }
  if (tools.status === 'fulfilled') {
    toolOptions.value = (tools.value.items || []).map(item => ({
      id: item.id,
      label: `${item.name}（${item.kind}）`,
    }))
  } else {
    failures.push('工具')
  }
  includeCurrentOption(departmentOptions.value, form.value.department_id)
  includeCurrentOption(domainOptions.value, form.value.domain_id)
  includeCurrentOption(toolOptions.value, form.value.tool_id)
  includeCurrentOption(versionOptions.value, form.value.version_id)
  if (failures.length) {
    optionsError.value = `${failures.join('、')}筛选项加载失败，仍可查看已继承条件。`
  }
  optionsLoading.value = false
}

async function loadVersionOptions(toolId: string, keepVersionId = '') {
  const sequence = ++versionSequence
  if (!toolId || isAppMetric.value) {
    versionOptions.value = []
    return
  }
  try {
    const page = await listToolVersions(toolId)
    if (sequence !== versionSequence) return
    versionOptions.value = (page.items || []).map(item => ({
      id: item.id,
      label: `v${item.semver || '—'}${item.name ? ` · ${item.name}` : ''}`,
    }))
  } catch {
    if (sequence !== versionSequence) return
    versionOptions.value = []
  }
  if (keepVersionId) {
    includeCurrentOption(versionOptions.value, keepVersionId)
    form.value.version_id = keepVersionId
  }
}

function onToolFilterChange() {
  form.value.version_id = ''
  void loadVersionOptions(form.value.tool_id)
}

async function run() {
  const current = assignment.value
  if (!current) return
  if (customIncomplete.value) {
    result.value = null
    error.value = '请选择完整且有效的自定义期间（结束日期不得早于开始日期）'
    return
  }
  const sequence = ++runSequence
  loading.value = true
  error.value = ''
  const period = reportPeriodQuery(
    form.value.periodPreset,
    form.value.from,
    form.value.to,
    apiMe.value?.organization?.time_zone,
  )
  const omitScopeFilters = isAppMetric.value
  try {
    const query: Parameters<typeof getStatistics>[1] & { trend_metric?: string } = {
      metric: form.value.metric,
      trend_metric: form.value.metric,
      direction: isAppMetric.value ? 'consumer' : form.value.direction,
      from: period.from,
      to: period.to,
      period_mode: period.periodMode,
      group_by: form.value.group_by || undefined,
      flow_only: isFlowGroup.value ? form.value.flow_only : undefined,
      department_id: form.value.department_id.trim() || undefined,
      tool_id: omitScopeFilters ? undefined : form.value.tool_id.trim() || undefined,
      version_id: omitScopeFilters ? undefined : form.value.version_id.trim() || undefined,
      domain_id: omitScopeFilters ? undefined : form.value.domain_id.trim() || undefined,
    }
    const response = await getStatistics(current.assignment_id, query)
    if (sequence !== runSequence) return
    result.value = response
  } catch (err) {
    if (sequence !== runSequence) return
    error.value = err instanceof Error ? err.message : '统计查询失败'
    result.value = null
  } finally {
    if (sequence === runSequence) loading.value = false
  }
}

function formatCell(value: unknown, metricKey?: string) {
  return formatMetricValue(value, metricKey)
}

function rowLabel(row: ApiStatisticsRow) {
  if (row.department) return row.department.name
  if (row.domain) return row.domain.display_name
  if (row.tool) return `${row.tool.name}（${row.tool.kind}）`
  if (row.date) return row.date
  if (row.provider_department || row.consumer_department) {
    return `${row.provider_department?.name || '—'} → ${row.consumer_department?.name || '—'}`
  }
  return '合计'
}

function populationLabel(value?: ApiStatisticsResponse['population']) {
  if (!value) return '—'
  if (typeof value === 'string') return POPULATION_LABELS[value] || value
  return value.label || (value.key ? POPULATION_LABELS[value.key] || value.key : '—')
}

function statusLabel(value?: string | null) {
  return value ? STATUS_LABELS[value] || value : '未知'
}

function periodModeLabel(value?: string) {
  return value ? PERIOD_MODE_LABELS[value] || value : '—'
}

function formatWithZone(value: string | undefined, timeZone: string | undefined, options: Intl.DateTimeFormatOptions) {
  if (!value) return '—'
  const timestamp = new Date(value)
  if (Number.isNaN(timestamp.getTime())) return value
  try {
    return new Intl.DateTimeFormat('zh-CN', { ...options, timeZone }).format(timestamp)
  } catch {
    return new Intl.DateTimeFormat('zh-CN', options).format(timestamp)
  }
}

function formatPeriodEnd(value?: string, timeZone?: string) {
  if (!value) return '—'
  const timestamp = new Date(value)
  if (Number.isNaN(timestamp.getTime())) return value
  return formatWithZone(new Date(timestamp.getTime() - 1000).toISOString(), timeZone, {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  })
}

function formatPeriodStart(value?: string, timeZone?: string) {
  return formatWithZone(value, timeZone, { year: 'numeric', month: '2-digit', day: '2-digit' })
}

async function initialize() {
  const preset = statisticsPreset.value
  statisticsPreset.value = null
  if (preset) {
    requestedAssignmentId.value = preset.assignmentId || null
    applyPreset(preset)
  }
  if (!assignment.value) return
  await loadFilterOptions()
  if (form.value.tool_id) {
    await loadVersionOptions(form.value.tool_id, form.value.version_id)
  }
  await run()
}

onMounted(() => { void initialize() })
</script>

<template>
  <section class="stats-panel">
    <div class="row heading">
      <div>
        <h2 id="dialog-name">统计口径与明细查询</h2>
        <p class="minor" v-if="assignment">{{ assignment.display_name }} · {{ assignment.scope_label }} · 仅限获准范围聚合</p>
      </div>
      <button type="button" class="secondary" :disabled="loading" @click="run">
        <RefreshCw :size="15" :class="{ spin: loading }"/>重新查询
      </button>
    </div>
    <div v-if="!assignment" class="error-banner" role="alert">
      {{ requestedAssignmentRejected ? '发起查询的任职已失效或没有 statistics.read 权限，请返回重新选择。' : '当前账号没有统计查询任职（statistics.read）。' }}
    </div>
    <template v-else>
      <p v-if="inheritedPreset" class="filter-note inherited-note">已继承驾驶舱的任职、范围、方向、期间及筛选条件；本次查询会重新校验权限。</p>
      <p v-if="optionsError" class="filter-note warn-note">{{ optionsError }}</p>
      <form class="filters" @submit.prevent="run">
        <label>指标<select v-model="form.metric"><option v-for="metric in availableMetrics" :key="metric.key" :value="metric.key">{{ metric.label }}（{{ metric.key }}）</option></select></label>
        <label>方向<select v-model="form.direction" :disabled="isAppMetric"><option value="provider">提供方</option><option value="consumer">消费方</option></select></label>
        <label>分组<select v-model="form.group_by"><option v-for="option in availableGroupOptions" :key="option.value" :value="option.value">{{ option.label }}</option></select></label>
        <label>统计周期<select v-model="form.periodPreset"><option v-for="preset in PERIOD_PRESETS" :key="preset.value" :value="preset.value">{{ preset.label }}</option></select></label>
        <label v-if="form.periodPreset === 'custom'">开始日期<input v-model="form.from" type="date" :max="form.to || undefined" aria-label="统计开始日期"/></label>
        <label v-if="form.periodPreset === 'custom'">结束日期（含）<input v-model="form.to" type="date" :min="form.from || undefined" aria-label="统计结束日期"/></label>
        <label>所属部门<select v-model="form.department_id" :disabled="optionsLoading && !departmentOptions.length"><option value="">全部部门</option><option v-for="option in departmentOptions" :key="option.id" :value="option.id">{{ option.label }}</option></select></label>
        <label>业务领域<select v-model="form.domain_id" :disabled="isAppMetric"><option value="">全部领域</option><option v-for="option in domainOptions" :key="option.id" :value="option.id">{{ option.label }}</option></select></label>
        <label>工具<select v-model="form.tool_id" :disabled="isAppMetric" @change="onToolFilterChange"><option value="">全部工具</option><option v-for="option in toolOptions" :key="option.id" :value="option.id">{{ option.label }}</option></select></label>
        <label>版本<select v-model="form.version_id" :disabled="isAppMetric || !form.tool_id"><option value="">全部版本</option><option v-for="option in versionOptions" :key="option.id" :value="option.id">{{ option.label }}</option></select></label>
        <label v-if="isFlowGroup" class="flow-only-check">
          <span>流向范围</span>
          <span class="check-line"><input v-model="form.flow_only" type="checkbox" :disabled="isAppMetric"/>仅跨部门流向</span>
        </label>
        <button type="submit" class="primary" :disabled="loading"><LoaderCircle v-if="loading" class="spin" :size="15"/><Play v-else :size="15"/>运行查询</button>
      </form>
      <p v-if="isAppMetric" class="filter-note">应用指标仅适用于消费方向，只支持不分组、按部门或按日，已禁用工具、版本和领域筛选。</p>
      <p v-else-if="isFlowGroup" class="filter-note">流向分组只支持有效使用次数或有效使用人数；仅跨部门口径不能与包含部门内使用的总次数直接比较。</p>

      <div v-if="error" class="error-banner" role="alert">{{ error }}</div>
      <div v-if="loading && !result" class="empty"><LoaderCircle class="spin" :size="18"/>正在查询…</div>
      <template v-else-if="result">
        <section class="definition-card">
          <div class="row definition-head">
            <strong><BarChart3 :size="16"/>{{ result.label }}</strong>
            <div class="row chips">
              <span class="status-chip" :class="result.data_status">{{ statusLabel(result.data_status) }}</span>
              <span v-if="result.breakdown_status" class="status-chip" :class="result.breakdown_status">构成：{{ statusLabel(result.breakdown_status) }}</span>
              <span v-if="result.flow_only" class="status-chip">仅跨部门</span>
            </div>
          </div>
          <p>{{ result.definition }}</p>
          <dl>
            <dt>来源</dt><dd>{{ result.source }}</dd>
            <dt>去重</dt><dd>{{ result.deduplication }}</dd>
            <dt v-if="trendMeta || result.trend_metric">趋势口径</dt>
            <dd v-if="trendMeta || result.trend_metric">
              {{ trendMetaLabel }}<template v-if="trendMetaUnit">（{{ trendMetaUnit }}）</template>
              <template v-if="result.trend_metric && result.trend_metric !== result.metric"> · 趋势指标独立于主指标</template>
              <template v-else> · 与表格同口径</template>
            </dd>
            <dt>范围</dt><dd>{{ result.scope?.label || '—' }} · {{ result.direction === 'consumer' ? '消费方' : '提供方' }}</dd>
            <dt>周期</dt><dd>{{ formatPeriodStart(result.from, result.time_zone) }} 至 {{ formatPeriodEnd(result.to, result.time_zone) }} · {{ periodModeLabel(result.period_mode) }}（{{ result.time_zone }}，截至 {{ result.as_of }}）</dd>
            <dt>口径</dt><dd>{{ populationLabel(result.population) }}</dd>
            <dt>构成状态</dt><dd>{{ statusLabel(result.breakdown_status || 'complete') }}</dd>
            <dt>规则版本</dt><dd>{{ result.rule_version }}</dd>
          </dl>
          <p v-if="result.reason" class="definition-notice">{{ result.reason }}</p>
          <p v-if="result.flow_note" class="flow-note"><strong>流向说明</strong>{{ result.flow_note }}</p>
        </section>
        <section class="summary-card">
          <div><small>{{ tableValueLabel }}</small><strong>{{ formatCell(result.value, result.metric) }}</strong></div>
          <div><small>分子</small><strong>{{ formatCell(result.numerator) }}</strong></div>
          <div><small>分母</small><strong>{{ formatCell(result.denominator) }}</strong></div>
          <div><small>样本量</small><strong>{{ formatCell(result.sample_size) }}</strong></div>
          <div><small>状态</small><strong>{{ statusLabel(result.data_status) }}</strong></div>
          <p v-if="result.reason" class="minor">{{ result.reason }}</p>
        </section>
        <div v-if="result.rows?.length" class="table-wrap">
          <table>
            <thead>
              <tr>
                <template v-if="showFlowColumns"><th>提供部门</th><th>使用部门</th><th>跨部门</th></template>
                <th v-else>分组</th>
                <th>{{ tableValueLabel }}</th><th>分子</th><th>分母</th><th>样本量</th><th>状态</th><th>说明</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, index) in result.rows" :key="index">
                <template v-if="showFlowColumns">
                  <td><strong>{{ row.provider_department?.name || '—' }}</strong></td>
                  <td>{{ row.consumer_department?.name || '—' }}</td>
                  <td>{{ row.cross_department ? (row.cross_label || '仅跨部门') : '部门内使用' }}</td>
                </template>
                <td v-else><strong>{{ rowLabel(row) }}</strong></td>
                <td>{{ formatCell(row.value, result.metric) }}</td>
                <td>{{ formatCell(row.numerator) }}</td>
                <td>{{ formatCell(row.denominator) }}</td>
                <td>{{ formatCell(row.sample_size) }}</td>
                <td><span class="status-chip" :class="row.data_status">{{ statusLabel(row.data_status) }}</span></td>
                <td>{{ row.reason || '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else-if="form.group_by" class="empty">当前分组条件下没有可展示的行</div>
      </template>
    </template>
  </section>
</template>

<style scoped>
.stats-panel{display:grid;gap:14px}
.heading{justify-content:space-between;align-items:flex-start;gap:10px}.heading h2{margin:0 0 4px;font-size:20px}
.filters{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;padding:14px;border-radius:10px;background:#f7f8fa}
.filters label{display:grid;gap:4px;font-size:12px;color:#5d6675}.filters input,.filters select{height:34px;border:1px solid #dfe3ea;border-radius:8px;padding:0 8px;background:#fff;font-size:13px;width:100%;min-width:0}
.filters input:disabled,.filters select:disabled{background:#eef1f5;color:#7a8290;cursor:not-allowed}
.filters button{align-self:end;height:34px}.flow-only-check{align-content:end}.check-line{display:flex!important;align-items:center;gap:6px;min-height:34px;font-size:13px;color:#394150}.filters .check-line input{width:15px;height:15px;margin:0;flex:none}
.filter-note{margin:0;padding:8px 12px;border-radius:8px;background:#f7f8fa;color:#586373;font-size:12px;line-height:1.6}
.definition-card,.summary-card{padding:14px 16px;border:1px solid var(--line);border-radius:10px;background:#fff}
.definition-card p{margin:8px 0 10px;font-size:13px;line-height:1.7;color:#394150}
.definition-card .row{gap:8px;align-items:center;flex-wrap:wrap}.definition-card strong{display:flex;align-items:center;gap:6px}.definition-head{justify-content:space-between}.definition-card .chips{gap:6px}
.definition-card dl{display:grid;grid-template-columns:72px minmax(0,1fr);gap:6px 10px;margin:0;font-size:12px;line-height:1.6}.definition-card dt{color:#7a8290}.definition-card dd{margin:0;color:#323a47;overflow-wrap:anywhere}
.definition-notice{margin:9px 0 0!important;padding:7px 9px;border-radius:7px;background:#fff6e8;color:#8a4b0b!important;font-size:12px!important}.flow-note{display:grid;gap:3px;margin:9px 0 0!important;padding:8px 10px;border-radius:7px;background:#f2f7ff;color:#315273!important;font-size:12px!important}.flow-note strong{font-size:12px;color:#24415e}
.summary-card{display:flex;gap:22px;flex-wrap:wrap;align-items:flex-end}.summary-card div{display:grid;gap:3px;min-width:86px}.summary-card small{font-size:11px;color:#7a8290}.summary-card strong{font-size:18px;color:var(--ink)}.summary-card p{flex-basis:100%;margin:0}
.status-chip{font-size:11px;padding:2px 8px;border-radius:999px;background:#eaf6ee;color:#277444;white-space:nowrap}.status-chip:not(.ok){background:#f1f3f6;color:#6b7280}
.table-wrap{overflow:auto;border:1px solid var(--line);border-radius:10px;max-height:320px}table{width:100%;border-collapse:collapse;font-size:12px}th,td{text-align:left;padding:8px 10px;border-bottom:1px solid #eef0f4;white-space:nowrap}th{position:sticky;top:0;background:#f7f8fa;color:#626b78;z-index:1}
.empty{padding:24px;text-align:center;color:var(--muted)}.error-banner{padding:10px 12px;border-radius:8px;background:#fff1ef;color:#9c3424;font-size:13px}
.spin{animation:spin 1s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
@media(max-width:720px){.filters{grid-template-columns:repeat(2,minmax(0,1fr))}.definition-card dl{grid-template-columns:64px minmax(0,1fr)}}
@media(max-width:460px){.filters{grid-template-columns:1fr}.filters button{justify-self:start}}
</style>
