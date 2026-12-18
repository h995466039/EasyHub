<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { ArrowLeft, ArrowRight, Check, FileUp, Link2, Save, Send, ShieldCheck, Users, X } from 'lucide-vue-next'
import { audiences, domains, extraFields, reviewScope, types, visibility, type Kind } from './model'
import { activeDraft, apiMe, closeModal, loadApi, me, mine, refreshDrafts, selected, storeDraft, toast, toSpace } from './store'
import { validateDraft } from './submission'
import { catalog, areaInfo } from './store'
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
import { kindToApi, payloadFromDraft } from './publishApi'
import type { ApiDepartment, ApiDomain } from './api/types'
import AppIcon from './AppIcon.vue'

const d = activeDraft.value!
const steps = ['基本信息','接入说明','范围确认']
const fields:Partial<Record<Kind,string[]>> = {}
const examples: Record<Kind,string[]> = {
  SKILL:['如：支持 SKILL 的办公助手','如：本周已完成的任务列表','如：按项目分组的周报'],
  MCP:['如：Streamable HTTP','如：只读访问项目','如：已授权的项目文档'],
  小工具:['如：Windows、macOS','如：解压后打开 index.html'],
  脚本:['如：Python 3.12','如：pandas；无依赖填「无」','如：只在指定目录生成新文件'],
}
const apiDomains = ref<ApiDomain[]>([])
const apiDepartments = ref<ApiDepartment[]>([])
const pendingFile = ref<File | null>(null)
const ownDept = computed(() => apiMe.value?.department?.name || me.value.domain)
const scope = computed(()=>({domain: apiMode ? ownDept.value : (selected.value?.domain ?? me.value.domain),limited:d.audience!=='ORG',audience:d.audience,targets:d.targets}))
const others = domains.filter(t=>t!==scope.value.domain)
const deptChoices = computed(() => {
  if (!apiMode) return others
  const departments = apiDepartments.value
  const own = departments.find(dept => dept.name === ownDept.value)
  const ownPath = own?.path_ids || (own ? [own.id] : [])
  return departments
    .filter(dept => dept.name !== ownDept.value && !ownPath.includes(dept.id))
    .map(dept => dept.name)
})
const apiVisibility = computed(() => {
  if (d.audience === 'ORG') return '全部门'
  if (d.audience === 'OWNER_ONLY') return ownDept.value
  if (d.audience === 'OWNER_TREE') return `${ownDept.value}及下级`
  return [ownDept.value, ...d.targets].join('、')
})
const apiReviewScope = computed(() => {
  const departments = apiDepartments.value
  const own = departments.find(dept => dept.name === ownDept.value)
  const root = departments.find(dept => !dept.parent_id)
  if (d.audience === 'ORG') return root?.name || '数据通信维护部'
  if (d.audience === 'OWNER_ONLY' || d.audience === 'OWNER_TREE') return ownDept.value
  const targets = [own, ...d.targets.map(name => departments.find(dept => dept.name === name))]
    .filter((dept): dept is ApiDepartment => Boolean(dept))
  if (!targets.length) return ownDept.value
  let common = [...(targets[0].path_ids || [targets[0].id])]
  for (const target of targets.slice(1)) {
    const path = target.path_ids || [target.id]
    common = common.filter(id => path.includes(id))
  }
  const lca = departments.find(dept => dept.id === common[common.length - 1])
  return lca?.name || ownDept.value
})
const busy = ref(false)
const error = ref('')
const form = ref<HTMLFormElement>()

const ALLOWED_EXTENSIONS = ['.zip', '.md', '.txt', '.json', '.py', '.js', '.yml', '.yaml']

onMounted(async () => {
  if (!apiMode) return
  try {
    const [domainPage, deptPage] = await Promise.all([listDomains(), listDepartmentOptions()])
    apiDomains.value = domainPage.items || []
    apiDepartments.value = deptPage.items || []
  } catch (err) {
    error.value = err instanceof Error ? err.message : '发布配置加载失败'
  }
})

