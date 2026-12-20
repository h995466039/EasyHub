<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import {
  Activity,
  ArrowUpRight,
  BarChart3,
  Bell,
  Bookmark,
  Building2,
  CheckCircle2,
  Clock3,
  FileText,
  Inbox,
  Layers,
  LoaderCircle,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  UserRound,
  Users,
} from 'lucide-vue-next'
import {
  apiActiveView,
  apiCanCreate,
  apiMe,
  apiReviewerView,
  apiViewId,
  apiViewLabel,
  apiViews,
  drafts,
  hub,
  modal as activeModal,
  navigate,
  openDetail,
  openHash,
  openNotice,
  openTransfer,
  pendingApprovalId,
  publish,
  refreshDrafts,
  resumeDraft,
  setApiView,
  statisticsPreset,
  toSpace,
  toast,
} from './store'
import {
  addCalendarDays,
  calendarDateInZone,
  getContributions,
  getDashboard,
  getDrafts,
  getFavorites,
  getNotifications,
  getScoreRule,
  listUsageExceptions,
  reportPeriodQuery,
  resolveUsageException,
} from './api/client'
import { kindToApiLabel } from './api/adapters'
import type {
  ApiContributionItem,
  ApiContributionResponse,
  ApiDashboardMetric,
  ApiDashboardPayload,
  ApiDashboardTask,
  ApiDraftItem,
  ApiMetricDrillTarget,
  ApiNotice,
  ApiScoreRule,
  ApiToolCard,
  ApiUsageConflict,
  ApiUsageException,
  ApiView,
} from './api/types'

type Direction = 'provider' | 'consumer'

const view = apiActiveView
const data = ref<ApiDashboardPayload | null>(null)
const loading = ref(false)
const error = ref('')
const direction = ref<Direction>('provider')
const periodPreset = ref('7')
const customFrom = ref('')
const customTo = ref('')
const selectedAppId = ref('')
const selectedVersionId = ref('')
const selectedToolId = ref('')
const selectedTrendMetric = ref('')
const applicationStatusFilter = ref('')
const expiryFilter = ref('all')
const channelFilter = ref('')
const resultFilter = ref('')
const operationsStatusFilter = ref('all')
const operationsDeadlineFilter = ref('all')
const showTrendTable = ref(false)
const selectedMetric = ref<ApiDashboardMetric | null>(null)
const metricModalRef = ref<HTMLElement | null>(null)
const metricCloseRef = ref<HTMLButtonElement | null>(null)
let metricTriggerElement: HTMLElement | null = null
const exceptions = ref<ApiUsageException[]>([])
const conflicts = ref<ApiUsageConflict[]>([])
const exceptionsLoading = ref(false)
const exceptionsError = ref('')
const exceptionBusy = ref('')
const expandedFailures = ref('')
let loadSequence = 0
const personalFavorites = ref<ApiToolCard[]>([])
const personalNotices = ref<ApiNotice[]>([])
const personalDraftItems = ref<ApiDraftItem[]>([])
const personalUnreadCount = ref(0)
const personalExtrasLoading = ref(false)
const personalErrors = ref({
  favorites: '',
  notices: '',
  drafts: '',
})
let personalExtrasSequence = 0
const ledgerOpen = ref(false)
const ledgerModalRef = ref<HTMLElement | null>(null)
const ledgerCloseRef = ref<HTMLButtonElement | null>(null)
const ledgerLoading = ref(false)
const ledgerLoadingMore = ref(false)
const ledgerError = ref('')
const ledgerData = ref<ApiContributionResponse | null>(null)
const ledgerFrom = ref('')
const ledgerTo = ref('')
const ledgerToolId = ref('')
const ledgerToolLabel = ref('')
let ledgerTriggerElement: HTMLElement | null = null
let ledgerSequence = 0
const ledgerRuleOpen = ref(false)
const ledgerRuleLoading = ref(false)
const ledgerRuleError = ref('')
const ledgerRule = ref<ApiScoreRule | null>(null)
let ledgerRuleSequence = 0

const supportsDirection = computed(() => ['department', 'organization'].includes(view.value?.template_key || ''))
const templateKey = computed(() => view.value?.template_key || '')
const components = computed(() => data.value?.components || view.value?.components || [])
const showsTrend = computed(() => ['personal', 'creator', 'department', 'organization'].includes(templateKey.value))
const showsTasks = computed(() => ['personal', 'creator', 'department', 'organization', 'operations'].includes(templateKey.value))
const showsDistribution = computed(() =>
  ['personal', 'creator', 'department'].includes(templateKey.value)
  && components.value.includes('domain_mix'),
)
const supportsPeriod = computed(() => ['personal', 'creator', 'department', 'organization', 'application'].includes(templateKey.value))
const metricByKey = computed(() => {
  const map: Record<string, ApiDashboardMetric> = {}
  for (const metric of data.value?.metrics || []) map[metric.key] = metric
  return map
})
const primaryMetrics = computed(() => {
  const keys = data.value?.primary_metric_keys || []
  if (!keys.length) return data.value?.metrics || []
  return keys.map(key => metricByKey.value[key]).filter(Boolean) as ApiDashboardMetric[]
})
const creatorTools = computed(() => {
  const seen = new Set<string>()
  return (data.value?.versions || []).filter(version => {
    if (seen.has(version.tool_id)) return false
    seen.add(version.tool_id)
    return true
  })
})
const availableVersions = computed(() => {
  const versions = data.value?.versions || []
  if (!selectedToolId.value) return versions
  return versions.filter(version => version.tool_id === selectedToolId.value)
})
const TREND_METRIC_KEYS = new Set(['effective_runs', 'contribution'])
const trendMetricOptions = computed(() => {
  if (data.value?.trend_metric_options?.length) return data.value.trend_metric_options
  return (data.value?.metrics || [])
    .filter(metric => TREND_METRIC_KEYS.has(metric.key) && metric.data_status !== 'not_applicable')
    .map(metric => ({
      key: metric.key,
      label: metric.label,
      unit: metric.unit,
      basis: metric.basis,
    }))
})
const visibleCompareRows = computed(() =>
  (data.value?.department_compare || []).filter(row => row.data_status !== 'suppressed'),
)
const platformSources = computed(() => data.value?.platform?.sources || data.value?.monitoring?.sources || [])
const canResolveUsage = computed(() => templateKey.value === 'platform' && data.value?.platform?.can_resolve_exceptions !== false)
const hasApplicationFilters = computed(() => Boolean(
  selectedAppId.value
  || applicationStatusFilter.value
  || expiryFilter.value !== 'all'
  || channelFilter.value
  || resultFilter.value,
))
const hasOperationsFilters = computed(() => Boolean(
  operationsStatusFilter.value !== 'all'
  || operationsDeadlineFilter.value !== 'all',
))
const adoptionRows = computed(() => data.value?.outcome?.adoption?.rows || [])
const operationsEmptyText = computed(() => {
  const operations = data.value?.operations
  if (
    (
      operationsDeadlineFilter.value === 'overdue'
      || operationsStatusFilter.value === 'overdue'
    )
    && operations?.deadline_tracking?.data_status === 'not_applicable'
  ) {
    return operations.deadline_tracking.reason || '未设置受理时限，无法判定逾期任务'
  }
  if (
    operationsStatusFilter.value === 'missing_maintainer'
    && operations?.missing_maintainer_data?.reason
  ) {
    return operations.missing_maintainer_data.reason
  }
  if (hasOperationsFilters.value) return '当前筛选条件下没有任务'
  return '暂无待办事项'
})
const trendMeta = computed(() => {
  if (data.value?.trend_meta) return data.value.trend_meta
  const key = data.value?.trend_metric || selectedTrendMetric.value
  return key ? metricByKey.value[key] : undefined
})
const trendMetric = computed(() => {
  const key = trendMeta.value?.key
  return (key && metricByKey.value[key]) || trendMeta.value || metricByKey.value.effective_runs
})
const trendTitle = computed(() => {
  const meta = trendMeta.value
  if (!meta) return '趋势'
  return `${meta.label}趋势（${meta.unit === 'ratio' ? '%' : meta.unit}）`
})
const trendUnit = computed(() => {
  const unit = trendMeta.value?.unit || trendMetric.value?.unit || ''
  return unit === 'ratio' ? '%' : unit
})
const ledgerBreakdownRows = computed(() => {
  const raw = ledgerData.value?.breakdown
  if (!raw) return []
  if (Array.isArray(raw)) {
    return raw.map(item => ({
      reason: item.reason || item.label || '其他',
      value: Number(item.delta ?? item.value ?? 0),
    }))
  }
  return Object.entries(raw).map(([reason, value]) => ({
    reason,
    value: Number(value || 0),
  }))
})
const ledgerItems = computed(() => ledgerData.value?.items || [])
const ledgerTotal = computed(() => ledgerData.value?.value ?? ledgerData.value?.net ?? null)
const selectedLedgerToolLabel = computed(() =>
  ledgerToolLabel.value
  || (ledgerToolId.value ? '所选作品已不可见' : '全部本人作品'),
)
const ledgerPeriodText = computed(() => {
  const timeZone = data.value?.time_zone || apiMe.value?.organization?.time_zone
  const boundary = (value: string, end: boolean) => {
    if (!value) return '—'
    if (/^\d{4}-\d{2}-\d{2}$/.test(value)) {
      return end ? addCalendarDays(value, -1) : value
    }
    return end ? formatPeriodEnd(value, timeZone) : formatDate(value, timeZone)
  }
  return `${boundary(ledgerFrom.value, false)} 至 ${boundary(ledgerTo.value, true)}`
})
function trendValue(point: { value: number | null; previous?: number | null; data_status?: string; reason?: string | null }) {
  if (point.value === null || point.value === undefined) return point.reason || (point.data_status === 'suppressed' ? '低样本隐藏' : '暂无数据')
  const unit = trendMeta.value?.unit || trendMetric.value?.unit
  const fmt = (value: number | null | undefined) => value === null || value === undefined
    ? '—'
    : unit === 'ratio' ? `${(value * 100).toFixed(1)}%` : `${value}${trendUnit.value}`
  return point.previous !== undefined ? `${fmt(point.value)}（上期 ${fmt(point.previous)}）` : fmt(point.value)
}
function showTrendDate(index: number, length: number) {
  if (length <= 7) return true
  const step = Math.max(1, Math.ceil(length / 5))
  return index === 0 || index === length - 1 || index % step === 0
}

const applicationStatusLabels: Record<string, string> = {
  PENDING: '待批准',
  ACTIVE: '生效中',
  PAUSED: '已暂停',
  SUSPENDED: '已暂停',
  EXPIRED: '已过期',
  REVOKED: '已撤销',
}
const expiryStatusLabels: Record<string, string> = {
  ACTIVE: '有效中',
  EXPIRING_SOON: '7 天内到期',
  EXPIRED: '已到期',
  PENDING: '应用待批',
  PAUSED: '已暂停',
  REVOKED: '已撤销',
  NOT_CONNECTED: '未接入',
}
const statusLabels: Record<string, string> = {
  ok: '正常',
  suppressed: '低样本隐藏',
  partial: '部分隐藏',
  not_connected: '未接入',
  not_applicable: '不适用',
}

function formatValue(metric: ApiDashboardMetric) {
  if (metric.value === null || metric.value === undefined) {
    if (metric.data_status === 'suppressed') return '低样本隐藏'
    if (metric.data_status === 'not_connected') return '未接入'
    if (metric.data_status === 'not_applicable') return '不适用'
    if (metric.reason?.includes('无样本')) return '—，无样本'
    return '—'
  }
  const value = Number(metric.value)
  if (metric.unit === 'ratio') return `${(value * 100).toFixed(1)}%`
  if (Number.isInteger(value)) return value.toLocaleString('zh-CN')
  return value.toLocaleString('zh-CN', { maximumFractionDigits: 2 })
}

function metricHint(metric: ApiDashboardMetric) {
  if (metric.data_status === 'not_applicable') return metric.reason || '当前方向不适用'
  if (metric.data_status === 'not_connected') return metric.reason || '未接入数据源'
  if (metric.reason) return metric.reason
  if (metric.value === null) return metric.basis === 'period' ? '统计期暂无数据' : '暂无当前数据'
  if (metric.previous !== null && metric.previous !== undefined) {
    const prev = metric.unit === 'ratio' ? `${(Number(metric.previous) * 100).toFixed(1)}%` : metric.previous
    return `上期 ${prev}`
  }
  return metric.basis === 'period' ? '期间统计' : '当前快照'
}

function outcomeValue(block?: { value?: number | null; current_value?: number | null; data_status?: string; reason?: string | null }) {
  if (!block) return '—'
  if (block.value === null || block.value === undefined) {
    if (block.data_status === 'suppressed') return '低样本隐藏'
    if (block.data_status === 'not_connected') return '未接入'
    return block.reason || '—'
  }
  return Number(block.value).toLocaleString('zh-CN')
}

function performanceOutcomeValue(block?: {
  value?: number | null
  effective_runs?: number | null
  data_status?: string
  reason?: string | null
}) {
  if (!block) return '—'
  if (block.data_status === 'not_connected') return '未接入'
  if (block.data_status === 'not_applicable') return '不适用'
  const raw = block.value ?? block.effective_runs
  if (raw === null || raw === undefined) return block.reason || '—'
  return Number(raw).toLocaleString('zh-CN')
}

function outcomeCurrentValue(block?: { current_value?: number | null; current_reason?: string | null }) {
  if (!block || block.current_value === null || block.current_value === undefined) return '—'
  return Number(block.current_value).toLocaleString('zh-CN')
}

function versionStateLabel(state?: string | null) {
  if (state === 'APPROVED') return '已批准'
  if (state === 'PENDING') return '待审核'
  if (state === 'RETURNED') return '已退回'
  if (state === 'DRAFT') return '草稿'
  return state || '—'
}

