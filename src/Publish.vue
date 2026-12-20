<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { ArrowLeft, ArrowRight, Check, FileUp, Link2, Save, Send, ShieldCheck, Users, X } from 'lucide-vue-next'
import { audiences, domains, extraFields, reviewScope, types, visibility, type Kind } from './model'
import { activeDraft, apiMe, areaInfo, catalog, closeModal, loadApi, me, mine, publishDirty, refreshDrafts, selected, storeDraft, toast, toSpace } from './store'
import { validateDraft } from './submission'
import { apiMode } from './api/config'
import {
  createTool,
  listDepartmentOptions,
  listDomains,
  patchVersion,
  submitPreview,
  submitVersion,
  uploadArtifact,
} from './api/client'
import {
  displayVersionChange,
  kindToApi,
  needsInheritedSourceConfirmation,
  payloadFromDraft,
  usesInheritedSource,
  versionSourceSnapshot,
} from './publishApi'
import type { ApiCheckSummary, ApiDepartment, ApiDomain, ApiSubmitPreview } from './api/types'
import AppIcon from './AppIcon.vue'

const d = activeDraft.value!
if (d.changeNote === undefined) d.changeNote = ''
if (d.sourceConfirmed === undefined) d.sourceConfirmed = Boolean(d.api?.sourceConfirmed)
const steps = ['基本信息', '接入说明', '范围确认']
const fields: Partial<Record<Kind, string[]>> = {}
const examples: Record<Kind, string[]> = {
  SKILL: ['如：支持 SKILL 的办公助手', '如：本周已完成的任务列表', '如：按项目分组的周报'],
  MCP: ['如：Streamable HTTP', '如：只读访问项目', '如：已授权的项目文档'],
  小工具: ['如：Windows、macOS', '如：解压后打开 index.html'],
  脚本: ['如：Python 3.12', '如：pandas；无依赖填「无」', '如：只在指定目录生成新文件'],
}
const apiDomains = ref<ApiDomain[]>([])
const apiDepartments = ref<ApiDepartment[]>([])
const pendingFile = ref<File | null>(null)
const busy = ref(false)
const error = ref('')
const savedAt = ref('')
const dirty = ref(false)
const preview = ref<ApiSubmitPreview | null>(null)
const previewError = ref('')
const confirmOwnership = ref(false)
const form = ref<HTMLFormElement>()

const isSubsequentVersion = computed(() => Boolean(
  apiMode && (d.api?.requiresChangeNote || d.api?.inheritedSource || d.api?.requiresSourceConfirmation),
))
const currentUsesInheritedSource = computed(() => usesInheritedSource(d))
const inheritedSourceLabel = computed(() => {
  const source = d.api?.initialSource
  if (!source) return ''
  if (source.type === 'URL') return `外链：${source.url || '未填写链接'}`
  if (source.type === 'FILE') {
    return `文件：${d.api?.artifactName || d.file?.name || '已上传附件'}`
  }
  return '未设置来源'
})
const updateNote = computed({
  get: () => d.changeNote || '',
  set: (value: string) => { d.changeNote = value },
})
const confirmInheritedSource = computed({
  get: () => Boolean(d.sourceConfirmed),
  set: (value: boolean) => { d.sourceConfirmed = value },
})
const previewChangeRows = computed(() => (preview.value?.changes || []).map(change => ({
  ...change,
  ...displayVersionChange(change),
})))

const ownDeptId = computed(() => apiMe.value?.department?.id || '')
const ownDeptName = computed(() => apiMe.value?.department?.name || me.value.domain)
const uploadPolicy = computed(() => apiMe.value?.upload_policy || {
  max_bytes: 10 * 1024 * 1024,
  extensions: ['.zip', '.md', '.txt', '.json', '.py', '.js', '.yml', '.yaml'],
  policy_revision: 1,
  check_level: 'BASIC',
})
const maxUploadLabel = computed(() => {
  const bytes = uploadPolicy.value.max_bytes
  return bytes >= 1024 * 1024 ? `${Math.round(bytes / 1024 / 1024)} MB` : `${Math.round(bytes / 1024)} KB`
})
const scope = computed(() => ({
  domain: apiMode ? ownDeptName.value : (selected.value?.domain ?? me.value.domain),
  limited: d.audience !== 'ORG',
  audience: d.audience,
  targets: d.targets,
}))

