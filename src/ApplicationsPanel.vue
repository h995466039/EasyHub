<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { Check, Copy, KeyRound, LoaderCircle, Pause, Play, Plus, RefreshCw, ShieldCheck } from 'lucide-vue-next'
import {
  createApplication,
  createApplicationGrant,
  createApplicationGrantRequest,
  listApplicationGrants,
  listApplicationGrantRequests,
  listApplicationRequests,
  listApplications,
  listDepartmentOptions,
  pauseApplication,
  resumeApplication,
  returnApplicationGrantRequest,
  revokeApplication,
  revokeApplicationGrant,
  rotateApplicationKey,
} from './api/client'
import type {
  ApiApplication,
  ApiApplicationGrant,
  ApiApplicationGrantRequest,
  ApiAppRequest,
  ApiDepartment,
} from './api/types'
import { apiMe, toast } from './store'

const SCOPES = [
  'tools.read',
  'tools.download',
  'tools.open_link',
  'departments.read',
  'rankings.read',
  'statistics.read',
  'usage.write',
] as const
const PAGE_SIZE = 20
const apps = ref<ApiApplication[]>([])
const appsCursor = ref<string | null>(null)
const appsTotal = ref<number | null>(null)
const appsLoadingMore = ref(false)
const appsMoreError = ref('')
const loading = ref(false)
const error = ref('')
const selectedId = ref('')
const selected = computed(() => apps.value.find(app => app.id === selectedId.value) || null)
const grants = ref<ApiApplicationGrant[]>([])
const grantsCursor = ref<string | null>(null)
const grantsTotal = ref<number | null>(null)
const grantsLoadingMore = ref(false)
const grantsMoreError = ref('')
const grantRequests = ref<ApiApplicationGrantRequest[]>([])
const grantRequestsCursor = ref<string | null>(null)
const grantRequestsTotal = ref<number | null>(null)
const grantRequestsLoadingMore = ref(false)
const grantRequestsMoreError = ref('')
const grantsLoading = ref(false)
const requests = ref<ApiAppRequest[]>([])
const requestsCursor = ref<string | null>(null)
const requestsTotal = ref<number | null>(null)
const requestsLoading = ref(false)
const requestsError = ref('')
const detailError = ref('')
const departments = ref<ApiDepartment[]>([])
const keyNotice = ref<{ name: string; key: string } | null>(null)
const busy = ref(false)
const createForm = ref({ name: '', purpose: '', departmentId: '' })
const createFieldErrors = ref({ name: '', purpose: '' })
const grantFieldErrors = ref({ scopes: '', departments: '', purpose: '' })
const emptyGrantForm = () => ({
  scopes: ['tools.read'] as string[],
  mode: 'OWNER_ONLY',
  departmentIds: [] as string[],
  delegationMode: 'NONE' as 'NONE' | 'USER',
  validTo: '',
  purpose: '',
  requestId: '',
  supersedesId: '',
  renewGrantId: '',
})
const grantForm = ref(emptyGrantForm())
const adminAssignmentId = computed(() =>
  (apiMe.value?.contexts || []).find(
    context => context.scope_kind === 'ROOT' && context.capabilities.includes('app.manage'),
  )?.assignment_id || '',
)
const isAdmin = computed(() => Boolean(adminAssignmentId.value))
const currentUserId = computed(() => apiMe.value?.id || '')
const isOwner = computed(() => Boolean(selected.value && currentUserId.value && selected.value.owner_id === currentUserId.value))
const canApprove = computed(() => Boolean(isAdmin.value && selected.value && selected.value.owner_id !== currentUserId.value))
let appsSequence = 0
let detailSequence = 0

function mergeById<T extends { id: string }>(current: T[], incoming: T[]) {
  const seen = new Set(current.map(item => item.id))
  return [...current, ...incoming.filter(item => !seen.has(item.id))]
}

function focusField(id: string) {
  void nextTick(() => document.getElementById(id)?.focus())
}

function clearGrantFieldErrors() {
  grantFieldErrors.value = { scopes: '', departments: '', purpose: '' }
}

function recipientCandidateCount(request: ApiApplicationGrantRequest) {
  const count = Number(request.recipient?.candidate_count ?? 0)
  return Number.isFinite(count) ? Math.max(0, Math.trunc(count)) : 0
}

function recipientAvailable(request: ApiApplicationGrantRequest) {
  return Boolean(request.recipient?.available && recipientCandidateCount(request) > 0)
}

function recipientLabel(request: ApiApplicationGrantRequest) {
  if (!request.recipient) return '受理方信息不可用'
  const label = request.recipient.label?.trim() || ''
  const count = recipientCandidateCount(request)
  if (!request.recipient.available || count === 0) {
    if (label && !label.includes('位可用')) return label
    return '暂无可用的独立审批人，等待平台分派'
  }
  if (label) {
    return label.includes('位可用') ? label : `${label} · ${count} 位可用`
  }
  return `平台独立审批人（${count} 位可用）`
}

function departmentName(id?: string | null) {
  if (!id) return '未指定部门'
  return departments.value.find(dept => dept.id === id)?.name || id
}

