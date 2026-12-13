<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { ArrowLeft, ArrowRight, Check, FileUp, Link2, Save, Send, ShieldCheck, Users, X } from 'lucide-vue-next'
import { areas, audiences, domains, extraFields, reviewScope, types, visibility, type Kind } from './model'
import { activeDraft, me, selected, storeDraft } from './store'
import { validateDraft } from './submission'
import { mine, catalog,areaInfo } from './store'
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
const scope = computed(()=>({domain:selected.value?.domain ?? me.value.domain,limited:d.audience!=='ORG',audience:d.audience,targets:d.targets}))
const others = domains.filter(t=>t!==scope.value.domain)
const busy = ref(false)
const error = ref('')
const form = ref<HTMLFormElement>()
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
function submit() {
  if (busy.value) return
  const issue=validateDraft(d,me.value,mine.value,d.step)
  if (issue) return move(issue.step,issue.message)
  if (d.step<2) return move(d.step+1)
  save(true)
}
function save(send:boolean) {
  try { storeDraft(d,send) }
  catch (e) { error.value=e instanceof Error?e.message:'保存失败，请稍后重试' }
}
function attach(event:Event) {
  const input=event.target as HTMLInputElement
  const file=input.files?.[0]
  if (!file) return
  input.value=''; error.value=''; d.file=undefined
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
    <div class="pub-head row"><h2 id="dialog-name">{{ d.targetId?'修改投稿':'发布工具' }}</h2><small>{{ me.name }} · {{ me.domain }}</small></div>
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
        <div v-else class="row upload"><label>{{ busy?'正在读取…':d.file?.name || '选择本机演示文件（最多 1 MB）' }}<input type="file" :disabled="busy" @change="attach"/></label>
          <button type="button" v-if="d.file" class="icon-btn" aria-label="移除文件" @click="d.file=undefined"><X :size="16"/></button>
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
      <div v-if="d.audience==='SELECTED'" class="teams row"><label v-for="t in others" :key="t"><input type="checkbox" :value="t" v-model="d.targets"/>{{ t }}</label></div>
      <div class="routing"><div class="row"><Users :size="17"/>可见团队<strong>{{ visibility(scope) }}</strong></div>
        <div class="row"><ShieldCheck :size="17"/>审核范围<strong>{{ reviewScope(scope) }} · 独立审核</strong></div></div>
      <small>仅供本机演示，请勿提交敏感内容。审核通过后才会出现在集市。</small>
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