const deptChoices = computed(() => {
  if (!apiMode) {
    return domains
      .filter(name => name !== scope.value.domain)
      .map(name => ({ id: name, label: name }))
  }
  const own = ownDeptId.value
  const ownPath = own ? new Set(apiDepartments.value.find(item => item.id === own)?.path_ids || [own]) : new Set<string>()
  return apiDepartments.value
    .filter(dept => dept.id !== own && !ownPath.has(dept.id))
    .map(dept => ({
      id: dept.id,
      label: dept.name,
    }))
})

function targetLabel(id: string) {
  return deptChoices.value.find(item => item.id === id)?.label || id
}

const apiVisibility = computed(() => {
  if (d.audience === 'ORG') return '全组织'
  if (d.audience === 'OWNER_ONLY') return ownDeptName.value
  if (d.audience === 'OWNER_TREE') return `${ownDeptName.value}及下级`
  return [ownDeptName.value, ...d.targets.map(targetLabel)].join('、')
})

const dirtySignature = computed(() =>
  JSON.stringify([
    d.kind, d.name, d.version, d.desc, d.instructions, d.tags, d.area,
    d.manifest, d.mode, d.url, d.file?.name, d.file?.data,
    pendingFile.value ? [pendingFile.value.name, pendingFile.value.size, pendingFile.value.lastModified] : null,
    d.api?.artifactId || '',
    d.audience, d.targets, d.changeNote || '', Boolean(d.sourceConfirmed),
  ]),
)
const savedSignature = ref(dirtySignature.value)

watch(dirtySignature, (next) => {
  const changed = next !== savedSignature.value
  dirty.value = changed
  if (changed) {
    publishDirty.value = true
    if (apiMode && preview.value) {
      preview.value = null
      confirmOwnership.value = false
      previewError.value = '内容或范围已修改，请重新生成确认单后再提交'
    }
  }
})

function markSaved() {
  savedSignature.value = dirtySignature.value
  dirty.value = false
  publishDirty.value = false
}

onMounted(async () => {
  if (!apiMode) return
  try {
    const [domainPage, deptPage] = await Promise.all([listDomains(), listDepartmentOptions()])
    apiDomains.value = domainPage.items || []
    apiDepartments.value = deptPage.items || []
    if (!apiDomains.value.some(item => item.display_name === d.area)) {
      d.area = apiDomains.value[0]?.display_name || d.area
    }
    if (d.audience === 'SELECTED') {
      const validIds = new Set(deptChoices.value.map(item => item.id))
      d.targets = d.targets.filter(target => validIds.has(target))
    }
  } catch (err) {
    error.value = err instanceof Error ? err.message : '发布配置加载失败'
  }
})

function move(step: number, reason = '') {
  d.step = step
  error.value = reason
  void nextTick().then(() => {
    form.value?.closest('dialog')?.scrollTo(0, 0)
    form.value?.querySelector<HTMLElement>('.step')?.focus({ preventScroll: true })
  })
}

function switchType(kind: Kind) {
  fields[d.kind] = d.manifest.fields
  d.kind = kind
  d.manifest.fields = fields[kind] ?? []
  error.value = ''
}

function removeFile() {
  pendingFile.value = null
  d.file = undefined
  if (d.api) d.api = { ...d.api, artifactId: undefined, artifactName: undefined }
  error.value = ''
}

function localIssue() {
  if (!apiMode) return validateDraft(d, me.value, mine.value, d.step)
  const issue = validateDraft(d, me.value, mine.value, Math.min(d.step, 1))
  if (issue) return issue
  if (d.step >= 1 && apiMode && isSubsequentVersion.value && !(d.changeNote || '').trim()) {
    return { step: 1, message: '请填写本次更新说明' }
  }
  if (d.step >= 1 && apiMode && needsInheritedSourceConfirmation(d)) {
    return { step: 1, message: '请确认是否沿用上一版本的文件或外链来源' }
  }
  if (d.step >= 2 && d.audience === 'SELECTED' && !d.targets.length) {
    return { step: 2, message: '请至少选择一个其他部门' }
  }
  if (d.step >= 2 && d.audience === 'SELECTED') {
    for (const target of d.targets) {
      if (!deptChoices.value.some(item => item.id === target)) {
        return { step: 2, message: `已选部门 ${target} 已失效，请重新选择` }
      }
    }
  }
  return undefined
}

function checkText(summary?: ApiCheckSummary | null) {
  if (!summary) return '尚未检查'
  const isContent = summary.level === 'CONTENT'
  if (summary.state === 'PASSED') {
    return isContent ? '内容检查通过' : '基础格式检查通过，未做内容扫描'
  }
  if (summary.state === 'PENDING') return '检查中'
  if (summary.state === 'FAILED') return '检查未通过'
  if (summary.state === 'TIMEOUT') return '检查超时，可换文件重试'
  if (summary.state === 'NOT_CONNECTED') return '尚未接入内容检查'
  return summary.state
}

