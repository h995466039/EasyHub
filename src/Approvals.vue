<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { Check, Inbox, LoaderCircle, RefreshCw, ShieldCheck, X } from 'lucide-vue-next'
import {
  apiActiveView,
  apiReviewContexts,
  loadApi,
  pendingApprovalId,
  replaceHash,
  toast,
} from './store'
import { decideApproval, getApproval, listApprovals } from './api/client'
import type { ApiApproval, ApiApprovalDetail, ApiCheckSummary, ApiContext } from './api/types'
import { extraFields } from './model'
import {
  displayVersionChange,
  formatAudienceSummary,
  kindFromApi,
  MANIFEST_KEYS,
  manifestFromApi,
  transferAudienceView,
} from './publishApi'

const items = ref<ApiApproval[]>([])
const loading = ref(false)
const error = ref('')
const selected = ref<ApiApprovalDetail | null>(null)
const detailLoading = ref(false)
const reason = ref('')
const busy = ref(false)
const rejecting = ref(false)
const selectedAssignmentId = ref('')
const queueState = ref<'OPEN' | 'UNASSIGNED'>('OPEN')
const nextCursor = ref<string | null>(null)
const loadingMore = ref(false)
const totalCount = ref<number | null>(null)
const detailSection = ref<HTMLElement | null>(null)
const detailHeading = ref<HTMLElement | null>(null)
let listSequence = 0
let detailSequence = 0

const contexts = computed<ApiContext[]>(() => apiReviewContexts.value)
const selectedContext = computed(
  () => contexts.value.find(item => item.assignment_id === selectedAssignmentId.value) || null,
)
const selectedChanges = computed(() => (selected.value?.changes || []).map(change => ({
  ...change,
  ...displayVersionChange(change),
})))
const selectedTransferAudience = computed(() => transferAudienceView(
  selected.value?.transfer || {},
))

function syncAssignment(preferred?: string) {
  const available = contexts.value
  if (!available.length) {
    selectedAssignmentId.value = ''
    return
  }
  const activeAssignment = apiActiveView.value?.assignment_id
  const next =
    (preferred && available.find(item => item.assignment_id === preferred)?.assignment_id)
    || (activeAssignment && available.find(item => item.assignment_id === activeAssignment)?.assignment_id)
    || available.find(item => item.assignment_id === selectedAssignmentId.value)?.assignment_id
    || available[0].assignment_id
  selectedAssignmentId.value = next
}

async function refresh(reset = true) {
  const sequence = ++listSequence
  const assignment = selectedAssignmentId.value
  if (!assignment) {
    items.value = []
    nextCursor.value = null
    error.value = ''
    loading.value = false
    closeDetail()
    return
  }
  if (reset) {
    loading.value = true
    nextCursor.value = null
    totalCount.value = null
  } else {
    loadingMore.value = true
  }
  error.value = ''
  try {
    const page = await listApprovals(assignment, queueState.value, reset ? undefined : nextCursor.value || undefined)
    if (sequence !== listSequence) return
    items.value = reset ? (page.items || []) : [...items.value, ...(page.items || [])]
    nextCursor.value = page.next_cursor || null
    totalCount.value = typeof page.total === 'number' ? page.total : null
    if (reset && selected.value && !items.value.some(item => item.id === selected.value?.id)) {
      closeDetail()
    }
    if (reset && pendingApprovalId.value) {
      const targetId = pendingApprovalId.value
      let target = items.value.find(item => item.id === targetId)
      if (!target && queueState.value === 'OPEN') {
        const alternate = await listApprovals(assignment, 'UNASSIGNED')
        if (sequence !== listSequence) return
        target = (alternate.items || []).find(item => item.id === targetId)
        if (target) {
          queueState.value = 'UNASSIGNED'
          items.value = alternate.items || []
          nextCursor.value = alternate.next_cursor || null
          totalCount.value = typeof alternate.total === 'number' ? alternate.total : null
        }
      }
      pendingApprovalId.value = ''
      if (target) await open(target)
    }
  } catch (err) {
    if (sequence !== listSequence) return
    error.value = err instanceof Error ? err.message : '待审核列表加载失败'
  } finally {
    if (sequence === listSequence) {
      loading.value = false
      loadingMore.value = false
    }
  }
}

