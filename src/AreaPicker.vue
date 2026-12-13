<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowDown, ArrowUp, BriefcaseBusiness, ChartNoAxesCombined, Check, ChevronDown, CodeXml, Database, FileStack, FolderCog, Globe2, Layers, Palette, PencilLine, Plus, Rocket, Settings2, Shapes, Trash2, X } from 'lucide-vue-next'
import { area, areaInfo, areaTitle, catalog, commitPreview, hub, library, menu, toggle, toast } from './store'
import { areaError, removeArea } from './catalog'
import { businessArea, type AreaItem, type Hub } from './model'

const icons=[BriefcaseBusiness, CodeXml, Palette, Database, ChartNoAxesCombined, Globe2, Rocket, FileStack, Shapes]
const editor=ref<HTMLDialogElement>()
const name=ref('')
const icon=ref(0)
const editing=ref('')
const deleting=ref('')
const target=ref('')
const error=ref('')
const counts=computed(()=>{
  const totals=new Map<string,number>()
  for (const tool of library.value){const id=businessArea(tool);totals.set(id,(totals.get(id)??0)+1)}
  return totals
})
function edit(item?:AreaItem){
  editing.value=item?.id ?? '';name.value=item?.title ?? '';icon.value=item?.icon ?? 0
  deleting.value='';error.value=''
}
function save(next:Hub){
  try {commitPreview(next);error.value='';return true}
  catch(e){error.value=e instanceof Error?e.message:'保存失败';return false}
}
function submit(){
  const current=catalog.value
  if(deleting.value){
    if(!target.value) {error.value='请先选择接收领域';return}
    if(save(removeArea(hub,deleting.value,target.value))){
      if(area.value===deleting.value) area.value=target.value
      edit();toast('已迁移工具和草稿并删除领域')
    }
    return
  }
  error.value=areaError(current,name.value,editing.value)
  if(error.value) return
  const row={id:editing.value||crypto.randomUUID(),title:name.value.trim(),icon:icon.value}
  const items=editing.value?current.map(item=>item.id===row.id?row:item):[...current,row]
  if(save({...hub,catalog:items})) edit()
}
function reorder(from:number,step:number){
  const items=[...catalog.value]
  items.splice(from+step,0,...items.splice(from,1))
  save({...hub,catalog:items})
}
function openEditor(){menu.value='';edit();editor.value?.showModal()}
</script>

