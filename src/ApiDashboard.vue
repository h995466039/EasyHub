<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import {
  Activity,
  ArrowUpRight,
  BarChart3,
  CheckCircle2,
  Clock3,
  FileText,
  Inbox,
  LoaderCircle,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Users,
} from 'lucide-vue-next'
import {
  apiActiveView,
  apiMe,
  apiReviewerView,
  apiViewId,
  apiViewLabel,
  apiViews,
  navigate,
  setApiView,
  toSpace,
  toast,
} from './store'
import { getDashboard } from './api/client'
import type { ApiDashboardMetric, ApiDashboardPayload, ApiDashboardTask, ApiView } from './api/types'

type Direction = 'provider' | 'consumer'

const view = apiActiveView
const data = ref<ApiDashboardPayload | null>(null)
const loading = ref(false)
const error = ref('')
const direction = ref<Direction>('provider')
const days = ref(7)
let loadSequence = 0

const supportsDirection = computed(() => view.value?.template_key === 'department')
const templateKey = computed(() => view.value?.template_key || '')
const showsTrend = computed(() => ['personal', 'creator', 'department', 'organization'].includes(templateKey.value))
const showsTasks = computed(() => ['personal', 'creator', 'department', 'organization', 'operations'].includes(templateKey.value))
const showsDistribution = computed(() => ['personal', 'creator', 'department', 'organization'].includes(templateKey.value))
const supportsPeriod = computed(() => ['personal', 'creator', 'department', 'organization', 'application'].includes(templateKey.value))

const applicationStatusLabels: Record<string, string> = {
  ACTIVE: '生效中',
  PAUSED: '已暂停',
  SUSPENDED: '已暂停',
  EXPIRED: '已过期',
  REVOKED: '已撤销',
}

function formatValue(metric: ApiDashboardMetric) {
  if (metric.value === null || metric.value === undefined) {
    if (metric.data_status === 'suppressed') return '低样本隐藏'
    if (metric.data_status === 'not_connected') return '未接入'
    if (metric.data_status === 'not_applicable') return '不适用'
    return '—'
  }
  const value = Number(metric.value)
  if (metric.unit === 'ratio') return `${(value * 100).toFixed(1)}%`
  if (Number.isInteger(value)) return value.toLocaleString('zh-CN')
  return value.toLocaleString('zh-CN', { maximumFractionDigits: 2 })
}

function metricHint(metric: ApiDashboardMetric) {
  if (metric.reason) return metric.reason
  if (metric.value === null) return metric.basis === 'period' ? '统计期暂无数据' : '暂无当前数据'
  if (metric.previous !== null && metric.previous !== undefined) {
    const prev = metric.unit === 'ratio' ? `${(Number(metric.previous) * 100).toFixed(1)}%` : metric.previous
    return `上期 ${prev}`
  }
  return metric.basis === 'period' ? '期间统计' : '当前快照'
}

function formatWithZone(value: string, timeZone: string | undefined, options: Intl.DateTimeFormatOptions) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  try {
    return new Intl.DateTimeFormat('zh-CN', { ...options, timeZone }).format(date)
  } catch {
    return new Intl.DateTimeFormat('zh-CN', options).format(date)
  }
}

