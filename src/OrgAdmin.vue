<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { Building2, LoaderCircle, Plus, RefreshCw, Users, ShieldCheck, Pencil, Copy, Ban, UserPlus, Trash2 } from 'lucide-vue-next'
import { apiCapabilities, apiMe, apiOrgLabel, apiOrgView, loadApi, toast } from './store'
import {
  cloneRole,
  createAssignment,
  createDepartment,
  deactivateDepartment,
  disableRole,
  getRoleRenameImpact,
  listAssignments,
  listDepartmentMembers,
  listDepartments,
  listRoles,
  moveDepartment,
  previewDepartmentMove,
  previewMembershipTransfer,
  renameDepartment,
  renameRole,
  revokeAssignment,
  transferMembership,
  updateRolePolicy,
} from './api/client'
import type { ApiMembershipTransferPreview } from './api/client'
import type { ApiAssignment, ApiDepartment, ApiDepartmentMember, ApiRole } from './api/types'

const tab = ref<'org' | 'roles' | 'assignments'>('org')
const canViewRoles = computed(() =>
  ['role.rename', 'role.create', 'role.policy.manage', 'role.disable']
    .some(permission => apiCapabilities.value.has(permission)),
)
const canManageAssignments = computed(() => apiCapabilities.value.has('assignment.manage'))
const rolesAssignmentId = computed(() => (apiMe.value?.contexts || [])
  .find(context => context.capabilities.includes('directory.read'))?.assignment_id || '')
const renameAssignmentId = computed(() => (apiMe.value?.contexts || [])
  .find(context => context.capabilities.includes('role.rename'))?.assignment_id || '')
const assignmentManageId = computed(() => (apiMe.value?.contexts || [])
  .find(context => context.capabilities.includes('assignment.manage'))?.assignment_id || '')
const roles = ref<ApiRole[]>([])
const rolesLoading = ref(false)
const rolesError = ref('')
const roleEditing = ref<ApiRole | null>(null)
const roleImpact = ref<{ id: string; display_name: string; revision: number; affected_assignments: number; affected_departments: number; etag: string } | null>(null)
const roleNameInput = ref('')
const roleSaving = ref(false)
const roleError = ref('')
const canEditPolicy = computed(() => apiCapabilities.value.has('role.policy.manage'))
const policyEditingId = ref('')
const policyPermissionsInput = ref('')
const policyTemplatesInput = ref('')
const policyError = ref('')
const policySaving = ref(false)
const policyAssignmentId = computed(() => (apiMe.value?.contexts || [])
  .find(context => context.capabilities.includes('role.policy.manage'))?.assignment_id || '')

function beginPolicyEdit(role: ApiRole) {
  policyEditingId.value = role.id
  policyPermissionsInput.value = (role.permission_keys || []).join(', ')
  policyTemplatesInput.value = (role.template_keys || []).join(', ')
  policyError.value = ''
}

function splitKeys(value: string) {
  return Array.from(new Set(value.split(/[\s,，]+/).map(item => item.trim()).filter(Boolean)))
}

async function submitPolicy(role: ApiRole) {
  if (policySaving.value || !policyAssignmentId.value || !role.etag) return
  policySaving.value = true
  policyError.value = ''
  try {
    await updateRolePolicy(role.id, policyAssignmentId.value, role.etag, {
      permission_keys: splitKeys(policyPermissionsInput.value),
      template_keys: splitKeys(policyTemplatesInput.value),
    })
    toast('角色策略已更新')
    policyEditingId.value = ''
    await loadRoles()
    await loadApi()
  } catch (err) {
    policyError.value = err instanceof Error ? err.message : '角色策略更新失败'
  } finally {
    policySaving.value = false
  }
}
const canRenameRole = computed(() => apiCapabilities.value.has('role.rename'))
const assignments = ref<ApiAssignment[]>([])
const assignmentsLoading = ref(false)
const assignmentsError = ref('')
const assignmentForm = ref({
  person_id: '',
  role_id: '',
  scope_kind: 'DEPARTMENT' as 'SELF' | 'DEPARTMENT' | 'ROOT',
  scope_id: '',
  include_descendants: false,
})
const assignmentSaving = ref(false)
const deptAction = ref<'rename' | 'move' | 'deactivate' | ''>('')
const deptRenameInput = ref('')
const deptMoveParentId = ref('')
const deptMovePreview = ref<Awaited<ReturnType<typeof previewDepartmentMove>> | null>(null)
const deptReason = ref('')
const deptActionBusy = ref(false)
const deptActionError = ref('')
const transferMember = ref<ApiDepartmentMember | null>(null)
const transferForm = ref({ newDepartmentId: '', effectiveAt: '', reason: '' })
const transferPreview = ref<ApiMembershipTransferPreview | null>(null)
const transferDecisions = ref<Record<string, { action: string; recipientId: string }>>({})
const transferBusy = ref(false)
const transferError = ref('')