async function loadMore() {
  if (!nextCursor.value || loadingMore.value) return
  await refresh(false)
}

function changeQueueState(next: 'OPEN' | 'UNASSIGNED') {
  if (queueState.value === next) return
  queueState.value = next
  items.value = []
  nextCursor.value = null
  closeDetail()
  void refresh(true)
}

async function open(approval: ApiApproval) {
  const sequence = ++detailSequence
  const assignment = selectedAssignmentId.value
  if (!assignment) {
    selected.value = null
    detailLoading.value = false
    return
  }
  detailLoading.value = true
  selected.value = null
  rejecting.value = false
  reason.value = ''
  try {
    const detail = await getApproval(approval.id, assignment)
    if (sequence !== detailSequence) return
    selected.value = detail
    replaceHash(`#approval/${encodeURIComponent(detail.id)}`)
    await nextTick()
    detailSection.value?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
    detailHeading.value?.focus({ preventScroll: true })
  } catch (err) {
    if (sequence !== detailSequence) return
    toast(err instanceof Error ? err.message : '审批详情加载失败')
  } finally {
    if (sequence === detailSequence) detailLoading.value = false
  }
}

function closeDetail() {
  detailSequence++
  detailLoading.value = false
  selected.value = null
  reason.value = ''
  rejecting.value = false
  if (location.hash.startsWith('#approval/')) replaceHash('')
}

async function decide(decision: 'approve' | 'return') {
  const detail = selected.value
  const assignment = selectedAssignmentId.value
  if (!detail || !assignment || busy.value) return
  if (decision === 'return' && !reason.value.trim()) {
    rejecting.value = true
    toast('退回时必须填写原因')
    return
  }
  const etag = detail.etag
  if (!etag) { toast('审批版本信息缺失，请刷新后重试'); return }
  busy.value = true
  try {
    const result = await decideApproval(detail.id, assignment, etag, decision, reason.value)
    toast(
      decision === 'approve'
        ? (detail.subject_type === 'TRANSFER' ? '移交审批已通过' : '已通过并上架')
        : (detail.subject_type === 'TRANSFER' ? '已退回移交申请' : '已退回修改'),
    )
    closeDetail()
    await refresh()
    await loadApi()
    return result
  } catch (err) {
    const message = err instanceof Error ? err.message : '审批操作失败'
    toast(message)
    if (err && typeof err === 'object' && 'status' in err && [409, 412].includes(Number((err as { status?: number }).status))) {
      // Another reviewer won or the task changed: reload latest truth.
      closeDetail()
      await refresh()
    }
  } finally {
    busy.value = false
  }
}

function audienceText(detail: ApiApprovalDetail) {
  const audience = detail.declaration?.audience
    || detail.transfer?.proposed_audience
    || detail.transfer?.audience
  if (!audience) return '—'
  return formatAudienceSummary(audience)
}

const manifestLabels: Record<string, string> = {
  environment: '适用环境',
  data_access: '数据访问声明',
  access: '数据访问声明',
  platform: '支持平台',
  entrypoint: '使用入口',
  runtime: '运行环境',
  dependencies: '依赖项',
  change_scope: '变更范围',
  transport: '连接方式',
  authorization: '所需授权',
  data_scope: '数据范围',
  client: '适配客户端',
  input_example: '输入示例',
  output_example: '输出示例',
}

