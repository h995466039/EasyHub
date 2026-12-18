<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { Building2, LoaderCircle, Plus, RefreshCw, Users } from 'lucide-vue-next'
import { apiOrgLabel, apiOrgView, toast } from './store'
import {
  createDepartment,
  listDepartmentMembers,
  listDepartments,
} from './api/client'
import type { ApiDepartment, ApiDepartmentMember } from './api/types'

const departments = ref<ApiDepartment[]>([])
const treeLoading = ref(false)
const treeError = ref('')
const selectedId = ref('')
const members = ref<ApiDepartmentMember[]>([])
const membersLoading = ref(false)
const membersError = ref('')
const adding = ref(false)
const newName = ref('')
const newCode = ref('')
const newParentId = ref('')
const saving = ref(false)
let treeSequence = 0
let memberSequence = 0

const view = apiOrgView
const canManage = computed(() => Boolean(view.value?.actions?.includes('departments.manage')))

const allowedDepartments = computed(() => {
  const current = view.value
  if (!current) return []
  const all = [...departments.value]
  if (current.scope_kind === 'ROOT') return all
  return all.filter(
    dept => dept.id === current.scope_id
      || (current.include_descendants && (dept.path_ids || []).includes(current.scope_id)),
  )
})

const tree = computed(() => {
  const rows = allowedDepartments.value
  if (!rows.length) return []
  const baseDepth = Math.min(...rows.map(row => (row.path_ids || [row.id]).length))
  return [...rows]
    .sort((a, b) => (a.path_ids || [a.id]).join('/').localeCompare((b.path_ids || [b.id]).join('/')))
    .map(dept => ({
      dept,
      depth: Math.max(0, (dept.path_ids || [dept.id]).length - baseDepth),
    }))
})

const selected = computed(() => allowedDepartments.value.find(dept => dept.id === selectedId.value) || null)

async function loadTree(selectAfter?: string) {
  const sequence = ++treeSequence
  const current = view.value
  if (!current) {
    departments.value = []
    selectedId.value = ''
    members.value = []
    treeLoading.value = false
    return
  }
  treeLoading.value = true
  treeError.value = ''
  try {
    const page = await listDepartments(current.assignment_id)
    if (sequence !== treeSequence) return
    departments.value = page.items || []
    const allowed = allowedDepartments.value
    const preferred = selectAfter && allowed.some(dept => dept.id === selectAfter)
      ? selectAfter
      : (allowed.find(dept => dept.parent_id == null)?.id || allowed[0]?.id || '')
    selectedId.value = preferred
    if (preferred) {
      await loadMembers()
    } else {
      memberSequence++
      members.value = []
      membersLoading.value = false
    }
    if (sequence !== treeSequence) return
    if (!newParentId.value) newParentId.value = preferred
  } catch (err) {
    if (sequence !== treeSequence) return
    treeError.value = err instanceof Error ? err.message : '部门树加载失败'
  } finally {
    if (sequence === treeSequence) treeLoading.value = false
  }
}

async function loadMembers() {
  const sequence = ++memberSequence
  const current = view.value
  const deptId = selectedId.value
  if (!current || !deptId) {
    members.value = []
    membersError.value = ''
    membersLoading.value = false
    return
  }
  membersLoading.value = true
  membersError.value = ''
  try {
    const page = await listDepartmentMembers(deptId, current.assignment_id, false)
    if (sequence !== memberSequence) return
    members.value = page.items || []
  } catch (err) {
    if (sequence !== memberSequence) return
    membersError.value = err instanceof Error ? err.message : '部门成员加载失败'
    members.value = []
  } finally {
    if (sequence === memberSequence) membersLoading.value = false
  }
}

function selectDepartment(id: string) {
  if (selectedId.value === id) return
  selectedId.value = id
  void loadMembers()
}

function openAdd() {
  adding.value = true
  newName.value = ''
  newCode.value = ''
  newParentId.value = selectedId.value || tree.value[0]?.dept.id || ''
}