function blockerStep(blocker: ApiSubmitPreview['blockers'][number]) {
  const path = blocker.path || ''
  if (path.startsWith('audience')) return 2
  if (
    blocker.code === 'SOURCE_CONFIRMATION_REQUIRED'
    || blocker.code === 'CHANGE_NOTE_REQUIRED'
    || path.startsWith('source')
    || path === 'change_note'
    || path === 'source_confirmation'
    || path.startsWith('manifest')
    || path === 'instructions'
  ) {
    return 1
  }
  if (['name', 'summary', 'semver', 'kind', 'domain_id', 'tags'].includes(path)) return 0
  return 1
}

function returnFromBlockers() {
  const first = preview.value?.blockers?.[0]
  move(first ? blockerStep(first) : 1)
}

function submit() {
  if (busy.value) return
  const issue = localIssue()
  if (issue) return move(issue.step, issue.message)
  if (!apiMode) {
    if (d.step < 2) return move(d.step + 1)
    void save(true)
    return
  }
  if (d.step < 1) return move(d.step + 1)
  if (d.step === 1) {
    move(2)
    void preparePreview()
    return
  }
  if (!preview.value) {
    void preparePreview()
    return
  }
  if (!preview.value.can_submit) {
    error.value = preview.value.blockers.map(item => item.message).join('；') || '提交信息不完整，请检查后重试'
    return
  }
  if (preview.value.ownership_changed && !confirmOwnership.value) {
    error.value = '请先核对并勾选确认新的资产归属和可见范围'
    return
  }
  void submitForReview()
}

function save(send: boolean) {
  if (apiMode) {
    if (send) {
      if (d.step < 2) {
        move(d.step + 1)
        return
      }
      void submit()
      return
    }
    void saveDraftOnly()
    return
  }
  try { storeDraft(d, send) }
  catch (e) { error.value = e instanceof Error ? e.message : '保存失败，请稍后重试' }
}

async function persistApiDraft() {
  let artifactId = d.api?.artifactId
  if (d.mode === 'file') {
    if (pendingFile.value) {
      const uploaded = await uploadArtifact(pendingFile.value)
      artifactId = uploaded.id
      pendingFile.value = null
      d.file = { kind: 'file', name: uploaded.filename, data: 'uploaded' }
    }
    // Drafts may be incomplete; completeness is validated by submit-preview.
  } else {
    artifactId = undefined
  }
  const body = payloadFromDraft(d, {
    areaTitle: areaInfo(d.area).title,
    domains: apiDomains.value,
    departments: apiDepartments.value,
    artifactId,
  })
  let toolId = d.api?.toolId
  let versionId = d.api?.versionId
  let etag = d.api?.etag
  if (!toolId || !versionId) {
    const created = await createTool({ kind: kindToApi(d.kind) })
    toolId = created.tool_id
    versionId = created.version_id
    etag = `"${created.revision}"`
    d.targetId = toolId
    d.api = {
      toolId,
      versionId,
      revision: created.revision,
      etag,
      artifactId,
      artifactName: d.file?.name,
    }
  }
  const patched = await patchVersion(versionId, etag!, body)
  const patchedSource = versionSourceSnapshot(patched)
  const sourceConfirmed = Boolean(patched.source_confirmed)
  d.api = {
    toolId,
    versionId,
    revision: patched.revision,
    etag: patched.etag || `"${patched.revision}"`,
    artifactId: patchedSource.artifactId || undefined,
    artifactName: patched.artifact?.filename || d.file?.name,
    initialSource: patchedSource,
    inheritedSource: Boolean(patched.inherited_source),
    sourceConfirmed,
    requiresSourceConfirmation: Boolean(patched.requires_source_confirmation),
    requiresChangeNote: Boolean(patched.requires_change_note),
    returnedReason: patched.returned_reason || d.api?.returnedReason,
  }
  d.sourceConfirmed = sourceConfirmed
  if (patched.change_note !== undefined) d.changeNote = patched.change_note
  if (patched.returned_reason) d.reason = patched.returned_reason
  return { toolId, versionId, revision: patched.revision, etag: d.api.etag }
}

async function saveDraftOnly() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await persistApiDraft()
    savedAt.value = new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
    markSaved()
    toast('草稿已保存到服务器')
    await refreshDrafts()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '草稿保存失败，未写入服务器'
  } finally {
    busy.value = false
  }
}

