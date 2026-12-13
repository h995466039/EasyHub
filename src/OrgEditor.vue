<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ArrowRightLeft, Check, FolderInput, FolderPlus, X } from 'lucide-vue-next'
import { team } from './data'
import { changeOrg, hub, organization, roleName } from './store'
import { root, planChange, type OrgChange } from './organization'

const props=defineProps<{department:string}>()
const emit=defineEmits<{select:[name:string]}>()
const dialog=ref<HTMLDialogElement>()
const edit=reactive<OrgChange>({kind:'add',name:'',code:'',target:root,uid:0})
const titles={add:'新增团队',move:'移动团队',transfer:'成员调岗'}
const icons={add:FolderPlus,move:FolderInput,transfer:ArrowRightLeft}
const confirmation=ref(false)
const accepted=ref(false)
const error=ref('')
let revision=0
const preview=computed(()=>{
  try { return {plan:planChange(organization.value,edit,team,hub.entries),message:''} }
  catch(e) {return {plan:null,message:e instanceof Error?e.message:'变更不可用'}}
})
function open(kind:OrgChange['kind']) {
  revision=organization.value.history.length
  const current=props.department
  edit.kind=kind;edit.code='';edit.name=kind==='move'?current:''
  edit.uid=Math.max(0,team.findIndex(m=>m.domain===current))
  edit.target=kind==='add'?current:''
  confirmation.value=false;accepted.value=false;error.value=''
  dialog.value?.showModal()
}
function advance(){
  if(!preview.value.plan) {error.value=preview.value.message;return}
  if(!confirmation.value) {confirmation.value=true;return}
  if(edit.kind==='transfer' && !accepted.value) return
  try {
    changeOrg(edit,revision)
    emit('select',edit.kind==='transfer'?edit.target:edit.name.trim())
    dialog.value?.close()
  }catch(e){error.value=e instanceof Error?e.message:'变更失败'}
}
</script>
<template>
  <div class="org-commands row"><button v-for="(name,kind) in titles" :key="kind" :class="kind==='add'?'primary':'secondary'" :data-action="kind" @click="open(kind)"><component :is="icons[kind]" :size="15"/>{{ name }}</button></div>
  <dialog ref="dialog" aria-labelledby="org-editor-title">
    <form class="dialog-wrap org-editor" @submit.prevent="advance" @input="error=''">
      <button class="icon-btn close" type="button" @click="dialog?.close()" aria-label="关闭组织变更"><X :size="18"/></button>
      <h2 id="org-editor-title">{{ titles[edit.kind] }}{{ confirmation?' · 影响确认':'' }}</h2>
      <template v-if="!confirmation">
        <template v-if="edit.kind==='add'">
          <label>团队名称<input v-model.trim="edit.name" required maxlength="20" placeholder="如：自动化小组"/></label>
          <label>团队编码<input v-model.trim="edit.code" required maxlength="20" placeholder="如：AUTO"/></label>
        </template>
        <label v-else-if="edit.kind==='move'">移动团队<select v-model="edit.name" class="move-source" required><option disabled :value="root">请选择团队</option><option v-for="n in organization.nodes" :key="n.code">{{ n.name }}</option></select></label>
        <label v-else>调岗成员<select v-model="edit.uid" class="member-source"><option v-for="(m,i) in team" :value="i" :key="i">{{ m.name }} · {{ m.domain }}</option></select></label>
        <label>{{ edit.kind==='transfer'?'新主属团队':'上级团队' }}<select class="target" v-model="edit.target" required><option value="" disabled>请选择团队</option><option v-if="edit.kind!=='transfer'">{{ root }}</option><option v-for="n in organization.nodes" :key="n.code">{{ n.name }}</option></select></label>
      </template>
      <template v-else-if="preview.plan">
        <strong>{{ preview.plan.text }}</strong>
        <dl v-if="edit.kind!=='add'"><dt>涉及成员</dt><dd>{{ preview.plan.people }} 人</dd><dt>管理任职</dt><dd>{{ preview.plan.linked.length }} 条</dd><dt>相关上架资产</dt><dd>{{ preview.plan.assets }} 个</dd><dt>相关待审投稿</dt><dd>{{ preview.plan.pending }} 个</dd></dl>
        <small v-for="a in preview.plan.linked" :key="a.id">{{ team[a.uid].name }} · {{ roleName(a.roleId) }} · {{ a.scope }}</small>
        <small v-if="edit.kind==='add'">创建后暂无成员及任职，不会自动授予管理权限。</small>
        <small v-if="edit.kind==='move'">主属团队不变。按团队树共享的可见范围和待审核范围将重新计算。</small>
        <label v-if="edit.kind==='transfer'" class="retain"><input type="checkbox" required v-model="accepted"/>确认保留现有管理任职、维护关系和资产归属，后续新投稿改用新团队。</label>
      </template>
      <p class="error" role="alert" v-if="error">{{ error }}</p>
      <div class="row form-actions"><button type="button" class="secondary" @click="confirmation?confirmation=false:dialog?.close()">{{ confirmation?'返回修改':'取消' }}</button><button class="primary"><Check :size="16"/>{{ confirmation?'确认变更':'预览影响' }}</button></div>
    </form>
  </dialog>
</template>
<style scoped>
.org-commands{gap:9px;flex-wrap:wrap}.org-commands button{padding:0 12px;font-size:13px;height:34px}.org-editor{display:grid;gap:17px;grid-template-columns:minmax(0,1fr)}.org-editor label{display:grid;gap:7px;min-width:0}.org-editor label.retain{display:flex;gap:9px;line-height:1.7}.retain input{flex:none;width:16px;height:16px;margin:4px 0}.org-editor dl{margin:0;padding:16px;display:grid;grid-template-columns:1fr auto;gap:12px;background:#f7f8fa;border-radius:7px}.org-editor dd{margin:0;font-weight:600}.error{color:#bc4012}
@media(max-width:600px){.org-commands{gap:6px}.org-commands button{padding-inline:8px;font-size:12px;gap:4px}}
</style>