function nextYearDate() {
  const date = new Date()
  date.setFullYear(date.getFullYear() + 1)
  date.setDate(date.getDate() - 1)
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

function isExpiredAt(value?: string | null) {
  return Boolean(value && Date.parse(value) <= Date.now())
}

function isExpiringSoonAt(value?: string | null) {
  if (!value) return false
  const time = Date.parse(value)
  return Number.isFinite(time) && time > Date.now() && time <= Date.now() + 7 * 86400000
}

function expiryStatusLabel(value?: string | null, status?: string) {
  if (status === 'REVOKED') return '已撤销'
  if (isExpiredAt(value)) return '已到期'
  if (isExpiringSoonAt(value)) return '即将到期'
  if (!value) return '长期有效'
  return '有效中'
}

function requestFailureReason(statusCode: number, path = '') {
  if (statusCode === 401 || statusCode === 403) return '认证或授权失败'
  if (statusCode === 404) return '目标不存在或不可见'
  if (statusCode === 409) return '业务冲突'
  if (statusCode === 410 || statusCode === 412) return '引用失效或修订过期'
  if (statusCode === 422) return '参数校验失败'
  if (statusCode === 428) return '缺少修订条件'
  if (statusCode === 429) return '请求频率受限'
  if (statusCode >= 500) return '服务异常'
  if (path.startsWith('/mcp')) return 'MCP 业务拒绝'
  return '业务请求失败'
}

async function loadApps(syncDetail = false) {
  const sequence = ++appsSequence
  loading.value = true
  error.value = ''
  appsMoreError.value = ''
  appsLoadingMore.value = false
  try {
    const page = await listApplications(
      adminAssignmentId.value || undefined,
      undefined,
      PAGE_SIZE,
    )
    if (sequence !== appsSequence) return
    apps.value = page.items || []
    appsCursor.value = page.next_cursor || null
    appsTotal.value = page.total ?? apps.value.length
    const previousSelected = selectedId.value
    if (!apps.value.some(app => app.id === selectedId.value)) {
      selectedId.value = apps.value[0]?.id || ''
    }
    if (syncDetail || previousSelected !== selectedId.value) {
      await loadDetail(selectedId.value)
    }
  } catch (err) {
    if (sequence !== appsSequence) return
    error.value = err instanceof Error ? err.message : '应用列表加载失败'
  } finally {
    if (sequence === appsSequence) loading.value = false
  }
}

async function loadMoreApps() {
  if (!appsCursor.value || loading.value || appsLoadingMore.value) return
  const sequence = appsSequence
  const cursor = appsCursor.value
  appsLoadingMore.value = true
  appsMoreError.value = ''
  try {
    const page = await listApplications(
      adminAssignmentId.value || undefined,
      cursor,
      PAGE_SIZE,
    )
    if (sequence !== appsSequence) return
    apps.value = mergeById(apps.value, page.items || [])
    appsCursor.value = page.next_cursor || null
    appsTotal.value = page.total ?? apps.value.length
  } catch (err) {
    if (sequence !== appsSequence) return
    appsMoreError.value = err instanceof Error ? err.message : '应用列表加载更多失败'
  } finally {
    if (sequence === appsSequence) appsLoadingMore.value = false
  }
}

async function loadDetail(appId = selectedId.value) {
  const sequence = ++detailSequence
  grantsLoadingMore.value = false
  grantRequestsLoadingMore.value = false
  requestsLoading.value = false
  detailError.value = ''
  requestsError.value = ''
  grantsMoreError.value = ''
  grantRequestsMoreError.value = ''
  if (!appId) {
    grantsLoading.value = false
    grants.value = []
    grantsCursor.value = null
    grantsTotal.value = null
    grantRequests.value = []
    grantRequestsCursor.value = null
    grantRequestsTotal.value = null
    requests.value = []
    requestsCursor.value = null
    requestsTotal.value = null
    return
  }
  grantsLoading.value = true
  try {
    const [grantPage, grantRequestPage, requestPage] = await Promise.all([
      listApplicationGrants(
        appId,
        adminAssignmentId.value || undefined,
        undefined,
        PAGE_SIZE,
      ),
      listApplicationGrantRequests(
        appId,
        adminAssignmentId.value || undefined,
        undefined,
        PAGE_SIZE,
      ),
      listApplicationRequests(
        appId,
        undefined,
        adminAssignmentId.value || undefined,
        PAGE_SIZE,
      ),
    ])
    if (sequence !== detailSequence || appId !== selectedId.value) return
    grants.value = grantPage.items || []
    grantsCursor.value = grantPage.next_cursor || null
    grantsTotal.value = grantPage.total ?? grants.value.length
    grantRequests.value = grantRequestPage.items || []
    grantRequestsCursor.value = grantRequestPage.next_cursor || null
    grantRequestsTotal.value = grantRequestPage.total ?? grantRequests.value.length
    requests.value = requestPage.items || []
    requestsCursor.value = requestPage.next_cursor || null
    requestsTotal.value = requestPage.total ?? requests.value.length
  } catch (err) {
    if (sequence !== detailSequence || appId !== selectedId.value) return
    grants.value = []
    grantsCursor.value = null
    grantsTotal.value = null
    grantRequests.value = []
    grantRequestsCursor.value = null
    grantRequestsTotal.value = null
    requests.value = []
    requestsCursor.value = null
    requestsTotal.value = null
    detailError.value = err instanceof Error ? err.message : '应用详情加载失败'
  } finally {
    if (sequence === detailSequence) grantsLoading.value = false
  }
}

function selectApp(id: string) {
  selectedId.value = id
  requestsLoading.value = false
  grants.value = []
  grantsCursor.value = null
  grantsTotal.value = null
  grantsMoreError.value = ''
  grantsLoadingMore.value = false
  grantRequests.value = []
  grantRequestsCursor.value = null
  grantRequestsTotal.value = null
  grantRequestsMoreError.value = ''
  grantRequestsLoadingMore.value = false
  requests.value = []
  requestsCursor.value = null
  requestsTotal.value = null
  clearGrantFieldErrors()
  void loadDetail(id)
}

async function loadMoreGrants() {
  if (
    !selectedId.value
    || !grantsCursor.value
    || grantsLoading.value
    || grantsLoadingMore.value
  ) return
  const appId = selectedId.value
  const sequence = detailSequence
  const cursor = grantsCursor.value
  grantsLoadingMore.value = true
  grantsMoreError.value = ''
  try {
    const page = await listApplicationGrants(
      appId,
      adminAssignmentId.value || undefined,
      cursor,
      PAGE_SIZE,
    )
    if (selectedId.value !== appId || detailSequence !== sequence) return
    grants.value = mergeById(grants.value, page.items || [])
    grantsCursor.value = page.next_cursor || null
    grantsTotal.value = page.total ?? grants.value.length
  } catch (err) {
    if (selectedId.value !== appId || detailSequence !== sequence) return
    grantsMoreError.value = err instanceof Error ? err.message : '授权列表加载更多失败'
  } finally {
    if (selectedId.value === appId && detailSequence === sequence) {
      grantsLoadingMore.value = false
    }
  }
}

async function loadMoreGrantRequests() {
  if (
    !selectedId.value
    || !grantRequestsCursor.value
    || grantsLoading.value
    || grantRequestsLoadingMore.value
  ) return
  const appId = selectedId.value
  const sequence = detailSequence
  const cursor = grantRequestsCursor.value
  grantRequestsLoadingMore.value = true
  grantRequestsMoreError.value = ''
  try {
    const page = await listApplicationGrantRequests(
      appId,
      adminAssignmentId.value || undefined,
      cursor,
      PAGE_SIZE,
    )
    if (selectedId.value !== appId || detailSequence !== sequence) return
    grantRequests.value = mergeById(grantRequests.value, page.items || [])
    grantRequestsCursor.value = page.next_cursor || null
    grantRequestsTotal.value = page.total ?? grantRequests.value.length
  } catch (err) {
    if (selectedId.value !== appId || detailSequence !== sequence) return
    grantRequestsMoreError.value = err instanceof Error
      ? err.message
      : '授权申请列表加载更多失败'
  } finally {
    if (selectedId.value === appId && detailSequence === sequence) {
      grantRequestsLoadingMore.value = false
    }
  }
}

async function loadMoreRequests() {
  if (
    !selectedId.value
    || !requestsCursor.value
    || grantsLoading.value
    || requestsLoading.value
  ) return
  const appId = selectedId.value
  const sequence = detailSequence
  const cursor = requestsCursor.value
  requestsLoading.value = true
  requestsError.value = ''
  try {
    const page = await listApplicationRequests(
      appId,
      cursor,
      adminAssignmentId.value || undefined,
      PAGE_SIZE,
    )
    if (selectedId.value !== appId || detailSequence !== sequence) return
    requests.value = mergeById(requests.value, page.items || [])
    requestsCursor.value = page.next_cursor || null
    requestsTotal.value = page.total ?? requests.value.length
  } catch (err) {
    if (selectedId.value !== appId || detailSequence !== sequence) return
    requestsError.value = err instanceof Error ? err.message : '请求记录加载失败'
  } finally {
    if (selectedId.value === appId && detailSequence === sequence) {
      requestsLoading.value = false
    }
  }
}

async function submitCreate() {
  if (busy.value) return
  const name = createForm.value.name.trim()
  const purpose = createForm.value.purpose.trim()
  createFieldErrors.value = {
    name: name ? '' : '请填写应用名称。',
    purpose: purpose ? '' : '请填写用途说明，供独立审批人判断必要性。',
  }
  if (createFieldErrors.value.name || createFieldErrors.value.purpose) {
    focusField(createFieldErrors.value.name ? 'create-app-name' : 'create-app-purpose')
    return
  }
  busy.value = true
  error.value = ''
  try {
    const created = await createApplication(
      {
        name,
        purpose,
        department_id: createForm.value.departmentId || undefined,
      },
      adminAssignmentId.value || undefined,
    )
    createForm.value = {
      name: '',
      purpose: '',
      departmentId: apiMe.value?.department?.id || '',
    }
    createFieldErrors.value = { name: '', purpose: '' }
    await loadApps()
    selectedId.value = created.id
    await loadDetail(created.id)
    toast('应用已登记，状态为待批准；提交授权申请并由独立审批人批准后才可生效')
  } catch (err) {
    error.value = err instanceof Error ? err.message : '应用登记失败'
  } finally {
    busy.value = false
  }
}

async function rotate() {
  const app = selected.value
  if (!app || busy.value) return
  if (!isOwner.value) {
    toast('只有应用负责人可以领取或轮换接入凭据')
    return
  }
  busy.value = true
  try {
    const result = await rotateApplicationKey(app.id, app.etag, adminAssignmentId.value || undefined)
    keyNotice.value = { name: app.name, key: result.api_key }
    await loadApps()
    toast('密钥已轮换，旧密钥立即失效')
  } catch (err) {
    toast(err instanceof Error ? err.message : '密钥轮换失败')
  } finally {
    busy.value = false
  }
}

async function togglePause() {
  const app = selected.value
  if (!app || busy.value) return
  busy.value = true
  try {
    if (app.status === 'ACTIVE') await pauseApplication(app.id, app.etag, adminAssignmentId.value || undefined)
    else await resumeApplication(app.id, app.etag, adminAssignmentId.value || undefined)
    await loadApps()
    toast(app.status === 'ACTIVE' ? '应用已暂停' : '应用已恢复')
  } catch (err) {
    toast(err instanceof Error ? err.message : '应用状态更新失败')
  } finally {
    busy.value = false
  }
}

async function revokeCurrent() {
  const app = selected.value
  if (!app || busy.value) return
  if (!window.confirm(`撤销「${app.name}」后，全部有效授权立即失效且不能恢复。继续吗？`)) return
  busy.value = true
  try {
    await revokeApplication(app.id, app.etag, adminAssignmentId.value || undefined)
    await loadApps()
    await loadDetail(app.id)
    toast('应用及有效授权已撤销')
  } catch (err) {
    toast(err instanceof Error ? err.message : '应用撤销失败')
  } finally {
    busy.value = false
  }
}

async function submitGrant() {
  const app = selected.value
  if (!app || busy.value) return
  const purpose = grantForm.value.purpose.trim()
  grantFieldErrors.value = {
    scopes: grantForm.value.scopes.length ? '' : '请至少选择一个权限。',
    departments: (
      grantForm.value.mode === 'SELECTED'
      && !grantForm.value.departmentIds.length
    )
      ? '指定部门授权至少选择一个部门。'
      : '',
    purpose: purpose ? '' : '请填写申请用途与业务必要性。',
  }
  if (
    grantFieldErrors.value.scopes
    || grantFieldErrors.value.departments
    || grantFieldErrors.value.purpose
  ) {
    focusField(
      grantFieldErrors.value.scopes
        ? 'grant-scope-0'
        : grantFieldErrors.value.departments
          ? 'grant-department-0'
          : 'grant-request-purpose',
    )
    return
  }
  busy.value = true
  try {
    const validTo = grantForm.value.validTo
      ? new Date(`${grantForm.value.validTo}T23:59:59`).toISOString()
      : undefined
    await createApplicationGrantRequest(app.id, {
      scopes: grantForm.value.scopes,
      audience: {
        mode: grantForm.value.mode,
        department_ids: grantForm.value.mode === 'SELECTED' ? grantForm.value.departmentIds : [],
      },
      delegation_mode: grantForm.value.delegationMode,
      valid_to: validTo,
      purpose,
      request_id: grantForm.value.requestId.trim() || undefined,
      supersedes_id: grantForm.value.supersedesId || undefined,
      renew_grant_id: grantForm.value.renewGrantId || undefined,
    }, adminAssignmentId.value || undefined)
    grantForm.value = emptyGrantForm()
    clearGrantFieldErrors()
    await loadDetail(app.id)
    toast('授权申请已提交，等待独立审批人处理；待批期间原授权不变')
  } catch (err) {
    toast(err instanceof Error ? err.message : '授权申请提交失败')
  } finally {
    busy.value = false
  }
}

async function approveRequest(request: ApiApplicationGrantRequest) {
  const app = selected.value
  if (!app || busy.value || !canApprove.value) return
  busy.value = true
  try {
    const result = await createApplicationGrant(
      app.id,
      request.id,
      request.etag,
      adminAssignmentId.value,
    )
    await loadApps()
    await loadDetail(app.id)
    toast(
      result.application_status === 'ACTIVE'
        ? '授权已批准，应用已生效；接入凭据仅可由负责人领取'
        : '授权已批准，仅核准范围生效',
    )
  } catch (err) {
    toast(err instanceof Error ? err.message : '授权批准失败')
  } finally {
    busy.value = false
  }
}

async function returnRequest(request: ApiApplicationGrantRequest) {
  if (busy.value || !canApprove.value) return
  const input = window.prompt('退回授权申请需要填写原因', '请补充用途或缩小授权范围')
  if (input === null) return
  const reason = input.trim()
  if (!reason) {
    toast('退回时必须填写原因')
    return
  }
  busy.value = true
  try {
    await returnApplicationGrantRequest(
      request.id,
      request.etag,
      adminAssignmentId.value,
      reason,
    )
    await loadDetail(selectedId.value)
    toast('申请已退回，负责人可修订后重新提交')
  } catch (err) {
    toast(err instanceof Error ? err.message : '授权申请退回失败')
  } finally {
    busy.value = false
  }
}

function reuseRequest(request: ApiApplicationGrantRequest) {
  grantForm.value = {
    scopes: [...request.scopes],
    mode: request.audience_mode,
    departmentIds: [...request.audience_department_ids],
    delegationMode: request.delegation_mode === 'USER' ? 'USER' : 'NONE',
    validTo: request.valid_to ? request.valid_to.slice(0, 10) : '',
    purpose: request.purpose || '',
    requestId: '',
    supersedesId: request.id,
    renewGrantId: '',
  }
  clearGrantFieldErrors()
  toast('已将退回申请载入表单，可修订后重申')
}

function renewGrant(grant: ApiApplicationGrant) {
  grantForm.value = {
    scopes: [...grant.scopes],
    mode: grant.audience_mode,
    departmentIds: [...(grant.audience_department_ids || [])],
    delegationMode: grant.delegation_mode === 'USER' ? 'USER' : 'NONE',
    validTo: nextYearDate(),
    purpose: `续期授权：${grant.scopes.join('、')}`,
    requestId: '',
    supersedesId: '',
    renewGrantId: grant.id,
  }
  clearGrantFieldErrors()
  toast('已载入续期申请，请核对范围与期限后提交')
  requestAnimationFrame(() => {
    document.getElementById('grant-request-form')?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  })
}

async function revoke(grant: ApiApplicationGrant) {
  if (busy.value) return
  busy.value = true
  try {
    await revokeApplicationGrant(grant.id, grant.etag, adminAssignmentId.value || undefined)
    await loadDetail()
    toast('授权已撤销，下一请求起生效')
  } catch (err) {
    toast(err instanceof Error ? err.message : '撤销失败')
  } finally {
    busy.value = false
  }
}

async function copyKey() {
  if (!keyNotice.value?.key) return
  try {
    await navigator.clipboard.writeText(keyNotice.value.key)
    toast('密钥已复制')
  } catch {
    toast('请手动复制密钥')
  }
}

function formatTime(value?: string | null) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN')
}