async function preparePreview() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  previewError.value = ''
  try {
    const saved = await persistApiDraft()
    savedAt.value = new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
    markSaved()
    const result = await submitPreview(saved.versionId)
    preview.value = result
    confirmOwnership.value = false
    await refreshDrafts()
  } catch (err) {
    preview.value = null
    previewError.value = err instanceof Error ? err.message : '确认单生成失败，请重试'
    error.value = previewError.value
  } finally {
    busy.value = false
  }
}

async function submitForReview() {
  const current = preview.value
  if (!current || !d.api) return
  busy.value = true
  error.value = ''
  try {
    const result = await submitVersion(
      d.api.versionId!,
      d.api.etag!,
      current.preview_id,
      confirmOwnership.value,
    )
    const approvalState = result.approval?.state
    toast(approvalState === 'UNASSIGNED' ? '已提交，待分派审核人' : '已提交，待审核')
    publishDirty.value = false
    closeModal()
    toSpace('我的发布')
    await loadApi()
  } catch (err) {
    const message = err instanceof Error ? err.message : '提交失败，请稍后重试'
    error.value = message
    const status = err && typeof err === 'object' && 'status' in err ? Number((err as { status?: number }).status) : 0
    if ([409, 410, 412].includes(status)) {
      preview.value = null
      previewError.value = '确认单已失效，请重新生成确认单后再提交'
      confirmOwnership.value = false
    }
  } finally {
    busy.value = false
  }
}

function attach(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  input.value = ''
  error.value = ''
  if (apiMode) {
    const suffix = `.${(file.name.split('.').pop() || '').toLowerCase()}`
    const policy = uploadPolicy.value
    if (!file.size || file.size > policy.max_bytes) {
      error.value = `请选择大于 0 字节且不超过 ${maxUploadLabel.value} 的附件`
      return
    }
    if (!policy.extensions.includes(suffix)) {
      error.value = `允许的文件类型：${policy.extensions.join('、')}`
      return
    }
    pendingFile.value = file
    d.file = { kind: 'file', name: file.name, data: 'pending' }
    if (d.api) d.api = { ...d.api, artifactId: undefined, artifactName: undefined }
    return
  }
  d.file = undefined
  if (!file.size || file.size > 1024 * 1024) {
    error.value = '请选择大于 0 字节且不超过 1 MB 的演示文件'
    return
  }
  const reader = new FileReader()
  busy.value = true
  reader.onload = () => { d.file = { kind: 'file', name: file.name, data: String(reader.result).split(',')[1] } }
  reader.onerror = () => { error.value = '文件读取失败，请重新选择' }
  reader.onloadend = () => { busy.value = false }
  reader.readAsDataURL(file)
}
</script>