async function submitDepartment() {
  const current = view.value
  if (!current || saving.value) return
  const name = newName.value.trim()
  const code = newCode.value.trim().toUpperCase()
  if (!name || !code || !newParentId.value) {
    toast('请填写部门名称、编码并选择上级部门')
    return
  }
  saving.value = true
  try {
    const created = await createDepartment(newParentId.value, name, code, current.assignment_id)
    toast(`已新增部门：${created.name}`)
    adding.value = false
    await loadTree(created.id)
  } catch (err) {
    toast(err instanceof Error ? err.message : '新增部门失败')
  } finally {
    saving.value = false
  }
}

function formatDate(value?: string) {
  if (!value) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString('zh-CN')
}

function primaryRoles(member: ApiDepartmentMember) {
  const roles = member.roles || []
  const management = roles.filter(
    role => !(role.display_name === '员工' && role.scope_label === '本人'),
  )
  return management.length ? management : roles
}

function roleLabel(role: { display_name: string; scope_label: string }) {
  if (!role.scope_label || role.scope_label === '本人') return role.display_name
  return `${role.display_name} · ${role.scope_label}`
}

onMounted(() => { void loadTree() })
watch(() => view.value?.assignment_id, () => { selectedId.value = ''; newParentId.value = ''; void loadTree() })
</script>

<template>
  <main class="frame org-admin">
    <div class="row page-title">
      <h1>{{ apiOrgLabel }}</h1>
      <span v-if="view">{{ view.display_name }} · {{ view.scope_label }}</span>
      <button class="row refresh" type="button" :disabled="treeLoading" @click="loadTree()">
        <RefreshCw :size="16" :class="{ spin: treeLoading }"/>刷新
      </button>
    </div>

    <div v-if="treeError" class="error-banner" role="alert">
      {{ treeError }} <button type="button" @click="loadTree()">重试</button>
    </div>

    <div class="org-layout">
      <aside class="dept-panel">
        <div class="row panel-head">
          <strong><Building2 :size="17"/>部门树</strong>
          <button v-if="canManage" type="button" class="secondary small" @click="openAdd">
            <Plus :size="14"/>新增部门
          </button>
        </div>

        <div v-if="adding" class="add-form">
          <label>上级部门</label>
          <select v-model="newParentId">
            <option v-for="node in tree" :key="node.dept.id" :value="node.dept.id">
              {{ '　'.repeat(node.depth) }}{{ node.dept.name }}
            </option>
          </select>
          <label>部门名称</label>
          <input v-model="newName" maxlength="40" placeholder="例如：核心网维护部" @keyup.enter="submitDepartment"/>
          <label>部门编码</label>
          <input v-model="newCode" maxlength="20" placeholder="大写字母/数字/下划线，如 CORE" @keyup.enter="submitDepartment"/>
          <div class="row form-actions">
            <button type="button" class="secondary small" @click="adding = false">取消</button>
            <button type="button" class="primary small" :disabled="saving" @click="submitDepartment">
              <LoaderCircle v-if="saving" class="spin" :size="14"/><Plus v-else :size="14"/>保存
            </button>
          </div>
        </div>

        <div v-if="treeLoading && !tree.length" class="empty"><LoaderCircle class="spin" :size="18"/>正在加载部门树…</div>
        <button
          v-for="{ dept, depth } in tree"
          :key="dept.id"
          type="button"
          class="dept-node"
          :class="{ active: dept.id === selectedId }"
          :style="{ paddingLeft: `${14 + depth * 18}px` }"
          @click="selectDepartment(dept.id)"
        >
          <Building2 :size="16"/>
          <span class="grow">
            <strong>{{ dept.name }}</strong>
            <small>{{ dept.code }} · {{ dept.has_children ? '含下级部门' : '末级部门' }}</small>
          </span>
        </button>
        <p v-if="!tree.length && !treeLoading" class="minor empty-note">暂无可查看的部门</p>
      </aside>

      <section class="member-panel">
        <div class="row panel-head">
          <strong><Users :size="17"/>{{ selected ? `${selected.name} · 成员` : '部门成员' }}</strong>
          <span v-if="selected" class="minor">{{ selected.code }}</span>
        </div>

        <div v-if="membersError" class="error-banner" role="alert">{{ membersError }}</div>
        <div v-if="membersLoading" class="empty"><LoaderCircle class="spin" :size="18"/>正在加载成员…</div>

        <template v-else>
          <div v-for="member in members" :key="member.membership_id" class="member-row row">
            <span class="avatar">{{ (member.person.display_name || member.person.name || '?').slice(0, 1) }}</span>
            <span class="grow">
              <strong>
                {{ member.person.display_name || member.person.name }}
                <em v-if="member.job_title" class="job-title">{{ member.job_title }}</em>
              </strong>
              <small>
                {{ member.department?.name || selected?.name || '—' }}
                <template v-if="member.valid_from"> · 入职/任职自 {{ formatDate(member.valid_from) }}</template>
              </small>
            </span>
            <span class="role-list row">
              <span v-for="role in primaryRoles(member)" :key="role.assignment_id" class="role-chip">
                {{ roleLabel(role) }}
              </span>
            </span>
          </div>
          <div v-if="!members.length" class="empty">
            <Users :size="22"/>
            <p>该部门暂无直接成员</p>
          </div>
        </template>
      </section>
    </div>
  </main>
