<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { Check, Inbox, LoaderCircle, RefreshCw, ShieldCheck, X } from 'lucide-vue-next'
import { apiReviewerView, loadApi, toast } from './store'
import { decideApproval, getApproval, listApprovals } from './api/client'
import type { ApiApproval, ApiApprovalDetail } from './api/types'
import { extraFields } from './model'
import { kindFromApi, MANIFEST_KEYS, manifestFromApi } from './publishApi'

const items = ref<ApiApproval[]>([])
const loading = ref(false)
const error = ref('')
const selected = ref<ApiApprovalDetail | null>(null)
const detailLoading = ref(false)
const reason = ref('')
const busy = ref(false)
const rejecting = ref(false)
let listSequence = 0
let detailSequence = 0

const assignmentId = () => apiReviewerView.value?.assignment_id || ''

async function refresh() {
  const sequence = ++listSequence
  const assignment = assignmentId()
  if (!assignment) {
    items.value = []
    error.value = ''
    loading.value = false
    closeDetail()
    return
  }
  loading.value = true
  error.value = ''
  try {
    const page = await listApprovals(assignment, 'OPEN')
    if (sequence !== listSequence) return
    items.value = page.items || []
    if (selected.value && !items.value.some(item => item.id === selected.value?.id)) {
      closeDetail()
    }
  } catch (err) {
    if (sequence !== listSequence) return
    error.value = err instanceof Error ? err.message : '待审核列表加载失败'
  } finally {
    if (sequence === listSequence) loading.value = false
  }
}

async function open(approval: ApiApproval) {
  const sequence = ++detailSequence
  const assignment = assignmentId()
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
}

async function decide(decision: 'approve' | 'return') {
  const detail = selected.value
  const assignment = assignmentId()
  if (!detail || !assignment || busy.value) return
  if (decision === 'return' && !reason.value.trim()) {
    rejecting.value = true
    toast('退回时必须填写原因')
    return
  }
  const etag = detail.etag || (detail as unknown as ApiApproval).etag
  if (!etag) { toast('审批版本信息缺失，请刷新后重试'); return }
  busy.value = true
  try {
    const result = await decideApproval(detail.id, assignment, etag, decision, reason.value)
    toast(decision === 'approve' ? '已通过并上架' : '已退回修改')
    closeDetail()
    await refresh()
    await loadApi()
    return result
  } catch (err) {
    toast(err instanceof Error ? err.message : '审批操作失败')
  } finally {
    busy.value = false
  }
}

