<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { BarChart3, LoaderCircle, Play, RefreshCw } from 'lucide-vue-next'
import { apiMe } from './store'
import { getStatistics } from './api/client'
import type { ApiStatisticsResponse, ApiStatisticsRow } from './api/types'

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
  { key: 'first_releases', label: '首次上架工具数' },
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

const assignment = computed(() =>
  (apiMe.value?.contexts || []).find(context => context.capabilities.includes('statistics.read')) || null,
)
const form = ref({
  metric: 'effective_runs',
  direction: 'provider',
  from: '',
  to: '',
  group_by: '',
  department_id: '',
  tool_id: '',
  version_id: '',
  domain_id: '',
})
const result = ref<ApiStatisticsResponse | null>(null)
const loading = ref(false)
const error = ref('')

async function run() {
  const current = assignment.value
  if (!current || loading.value) return
  loading.value = true
  error.value = ''
  try {
    result.value = await getStatistics(current.assignment_id, {
      metric: form.value.metric,
      direction: form.value.direction,
      from: form.value.from || undefined,
      to: form.value.to || undefined,
      group_by: form.value.group_by || undefined,
      department_id: form.value.department_id.trim() || undefined,
      tool_id: form.value.tool_id.trim() || undefined,
      version_id: form.value.version_id.trim() || undefined,
      domain_id: form.value.domain_id.trim() || undefined,
    })
  } catch (err) {
    error.value = err instanceof Error ? err.message : '统计查询失败'
    result.value = null
  } finally {
    loading.value = false
  }
}

function formatCell(value: unknown) {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'number') return Number.isInteger(value) ? value.toLocaleString('zh-CN') : value.toLocaleString('zh-CN', { maximumFractionDigits: 4 })
  return String(value)
}

function rowLabel(row: ApiStatisticsRow) {
  if (row.department) return row.department.name
  if (row.domain) return row.domain.display_name
  if (row.tool) return `${row.tool.name}（${row.tool.kind}）`
  if (row.date) return row.date
  return '合计'
}

onMounted(run)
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
    <div v-if="!assignment" class="error-banner" role="alert">当前账号没有统计查询任职（statistics.read）。</div>
    <template v-else>
      <form class="filters" @submit.prevent="run">
        <label>指标<select v-model="form.metric"><option v-for="metric in METRICS" :key="metric.key" :value="metric.key">{{ metric.label }}（{{ metric.key }}）</option></select></label>
        <label>方向<select v-model="form.direction"><option value="provider">提供方</option><option value="consumer">消费方</option></select></label>
        <label>分组<select v-model="form.group_by"><option value="">仅汇总</option><option value="department">按部门</option><option value="domain">按领域</option><option value="tool">按工具</option><option value="day">按日</option></select></label>
        <label>起始日<input v-model="form.from" type="date"/></label>
        <label>结束日<input v-model="form.to" type="date"/></label>
        <label>部门 ID<input v-model="form.department_id" placeholder="可选，如 dep_ops"/></label>
        <label>工具 ID<input v-model="form.tool_id" placeholder="可选，如 t_sheet"/></label>
        <label>版本 ID<input v-model="form.version_id" placeholder="可选，如 v_12"/></label>
        <label>领域 ID<input v-model="form.domain_id" placeholder="可选，如 domain_data"/></label>
        <button type="submit" class="primary" :disabled="loading"><LoaderCircle v-if="loading" class="spin" :size="15"/><Play v-else :size="15"/>运行查询</button>
      </form>

      <div v-if="error" class="error-banner" role="alert">{{ error }}</div>
      <div v-if="loading && !result" class="empty"><LoaderCircle class="spin" :size="18"/>正在查询…</div>
      <template v-else-if="result">
        <section class="definition-card">
          <div class="row"><strong><BarChart3 :size="16"/>{{ result.label }}</strong><span class="status-chip" :class="result.data_status">{{ result.data_status || 'ok' }}</span></div>
          <p>{{ result.definition }}</p>
          <dl>
            <dt>来源</dt><dd>{{ result.source }}</dd>
            <dt>去重</dt><dd>{{ result.deduplication }}</dd>
            <dt>范围</dt><dd>{{ result.scope?.label || '—' }} · {{ result.direction === 'consumer' ? '消费方' : '提供方' }}</dd>
            <dt>周期</dt><dd>{{ result.from || '—' }} 至 {{ result.to || '—' }}（{{ result.time_zone }}，截至 {{ result.as_of }}）</dd>
            <dt>规则版本</dt><dd>{{ result.rule_version }}</dd>
          </dl>
        </section>
        <section class="summary-card">
          <div><small>数值</small><strong>{{ formatCell(result.value) }}</strong></div>
          <div><small>分子</small><strong>{{ formatCell(result.numerator) }}</strong></div>
          <div><small>分母</small><strong>{{ formatCell(result.denominator) }}</strong></div>
          <div><small>样本量</small><strong>{{ formatCell(result.sample_size) }}</strong></div>
          <div><small>状态</small><strong>{{ result.data_status || 'ok' }}</strong></div>
          <p v-if="result.reason" class="minor">{{ result.reason }}</p>
        </section>
        <div v-if="result.rows?.length" class="table-wrap">
          <table>
            <thead><tr><th>分组</th><th>数值</th><th>分子</th><th>分母</th><th>样本量</th><th>状态</th><th>说明</th></tr></thead>
            <tbody>
              <tr v-for="(row, index) in result.rows" :key="index">
                <td><strong>{{ rowLabel(row) }}</strong></td>
                <td>{{ formatCell(row.value) }}</td>
                <td>{{ formatCell(row.numerator) }}</td>
                <td>{{ formatCell(row.denominator) }}</td>
                <td>{{ formatCell(row.sample_size) }}</td>
                <td><span class="status-chip" :class="row.data_status">{{ row.data_status || 'ok' }}</span></td>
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
.filters button{align-self:end;height:34px}
.definition-card,.summary-card{padding:14px 16px;border:1px solid var(--line);border-radius:10px;background:#fff}
.definition-card p{margin:8px 0 10px;font-size:13px;line-height:1.7;color:#394150}
.definition-card .row{gap:8px;align-items:center;flex-wrap:wrap}.definition-card strong{display:flex;align-items:center;gap:6px}
.definition-card dl{display:grid;grid-template-columns:72px minmax(0,1fr);gap:6px 10px;margin:0;font-size:12px;line-height:1.6}.definition-card dt{color:#7a8290}.definition-card dd{margin:0;color:#323a47;overflow-wrap:anywhere}
.summary-card{display:flex;gap:22px;flex-wrap:wrap;align-items:flex-end}.summary-card div{display:grid;gap:3px;min-width:86px}.summary-card small{font-size:11px;color:#7a8290}.summary-card strong{font-size:18px;color:var(--ink)}.summary-card p{flex-basis:100%;margin:0}
.status-chip{font-size:11px;padding:2px 8px;border-radius:999px;background:#eaf6ee;color:#277444}.status-chip:not(.ok){background:#f1f3f6;color:#6b7280}
.table-wrap{overflow:auto;border:1px solid var(--line);border-radius:10px;max-height:320px}table{width:100%;border-collapse:collapse;font-size:12px}th,td{text-align:left;padding:8px 10px;border-bottom:1px solid #eef0f4;white-space:nowrap}th{position:sticky;top:0;background:#f7f8fa;color:#626b78;z-index:1}
.empty{padding:24px;text-align:center;color:var(--muted)}.error-banner{padding:10px 12px;border-radius:8px;background:#fff1ef;color:#9c3424;font-size:13px}
.spin{animation:spin 1s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
</style>