function manifestRows(detail: ApiApprovalDetail) {
  const kind = kindFromApi(detail.declaration?.kind || detail.tool?.kind)
  const source = detail.declaration?.manifest || {}
  const manifest = manifestFromApi(kind, source)
  const rows = [
    { label: '适用环境', value: manifest.environment },
    { label: '数据访问声明', value: manifest.access },
    ...extraFields[kind].map((label, index) => ({ label, value: manifest.fields[index] })),
  ]
  const covered = new Set(['environment', 'data_access', 'access', ...MANIFEST_KEYS[kind]])
  for (const [key, value] of Object.entries(source)) {
    if (covered.has(key) || !value || value === '—') continue
    rows.push({ label: manifestLabels[key] || key, value: String(value) })
  }
  return rows.filter(row => row.value && row.value !== '—')
}

function checkText(summary?: ApiCheckSummary | null, fallbackState?: string) {
  if (summary) {
    const level = summary.level === 'CONTENT' ? '内容检查' : '基础格式检查'
    if (summary.state === 'PASSED') {
      return summary.level === 'CONTENT' ? '内容检查通过' : '基础格式检查通过，未做内容扫描'
    }
    if (summary.state === 'PENDING') return `${level}中`
    if (summary.state === 'FAILED') return `${level}未通过`
    if (summary.state === 'TIMEOUT') return `${level}超时，可重试`
    if (summary.state === 'NOT_CONNECTED') return '尚未接入内容检查'
  }
  if (fallbackState === 'PASSED') return '基础格式检查通过，未做内容扫描'
  if (fallbackState === 'PENDING') return '检查中'
  if (fallbackState === 'FAILED') return '检查未通过'
  return fallbackState || '待检查'
}

function formatDate(value?: string) {
  if (!value) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN')
}

onMounted(async () => {
  syncAssignment()
  await refresh()
})
watch(
  () => contexts.value.map(item => item.assignment_id).join(','),
  () => syncAssignment(),
)
watch(
  () => apiActiveView.value?.assignment_id,
  assignment => {
    if (assignment && contexts.value.some(item => item.assignment_id === assignment)) {
      selectedAssignmentId.value = assignment
    }
  },
)
watch(selectedAssignmentId, () => {
  items.value = []
  nextCursor.value = null
  error.value = ''
  closeDetail()
  void refresh(true)
})
</script>