function switchType(kind:Kind) {
  fields[d.kind]=d.manifest.fields
  d.kind=kind; d.manifest.fields=fields[kind] ?? []; error.value=''
}
async function move(step:number, reason='') {
  d.step=step; error.value=reason
  await nextTick()
  form.value?.closest('dialog')?.scrollTo(0,0)
  form.value?.querySelector<HTMLElement>('.step')?.focus({preventScroll:true})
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
  if (d.step === 2 && d.audience === 'SELECTED' && !d.targets.length) {
    return { step: 2, message: '请至少选择一个其他团队' }
  }
  return undefined
}
function submit() {
  if (busy.value) return
  const issue=localIssue()
  if (issue) return move(issue.step,issue.message)
  if (d.step<2) return move(d.step+1)
  void save(true)
}
function save(send:boolean) {
  if (apiMode) return saveApi(send)
  try { storeDraft(d,send) }
  catch (e) { error.value=e instanceof Error?e.message:'保存失败，请稍后重试' }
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
    if (!artifactId) throw new Error('请先上传工具附件')
  } else {
    artifactId = undefined
  }
  const areaTitle = areaInfo(d.area).title
  const body = payloadFromDraft(d, {
    areaTitle,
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
  d.api = {
    toolId,
    versionId,
    revision: patched.revision,
    etag: patched.etag || `"${patched.revision}"`,
    artifactId: patched.source?.artifact_id || artifactId,
    artifactName: patched.artifact?.filename || d.file?.name,
  }
  return { toolId, versionId, revision: patched.revision, etag: d.api.etag }
}
async function saveApi(send: boolean) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const saved = await persistApiDraft()
    if (!send) {
      toast('草稿已保存到服务器')
      await refreshDrafts()
      return
    }
    const preview = await submitPreview(saved.versionId)
    if (!preview.can_submit) {
      error.value = preview.blockers.map(item => item.message).join('；') || '提交信息不完整，请检查后重试'
      return
    }
    await submitVersion(
      saved.versionId,
      saved.etag,
      preview.preview_id,
      Boolean(preview.ownership_changed),
    )
    toast('已提交审核')
    await loadApi()
    closeModal()
    toSpace('我的发布')
  } catch (err) {
    error.value = err instanceof Error ? err.message : '保存或提交失败，请稍后重试'
  } finally {
    busy.value = false
  }
}
function attach(event:Event) {
  const input=event.target as HTMLInputElement
  const file=input.files?.[0]
  if (!file) return
  input.value=''; error.value=''
  if (apiMode) {
    const suffix = `.${(file.name.split('.').pop() || '').toLowerCase()}`
    if (!file.size || file.size > 10 * 1024 * 1024) {
      error.value='请选择大于 0 字节且不超过 10 MB 的附件'; return
    }
    if (!ALLOWED_EXTENSIONS.includes(suffix)) {
      error.value=`允许的文件类型：${ALLOWED_EXTENSIONS.join('、')}`; return
    }
    pendingFile.value = file
    d.file = { kind:'file', name:file.name, data:'pending' }
    if (d.api) d.api = { ...d.api, artifactId: undefined, artifactName: undefined }
    return
  }
  d.file=undefined
  if (!file.size || file.size>1024*1024) { error.value='请选择大于 0 字节且不超过 1 MB 的演示文件'; return }
  const reader=new FileReader()
  busy.value=true
  reader.onload=()=>d.file={kind:'file',name:file.name,data:String(reader.result).split(',')[1]}
  reader.onerror=()=>error.value='文件读取失败，请重新选择'
  reader.onloadend=()=>busy.value=false
  reader.readAsDataURL(file)
}
</script>