<template>
  <form class="publication" ref="form" novalidate @submit.prevent="submit" @input="error=''">
    <div class="pub-head row">
      <h2 id="dialog-name">{{ d.targetId ? '修改投稿' : '发布工具' }}</h2>
      <small>{{ apiMode ? ownDeptName : me.name }} · {{ apiMode ? ownDeptName : scope.domain }}</small>
      <small v-if="apiMode && savedAt" class="saved-at">已保存于 {{ savedAt }}</small>
      <small v-else-if="apiMode && dirty" class="saved-at dirty">有未保存修改</small>
    </div>
    <ol class="progress">
      <li v-for="(title, i) in steps" :key="title" :aria-current="i === d.step ? 'step' : undefined" :class="{ reached: i <= d.step }">
        <span><Check v-if="i < d.step" :size="14"/><template v-else>{{ i + 1 }}</template></span>{{ title }}
      </li>
    </ol>
    <p class="notice" v-if="selected?.reason || d.reason">退回原因：{{ selected?.reason || d.reason }}</p>
    <div v-if="d.step === 0" key="basic" class="step" tabindex="-1">
      <div><strong>工具类型</strong><div class="choices">
        <button v-for="k in types" type="button" :key="k" :aria-pressed="d.kind === k" @click="switchType(k)"><AppIcon :name="k"/>{{ k }}</button>
      </div></div>
      <div class="pair"><label>工具名称<input v-model.trim="d.name" maxlength="28" required placeholder="如：表格合并助手"/></label>
        <label>版本号<input v-model.trim="d.version" maxlength="20" required placeholder="1.0.0"/></label></div>
      <label>用途简介<textarea v-model.trim="d.desc" maxlength="100" rows="2" required placeholder="说明适合谁、能解决什么问题"/></label>
      <div class="pair meta-fields"><label>业务领域<select v-model="d.area"><option v-for="a in catalog" :key="a.id" :value="a.id">{{ a.title }}</option></select></label>
        <label>标签（选填）<input v-model="d.tags" maxlength="55" placeholder="用空格或逗号分隔，最多 5 个"/></label></div>
    </div>
    <div v-else-if="d.step === 1" key="source" class="step" tabindex="-1">
      <div v-if="apiMode && isSubsequentVersion" class="update-note panel-box">
        <label>
          本次更新说明
          <textarea
            v-model="updateNote"
            rows="3"
            maxlength="500"
            required
            placeholder="说明本版相对当前在架版本改了什么"
          />
        </label>
        <small class="minor">新版本通过审核并上架前，旧版本仍保持可分发；更新说明会随确认单和审批详情展示。</small>
      </div>
      <div class="source">
        <div class="row modes"><strong>工具来源</strong>
          <button v-for="m in (['url','file'] as const)" :key="m" type="button" :aria-pressed="d.mode === m" @click="d.mode = m; error = ''">
            <component :is="m === 'url' ? Link2 : FileUp" :size="16"/>{{ m === 'url' ? '提供链接' : '上传文件' }}
          </button>
        </div>
        <input v-if="d.mode === 'url'" required v-model.trim="d.url" type="url" placeholder="https://" aria-label="资源链接"/>
        <div v-else class="row upload">
          <label>{{ busy ? '正在处理…' : d.file?.name || (apiMode ? `选择附件（${uploadPolicy.extensions.join('/')}，最多 ${maxUploadLabel}）` : '选择本机演示文件（最多 1 MB）') }}
            <input type="file" :accept="apiMode ? uploadPolicy.extensions.join(',') : undefined" :disabled="busy" @change="attach"/>
          </label>
          <button type="button" v-if="d.file" class="icon-btn" aria-label="移除文件" @click="removeFile"><X :size="16"/></button>
        </div>
        <small v-if="apiMode" class="minor policy-note">
          当前策略：{{ uploadPolicy.check_level === 'CONTENT' ? '内容检查（CONTENT）' : '仅基础格式检查（扩展名、大小、非空与 SHA-256），不做内容扫描' }} · 策略版本 {{ uploadPolicy.policy_revision }}
        </small>
      </div>
      <div v-if="apiMode && currentUsesInheritedSource" class="inherited-source">
        <div>
          <strong>沿用上一版本来源</strong>
          <p class="minor">{{ inheritedSourceLabel }}</p>
        </div>
        <label>
          <input
            v-model="confirmInheritedSource"
            type="checkbox"
            :disabled="Boolean(d.api?.sourceConfirmed)"
          />
          我确认沿用当前在架版本的文件或外链来源
        </label>
        <small v-if="d.api?.sourceConfirmed" class="minor">已确认沿用，保存或提交时会继续使用该来源。</small>
        <small v-else class="minor">如不沿用，请直接更换上方来源；更换来源后按新来源提交，无需勾选本项。</small>
      </div>
      <div class="two"><label>适用环境<input v-model.trim="d.manifest.environment" required maxlength="100" placeholder="系统、客户端或版本要求"/></label>
        <label>数据访问声明<input v-model.trim="d.manifest.access" required maxlength="150" placeholder="如：仅本地读取所选文件"/></label></div>
      <div class="two specifics" :class="{ odd: extraFields[d.kind].length === 3 }">
        <label v-for="(field, i) in extraFields[d.kind]" :key="field">{{ field }}<input required maxlength="240" v-model.trim="d.manifest.fields[i]" :placeholder="examples[d.kind][i]"/></label>
      </div>
      <label>使用说明<textarea v-model.trim="d.instructions" required rows="3" maxlength="3000" placeholder="说明安装、配置和使用步骤"/></label>
    </div>
    <div v-else key="confirm" class="step" tabindex="-1">
      <div class="summary row"><AppIcon :name="d.kind"/><div><strong>{{ d.name || '未命名工具' }}</strong><small>v{{ d.version || '—' }} · {{ d.kind }} · {{ areaInfo(d.area).title || '未选择领域' }}</small></div></div>

      <div v-if="apiMode" class="panel-box">
        <strong>共享与审核范围</strong>
        <div class="choices scopes">
          <button v-for="(text, key) in audiences" :key="key" type="button" :aria-pressed="d.audience === key" @click="d.audience = key; error = ''">{{ text }}</button>
        </div>
        <div v-if="d.audience === 'SELECTED'" class="teams team-options">
          <label v-for="dept in deptChoices" :key="dept.id">
            <input type="checkbox" :value="dept.id" v-model="d.targets"/>{{ dept.label }}
          </label>
        </div>
        <small class="minor">共享对象与审批范围由服务端按当前组织树与拟分发范围计算。修改范围后需要重新生成确认单。</small>
      </div>

      <template v-if="!apiMode">
        <dl><dt>所属团队</dt><dd>{{ scope.domain }} · {{ me.name }}</dd><dt>工具来源</dt><dd>{{ d.mode === 'file' ? d.file?.name : d.url }}</dd></dl>
        <div><strong>可见范围</strong><div class="choices scopes">
          <button v-for="(text, key) in audiences" :key="key" type="button" :aria-pressed="d.audience === key" @click="d.audience = key; error = ''">{{ text }}</button>
        </div></div>
        <div v-if="d.audience === 'SELECTED'" class="teams row"><label v-for="t in deptChoices" :key="t.id"><input type="checkbox" :value="t.id" v-model="d.targets"/>{{ t.label }}</label></div>
        <div class="routing">
          <div class="row"><Users :size="17"/>可见团队<strong>{{ visibility(scope) }}</strong></div>
          <div class="row"><ShieldCheck :size="17"/>审核范围<strong>{{ reviewScope(scope) }} · 独立审核</strong></div>
        </div>
      </template>

      <template v-else>
        <div v-if="busy && !preview" class="preview-loading"><span class="spinner" aria-hidden="true"/>正在保存草稿并生成服务端确认单…</div>
        <div v-else-if="previewError && !preview" class="preview-error" role="alert">
          <p>{{ previewError }}</p>
          <button type="button" class="secondary" :disabled="busy" @click="preparePreview">重试生成确认单</button>
        </div>
        <template v-else-if="preview">
          <section class="server-preview" aria-label="服务端提交确认单">
            <div class="row preview-head">
              <div>
                <h3>确认发布申请</h3>
                <small class="minor">尚未上架 · 确认单有效期至 {{ new Date(preview.expires_at).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }) }}</small>
              </div>
              <span class="status-chip">草稿已保存</span>
            </div>
            <dl>
              <dt>资产归属</dt>
              <dd>
                <template v-if="preview.ownership_changed && preview.previous_owner_department">
                  <span class="old-value">{{ preview.previous_owner_department.name }}</span> →
                </template>
                <strong>{{ preview.owner_department?.name || '—' }}</strong>
                <template v-if="preview.maintainer"> · 维护人 {{ preview.maintainer.display_name }}</template>
              </dd>
              <dt>直接共享</dt>
              <dd>{{ preview.audience_summary?.direct_label || '—' }}</dd>
              <dt>上级继承</dt>
              <dd>{{ preview.audience_summary?.inherited_label || '无上级继承读者' }}</dd>
              <dt>审批范围</dt>
              <dd>{{ preview.approval_scope?.label || '—' }} · {{ preview.reviewer_status === 'AVAILABLE' ? '有可用审核人' : '暂无可审核人，将进入待分派' }}</dd>
              <dt>附件检查</dt>
              <dd>{{ d.mode === 'file' ? checkText(preview.check_summary) : '外链资源，无附件（不代管、不执行外链）' }}</dd>
            </dl>
            <div v-if="preview.changes?.length" class="changes">
              <strong>与当前在架版的差异</strong>
              <ul>
                <li v-for="change in previewChangeRows" :key="change.field">
                  {{ change.label || change.field }}：{{ change.before }} → {{ change.after }}
                </li>
              </ul>
            </div>
            <div v-if="preview.ownership_changed" class="ownership-confirm" role="group" aria-label="归属变化确认">
              <strong>归属已变化，请核对</strong>
              <p>
                原归属：{{ preview.previous_owner_department?.name || '—' }} →
                新归属：{{ preview.owner_department?.name || '—' }}
              </p>
              <label>
                <input type="checkbox" v-model="confirmOwnership"/>
                我已核对新的归属和可见范围
              </label>
            </div>
            <div v-if="preview.blockers?.length" class="blockers" role="alert">
              <strong>还不能提交：</strong>
              <ul><li v-for="blocker in preview.blockers" :key="blocker.path">{{ blocker.message }}</li></ul>
            </div>
            <div class="row preview-actions">
              <button
                v-if="preview.blockers?.length"
                type="button"
                class="secondary small-btn"
                :disabled="busy"
                @click="returnFromBlockers"
              >
                返回修改
              </button>
              <button type="button" class="secondary small-btn" :disabled="busy" @click="preparePreview">重新生成确认单</button>
            </div>
          </section>
        </template>
        <div v-else class="preview-error">
          <p class="minor">尚未生成服务端确认单。请点击“生成确认单”核对最终归属与共享范围。</p>
          <button type="button" class="secondary" :disabled="busy" @click="preparePreview">生成确认单</button>
        </div>
      </template>
      <small>提交后进入独立审核，审核通过后才会出现在集市；请勿提交敏感内容。</small>
    </div>
    <footer>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <p v-else-if="apiMode && dirty" class="dirty-note">有未保存修改，保存草稿或生成确认单后才会写入服务器。</p>
      <div class="row commands">
        <button type="button" class="row draft-btn" @click="save(false)" :disabled="busy"><Save :size="16"/>保存草稿</button>
        <button v-if="d.step" type="button" class="secondary" @click="move(d.step - 1)" :disabled="busy"><ArrowLeft :size="16"/>上一步</button>
        <button
          type="submit"
          class="primary"
          :disabled="busy || (apiMode && d.step === 2 && preview?.ownership_changed && !confirmOwnership)"
        >
          <template v-if="d.step < 1">下一步</template>
          <template v-else-if="d.step === 1 && apiMode">生成确认单</template>
          <template v-else-if="d.step < 2">下一步</template>
          <template v-else>确认提交审核</template>
          <component :is="d.step < 1 || (d.step === 1 && !apiMode) ? ArrowRight : Send" :size="16"/>
        </button>
      </div>
    </footer>
  </form>