<template>
  <main class="frame workspace approvals">
    <div class="row page-title">
      <div>
        <h1>审核中心</h1>
        <p v-if="selectedContext" class="minor assignment-line">
          正在以 <strong>{{ selectedContext.display_name }} · {{ selectedContext.scope_label }}</strong> 办理
        </p>
      </div>
      <button class="row refresh" type="button" :disabled="loading" @click="refresh(true)">
        <RefreshCw :size="16" :class="{ spin: loading }"/>刷新
      </button>
    </div>

    <div v-if="contexts.length > 1" class="row context-bar" aria-label="选择办理任职">
      <span class="minor">办理任职</span>
      <button
        v-for="context in contexts"
        :key="context.assignment_id"
        type="button"
        class="context-pill"
        :class="{ active: context.assignment_id === selectedAssignmentId }"
        :aria-pressed="context.assignment_id === selectedAssignmentId"
        @click="selectedAssignmentId = context.assignment_id"
      >
        {{ context.display_name }} · {{ context.scope_label }}
      </button>
    </div>

    <div class="row queue-tabs" role="tablist" aria-label="审核队列">
      <button type="button" role="tab" :aria-selected="queueState === 'OPEN'" :class="{ active: queueState === 'OPEN' }" @click="changeQueueState('OPEN')">待我处理</button>
      <button type="button" role="tab" :aria-selected="queueState === 'UNASSIGNED'" :class="{ active: queueState === 'UNASSIGNED' }" @click="changeQueueState('UNASSIGNED')">待分派（辖区内）</button>
      <span v-if="totalCount !== null" class="minor">共 {{ totalCount }} 项</span>
    </div>

    <div v-if="error" class="error-banner" role="alert">
      <span>{{ error }}</span>
      <button type="button" @click="refresh(true)">重试</button>
    </div>

    <div v-if="loading && !items.length && !error" class="empty"><LoaderCircle class="spin" :size="20"/>正在加载待审核任务…</div>

    <div v-else class="approval-layout">
      <section class="queue">
        <button
          v-for="item in items"
          :key="item.id"
          type="button"
          class="row record"
          :class="{ active: selected?.id === item.id }"
          @click="open(item)"
        >
          <ShieldCheck :size="20"/>
          <span class="grow">
            <strong>
              {{ item.tool?.name || '未命名工具' }}
              <small v-if="item.version?.semver">v{{ item.version.semver }}</small>
              <small v-if="item.subject_type === 'TRANSFER'">归属移交</small>
            </strong>
            <small>{{ item.submitted_by?.display_name || '员工' }} 提交 · {{ item.scope?.label || '—' }} · {{ formatDate(item.submitted_at) }}</small>
          </span>
          <span class="accent">{{ item.state === 'UNASSIGNED' ? '待分派' : '去审核' }}</span>
        </button>

        <div v-if="!items.length && !error && !loading" class="empty">
          <Inbox/>
          <h3>{{ queueState === 'UNASSIGNED' ? '辖区内没有待分派任务' : '没有待你审核的任务' }}</h3>
          <p class="minor">仅显示当前办理任职范围内、由其他同事提交且你无需回避的队列项。</p>
        </div>
        <div v-if="nextCursor" class="load-more-wrap">
          <button type="button" class="secondary" :disabled="loadingMore" @click="loadMore">
            <LoaderCircle v-if="loadingMore" class="spin" :size="15"/>{{ loadingMore ? '正在加载…' : '加载更多' }}
          </button>
        </div>
      </section>

      <section
        v-if="selected || detailLoading"
        ref="detailSection"
        class="approval-detail"
        aria-live="polite"
      >
        <div v-if="detailLoading" class="empty"><LoaderCircle class="spin" :size="20"/>正在加载审批详情…</div>
        <template v-else-if="selected">
          <div class="row detail-head">
            <h2 ref="detailHeading" tabindex="-1">{{ selected.tool?.name || selected.declaration?.name || '审批详情' }}</h2>
            <button type="button" class="icon-btn" aria-label="关闭审批详情" @click="closeDetail"><X :size="18"/></button>
          </div>
          <div class="meta">
            <span>办理任职：{{ selected.review_assignment?.display_name || selectedContext?.display_name }} · {{ selected.review_assignment?.scope_label || selected.scope?.label || '—' }}</span>
            <span v-if="selected.subject_type !== 'TRANSFER'">申报版本：v{{ selected.declaration?.semver || selected.version?.semver || '—' }}</span>
            <span v-if="selected.current_version">当前在架：v{{ selected.current_version.semver || '—' }}</span>
            <span>提交人：{{ selected.submitted_by?.display_name || '—' }}</span>
            <span>提交时间：{{ formatDate(selected.submitted_at) }}</span>
            <span>审核范围：{{ selected.scope?.label || '—' }}</span>
            <span>{{ selected.subject_type === 'TRANSFER' ? '拟共享范围' : '可见范围' }}：{{ audienceText(selected) }}</span>
          </div>
          <p v-if="selected.declaration?.summary" class="summary">{{ selected.declaration.summary }}</p>
          <dl class="properties">
            <template v-if="selected.declaration">
              <dt>接入说明</dt>
              <dd>{{ selected.declaration.instructions || '—' }}</dd>
              <template v-if="selected.declaration.change_note">
                <dt>更新说明</dt><dd>{{ selected.declaration.change_note }}</dd>
              </template>
              <dt>来源</dt>
              <dd v-if="selected.declaration.source?.type === 'URL'">
                外部链接：{{ selected.declaration.source.https_url || '—' }}
              </dd>
              <dd v-else-if="selected.declaration.source?.artifact">
                {{ selected.declaration.source.artifact.filename }}
                （{{ selected.declaration.source.artifact.size_bytes }} 字节 ·
                {{ checkText(selected.declaration.source.artifact.check_summary || selected.declaration.check_summary, selected.declaration.source.artifact.check_state) }}）
              </dd>
              <dd v-else>—</dd>
              <template v-for="row in manifestRows(selected)" :key="row.label">
                <dt>{{ row.label }}</dt><dd>{{ row.value }}</dd>
              </template>
            </template>
            <template v-else-if="selected.transfer">
              <dt>任务类型</dt><dd>工具归属移交</dd>
              <dt>原部门</dt><dd>{{ selected.transfer.from_department?.name || '—' }}</dd>
              <dt>接收部门</dt><dd>{{ selected.transfer.to_department?.name || '—' }}</dd>
              <template v-if="selected.transfer.to_maintainer">
                <dt>接收维护人</dt>
                <dd>{{ selected.transfer.to_maintainer.display_name || selected.transfer.to_maintainer.name || '—' }}</dd>
              </template>
              <dt>当前共享范围</dt><dd>{{ selectedTransferAudience.current }}</dd>
              <dt>拟共享范围</dt><dd>{{ selectedTransferAudience.proposed }}</dd>
              <dt>读者变化</dt>
              <dd>
                <span>{{ selectedTransferAudience.readerChanges.summary }}</span>
                <div
                  v-if="selectedTransferAudience.readerChanges.listsAvailable"
                  class="reader-change-grid"
                >
                  <div><b>新增读者</b><span>{{ selectedTransferAudience.readerChanges.added.join('、') || '无' }}</span></div>
                  <div><b>失去读者</b><span>{{ selectedTransferAudience.readerChanges.removed.join('、') || '无' }}</span></div>
                  <div><b>保留读者</b><span>{{ selectedTransferAudience.readerChanges.retained.join('、') || '无' }}</span></div>
                </div>
              </dd>
              <dt>移交说明</dt><dd>{{ selected.transfer.reason || '—' }}</dd>
            </template>
          </dl>
          <div v-if="selected.changes?.length" class="changes">
            <strong>与当前在架版差异</strong>
            <ul>
              <li v-for="change in selectedChanges" :key="change.field">
                {{ change.label || change.field }}：{{ change.before }} → {{ change.after }}
              </li>
            </ul>
          </div>
          <div v-if="selected.state === 'UNASSIGNED'" class="unassigned-note" role="status">
            该任务处于待分派状态：辖区内暂无可用审核人，由运营责任组处理分派；当前任职不能直接作出决定。
          </div>
          <form v-else-if="selected.state === 'OPEN'" @submit.prevent="decide('approve')">
            <textarea v-model="reason" rows="2" maxlength="500" placeholder="退回原因（退回修改时必填，通过时选填）" aria-label="审批意见"/>
            <div class="row form-actions">
              <button v-if="!rejecting" type="button" class="secondary" :disabled="busy" @click="rejecting = true">退回修改</button>
              <template v-else>
                <button type="button" class="secondary" @click="rejecting = false">取消退回</button>
                <button type="button" class="primary danger" :disabled="busy || !reason.trim()" @click="decide('return')">确认退回</button>
              </template>
              <button type="submit" class="primary" :disabled="busy || rejecting">
                <LoaderCircle v-if="busy" class="spin" :size="15"/><Check v-else :size="16"/>
                {{ selected.subject_type === 'TRANSFER' ? '通过移交' : '通过并上架' }}
              </button>
            </div>
          </form>
          <p v-else class="minor">该审批任务已有终态：{{ selected.state === 'APPROVED' ? '已通过' : '已退回' }}，不能重复决定。</p>
        </template>
      </section>
    </div>
  </main>
