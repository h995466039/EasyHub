<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { ArrowUpRight, Bookmark, ChartNoAxesCombined, CodeXml, CornerDownLeft, FileText, Moon, Plus, Search, Settings2, ShieldCheck, Store, Sun, UserRound, X } from 'lucide-vue-next'
import { apiCanCreate, apiCapabilities, apiHasReview, apiMode, apiOrgLabel, apiOrgView, apiViewLabel, apiViews, hub, library, menu, modal, navigate, openDetail, publish, selectView, setApiView, toSpace, views } from './store'
import { listTools } from './api/client'
import { toEntry } from './api/adapters'
import AppIcon from './AppIcon.vue'

const dark=defineModel<boolean>({required:true})
const panel=ref<HTMLDialogElement>()
const input=ref<HTMLInputElement>()
const term=ref('')
const cursor=ref(0)
const apiResults=ref<Awaited<ReturnType<typeof toEntry>>[]>([])
let searchTimer: ReturnType<typeof setTimeout> | undefined
let searchSeq = 0
watch(term, value => {
  cursor.value=0
  panel.value?.querySelector('.deck-list')?.scrollTo(0,0)
  if (!apiMode) return
  if (searchTimer) clearTimeout(searchTimer)
  const queryText = value.trim()
  if (!queryText) { apiResults.value = []; return }
  searchTimer = setTimeout(async () => {
    const seq = ++searchSeq
    try {
      const page = await listTools({ q: queryText, limit: 20 })
      if (seq !== searchSeq) return
      apiResults.value = (page.items || []).map(card => toEntry(card, hub.uid))
    } catch {
      if (seq === searchSeq) apiResults.value = []
    }
  }, 250)
})
onUnmounted(() => { if (searchTimer) clearTimeout(searchTimer) })
const options=computed(()=>{
  const actions=[
    ...(apiMode && !apiCanCreate.value ? [] : [{name:'发布工具',icon:Plus,run:()=>publish()}]),
    {name:'工具集市',icon:Store,run:()=>navigate('工具集市')},
    ...(apiMode
      ? apiViews.value.map(v=>({name:`${apiViewLabel(v)} · ${v.scope_label}`,icon:['department','organization','operations','platform','application'].includes(v.template_key)?ChartNoAxesCombined:v.template_key==='creator'?CodeXml:UserRound,run:()=>{setApiView(v);navigate('驾驶舱')}}))
      : views.value.map(v=>({name:`${v.label} · ${v.scope}`,icon:v.template==='department'?ChartNoAxesCombined:v.template==='creator'?CodeXml:UserRound,run:()=>selectView(v.id)}))),
    ...(apiMode && apiHasReview.value ? [{name:'审核中心',icon:ShieldCheck,run:()=>navigate('审核中心')}] : []),
    ...(apiMode && apiCapabilities.value.has('directory.read') && apiOrgView.value ? [{name:`${apiOrgLabel.value} · ${apiOrgView.value.scope_label}`,icon:Settings2,run:()=>navigate('系统管理')}] : []),
    ...(apiMode && (apiCapabilities.value.has('app.metrics') || apiCapabilities.value.has('app.manage')) ? [{name:'应用管理',icon:Settings2,run:()=>{modal.value='applications'}}] : []),
    ...(apiMode && apiCapabilities.value.has('statistics.read') ? [{name:'统计口径查询',icon:ChartNoAxesCombined,run:()=>{modal.value='statistics'}}] : []),
    ...(apiMode && apiCapabilities.value.has('audit.read') ? [{name:'操作审计',icon:ShieldCheck,run:()=>{modal.value='audit'}}] : []),
    {name:'我的收藏',icon:Bookmark,run:()=>toSpace('我的收藏')},
    {name:'草稿箱',icon:FileText,run:()=>toSpace('草稿箱')},
    {name:dark.value?'切换浅色主题':'切换夜航主题',icon:dark.value?Sun:Moon,run:()=>dark.value=!dark.value},
  ]
  const q=term.value.trim().toLowerCase()
  const entries=apiMode
    ? (q ? apiResults.value : library.value.slice(0, 20))
    : library.value.filter(e=>[e.name,e.kind,...e.tags].join(' ').toLowerCase().includes(q))
  return [...actions.filter(a=>a.name.toLowerCase().includes(q)).map(a=>({...a,asset:'',hint:'操作'})),
    ...entries.map(e=>({name:e.name,asset:e.icon,hint:(apiMode ? (e.api?.authorDepartment || e.kind) : e.kind),icon:ArrowUpRight,run:()=>openDetail(e)}))]
})
function open(){
  if(document.querySelector('dialog[open]')) return
  menu.value='';term.value='';cursor.value=0
  panel.value?.showModal();input.value?.focus()
}
function go(i:number){
  const target=options.value[i]
  if(!target) return
  panel.value?.close();target.run()
}
function select(delta:number){
  const n=options.value.length
  if(!n) return
  cursor.value=(cursor.value+delta+n)%n
  nextTick(()=>document.getElementById('cmd-'+cursor.value)?.scrollIntoView({block:'nearest'}))
}
function key(e:KeyboardEvent){
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase()==='k'){
    e.preventDefault()
    if(panel.value?.open) panel.value.close();else open()
  }
}
onMounted(()=>window.addEventListener('keydown',key))
onUnmounted(()=>window.removeEventListener('keydown',key))
defineExpose({open})
</script>
<template>
  <button class="icon-btn deck-button" title="快速搜索 (Ctrl+K)" aria-label="快速搜索" @click="open"><Search :size="19"/></button>
  <Teleport to="body">
    <dialog ref="panel" aria-label="快速搜索" class="command-deck" @click.self="panel?.close()">
      <div class="deck-inner">
        <div class="row deck-search"><Search :size="20"/><input ref="input" v-model="term" aria-label="搜索工具和操作" placeholder="搜索工具、视角或操作" role="combobox" aria-expanded="true" aria-controls="deck-options" :aria-activedescendant="options.length?'cmd-'+cursor:undefined" autocomplete="off" @keydown.down.prevent="select(1)" @keydown.up.prevent="select(-1)" @keydown.enter.prevent="!$event.isComposing && go(cursor)"/><button class="icon-btn" aria-label="关闭搜索" @click="panel?.close()"><X :size="18"/></button></div>
        <div class="deck-list" id="deck-options" role="listbox">
          <button class="row" role="option" v-for="(a,i) in options" :key="i" :id="'cmd-'+i" :aria-selected="cursor===i" tabindex="-1" @pointermove="cursor=i" @click="go(i)">
            <AppIcon v-if="a.asset" :name="a.asset"/><component v-else :is="a.icon" :size="18"/>
            <span>{{ a.name }}</span><small>{{ a.hint }}</small><CornerDownLeft :size="14" :style="{visibility:cursor===i?'visible':'hidden'}"/>
          </button>
          <p v-if="!options.length" class="minor">没有匹配项</p>
        </div>
      </div>
    </dialog>
  </Teleport>
</template>
<style scoped>
.command-deck{margin-top:12dvh}.deck-inner{padding:8px}.deck-search{padding:7px 10px 13px;gap:9px;border-bottom:1px solid var(--line);color:var(--muted)}.deck-search input{font-size:16px;flex:1;color:var(--ink);border:0;box-shadow:none;background:transparent}.deck-list{max-height:min(55dvh,435px);overflow:auto;padding:6px 0;scrollbar-width:thin}.deck-list button{--icon:23px;min-height:46px;gap:12px;padding:9px 14px;width:100%;text-align:left;border-radius:6px;overflow-wrap:anywhere}.deck-list button[aria-selected=true]{background:color-mix(in srgb,var(--orange) 12%,transparent);color:var(--orange)}.deck-list small{margin-left:auto;white-space:nowrap}.deck-list p{padding:20px;text-align:center}
</style>