const manageAssignmentId = computed(() => view.value?.assignment_id || '')
const membershipManagerId = computed(() => (apiMe.value?.contexts || [])
  .find(context => context.capabilities.includes('memberships.manage'))?.assignment_id || '')

function resetDeptAction() {
  deptAction.value = ''
  deptRenameInput.value = ''
  deptMoveParentId.value = ''
  deptMovePreview.value = null
  deptReason.value = ''
  deptActionError.value = ''
}

function startDeptRename() {
  const current = selected.value
  if (!current) return
  deptAction.value = 'rename'
  deptRenameInput.value = current.name
  deptActionError.value = ''
}

async function submitDeptRename() {
  const current = selected.value
  if (!current || deptActionBusy.value) return
  const name = deptRenameInput.value.trim()
  if (!name) { deptActionError.value = '请填写部门名称'; return }
  deptActionBusy.value = true
  deptActionError.value = ''
  try {
    await renameDepartment(current.id, manageAssignmentId.value, current.etag || `"${current.revision}"`, name)
    toast('部门名称已更新')
    resetDeptAction()
    await loadTree(current.id)
  } catch (err) {
    deptActionError.value = err instanceof Error ? err.message : '部门改名失败'
  } finally {
    deptActionBusy.value = false
  }
}

async function submitDeptMovePreview() {
  const current = selected.value
  if (!current || deptActionBusy.value) return
  if (!deptMoveParentId.value) { deptActionError.value = '请选择目标上级部门'; return }
  deptActionBusy.value = true
  deptActionError.value = ''
  try {
    deptMovePreview.value = await previewDepartmentMove(current.id, manageAssignmentId.value, deptMoveParentId.value)
  } catch (err) {
    deptActionError.value = err instanceof Error ? err.message : '移动预览失败'
  } finally {
    deptActionBusy.value = false
  }
}

async function confirmDeptMove() {
  const current = selected.value
  const preview = deptMovePreview.value
  if (!current || !preview || deptActionBusy.value) return
  deptActionBusy.value = true
  deptActionError.value = ''
  try {
    await moveDepartment(current.id, manageAssignmentId.value, current.etag || `"${current.revision}"`, {
      new_parent_id: deptMoveParentId.value,
      preview_id: preview.preview_id,
      reason: deptReason.value.trim(),
    })
    toast('部门已移动，路径与继承范围已更新')
    resetDeptAction()
    await loadTree(current.id)
  } catch (err) {
    deptActionError.value = err instanceof Error ? err.message : '部门移动失败'
  } finally {
    deptActionBusy.value = false
  }
}

async function submitDeptDeactivate() {
  const current = selected.value
  if (!current || deptActionBusy.value) return
  if (!deptReason.value.trim()) { deptActionError.value = '请填写停用原因'; return }
  deptActionBusy.value = true
  deptActionError.value = ''
  try {
    await deactivateDepartment(current.id, manageAssignmentId.value, current.etag || `"${current.revision}"`, deptReason.value.trim())
    toast('部门已停用')
    resetDeptAction()
    await loadTree()
  } catch (err) {
    deptActionError.value = err instanceof Error ? err.message : '部门停用失败'
  } finally {
    deptActionBusy.value = false
  }
}

function openMemberTransfer(member: ApiDepartmentMember) {
  transferMember.value = member
  transferPreview.value = null
  transferError.value = ''
  transferDecisions.value = {}
  const now = new Date()
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
  transferForm.value = { newDepartmentId: '', effectiveAt: local, reason: '' }
}

async function previewMemberTransfer() {
  const member = transferMember.value
  if (!member || transferBusy.value || !membershipManagerId.value) return
  if (!transferForm.value.newDepartmentId) { transferError.value = '请选择目标部门'; return }
  const effective = new Date(transferForm.value.effectiveAt)
  if (Number.isNaN(effective.getTime())) { transferError.value = '请填写有效生效时间'; return }
  transferBusy.value = true
  transferError.value = ''
  try {
    const preview = await previewMembershipTransfer(member.membership_id, membershipManagerId.value, {
      new_department_id: transferForm.value.newDepartmentId,
      effective_at: effective.toISOString(),
    })
    transferPreview.value = preview
    const defaults: Record<string, { action: string; recipientId: string }> = {}
    for (const item of preview.items) {
      defaults[`${item.kind}:${item.id}`] = {
        action: item.kind === 'MAINTENANCE' ? 'RETAIN' : 'RETAIN',
        recipientId: '',
      }
    }
    transferDecisions.value = defaults
  } catch (err) {
    transferError.value = err instanceof Error ? err.message : '调岗预览失败'
  } finally {
    transferBusy.value = false
  }
}

