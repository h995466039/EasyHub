<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Check, Copy, KeyRound, LoaderCircle, Pause, Play, Plus, RefreshCw, ShieldCheck } from 'lucide-vue-next'
import {
  createApplication,
  createApplicationGrant,
  listApplicationGrants,
  listApplicationRequests,
  listApplications,
  listDepartmentOptions,
  pauseApplication,
  resumeApplication,
  revokeApplicationGrant,
  rotateApplicationKey,
} from './api/client'
import type { ApiApplication, ApiApplicationGrant, ApiAppRequest, ApiDepartment } from './api/types'
import { apiMe, toast } from './store'

const SCOPES = ['tools.read', 'tools.download', 'usage.write', 'statistics.read'] as const
const apps = ref<ApiApplication[]>([])
const loading = ref(false)
const error = ref('')
const selectedId = ref('')
const selected = computed(() => apps.value.find(app => app.id === selectedId.value) || null)
const grants = ref<ApiApplicationGrant[]>([])
const grantsLoading = ref(false)
const requests = ref<ApiAppRequest[]>([])
const requestsCursor = ref<string | null>(null)
const requestsLoading = ref(false)
const requestsError = ref('')
const detailError = ref('')
const departments = ref<ApiDepartment[]>([])
const keyNotice = ref<{ name: string; key: string } | null>(null)
const busy = ref(false)
const createForm = ref({ name: '', purpose: '' })
const grantForm = ref({ scopes: ['tools.read'] as string[], mode: 'OWNER_ONLY', departmentIds: [] as string[], validTo: '' })
const adminAssignmentId = computed(() =>
  (apiMe.value?.contexts || []).find(context => context.capabilities.includes('app.manage'))?.assignment_id || '',
)
const isAdmin = computed(() => Boolean(adminAssignmentId.value))

async function loadApps() {
  loading.value = true
  error.value = ''
  try {
    const page = await listApplications(adminAssignmentId.value || undefined)
    apps.value = page.items || []
    if (!selectedId.value && apps.value.length) selectedId.value = apps.value[0].id
  } catch (err) {
    error.value = err instanceof Error ? err.message : '应用列表加载失败'
  } finally {
    loading.value = false
  }
}

async function loadDetail(appId = selectedId.value) {
  detailError.value = ''
  requestsError.value = ''
  if (!appId) {
    grants.value = []
    requests.value = []
    return
  }
  grantsLoading.value = true
  try {
    const [grantPage, requestPage] = await Promise.all([
      listApplicationGrants(appId, adminAssignmentId.value || undefined),
      listApplicationRequests(appId, undefined, adminAssignmentId.value || undefined),
    ])
    grants.value = grantPage.items || []
    requests.value = requestPage.items || []
    requestsCursor.value = requestPage.next_cursor || null
  } catch (err) {
    grants.value = []
    requests.value = []
    requestsCursor.value = null
    detailError.value = err instanceof Error ? err.message : '应用详情加载失败'
  } finally {
    grantsLoading.value = false
  }
}

function selectApp(id: string) {
  selectedId.value = id
  grants.value = []
  requests.value = []
  requestsCursor.value = null
  void loadDetail(id)
}

async function loadMoreRequests() {
  if (!selectedId.value || !requestsCursor.value || requestsLoading.value) return
  requestsLoading.value = true
  requestsError.value = ''
  try {
    const page = await listApplicationRequests(
      selectedId.value,
      requestsCursor.value,
      adminAssignmentId.value || undefined,
    )
    requests.value = [...requests.value, ...(page.items || [])]
    requestsCursor.value = page.next_cursor || null
  } catch (err) {
    requestsError.value = err instanceof Error ? err.message : '请求记录加载失败'
  } finally {
    requestsLoading.value = false
  }
}

async function submitCreate() {
  if (busy.value) return
  const name = createForm.value.name.trim()
  if (!name) { error.value = '请填写应用名称'; return }
  busy.value = true
  error.value = ''
  try {
    const created = await createApplication(
      { name, purpose: createForm.value.purpose.trim() },
      adminAssignmentId.value || undefined,
    )
    keyNotice.value = { name: created.name, key: created.api_key || '' }
    createForm.value = { name: '', purpose: '' }
    await loadApps()
    selectedId.value = created.id
    await loadDetail(created.id)
    toast('应用已登记，请立即保存密钥（仅显示一次）')
  } catch (err) {
    error.value = err instanceof Error ? err.message : '应用登记失败'
  } finally {
    busy.value = false
  }
}