</template>

<style scoped>
.org-admin{max-width:1120px;margin-top:40px;padding-bottom:48px}
.page-title{gap:16px;margin-bottom:22px}.page-title h1{font-size:26px}.page-title span{color:var(--muted)}
.refresh{margin-left:auto;color:var(--muted);gap:6px}.refresh:hover{color:var(--orange)}
.org-layout{display:grid;grid-template-columns:320px minmax(0,1fr);gap:22px;align-items:start}
.dept-panel,.member-panel{border:1px solid var(--line);border-radius:14px;background:#fff;overflow:hidden}
.panel-head{padding:14px 16px;border-bottom:1px solid var(--line);align-items:center;gap:8px}
.panel-head strong{display:flex;align-items:center;gap:7px}.panel-head .minor{margin-left:auto;font-weight:400}
.panel-head .secondary{margin-left:auto}
.small{height:30px;padding:0 10px;font-size:12px;border-radius:8px;gap:4px}
.dept-node{display:flex;width:100%;align-items:center;gap:10px;padding:11px 14px;border:0;border-bottom:1px solid #f1f3f7;background:transparent;text-align:left;color:#55606f;cursor:pointer}
.dept-node:hover{background:#fafbfc}.dept-node.active{background:#fff4ec;color:var(--orange)}
.dept-node svg{flex:none}.dept-node .grow{display:grid;gap:2px;min-width:0}.dept-node strong{font-size:14px;color:var(--ink)}.dept-node.active strong{color:var(--orange)}.dept-node small{font-size:11px;color:var(--muted)}
.add-form{padding:12px 14px;border-bottom:1px solid var(--line);background:#fafbfd;display:grid;gap:6px}
.add-form label{font-size:11px;color:var(--muted);margin-top:4px}
.add-form select,.add-form input{width:100%;height:34px;border:1px solid #dfe3ea;border-radius:8px;padding:0 9px;background:#fff;box-sizing:border-box;font-size:13px}
.form-actions{justify-content:flex-end;gap:8px;margin-top:8px}
.member-row{padding:14px 16px;gap:12px;border-bottom:1px solid #f1f3f7;align-items:center;flex-wrap:wrap}
.avatar{width:34px;height:34px;border-radius:50%;background:#fff1e7;color:#c75a1f;display:grid;place-items:center;font-weight:700;flex:none}
.member-row .grow{display:grid;gap:3px;min-width:140px;flex:1}.member-row strong{font-size:14px;color:var(--ink)}.member-row small{color:var(--muted);font-size:12px}
.role-list{gap:6px;flex-wrap:wrap;justify-content:flex-end}
.role-chip{font-size:12px;padding:3px 8px;border-radius:999px;background:#f1f5fb;color:#3f5878}
.role-chip small{color:#7b8aa0}
.job-title{font-style:normal;font-weight:500;font-size:12px;color:var(--muted);margin-left:6px}
.empty{padding:34px 16px;text-align:center;color:var(--muted);display:grid;justify-items:center;gap:8px}
.empty-note{padding:16px;text-align:center}
.error-banner{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 14px;border-radius:10px;background:#fff1ef;color:#9c3424;margin-bottom:14px}
.spin{animation:spin 1s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
@media(max-width:760px){.org-layout{grid-template-columns:1fr}.org-admin{margin-top:19px}.page-title h1{font-size:22px}.page-title span{display:none}}
</style>