async function confirmMemberTransfer() {
  const member = transferMember.value
  const preview = transferPreview.value
  if (!member || !preview || transferBusy.value || !membershipManagerId.value) return
  if (!transferForm.value.reason.trim()) { transferError.value = '请填写调岗原因'; return }
  const decisions = preview.items.map(item => {
    const value = transferDecisions.value[`${item.kind}:${item.id}`] || { action: 'RETAIN', recipientId: '' }
    return {
      kind: item.kind,
      id: item.id,
      action: value.action,
      recipient_id: value.action === 'HANDOVER' ? value.recipientId.trim() : undefined,
    }
  })
  if (decisions.some(item => item.action === 'HANDOVER' && !item.recipient_id)) {
    transferError.value = '选择移交的项目必须填写接收人 ID'
    return
  }
  transferBusy.value = true
  transferError.value = ''
  try {
    await transferMembership(member.membership_id, membershipManagerId.value, member.etag || '"1"', {
      preview_id: preview.preview_id,
      new_department_id: transferForm.value.newDepartmentId,
      effective_at: preview.effective_at,
      decisions,
      reason: transferForm.value.reason.trim(),
    })
    toast(`已完成 ${member.person.display_name || member.person.id} 的调岗`)
    transferMember.value = null
    transferPreview.value = null
    await loadTree(selectedId.value)
  } catch (err) {
    transferError.value = err instanceof Error ? err.message : '调岗提交失败'
  } finally {
    transferBusy.value = false
  }
}

function decisionOptions(kind: string) {
  if (kind === 'MAINTENANCE') return ['RETAIN', 'HANDOVER']
  if (kind === 'APPLICATION') return ['RETAIN', 'HANDOVER']
  return ['RETAIN', 'REVOKE', 'HANDOVER']
}

function decisionLabel(action: string) {
  return { RETAIN: '保留', REVOKE: '收回', HANDOVER: '移交给' }[action] || action
}

async function loadRoles() {
  if (!canViewRoles.value || !rolesAssignmentId.value) return
  rolesLoading.value = true
  rolesError.value = ''
  try {
    const page = await listRoles(rolesAssignmentId.value)
    roles.value = page.items || []
    if (!assignmentForm.value.role_id && roles.value.length) {
      assignmentForm.value.role_id = roles.value[0].id
    }
  } catch (err) {
    rolesError.value = err instanceof Error ? err.message : '角色目录加载失败'
  } finally {
    rolesLoading.value = false
  }
}

async function loadAssignments() {
  if (!canManageAssignments.value || !assignmentManageId.value) return
  assignmentsLoading.value = true
  assignmentsError.value = ''
  try {
    const page = await listAssignments(assignmentManageId.value, { status: 'ACTIVE' })
    assignments.value = page.items || []
  } catch (err) {
    assignmentsError.value = err instanceof Error ? err.message : '任职列表加载失败'
  } finally {
    assignmentsLoading.value = false
  }
}

async function createAssignmentFromForm() {
  if (assignmentSaving.value || !assignmentManageId.value) return
  const form = assignmentForm.value
  if (!form.person_id.trim() || !form.role_id || !form.scope_id.trim()) {
    toast('请填写员工 ID、角色和范围 ID')
    return
  }
  assignmentSaving.value = true
  try {
    await createAssignment(assignmentManageId.value, {
      person_id: form.person_id.trim(),
      role_id: form.role_id,
      scope_kind: form.scope_kind,
      scope_id: form.scope_kind === 'ROOT' ? rootDepartmentId.value || form.scope_id.trim() : form.scope_id.trim(),
      include_descendants: form.scope_kind === 'DEPARTMENT' ? form.include_descendants : false,
    })
    toast('任职已授予')
    assignmentForm.value.person_id = ''
    assignmentForm.value.scope_id = ''
    await loadAssignments()
  } catch (err) {
    toast(err instanceof Error ? err.message : '任职授予失败')
  } finally {
    assignmentSaving.value = false
  }
}