function audienceText(detail: ApiApprovalDetail) {
  const audience = detail.declaration?.audience || detail.transfer?.audience
  if (!audience) return '—'
  const names = (audience.departments || []).map(item => item.name)
  const labels: Record<string, string> = {
    OWNER_ONLY: '仅本团队', OWNER_TREE: '本团队及下级', SELECTED: '指定团队', ORG: '全组织',
  }
  return `${labels[audience.mode || ''] || audience.mode || '—'}${names.length && audience.mode !== 'ORG' ? `（${names.join('、')}）` : ''}`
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
  const kind = kindFromApi(detail.tool?.kind)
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

function checkStateText(state?: string) {
  if (state === 'PASSED') return '安全检查通过'
  if (state === 'PENDING') return '安全检查中'
  if (state === 'FAILED') return '安全检查未通过'
  return state || '待检查'
}

function formatDate(value?: string) {
  if (!value) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN')
}

onMounted(refresh)
watch(() => apiReviewerView.value?.assignment_id, () => { closeDetail(); void refresh() })
</script>

<template>
  <main class="frame workspace approvals">
    <div class="row page-title">
      <h1>审核中心</h1>
      <span v-if="apiReviewerView">{{ apiReviewerView.display_name }} · {{ apiReviewerView.scope_label }}</span>
      <button class="row refresh" type="button" :disabled="loading" @click="refresh">
        <RefreshCw :size="16" :class="{ spin: loading }"/>刷新
      </button>
    </div>

    <div v-if="error" class="error-banner" role="alert">
      {{ error }}
      <button type="button" @click="refresh">重试</button>
    </div>

    <div v-if="loading && !items.length" class="empty"><LoaderCircle class="spin" :size="20"/>正在加载待审核任务…</div>

    <template v-else>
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
            <small v-else-if="item.subject_type === 'TRANSFER'">归属移交</small>
          </strong>
          <small>{{ item.submitted_by?.display_name || '员工' }} 提交 · {{ item.scope?.label || '—' }} · {{ formatDate(item.submitted_at) }}</small>
        </span>
        <span class="accent">去审核</span>
      </button>

      <div v-if="!items.length" class="empty">
        <Inbox/>
        <h3>没有待你审核的发布</h3>
        <p class="minor">仅显示当前审核任职范围内、由其他同事提交的待审任务。</p>
      </div>
    </template>

    <section v-if="selected || detailLoading" class="approval-detail">
      <div v-if="detailLoading" class="empty"><LoaderCircle class="spin" :size="20"/>正在加载审批详情…</div>
      <template v-else-if="selected">
        <div class="row detail-head">
          <h2>{{ selected.declaration?.name || selected.tool?.name }}</h2>
          <button type="button" class="icon-btn" aria-label="关闭审批详情" @click="closeDetail"><X :size="18"/></button>
        </div>
        <div class="meta">
          <span>提交人：{{ selected.submitted_by?.display_name || '—' }}</span>
          <span v-if="selected.subject_type !== 'TRANSFER'">版本：v{{ selected.declaration?.semver || selected.version?.semver || '—' }}</span>
          <span>审核范围：{{ selected.scope?.label || '—' }}</span>
          <span>可见范围：{{ audienceText(selected) }}</span>
        </div>
        <p v-if="selected.declaration?.summary" class="summary">{{ selected.declaration.summary }}</p>
        <dl class="properties">
          <template v-if="selected.declaration">
            <dt>接入说明</dt>
            <dd>{{ selected.declaration.instructions || '—' }}</dd>
            <template v-if="selected.declaration.change_note">
              <dt>变更说明</dt><dd>{{ selected.declaration.change_note }}</dd>
            </template>
            <dt>来源</dt>
            <dd v-if="selected.declaration.source?.type === 'URL'">
              {{ selected.declaration.source.https_url || '—' }}
            </dd>
            <dd v-else-if="selected.declaration.source?.artifact">
              {{ selected.declaration.source.artifact.filename }}
              （{{ selected.declaration.source.artifact.size_bytes }} 字节 · {{ checkStateText(selected.declaration.source.artifact.check_state) }}）
            </dd>
            <dd v-else>—</dd>
            <template v-for="row in manifestRows(selected)" :key="row.label">
              <dt>{{ row.label }}</dt><dd>{{ row.value }}</dd>
            </template>
          </template>
          <template v-else-if="selected.transfer">
            <dt>任务类型</dt><dd>工具归属移交</dd>
            <template v-if="selected.transfer.to_maintainer">
              <dt>接收维护人</dt>
              <dd>{{ selected.transfer.to_maintainer.display_name || selected.transfer.to_maintainer.name || '—' }}</dd>
            </template>
            <dt>移交说明</dt><dd>{{ selected.transfer.reason || '—' }}</dd>
          </template>
        </dl>
        <form @submit.prevent="decide('approve')">
          <textarea v-model="reason" rows="2" maxlength="200" placeholder="退回原因（退回修改时必填，通过时选填）" aria-label="审批意见"/>
          <div class="row form-actions">
            <button v-if="!rejecting" type="button" class="secondary" :disabled="busy" @click="rejecting = true">退回修改</button>
            <template v-else>
              <button type="button" class="secondary" @click="rejecting = false">取消退回</button>
              <button type="button" class="primary danger" :disabled="busy || !reason.trim()" @click="decide('return')">确认退回</button>
            </template>
            <button type="submit" class="primary" :disabled="busy || rejecting">
              <LoaderCircle v-if="busy" class="spin" :size="15"/><Check v-else :size="16"/>通过并上架
            </button>
          </div>
        </form>
      </template>
    </section>
  </main>
</template>

<style scoped>
.approvals{max-width:1080px;margin-top:40px;padding-bottom:40px}
.page-title{gap:16px;margin-bottom:24px}.page-title h1{font-size:26px}.page-title span{color:var(--muted)}
.refresh{margin-left:auto;color:var(--muted);gap:6px}.refresh:hover{color:var(--orange)}
.record{padding:19px 16px;width:100%;gap:22px;border-bottom:1px solid var(--line);text-align:left;color:#646b79;align-items:center}
.record:hover,.record.active{background:#fff}.record svg{color:var(--orange);flex:none}
.grow{flex:1;display:grid;gap:5px;overflow-wrap:anywhere;min-width:0}.grow strong{color:var(--ink);font-size:16px}.grow small{color:var(--muted);font-size:13px;font-weight:400}
.empty{padding:42px 0;text-align:center;color:var(--muted);display:grid;justify-items:center;gap:10px}
.error-banner{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 14px;border-radius:10px;background:#fff1ef;color:#9c3424;margin-bottom:16px}
.approval-detail{margin-top:26px;padding:22px;border:1px solid var(--line);border-radius:14px;background:#fff}
.detail-head{justify-content:space-between;align-items:center}.detail-head h2{margin:0;font-size:20px}
.meta{display:flex;flex-wrap:wrap;gap:8px 18px;color:var(--muted);font-size:13px;margin:14px 0}
.summary{line-height:1.8;color:#545b68;white-space:pre-line}
.properties{margin:16px 0;display:grid;grid-template-columns:96px minmax(0,1fr);background:#f7f8fa;padding:15px 18px;border-radius:8px;gap:9px 14px;font-size:13px;line-height:1.6}
.properties dt{color:#717986}.properties dd{margin:0;color:#343c4a;white-space:pre-line;overflow-wrap:anywhere}
form{display:grid;gap:12px;margin-top:16px}textarea{width:100%;border:1px solid #dfe3ea;border-radius:9px;padding:10px 12px;font:inherit;box-sizing:border-box;resize:vertical}
.form-actions{justify-content:flex-end;gap:10px;flex-wrap:wrap}.danger{background:#c94730 !important}
.spin{animation:spin 1s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
@media(max-width:680px){.approvals{margin-top:19px}.page-title h1{font-size:22px}.page-title span{display:none}.record{gap:10px;padding:15px 0}.grow strong{font-size:14px}.grow small{font-size:12px}}
</style>