</template>

<style scoped>
.approvals{max-width:1180px;margin-top:40px;padding-bottom:40px}
.page-title{gap:16px;margin-bottom:16px;align-items:flex-start}
.page-title h1{font-size:26px;margin:0 0 4px}
.assignment-line{margin:0;color:var(--muted);font-size:13px}
.refresh{margin-left:auto;color:var(--muted);gap:6px}.refresh:hover{color:var(--orange)}
.context-bar{gap:8px;flex-wrap:wrap;margin-bottom:14px;align-items:center}
.context-pill{padding:7px 12px;border-radius:999px;border:1px solid var(--line);background:#fff;color:#525c6a;cursor:pointer;font-size:12px}
.context-pill.active{background:#fff3ea;border-color:#f3c7ac;color:var(--orange);font-weight:650}
.queue-tabs{gap:8px;align-items:center;margin-bottom:14px;flex-wrap:wrap}.queue-tabs button{padding:7px 12px;border-radius:999px;border:1px solid var(--line);background:#fff;color:#525c6a;font-size:12px}.queue-tabs button.active{background:#fff3ea;border-color:#f3c7ac;color:var(--orange);font-weight:650}
.load-more-wrap{display:flex;justify-content:center;padding:14px 0}.unassigned-note{padding:12px 14px;border-radius:8px;background:#fff7ed;color:#9a3412;font-size:13px;line-height:1.7}
.approval-layout{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:18px;align-items:start}
.queue{min-width:0}
.record{padding:17px 14px;width:100%;gap:14px;border-bottom:1px solid var(--line);text-align:left;color:#646b79;align-items:center}
.record:hover,.record.active{background:#fff}.record.active{outline:1px solid #f4c9ae;border-radius:10px}
.record svg{color:var(--orange);flex:none}
.grow{flex:1;display:grid;gap:5px;overflow-wrap:anywhere;min-width:0}.grow strong{color:var(--ink);font-size:15px}.grow small{color:var(--muted);font-size:12px;font-weight:400}
.empty{padding:42px 0;text-align:center;color:var(--muted);display:grid;justify-items:center;gap:10px}
.error-banner{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 14px;border-radius:10px;background:#fff1ef;color:#9c3424;margin-bottom:16px}
.approval-detail{padding:20px;border:1px solid var(--line);border-radius:14px;background:#fff;position:sticky;top:16px}
.detail-head{justify-content:space-between;align-items:center;gap:10px}.detail-head h2{margin:0;font-size:20px;outline:none}
.meta{display:flex;flex-wrap:wrap;gap:8px 16px;color:var(--muted);font-size:12px;margin:12px 0}
.summary{line-height:1.8;color:#545b68;white-space:pre-line}
.properties{margin:14px 0;display:grid;grid-template-columns:94px minmax(0,1fr);background:#f7f8fa;padding:14px 16px;border-radius:8px;gap:9px 14px;font-size:13px;line-height:1.6}
.properties dt{color:#717986}.properties dd{margin:0;color:#343c4a;white-space:pre-line;overflow-wrap:anywhere}
.changes{margin:12px 0;padding:12px 14px;border-radius:8px;background:#fff7f1;color:#6d3c1d;font-size:13px}
.changes ul{margin:6px 0 0;padding-left:18px;line-height:1.7}
.reader-change-grid{display:grid;gap:5px;margin-top:6px}.reader-change-grid div{display:grid;grid-template-columns:68px minmax(0,1fr);gap:6px}.reader-change-grid b{font-weight:600}
form{display:grid;gap:12px;margin-top:16px}textarea{width:100%;border:1px solid #dfe3ea;border-radius:9px;padding:10px 12px;font:inherit;box-sizing:border-box;resize:vertical}
.form-actions{justify-content:flex-end;gap:10px;flex-wrap:wrap}.danger{background:#c94730 !important}
.spin{animation:spin 1s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
@media(max-width:900px){.approval-layout{grid-template-columns:minmax(0,1fr)}.approval-detail{position:static;order:-1}}
@media(max-width:680px){.approvals{margin-top:19px}.page-title h1{font-size:22px}.record{gap:10px;padding:14px 0}.grow strong{font-size:14px}.grow small{font-size:12px}.approval-detail{padding:14px}.form-actions{position:sticky;bottom:0;background:#fff;padding:10px 0;z-index:2}}
</style>