async function revokeAssignmentRow(row: ApiAssignment) {
  if (!row.etag || assignmentSaving.value || !assignmentManageId.value) return
  assignmentSaving.value = true
  try {
    await revokeAssignment(row.id, assignmentManageId.value, row.etag)
    toast('任职已收回')
    await loadAssignments()
  } catch (err) {
    toast(err instanceof Error ? err.message : '任职收回失败')
  } finally {
    assignmentSaving.value = false
  }
}

const rootDepartmentId = computed(() => departments.value.find(dept => !dept.parent_id)?.id || '')

async function beginRename(role: ApiRole) {
  if (!renameAssignmentId.value) return
  roleEditing.value = role
  roleImpact.value = null
  roleNameInput.value = role.display_name
  roleError.value = ''
  try {
    roleImpact.value = await getRoleRenameImpact(role.id, renameAssignmentId.value)
  } catch (err) {
    roleError.value = err instanceof Error ? err.message : '改名影响预览失败'
  }
}

function cancelRename() {
  roleEditing.value = null
  roleImpact.value = null
  roleNameInput.value = ''
  roleError.value = ''
}

async function submitRename() {
  if (!roleEditing.value || !roleImpact.value || roleSaving.value || !renameAssignmentId.value) return
  const next = roleNameInput.value.trim()
  if (!next) { roleError.value = '请填写角色显示名称'; return }
  roleSaving.value = true
  roleError.value = ''
  try {
    const result = await renameRole(roleEditing.value.id, renameAssignmentId.value, roleImpact.value.etag, next)
    toast(`已更新角色显示名称：${result.display_name}`)
    cancelRename()
    await loadRoles()
    await loadApi()
  } catch (err) {
    roleError.value = err instanceof Error ? err.message : '角色改名失败'
  } finally {
    roleSaving.value = false
  }
}

async function cloneRoleRow(role: ApiRole) {
  if (!rolesAssignmentId.value) return
  const code = window.prompt('新角色编码（大写字母开头，2-40 位）', `${role.code}_COPY`)
  if (!code) return
  const name = window.prompt('新角色显示名称', `${role.display_name}（副本）`)
  if (!name) return
  try {
    await cloneRole(role.id, rolesAssignmentId.value, { code: code.trim(), display_name: name.trim() })
    toast('角色已复制（不会复制成员与历史）')
    await loadRoles()
  } catch (err) {
    toast(err instanceof Error ? err.message : '角色复制失败')
  }
}

async function disableRoleRow(role: ApiRole) {
  const assignmentId = (apiMe.value?.contexts || [])
    .find(context => context.capabilities.includes('role.disable'))?.assignment_id
  if (!assignmentId || !role.etag) return
  if ((role.affected_assignments || 0) > 0) {
    toast('该角色仍有有效任职，请先完成交接或收回任职')
    return
  }
  try {
    await disableRole(role.id, assignmentId, role.etag)
    toast('角色已停用（历史记录保留，名称仍参与唯一性比较）')
    await loadRoles()
  } catch (err) {
    toast(err instanceof Error ? err.message : '角色停用失败')
  }
}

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
  const management = roles.filter(role => role.scope_kind !== 'SELF' && role.scope_label !== '本人')
  return management.length ? management : roles.slice(0, 1)
}

function roleLabel(role: { display_name: string; scope_label: string }) {
  if (!role.scope_label || role.scope_label === '本人') return role.display_name
  return `${role.display_name} · ${role.scope_label}`
}