async function rotate() {
  const app = selected.value
  if (!app || busy.value) return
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

async function submitGrant() {
  const app = selected.value
  if (!app || busy.value) return
  if (!grantForm.value.scopes.length) { toast('请至少选择一个权限'); return }
  busy.value = true
  try {
    const validTo = grantForm.value.validTo
      ? new Date(`${grantForm.value.validTo}T23:59:59`).toISOString()
      : undefined
    await createApplicationGrant(app.id, {
      scopes: grantForm.value.scopes,
      audience: {
        mode: grantForm.value.mode,
        department_ids: grantForm.value.mode === 'SELECTED' ? grantForm.value.departmentIds : [],
      },
      valid_to: validTo,
    }, adminAssignmentId.value || undefined)
    grantForm.value = { scopes: ['tools.read'], mode: 'OWNER_ONLY', departmentIds: [], validTo: '' }
    await loadDetail(app.id)
    toast('授权已创建')
  } catch (err) {
    toast(err instanceof Error ? err.message : '授权创建失败')
  } finally {
    busy.value = false
  }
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

onMounted(async () => {
  await loadApps()
  if (selectedId.value) await loadDetail(selectedId.value)
  try {
    const page = await listDepartmentOptions()
    departments.value = page.items || []
  } catch {
    departments.value = []
  }
})
</script>

<template>
  <section class="apps-panel">
    <div class="row heading">
      <div>
        <h2 id="dialog-name">开放平台应用</h2>
        <p class="minor">应用密钥与授权独立管理；应用请求只按获准范围访问，密钥仅在创建或轮换时显示一次。</p>
      </div>
      <button type="button" class="secondary" :disabled="loading" @click="loadApps"><RefreshCw :size="15" :class="{ spin: loading }"/>刷新</button>
    </div>

    <div v-if="keyNotice" class="key-banner" role="status">
      <strong><KeyRound :size="15"/>{{ keyNotice.name }} 的新 API Key（仅显示一次）</strong>
      <div class="row"><code>{{ keyNotice.key }}</code><button type="button" class="secondary small" @click="copyKey"><Copy :size="13"/>复制</button><button type="button" class="secondary small" @click="keyNotice = null">我已保存</button></div>
    </div>
    <div v-if="error" class="error-banner" role="alert">{{ error }} <button type="button" class="secondary" @click="loadApps">重试</button></div>

    <div class="layout">
      <aside class="app-side">
        <form class="create-card" @submit.prevent="submitCreate">
          <strong><Plus :size="15"/>登记新应用</strong>
          <input v-model="createForm.name" maxlength="80" placeholder="应用名称" aria-label="应用名称"/>
          <textarea v-model="createForm.purpose" rows="2" maxlength="2000" placeholder="用途说明（选填）" aria-label="应用用途"/>
          <button type="submit" class="primary" :disabled="busy || !createForm.name.trim()">登记应用</button>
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
            <small>{{ app.status === 'ACTIVE' ? '生效中' : app.status === 'PAUSED' ? '已暂停' : '已撤销' }} · {{ app.scopes?.join(' / ') || '—' }}</small>
          </button>
          <p v-if="!apps.length && !loading && !error" class="minor empty-note">暂无可管理的应用</p>
        </div>
      </aside>

      <section v-if="selected" class="app-detail">
        <div class="row detail-head">
          <div><h3>{{ selected.name }}</h3><p class="minor">{{ selected.purpose || '未填写用途' }} · 所属部门 {{ selected.department_id }}</p></div>
          <div class="row">
            <button type="button" class="secondary small" :disabled="busy" @click="rotate"><KeyRound :size="13"/>轮换密钥</button>
            <button type="button" class="secondary small" :disabled="busy" @click="togglePause">
              <component :is="selected.status === 'ACTIVE' ? Pause : Play" :size="13"/>{{ selected.status === 'ACTIVE' ? '暂停' : '恢复' }}
            </button>
          </div>
        </div>

        <div v-if="detailError" class="error-banner" role="alert">
          {{ detailError }} <button type="button" class="secondary small" @click="loadDetail(selected.id)">重试</button>
        </div>
        <section class="block">
          <div class="row block-head"><strong><ShieldCheck :size="15"/>授权（{{ grants.length }}）</strong><span v-if="!isAdmin" class="minor">负责人只能续期/收紧自身范围，扩大权限与受众需平台管理员操作</span></div>
          <div v-if="grantsLoading" class="minor">加载中…</div>
          <div v-else class="table-wrap">
            <table>
              <thead><tr><th>权限</th><th>受众</th><th>有效期至</th><th>状态</th><th>操作</th></tr></thead>
              <tbody>
                <tr v-for="grant in grants" :key="grant.id">
                  <td>{{ grant.scopes.join(' / ') }}</td>
                  <td>{{ grant.audience_mode }}</td>
                  <td>{{ formatTime(grant.valid_to) }}</td>
                  <td>{{ grant.status }}</td>
                  <td><button v-if="grant.status === 'ACTIVE'" type="button" class="secondary small" :disabled="busy" @click="revoke(grant)">撤销</button></td>
                </tr>
                <tr v-if="!grants.length && !detailError"><td colspan="5" class="minor">暂无授权</td></tr>
              </tbody>
            </table>
          </div>
          <form class="grant-form" @submit.prevent="submitGrant">
            <div class="row scope-row">
              <label v-for="scope in SCOPES" :key="scope"><input v-model="grantForm.scopes" type="checkbox" :value="scope"/>{{ scope }}</label>
            </div>
            <div class="row grant-inputs">
              <select v-model="grantForm.mode" aria-label="授权受众模式">
                <option value="OWNER_ONLY">本部门</option>
                <option value="OWNER_TREE">本部门及下级</option>
                <option value="ORG">全组织</option>
                <option value="SELECTED">指定部门</option>
              </select>
              <input v-model="grantForm.validTo" type="date" aria-label="授权有效期"/>
              <button type="submit" class="primary small" :disabled="busy">新增授权</button>
            </div>
            <div v-if="grantForm.mode === 'SELECTED'" class="row dept-checks">
              <label v-for="dept in departments" :key="dept.id"><input v-model="grantForm.departmentIds" type="checkbox" :value="dept.id"/>{{ dept.name }}</label>
            </div>
          </form>
        </section>

        <section class="block">
          <div class="row block-head"><strong>最近请求（{{ requests.length }}）</strong><button v-if="requestsCursor" type="button" class="secondary small" :disabled="requestsLoading" @click="loadMoreRequests">加载更多</button></div>
          <div v-if="requestsError" class="error-banner" role="alert">{{ requestsError }} <button type="button" class="secondary small" @click="loadMoreRequests">重试</button></div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>时间</th><th>通道</th><th>请求</th><th>状态</th><th>成功</th><th>耗时</th></tr></thead>
              <tbody>
                <tr v-for="item in requests" :key="item.id">
                  <td>{{ formatTime(item.created_at) }}</td>
                  <td>{{ item.channel || 'REST' }}</td>
                  <td>{{ item.method }} {{ item.path }}</td>
                  <td>{{ item.status_code }}</td>
                  <td>{{ item.success ? '是' : '否' }}</td>
                  <td>{{ item.duration_ms }} ms</td>
                </tr>
                <tr v-if="!requests.length && !detailError && !requestsError"><td colspan="6" class="minor">暂无应用请求记录</td></tr>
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
.create-card{display:grid;gap:8px;padding:12px;border:1px solid var(--line);border-radius:10px;background:#fafbfc}.create-card strong{display:flex;align-items:center;gap:6px;font-size:13px}.create-card input,.create-card textarea{border:1px solid #dfe3ea;border-radius:8px;padding:7px 9px;font-size:13px;width:100%;resize:vertical}.create-card button{height:34px}
.app-list{display:grid;gap:6px}.app-row{display:grid;gap:3px;text-align:left;padding:10px;border:1px solid var(--line);border-radius:9px;background:#fff}.app-row strong{font-size:13px;color:var(--ink)}.app-row small{font-size:11px;color:var(--muted);overflow-wrap:anywhere}.app-row.active{border-color:#f3c7ac;background:#fff4ec}.app-row.active strong{color:var(--orange)}
.empty-note{padding:12px;text-align:center}.app-detail{border:1px solid var(--line);border-radius:10px;padding:14px;background:#fff;display:grid;gap:14px;min-height:220px}.app-detail.empty{place-items:center;color:var(--muted)}
.detail-head{justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap}.detail-head h3{margin:0 0 4px;font-size:17px}.detail-head .row{gap:6px}
.block{border-top:1px solid #eef0f4;padding-top:12px;display:grid;gap:9px}.block-head{justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}.block-head strong{display:flex;align-items:center;gap:6px;font-size:14px}
.table-wrap{overflow:auto;max-height:220px;border:1px solid #eef0f4;border-radius:8px}table{width:100%;border-collapse:collapse;font-size:12px}th,td{text-align:left;padding:7px 9px;border-bottom:1px solid #f1f3f6;white-space:nowrap}th{background:#f7f8fa;color:#626b78;position:sticky;top:0;z-index:1}
.grant-form{display:grid;gap:8px;padding:10px;border-radius:8px;background:#f7f8fa}.scope-row{gap:12px;flex-wrap:wrap;font-size:12px}.scope-row label,.dept-checks label{display:flex;align-items:center;gap:5px}.scope-row input,.dept-checks input{width:14px;height:14px;margin:0}.grant-inputs{gap:8px;flex-wrap:wrap}.grant-inputs select,.grant-inputs input{height:32px;border:1px solid #dfe3ea;border-radius:7px;padding:0 8px;font-size:12px;background:#fff}.grant-inputs button{height:32px}.dept-checks{gap:8px 12px;flex-wrap:wrap;font-size:12px;max-height:100px;overflow:auto}
.small{height:28px;font-size:12px;padding:0 9px;border-radius:7px;gap:4px}.spin{animation:spin 1s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
</style>