function formatTime(value?: string | null, timeZone?: string) {
  if (!value) return '—'
  return formatWithZone(value, timeZone, { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}

function formatDate(value?: string | null, timeZone?: string) {
  if (!value) return '—'
  return formatWithZone(value, timeZone, { year: 'numeric', month: 'numeric', day: 'numeric' })
}

function formatPeriodEnd(value?: string | null, timeZone?: string) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return formatDate(new Date(date.getTime() - 1000).toISOString(), timeZone)
}

const maxTrend = computed(() => {
  const values = data.value?.trend || []
  return Math.max(1, ...values.map(point => point.value || 0))
})

const asOfText = computed(() => formatTime(data.value?.as_of, data.value?.time_zone))
const periodText = computed(() => {
  if (!supportsPeriod.value || !data.value?.from || !data.value?.to) return ''
  const from = formatDate(data.value.from, data.value.time_zone)
  const to = formatPeriodEnd(data.value.to, data.value.time_zone)
  return from === to ? from : `${from} 至 ${to}`
})

async function load() {
  const sequence = ++loadSequence
  const current = view.value
  if (!current) {
    data.value = null
    loading.value = false
    return
  }
  loading.value = true
  error.value = ''
  try {
    const result = await getDashboard(current.template_key, current.assignment_id, {
      ...(supportsDirection.value ? { direction: direction.value } : {}),
      days: days.value,
      timeZone: apiMe.value?.organization?.time_zone,
    })
    if (sequence !== loadSequence) return
    data.value = result
  } catch (err) {
    if (sequence !== loadSequence) return
    error.value = err instanceof Error ? err.message : '驾驶舱数据加载失败'
    data.value = null
  } finally {
    if (sequence === loadSequence) loading.value = false
  }
}

function selectViewOption(item: ApiView) {
  setApiView(item)
}

function handleTask(task: ApiDashboardTask) {
  if (task.type === 'APPROVAL') {
    if (apiReviewerView.value) navigate('审核中心')
    else toast('当前账号没有可用审核任职')
    return
  }
  if (task.type === 'RETURNED_VERSION') {
    toSpace('草稿箱')
    return
  }
  toast(task.title)
}

onMounted(load)
watch(
  () => view.value ? `${view.value.assignment_id}:${view.value.template_key}` : '',
  () => { data.value = null; direction.value = 'provider'; void load() },
)
watch([direction, days], () => { data.value = null; void load() })
</script>

<template>
  <main class="frame api-dashboard">
    <div class="row page-title">
      <div>
        <h1>{{ view ? apiViewLabel(view) : '驾驶舱' }}</h1>
        <p class="minor" v-if="view">
          {{ view.display_name }} · {{ view.scope_label }}
          <template v-if="data?.role?.display_name && data.role.display_name !== view.display_name"> · {{ data.role.display_name }}</template>
        </p>
      </div>
      <div class="row title-actions">
        <select v-if="supportsPeriod" v-model.number="days" aria-label="统计周期">
          <option :value="7">近 7 天</option>
          <option :value="14">近 14 天</option>
          <option :value="30">近 30 天</option>
        </select>
        <button type="button" class="row refresh" :disabled="loading" @click="load">
          <RefreshCw :size="15" :class="{ spin: loading }"/>刷新
        </button>
      </div>
    </div>

    <div v-if="apiViews.length > 1" class="row view-pills" aria-label="切换驾驶舱视角">
      <button
        v-for="item in apiViews"
        :key="apiViewId(item)"
        type="button"
        :class="{ active: view && apiViewId(item) === apiViewId(view) }"
        @click="selectViewOption(item)"
      >
        {{ apiViewLabel(item) }}<small> · {{ item.scope_label }}</small>
      </button>
    </div>

    <div class="row meta-row">
      <span v-if="data?.scope?.label" class="meta-chip">{{ data.scope.label }}</span>
      <span v-if="periodText" class="meta-chip">统计期：{{ periodText }}</span>
      <span class="meta-chip">截至 {{ asOfText }}</span>
      <div v-if="supportsDirection" class="row direction-switch">
        <button type="button" :class="{ active: direction === 'provider' }" @click="direction = 'provider'">对外贡献</button>
        <button type="button" :class="{ active: direction === 'consumer' }" @click="direction = 'consumer'">内部应用</button>
      </div>
    </div>

    <div v-if="error" class="error-banner" role="alert">
      {{ error }} <button type="button" @click="load">重试</button>
    </div>

    <div v-if="loading && !data" class="empty"><LoaderCircle class="spin" :size="22"/>正在加载驾驶舱数据…</div>

    <template v-else-if="data">
      <section class="metric-grid">
        <article v-for="(metric, index) in data.metrics" :key="metric.key" class="metric-card" :class="'tone-' + (index % 4)">
          <div class="row metric-title">
            <span>{{ metric.label }}</span>
            <Activity v-if="index % 4 === 0" :size="17"/>
            <Users v-else-if="index % 4 === 1" :size="17"/>
            <BarChart3 v-else-if="index % 4 === 2" :size="17"/>
            <CheckCircle2 v-else :size="17"/>
          </div>
          <div class="metric-value">
            <strong>{{ formatValue(metric) }}</strong>
            <small v-if="metric.value !== null && metric.unit !== 'ratio'">{{ metric.unit }}</small>
          </div>
          <div class="metric-hint">{{ metricHint(metric) }}</div>
        </article>
      </section>

      <div v-if="showsTrend || showsTasks" class="dashboard-columns" :class="{ single: !showsTrend || !showsTasks }">
        <section v-if="showsTrend" class="panel trend-panel">
          <div class="row panel-head">
            <h2><BarChart3 :size="17"/>趋势</h2>
            <span class="minor">{{ periodText }}</span>
          </div>
          <div v-if="data.trend?.length" class="trend-bars">
            <div v-for="point in data.trend" :key="point.date" class="bar-wrap" :title="`${point.date}：${point.value}${point.previous !== undefined ? `（上期 ${point.previous}）` : ''}`">
              <div class="bar-track"><i :style="{ height: `${Math.max(4, (point.value / maxTrend) * 100)}%` }"/></div>
              <small>{{ point.date.slice(5) }}</small>
            </div>
          </div>
          <div v-else class="empty"><Inbox :size="20"/>当前模板暂无趋势数据</div>
        </section>

        <section v-if="showsTasks" class="panel tasks-panel">
          <div class="row panel-head">
            <h2><ShieldCheck :size="17"/>待办与运营动态</h2>
            <b v-if="data.tasks?.length">{{ data.tasks.length }}</b>
          </div>
          <div v-if="data.tasks?.length" class="task-list">
            <button v-for="task in data.tasks" :key="task.id" type="button" class="row task-row" @click="handleTask(task)">
              <span class="task-icon"><FileText :size="16"/></span>
              <span class="grow"><strong>{{ task.title }}</strong><small>{{ task.summary }}</small></span>
              <ArrowUpRight :size="15"/>
            </button>
          </div>
          <div v-else class="empty"><Inbox :size="20"/>暂无待办事项</div>
        </section>
      </div>

      <div v-if="showsDistribution" class="dashboard-columns bottom">
        <section class="panel">
          <div class="row panel-head">
            <h2><Sparkles :size="17"/>业务领域分布</h2>
          </div>
          <div v-if="data.domain_mix?.length" class="mix-list">
            <div v-for="item in data.domain_mix" :key="item.domain_id || item.display_name" class="mix-row">
              <div class="row"><span>{{ item.display_name }}</span><b>{{ item.tool_count }} 个 · {{ (item.ratio * 100).toFixed(0) }}%</b></div>
              <div class="mix-track"><i :style="{ width: `${Math.max(2, item.ratio * 100)}%` }"/></div>
            </div>
          </div>
          <div v-else class="empty"><Inbox :size="20"/>暂无领域分布数据</div>
        </section>

        <section class="panel">
          <div class="row panel-head">
            <h2><Clock3 :size="17"/>工具使用</h2>
            <span class="minor">{{ data.tools?.items?.length || 0 }} 个</span>
          </div>
          <div v-if="data.tools?.items?.length" class="tool-list">
            <div v-for="tool in data.tools.items" :key="tool.tool_id" class="row tool-row">
              <span class="tool-kind">{{ tool.kind }}</span>
              <span class="grow"><strong>{{ tool.name }}</strong><small>{{ tool.owner_department?.name || '—' }} · 最近使用 {{ formatTime(tool.last_used_at, data.time_zone) }}</small></span>
              <b>{{ tool.effective_runs }} 次</b>
            </div>
          </div>
          <div v-else class="empty"><Inbox :size="20"/>当前范围暂无工具使用数据</div>
        </section>
      </div>

      <section v-if="data.applications?.length" class="panel applications-panel">
        <div class="row panel-head"><h2><Sparkles :size="17"/>应用列表</h2><span class="minor">{{ data.applications.length }} 个应用</span></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>应用</th><th>状态</th><th>请求数</th><th>成功率</th><th>有效期至</th></tr></thead>
            <tbody>
              <tr v-for="application in data.applications" :key="application.id">
                <td><strong>{{ application.name }}</strong></td>
                <td><span class="status-chip" :class="{ suppressed: application.status !== 'ACTIVE' }">{{ applicationStatusLabels[application.status] || application.status }}</span></td>
                <td>{{ application.request_count ?? 0 }}</td>
                <td>{{ application.success_rate === null || application.success_rate === undefined ? '—' : `${(application.success_rate * 100).toFixed(1)}%` }}</td>
                <td>{{ formatDate(application.valid_to, data.time_zone) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section v-if="data.department_compare?.length" class="panel compare-panel">
        <div class="row panel-head"><h2><Users :size="17"/>部门对比</h2><span class="minor">{{ data.department_compare.length }} 个部门</span></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>部门</th><th>有效使用</th><th>使用人数</th><th>贡献积分</th><th>人均贡献</th><th>状态</th></tr></thead>
            <tbody>
              <tr v-for="row in data.department_compare" :key="row.department.id">
                <td><strong>{{ row.department.name }}</strong></td>
                <td>{{ row.effective_runs ?? '—' }}</td>
                <td>{{ row.active_users ?? '—' }}</td>
                <td>{{ row.contribution ?? '—' }}</td>
                <td>{{ row.per_capita ?? '—' }}</td>
                <td><span class="status-chip" :class="row.data_status">{{ row.data_status === 'ok' ? '正常' : '低样本隐藏' }}</span></td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

    </template>

    <div v-else-if="!loading && !error" class="empty"><Inbox :size="22"/>当前账号暂无可用驾驶舱视角</div>
  </main>
</template>

<style scoped>
.api-dashboard{max-width:1160px;margin-top:36px;padding-bottom:56px}
.page-title{justify-content:space-between;align-items:flex-end;margin-bottom:16px;gap:16px;flex-wrap:wrap}
.page-title h1{font-size:28px;margin:0 0 6px}.page-title .minor{margin:0;color:var(--muted)}
.title-actions{gap:10px;align-items:center}
.title-actions select{height:34px;border:1px solid var(--line);border-radius:9px;padding:0 10px;background:#fff;color:#3f4a5a;font-size:13px}
.refresh{color:var(--muted);gap:6px;cursor:pointer}.refresh:hover{color:var(--orange)}
.view-pills{gap:8px;flex-wrap:wrap;margin-bottom:14px}
.view-pills button{padding:7px 14px;border-radius:999px;border:1px solid var(--line);background:#fff;color:#566173;cursor:pointer;font-size:13px}
.view-pills button.active{background:#fff3ea;border-color:#f3c7ac;color:var(--orange);font-weight:650}
.view-pills small{font-weight:400;color:inherit;opacity:.8}
.meta-row{gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:18px}
.meta-chip{padding:5px 10px;border-radius:999px;background:#f3f5f8;color:#5a6474;font-size:12px}
.direction-switch{margin-left:auto;gap:6px}
.direction-switch button{padding:6px 12px;border-radius:8px;border:1px solid var(--line);background:#fff;color:#5c6675;cursor:pointer;font-size:12px}
.direction-switch button.active{background:#fff3ea;border-color:#f3c7ac;color:var(--orange);font-weight:600}
.metric-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px;margin-bottom:18px}
.metric-card{padding:16px 16px 14px;border:1px solid var(--line);border-radius:14px;background:#fff;display:grid;gap:10px}
.metric-title{justify-content:space-between;color:#667182;font-size:13px;font-weight:600}.metric-title svg{color:var(--orange)}
.metric-value{display:flex;align-items:baseline;gap:5px;color:var(--ink)}.metric-value strong{font-size:26px;line-height:1}.metric-value small{font-size:12px;color:var(--muted)}
.metric-hint{font-size:12px;color:var(--muted);line-height:1.5}
.dashboard-columns{display:grid;grid-template-columns:1.25fr 1fr;gap:16px;margin-bottom:16px}.dashboard-columns.bottom{grid-template-columns:1fr 1fr}
.dashboard-columns.single,.dashboard-columns.bottom.single{grid-template-columns:1fr}
.panel{border:1px solid var(--line);border-radius:14px;background:#fff;padding:16px 18px;min-height:180px}
.panel-head{justify-content:space-between;align-items:center;margin-bottom:12px;gap:8px}.panel-head h2{display:flex;align-items:center;gap:7px;margin:0;font-size:15px}.panel-head h2 svg{color:var(--orange)}
.panel-head b{font-size:12px;background:#fff1e5;color:#d96325;padding:2px 8px;border-radius:999px}
.trend-bars{display:flex;align-items:stretch;gap:6px;height:160px;padding-top:6px}
.bar-wrap{flex:1;display:grid;grid-template-rows:1fr auto;gap:6px;min-width:0;align-items:end}
.bar-track{height:120px;display:flex;align-items:flex-end;background:#f6f8fa;border-radius:6px;overflow:hidden}
.bar-track i{display:block;width:100%;background:linear-gradient(180deg,#ffb68f,var(--orange));border-radius:6px 6px 2px 2px;transition:height .25s ease}
.bar-wrap small{font-size:10px;color:var(--muted);text-align:center;white-space:nowrap;overflow:hidden}
.task-list,.tool-list,.mix-list{display:grid;gap:8px}
.task-row{width:100%;border:0;background:transparent;text-align:left;padding:9px 8px;border-radius:10px;gap:10px;cursor:pointer;color:#5c6675;align-items:center}
.task-row:hover{background:#f7f8fa}.task-icon{width:30px;height:30px;border-radius:8px;background:#f2f5f9;color:#526580;display:grid;place-items:center;flex:none}
.task-row .grow,.tool-row .grow{display:grid;gap:2px;min-width:0;flex:1}.task-row strong,.tool-row strong{font-size:13px;color:var(--ink);overflow-wrap:anywhere}.task-row small,.tool-row small{font-size:11px;color:var(--muted)}
.mix-row{display:grid;gap:5px}.mix-row .row{justify-content:space-between;font-size:12px;color:#5e6876}.mix-row b{color:var(--ink);font-weight:600}
.mix-track{height:7px;background:#f1f4f7;border-radius:999px;overflow:hidden}.mix-track i{display:block;height:100%;border-radius:999px;background:linear-gradient(90deg,#ffb58d,var(--orange))}
.tool-row{gap:10px;padding:8px 0;border-bottom:1px solid #f2f4f7;align-items:center}.tool-row:last-child{border-bottom:0}
.tool-kind{font-size:11px;padding:3px 7px;border-radius:6px;background:#eef4fb;color:#35577e;flex:none}
.tool-row b{font-size:13px;color:var(--ink);white-space:nowrap}
.compare-panel,.applications-panel{margin-bottom:16px}
.table-wrap{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:9px 10px;border-bottom:1px solid #f0f2f5;white-space:nowrap}th{color:var(--muted);font-weight:600;font-size:12px}td{color:#3f4a5a}
.status-chip{font-size:11px;padding:2px 8px;border-radius:999px;background:#eaf6ee;color:#277444}.status-chip.suppressed{background:#f1f3f6;color:#78818e}
.empty{padding:28px 12px;display:grid;justify-items:center;gap:8px;color:var(--muted);text-align:center}
.error-banner{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 14px;border-radius:10px;background:#fff1ef;color:#9c3424;margin-bottom:14px}
.spin{animation:spin 1s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
@media(min-width:1180px){.metric-grid{grid-template-columns:repeat(6,minmax(0,1fr))}}
@media(max-width:700px){.metric-grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}}
@media(max-width:420px){.metric-grid{grid-template-columns:1fr}}
@media(max-width:860px){.dashboard-columns,.dashboard-columns.bottom{grid-template-columns:1fr}.api-dashboard{margin-top:20px}.page-title h1{font-size:22px}.direction-switch{margin-left:0}}
</style>