function applicationStatus(status: string) {
  if (status === 'PENDING') return '待批准'
  if (status === 'ACTIVE') return '生效中'
  if (status === 'PAUSED') return '已暂停'
  if (status === 'REVOKED') return '已撤销'
  return status
}

function grantRequestState(state: string) {
  if (state === 'PENDING') return '待审批'
  if (state === 'APPROVED') return '已批准'
  if (state === 'RETURNED') return '已退回'
  return state
}

onMounted(async () => {
  await loadApps(true)
  try {
    const page = await listDepartmentOptions()
    departments.value = page.items || []
  } catch {
    departments.value = []
  }
  if (!createForm.value.departmentId) {
    createForm.value.departmentId = apiMe.value?.department?.id || ''
  }
})
</script>

<template>
  <section class="apps-panel">
    <div class="row heading">
      <div>
        <h2 id="dialog-name">开放平台应用</h2>
        <p class="minor">应用登记后为待批准；授权申请须由独立审批人处理，批准后应用才可生效并由负责人领取接入凭据。<template v-if="appsTotal !== null">当前可见 {{ apps.length }} / {{ appsTotal }} 个应用。</template></p>
      </div>
      <button type="button" class="secondary" :disabled="loading" @click="loadApps(true)"><RefreshCw :size="15" :class="{ spin: loading }"/>刷新</button>
    </div>

    <div v-if="keyNotice" class="key-banner" role="status">
      <strong><KeyRound :size="15"/>{{ keyNotice.name }} 的新 API Key（仅显示一次）</strong>
      <div class="row"><code>{{ keyNotice.key }}</code><button type="button" class="secondary small" @click="copyKey"><Copy :size="13"/>复制</button><button type="button" class="secondary small" @click="keyNotice = null">我已保存</button></div>
    </div>
    <div v-if="error" class="error-banner" role="alert">{{ error }} <button type="button" class="secondary" @click="loadApps(true)">重试</button></div>

    <div class="layout">
      <aside class="app-side">
        <form class="create-card" @submit.prevent="submitCreate">
          <strong><Plus :size="15"/>登记新应用</strong>
          <label class="field-label" for="create-app-name">应用名称 <span class="required-mark">必填</span></label>
          <input
            id="create-app-name"
            v-model="createForm.name"
            maxlength="80"
            placeholder="应用名称"
            aria-required="true"
            :aria-invalid="Boolean(createFieldErrors.name)"
            :aria-describedby="createFieldErrors.name ? 'create-app-name-error' : undefined"
            @input="createFieldErrors.name = ''"
          />
          <p v-if="createFieldErrors.name" id="create-app-name-error" class="field-error" role="alert">{{ createFieldErrors.name }}</p>
          <label class="field-label" for="create-app-purpose">用途说明 <span class="required-mark">必填</span></label>
          <textarea
            id="create-app-purpose"
            v-model="createForm.purpose"
            rows="3"
            maxlength="2000"
            placeholder="说明应用用途、使用场景和业务必要性"
            aria-required="true"
            :aria-invalid="Boolean(createFieldErrors.purpose)"
            :aria-describedby="createFieldErrors.purpose ? 'create-app-purpose-error' : 'create-app-purpose-hint'"
            @input="createFieldErrors.purpose = ''"
          />
          <p v-if="createFieldErrors.purpose" id="create-app-purpose-error" class="field-error" role="alert">{{ createFieldErrors.purpose }}</p>
          <p v-else id="create-app-purpose-hint" class="field-hint">用于独立审批人判断应用范围和业务必要性。</p>
          <label v-if="isAdmin" class="department-select">所属部门
            <select v-model="createForm.departmentId" aria-label="应用所属部门">
              <option value="">使用本人的主属部门</option>
              <option v-for="dept in departments" :key="dept.id" :value="dept.id">{{ dept.name }}</option>
            </select>
          </label>
          <span v-else class="minor">所属部门：{{ departmentName(createForm.departmentId || apiMe?.department?.id) }}</span>
          <button type="submit" class="primary" :disabled="busy">登记应用</button>
        </form>
        <div class="app-list">
          <button
            v-for="app in apps"
            :key="app.id"
            type="button"
            class="app-row"
            :class="{ active: app.id === selectedId }"
            @click="selectApp(app.id)"
          >
            <strong>{{ app.name }}</strong>
            <small>{{ applicationStatus(app.status) }} · {{ app.scopes?.join(' / ') || '—' }}</small>
          </button>
          <div v-if="appsMoreError" class="inline-error" role="alert">
            {{ appsMoreError }}
            <button type="button" class="secondary small" :disabled="loading || appsLoadingMore" @click="loadMoreApps">重试</button>
          </div>
          <button
            v-if="appsCursor"
            type="button"
            class="secondary small list-more"
            :disabled="loading || appsLoadingMore"
            @click="loadMoreApps"
          >
            <LoaderCircle v-if="appsLoadingMore" class="spin" :size="13"/>
            {{ appsLoadingMore ? '正在加载…' : `加载更多应用（已显示 ${apps.length} / ${appsTotal ?? apps.length}）` }}
          </button>
          <p v-if="!apps.length && !loading && !error" class="minor empty-note">暂无可管理的应用</p>
          <p v-else-if="apps.length && !appsCursor && appsTotal !== null && apps.length >= appsTotal" class="minor list-end">已显示全部 {{ appsTotal }} 个应用</p>
        </div>
      </aside>

      <section v-if="selected" class="app-detail">
        <div class="row detail-head">
          <div><h3>{{ selected.name }}</h3><p class="minor">{{ selected.purpose || '未填写用途' }} · 所属部门 {{ departmentName(selected.department_id) }}</p></div>
          <div class="row">
            <button v-if="isOwner && !['PENDING', 'REVOKED'].includes(selected.status)" type="button" class="secondary small" :disabled="busy" @click="rotate"><KeyRound :size="13"/>{{ selected.status === 'ACTIVE' || selected.status === 'PAUSED' ? '轮换密钥' : '领取密钥' }}</button>
            <button v-if="['ACTIVE', 'PAUSED'].includes(selected.status)" type="button" class="secondary small" :disabled="busy" @click="togglePause">
              <component :is="selected.status === 'ACTIVE' ? Pause : Play" :size="13"/>{{ selected.status === 'ACTIVE' ? '暂停' : '恢复' }}
            </button>
            <button v-if="selected.status !== 'REVOKED' && (isOwner || isAdmin)" type="button" class="secondary small danger-btn" :disabled="busy" @click="revokeCurrent">撤销应用</button>
          </div>
        </div>
        <p v-if="selected.status === 'PENDING'" class="minor status-note">当前应用尚未生效，不能调用工具或回传使用事实。提交授权申请并由非申请人、非负责人的平台管理员批准后生效。</p>
        <p v-else-if="selected.status === 'REVOKED'" class="minor status-note">应用已撤销，全部授权和接入凭据均已失效，且不可恢复。</p>

        <div v-if="detailError" class="error-banner" role="alert">
          {{ detailError }} <button type="button" class="secondary small" @click="loadDetail(selected.id)">重试</button>
        </div>

        <section class="block">
          <div class="row block-head">
            <strong><ShieldCheck :size="15"/>授权申请（{{ grantRequests.length }}<template v-if="grantRequestsTotal !== null && grantRequestsTotal !== grantRequests.length"> / {{ grantRequestsTotal }}</template>）</strong>
            <span class="minor">批准仅生效核准范围；待批或退回不改变已有授权</span>
          </div>
          <div v-if="grantsLoading" class="minor">加载中…</div>
          <div v-else class="table-wrap">
            <table>
              <thead><tr><th>申请号</th><th>状态</th><th>受理方</th><th>申请范围</th><th>受众 / 委托</th><th>有效期至</th><th>理由 / 决定</th><th>操作</th></tr></thead>
              <tbody>
                <tr v-for="request in grantRequests" :key="request.id">
                  <td><code>{{ request.id }}</code></td>
                  <td><span class="state-chip" :class="request.state.toLowerCase()">{{ grantRequestState(request.state) }}</span></td>
                  <td>
                    <span class="recipient-label" :class="{ unavailable: !recipientAvailable(request) }">{{ recipientLabel(request) }}</span>
                  </td>
                  <td>{{ request.scopes.join(' / ') }}</td>
                  <td>{{ request.audience_mode }} · {{ request.delegation_mode === 'USER' ? '允许委托' : '应用主体' }}</td>
                  <td>{{ formatTime(request.valid_to) }}</td>
                  <td>
                    <span>{{ request.purpose || '未填写申请用途' }}</span>
                    <small v-if="request.decision_reason" class="block">决定：{{ request.decision_reason }}</small>
                  </td>
                  <td class="row request-actions">
                    <template v-if="request.state === 'PENDING' && canApprove">
                      <button type="button" class="secondary small" :disabled="busy" @click="approveRequest(request)"><Check :size="13"/>批准</button>
                      <button type="button" class="secondary small danger-btn" :disabled="busy" @click="returnRequest(request)">退回</button>
                    </template>
                    <span v-else-if="request.state === 'PENDING'" class="minor">等待独立审批</span>
                    <button v-else-if="request.state === 'RETURNED'" type="button" class="secondary small" :disabled="busy" @click="reuseRequest(request)">修订重提</button>
                    <span v-else class="minor">已归档</span>
                  </td>
                </tr>
                <tr v-if="!grantRequests.length && !detailError"><td colspan="8" class="minor">暂无授权申请</td></tr>
              </tbody>
            </table>
          </div>
          <div v-if="grantRequestsMoreError" class="inline-error" role="alert">
            {{ grantRequestsMoreError }}
            <button type="button" class="secondary small" :disabled="grantsLoading || grantRequestsLoadingMore" @click="loadMoreGrantRequests">重试</button>
          </div>
          <button
            v-if="grantRequestsCursor"
            type="button"
            class="secondary small list-more"
            :disabled="grantsLoading || grantRequestsLoadingMore"
            @click="loadMoreGrantRequests"
          >
            <LoaderCircle v-if="grantRequestsLoadingMore" class="spin" :size="13"/>
            {{ grantRequestsLoadingMore ? '正在加载…' : `加载更多授权申请（已显示 ${grantRequests.length} / ${grantRequestsTotal ?? grantRequests.length}）` }}
          </button>
          <p v-else-if="grantRequests.length && grantRequestsTotal !== null && grantRequests.length >= grantRequestsTotal" class="minor list-end">已显示全部 {{ grantRequestsTotal }} 条授权申请</p>
        </section>

        <section class="block">
          <div class="row block-head"><strong><ShieldCheck :size="15"/>授权（{{ grants.length }}<template v-if="grantsTotal !== null && grantsTotal !== grants.length"> / {{ grantsTotal }}</template>）</strong><span v-if="!isAdmin" class="minor">负责人只能续期/收紧自身范围，扩大权限与受众需平台管理员操作</span></div>
          <div v-if="grantsLoading" class="minor">加载中…</div>
          <div v-else class="table-wrap">
            <table>
              <thead><tr><th>权限</th><th>受众</th><th>委托方式</th><th>有效期至</th><th>状态</th><th>操作</th></tr></thead>
              <tbody>
                <tr v-for="grant in grants" :key="grant.id">
                  <td>{{ grant.scopes.join(' / ') }}</td>
                  <td>{{ grant.audience_mode }}</td>
                  <td>{{ grant.delegation_mode === 'USER' ? '允许委托' : '应用主体' }}</td>
                  <td>{{ formatTime(grant.valid_to) }} <small class="expiry-tag" :class="{ warn: isExpiringSoonAt(grant.valid_to), danger: isExpiredAt(grant.valid_to) }">{{ expiryStatusLabel(grant.valid_to, grant.status) }}</small></td>
                  <td>{{ grant.status }}</td>
                  <td class="row action-cell">
                    <button v-if="grant.status === 'ACTIVE'" type="button" class="secondary small" :disabled="busy" @click="renewGrant(grant)">续期</button>
                    <button v-if="grant.status === 'ACTIVE'" type="button" class="secondary small" :disabled="busy" @click="revoke(grant)">撤销</button>
                  </td>
                </tr>
                <tr v-if="!grants.length && !detailError"><td colspan="6" class="minor">暂无已批准授权</td></tr>
              </tbody>
            </table>
          </div>
          <div v-if="grantsMoreError" class="inline-error" role="alert">
            {{ grantsMoreError }}
            <button type="button" class="secondary small" :disabled="grantsLoading || grantsLoadingMore" @click="loadMoreGrants">重试</button>
          </div>
          <button
            v-if="grantsCursor"
            type="button"
            class="secondary small list-more"
            :disabled="grantsLoading || grantsLoadingMore"
            @click="loadMoreGrants"
          >
            <LoaderCircle v-if="grantsLoadingMore" class="spin" :size="13"/>
            {{ grantsLoadingMore ? '正在加载…' : `加载更多授权（已显示 ${grants.length} / ${grantsTotal ?? grants.length}）` }}
          </button>
          <p v-else-if="grants.length && grantsTotal !== null && grants.length >= grantsTotal" class="minor list-end">已显示全部 {{ grantsTotal }} 条授权</p>
          <form id="grant-request-form" class="grant-form" @submit.prevent="submitGrant">
            <strong class="form-label">提交授权申请</strong>
            <p v-if="grantForm.renewGrantId" class="minor">正在为授权 <code>{{ grantForm.renewGrantId }}</code> 提交续期申请；待批期间原授权保持不变。</p>
            <div class="row scope-row">
              <label v-for="(scope, index) in SCOPES" :key="scope"><input :id="`grant-scope-${index}`" v-model="grantForm.scopes" type="checkbox" :value="scope" @change="grantFieldErrors.scopes = ''"/>{{ scope }}</label>
            </div>
            <p v-if="grantFieldErrors.scopes" class="field-error" role="alert">{{ grantFieldErrors.scopes }}</p>
            <div class="row grant-inputs">
              <select v-model="grantForm.mode" aria-label="授权受众模式">
                <option value="OWNER_ONLY">本部门</option>
                <option value="OWNER_TREE">本部门及下级</option>
                <option value="ORG">全组织</option>
                <option value="SELECTED">指定部门</option>
              </select>
              <select v-model="grantForm.delegationMode" aria-label="委托方式">
                <option value="NONE">应用主体（不委托个人）</option>
                <option value="USER">允许已核验个人委托</option>
              </select>
              <input v-model="grantForm.validTo" type="date" aria-label="授权有效期"/>
              <input v-model="grantForm.requestId" maxlength="40" placeholder="申请号（选填）" aria-label="申请号"/>
            </div>
            <label class="field-label" for="grant-request-purpose">申请用途与业务必要性 <span class="required-mark">必填</span></label>
            <input
              id="grant-request-purpose"
              v-model="grantForm.purpose"
              maxlength="2000"
              placeholder="请说明申请用途、业务场景和必要性"
              aria-required="true"
              :aria-invalid="Boolean(grantFieldErrors.purpose)"
              :aria-describedby="grantFieldErrors.purpose ? 'grant-request-purpose-error' : undefined"
              @input="grantFieldErrors.purpose = ''"
            />
            <p v-if="grantFieldErrors.purpose" id="grant-request-purpose-error" class="field-error" role="alert">{{ grantFieldErrors.purpose }}</p>
            <div v-if="grantForm.mode === 'SELECTED'" class="row dept-checks">
              <label v-for="(dept, index) in departments" :key="dept.id"><input :id="index === 0 ? 'grant-department-0' : undefined" v-model="grantForm.departmentIds" type="checkbox" :value="dept.id" @change="grantFieldErrors.departments = ''"/>{{ dept.name }}</label>
            </div>
            <p v-if="grantFieldErrors.departments" class="field-error" role="alert">{{ grantFieldErrors.departments }}</p>
            <div class="row grant-submit-row">
              <button type="submit" class="primary small" :disabled="busy">提交申请</button>
            </div>
            <p class="minor">申请人或应用负责人不能批准自己的申请；退回后可修订并重新提交。</p>
          </form>
        </section>

        <section class="block">
          <div class="row block-head"><strong>最近请求（{{ requests.length }}<template v-if="requestsTotal !== null && requestsTotal !== requests.length"> / {{ requestsTotal }}</template>）</strong><button v-if="requestsCursor" type="button" class="secondary small" :disabled="grantsLoading || requestsLoading" @click="loadMoreRequests">{{ requestsLoading ? '正在加载…' : '加载更多' }}</button></div>
          <div v-if="requestsError" class="error-banner" role="alert">{{ requestsError }} <button type="button" class="secondary small" @click="loadMoreRequests">重试</button></div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>时间</th><th>通道</th><th>请求</th><th>状态</th><th>成功</th><th>耗时</th><th>说明</th></tr></thead>
              <tbody>
                <tr v-for="item in requests" :key="item.id">
                  <td>{{ formatTime(item.created_at) }}</td>
                  <td>{{ item.channel || 'REST' }}</td>
                  <td>{{ item.method }} {{ item.path }}</td>
                  <td>{{ item.status_code }}</td>
                  <td>{{ item.success ? '是' : '否' }}</td>
                  <td>{{ item.duration_ms }} ms</td>
                  <td>{{ item.success ? '—' : requestFailureReason(item.status_code, item.path) }}</td>
                </tr>
                <tr v-if="!requests.length && !detailError && !requestsError"><td colspan="7" class="minor">暂无应用请求记录</td></tr>
              </tbody>
            </table>
          </div>
        </section>
      </section>
      <section v-else class="app-detail empty"><LoaderCircle v-if="loading" class="spin" :size="18"/><span v-else>选择或登记一个应用查看授权与请求</span></section>
    </div>
  </section>