<template>
  <form class="publication" ref="form" novalidate @submit.prevent="submit" @input="error=''">
    <div class="pub-head row"><h2 id="dialog-name">{{ d.targetId?'修改投稿':'发布工具' }}</h2><small>{{ me.name }} · {{ scope.domain }}</small></div>
    <ol class="progress">
      <li v-for="(title,i) in steps" :key="title" :aria-current="i===d.step?'step':undefined" :class="{reached:i<=d.step}">
        <span><Check v-if="i<d.step" :size="14"/><template v-else>{{ i+1 }}</template></span>{{ title }}
      </li>
    </ol>
    <p class="notice" v-if="selected?.reason">退回原因：{{ selected.reason }}</p>
    <div v-if="d.step===0" key="basic" class="step" tabindex="-1">
      <div><strong>工具类型</strong><div class="choices">
        <button v-for="k in types" type="button" :key="k" :aria-pressed="d.kind===k" @click="switchType(k)"><AppIcon :name="k"/>{{ k }}</button>
      </div></div>
      <div class="pair"><label>工具名称<input v-model.trim="d.name" maxlength="28" required placeholder="如：表格合并助手"/></label>
        <label>版本号<input v-model.trim="d.version" maxlength="20" required placeholder="1.0.0"/></label></div>
      <label>用途简介<textarea v-model.trim="d.desc" maxlength="100" rows="2" required placeholder="说明适合谁、能解决什么问题"/></label>
      <div class="pair meta-fields"><label>业务领域<select v-model="d.area"><option v-for="a in catalog" :key="a.id" :value="a.id">{{ a.title }}</option></select></label>
        <label>标签（选填）<input v-model="d.tags" maxlength="55" placeholder="用空格或逗号分隔，最多 5 个"/></label></div>
    </div>
    <div v-else-if="d.step===1" key="source" class="step" tabindex="-1">
      <div class="source">
        <div class="row modes"><strong>工具来源</strong>
          <button v-for="m in (['url','file'] as const)" :key="m" type="button" :aria-pressed="d.mode===m" @click="d.mode=m;error=''">
            <component :is="m==='url'?Link2:FileUp" :size="16"/>{{ m==='url'?'提供链接':'上传文件' }}
          </button>
        </div>
        <input v-if="d.mode==='url'" required v-model.trim="d.url" type="url" placeholder="https://" aria-label="资源链接"/>
        <div v-else class="row upload"><label>{{ busy?'正在处理…':d.file?.name || (apiMode ? '选择附件（zip/md/txt/json/py/js/yml/yaml，最多 10 MB）' : '选择本机演示文件（最多 1 MB）') }}<input type="file" :accept="apiMode ? ALLOWED_EXTENSIONS.join(',') : undefined" :disabled="busy" @change="attach"/></label>
          <button type="button" v-if="d.file" class="icon-btn" aria-label="移除文件" @click="removeFile"><X :size="16"/></button>
        </div>
      </div>
      <div class="two"><label>适用环境<input v-model.trim="d.manifest.environment" required maxlength="100" placeholder="系统、客户端或版本要求"/></label>
        <label>数据访问声明<input v-model.trim="d.manifest.access" required maxlength="150" placeholder="如：仅本地读取所选文件"/></label></div>
      <div class="two specifics" :class="{odd:extraFields[d.kind].length===3}">
        <label v-for="(field,i) in extraFields[d.kind]" :key="field">{{ field }}<input required maxlength="240" v-model.trim="d.manifest.fields[i]" :placeholder="examples[d.kind][i]"/></label>
      </div>
      <label>使用说明<textarea v-model.trim="d.instructions" required rows="3" maxlength="3000" placeholder="说明安装、配置和使用步骤"/></label>
    </div>
    <div v-else key="confirm" class="step" tabindex="-1">
      <div class="summary row"><AppIcon :name="d.kind"/><div><strong>{{ d.name }}</strong><small>v{{ d.version }} · {{ d.kind }} · {{ areaInfo(d.area).title }}</small></div></div>
      <dl><dt>所属团队</dt><dd>{{ scope.domain }} · {{ me.name }}</dd><dt>工具来源</dt><dd>{{ d.mode==='file'?d.file?.name:d.url }}</dd></dl>
      <div><strong>可见范围</strong><div class="choices scopes">
        <button v-for="(text,key) in audiences" :key="key" type="button" :aria-pressed="d.audience===key" @click="d.audience=key;error=''">{{ text }}</button>
      </div></div>
      <div v-if="d.audience==='SELECTED'" class="teams row"><label v-for="t in deptChoices" :key="t"><input type="checkbox" :value="t" v-model="d.targets"/>{{ t }}</label></div>
      <div class="routing"><div class="row"><Users :size="17"/>可见团队<strong>{{ apiMode ? apiVisibility : visibility(scope) }}</strong></div>
        <div class="row"><ShieldCheck :size="17"/>审核范围<strong>{{ apiMode ? apiReviewScope : reviewScope(scope) }} · 独立审核</strong></div></div>
      <small>提交后进入独立审核，审核通过后才会出现在集市；请勿提交敏感内容。</small>
    </div>
    <footer>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <div class="row commands">
        <button type="button" class="row draft-btn" @click="save(false)" :disabled="busy"><Save :size="16"/>保存草稿</button>
        <button v-if="d.step" type="button" class="secondary" @click="move(d.step-1)" :disabled="busy"><ArrowLeft :size="16"/>上一步</button>
        <button type="submit" class="primary" :disabled="busy">{{ d.step<2?'下一步':'提交审核' }}<component :is="d.step<2?ArrowRight:Send" :size="16"/></button>
      </div>
    </footer>
  </form>
</template>