onMounted(() => { void loadTree(); void loadRoles(); void loadAssignments() })
watch(() => view.value?.assignment_id, () => { selectedId.value = ''; newParentId.value = ''; void loadTree(); void loadRoles(); void loadAssignments() })
watch(tab, value => {
  if (value === 'roles' && !roles.value.length) void loadRoles()
  if (value === 'assignments') { void loadAssignments(); if (!roles.value.length) void loadRoles() }
})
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

    <div v-if="canViewRoles || canManageAssignments" class="row org-tabs">
      <button type="button" :class="{ active: tab === 'org' }" :aria-pressed="tab === 'org'" @click="tab = 'org'"><Building2 :size="15"/>部门与成员</button>
      <button v-if="canViewRoles" type="button" :class="{ active: tab === 'roles' }" :aria-pressed="tab === 'roles'" @click="tab = 'roles'"><ShieldCheck :size="15"/>角色目录与改名</button>
      <button v-if="canManageAssignments" type="button" :class="{ active: tab === 'assignments' }" :aria-pressed="tab === 'assignments'" @click="tab = 'assignments'"><UserPlus :size="15"/>任职授权</button>
    </div>

    <div v-if="tab === 'roles' && canViewRoles" class="roles-panel">
      <div class="row panel-head">
        <strong><ShieldCheck :size="17"/>角色目录</strong>
        <span class="minor">改名只更新显示名，任职、权限、模板与范围保持不变</span>
      </div>
      <div v-if="rolesError" class="error-banner" role="alert">{{ rolesError }} <button type="button" @click="loadRoles">重试</button></div>
      <div v-if="rolesLoading" class="empty"><LoaderCircle class="spin" :size="18"/>正在加载角色…</div>
      <div v-else class="table-wrap">
        <table>
          <thead><tr><th>管理名称</th><th>显示名（可改名）</th><th>状态</th><th>有效任职</th><th>涉及范围</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="role in roles" :key="role.id">
              <td><code>{{ role.code }}</code><small class="minor block">{{ role.management_name }}</small></td>
              <td>
                <template v-if="roleEditing?.id === role.id">
                  <div class="rename-box">
                    <label :for="`rename-${role.id}`" class="sr-only">新显示名称</label>
                    <input :id="`rename-${role.id}`" v-model="roleNameInput" maxlength="40" @keydown.esc="cancelRename"/>
                    <div v-if="roleImpact" class="minor impact">
                      当前：{{ roleImpact.display_name }} · 影响 {{ roleImpact.affected_assignments }} 条有效任职、{{ roleImpact.affected_departments }} 个范围
                    </div>
                    <p v-if="roleError" class="error" role="alert">{{ roleError }}</p>
                    <div class="row rename-actions">
                      <button type="button" class="secondary small" @click="cancelRename">取消</button>
                      <button type="button" class="primary small" :disabled="roleSaving || !roleNameInput.trim()" @click="submitRename">
                        <LoaderCircle v-if="roleSaving" class="spin" :size="13"/>{{ roleSaving ? '保存中…' : '确认改名' }}
                      </button>
                    </div>
                  </div>
                </template>
                <template v-else>
                  <strong>{{ role.display_name }}</strong>
                  <small v-if="role.status === 'DISABLED'" class="minor block">已停用（仍参与名称唯一性比较）</small>
                </template>
              </td>
              <td>{{ role.status === 'ACTIVE' ? '启用' : '停用' }}</td>
              <td>{{ role.affected_assignments ?? 0 }}</td>
              <td>{{ role.affected_departments ?? 0 }}</td>
              <td>
                <div class="row role-actions">
                  <button v-if="canEditPolicy && policyEditingId !== role.id" type="button" class="secondary small" @click="beginPolicyEdit(role)">
                    编辑策略
                  </button>
                  <button v-if="canRenameRole && roleEditing?.id !== role.id" type="button" class="secondary small" @click="beginRename(role)">
                    <Pencil :size="13"/>改名
                  </button>
                  <button type="button" class="secondary small" @click="cloneRoleRow(role)">
                    <Copy :size="13"/>复制
                  </button>
                  <button v-if="role.status === 'ACTIVE'" type="button" class="secondary small danger-text" @click="disableRoleRow(role)">
                    <Ban :size="13"/>停用
                  </button>
                </div>
                <div v-if="policyEditingId === role.id" class="rename-box policy-box">
                  <label>权限键（逗号或空格分隔）<textarea v-model="policyPermissionsInput" rows="3"/></label>
                  <label>工作台模板键<textarea v-model="policyTemplatesInput" rows="2"/></label>
                  <p v-if="policyError" class="error" role="alert">{{ policyError }}</p>
                  <div class="row rename-actions">
                    <button type="button" class="secondary small" @click="policyEditingId = ''">取消</button>
                    <button type="button" class="primary small" :disabled="policySaving" @click="submitPolicy(role)">保存策略</button>
                  </div>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div v-if="tab === 'assignments' && canManageAssignments" class="roles-panel">
      <div class="row panel-head">
        <strong><UserPlus :size="17"/>任职授权</strong>
        <span class="minor">一次授予一条任职；不能授予超出当前任职范围的权限或范围</span>
      </div>
      <form class="assignment-form" @submit.prevent="createAssignmentFromForm">
        <label>员工 ID<input v-model.trim="assignmentForm.person_id" placeholder="如 p_zhou" required/></label>
        <label>角色
          <select v-model="assignmentForm.role_id" required>
            <option v-for="role in roles" :key="role.id" :value="role.id">{{ role.display_name }}（{{ role.management_name || role.code }}）</option>
          </select>
        </label>
        <label>范围类型
          <select v-model="assignmentForm.scope_kind">
            <option value="DEPARTMENT">部门</option>
            <option value="ROOT">全组织（ROOT）</option>
            <option value="SELF">本人（SELF）</option>
          </select>
        </label>
        <label>范围 ID
          <select v-if="assignmentForm.scope_kind === 'DEPARTMENT'" v-model="assignmentForm.scope_id">
            <option value="">请选择部门</option>
            <option v-for="dept in departments" :key="dept.id" :value="dept.id">{{ dept.name }}（{{ dept.code }}）</option>
          </select>
          <input v-else v-model.trim="assignmentForm.scope_id" :placeholder="assignmentForm.scope_kind === 'ROOT' ? `默认 ${rootDepartmentId || 'dep_root'}` : '员工 ID'"/>
        </label>
        <label v-if="assignmentForm.scope_kind === 'DEPARTMENT'" class="check-label"><input v-model="assignmentForm.include_descendants" type="checkbox"/>含下级部门</label>
        <button type="submit" class="primary small" :disabled="assignmentSaving">授予任职</button>
      </form>
      <div v-if="assignmentsError" class="error-banner" role="alert">{{ assignmentsError }} <button type="button" @click="loadAssignments">重试</button></div>
      <div v-if="assignmentsLoading" class="empty"><LoaderCircle class="spin" :size="18"/>正在加载任职…</div>
      <div v-else class="table-wrap">
        <table>
          <thead><tr><th>员工</th><th>角色</th><th>范围</th><th>含下级</th><th>状态</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="row in assignments" :key="row.id">
              <td><strong>{{ row.person?.display_name || row.person?.id || '—' }}</strong><small class="minor block">{{ row.person?.id }}</small></td>
              <td>{{ row.display_name || row.role_id }}<small class="minor block">{{ row.role_id }}</small></td>
              <td>{{ row.scope_label }}<small class="minor block">{{ row.scope_kind }} · {{ row.scope_id }}</small></td>
              <td>{{ row.include_descendants ? '是' : '否' }}</td>
              <td>{{ row.status === 'ACTIVE' ? '有效' : '已失效' }}</td>
              <td>
                <button v-if="row.status === 'ACTIVE'" type="button" class="secondary small danger-text" :disabled="assignmentSaving" @click="revokeAssignmentRow(row)">
                  <Trash2 :size="13"/>收回
                </button>
              </td>
            </tr>
            <tr v-if="!assignments.length"><td colspan="6" class="minor">当前范围内暂无有效任职</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <div v-if="tab === 'org'" class="org-layout">
      <div v-if="treeError" class="error-banner" role="alert">
        {{ treeError }} <button type="button" @click="loadTree()">重试</button>
      </div>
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

        <div v-if="selected && canManage && !adding" class="dept-actions">
          <div class="row dept-action-buttons">
            <button type="button" class="secondary small" @click="startDeptRename">改名</button>
            <button type="button" class="secondary small" @click="resetDeptAction(); deptAction = 'move'">移动</button>
            <button type="button" class="secondary small danger-text" @click="resetDeptAction(); deptAction = 'deactivate'">停用</button>
          </div>
          <div v-if="deptAction === 'rename'" class="dept-action-form">
            <label>新名称<input v-model="deptRenameInput" maxlength="40" placeholder="部门名称"/></label>
            <div class="row form-actions">
              <button type="button" class="secondary small" @click="resetDeptAction">取消</button>
              <button type="button" class="primary small" :disabled="deptActionBusy" @click="submitDeptRename">保存名称</button>
            </div>
          </div>
          <div v-else-if="deptAction === 'move'" class="dept-action-form">
            <label>目标上级
              <select v-model="deptMoveParentId">
                <option value="">请选择目标上级</option>
                <option v-for="node in tree.filter(n => n.dept.id !== selected?.id)" :key="node.dept.id" :value="node.dept.id">{{ node.dept.name }}（{{ node.dept.code }}）</option>
              </select>
            </label>
            <button type="button" class="secondary small" :disabled="deptActionBusy || !deptMoveParentId" @click="submitDeptMovePreview">预览影响</button>
            <div v-if="deptMovePreview" class="move-impact">
              <strong>移动前预览</strong>
              <p>受影响成员 {{ deptMovePreview.impact.members }} · 继承任职 {{ deptMovePreview.impact.inherited_assignments }} · 资产 {{ deptMovePreview.impact.affected_tools }} · 待办 {{ deptMovePreview.impact.pending_approvals }}</p>
              <label>原因<input v-model="deptReason" maxlength="300" placeholder="说明调整原因"/></label>
              <button type="button" class="primary small" :disabled="deptActionBusy" @click="confirmDeptMove">确认移动</button>
            </div>
          </div>
          <div v-else-if="deptAction === 'deactivate'" class="dept-action-form">
            <p class="minor">仍有活动子部门、成员、任职、资产、应用或待办时将被阻止。</p>
            <label>停用原因<input v-model="deptReason" maxlength="300" placeholder="说明停用原因"/></label>
            <div class="row form-actions">
              <button type="button" class="secondary small" @click="resetDeptAction">取消</button>
              <button type="button" class="primary small danger" :disabled="deptActionBusy" @click="submitDeptDeactivate">确认停用</button>
            </div>
          </div>
          <p v-if="deptActionError" class="error" role="alert">{{ deptActionError }}</p>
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
                <template v-if="member.valid_from"> · 主属自 {{ formatDate(member.valid_from) }}</template>
              </small>
            </span>
            <span class="role-list row">
              <span v-for="role in primaryRoles(member)" :key="role.assignment_id" class="role-chip">
                {{ roleLabel(role) }}
              </span>
            </span>
            <button
              v-if="canManage && membershipManagerId && member.etag"
              type="button"
              class="secondary small"
              @click="openMemberTransfer(member)"
            >调岗</button>
          </div>
          <div v-if="!members.length" class="empty">
            <Users :size="22"/>
            <p>该部门暂无直接成员</p>
          </div>
        </template>
      </section>
    </div>

    <div v-if="transferMember" class="transfer-modal-backdrop" @click.self="transferMember = null">
      <section class="transfer-modal" role="dialog" aria-modal="true" aria-label="成员调岗预览">
        <div class="row panel-head">
          <strong>{{ transferMember.person.display_name || transferMember.person.id }} · 调岗</strong>
          <button type="button" class="secondary small" @click="transferMember = null">关闭</button>
        </div>
        <div class="transfer-body">
          <p class="minor">当前主属：{{ transferMember.department?.name || selected?.name }} · 主属自 {{ formatDate(transferMember.valid_from) }}</p>
          <div class="transfer-grid">
            <label>目标部门
              <select v-model="transferForm.newDepartmentId" @change="transferPreview = null">
                <option value="">请选择目标部门</option>
                <option v-for="dept in allowedDepartments.filter(d => d.id !== selectedId && d.id !== transferMember?.department?.id)" :key="dept.id" :value="dept.id">{{ dept.name }}（{{ dept.code }}）</option>
              </select>
            </label>
            <label>生效时间
              <input v-model="transferForm.effectiveAt" type="datetime-local"/>
            </label>
            <label>调岗原因<input v-model="transferForm.reason" maxlength="300" placeholder="说明调岗背景"/></label>
          </div>
          <button type="button" class="secondary small" :disabled="transferBusy || !transferForm.newDepartmentId" @click="previewMemberTransfer">预览交接项</button>
          <div v-if="transferPreview" class="transfer-preview">
            <strong>调岗预览：{{ transferPreview.from_department?.name }} → {{ transferPreview.to_department?.name }}</strong>
            <p class="minor">生效时间 {{ formatDate(transferPreview.effective_at) }} · 待处理审批 {{ transferPreview.pending_approvals }} 项</p>
            <div v-if="transferPreview.items.length" class="decision-list">
              <div v-for="item in transferPreview.items" :key="`${item.kind}:${item.id}`" class="decision-row">
                <span><small>{{ item.kind }}</small> {{ item.label }}</span>
                <select v-model="transferDecisions[`${item.kind}:${item.id}`].action">
                  <option v-for="option in decisionOptions(item.kind)" :key="option" :value="option">{{ decisionLabel(option) }}</option>
                </select>
                <input
                  v-if="transferDecisions[`${item.kind}:${item.id}`]?.action === 'HANDOVER'"
                  v-model="transferDecisions[`${item.kind}:${item.id}`].recipientId"
                  placeholder="接收人 ID"
                />
              </div>
            </div>
            <p v-else class="minor">没有额外的任职、应用或维护项需要处理。</p>
            <button type="button" class="primary small" :disabled="transferBusy" @click="confirmMemberTransfer">确认调岗与交接</button>
          </div>
          <p v-if="transferError" class="error" role="alert">{{ transferError }}</p>
        </div>
      </section>
    </div>
  </main>