</template>

<style scoped>
.apps-panel{display:grid;gap:14px}
.heading{justify-content:space-between;align-items:flex-start;gap:10px}.heading h2{margin:0 0 4px;font-size:20px}
.key-banner{padding:12px 14px;border-radius:10px;background:#fff6e8;border:1px solid #f5d4a4;color:#7c2d12;display:grid;gap:8px;font-size:13px}.key-banner strong{display:flex;align-items:center;gap:6px}.key-banner code{background:#fff;padding:5px 8px;border-radius:6px;border:1px solid #f0d6b5;font-size:12px;overflow-wrap:anywhere}
.error-banner{padding:10px 12px;border-radius:8px;background:#fff1ef;color:#9c3424;font-size:13px;display:flex;justify-content:space-between;gap:8px}
.layout{display:grid;grid-template-columns:230px minmax(0,1fr);gap:14px;align-items:start}
.app-side{display:grid;gap:10px}
.create-card{display:grid;gap:8px;padding:12px;border:1px solid var(--line);border-radius:10px;background:#fafbfc}.create-card strong{display:flex;align-items:center;gap:6px;font-size:13px}.create-card input,.create-card textarea,.create-card select{border:1px solid #dfe3ea;border-radius:8px;padding:7px 9px;font-size:13px;width:100%;resize:vertical;background:#fff}.create-card button{height:34px}.department-select{display:grid;gap:4px;font-size:12px;color:var(--muted)}
.field-label{font-size:12px;font-weight:600;color:#4c5563}.required-mark{margin-left:3px;color:#b42318;font-size:11px;font-weight:500}.field-hint{margin:-3px 0 0;color:var(--muted);font-size:11px;line-height:1.45}.field-error{margin:-2px 0 0;color:#b42318;font-size:11px;line-height:1.45}
.create-card [aria-invalid="true"],.grant-form [aria-invalid="true"]{border-color:#d55c4d;box-shadow:0 0 0 2px rgba(213,92,77,.12)}
.app-list{display:grid;gap:6px}.app-row{display:grid;gap:3px;text-align:left;padding:10px;border:1px solid var(--line);border-radius:9px;background:#fff}.app-row strong{font-size:13px;color:var(--ink)}.app-row small{font-size:11px;color:var(--muted);overflow-wrap:anywhere}.app-row.active{border-color:#f3c7ac;background:#fff4ec}.app-row.active strong{color:var(--orange)}
.empty-note{padding:12px;text-align:center}.app-detail{border:1px solid var(--line);border-radius:10px;padding:14px;background:#fff;display:grid;gap:14px;min-height:220px}.app-detail.empty{place-items:center;color:var(--muted)}
.detail-head{justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap}.detail-head h3{margin:0 0 4px;font-size:17px}.detail-head .row{gap:6px}
.status-note{margin:0;padding:8px 10px;border-radius:8px;background:#f7f8fa;border:1px solid #eceff3;font-size:12px}
.block{border-top:1px solid #eef0f4;padding-top:12px;display:grid;gap:9px}.block-head{justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}.block-head strong{display:flex;align-items:center;gap:6px;font-size:14px}
.table-wrap{overflow:auto;max-height:220px;border:1px solid #eef0f4;border-radius:8px}table{width:100%;border-collapse:collapse;font-size:12px}th,td{text-align:left;padding:7px 9px;border-bottom:1px solid #f1f3f6;white-space:nowrap}th{background:#f7f8fa;color:#626b78;position:sticky;top:0;z-index:1}
.state-chip{padding:2px 7px;border-radius:99px;background:#eef1f5;font-size:11px;color:#4c5563}.state-chip.pending{background:#fff4df;color:#8a4b0b}.state-chip.approved{background:#e9f7ef;color:#146c3d}.state-chip.returned{background:#fff0ed;color:#9b2c1c}
.recipient-label{display:inline-block;max-width:190px;color:#285b43;line-height:1.45;white-space:normal}.recipient-label.unavailable{color:#9a4b06}
.inline-error{padding:8px 10px;border-radius:7px;background:#fff1ef;color:#9c3424;font-size:12px;line-height:1.45;display:flex;justify-content:space-between;align-items:center;gap:8px}.list-more{width:100%;justify-content:center}.list-end{margin:2px 0;text-align:center}
.request-actions{gap:5px;flex-wrap:wrap}.block .status-note{grid-column:1/-1}
.grant-form{display:grid;gap:8px;padding:10px;border-radius:8px;background:#f7f8fa}.form-label{font-size:13px}.scope-row{gap:12px;flex-wrap:wrap;font-size:12px}.scope-row label,.dept-checks label{display:flex;align-items:center;gap:5px}.scope-row input,.dept-checks input{width:14px;height:14px;margin:0}.grant-inputs{gap:8px;flex-wrap:wrap}.grant-inputs select,.grant-inputs input,.grant-form>input{height:32px;border:1px solid #dfe3ea;border-radius:7px;padding:0 8px;font-size:12px;background:#fff}.grant-submit-row{justify-content:flex-start}.grant-submit-row button{height:32px}.dept-checks{gap:8px 12px;flex-wrap:wrap;font-size:12px;max-height:100px;overflow:auto}
.danger-btn{color:#b42318;border-color:#f3c4bf}
.expiry-tag{margin-left:4px;padding:1px 5px;border-radius:999px;background:#eef6f0;color:#277444}.expiry-tag.warn{background:#fff4e5;color:#9a4b06}.expiry-tag.danger{background:#fff0ed;color:#9b2c1c}
.action-cell{gap:5px;flex-wrap:wrap}
.small{height:28px;font-size:12px;padding:0 9px;border-radius:7px;gap:4px}.spin{animation:spin 1s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
</style>