<style scoped>
.publication{--pad:29px;display:grid;grid-template-columns:minmax(0,1fr);gap:18px;overflow-wrap:anywhere;padding:var(--pad) var(--pad) 0}
.pub-head{gap:14px;flex-wrap:wrap;padding-right:32px}.progress{display:flex;padding:0;list-style:none;margin:2px 0 5px;color:#787f8d}
.progress li{display:flex;align-items:center;gap:7px;white-space:nowrap;font-weight:550}.progress li:not(:last-child){flex:1}
.progress li:not(:last-child):after{content:'';height:1px;background:#e2e5e9;flex:1;margin:0 13px 0 6px}
.progress li.reached:not([aria-current]):after{background:#ffb997}.progress span{width:24px;height:24px;border-radius:50%;background:#f0f2f5;display:grid;place-items:center;font-size:12px;font-weight:650}
.progress .reached{color:#da4810}.reached span{background:#ffede3}.progress [aria-current] span{color:white;background:var(--orange)}
.step{display:grid;gap:16px;outline:0;animation:arrive .23s ease-out;grid-template-columns:minmax(0,1fr)}
.pair,.two,.choices{display:grid;grid-template-columns:2.1fr 1fr;gap:14px}.meta-fields{grid-template-columns:1fr 1.65fr}.two{grid-template-columns:repeat(2,minmax(0,1fr))}.odd label:first-child{grid-column:1/-1}
label{display:grid;gap:7px;min-width:0}label,strong{font-weight:580}.choices{grid-template-columns:repeat(4,minmax(0,1fr));margin-top:9px;gap:10px}
.choices button,.modes button{display:flex;align-items:center;justify-content:center;gap:8px;--icon:25px;border:1px solid #e2e4e8;border-radius:7px;height:51px;font-weight:550}
.choices button:hover,.modes button:hover{background:#fafafa}.choices button[aria-pressed=true],.modes button[aria-pressed=true]{background:#fff5ef;border-color:#ff996d;color:#d5460e}
.source{display:grid;gap:9px}.modes{gap:8px}.modes strong{margin-right:6px}.modes button{font-size:13px;height:32px;padding:0 10px;gap:5px}
.upload{position:relative;line-height:1.5;border:1px dashed #d7dbe2;border-radius:8px}.upload label{cursor:pointer;text-align:center;color:#727989;flex:1;position:relative;padding:16px}.upload input{position:absolute;inset:0;opacity:0;cursor:pointer}.upload:focus-within{outline:2px solid var(--orange)}
.scopes button{height:39px;font-size:13px}.summary{gap:12px;--icon:44px}.summary strong{font-size:17px}.summary small{display:block;margin-top:3px}
dl{display:grid;grid-template-columns:70px minmax(0,1fr);margin:0;gap:10px;color:#626a76}dd{margin:0;color:#313846}.teams{flex-wrap:wrap;gap:14px}.teams label{display:flex;align-items:center;font-weight:450;cursor:pointer}.teams input{width:16px;height:16px;margin:0;box-shadow:none}
.routing{padding:16px;background:#f7f8fa;display:grid;gap:12px;border-radius:8px;color:#606776}.routing div{gap:8px;flex-wrap:wrap}.routing strong{margin-left:auto;color:#313946}
footer{position:sticky;bottom:0;background:white;border-top:1px solid var(--line);margin:3px calc(-1 * var(--pad)) 0;padding:16px var(--pad);z-index:1}
.commands{gap:10px}.draft-btn{gap:6px;margin-right:auto;color:#505968}.draft-btn:hover{color:var(--orange)}.notice,.error{color:#b64314;background:#fff4ed;border-radius:6px;padding:10px 13px;font-size:13px}.error{margin-bottom:12px}
@media(max-width:680px){.publication{--pad:17px;gap:14px}.pub-head{gap:7px}.progress li{font-size:12px;gap:4px}.progress li:not(:last-child):after{margin:0 5px 0 1px}.progress span{width:19px;height:19px;font-size:11px}.choices{grid-template-columns:repeat(2,minmax(0,1fr));gap:7px}.choices button{height:40px;--icon:22px}.pair,.two{grid-template-columns:minmax(0,1fr);gap:12px}.pair:not(.meta-fields){grid-template-columns:1.8fr 1fr}.commands{gap:6px}.commands button{font-size:13px;gap:4px}.commands .secondary,.commands .primary{padding:0 10px}.modes button{padding:0 6px}.step{gap:13px}footer{bottom:-21px;margin-bottom:-21px;padding-block:12px}}
@media(max-width:380px){.progress li{font-size:11px}.commands svg,.modes svg{display:none}.commands button{font-size:12px}.commands .primary,.commands .secondary{padding:0 8px}.pub-head small{font-size:11px}.routing{font-size:12px;padding:10px}.modes{gap:4px}}
.publication footer{bottom:0;margin-bottom:0}
</style>