<template>
  <div class="anchor area-anchor" @click.stop>
    <button class="domain row" :title="areaTitle" @click="toggle('domain')" :aria-expanded="menu==='domain'"><component :is="area?icons[areaInfo(area).icon]:Layers" :size="17"/><span>{{ areaTitle }}</span><ChevronDown :size="14"/></button>
    <div v-if="menu==='domain'" class="popover area-menu">
      <div class="options">
        <button v-for="a in [{id:'',title:'全部领域',icon:-1},...catalog]" :key="a.id" @click="area=a.id;menu=''" :aria-pressed="area===a.id" :class="{accent:area===a.id}">
          <component :is="icons[a.icon]??Layers" :size="16"/><span>{{ a.title }}</span><small>{{ a.id?counts.get(a.id)??0:library.length }}</small><Check :style="{visibility:area===a.id?'visible':'hidden'}" :size="14"/>
        </button>
      </div>
      <button class="configure" @click="openEditor"><Settings2 :size="16"/>管理领域</button>
    </div>
    <dialog ref="editor" aria-labelledby="domain-title" @click.self="editor?.close()">
      <div class="dialog-wrap">
        <button class="icon-btn close" aria-label="关闭领域管理" @click="editor?.close()"><X :size="19"/></button>
        <h2 id="domain-title" class="row"><FolderCog :size="21"/>管理领域</h2>
        <div class="catalog-list">
          <TransitionGroup name="reorder">
            <div v-for="(item,i) in catalog" :key="item.id" class="row catalog-row" :class="{marked:editing===item.id || deleting===item.id}">
              <component :is="icons[item.icon]" :size="18"/><strong>{{ item.title }}</strong>
              <button class="icon-btn" title="上移" aria-label="上移" :disabled="i===0" @click="reorder(i,-1)"><ArrowUp :size="15"/></button>
              <button class="icon-btn" title="下移" aria-label="下移" :disabled="i===catalog.length-1" @click="reorder(i,1)"><ArrowDown :size="15"/></button>
              <button class="icon-btn rename-area" title="编辑领域" aria-label="编辑领域" @click="edit(item)"><PencilLine :size="15"/></button>
              <button class="icon-btn remove-area" title="删除并迁移" aria-label="删除并迁移" :disabled="catalog.length===1" @click="edit();deleting=item.id;target='' "><Trash2 :size="15"/></button>
            </div>
          </TransitionGroup>
        </div>
        <form @submit.prevent="submit">
          <template v-if="deleting">
            <strong>删除「{{ areaInfo(deleting).title }}」</strong>
            <label>将该领域的工具和草稿转入<select v-model="target" required><option value="" disabled>选择接收领域</option><option v-for="item in catalog.filter(c=>c.id!==deleting)" :key="item.id" :value="item.id">{{ item.title }}</option></select></label>
          </template>
          <template v-else>
            <label>{{ editing?'编辑领域':'新增领域' }}<input v-model="name" required placeholder="领域名称" maxlength="16" @input="error=''"/></label>
            <div class="row glyphs"><button v-for="(glyph,i) in icons" class="icon-btn" type="button" :title="['办公','代码','设计','数据','统计','网络','探索','文档','其他'][i]" :aria-label="'图标 '+(i+1)" :aria-pressed="icon===i" :key="i" @click="icon=i"><component :is="glyph" :size="17"/></button></div>
          </template>
          <span v-if="error" role="alert">{{ error }}</span>
          <div class="row form-actions"><small>当前浏览器 · 本机配置</small><button v-if="editing||deleting" type="button" class="secondary" @click="edit()">取消</button>
            <button class="primary"><component :is="editing||deleting?Check:Plus" :size="16"/>{{ deleting?'确认迁移':editing?'保存':'添加领域' }}</button></div>
        </form>
      </div>
    </dialog>
  </div>
</template>

<style scoped>
.domain span{max-width:112px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.area-menu{width:min(260px,90vw)}.options{max-height:min(52vh,370px);overflow:auto}.area-menu button{justify-content:flex-start;text-align:left}.area-menu span{white-space:normal;overflow-wrap:anywhere}.area-menu small{margin-left:auto}.area-menu button:hover svg{color:var(--orange)}.configure{border-top:1px solid var(--line);margin-top:5px;color:#4c5568}.catalog-list{max-height:36vh;overflow:auto;margin:16px 0}.catalog-row{gap:5px;padding:7px;border-bottom:1px solid var(--line);color:#677184}.catalog-row strong{flex:1;overflow-wrap:anywhere;color:var(--ink);font-weight:550;margin-left:5px}.catalog-row.marked{background:#fff6ef}.catalog-row button:hover,.glyphs button[aria-pressed=true]{color:var(--orange);background:#ffede1}.catalog-row button:disabled{opacity:.24}.reorder-move{transition:transform .24s ease}.reorder-enter-active{animation:arrive .24s}.dialog-wrap{overflow-wrap:anywhere}h2{gap:9px}form,label{display:grid;gap:10px}form{gap:15px}.glyphs{gap:6px;flex-wrap:wrap}.glyphs button{border:1px solid var(--line)}.form-actions small{margin-right:auto;font-size:12px}[role=alert]{color:#ba3413}
@media(max-width:680px){.domain span{max-width:72px}.anchor .domain+.area-menu{right:-98px}.form-actions small{display:none}.catalog-row{gap:1px;padding:6px 2px}.catalog-row .icon-btn{width:28px}.catalog-row strong{font-size:13px}}
@media(max-width:370px){.domain span{max-width:55px}.anchor .domain+.area-menu{right:-90px;width:246px}}
</style>