</template>

<style scoped>
.publication{--pad:29px;display:grid;grid-template-columns:minmax(0,1fr);gap:18px;overflow-wrap:anywhere;padding:var(--pad) var(--pad) 0}
.pub-head{gap:14px;flex-wrap:wrap;padding-right:32px}.saved-at{margin-left:auto;color:#6b7280;font-size:12px}.saved-at.dirty{color:#b45309}
.progress{display:flex;padding:0;list-style:none;margin:2px 0 5px;color:#787f8d}
.progress li{display:flex;align-items:center;gap:7px;white-space:nowrap;font-weight:550}.progress li:not(:last-child){flex:1}
.progress li:not(:last-child):after{content:'';height:1px;background:#e2e5e9;flex:1;margin:0 13px 0 6px}
.progress li.reached:not([aria-current]):after{background:#ffb997}.progress span{width:24px;height:24px;border-radius:50%;background:#f0f2f5;display:grid;place-items:center;font-size:12px;font-weight:650}
.progress .reached{color:#b84307}.reached span{background:#ffede3}.progress [aria-current] span{color:white;background:var(--orange)}
.step{display:grid;gap:16px;outline:0;animation:arrive .23s ease-out;grid-template-columns:minmax(0,1fr)}
.pair,.two,.choices{display:grid;grid-template-columns:2.1fr 1fr;gap:14px}.meta-fields{grid-template-columns:1fr 1.65fr}.two{grid-template-columns:repeat(2,minmax(0,1fr))}.odd label:first-child{grid-column:1/-1}
label{display:grid;gap:7px;min-width:0}label,strong{font-weight:580}.choices{grid-template-columns:repeat(4,minmax(0,1fr));margin-top:9px;gap:10px}
.choices button,.modes button{display:flex;align-items:center;justify-content:center;gap:8px;--icon:25px;border:1px solid #e2e4e8;border-radius:7px;height:51px;font-weight:550}
.choices button:hover,.modes button:hover{background:#fafafa}.choices button[aria-pressed=true],.modes button[aria-pressed=true]{background:#fff5ef;border-color:#ff996d;color:#b84307}
.source{display:grid;gap:9px}.modes{gap:8px}.modes strong{margin-right:6px}.modes button{font-size:13px;height:32px;padding:0 10px;gap:5px}
.upload{position:relative;line-height:1.5;border:1px dashed #d7dbe2;border-radius:8px}.upload label{cursor:pointer;text-align:center;color:#727989;flex:1;position:relative;padding:16px}.upload input{position:absolute;inset:0;opacity:0;cursor:pointer}.upload:focus-within{outline:2px solid var(--orange)}
.scopes button{height:39px;font-size:13px}.summary{gap:12px;--icon:44px}.summary strong{font-size:17px}.summary small{display:block;margin-top:3px}
dl{display:grid;grid-template-columns:70px minmax(0,1fr);margin:0;gap:10px;color:#626a76}dd{margin:0;color:#313846}.teams{flex-wrap:wrap;gap:14px}.teams label{display:flex;align-items:center;font-weight:450;cursor:pointer}.teams input{width:16px;height:16px;margin:0;box-shadow:none}
.team-options{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px 12px;margin-top:10px}
.routing{padding:16px;background:#f7f8fa;display:grid;gap:12px;border-radius:8px;color:#606776}.routing div{gap:8px;flex-wrap:wrap}.routing strong{margin-left:auto;color:#313946}
.panel-box{padding:14px 16px;border:1px solid var(--line);border-radius:10px;background:#fafbfc;display:grid;gap:4px}
.panel-box .choices{grid-template-columns:repeat(4,minmax(0,1fr))}
.update-note{background:#fffaf5;border-color:#f1d2bd}.update-note textarea{width:100%;border:1px solid #dfe3ea;border-radius:8px;padding:9px 11px;font:inherit;resize:vertical;box-sizing:border-box;background:#fff}
.inherited-source{padding:12px 14px;border-radius:9px;background:#f7f8fa;display:grid;gap:8px;font-size:13px}.inherited-source p{margin:3px 0 0}.inherited-source label{display:flex;align-items:center;gap:8px;font-weight:600;cursor:pointer}.inherited-source input{width:16px;height:16px;margin:0}
.server-preview{padding:16px;border:1px solid #f1d2bd;border-radius:12px;background:#fffaf5;display:grid;gap:12px}
.preview-head{justify-content:space-between;align-items:flex-start;gap:10px}.preview-head h3{margin:0 0 3px;font-size:16px}
.status-chip{font-size:11px;padding:3px 8px;border-radius:999px;background:#fff1e5;color:#9a3d0c;white-space:nowrap}
.old-value{text-decoration:line-through;color:#8a5a44}
.ownership-confirm{padding:12px;border-radius:8px;background:#fff1e7;color:#7c2d12;display:grid;gap:6px;font-size:13px}
.ownership-confirm p{margin:0}.ownership-confirm label{display:flex;align-items:center;gap:8px;font-weight:600;cursor:pointer}.ownership-confirm input{width:16px;height:16px;margin:0}
.changes{padding:11px 13px;border-radius:8px;background:#f5f8fc;color:#29435c;font-size:13px}.changes ul{margin:6px 0 0;padding-left:18px;line-height:1.7}
.blockers{padding:11px 13px;border-radius:8px;background:#fff1ef;color:#9c3424;font-size:13px}.blockers ul{margin:6px 0 0;padding-left:18px}
.preview-error{display:grid;gap:10px;padding:13px;border-radius:9px;background:#fff4ed;color:#9c3424;font-size:13px}.preview-error p{margin:0}
.preview-loading{display:flex;align-items:center;gap:10px;padding:14px;border-radius:9px;background:#f7f8fa;color:#4b5563;font-size:13px}
.spinner{width:16px;height:16px;border:2px solid #e5e7eb;border-top-color:var(--orange);border-radius:50%;display:inline-block;animation:spin 1s linear infinite}
.small-btn{justify-self:start;height:32px;font-size:12px;padding:0 10px}
.preview-actions{justify-content:flex-start;gap:8px;flex-wrap:wrap}
.policy-note{display:block;line-height:1.6}
footer{position:sticky;bottom:0;background:white;border-top:1px solid var(--line);margin:3px calc(-1 * var(--pad)) 0;padding:16px var(--pad);z-index:1}
.commands{gap:10px}.draft-btn{gap:6px;margin-right:auto;color:#505968}.draft-btn:hover{color:var(--orange)}.notice,.error{color:#b64314;background:#fff4ed;border-radius:6px;padding:10px 13px;font-size:13px}.error{margin-bottom:12px}.dirty-note{color:#92400e;font-size:12px;margin:0 0 8px}
@keyframes spin{to{transform:rotate(360deg)}}
@media(max-width:680px){.publication{--pad:17px;gap:14px}.pub-head{gap:7px}.progress li{font-size:12px;gap:4px}.progress li:not(:last-child):after{margin:0 5px 0 1px}.progress span{width:19px;height:19px;font-size:11px}.choices,.panel-box .choices{grid-template-columns:repeat(2,minmax(0,1fr));gap:7px}.choices button{height:40px;--icon:22px}.pair,.two{grid-template-columns:minmax(0,1fr);gap:12px}.pair:not(.meta-fields){grid-template-columns:1.8fr 1fr}.commands{gap:6px}.commands button{font-size:13px;gap:4px}.commands .secondary,.commands .primary{padding:0 10px}.modes button{padding:0 6px}.step{gap:13px}footer{bottom:-21px;margin-bottom:-21px;padding-block:12px}.team-options{grid-template-columns:minmax(0,1fr)}}
@media(max-width:380px){.progress li{font-size:11px}.commands svg,.modes svg{display:none}.commands button{font-size:12px}.commands .primary,.commands .secondary{padding:0 8px}.pub-head small{font-size:11px}.routing{font-size:12px;padding:10px}.modes{gap:4px}}
.publication footer{bottom:0;margin-bottom:0}
</style>