function adoptionRowStatus(row: { data_status?: string; state?: string }) {
  if (row.state && row.state !== 'APPROVED') return '未发布'
  if (row.data_status === 'not_connected') return '未接入'
  if (row.data_status === 'not_applicable') return '不适用'
  if (row.data_status === 'partial') return '部分接入'
  return '已接入'
}

function taskStatusLabel(task: ApiDashboardTask) {
  if (task.type === 'MISSING_MAINTAINER') return '缺岗'
  if (task.type === 'RETURNED_VERSION') return '退回待改'
  if (task.type === 'UNASSIGNED') return '待分派'
  if (task.reviewer_status === 'NO_CANDIDATE' || task.reviewer_status === 'UNASSIGNED') return '待分派'
  if (task.type === 'TRANSFER') {
    if (task.state === 'PENDING_CONFIRM') return '待确认'
    return '待审批'
  }
  if (task.type === 'APPROVAL') return '待审核'
  return task.state || '待办'
}

function taskDeadlineLabel(task: ApiDashboardTask) {
  if (task.overdue) {
    return task.due_at
      ? `已逾期 · ${formatTime(task.due_at, data.value?.time_zone)}`
      : '已逾期'
  }
  if (task.due_at) return `截止 ${formatTime(task.due_at, data.value?.time_zone)}`
  if (
    task.deadline_status === 'NO_DEADLINE'
    && ['APPROVAL', 'UNASSIGNED', 'TRANSFER'].includes(task.type)
  ) {
    return '未设受理时限'
  }
  return ''
}

function openMetric(metric: ApiDashboardMetric, event?: Event) {
  const target = event?.currentTarget
  metricTriggerElement = target instanceof HTMLElement ? target : null
  selectedMetric.value = metric
  void nextTick(() => {
    metricCloseRef.value?.focus()
  })
}

function closeMetric() {
  const trigger = metricTriggerElement
  metricTriggerElement = null
  selectedMetric.value = null
  void nextTick(() => {
    if (trigger?.isConnected) trigger.focus()
  })
}