</template>

<style scoped>
.org-admin{max-width:1120px;margin-top:40px;padding-bottom:48px}
.org-tabs{gap:8px;margin-bottom:16px}.org-tabs button{display:flex;align-items:center;gap:6px;padding:7px 13px;border-radius:999px;border:1px solid var(--line);background:#fff;color:#525c6a;cursor:pointer;font-size:13px}.org-tabs button.active{background:#fff3ea;border-color:#f3c7ac;color:var(--orange);font-weight:650}
.roles-panel{border:1px solid var(--line);border-radius:14px;background:#fff;overflow:hidden}
.table-wrap{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:11px 14px;border-bottom:1px solid #f0f2f5;vertical-align:top}th{color:var(--muted);font-size:12px;font-weight:600}td strong{color:var(--ink)}.block{display:block;margin-top:3px}
.rename-box{display:grid;gap:6px;min-width:220px}.rename-box input{height:34px;border:1px solid #dfe3ea;border-radius:8px;padding:0 9px;font-size:13px}.impact{font-size:12px}.error{margin:0;color:#9c3424;font-size:12px}.rename-actions{gap:6px}.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
.role-actions{gap:5px;flex-wrap:wrap}.danger-text{color:#b42318}
.policy-box{min-width:280px;margin-top:8px;padding:8px;border:1px solid var(--line);border-radius:8px;background:#fafbfc}.policy-box label{display:grid;gap:4px;font-size:12px;color:#5d6675}.policy-box textarea{width:100%;border:1px solid #dfe3ea;border-radius:7px;padding:6px 8px;font-size:12px;font-family:ui-monospace,Consolas,monospace;resize:vertical}
.assignment-form{display:grid;grid-template-columns:repeat(4,minmax(0,1fr)) auto;gap:10px;padding:14px;border-bottom:1px solid var(--line);align-items:end;background:#fafbfc}
.assignment-form label{display:grid;gap:4px;font-size:12px;color:#5d6675}.assignment-form input,.assignment-form select{height:34px;border:1px solid #dfe3ea;border-radius:8px;padding:0 8px;font-size:13px;background:#fff;min-width:0;width:100%}
.assignment-form .check-label{display:flex;align-items:center;gap:5px;height:34px;font-size:12px}.assignment-form .check-label input{width:15px;height:15px;margin:0}
.dept-actions{padding:10px 12px;border-bottom:1px solid var(--line);background:#fafbfd;display:grid;gap:8px}
.dept-action-buttons{gap:6px;flex-wrap:wrap}.dept-action-form{display:grid;gap:7px}.dept-action-form label{display:grid;gap:4px;font-size:12px;color:#5d6675}.dept-action-form input,.dept-action-form select{height:32px;border:1px solid #dfe3ea;border-radius:7px;padding:0 8px;font-size:12px;background:#fff}.move-impact{display:grid;gap:6px;padding:9px;border:1px solid #f1d2bd;border-radius:8px;background:#fff8f3;font-size:12px}.move-impact p{margin:0;color:#7c2d12}.dept-action-form .danger{background:#b42318 !important}
.transfer-modal-backdrop{position:fixed;inset:0;background:#16162266;z-index:60;display:grid;place-items:center;padding:24px}
.transfer-modal{width:min(94vw,700px);max-height:84vh;overflow:auto;background:#fff;border-radius:14px;box-shadow:0 24px 80px #0e0f1b40}
.transfer-body{padding:14px 16px;display:grid;gap:10px}.transfer-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}.transfer-grid label{display:grid;gap:4px;font-size:12px;color:#5d6675}.transfer-grid label:last-child{grid-column:1/-1}.transfer-grid input,.transfer-grid select{height:34px;border:1px solid #dfe3ea;border-radius:8px;padding:0 8px;background:#fff;font-size:13px}
.transfer-preview{border:1px solid #f1d2bd;border-radius:10px;background:#fffaf5;padding:12px;display:grid;gap:8px}.transfer-preview p{margin:0}.decision-list{display:grid;gap:6px}.decision-row{display:grid;grid-template-columns:minmax(0,1fr) 110px 120px;gap:8px;align-items:center;font-size:12px}.decision-row select,.decision-row input{height:30px;border:1px solid #dfe3ea;border-radius:6px;padding:0 6px;font-size:12px;background:#fff}.decision-row span{overflow-wrap:anywhere}.error{margin:0;color:#9c3424;font-size:12px}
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