function trapModalFocus(event: KeyboardEvent, container: HTMLElement | null) {
  if (event.key !== 'Tab') return
  if (!container) return
  const focusables = Array.from(
    container.querySelectorAll<HTMLElement>(
      'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ),
  ).filter(element => element.offsetParent !== null)
  if (!focusables.length) {
    event.preventDefault()
    container.focus()
    return
  }
  const first = focusables[0]
  const last = focusables[focusables.length - 1]
  const active = document.activeElement
  if (event.shiftKey) {
    if (active === first || !container.contains(active)) {
      event.preventDefault()
      last.focus()
    }
  } else if (active === last || !container.contains(active)) {
    event.preventDefault()
    first.focus()
  }
}

function handleMetricModalKeydown(event: KeyboardEvent) {
  if (!selectedMetric.value) return
  if (event.key === 'Escape') {
    event.preventDefault()
    closeMetric()
    return
  }
  trapModalFocus(event, metricModalRef.value)
}

function workspaceSection(target: ApiMetricDrillTarget) {
  const raw = String(
    target.section || target.filters?.section || target.filters?.tab || '',
  ).trim().toLowerCase()
  return raw === 'favorites' || raw === 'reviews' ? raw : ''
}

function drillActionLabel(target: ApiMetricDrillTarget) {
  if (target.view === 'statistics') return '查看构成'
  if (target.view === 'me_contributions') return '查看本人流水'
  if (target.view === 'workspace') {
    const section = workspaceSection(target)
    if (section === 'reviews') return '查看我的评价'
    if (section === 'favorites') return '查看我的收藏'
    return '打开我的空间'
  }
  return '打开明细'
}

function openDrillTarget(target: ApiMetricDrillTarget) {
  if (target.view === 'statistics') {
    const filters = target.filters || {}
    const timeZone = target.time_zone || data.value?.time_zone || apiMe.value?.organization?.time_zone
    let from = ''
    let to = ''
    if (target.from && target.to) {
      const start = new Date(target.from)
      const end = new Date(target.to)
      if (!Number.isNaN(start.getTime()) && !Number.isNaN(end.getTime())) {
        from = calendarDateInZone(start, timeZone)
        to = addCalendarDays(calendarDateInZone(end, timeZone), -1)
      }
    }
    const preset = {
      assignmentId: view.value?.assignment_id,
      metric: target.metric || selectedMetric.value?.key,
      direction: target.direction,
      time_zone: timeZone,
      periodPreset: from && to ? 'custom' : periodPreset.value,
      from,
      to,
      groupBy: target.group_by,
      departmentId: String(filters.department_id || ''),
      toolId: String(filters.tool_id || ''),
      versionId: String(filters.version_id || ''),
      domainId: String(filters.domain_id || ''),
      flowOnly: Boolean(filters.flow_only),
      nonce: Date.now(),
    }
    closeMetric()
    statisticsPreset.value = preset
    activeModal.value = 'statistics'
    return
  }
  if (target.view === 'workspace') {
    const section = workspaceSection(target)
    closeMetric()
    if (section === 'reviews') {
      toSpace('我的评价')
    } else if (section === 'favorites') {
      toSpace('我的收藏')
    } else {
      navigate('我的空间')
    }
    return
  }
  if (target.view === 'me_contributions') {
    const filters = target.filters || {}
    const trigger = metricTriggerElement
    const toolId = String(filters.tool_id || '')
    const toolLabel = toolId
      ? (
        data.value?.versions?.find(version => version.tool_id === toolId)?.tool_name
        || data.value?.tools?.items?.find(tool => tool.tool_id === toolId)?.name
        || ''
      )
      : ''
    closeMetric()
    openLedger(toolId, toolLabel, target.from, target.to, trigger)
  }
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

function statusLabel(status?: string | null) {
  if (!status) return '未知'
  return statusLabels[status] || status
}

function applicationExpiryLabel(app: NonNullable<ApiDashboardPayload['applications']>[number]) {
  return expiryStatusLabels[app.expiry_status || ''] || (app.expired ? '已到期' : app.connected ? '有效中' : '未接入')
}

function applicationExpiryDate(app: NonNullable<ApiDashboardPayload['applications']>[number]) {
  return formatDate(app.effective_valid_to || app.grant_valid_to || app.valid_to, data.value?.time_zone)
}

function applicationFailureLabel(app: NonNullable<ApiDashboardPayload['applications']>[number]) {
  if (!app.connected) return '未接入'
  if (!app.failure_count) return '无失败'
  return `${app.failure_count} 条失败`
}

function toggleApplicationFailures(id: string) {
  expandedFailures.value = expandedFailures.value === id ? '' : id
}

function clearApplicationFilters() {
  selectedAppId.value = ''
  applicationStatusFilter.value = ''
  expiryFilter.value = 'all'
  channelFilter.value = ''
  resultFilter.value = ''
}

function openApplications() {
  activeModal.value = 'applications'
}

function openAudit() {
  if (!data.value?.platform?.audit_access) return
  activeModal.value = 'audit'
}

function resetPersonalExtras() {
  personalExtrasSequence += 1
  personalExtrasLoading.value = false
  personalFavorites.value = []
  personalNotices.value = []
  personalDraftItems.value = []
  personalUnreadCount.value = 0
  personalErrors.value = { favorites: '', notices: '', drafts: '' }
}

async function loadPersonalExtras() {
  if (templateKey.value !== 'personal' || !view.value) return
  const current = view.value
  const sequence = ++personalExtrasSequence
  personalExtrasLoading.value = true
  personalErrors.value = { favorites: '', notices: '', drafts: '' }
  const [favorites, notices, draftsPage] = await Promise.allSettled([
    getFavorites(),
    getNotifications(),
    getDrafts(),
  ])
  if (
    sequence !== personalExtrasSequence
    || view.value?.assignment_id !== current.assignment_id
    || templateKey.value !== 'personal'
  ) return
  if (favorites.status === 'fulfilled') {
    personalFavorites.value = favorites.value.items || []
  } else {
    personalErrors.value.favorites = favorites.reason instanceof Error
      ? favorites.reason.message
      : '收藏加载失败'
  }
  if (notices.status === 'fulfilled') {
    personalNotices.value = notices.value.items || []
    personalUnreadCount.value = notices.value.unread_count
      ?? personalNotices.value.filter(item => !item.read_at).length
  } else {
    personalErrors.value.notices = notices.reason instanceof Error
      ? notices.reason.message
      : '更新提醒加载失败'
  }
  if (draftsPage.status === 'fulfilled') {
    personalDraftItems.value = draftsPage.value.items || []
  } else {
    personalErrors.value.drafts = draftsPage.reason instanceof Error
      ? draftsPage.reason.message
      : '草稿加载失败'
  }
  personalExtrasLoading.value = false
}

async function openToolById(toolId: string) {
  if (!toolId) return
  const known = hub.entries.find(entry => entry.id === toolId)
  if (known) {
    openDetail(known)
    return
  }
  location.hash = `#tool/${encodeURIComponent(toolId)}`
  await openHash()
}

async function openPersonalDraft(row: ApiDraftItem) {
  await refreshDrafts()
  const draft = drafts.value.find(item => item.api?.versionId === row.version_id)
  if (!draft) {
    toast('该草稿已不可编辑，请刷新后重试')
    await loadPersonalExtras()
    return
  }
  await resumeDraft(draft)
}

function noticeTypeLabel(type?: string) {
  if (!type) return '更新'
  if (type.startsWith('version.')) return '版本更新'
  if (type.startsWith('approval.')) return '审批更新'
  if (type.startsWith('transfer.')) return '交接更新'
  if (type.startsWith('review.')) return '收到反馈'
  if (type.startsWith('application.')) return '应用更新'
  return '更新提醒'
}

function openPersonalNotice(notice: ApiNotice) {
  const targetType = notice.target?.type || ''
  const targetId = notice.target?.id || ''
  void openNotice({
    id: notice.id,
    entry: targetType === 'tool' ? targetId : '',
    read: Boolean(notice.read_at),
    targetType,
    targetId,
  })
  if (!notice.read_at) {
    notice.read_at = new Date().toISOString()
    personalUnreadCount.value = Math.max(0, personalUnreadCount.value - 1)
  }
}

function ledgerReasonLabel(reason?: string | null) {
  const labels: Record<string, string> = {
    FIRST_LISTED: '首次正式上架',
    FIRST_USE: '首次有效使用',
    FAVORITE: '有效收藏 / 取消收藏',
    POSITIVE_REVIEW: '有效好评 / 降星或撤销',
    MANUAL_ADJUSTMENT: '人工核查调整',
  }
  return labels[reason || ''] || reason || '其他调整'
}

function ledgerToolName(item: ApiContributionItem) {
  const name = item.tool?.name?.trim()
  return item.tool_id && name ? name : '关联作品已不可见'
}

function formatLedgerValue(value?: number | null) {
  if (value === null || value === undefined) return '—'
  const numeric = Number(value)
  return `${numeric > 0 ? '+' : ''}${numeric.toLocaleString('zh-CN')}`
}

function ledgerRange(from?: string, to?: string) {
  if (from && to) return { from, to }
  const query = reportPeriodQuery(
    periodPreset.value,
    customFrom.value,
    customTo.value,
    data.value?.time_zone || apiMe.value?.organization?.time_zone,
  )
  return { from: query.from || '', to: query.to || '' }
}

async function loadLedger(reset = false) {
  const current = view.value
  if (!current || !ledgerOpen.value) return
  if (!reset && !ledgerData.value?.next_cursor) return
  const sequence = ++ledgerSequence
  if (reset) {
    ledgerLoading.value = true
    ledgerData.value = null
  } else {
    ledgerLoadingMore.value = true
  }
  ledgerError.value = ''
  try {
    const response = await getContributions({
      from: ledgerFrom.value || undefined,
      to: ledgerTo.value || undefined,
      toolId: ledgerToolId.value || undefined,
      cursor: reset ? undefined : ledgerData.value?.next_cursor || undefined,
      limit: 20,
    })
    if (sequence !== ledgerSequence) return
    if (reset) {
      ledgerData.value = response
    } else {
      const previous = ledgerData.value
      ledgerData.value = {
        ...response,
        items: [...(previous?.items || []), ...(response.items || [])],
        breakdown: response.breakdown ?? previous?.breakdown,
        value: response.value ?? response.net ?? previous?.value,
        net: response.net ?? response.value ?? previous?.net,
      }
    }
  } catch (err) {
    if (sequence !== ledgerSequence) return
    ledgerError.value = err instanceof Error ? err.message : '本人流水加载失败'
  } finally {
    if (sequence === ledgerSequence) {
      ledgerLoading.value = false
      ledgerLoadingMore.value = false
    }
  }
}

function openLedger(
  toolId = '',
  label = '',
  from?: string,
  to?: string,
  trigger?: HTMLElement | null,
) {
  const range = ledgerRange(from, to)
  ledgerFrom.value = range.from
  ledgerTo.value = range.to
  ledgerToolId.value = toolId
  ledgerToolLabel.value = label
  ledgerTriggerElement = trigger || null
  ledgerError.value = ''
  ledgerData.value = null
  ledgerRuleOpen.value = false
  ledgerRuleLoading.value = false
  ledgerRuleError.value = ''
  ledgerRule.value = null
  ledgerRuleSequence += 1
  ledgerOpen.value = true
  void nextTick(() => { ledgerCloseRef.value?.focus() })
  void loadLedger(true)
}

function openLedgerFromEvent(event: Event, toolId = '', label = '') {
  const trigger = event.currentTarget
  openLedger(toolId, label, undefined, undefined, trigger instanceof HTMLElement ? trigger : null)
}

function openCreatorLedger(event: Event) {
  const toolId = data.value?.selected_tool_id || selectedToolId.value || ''
  const label = toolId
    ? (data.value?.versions?.find(version => version.tool_id === toolId)?.tool_name || '所选作品')
    : '全部本人作品'
  openLedgerFromEvent(event, toolId, label)
}

function closeLedger() {
  const trigger = ledgerTriggerElement
  ledgerTriggerElement = null
  ledgerOpen.value = false
  ledgerSequence += 1
  ledgerRuleOpen.value = false
  ledgerRuleLoading.value = false
  ledgerRuleError.value = ''
  ledgerRule.value = null
  ledgerRuleSequence += 1
  void nextTick(() => {
    if (trigger?.isConnected) trigger.focus()
  })
}

function handleLedgerKeydown(event: KeyboardEvent) {
  if (!ledgerOpen.value) return
  if (event.key === 'Escape') {
    event.preventDefault()
    closeLedger()
    return
  }
  trapModalFocus(event, ledgerModalRef.value)
}

function ledgerItemReversal(item: ApiContributionItem) {
  if (!item.reversal_of) return ''
  const original = ledgerItems.value.find(row => row.id === item.reversal_of)
  if (original) {
    return `冲销原流水：${ledgerReasonLabel(original.reason)}（${formatTime(original.occurred_at, data.value?.time_zone)}）`
  }
  return '冲销原流水（原记录不在当前已加载的流水中）'
}

function ledgerItemReversedBy(item: ApiContributionItem) {
  const reversal = ledgerItems.value.find(row => row.reversal_of === item.id)
  if (!reversal) return ''
  return `已冲销：${formatTime(reversal.occurred_at, data.value?.time_zone)}${reversal.delta !== null && reversal.delta !== undefined ? `（${formatLedgerValue(reversal.delta)}）` : ''}`
}

async function toggleLedgerRules() {
  if (ledgerRuleOpen.value) {
    ledgerRuleOpen.value = false
    return
  }
  const version = ledgerData.value?.rule_version
  if (!version) return
  ledgerRuleOpen.value = true
  if (ledgerRule.value?.version === version) return
  const sequence = ++ledgerRuleSequence
  ledgerRuleLoading.value = true
  ledgerRuleError.value = ''
  try {
    const rule = await getScoreRule(version)
    if (sequence !== ledgerRuleSequence) return
    ledgerRule.value = rule
  } catch (err) {
    if (sequence !== ledgerRuleSequence) return
    ledgerRuleError.value = err instanceof Error ? err.message : '积分规则加载失败'
  } finally {
    if (sequence === ledgerRuleSequence) ledgerRuleLoading.value = false
  }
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
  const customIncomplete = periodPreset.value === 'custom' && (
    !customFrom.value || !customTo.value || customTo.value < customFrom.value
  )
  if (!current || (supportsPeriod.value && customIncomplete)) {
    data.value = null
    loading.value = false
    error.value = current && supportsPeriod.value
      ? '请选择完整且有效的自定义期间（结束日期不得早于开始日期）'
      : ''
    return
  }
  const periodQuery = reportPeriodQuery(
    periodPreset.value,
    customFrom.value,
    customTo.value,
    apiMe.value?.organization?.time_zone,
  )
  const periodOptions = {
    periodMode: periodQuery.periodMode,
    from: periodQuery.from,
    to: periodQuery.to,
  }
  loading.value = true
  error.value = ''
  try {
    const allowedTrendMetrics = new Set(trendMetricOptions.value.map(option => option.key))
    const requestedTrendMetric = selectedTrendMetric.value && allowedTrendMetrics.has(selectedTrendMetric.value)
      ? selectedTrendMetric.value
      : undefined
    const result = await getDashboard(current.template_key, current.assignment_id, {
      ...(supportsDirection.value ? { direction: direction.value } : {}),
      ...(supportsPeriod.value ? periodOptions : {}),
      timeZone: apiMe.value?.organization?.time_zone,
      appId: current.template_key === 'application' ? selectedAppId.value || undefined : undefined,
      applicationStatus: current.template_key === 'application' ? applicationStatusFilter.value || undefined : undefined,
      expiry: current.template_key === 'application' ? expiryFilter.value : undefined,
      channel: current.template_key === 'application' ? channelFilter.value || undefined : undefined,
      result: current.template_key === 'application' ? resultFilter.value || undefined : undefined,
      toolId: current.template_key === 'creator' && !selectedVersionId.value ? selectedToolId.value || undefined : undefined,
      versionId: current.template_key === 'creator' ? selectedVersionId.value || undefined : undefined,
      trendMetric: requestedTrendMetric,
      opsStatus: current.template_key === 'operations' ? operationsStatusFilter.value : undefined,
      deadline: current.template_key === 'operations' ? operationsDeadlineFilter.value : undefined,
    })
    if (sequence !== loadSequence) return
    data.value = result
    selectedTrendMetric.value = result.trend_metric || result.trend_meta?.key || ''
    if (current.template_key === 'creator') {
      if (result.selected_tool_id) selectedToolId.value = result.selected_tool_id
      if (result.selected_version_id) selectedVersionId.value = result.selected_version_id
    }
    if (
      current.template_key === 'application'
      && selectedAppId.value
      && !result.applications?.some(app => app.id === selectedAppId.value)
    ) {
      selectedAppId.value = ''
    }
  } catch (err) {
    if (sequence !== loadSequence) return
    error.value = err instanceof Error ? err.message : '驾驶舱数据加载失败'
    data.value = null
  } finally {
    if (sequence === loadSequence) loading.value = false
  }
}

function viewIcon(templateKey: string) {
  if (templateKey === 'creator') return Sparkles
  if (templateKey === 'department') return Users
  if (templateKey === 'organization') return Building2
  if (templateKey === 'operations') return BarChart3
  if (templateKey === 'platform') return Activity
  if (templateKey === 'application') return Layers
  return UserRound
}

function selectViewOption(item: ApiView) {
  setApiView(item)
}

function onToolChange(event: Event) {
  selectedToolId.value = (event.target as HTMLSelectElement).value
  const currentVersion = data.value?.versions?.find(version => version.id === selectedVersionId.value)
  if (!selectedToolId.value || (currentVersion && currentVersion.tool_id !== selectedToolId.value)) {
    selectedVersionId.value = ''
  }
  data.value = null
  void load()
}

function onVersionChange(event: Event) {
  selectedVersionId.value = (event.target as HTMLSelectElement).value
  const currentVersion = data.value?.versions?.find(version => version.id === selectedVersionId.value)
  if (currentVersion) selectedToolId.value = currentVersion.tool_id
  data.value = null
  void load()
}

function onApplicationSelect(event: Event) {
  selectedAppId.value = (event.target as HTMLSelectElement).value
  data.value = null
  void load()
}

function onTrendMetricChange(event: Event) {
  selectedTrendMetric.value = (event.target as HTMLSelectElement).value
  void load()
}

async function loadExceptions() {
  const current = view.value
  if (!current || templateKey.value !== 'platform') return
  exceptionsLoading.value = true
  exceptionsError.value = ''
  try {
    const page = await listUsageExceptions(current.assignment_id, 'pending_review')
    exceptions.value = page.items || []
    conflicts.value = page.conflicts || []
  } catch (err) {
    exceptionsError.value = err instanceof Error ? err.message : '待核查事件加载失败'
  } finally {
    exceptionsLoading.value = false
  }
}

async function resolveUsageItem(
  item: ApiUsageException | ApiUsageConflict,
  action: 'accept' | 'reject',
  label: string,
) {
  const current = view.value
  if (!current || exceptionBusy.value) return
  let reason: string | undefined
  if (action === 'reject') {
    const input = window.prompt('拒绝核查记录需要填写原因', '无法验证执行或身份')
    if (input === null) return
    reason = input.trim()
    if (!reason) { toast('拒绝时必须填写原因'); return }
  } else {
    reason = '人工核查确认事件与身份有效'
  }
  exceptionBusy.value = item.id
  try {
    await resolveUsageException(item.id, current.assignment_id, { action, reason })
    toast(action === 'accept' ? `已接受${label}` : `已拒绝${label}`)
    await loadExceptions()
    await load()
  } catch (err) {
    toast(err instanceof Error ? err.message : `${label}处理失败`)
  } finally {
    exceptionBusy.value = ''
  }
}

function resolveException(item: ApiUsageException, action: 'accept' | 'reject') {
  return resolveUsageItem(item, action, '使用事件核查记录')
}

function resolveConflict(item: ApiUsageConflict, action: 'accept' | 'reject') {
  return resolveUsageItem(item, action, '执行冲突核查记录')
}

function handleTask(task: ApiDashboardTask) {
  if (task.type === 'APPROVAL' || task.type === 'UNASSIGNED') {
    if (task.type === 'UNASSIGNED') {
      toast(task.reason || `待责任组分派（${task.responsible_scope || '当前范围'}）`)
      return
    }
    if (!task.actions?.includes('approvals.decision')) {
      toast(task.reason || '当前任职不能审批该任务')
      return
    }
    if (apiReviewerView.value) {
      pendingApprovalId.value = task.target_id || ''
      navigate('审核中心')
    } else {
      toast('当前账号没有可用审核任职')
    }
    return
  }
  if (task.type === 'TRANSFER') {
    if (task.actions?.includes('approvals.decision') && task.approval_id) {
      pendingApprovalId.value = task.approval_id
      navigate('审核中心')
      return
    }
    if (task.target_id) {
      openTransfer(task.target_id)
      return
    }
    toast(task.summary || task.title)
    return
  }
  if (task.type === 'RETURNED_VERSION') {
    if (task.read_only || !task.actions?.includes('versions.update')) {
      toast(task.reason || '仅当前维护人可编辑退回版本，当前为只读')
      return
    }
    const owner = hub.entries.find(entry =>
      entry.api?.submissions?.some(item => item.id === (task.target_id || task.id)),
    )
    if (owner) {
      void publish(owner)
    } else {
      toast('该退回版本已不可编辑，请在草稿箱查看')
      toSpace('草稿箱')
    }
    return
  }
  if (task.type === 'MISSING_MAINTAINER') {
    if (!task.tool_id) {
      toast(task.reason || task.summary || task.title)
      return
    }
    if (task.transfer_id) {
      openTransfer(task.transfer_id)
      return
    }
    openMaintenanceItem({
      tool_id: task.tool_id,
      pending_transfer: task.pending_transfer,
    })
    return
  }
  toast(task.title)
}

function openFeedback(item: { tool_id?: string; version_id?: string | null }) {
  if (!item.tool_id) {
    toast('反馈未关联可见作品')
    return
  }
  if (item.version_id) {
    sessionStorage.setItem(`easyhub:focusVersion:${item.tool_id}`, item.version_id)
  }
  const entry = hub.entries.find(candidate => candidate.id === item.tool_id)
  if (entry) {
    if (!entry.api) entry.api = {}
    if (item.version_id) entry.api.versionId = item.version_id
    openDetail(entry, false, true)
    return
  }
  location.hash = `#tool/${encodeURIComponent(item.tool_id)}`
  void openHash()
}

function openMaintenanceItem(row: { tool_id?: string; pending_transfer?: boolean }) {
  if (!row.tool_id) return
  if (row.pending_transfer) {
    const transfer = data.value?.maintenance?.pending_transfer_items?.find(
      item => item.tool_id === row.tool_id,
    )
    if (transfer) {
      openTransfer(transfer.id)
      return
    }
  }
  const entry = hub.entries.find(candidate => candidate.id === row.tool_id)
  if (entry) {
    openDetail(entry)
    return
  }
  location.hash = `#tool/${encodeURIComponent(row.tool_id)}`
  void openHash()
}

onMounted(() => {
  void load()
  void loadExceptions()
  void loadPersonalExtras()
})
watch(
  () => view.value ? `${view.value.assignment_id}:${view.value.template_key}` : '',
  () => {
    data.value = null
    direction.value = 'provider'
    selectedAppId.value = ''
    selectedVersionId.value = ''
    selectedToolId.value = ''
    selectedTrendMetric.value = ''
    applicationStatusFilter.value = ''
    expiryFilter.value = 'all'
    channelFilter.value = ''
    resultFilter.value = ''
    operationsStatusFilter.value = 'all'
    operationsDeadlineFilter.value = 'all'
    showTrendTable.value = false
    metricTriggerElement = null
    selectedMetric.value = null
    expandedFailures.value = ''
    exceptions.value = []
    conflicts.value = []
    resetPersonalExtras()
    ledgerOpen.value = false
    ledgerData.value = null
    ledgerTriggerElement = null
    ledgerRuleOpen.value = false
    ledgerRuleLoading.value = false
    ledgerRuleError.value = ''
    ledgerRule.value = null
    ledgerSequence += 1
    ledgerRuleSequence += 1
    void load()
    void loadExceptions()
    void loadPersonalExtras()
  },
)
watch([
  direction,
  periodPreset,
  customFrom,
  customTo,
  applicationStatusFilter,
  expiryFilter,
  channelFilter,
  resultFilter,
  operationsStatusFilter,
  operationsDeadlineFilter,
], () => {
  data.value = null
  selectedTrendMetric.value = ''
  void load()
})
</script>

<template>
  <main class="frame api-dashboard" :class="{ 'with-view-nav': apiViews.length > 1 }">
    <aside v-if="apiViews.length > 1" class="view-sidebar" aria-label="切换驾驶舱">
      <p class="view-sidebar-title">我的驾驶舱</p>
      <button
        v-for="item in apiViews"
        :key="apiViewId(item)"
        type="button"
        :class="{ active: view && apiViewId(item) === apiViewId(view) }"
        :aria-current="view && apiViewId(item) === apiViewId(view) ? 'page' : undefined"
        @click="selectViewOption(item)"
      >
        <component :is="viewIcon(item.template_key)" :size="18"/>
        <span>
          <strong>{{ apiViewLabel(item) }}</strong>
          <small>{{ item.scope_label }} · {{ item.display_name }}</small>
        </span>
        <CheckCircle2 v-if="view && apiViewId(item) === apiViewId(view)" :size="16"/>
      </button>
    </aside>
    <div class="dashboard-content">
    <div class="row page-title">
      <div>
        <h1>{{ view ? apiViewLabel(view) : '驾驶舱' }}</h1>
        <p class="minor" v-if="view">
          {{ view.display_name }} · {{ view.scope_label }}
          <template v-if="data?.role?.display_name && data.role.display_name !== view.display_name"> · {{ data.role.display_name }}</template>
        </p>
      </div>
      <div class="row title-actions">
        <select v-if="supportsPeriod" v-model="periodPreset" aria-label="统计周期">
          <option value="7">近 7 天</option>
          <option value="14">近 14 天</option>
          <option value="30">近 30 天</option>
          <option value="natural_week">本周</option>
          <option value="natural_month">本月</option>
          <option value="natural_quarter">本季度</option>
          <option value="natural_year">本年</option>
          <option value="custom">自定义期间</option>
        </select>
        <template v-if="supportsPeriod && periodPreset === 'custom'">
          <input v-model="customFrom" type="date" aria-label="开始日期" :max="customTo || undefined"/>
          <input v-model="customTo" type="date" aria-label="结束日期" :min="customFrom || undefined"/>
        </template>
        <select
          v-if="templateKey === 'application' && data?.applications?.length"
          :value="selectedAppId"
          aria-label="筛选应用"
          @change="onApplicationSelect"
        >
          <option value="">全部应用</option>
          <option v-for="app in data.applications" :key="app.id" :value="app.id">{{ app.name }}</option>
        </select>
        <template v-if="templateKey === 'application'">
          <select v-model="applicationStatusFilter" aria-label="应用运行状态" @change="selectedAppId = ''">
            <option value="">全部运行状态</option>
            <option value="ACTIVE">生效中</option>
            <option value="PENDING">待批准</option>
            <option value="PAUSED">已暂停</option>
            <option value="REVOKED">已撤销</option>
            <option value="EXPIRED">已到期</option>
          </select>
          <select v-model="expiryFilter" aria-label="授权到期筛选" @change="selectedAppId = ''">
            <option value="all">全部到期状态</option>
            <option value="active">授权有效</option>
            <option value="expiring">7 天内到期</option>
            <option value="expired">已到期</option>
          </select>
          <select v-model="channelFilter" aria-label="请求渠道" @change="selectedAppId = ''">
            <option value="">全部渠道</option>
            <option value="REST">REST</option>
            <option value="MCP">MCP</option>
          </select>
          <select v-model="resultFilter" aria-label="业务结果" @change="selectedAppId = ''">
            <option value="">全部结果</option>
            <option value="success">仅成功</option>
            <option value="failure">仅失败</option>
          </select>
        </template>
        <template v-if="templateKey === 'operations'">
          <select v-model="operationsStatusFilter" aria-label="筛选任务状态">
            <option value="all">全部状态</option>
            <option value="pending">待审核</option>
            <option value="unassigned">待分派</option>
            <option value="overdue">已逾期</option>
            <option value="returned">退回待改</option>
            <option value="transfer">交接</option>
            <option value="missing_maintainer">缺岗</option>
          </select>
          <select v-model="operationsDeadlineFilter" aria-label="筛选时限状态">
            <option value="all">全部时限</option>
            <option value="overdue">已逾期</option>
            <option value="has_due">已设时限</option>
            <option value="no_due">未设时限</option>
          </select>
        </template>
        <select
          v-if="templateKey === 'creator' && creatorTools.length"
          :value="selectedToolId"
          aria-label="筛选作品"
          @change="onToolChange"
        >
          <option value="">全部作品</option>
          <option v-for="tool in creatorTools" :key="tool.tool_id" :value="tool.tool_id">{{ tool.tool_name }}</option>
        </select>
        <select
          v-if="templateKey === 'creator' && data?.versions?.length"
          :value="selectedVersionId"
          aria-label="筛选作品版本"
          @change="onVersionChange"
        >
          <option value="">全部版本</option>
          <option v-for="version in availableVersions" :key="version.id" :value="version.id">
            {{ version.tool_name }} · v{{ version.semver || '—' }}{{ version.state === 'APPROVED' ? '' : `（${version.state === 'RETURNED' ? '已退回' : version.state === 'PENDING' ? '待审核' : '草稿'}）` }}
          </option>
        </select>
        <select
          v-if="showsTrend && trendMetricOptions.length > 1"
          :value="selectedTrendMetric"
          aria-label="趋势指标"
          @change="onTrendMetricChange"
        >
          <option v-for="option in trendMetricOptions" :key="option.key" :value="option.key">{{ option.label }}</option>
        </select>
        <button
          v-if="templateKey === 'personal'"
          type="button"
          class="secondary"
          @click="openLedgerFromEvent($event)"
        >
          本人流水
        </button>
        <button
          v-if="templateKey === 'creator'"
          type="button"
          class="secondary"
          @click="openCreatorLedger($event)"
        >
          本人流水
        </button>
        <button
          v-if="templateKey === 'personal' && apiCanCreate"
          type="button"
          class="primary"
          @click="publish()"
        >
          发布工具
        </button>
        <button type="button" class="row refresh" :disabled="loading" @click="load">
          <RefreshCw :size="15" :class="{ spin: loading }"/>刷新
        </button>
      </div>
    </div>

    <div class="row meta-row">
      <span v-if="data?.scope?.label" class="meta-chip">{{ data.scope.label }}</span>
      <span v-if="periodText" class="meta-chip">统计期：{{ periodText }}</span>
      <span v-if="data?.population" class="meta-chip">口径：{{ typeof data.population === 'string' ? data.population : data.population.label || data.population.key || '—' }}</span>
      <span v-if="data?.breakdown_status && data.breakdown_status !== 'complete'" class="meta-chip warn">构成不完整：{{ data.breakdown_status === 'suppressed' ? '低样本隐藏' : '部分构成不可展示' }}</span>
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
        <article
          v-for="(metric, index) in primaryMetrics"
          :key="metric.key"
          class="metric-card"
          :class="'tone-' + (index % 4)"
          role="button"
          tabindex="0"
          :aria-label="`${metric.label}：打开指标口径说明`"
          @click="openMetric(metric, $event)"
          @keydown.enter.prevent="openMetric(metric, $event)"
          @keydown.space.prevent="openMetric(metric, $event)"
        >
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
          <div v-if="metric.source" class="metric-source" title="指标来源">来源：{{ metric.source }}</div>
        </article>
      </section>

      <div v-if="showsTrend || showsTasks" class="dashboard-columns" :class="{ single: !showsTrend || !showsTasks }">
        <section v-if="showsTrend" class="panel trend-panel">
          <div class="row panel-head">
            <h2><BarChart3 :size="17"/>{{ trendTitle }}</h2>
            <span class="minor">{{ periodText }}</span>
            <button v-if="data.trend?.length" type="button" class="secondary small-toggle" :aria-pressed="showTrendTable" @click="showTrendTable = !showTrendTable">
              {{ showTrendTable ? '查看图表' : '查看数据表' }}
            </button>
          </div>
          <template v-if="data.trend?.length">
            <div v-if="!showTrendTable" class="trend-bars" role="img" :aria-label="`${trendTitle}，共 ${data.trend.length} 天`">
              <button
                v-for="(point, index) in data.trend"
                :key="point.date"
                type="button"
                class="bar-wrap"
                :title="`${point.date}：${trendValue(point)}`"
                :aria-label="`${point.date}：${trendValue(point)}`"
                @click="toast(`${point.date}：${trendValue(point)}`)"
              >
                <span class="bar-value">{{ point.value !== null && point.value > 0 ? point.value : point.value === null ? '—' : '' }}</span>
                <span class="bar-track"><i v-if="point.value !== null && point.value > 0" :style="{ height: `${(point.value / maxTrend) * 100}%` }"/></span>
                <small>{{ showTrendDate(index, data.trend.length) ? point.date.slice(5) : '' }}</small>
              </button>
            </div>
            <div v-else class="table-wrap trend-table-wrap">
              <table>
                <caption>{{ trendTitle }} · 同口径数据表</caption>
                <thead><tr><th>日期</th><th>{{ trendMetric?.label || '数值' }}（{{ trendUnit }}）</th><th v-if="data.trend[0]?.previous !== undefined">上期</th></tr></thead>
                <tbody>
                  <tr v-for="point in data.trend" :key="point.date">
                    <td>{{ point.date }}</td>
                    <td>{{ trendValue(point) }}</td>
                    <td v-if="point.previous !== undefined">{{ point.previous }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </template>
          <div v-else class="empty"><Inbox :size="20"/>当前模板暂无趋势数据</div>
        </section>

        <section v-if="showsTasks" class="panel tasks-panel">
          <div class="row panel-head">
            <h2><ShieldCheck :size="17"/>待办与运营动态</h2>
            <b v-if="data.tasks?.length">
              <template v-if="templateKey === 'operations' && data.operations?.filtered_tasks !== undefined">
                {{ data.operations.filtered_tasks }}/{{ data.operations.total_tasks ?? data.tasks.length }}
              </template>
              <template v-else>{{ data.tasks.length }}</template>
            </b>
          </div>
          <p v-if="templateKey === 'operations' && data.operations" class="minor panel-note">
            <template v-if="hasOperationsFilters">筛选仅作用于任务列表，上方指标保持当前范围全量口径。</template>
            <template v-else>未设受理时限的任务不按逾期 0 处理。</template>
            <template v-if="data.operations.missing_maintainer_data?.count">
              缺岗 {{ data.operations.missing_maintainer_data.count }} 项{{ data.operations.missing_maintainer_data.breakdown_status === 'partial' ? '，明细受权限保护' : '' }}。
            </template>
          </p>
          <div v-if="data.tasks?.length" class="task-list">
            <button v-for="task in data.tasks" :key="task.id" type="button" class="row task-row" @click="handleTask(task)">
              <span class="task-icon"><FileText :size="16"/></span>
              <span class="grow">
                <span class="task-title-line">
                  <strong>{{ task.title }}</strong>
                  <span class="status-chip" :class="{ warn: task.overdue, suppressed: task.read_only }">{{ taskStatusLabel(task) }}</span>
                </span>
                <small>{{ task.summary }}</small>
                <small v-if="taskDeadlineLabel(task) || task.responsible_group || task.responsible_scope" class="task-meta">
                  <template v-if="taskDeadlineLabel(task)">{{ taskDeadlineLabel(task) }}</template>
                  <template v-if="taskDeadlineLabel(task) && (task.responsible_group || task.responsible_scope)"> · </template>
                  <template v-if="task.responsible_group || task.responsible_scope">责任组：{{ task.responsible_group || task.responsible_scope }}</template>
                </small>
              </span>
              <ArrowUpRight :size="15"/>
            </button>
          </div>
          <div v-else class="empty">
            <Inbox :size="20"/>
            <span>{{ templateKey === 'operations' ? operationsEmptyText : templateKey === 'personal' ? '暂无待办。去看看工具集市吧。' : '暂无待办事项' }}</span>
            <button v-if="templateKey === 'personal'" type="button" class="secondary" @click="navigate('工具集市')">去找工具</button>
          </div>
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
              <span class="tool-kind">{{ kindToApiLabel(tool.kind) }}</span>
              <span class="grow"><strong>{{ tool.name }}</strong><small>{{ tool.owner_department?.name || '—' }} · 最近使用 {{ formatTime(tool.last_used_at, data.time_zone) }}</small></span>
              <b>{{ tool.effective_runs }} 次</b>
            </div>
          </div>
          <div v-else class="empty"><Inbox :size="20"/>当前范围暂无工具使用数据</div>
        </section>
      </div>

      <section v-if="templateKey === 'creator' && data.outcome" class="panel outcome-panel">
        <div class="row panel-head"><h2><Sparkles :size="17"/>作品成果</h2><span class="minor">按所选作品 / 版本</span></div>
        <div class="metric-grid outcome-grid">
          <article class="metric-card">
            <span class="metric-title">当前版本有效使用</span>
            <strong class="metric-value">{{ performanceOutcomeValue(data.outcome.performance) }}</strong>
            <small class="metric-hint">{{ data.outcome.performance?.data_status === 'not_connected' ? data.outcome.performance.reason || '未接入可验证使用回传' : data.outcome.performance?.scope === 'version' ? '版本口径' : '作品口径' }}</small>
          </article>
          <article class="metric-card">
            <span class="metric-title">作品全部版本 · 本期净增</span>
            <strong class="metric-value">{{ outcomeValue(data.outcome.tool_contribution) }}</strong>
            <small class="metric-hint">不含个人其他作品 · 在架当前累计 {{ outcomeCurrentValue(data.outcome.tool_contribution) }}</small>
            <small v-if="data.outcome.tool_contribution?.current_reason" class="metric-hint">{{ data.outcome.tool_contribution.current_reason }}</small>
            <button type="button" class="link-button" @click="openCreatorLedger($event)">查看本人流水与冲销依据</button>
          </article>
          <article class="metric-card">
            <span class="metric-title">个人全部作品 · 本期净增</span>
            <strong class="metric-value">{{ outcomeValue(data.outcome.personal_contribution) }}</strong>
            <small class="metric-hint">含冲销后的净和</small>
          </article>
        </div>
        <div v-if="data.outcome.adoption" class="adoption-block">
          <div class="row subhead">
            <h3>版本采用分布 <small>按版本分别统计，不制造版本积分，不展示使用者身份</small></h3>
            <span class="minor">{{ data.outcome.adoption.summary?.total_versions ?? adoptionRows.length }} 个版本</span>
          </div>
          <p v-if="data.outcome.adoption.reason" class="minor panel-note">{{ data.outcome.adoption.reason }}</p>
          <div v-if="adoptionRows.length" class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>作品 / 版本</th>
                  <th>发布状态</th>
                  <th>有效使用</th>
                  <th>使用人数</th>
                  <th>下载</th>
                  <th>外链访问</th>
                  <th>有效评价</th>
                  <th>回传状态</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in adoptionRows" :key="row.version_id">
                  <td>
                    <strong>{{ row.tool_name }}</strong>
                    <small class="block">v{{ row.semver || '—' }}<template v-if="row.is_current"> · 当前版本</template></small>
                  </td>
                  <td>{{ versionStateLabel(row.state) }}</td>
                  <td>{{ row.effective_runs ?? '—' }}</td>
                  <td>{{ row.active_users ?? '—' }}</td>
                  <td>{{ row.downloads ?? '—' }}</td>
                  <td>{{ row.link_opens ?? '—' }}</td>
                  <td>{{ row.review_count ? `${row.rating_avg ?? '—'} 星 / ${row.review_count} 评` : '—' }}</td>
                  <td>
                    <span class="status-chip" :class="{ suppressed: row.data_status !== 'ok' }">{{ adoptionRowStatus(row) }}</span>
                    <small v-if="row.reason" class="block">{{ row.reason }}</small>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-else class="empty compact-empty"><Inbox :size="18"/>{{ data.outcome.adoption.reason || '暂无可展示版本' }}</div>
        </div>
        <div v-if="data.feedback" class="feedback-list">
          <h3>收到的反馈 <small>当前有效评价；历史另列</small></h3>
          <template v-if="(data.feedback.received || data.feedback.items || []).length">
            <button
              v-for="item in (data.feedback.received || data.feedback.items || [])"
              :key="item.id || `${item.version_id}:${item.updated_at}`"
              type="button"
              class="feedback-row"
              @click="openFeedback(item)"
            >
              <strong>{{ item.score ?? '—' }} 星</strong>
              <span>
                {{ item.text || item.reason || '未填写文字反馈' }}
                <small class="block">
                  {{ item.tool_name || item.tool_id || '已隐藏作品' }}
                  · v{{ item.version_semver || item.version_id || '—' }}
                  <template v-if="item.author?.display_name"> · {{ item.author.display_name }}</template>
                  <template v-if="item.read_only"> · 当前维护人：{{ item.maintainer?.display_name || '—' }}（只读）</template>
                </small>
              </span>
              <small>{{ formatTime(item.updated_at, data.time_zone) }}</small>
            </button>
          </template>
          <p v-else class="minor">暂无收到的有效反馈</p>

          <h3>我发出的反馈</h3>
          <template v-if="data.feedback.sent?.length">
            <button
              v-for="item in data.feedback.sent"
              :key="`sent:${item.id}`"
              type="button"
              class="feedback-row"
              @click="openFeedback(item)"
            >
              <strong>{{ item.score ?? '—' }} 星</strong>
              <span>
                {{ item.text || '未填写文字反馈' }}
                <small class="block">{{ item.tool_name || item.tool_id }} · v{{ item.version_semver || item.version_id || '—' }}</small>
              </span>
              <small>{{ formatTime(item.updated_at, data.time_zone) }}</small>
            </button>
          </template>
          <p v-else class="minor">暂无我发出的有效反馈</p>

          <details v-if="data.feedback.history?.length" class="feedback-history">
            <summary>反馈历史（{{ data.feedback.history.length }} 条修订）</summary>
            <div class="table-wrap">
              <table>
                <thead><tr><th>时间</th><th>作品 / 版本</th><th>评分</th><th>状态</th><th>内容</th></tr></thead>
                <tbody>
                  <tr v-for="entry in data.feedback.history" :key="entry.id || `${entry.review_id}:${entry.created_at}`">
                    <td>{{ formatTime(entry.created_at, data.time_zone) }}</td>
                    <td>{{ entry.tool_name || '—' }} · {{ entry.version_id || '—' }}</td>
                    <td>{{ entry.score ?? '—' }} 星</td>
                    <td>{{ entry.state || '—' }}</td>
                    <td>{{ entry.text || '—' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </details>
        </div>
      </section>

      <section v-if="templateKey === 'organization' && (data.flow || data.maintenance)" class="dashboard-columns bottom">
        <section v-if="data.flow" class="panel">
          <div class="row panel-head"><h2><ArrowUpRight :size="17"/>组织流向 · 仅跨部门</h2><span class="minor">{{ data.flow.breakdown_status === 'partial' ? '部分构成不可展示，合计同步隐藏' : data.flow.breakdown_status === 'suppressed' ? '低样本隐藏' : '不含部门内使用' }}</span></div>
          <div v-if="data.flow.rows?.length" class="table-wrap">
            <table><thead><tr><th>提供部门</th><th>使用部门</th><th>类型</th><th>有效使用</th><th>使用人数</th><th>状态</th></tr></thead>
              <tbody><tr v-for="row in data.flow.rows" :key="`${row.provider_department?.id}:${row.consumer_department?.id}`"><td>{{ row.provider_department?.name || '—' }}</td><td>{{ row.consumer_department?.name || '—' }}</td><td>{{ row.cross_department ? '仅跨部门' : '—' }}</td><td>{{ row.value ?? '—' }}</td><td>{{ row.active_users ?? '—' }}</td><td>{{ row.data_status === 'suppressed' ? '低样本隐藏' : '正常' }}</td></tr></tbody>
            </table>
          </div>
          <div v-else class="empty"><Inbox :size="18"/>{{ data.flow.reason || '暂无获准流向数据' }}</div>
          <p v-if="data.flow.reason" class="minor">{{ data.flow.reason }}</p>
        </section>
        <section v-if="data.maintenance" class="panel">
          <div class="row panel-head"><h2><ShieldCheck :size="17"/>维护缺口</h2><span class="minor">{{ data.maintenance.count ?? 0 }} 项 · 未决移交 {{ data.maintenance.pending_transfers ?? 0 }} 项{{ data.maintenance.breakdown_status === 'partial' ? ' · 部分构成不可展示' : '' }}</span></div>
          <div v-if="data.maintenance.items?.length" class="tool-list">
            <div v-for="row in data.maintenance.items" :key="row.tool_id || row.name || 'maintenance-item'" class="tool-row">
              <span class="grow">
                <strong>{{ row.name || '获准作品' }}</strong>
                <small>{{ row.owner_department?.name || '—' }} · {{ row.pending_transfer ? '移交处理中' : '暂无有效维护人' }}</small>
              </span>
              <button type="button" class="secondary small-toggle" @click="openMaintenanceItem(row)">
                {{ row.pending_transfer ? '查看移交' : row.actions?.includes('tools.transfer') ? '打开处理' : '查看' }}
              </button>
            </div>
          </div>
          <div v-else class="empty"><Inbox :size="18"/>{{ data.maintenance.reason || '当前范围没有维护缺口' }}</div>
          <div v-if="data.maintenance.pending_transfer_items?.length" class="pending-transfers">
            <h3>未决移交</h3>
            <button
              v-for="transfer in data.maintenance.pending_transfer_items"
              :key="transfer.id"
              type="button"
              class="tool-row transfer-row"
              @click="openTransfer(transfer.id)"
            >
              <span class="grow">
                <strong>{{ transfer.tool_name || '移交任务' }}</strong>
                <small>{{ transfer.from_department?.name || '—' }} → {{ transfer.to_department?.name || '—' }} · {{ transfer.state === 'PENDING_CONFIRM' ? '待双方确认' : '待独立审批' }}</small>
              </span>
              <span class="status-chip">处理</span>
            </button>
          </div>
          <p v-if="data.maintenance.reason" class="minor">{{ data.maintenance.reason }}</p>
        </section>
      </section>

      <section v-if="templateKey === 'personal' && data.recent_tools" class="panel">
        <div class="row panel-head">
          <h2><Clock3 :size="17"/>最近工具</h2>
          <div class="row panel-tools">
            <span class="minor">成功任务优先 · 下载单列</span>
            <button type="button" class="secondary small-toggle" @click="navigate('工具集市')">去找工具</button>
          </div>
        </div>
        <div v-if="data.recent_tools.length" class="tool-list">
          <button
            v-for="item in data.recent_tools"
            :key="item.tool.id"
            type="button"
            class="recent-row"
            @click="openToolById(item.tool.id)"
          >
            <span class="tool-kind" :class="{ acquired: item.kind === 'acquired' }">
              {{ item.kind === 'acquired' ? '最近获取' : '最近使用' }}
            </span>
            <span class="grow">
              <strong>{{ item.tool.name }}</strong>
              <small>
                {{ item.kind === 'acquired' ? '仅下载获取，不计作成功使用 · ' : '' }}
                {{ item.last_used_at ? formatTime(item.last_used_at, data.time_zone) : formatTime(item.last_acquired_at || item.acquired_at, data.time_zone) }}
              </small>
            </span>
            <span v-if="item.kind !== 'acquired' && item.effective_runs !== null && item.effective_runs !== undefined" class="recent-meta">
              {{ item.effective_runs }} 次
            </span>
            <ArrowUpRight :size="15"/>
          </button>
        </div>
        <div v-else class="empty">
          <Inbox :size="18"/>
          暂无最近工具，去工具集市找工具
          <button type="button" class="secondary" @click="navigate('工具集市')">去找工具</button>
        </div>
      </section>

      <div v-if="templateKey === 'personal'" class="personal-grid">
        <section class="panel personal-panel">
          <div class="row panel-head">
            <h2><Bookmark :size="17"/>我的收藏</h2>
            <button type="button" class="secondary small-toggle" @click="toSpace('我的收藏')">全部收藏</button>
          </div>
          <p v-if="personalErrors.favorites" class="inline-error" role="alert">
            {{ personalErrors.favorites }}
            <button type="button" class="link-button" @click="loadPersonalExtras">重试</button>
          </p>
          <div v-else-if="personalExtrasLoading && !personalFavorites.length" class="inline-loading">
            <LoaderCircle class="spin" :size="15"/>加载收藏…
          </div>
          <div v-else-if="personalFavorites.length" class="personal-list">
            <button
              v-for="tool in personalFavorites.slice(0, 5)"
              :key="tool.id"
              type="button"
              class="personal-row"
              @click="openToolById(tool.id)"
            >
              <span class="tool-kind">{{ kindToApiLabel(tool.kind) }}</span>
              <span class="grow">
                <strong>{{ tool.name }}</strong>
                <small>{{ tool.owner_department?.name || '—' }} · {{ tool.domain?.display_name || '未分类' }}</small>
              </span>
              <ArrowUpRight :size="15"/>
            </button>
          </div>
          <div v-else class="empty compact-empty">
            <Inbox :size="18"/>
            还没有收藏工具
            <button type="button" class="secondary small-toggle" @click="navigate('工具集市')">去找工具</button>
          </div>
          <p v-if="personalFavorites.length > 5" class="minor panel-foot">仅显示最近 5 项，共 {{ personalFavorites.length }} 项收藏。</p>
        </section>

        <section class="panel personal-panel">
          <div class="row panel-head">
            <h2><Bell :size="17"/>更新与提醒</h2>
            <span class="minor">{{ personalUnreadCount ? `${personalUnreadCount} 条未读` : '已全部阅读' }}</span>
          </div>
          <p v-if="personalErrors.notices" class="inline-error" role="alert">
            {{ personalErrors.notices }}
            <button type="button" class="link-button" @click="loadPersonalExtras">重试</button>
          </p>
          <div v-else-if="personalExtrasLoading && !personalNotices.length" class="inline-loading">
            <LoaderCircle class="spin" :size="15"/>加载更新…
          </div>
          <div v-else-if="personalNotices.length" class="personal-list review-notices">
            <button
              v-for="notice in personalNotices.slice(0, 5)"
              :key="notice.id"
              type="button"
              class="personal-row notice-row"
              :class="{ unread: !notice.read_at }"
              @click="openPersonalNotice(notice)"
            >
              <span class="notice-dot" aria-hidden="true"/>
              <span class="grow">
                <strong>{{ noticeTypeLabel(notice.type) }}</strong>
                <small>{{ notice.text }}</small>
                <small>{{ formatTime(notice.created_at, data.time_zone) }}</small>
              </span>
              <ArrowUpRight :size="15"/>
            </button>
          </div>
          <div v-else class="empty compact-empty"><Inbox :size="18"/>暂无更新提醒</div>
          <p v-if="personalNotices.length > 5" class="minor panel-foot">仅显示最近 5 条，共 {{ personalNotices.length }} 条消息。</p>
        </section>

        <section class="panel personal-panel">
          <div class="row panel-head">
            <h2><FileText :size="17"/>投稿与草稿</h2>
            <button v-if="personalDraftItems.length" type="button" class="secondary small-toggle" @click="toSpace('草稿箱')">全部草稿</button>
          </div>
          <p v-if="personalErrors.drafts" class="inline-error" role="alert">
            {{ personalErrors.drafts }}
            <button type="button" class="link-button" @click="loadPersonalExtras">重试</button>
          </p>
          <div v-else-if="personalExtrasLoading && !personalDraftItems.length" class="inline-loading">
            <LoaderCircle class="spin" :size="15"/>加载草稿…
          </div>
          <div v-else-if="personalDraftItems.length" class="personal-list">
            <button
              v-for="draftItem in personalDraftItems.slice(0, 5)"
              :key="draftItem.version_id"
              type="button"
              class="personal-row"
              @click="openPersonalDraft(draftItem)"
            >
              <span class="tool-kind">{{ versionStateLabel(draftItem.state) }}</span>
              <span class="grow">
                <strong>{{ draftItem.name || '未命名工具' }}</strong>
                <small>{{ draftItem.returned_reason || '继续编辑并提交审核' }} · {{ formatTime(draftItem.updated_at, data.time_zone) }}</small>
              </span>
              <ArrowUpRight :size="15"/>
            </button>
          </div>
          <div v-else class="empty compact-empty">
            <Inbox :size="18"/>
            暂无投稿草稿
            <button v-if="apiCanCreate" type="button" class="secondary small-toggle" @click="publish()">继续投稿</button>
          </div>
        </section>
      </div>

      <section v-if="templateKey === 'application' || data.applications?.length" class="panel applications-panel">
        <div class="row panel-head">
          <h2><Sparkles :size="17"/>应用列表</h2>
          <div class="row panel-tools">
            <span class="minor">{{ data.applications_total ?? data.applications?.length ?? 0 }} 个应用{{ hasApplicationFilters ? ' · 已筛选' : '' }}</span>
            <button v-if="hasApplicationFilters" type="button" class="secondary small-toggle" @click="clearApplicationFilters">清除筛选</button>
            <button type="button" class="secondary small-toggle" @click="openApplications">管理应用 / 续期</button>
          </div>
        </div>
        <p v-if="hasApplicationFilters" class="minor panel-note">仅统计当前筛选命中的已批准、未暂停、未撤销且未到期应用；未连接应用不展示请求统计。</p>
        <div v-if="data.applications?.length" class="table-wrap">
          <table>
            <thead><tr><th>应用</th><th>接入 / 到期</th><th>请求量</th><th>成功率</th><th>P95</th><th>失败定位</th><th>授权 / 续期</th></tr></thead>
            <tbody>
              <template v-for="application in data.applications" :key="application.id">
                <tr>
                  <td>
                    <strong>{{ application.name }}</strong>
                    <small class="block">{{ application.department?.name || '—' }}<template v-if="application.purpose"> · {{ application.purpose }}</template></small>
                  </td>
                  <td>
                    <span class="status-chip" :class="{ suppressed: !application.connected || application.status !== 'ACTIVE', warn: application.expiring_soon }">
                      {{ application.status !== 'ACTIVE' ? (applicationStatusLabels[application.status] || application.status) : (application.connected ? '已接入' : '未接入') }}
                    </span>
                    <span v-if="application.expiring_soon" class="status-chip warn">7 天内到期</span>
                    <small class="block">{{ application.connected_reason || applicationExpiryLabel(application) }}</small>
                  </td>
                  <td>
                    <template v-if="!application.connected">—<small class="block">未接入，无请求统计</small></template>
                    <template v-else>
                      <strong>{{ application.request_count ?? 0 }}</strong> 次
                      <small v-if="!application.request_count" class="block">已接入 · 本期无请求样本</small>
                      <small v-else-if="application.channels?.length" class="block">
                        {{ application.channels.map(channel => `${channel.channel} ${channel.request_count}`).join(' · ') }}
                      </small>
                    </template>
                  </td>
                  <td>
                    <template v-if="!application.connected">—</template>
                    <template v-else-if="application.success_rate === null || application.success_rate === undefined">—</template>
                    <template v-else>{{ (application.success_rate * 100).toFixed(1) }}%</template>
                  </td>
                  <td>{{ application.p95_ms === null || application.p95_ms === undefined ? '—' : `${application.p95_ms} ms` }}</td>
                  <td>
                    <template v-if="!application.connected">—</template>
                    <template v-else-if="!application.failure_count">无失败</template>
                    <template v-else>
                      <button type="button" class="secondary small-toggle" :aria-expanded="expandedFailures === application.id" @click="toggleApplicationFailures(application.id)">
                        {{ expandedFailures === application.id ? '收起' : '定位' }} {{ applicationFailureLabel(application) }}
                      </button>
                      <small v-for="summary in (application.failure_summary || []).slice(0, 2)" :key="summary.reason" class="block">
                        {{ summary.reason }} × {{ summary.count }}
                      </small>
                    </template>
                  </td>
                  <td>
                    <strong>{{ applicationExpiryDate(application) }}</strong>
                    <span class="status-chip" :class="{ warn: application.expiring_soon || application.expired, suppressed: !application.connected }">
                      {{ applicationExpiryLabel(application) }}
                    </span>
                    <small v-if="application.renewal_hint" class="block renewal-hint">{{ application.renewal_hint }}</small>
                    <button v-if="application.renewal_hint" type="button" class="link-button" @click="openApplications">申请续期或授权</button>
                    <small v-else-if="application.expired" class="block">请重新申请授权</small>
                  </td>
                </tr>
                <tr v-if="expandedFailures === application.id && application.recent_failures?.length" class="failure-detail-row">
                  <td colspan="7">
                    <div class="failure-detail-list">
                      <div v-for="failure in application.recent_failures" :key="failure.id">
                        <code>{{ failure.method }} {{ failure.path }}</code>
                        <span>{{ formatTime(failure.created_at, data.time_zone) }} · {{ failure.channel }} · HTTP {{ failure.status_code }} · {{ failure.reason }}<template v-if="failure.duration_ms !== undefined"> · {{ failure.duration_ms }} ms</template></span>
                      </div>
                    </div>
                  </td>
                </tr>
              </template>
            </tbody>
          </table>
        </div>
        <div v-else class="empty">
          <Inbox :size="18"/>
          {{ hasApplicationFilters ? '当前筛选条件下没有获准应用' : '当前账号暂无负责的应用' }}
          <button type="button" class="secondary small-toggle" @click="hasApplicationFilters ? clearApplicationFilters() : openApplications()">
            {{ hasApplicationFilters ? '清除筛选' : '前往应用管理' }}
          </button>
        </div>
      </section>

      <section v-if="templateKey === 'platform' && (platformSources.length || data.monitoring || data.platform)" class="panel monitor-panel">
        <div class="row panel-head">
          <h2><Activity :size="17"/>平台监测与数据来源</h2>
          <div class="row panel-tools">
            <span class="minor">采样 {{ formatTime(data.platform?.sampled_at || data.monitoring?.sampled_at || data.as_of, data.time_zone) }}</span>
            <button v-if="data.platform?.audit_access" type="button" class="secondary small-toggle" @click="openAudit">查看操作审计</button>
          </div>
        </div>
        <div v-if="platformSources.length" class="source-grid">
          <article v-for="source in platformSources" :key="source.key" class="source-card">
            <div class="row"><strong>{{ source.label }}</strong><span class="status-chip" :class="{ suppressed: source.status !== 'ok' }">{{ statusLabel(source.status) }}</span></div>
            <b>{{ source.value === null || source.value === undefined ? '—' : source.value }}</b>
            <small>{{ source.reason || (source.value === 0 ? '正常零值' : '来源已接入') }}</small>
            <small v-if="source.sampled_at">采样 {{ formatTime(source.sampled_at, data.time_zone) }}</small>
          </article>
        </div>
        <p v-else class="minor">当前尚未接入平台监测数据源。</p>
        <p v-if="!data.platform?.audit_access" class="minor panel-note">当前任职不含审计查看资格，不展示审计入口。</p>
      </section>

      <section v-if="templateKey === 'platform'" class="panel exceptions-panel">
        <div class="row panel-head">
          <h2><ShieldCheck :size="17"/>待核查使用事件</h2>
          <span class="minor">{{ exceptionsLoading ? '加载中…' : `${exceptions.length} 条待处理${canResolveUsage ? '' : ' · 当前任职只读'}` }}</span>
        </div>
        <p v-if="exceptionsError" class="error-banner" role="alert">{{ exceptionsError }} <button type="button" @click="loadExceptions">重试</button></p>
        <div v-if="exceptions.length" class="table-wrap">
          <table>
            <thead><tr><th>类型</th><th>事件时间</th><th>使用者 / 应用</th><th>工具</th><th>原因</th><th v-if="canResolveUsage">操作</th></tr></thead>
            <tbody>
              <tr v-for="item in exceptions" :key="item.id">
                <td>{{ item.type }}<small class="block">{{ item.channel }}</small></td>
                <td>{{ formatTime(item.occurred_at, data?.time_zone) }}<small class="block">回传 {{ formatTime(item.received_at, data?.time_zone) }}</small></td>
                <td>{{ item.person_id || '—' }}<small class="block">应用 {{ item.app_id || '—' }}</small></td>
                <td>{{ item.tool_id }}<small class="block">{{ item.version_id || '当前版本' }}</small></td>
                <td>{{ item.reason || '待人工核查' }}</td>
                <td v-if="canResolveUsage" class="row exception-actions">
                  <button type="button" class="secondary small-toggle" :disabled="exceptionBusy === item.id" @click="resolveException(item, 'accept')">接受</button>
                  <button type="button" class="secondary small-toggle" :disabled="exceptionBusy === item.id" @click="resolveException(item, 'reject')">拒绝</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else-if="!exceptionsLoading && !exceptionsError" class="empty"><Inbox :size="18"/>当前范围内没有待核查使用事件</div>
        <template v-if="conflicts.length">
          <div class="row panel-head"><h2><ShieldCheck :size="17"/>执行冲突记录</h2><span class="minor">{{ conflicts.length }} 条</span></div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>执行编号</th><th>事件时间</th><th>来源</th><th>工具 / 版本</th><th>原因</th><th>状态</th><th v-if="canResolveUsage">操作</th></tr></thead>
              <tbody>
                <tr v-for="item in conflicts" :key="item.id">
                  <td><code>{{ item.execution_id || '—' }}</code></td>
                  <td>{{ formatTime(item.occurred_at, data.time_zone) }}</td>
                  <td>{{ item.channel || item.app_id || 'REST' }}</td>
                  <td>{{ item.tool_id }}<small class="block">{{ item.version_id || '未指定版本' }}</small></td>
                  <td>{{ item.reason || '回传结果相互矛盾' }}</td>
                  <td>{{ item.status === 'pending_review' ? '待核查' : item.status }}</td>
                  <td v-if="canResolveUsage" class="row exception-actions">
                    <button type="button" class="secondary small-toggle" :disabled="exceptionBusy === item.id" @click="resolveConflict(item, 'accept')">接受</button>
                    <button type="button" class="secondary small-toggle" :disabled="exceptionBusy === item.id" @click="resolveConflict(item, 'reject')">拒绝</button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </template>
      </section>

      <section v-if="data.channels?.length" class="panel applications-panel">
        <div class="row panel-head"><h2><Sparkles :size="17"/>应用请求渠道</h2><span class="minor">{{ data.channels.length }} 个渠道</span></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>通道</th><th>请求数</th><th>成功率</th><th>P95 耗时</th><th>失败数</th></tr></thead>
            <tbody>
              <tr v-for="channel in data.channels" :key="channel.channel">
                <td><strong>{{ channel.channel }}</strong></td>
                <td>{{ channel.request_count }}</td>
                <td>{{ channel.success_rate === null || channel.success_rate === undefined ? '—' : `${(channel.success_rate * 100).toFixed(1)}%` }}</td>
                <td>{{ channel.p95_ms === null || channel.p95_ms === undefined ? '—' : `${channel.p95_ms} ms` }}</td>
                <td>{{ channel.failure_count ?? '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section v-if="visibleCompareRows.length" class="panel compare-panel">
          <div class="row panel-head"><h2><Users :size="17"/>部门对比</h2><span class="minor">{{ visibleCompareRows.length }} 个部门</span></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>部门</th><th>有效使用</th><th>使用人数</th><th>贡献积分</th><th>人均贡献</th><th>样本 / 状态</th></tr></thead>
            <tbody>
              <tr v-for="row in visibleCompareRows" :key="row.department.id">
                <td><strong>{{ row.department.name }}</strong></td>
                <td>{{ row.effective_runs ?? '—' }}</td>
                <td>{{ row.active_users ?? '—' }}</td>
                <td>{{ row.contribution ?? '—' }}</td>
                <td>{{ row.per_capita ?? '—' }}</td>
                <td>
                  <span class="status-chip" :class="{ suppressed: row.data_status !== 'ok' }">{{ row.data_status === 'ok' ? `正常 · 样本 ${row.sample_size ?? '—'}` : '低样本隐藏' }}</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

    </template>

    <div v-else-if="!loading && !error" class="empty"><Inbox :size="22"/>当前账号暂无可用驾驶舱视角</div>
    </div>

    <div
      v-if="selectedMetric"
      class="metric-modal-backdrop"
      @click.self="closeMetric"
      @keydown="handleMetricModalKeydown"
    >
      <section
        ref="metricModalRef"
        class="metric-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="metric-modal-title"
        tabindex="-1"
      >
        <div class="row modal-head">
          <h2 id="metric-modal-title">{{ selectedMetric.label }} · 指标口径</h2>
          <button ref="metricCloseRef" type="button" class="secondary small-toggle" @click="closeMetric">关闭</button>
        </div>
        <div class="modal-value">
          <strong>{{ formatValue(selectedMetric) }}</strong>
          <small>{{ selectedMetric.unit === 'ratio' ? '' : selectedMetric.unit }}</small>
          <span class="status-chip" :class="selectedMetric.data_status">{{ selectedMetric.data_status === 'ok' ? '正常' : selectedMetric.data_status === 'not_connected' ? '未接入' : selectedMetric.data_status === 'not_applicable' ? '不适用' : selectedMetric.data_status === 'suppressed' ? '低样本隐藏' : selectedMetric.data_status }}</span>
        </div>
        <p class="minor">{{ selectedMetric.reason || metricHint(selectedMetric) }}</p>
        <dl class="modal-facts">
          <dt>定义</dt><dd>{{ selectedMetric.definition || '—' }}</dd>
          <dt>来源</dt><dd>{{ selectedMetric.source || '—' }}</dd>
          <dt>去重规则</dt><dd>{{ selectedMetric.deduplication || '—' }}</dd>
          <dt>统计基础</dt><dd>{{ selectedMetric.basis === 'period' ? '期间事件' : '当前快照' }}</dd>
          <template v-if="selectedMetric.numerator !== undefined && selectedMetric.numerator !== null">
            <dt>分子 / 分母</dt><dd>{{ selectedMetric.numerator }} / {{ selectedMetric.denominator ?? '—' }}</dd>
          </template>
          <template v-if="selectedMetric.sample_size !== undefined && selectedMetric.sample_size !== null">
            <dt>样本量</dt><dd>{{ selectedMetric.sample_size }}</dd>
          </template>
          <template v-if="selectedMetric.previous !== undefined && selectedMetric.previous !== null">
            <dt>上一可比周期</dt><dd>{{ selectedMetric.previous }}</dd>
          </template>
          <dt>数据时点</dt><dd>{{ selectedMetric.sampled_at ? formatTime(selectedMetric.sampled_at, data?.time_zone) : `截至 ${asOfText}` }}</dd>
          <dt>范围与周期</dt><dd>{{ data?.scope?.label || '—' }} · {{ periodText || '当前' }}</dd>
        </dl>
        <div v-if="selectedMetric.drill_target" class="modal-actions">
          <button
            type="button"
            class="primary"
            @click="openDrillTarget(selectedMetric.drill_target)"
          >
            {{ drillActionLabel(selectedMetric.drill_target) }}
          </button>
          <span class="minor">
            {{ selectedMetric.drill_target.view === 'statistics'
              ? '将携带当前任职、方向、期间与筛选条件，并由服务端重新校验权限。'
              : selectedMetric.drill_target.view === 'workspace'
                ? '将打开对应个人记录，仍按当前账号权限查询。'
                : '仅展示本人获奖与冲销依据，不展示他人个人账本。' }}
          </span>
        </div>
      </section>
    </div>

    <div
      v-if="ledgerOpen"
      class="metric-modal-backdrop ledger-backdrop"
      @click.self="closeLedger"
      @keydown="handleLedgerKeydown"
    >
      <section
        ref="ledgerModalRef"
        class="metric-modal ledger-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="ledger-modal-title"
        aria-describedby="ledger-modal-context"
        tabindex="-1"
      >
        <div class="row modal-head">
          <h2 id="ledger-modal-title">本人流水 · {{ selectedLedgerToolLabel }}</h2>
          <button ref="ledgerCloseRef" type="button" class="secondary small-toggle" @click="closeLedger">关闭</button>
        </div>
        <p id="ledger-modal-context" class="minor ledger-context">
          {{ ledgerPeriodText }} · 全页净和与分项由服务端按相同条件汇总，不能由当前页相加代替。
        </p>

        <div v-if="ledgerError && !ledgerData" class="error-banner" role="alert">
          {{ ledgerError }}
          <button type="button" class="secondary small-toggle" @click="loadLedger(true)">重试</button>
        </div>
        <div v-else-if="ledgerLoading && !ledgerData" class="empty ledger-loading">
          <LoaderCircle class="spin" :size="20"/>正在加载本人流水…
        </div>

        <template v-else-if="ledgerData">
          <p v-if="ledgerData.data_status && ledgerData.data_status !== 'ok'" class="inline-error" role="status">
            {{ ledgerData.reason || '流水口径当前存在未接入或不可用部分。' }}
          </p>
          <div class="ledger-summary">
            <div class="ledger-net">
              <span>全页净和</span>
              <strong
                :class="{
                  positive: (ledgerTotal || 0) > 0,
                  negative: (ledgerTotal || 0) < 0,
                }"
              >
                {{ formatLedgerValue(ledgerTotal) }}
              </strong>
              <small>
                共 {{ ledgerData.total ?? ledgerItems.length }} 条
                · 规则版本 {{ ledgerData.rule_version || '—' }}
              </small>
            </div>
            <div v-if="ledgerBreakdownRows.length" class="ledger-breakdown">
              <h3>分项净额</h3>
              <div class="ledger-breakdown-list">
                <span v-for="row in ledgerBreakdownRows" :key="row.reason" class="ledger-chip">
                  <span>{{ ledgerReasonLabel(row.reason) }}</span>
                  <b
                    :class="{
                      positive: row.value > 0,
                      negative: row.value < 0,
                    }"
                  >{{ formatLedgerValue(row.value) }}</b>
                </span>
              </div>
            </div>
            <p v-else class="minor ledger-breakdown-empty">所选期间暂无分项记录。</p>
          </div>

          <div v-if="ledgerRuleOpen" class="ledger-rule-box">
            <div class="row ledger-rule-head">
              <strong>积分规则 {{ ledgerRule?.version || ledgerData.rule_version }}</strong>
              <small v-if="ledgerRule?.effective_from">自 {{ ledgerRule.effective_from }} 生效</small>
            </div>
            <div v-if="ledgerRuleLoading" class="inline-loading">
              <LoaderCircle class="spin" :size="15"/>正在加载规则说明…
            </div>
            <p v-else-if="ledgerRuleError" class="inline-error" role="alert">
              {{ ledgerRuleError }}
              <button type="button" class="link-button" @click="toggleLedgerRules">重试</button>
            </p>
            <template v-else-if="ledgerRule">
              <p v-if="ledgerRule.text" class="ledger-rule-text">{{ ledgerRule.text }}</p>
              <ul class="ledger-rule-list">
                <li v-for="rule in ledgerRule.items" :key="rule.reason">
                  <span>
                    <strong>{{ rule.label }}</strong>
                    <small v-if="rule.dedupe">去重：{{ rule.dedupe }}</small>
                    <small v-if="rule.reversal">冲销：{{ rule.reversal }}</small>
                  </span>
                  <b>{{ formatLedgerValue(rule.delta) }}</b>
                </li>
              </ul>
            </template>
          </div>

          <div class="row ledger-section-head">
            <h3>流水明细</h3>
            <small>含正向奖励与冲销；冲销计入动作发生期间</small>
          </div>
          <div v-if="ledgerItems.length" class="ledger-list">
            <article v-for="item in ledgerItems" :key="item.id" class="ledger-row">
              <div class="row ledger-row-head">
                <strong>{{ ledgerReasonLabel(item.reason) }}</strong>
                <b
                  :class="{
                    positive: Number(item.delta || 0) > 0,
                    negative: Number(item.delta || 0) < 0,
                  }"
                >{{ formatLedgerValue(item.delta) }}</b>
              </div>
              <p>{{ ledgerToolName(item) }}</p>
              <div class="ledger-meta">
                <span>{{ formatTime(item.occurred_at, data?.time_zone) }}</span>
                <span>规则版本 {{ item.rule_version || ledgerData.rule_version || '—' }}</span>
              </div>
              <p v-if="ledgerItemReversal(item)" class="ledger-reversal">{{ ledgerItemReversal(item) }}</p>
              <p v-if="ledgerItemReversedBy(item)" class="ledger-reversal">{{ ledgerItemReversedBy(item) }}</p>
            </article>
          </div>
          <div v-else class="empty compact-empty">
            <Inbox :size="18"/>
            所选期间没有本人获奖或冲销流水
          </div>

          <p v-if="ledgerError" class="inline-error" role="alert">
            {{ ledgerError }}
            <button type="button" class="link-button" @click="loadLedger(false)">重试加载更多</button>
          </p>
          <button
            v-if="ledgerData.next_cursor"
            type="button"
            class="secondary ledger-more"
            :disabled="ledgerLoadingMore"
            @click="loadLedger(false)"
          >
            <LoaderCircle v-if="ledgerLoadingMore" class="spin" :size="15"/>
            {{ ledgerLoadingMore ? '正在加载更多…' : `加载更多（已显示 ${ledgerItems.length} / ${ledgerData.total ?? ledgerItems.length}）` }}
          </button>
        </template>

        <div class="row ledger-footer">
          <button
            type="button"
            class="secondary small-toggle"
            :disabled="!ledgerData?.rule_version"
            :aria-expanded="ledgerRuleOpen"
            @click="toggleLedgerRules"
          >
            {{ ledgerRuleOpen ? '收起积分规则' : '查看积分规则' }}
          </button>
          <button type="button" class="primary small-toggle" @click="closeLedger">关闭</button>
        </div>
      </section>
    </div>
  </main>
</template>

<style scoped>
.api-dashboard{max-width:1160px;margin-top:36px;padding-bottom:56px}
.api-dashboard.with-view-nav{display:grid;grid-template-columns:208px minmax(0,1fr);gap:22px;align-items:start;max-width:1240px}
.dashboard-content{min-width:0}
.view-sidebar{position:sticky;top:22px;display:grid;gap:5px;padding:12px;border:1px solid var(--line);border-radius:14px;background:#fff}
.view-sidebar-title{margin:2px 8px 8px;color:var(--muted);font-size:12px;font-weight:650}
.view-sidebar button{display:flex;align-items:center;gap:9px;width:100%;padding:10px 9px;border:0;border-radius:9px;background:transparent;color:#586373;text-align:left;cursor:pointer}
.view-sidebar button:hover{background:#f6f8fa}
.view-sidebar button.active{background:#fff3ea;color:var(--orange)}
.view-sidebar button>span{display:grid;gap:2px;min-width:0;flex:1}
.view-sidebar strong{font-size:13px;color:inherit}.view-sidebar small{font-size:11px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.view-sidebar button.active small{color:inherit;opacity:.78}
.page-title{justify-content:space-between;align-items:flex-end;margin-bottom:16px;gap:16px;flex-wrap:wrap}
.page-title h1{font-size:28px;margin:0 0 6px}.page-title .minor{margin:0;color:var(--muted)}
.title-actions{gap:10px;align-items:center;flex-wrap:wrap}
.title-actions select{height:34px;border:1px solid var(--line);border-radius:9px;padding:0 10px;background:#fff;color:#3f4a5a;font-size:13px}
.refresh{color:var(--muted);gap:6px;cursor:pointer}.refresh:hover{color:var(--orange)}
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
.dashboard-columns{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(0,1fr);gap:16px;margin-bottom:16px;min-width:0}.dashboard-columns.bottom{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}.dashboard-columns>*{min-width:0}
.dashboard-columns.single,.dashboard-columns.bottom.single{grid-template-columns:minmax(0,1fr)}
.panel{border:1px solid var(--line);border-radius:14px;background:#fff;padding:16px 18px;min-height:180px;min-width:0;max-width:100%}
.panel-head{justify-content:space-between;align-items:center;margin-bottom:12px;gap:8px;flex-wrap:wrap}.panel-head h2{display:flex;align-items:center;gap:7px;margin:0;font-size:15px}.panel-head h2 svg{color:var(--orange)}
.panel-tools{gap:8px;align-items:center;flex-wrap:wrap}.panel-note{margin:0 0 10px;line-height:1.6}
.panel-head b{font-size:12px;background:#fff1e5;color:#d96325;padding:2px 8px;border-radius:999px}
.trend-bars{display:flex;align-items:flex-end;gap:4px;min-height:190px;padding-top:6px;overflow-x:auto}
.bar-wrap{flex:1 1 0;min-width:12px;display:grid;grid-template-rows:16px 120px 16px;gap:4px;align-items:end;border:0;background:transparent;padding:0;cursor:pointer;color:inherit;font:inherit}
.bar-wrap:focus-visible{outline:2px solid var(--orange);outline-offset:2px;border-radius:4px}
.bar-value{font-size:10px;color:#7c5a44;text-align:center;overflow:hidden}
.bar-track{height:120px;display:flex;align-items:flex-end;background:#f6f8fa;border-radius:4px;overflow:hidden;width:100%}
.bar-track i{display:block;width:100%;background:linear-gradient(180deg,#ffb68f,var(--orange));border-radius:4px 4px 1px 1px;transition:height .25s ease}
.bar-wrap small{font-size:10px;color:var(--muted);text-align:center;white-space:nowrap;overflow:visible;min-height:12px}
.trend-table-wrap{max-height:280px;overflow:auto}.trend-table-wrap caption{caption-side:top;text-align:left;font-size:12px;color:var(--muted);padding-bottom:6px}
.small-toggle{height:28px;padding:0 10px;font-size:12px;border:1px solid var(--line);border-radius:8px;background:#fff;color:#4b5563;cursor:pointer}
.metric-source{font-size:11px;color:#8a919e;line-height:1.45;border-top:1px dashed #eef0f3;padding-top:6px}
.metric-card{cursor:pointer}.metric-card:focus-visible{outline:2px solid var(--orange);outline-offset:2px}
.metric-modal-backdrop{position:fixed;inset:0;background:#16162266;z-index:60;display:grid;place-items:center;padding:24px}
.metric-modal{width:min(92vw,620px);max-height:82vh;overflow:auto;background:#fff;border-radius:14px;padding:20px 22px;box-shadow:0 24px 80px #0e0f1b40;display:grid;gap:12px}
.modal-head{justify-content:space-between;align-items:center}.modal-head h2{margin:0;font-size:18px}
.modal-value{display:flex;align-items:baseline;gap:6px}.modal-value strong{font-size:30px;color:var(--ink)}.modal-value small{color:var(--muted)}.modal-value .status-chip{margin-left:auto}
.modal-facts{display:grid;grid-template-columns:96px minmax(0,1fr);gap:8px 12px;margin:0;font-size:13px;line-height:1.65}.modal-facts dt{color:#727b89}.modal-facts dd{margin:0;color:#323a47;overflow-wrap:anywhere}
.night .metric-card,.night .metric-modal{background:var(--panel);border-color:var(--line)}.night .metric-modal{color:var(--ink)}.night .modal-facts dd{color:var(--soft)}
.status-chip.warn{background:#fff4e5;color:#9a4b06;margin-left:6px}
.exceptions-panel{margin-bottom:16px}.exception-actions{gap:6px}.block{display:block;margin-top:2px}
.compare-note{margin:0 0 8px}
.task-list,.tool-list,.mix-list{display:grid;gap:8px}
.task-row{width:100%;border:0;background:transparent;text-align:left;padding:9px 8px;border-radius:10px;gap:10px;cursor:pointer;color:#5c6675;align-items:center}
.task-row:hover{background:#f7f8fa}.task-icon{width:30px;height:30px;border-radius:8px;background:#f2f5f9;color:#526580;display:grid;place-items:center;flex:none}
.task-row .grow,.tool-row .grow{display:grid;gap:2px;min-width:0;flex:1}.task-row strong,.tool-row strong{font-size:13px;color:var(--ink);overflow-wrap:anywhere}.task-row small,.tool-row small{font-size:11px;color:var(--muted)}
.task-title-line{display:flex;align-items:flex-start;justify-content:space-between;gap:8px;min-width:0}.task-title-line strong{min-width:0;flex:1}.task-title-line .status-chip{flex:none;margin-top:1px}.task-meta{color:#667085!important}
.mix-row{display:grid;gap:5px}.mix-row .row{justify-content:space-between;font-size:12px;color:#5e6876}.mix-row b{color:var(--ink);font-weight:600}
.mix-track{height:7px;background:#f1f4f7;border-radius:999px;overflow:hidden}.mix-track i{display:block;height:100%;border-radius:999px;background:linear-gradient(90deg,#ffb58d,var(--orange))}
.tool-row{gap:10px;padding:8px 0;border-bottom:1px solid #f2f4f7;align-items:center}.tool-row:last-child{border-bottom:0}
.tool-kind{font-size:11px;padding:3px 7px;border-radius:6px;background:#eef4fb;color:#35577e;flex:none}
.tool-row b{font-size:13px;color:var(--ink);white-space:nowrap}
.compare-panel,.applications-panel,.outcome-panel,.monitor-panel{margin-bottom:16px}
.outcome-grid{grid-template-columns:repeat(3,minmax(0,1fr));margin:0 0 14px}.outcome-grid .metric-card{cursor:default}.outcome-grid .metric-value{font-size:24px}
.adoption-block{margin:4px 0 16px;padding-top:12px;border-top:1px solid #f0f2f5}.adoption-block .subhead{justify-content:space-between;align-items:flex-end;gap:10px;flex-wrap:wrap;margin-bottom:8px}.adoption-block h3{margin:0;font-size:13px}.adoption-block h3 small{font-weight:400;color:var(--muted)}.adoption-block td{vertical-align:top}.compact-empty{padding:18px 10px}
.feedback-list{display:grid;gap:7px}.feedback-list h3{margin:6px 0 0;font-size:13px}.feedback-list h3 small{font-weight:400;color:var(--muted)}
.feedback-row{display:grid;grid-template-columns:54px minmax(0,1fr) auto;gap:10px;align-items:center;width:100%;padding:8px 4px;border:0;border-top:1px solid #f0f2f5;background:transparent;color:inherit;text-align:left;font:inherit;font-size:13px;cursor:pointer;border-radius:6px}
.feedback-row:hover{background:#fafbfc}.feedback-row:focus-visible{outline:2px solid var(--orange);outline-offset:1px}.feedback-row small{color:var(--muted)}
.feedback-history{margin-top:6px;border-top:1px solid #f0f2f5;padding-top:8px}.feedback-history summary{cursor:pointer;font-size:13px;font-weight:600;color:#4b5563}.feedback-history .table-wrap{margin-top:8px}
.pending-transfers{margin-top:12px;padding-top:10px;border-top:1px solid #f0f2f5;display:grid;gap:6px}.pending-transfers h3{margin:0;font-size:13px}
.transfer-row{width:100%;border:0;border-bottom:1px solid #f2f4f7;background:transparent;text-align:left;font:inherit;cursor:pointer;border-radius:8px}.transfer-row:hover{background:#fafbfc}.transfer-row:focus-visible{outline:2px solid var(--orange);outline-offset:1px}
.link-button{border:0;background:transparent;color:var(--orange);padding:2px 0;margin-top:3px;font-size:12px;cursor:pointer;text-align:left}.link-button:hover{text-decoration:underline}
.failure-detail-row td{white-space:normal;background:#fafbfc;padding:10px 12px}.failure-detail-list{display:grid;gap:6px;font-size:12px}.failure-detail-list div{display:flex;gap:10px;flex-wrap:wrap;align-items:center;color:var(--muted)}.failure-detail-list code{color:#334155;overflow-wrap:anywhere}
.renewal-hint{color:#9a4b06!important}
.source-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(185px,1fr));gap:10px}.source-card{display:grid;gap:5px;padding:10px 12px;border:1px solid #edf0f4;border-radius:10px;background:#fafbfc}.source-card .row{justify-content:space-between;gap:8px;align-items:center}.source-card strong{font-size:12px;color:#3f4a5a}.source-card b{font-size:20px;color:var(--ink)}.source-card small{font-size:11px;color:var(--muted);line-height:1.45}
.table-wrap{max-width:100%;min-width:0;overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:9px 10px;border-bottom:1px solid #f0f2f5;white-space:nowrap}th{color:var(--muted);font-weight:600;font-size:12px}td{color:#3f4a5a}
.status-chip{font-size:11px;padding:2px 8px;border-radius:999px;background:#eaf6ee;color:#277444}.status-chip.suppressed{background:#f1f3f6;color:#78818e}
.empty{padding:28px 12px;display:grid;justify-items:center;gap:8px;color:var(--muted);text-align:center}
.error-banner{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 14px;border-radius:10px;background:#fff1ef;color:#9c3424;margin-bottom:14px}
.spin{animation:spin 1s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
.recent-row{width:100%;display:flex;align-items:center;gap:10px;padding:9px 8px;border:0;border-radius:10px;background:transparent;text-align:left;font:inherit;color:#5c6675;cursor:pointer}
.recent-row:hover{background:#f7f8fa}.recent-row:focus-visible{outline:2px solid var(--orange);outline-offset:1px}
.recent-row .grow{display:grid;gap:2px;min-width:0;flex:1}.recent-row strong{font-size:13px;color:var(--ink);overflow-wrap:anywhere}
.recent-row small{font-size:11px;color:var(--muted);line-height:1.45;overflow-wrap:anywhere}.recent-meta{font-size:12px;font-weight:600;color:#4b5563;white-space:nowrap}
.tool-kind.acquired{background:#fff4e5;color:#9a4b06}
.personal-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px;margin-bottom:16px}
.personal-panel{min-width:0;min-height:190px;display:flex;flex-direction:column}
.personal-list{display:grid;gap:4px;min-width:0}
.personal-row{display:flex;align-items:center;gap:9px;width:100%;min-width:0;padding:8px 6px;border:0;border-radius:9px;background:transparent;text-align:left;font:inherit;color:#5c6675;cursor:pointer}
.personal-row:hover{background:#f7f8fa}.personal-row:focus-visible{outline:2px solid var(--orange);outline-offset:1px}
.personal-row .grow{display:grid;gap:2px;min-width:0;flex:1}.personal-row strong{font-size:13px;color:var(--ink);overflow-wrap:anywhere}
.personal-row small{font-size:11px;color:var(--muted);line-height:1.45;overflow-wrap:anywhere}
.notice-dot{width:7px;height:7px;border-radius:50%;background:#d9dee6;flex:none}
.notice-row.unread .notice-dot{background:var(--orange);box-shadow:0 0 0 3px #fff0e5}.notice-row.unread strong{font-weight:700}
.inline-error{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:0 0 8px;padding:8px 10px;border-radius:8px;background:#fff1ef;color:#9c3424;font-size:12px;line-height:1.5;overflow-wrap:anywhere}
.inline-loading{display:flex;align-items:center;gap:6px;padding:8px 2px;color:var(--muted);font-size:12px}
.panel-foot{margin:8px 0 0;font-size:11px}.personal-panel .compact-empty{gap:6px;padding:16px 6px}
.modal-actions{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px;padding-top:12px;border-top:1px solid #eef0f3}
.modal-actions .minor{flex:1 1 220px;line-height:1.55;font-size:12px}
.ledger-backdrop{z-index:70}.ledger-modal{width:min(94vw,760px);max-height:88vh;align-content:start}
.ledger-context{margin:-4px 0 0;line-height:1.55}
.ledger-summary{display:grid;grid-template-columns:minmax(180px,220px) minmax(0,1fr);gap:14px;padding:12px;border:1px solid var(--line);border-radius:12px;background:#fafbfc;min-width:0}
.ledger-net{display:grid;gap:3px;align-content:start}.ledger-net>span{font-size:12px;color:var(--muted)}
.ledger-net>strong{font-size:28px;line-height:1.15;color:var(--ink)}.positive{color:#217a4b!important}.negative{color:#b23b2f!important}
.ledger-net small{font-size:11px;line-height:1.5;overflow-wrap:anywhere}
.ledger-breakdown{display:grid;gap:6px;min-width:0}.ledger-breakdown h3{font-size:12px;color:#566171;margin:0}
.ledger-breakdown-list{display:flex;flex-wrap:wrap;gap:6px;min-width:0}
.ledger-chip{display:inline-flex;align-items:center;gap:7px;max-width:100%;padding:5px 8px;border:1px solid #e8edf2;border-radius:8px;background:#fff;font-size:12px}
.ledger-chip>span{color:#667182;overflow-wrap:anywhere}.ledger-chip>b{font-weight:650;white-space:nowrap}
.ledger-breakdown-empty{grid-column:2;align-self:center}
.ledger-rule-box{display:grid;gap:8px;padding:12px;border:1px solid #f0dccd;border-radius:11px;background:#fff9f4;font-size:12px}
.ledger-rule-head{justify-content:space-between;gap:8px;flex-wrap:wrap}.ledger-rule-head strong{font-size:13px;color:#553a2b}.ledger-rule-head small{font-size:11px;color:#8a6651}
.ledger-rule-text{margin:0;color:#5b4a40;line-height:1.65}
.ledger-rule-list{display:grid;gap:0;margin:0;padding:0;list-style:none}
.ledger-rule-list li{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;padding:7px 0;border-top:1px solid #f0e2d8}
.ledger-rule-list li>span{display:grid;gap:2px;min-width:0}.ledger-rule-list strong{font-size:12px;color:#4a392e}
.ledger-rule-list small{font-size:11px;color:#80695a;line-height:1.45}.ledger-rule-list b{white-space:nowrap;color:#8f3f12}
.ledger-section-head{justify-content:space-between;align-items:baseline;gap:8px;flex-wrap:wrap;margin:2px 0 0}
.ledger-section-head h3{margin:0;font-size:14px}.ledger-section-head small{font-size:11px;line-height:1.5}
.ledger-list{display:grid;gap:8px}.ledger-more{width:100%;gap:7px}
.ledger-row{display:grid;gap:5px;min-width:0;padding:10px 12px;border:1px solid #edf0f4;border-radius:10px}
.ledger-row-head{justify-content:space-between;align-items:center;gap:10px}.ledger-row-head strong{font-size:13px;color:var(--ink);overflow-wrap:anywhere}
.ledger-row-head b{font-size:15px;white-space:nowrap}.ledger-row>p{margin:0;font-size:12px;color:#566171;overflow-wrap:anywhere}
.ledger-meta{display:flex;flex-wrap:wrap;align-items:center;gap:4px 10px;color:var(--muted);font-size:11px}
.ledger-row .ledger-reversal{padding:5px 7px;border-radius:6px;background:#fff6ec;color:#9a4b06;line-height:1.45}
.ledger-loading{min-height:150px}.ledger-footer{justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;padding-top:4px}
.ledger-footer .small-toggle{height:34px;padding:0 14px}
.night .recent-row:hover,.night .personal-row:hover{background:#252c39}.night .recent-row strong,.night .personal-row strong{color:var(--ink)}
.night .tool-kind.acquired{background:#473221;color:#ffc28f}.night .notice-row.unread .notice-dot{box-shadow:0 0 0 3px #3b2b22}
.night .inline-error{background:#442320;color:#ffb4a7}.night .ledger-summary{background:var(--inset);border-color:var(--line)}
.night .ledger-chip{background:var(--raised);border-color:var(--line);color:var(--soft)}
.night .ledger-rule-box{background:#2d241e;border-color:#584335}.night .ledger-rule-head strong,.night .ledger-rule-list strong{color:#f1dfcf}
.night .ledger-rule-head small,.night .ledger-rule-text,.night .ledger-rule-list small{color:#c9b4a3}.night .ledger-rule-list li{border-color:#4c3b30}
.night .ledger-row{border-color:var(--line)}.night .ledger-row>p{color:var(--soft)}.night .ledger-row .ledger-reversal{background:#3a2a1d;color:#ffc28f}
.night .positive{color:#67dca8!important}.night .negative{color:#ff907d!important}
@media(min-width:1180px){.metric-grid{grid-template-columns:repeat(6,minmax(0,1fr))}}
@media(max-width:960px){.personal-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:700px){.metric-grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.outcome-grid,.personal-grid{grid-template-columns:1fr}.ledger-summary{grid-template-columns:1fr}.ledger-breakdown-empty{grid-column:auto}.metric-modal-backdrop{padding:12px}.ledger-modal{width:100%;max-height:92vh}}
@media(max-width:420px){.metric-grid{grid-template-columns:1fr}}
@media(max-width:360px){.ledger-row-head{align-items:flex-start}.personal-row{gap:7px}.metric-modal{padding:16px}.ledger-footer .small-toggle{flex:1 1 auto}}
@media(max-width:960px){.api-dashboard.with-view-nav{grid-template-columns:1fr;gap:14px}.view-sidebar{position:static;grid-template-columns:repeat(auto-fit,minmax(160px,1fr))}.view-sidebar-title{display:none}}
.night .source-card{background:#232a36;border-color:var(--line)}
@media(max-width:860px){.dashboard-columns,.dashboard-columns.bottom{grid-template-columns:minmax(0,1fr)}.api-dashboard{margin-top:20px}.page-title h1{font-size:22px}.direction-switch{margin-left:0}.feedback-row{grid-template-columns:48px minmax(0,1fr)}.feedback-row>small:last-child{grid-column:2}}
.night .view-sidebar{background:var(--panel);border-color:var(--line)}.night .view-sidebar button{color:var(--soft)}.night .view-sidebar button:hover{background:#252c39}.night .view-sidebar button.active{background:#ff8c3817;color:var(--orange)}
</style>
