<script setup lang="ts">
import { computed, ref,watch } from 'vue'
import { ChartNoAxesCombined, CodeXml, FileText, ListFilter, PackageOpen, ShieldCheck, Store, UserRound, FolderKanban, BellRing, PieChart } from 'lucide-vue-next'
import { businessArea } from './model'
import { areaInfo, views, selectView, drafts, resumeDraft, reviewer, queue, page } from './store'
import { Activity, ArrowUpRight, Bookmark, Boxes, ChevronRight, CircleCheck, CircleHelp, Clock3, FilePenLine, Inbox, Layers, Medal, MessageSquareText, RefreshCw, Star, X } from 'lucide-vue-next'
import { change, dayLabel, sum, usageReport, type Direction, type Period } from './dashboard'
import { number, points, stars, votes, type Entry } from './model'
import { bookmarks, bookmark, hub, library, me, mine, navigate, notices, openDetail, publish, toSpace, view } from './store'
import { team } from './data'
import UsageChart from './UsageChart.vue'
import RollValue from './RollValue.vue'
import AppIcon from './AppIcon.vue'

const personal = view.value.template==='personal'
const department = view.value.template==='department'
const days = ref<Period>(7)
const direction = ref<Direction>('provider')
const asOf = ref(new Date())
const developer=views.value.find(v=>v.template==='creator')
const branches=views.value.filter(v=>v.template==='department')
const clock = computed(()=>asOf.value.toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false}))
const report = computed(()=>usageReport(library.value, hub.uid, view.value, direction.value, days.value))
const listed = computed(()=>library.value.filter(e=>department?e.domain===view.value.scope:e.author===hub.uid))
const reviewed = computed(()=>library.value.filter(e=>e.reviews.some(r=>r.uid===hub.uid)))
const details = ref<HTMLDialogElement>()
const selectedMetric = ref(0)
function explain(i:number) { selectedMetric.value = i; details.value?.showModal() }
const stats = computed(()=>{
  const {active, current, previous, connected, provider, previousTools} = report.value
  const total = sum(current)
  const received = listed.value.reduce((acc,e)=>acc+votes(e),0)
  const pointsNow = sum(listed.value.map(points))
  const daysActive = current.filter(n=>n>0).length
  const currentTools = personal?bookmarks.value:listed.value
  const sources = new Set(active.map(r=>r.tool.domain)).size
  const isConsumer = department && !provider
  return [
    {icon:Activity, name:'有效使用', value:connected?total:null, unit:'次', note:change(total,sum(previous)),
      help:'期间内成功完成的人工任务次数。同一任务只计算一次，下载、访问和自动化任务不计入。'},
    {icon:Boxes, name:provider?'被复用工具':'使用工具', value:connected?active.length:null, unit:'个', note:change(active.length,previousTools),
      help:'期间内至少有一次有效使用的工具，按工具去重，不按版本重复计算。'},
    isConsumer ? {icon:Layers,name:'来源团队',value:connected?sources:null,unit:'个',note:'按工具所属团队去重',help:'期间内采用工具的来源团队数，同一团队只计算一次。'} :
    personal ? {icon:Bookmark,name:'我的收藏',value:currentTools.length,unit:'个',note:`已评价 ${reviewed.value.length} 个工具`,help:'当前仍可见的已收藏工具，按工具去重。已评价工具另行统计。'} :
      {icon:Star,name:'收到评价',value:received,unit:'条',note:`在架工具 ${listed.value.length} 个`,help:'当前在架工具的有效评分样本之和。同一人对同一工具只保留一条有效评价。'},
    isConsumer ? {icon:Clock3,name:'活跃天数',value:connected?daysActive:null,unit:'天',note:`统计期 ${days.value} 天`,help:'期间内有有效人工任务的自然日数量。'} :
      {icon:Medal,name:'贡献积分',value:pointsNow,unit:'分',note:personal?`已发布 ${listed.value.length} 个工具`:`来自 ${listed.value.length} 个工具`,help:'当前可见在架工具的演示净分。每件首发 20 分，首次有效复用每人 1 分，收藏每人 2 分，4 星及以上评价每人 3 分。下载和访问不加分。'},
  ]
})
const metric = computed(()=>stats.value[selectedMetric.value])
const metricIcons = computed(()=>[
  'runs','modules',
  department && !report.value.provider?'layers':personal?'favorite':'rating',
  department && !report.value.provider?'clock':'award',
])
const mode = ref<'recent'|'saved'|'reviews'>('recent')
const expanded = ref(false)
const tools = computed(()=>{
  if (mode.value==='saved') return bookmarks.value
  if (mode.value==='reviews') return reviewed.value
  const active = report.value.active.map(r=>r.tool)
  return report.value.provider ? [...active,...listed.value.filter(e=>!active.includes(e))] : active
})
function usage(e:Entry) { return report.value.active.find(r=>r.tool.id===e.id) }
function lastUsed(e:Entry) {
  const row = usage(e)
  if (!row) return '暂无记录'
  const ago = days.value-1-row.last
  return ago===0?'今天':ago===1?'昨天':dayLabel(asOf.value,ago)
}
function setDirection(next:Direction) { direction.value=next; expanded.value=false }
const categoryId=ref('')
const pane=ref<'mix'|'feed'>('mix')
const selectedPeriod=ref(false)
const refresh=()=>{asOf.value=new Date();selectedPeriod.value=true;setTimeout(()=>selectedPeriod.value=false,900)}
const mix=computed(()=>{
  const records=new Map<string,number>()
  for(const t of tools.value){const id=businessArea(t);records.set(id,(records.get(id)??0)+1)}
  return [...records].map(([id,n])=>({id,n,label:areaInfo(id).title})).sort((a,b)=>b.n-a.n)
})
const displayed=computed(()=>tools.value.filter(e=>!categoryId.value||businessArea(e)===categoryId.value))
watch([days,direction,mode],()=>{categoryId.value='';expanded.value=false})
const primaryView=developer ?? views.value[0]
const reviewItems=computed(()=>queue.value.filter(e=>e.domain===view.value.scope))

type Task = {title:string; sub:string; icon:typeof Star; action:()=>void}
const seeAll = ref(false)
const tasks = computed(()=>{
  const items:Task[] = []
  if (department) {
    for(const e of reviewItems.value) items.push({title:`审核「${e.name}」`,sub:`${team[e.author].name} · ${e.domain}`,icon:ShieldCheck,action:()=>openDetail(e,true)})
    for (const e of [...tools.value].sort((a,b)=>b.time-a.time)) {
      items.push({title:e.name,sub:`v${e.version} · ${team[e.author].name}`,icon:RefreshCw,action:()=>openDetail(e)})
    }
    return items
  }
  for(const draft of drafts.value) items.push({title:`继续编辑「${draft.name||'未命名工具'}」`,sub:`草稿 · 第 ${draft.step+1} 步`,icon:FileText,action:()=>resumeDraft(draft)})
  for (const tool of mine.value.filter(e=>e.status==='已退回')) {
    items.push({title:`修改「${tool.name}」`,sub:tool.reason || '审核退回',icon:FilePenLine,action:()=>publish(tool)})
  }
  for (const n of notices.value.filter(n=>!n.read)) {
    const tool = [...mine.value,...library.value].find(e=>e.id===n.entry)
    if (!tool || tool.status==='已退回' || (!personal && tool.author!==hub.uid)) continue
    const own = tool.author===hub.uid
    items.push({title:own?'查看投稿反馈':'收藏的工具有更新',sub:n.text,icon:own?MessageSquareText:RefreshCw,
      action:()=>{n.read=true; openDetail(tool,false,n.text.includes('评价'))}})
  }
  if (personal) {
    const first = report.value.active.find(r=>!reviewed.value.includes(r.tool))?.tool
    if (first) items.push({title:'评价最近使用的工具',sub:first.name,icon:Star,action:()=>openDetail(first,false,true)})
  }
  return items
})
</script>

<template>
  <main class="dashboard" :class="{operations:department,studio:!department&&!personal}">
    <div class="mast">
      <div class="frame mast-content">
        <div class="row cockpit-heading">
          <h1>{{ personal?'个人使用':view.label }}</h1>
          <div class="row cockpit-tabs" aria-label="驾驶舱类型">
            <button class="row dev-mode" :aria-pressed="!department && (!personal||!developer)" @click="selectView(primaryView.id)"><CodeXml :size="16"/>开发者</button>
            <button class="row ops-mode" v-if="branches.length" :aria-pressed="department" @click="!department && selectView(branches[0].id)"><ChartNoAxesCombined :size="16"/>运营</button>
            <button class="row personal-mode" v-if="developer" :aria-pressed="personal" @click="selectView(views[0].id)"><UserRound :size="16"/>个人</button>
          </div>
        </div>
        <div class="meta row">
          <span>{{ department?view.scope:me.name }}</span><span>近 {{ days }} 天</span>
          <span aria-live="polite">{{ selectedPeriod?'已刷新':'演示数据' }} · {{ clock }}</span>
          <button class="icon-btn" aria-label="刷新驾驶舱" title="刷新驾驶舱" @click="refresh"><RefreshCw :key="+asOf" :size="14"/></button>
        </div>
        <div v-if="department" class="row directions">
          <button :aria-pressed="direction==='provider'" @click="setDirection('provider')">对外贡献</button>
          <button :aria-pressed="direction==='consumer'" @click="setDirection('consumer')">内部应用</button>
          <select v-if="branches.length>1" aria-label="运营团队" :value="view.id" @change="selectView(($event.target as HTMLSelectElement).value)"><option v-for="v in branches" :key="v.id" :value="v.id">{{ v.scope }}</option></select>
          <button class="row review-link" v-if="reviewer" @click="navigate('审核中心')"><ShieldCheck :size="15"/>审核中心 {{ queue.length }}</button>
        </div>
        <div v-else class="row shortcuts">
          <button class="row" @click="toSpace('我的发布')"><PackageOpen :size="16"/>我的发布 {{ mine.length }}</button>
          <button class="row" @click="toSpace('草稿箱')"><FileText :size="16"/>草稿箱 {{ drafts.length }}</button>
          <button class="row" @click="navigate('工具集市')"><Store :size="16"/>逛集市<ArrowUpRight :size="13"/></button>
        </div>
      </div>
    </div>
    <div class="frame dashboard-grid">
      <button v-for="(stat,i) in stats" :key="i" :class="['surface','kpi','tone-'+i]" @click="explain(i)">
        <span class="row kpi-title">{{ stat.name }}<CircleHelp :size="14"/></span>
        <span class="kpi-icon art-metric"><AppIcon :name="metricIcons[i]"/></span>
        <span class="value"><RollValue :value="stat.value"/><small>{{ stat.unit }}</small></span>
        <span class="hint" :class="{positive:stat.note.includes('上升'),negative:stat.note.includes('下降')}">{{ stat.value===null?'使用回传未接入':stat.note }}</span>
      </button>
      <UsageChart :key="direction" v-model:days="days" :current="report.current" :previous="report.previous" :end="asOf" :connected="report.connected">
        <div class="empty"><Inbox/>使用回传未接入<button class="secondary" @click="explain(0)">查看统计口径</button></div>
      </UsageChart>
      <section class="surface tasks">
        <div class="row task-head" v-if="department">
          <button class="row" :aria-pressed="pane==='mix'" @click="pane='mix'"><PieChart :size="17"/>领域分布</button>
          <button class="row" :aria-pressed="pane==='feed'" @click="pane='feed'"><BellRing :size="17"/>运营动态 <b v-if="reviewItems.length">{{ reviewItems.length }}</b></button>
        </div>
        <div v-else class="row task-head"><BellRing class="accent" :size="18"/><h2>{{ personal?'待办事项':'创作待办' }}</h2><b>{{ tasks.length }}</b>
          <button class="row subtle" v-if="tasks.length>3" @click="seeAll=!seeAll">{{ seeAll?'收起':'全部' }}<ChevronRight :size="14"/></button>
        </div>
        <div v-if="department && pane==='mix'" class="breakdown-bars" :key="direction">
          <button v-for="(group,i) in mix" :key="group.id" :aria-pressed="categoryId===group.id" @click="categoryId=categoryId===group.id?'':group.id;expanded=false">
            <span class="row">{{ group.label }}<b>{{ group.n }} 个</b><span>{{ Math.round(group.n/tools.length*100) }}%</span></span>
            <span class="track"><i :style="{width:group.n/tools.length*100+'%',animationDelay:i*55+'ms'}"/></span>
          </button>
          <div v-if="!mix.length" class="empty"><Inbox/>当前范围暂无可统计工具</div>
        </div>
        <TransitionGroup v-else tag="div" name="task" class="task-list">
          <button class="row task-item" v-for="(t,i) in tasks.slice(0,department||seeAll?tasks.length:3)" :key="i+t.title+t.sub" @click="t.action()">
            <span class="task-symbol"><component :is="t.icon" :size="19"/></span>
            <span class="task-text"><strong>{{ t.title }}</strong><small :title="t.sub">{{ t.sub }}</small></span><ChevronRight :size="17"/>
          </button>
        </TransitionGroup>
        <div v-if="(!department||pane==='feed') && !tasks.length" class="empty"><CircleCheck/>{{ department?'暂无更新':'暂无待办事项' }}<button class="secondary" @click="navigate('工具集市')">浏览集市</button></div>
        <div v-if="!department && tasks.length>0 && tasks.length<3" class="fast-tools">
          <button class="row" @click="publish()"><span class="task-symbol"><CodeXml :size="18"/></span><span>发布新工具</span><ArrowUpRight :size="15"/></button>
          <button class="row" @click="explain(3)"><span class="task-symbol"><Medal :size="18"/></span><span>查看积分构成</span><ArrowUpRight :size="15"/></button>
        </div>
      </section>
      <section class="surface history">
        <div class="tabs row">
          <button class="row" :class="{current:mode==='recent'}" @click="mode='recent';expanded=false"><FolderKanban :size="16"/>{{ personal?'最近使用':!department?'我的作品':report.provider?'贡献构成':'工具应用' }}</button>
          <button class="row active-filter" v-if="categoryId" @click="categoryId=''" :title="areaInfo(categoryId).title"><ListFilter :size="14"/><span>{{ areaInfo(categoryId).title }}</span><X :size="14"/></button>
          <template v-if="personal">
            <button :class="{current:mode==='saved'}" @click="mode='saved';expanded=false">我的收藏</button>
            <button :class="{current:mode==='reviews'}" @click="mode='reviews';expanded=false">我的评价</button>
          </template>
          <button class="row subtle" v-if="displayed.length>5" @click="expanded=!expanded">{{ expanded?'收起':'查看全部' }}<ChevronRight :size="14"/></button>
        </div>
        <div class="records" v-if="displayed.length" :key="mode+categoryId+direction">
          <div class="data-row columns"><span>工具名称</span><span>类型</span><span>所属团队</span><span>{{ mode==='reviews'?'我的评分':'有效使用' }}</span><span>{{ personal?'最近使用':'当前评分' }}</span><span>操作</span></div>
          <div class="data-row" v-for="e in displayed.slice(0,expanded?displayed.length:5)" :key="e.id">
            <button class="row tool" @click="openDetail(e,false,mode==='reviews')"><AppIcon :name="e.icon"/><span>{{ e.name }}<small>v{{ e.version }}</small></span></button>
            <span :class="'kind kind-'+e.kind">{{ e.kind }}</span><span>{{ e.domain }}</span>
            <span>{{ mode==='reviews'?e.reviews.find(r=>r.uid===hub.uid)?.score+' 星':usage(e)?number(usage(e)!.count)+' 次':'未接入' }}</span>
            <span>{{ personal?lastUsed(e):stars(e) }}</span>
            <div class="row row-actions">
              <button class="icon-btn" v-if="personal" @click="bookmark(e)" :title="e.savers.includes(hub.uid)?'取消收藏':'收藏工具'" :aria-label="e.savers.includes(hub.uid)?'取消收藏':'收藏工具'" :aria-pressed="e.savers.includes(hub.uid)"><Bookmark :size="17"/></button>
              <button class="icon-btn" title="查看详情" :aria-label="`查看${e.name}详情`" @click="openDetail(e)"><ArrowUpRight :size="18"/></button>
            </div>
          </div>
        </div>
        <div v-else class="empty"><Inbox/>暂无相关工具<button class="secondary" @click="navigate('工具集市')">浏览工具集市</button></div>
      </section>
    </div>
    <dialog ref="details" @click.self="details?.close()" aria-labelledby="metric-name">
      <section class="dialog-wrap metric-help">
        <button class="icon-btn close" aria-label="关闭口径" @click="details?.close()"><X :size="20"/></button>
        <h2 id="metric-name">{{ metric.name }} · 统计口径</h2><p>{{ metric.help }}</p>
        <small>{{ view.label }} · {{ view.scope }} · {{ selectedMetric<2 || (department && !report.provider)?`${dayLabel(asOf,days-1)} 至 ${dayLabel(asOf,0)}`:'当前存量' }} · 截至 {{ clock }}</small>
        <p v-if="selectedMetric<2 || (department && !report.provider)">来源：离线任务样本。{{ report.pending?`${report.pending} 个工具尚未接入使用回传，已排除。`:'' }}</p>
        <template v-else-if="selectedMetric===3">
          <div class="row breakdown" v-for="tool in listed" :key="tool.id"><span>{{ tool.name }}</span><b>{{ number(points(tool)) }} 分</b></div>
        </template>
        <button v-else-if="personal" class="secondary" @click="details?.close();toSpace('我的收藏')">查看我的收藏</button>
      </section>
    </dialog>
  </main>
</template>

<style scoped>
.dashboard{--gap:18px;--pad:23px;padding-bottom:50px}
.mast{isolation:isolate;position:relative;background:#fff8ed;overflow:hidden}
.mast:before{content:'';position:absolute;z-index:-1;inset:0 0 0 auto;width:min(69%,790px);background:url('./assets/skyline.webp') center right/100% 111% no-repeat;mask-image:linear-gradient(90deg,transparent,#000 30%);animation:sky-in .72s ease-out both}
.mast-content{min-height:138px;display:flex;flex-direction:column;justify-content:center;align-items:flex-start;padding:24px 0 31px}
h1{font-size:28px;font-weight:710;line-height:1.4}.meta{margin-top:9px;color:#706c69;gap:12px;font-size:13px;flex-wrap:wrap}
.meta span+span{padding-left:12px;border-left:1px solid #dccfc3;line-height:1.1}.meta button{margin-left:-8px;height:24px;width:24px}.meta button:hover{color:var(--orange);background:#fbe9dd}.meta svg{animation:rotate .5s ease-out}
.directions{gap:6px;margin-top:9px}.directions button{padding:5px 11px;border-radius:5px;font-size:13px}.directions [aria-pressed=true]{background:#292e38;color:white}
.dashboard-grid{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));gap:var(--gap);position:relative;margin-top:-12px}
.kpi{grid-column:span 3;position:relative;text-align:left;padding:19px var(--pad) 18px;display:grid;justify-items:start;gap:6px;min-width:0;transition:transform .22s,box-shadow .22s,border-color .22s;animation:arrive .36s backwards}
.tone-0{--tone:#fa632b;--light:#fff0e6}.tone-1{--tone:#4978e8;--light:#ebf2ff;animation-delay:45ms}.tone-2{--tone:#13987d;--light:#e2f8f2;animation-delay:90ms}.tone-3{--tone:#8655da;--light:#f1ebff;animation-delay:135ms}
.kpi-title{gap:7px;font-weight:550;color:#525866}.kpi-title svg{color:#9299a6}.kpi-icon,.task-symbol{display:grid;place-items:center;border-radius:8px;background:var(--light);color:var(--tone);flex:none}
.kpi-icon{width:43px;height:43px;position:absolute;right:var(--pad);top:21px}.value{font-size:32px;font-weight:700;line-height:1.24;font-variant-numeric:tabular-nums;animation:arrive .26s ease-out}
.value small{margin-left:6px}.hint{font-size:12px;color:#707886}.hint.positive{color:#087d62}.hint.negative{color:#b34c26}
.trend{grid-column:span 8}.tasks{grid-column:span 4;min-width:0;padding:0 var(--pad) 6px;display:flex;flex-direction:column}
.task-head{min-height:66px;gap:9px}.task-head h2{font-size:17px}.task-head b{font-size:12px;padding:2px 7px;border-radius:6px;background:#fff0e6;color:#dc4b0b}
.subtle{gap:3px;margin-left:auto!important;font-weight:400!important;color:#737b89!important;font-size:13px!important}.subtle:hover{color:var(--orange)!important}
.task-list{flex:1;max-height:256px;overflow-y:auto;scrollbar-width:thin}.task-item{min-height:82px;width:100%;gap:13px;text-align:left;--tone:#507de2;--light:#edf3ff}
.task-item:nth-child(2){--light:#e5f8f3;--tone:#12977d}.task-item:nth-child(3){--light:#fff2e2;--tone:#f28b13}
.task-item+.task-item{border-top:1px solid #eef0f3}.task-item>svg{color:#9ca4b0}.task-text{display:grid;gap:5px;min-width:0;flex:1}.task-text>*{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.task-text strong{font-weight:600}.task-symbol{width:38px;height:38px}
.task-item:focus-visible{outline-offset:-2px}.task-item:hover,.task-item:hover>svg,.tool:hover{color:var(--orange)}
.task-enter-active,.task-leave-active,.task-move{transition:opacity .2s,transform .2s}.task-enter-from,.task-leave-to{opacity:0;transform:translateX(9px)}
.history{grid-column:1/-1;min-width:0;overflow:hidden}.tabs{padding-inline:var(--pad);height:59px}.records{overflow-x:auto}
.data-row{display:grid;grid-template-columns:minmax(180px,2fr) 1fr 1.25fr 1fr 1fr 76px;min-width:720px;align-items:center;gap:15px;padding:12px var(--pad);color:#606978;font-size:13px}
.data-row+.data-row{border-top:1px solid #eff0f2}.data-row:not(.columns):hover{background:#fcfcfd}.columns{background:#fafbfc;color:#737b8a;font-size:13px;padding-block:11px}.columns span:last-child{text-align:center}
.tool{--icon:37px;gap:12px;font-size:14px;font-weight:600;color:var(--ink);text-align:left;overflow-wrap:anywhere}.tool small{font-size:12px;display:block;margin-top:2px}.row-actions{justify-content:center;color:#737f93;gap:6px}.row-actions [aria-pressed=true] svg{fill:var(--orange);color:var(--orange)}
.metric-help p{margin:16px 0;line-height:1.85;color:#525867}.metric-help small{display:block;margin-bottom:12px}.breakdown{justify-content:space-between;padding:12px 0;border-top:1px solid var(--line);overflow-wrap:anywhere;gap:15px}.breakdown b{white-space:nowrap}
@media(hover:hover){.kpi:hover{transform:translateY(-3px);border-color:#dfe1e5;box-shadow:0 6px 17px #21324a0a}.kpi:hover .kpi-title svg{color:var(--tone)}}
@keyframes sky-in{from{opacity:.35;transform:translateX(-15px)}to{opacity:1;transform:none}}
@keyframes rotate{to{transform:rotate(360deg)}}
@media(max-width:1140px){.dashboard{--gap:14px;--pad:18px}.task-item{gap:9px}.kpi-icon{width:38px;height:38px}}
@media(max-width:940px){.dashboard{--pad:15px}.trend{grid-column:span 7}.tasks{grid-column:span 5}.kpi-icon{width:31px;height:31px;top:14px}.kpi-icon svg{width:18px}.mast:before{width:64%}.value{font-size:28px}}
@media(max-width:760px){.dashboard{--gap:12px}.tasks,.trend{grid-column:1/-1}.tasks{grid-row:1}.task-head{min-height:48px}.task-item{min-height:61px}.task-text{gap:2px}.task-symbol{width:33px;height:33px}.kpi{grid-column:span 6;padding-block:14px;gap:4px}.mast-content{min-height:121px}.mast:before{width:72%;opacity:.75;mask-image:linear-gradient(90deg,transparent 12%,#000 65%)}h1{font-size:23px}.meta{gap:7px;font-size:12px}.meta span+span{padding-left:7px}.history .tabs{gap:18px}.kpi-title{font-size:13px;gap:4px}.value{font-size:25px}.dashboard-grid{margin-top:-6px}.hint{font-size:11px}.task-text small{font-size:12px}.tasks .empty{padding-block:18px}}
@media(max-width:520px){.dashboard{--gap:10px;--pad:13px}.mast:before{width:79%;height:89px;background-size:100% 100%;mask-composite:intersect;mask-image:linear-gradient(90deg,transparent 16%,#000 69%),linear-gradient(0deg,transparent,#000 38%)}.meta{margin-top:13px}.kpi-icon{width:27px;height:27px;right:11px}.kpi-icon svg{width:16px}.history .tabs{gap:13px;height:50px}.history .subtle{font-size:12px!important}.history .subtle svg{display:none}.data-row{min-width:0;grid-template-columns:minmax(0,1fr) auto auto;gap:8px}.data-row>:nth-child(2),.data-row>:nth-child(3),.data-row>:nth-child(5){display:none}.row-actions{gap:0}.tool{gap:8px;font-size:13px;--icon:30px}.columns span:last-child{width:64px}}
@media(max-width:365px){.dashboard{--pad:10px}.kpi-title svg{display:none}.hint{font-size:10px}.history .tabs{gap:9px}.history .tabs button{font-size:12px}.meta{gap:5px}.meta span+span{padding-left:5px}.task-text strong{font-size:13px}.meta button{margin-left:-5px}.value{font-size:23px}}
.dashboard .mast-content{padding:21px 0 31px;min-height:166px}.dashboard .mast:before{height:100%;background-size:100% 100%;width:min(62%,735px)}
.studio .mast:before{background-image:url('./assets/developer-studio.webp')}.operations .mast{background:#edf9f7}.operations .mast:before{background-image:url('./assets/operations-studio.webp')}
.operations{--orange:#098572}.cockpit-heading{gap:25px;flex-wrap:wrap}.cockpit-tabs{gap:3px;background:#ffffffc9;border:1px solid #242a3812;border-radius:8px;padding:3px}.cockpit-tabs button,.shortcuts button,.review-link{gap:6px;font-size:13px;font-weight:550;color:#535b68;padding:6px 10px;border-radius:5px}
.cockpit-tabs button[aria-pressed=true]{background:var(--orange);color:white;box-shadow:0 2px 4px #32271819}.personal-mode[aria-pressed=true]{background:#424859!important}.cockpit-tabs button:not([aria-pressed=true]):hover,.shortcuts button:hover{background:white;color:var(--orange)}.cockpit-tabs button:hover svg,.shortcuts button:hover svg:first-child,.kpi:hover .kpi-icon svg{animation:tilt .42s ease}
.shortcuts{margin:10px 0 0 -9px;gap:6px}.shortcuts button{padding:6px 9px}.shortcuts button svg:first-child{color:#dc591b}.dashboard .directions{flex-wrap:wrap}.directions select{border:none;border-radius:5px;background:transparent;padding:5px 2px;font-size:13px;color:#17735e;max-width:140px}.operations .directions [aria-pressed=true]{background:#147768}.directions .review-link{color:#17735e}.directions .review-link:hover{background:#fff}
.dashboard .task-head button,.history .tabs .row{gap:6px}.task-head button[aria-pressed]{font-size:15px;line-height:30px;font-weight:600;color:#787f8a}.task-head button[aria-pressed=true]{color:var(--orange);border-bottom:2px solid currentColor}.operations .task-head{gap:22px}
.breakdown-bars{max-height:241px;overflow:auto;scrollbar-width:thin;animation:arrive .23s ease-out}.breakdown-bars button{display:grid;width:100%;padding:10px 4px;gap:7px;text-align:left;font-size:13px;border-radius:5px;overflow-wrap:anywhere}.breakdown-bars button:hover,.breakdown-bars button[aria-pressed=true]{color:#08745f;background:#f0faf6}.breakdown-bars .row{gap:7px}.breakdown-bars b{margin-left:auto;white-space:nowrap}.breakdown-bars .row>span{width:44px;flex:none;text-align:right;color:#737e8e}.track{background:#eff2f5;height:7px;border-radius:5px;overflow:hidden}.track i{display:block;height:100%;border-radius:5px;background:#15a58c;transform-origin:left;animation:bar-grow .55s cubic-bezier(.2,.73,.34,1) backwards}.breakdown-bars button:nth-child(3n+2) i{background:#ff915b}.breakdown-bars button:nth-child(3n+3) i{background:#658be4}
.history .active-filter{font-size:13px;color:#08745f;max-width:43%}.active-filter span{overflow:hidden;text-overflow:ellipsis}.records{animation:arrive .22s ease-out}.dashboard .kpi:hover .kpi-icon{box-shadow:0 0 0 4px var(--light)}.kpi-icon{transition:box-shadow .25s}
@keyframes bar-grow{from{transform:scaleX(0)}}@keyframes tilt{35%{transform:rotate(-10deg) scale(1.13)}70%{transform:rotate(6deg)}}
@media(max-width:930px){.cockpit-heading{gap:12px}.cockpit-heading h1{font-size:23px}.dashboard .mast:before{mask-image:linear-gradient(90deg,transparent 5%,black 49%)}}
@media(max-width:760px){.dashboard .mast-content{padding:15px 0 19px;min-height:150px}.dashboard .mast:before{height:115px;width:54%;top:8px}.cockpit-heading h1{font-size:22px}.cockpit-heading{flex-direction:column;align-items:start;gap:8px}.cockpit-tabs button{padding:5px 9px;font-size:12px}.shortcuts{margin-top:6px;gap:2px}.shortcuts button{font-size:12px}.dashboard .meta{margin-top:6px}.breakdown-bars{max-height:192px}.operations .task-head{gap:15px}.task-head button[aria-pressed]{font-size:14px}.dashboard .history .tabs button:first-child svg{display:none}}
@media(max-width:540px){.dashboard .mast:before{width:53%;height:85px;top:0;mask-image:linear-gradient(90deg,transparent 5%,black 39%),linear-gradient(0deg,transparent,#000 34%);mask-composite:intersect}.cockpit-tabs{position:relative}.cockpit-tabs button{gap:5px}.dashboard .directions button,.dashboard .directions select{font-size:12px;padding:5px 6px}.shortcuts button{gap:4px;padding-inline:7px}.shortcuts{margin-left:-6px}.history .tabs:has(.active-filter){gap:7px}.active-filter svg:first-child{display:none}}
@media(max-width:365px){.shortcuts button{padding-inline:5px}.cockpit-heading h1{font-size:20px}.dashboard .mast:before{height:64px}.cockpit-tabs button{padding:4px 8px}.operations .directions{gap:3px}}
.dashboard .kpi .art-metric.kpi-icon{--icon:100%;width:50px;height:50px;top:18px;right:18px;transform:none;border:0;box-shadow:none;background:transparent}
.art-metric :deep(.illustrated){transition:transform .24s cubic-bezier(.22,.8,.3,1)}
@media(hover:hover) and (prefers-reduced-motion:no-preference){.kpi:hover .art-metric :deep(.illustrated){transform:translateY(-2px) rotate(-4deg) scale(1.05)}}
@media(max-width:1050px){.dashboard .kpi .art-metric.kpi-icon{width:41px;height:41px;right:13px;top:14px}}
@media(max-width:880px){.dashboard .kpi .art-metric.kpi-icon{width:33px;height:33px;right:10px;top:12px}}
@media(max-width:760px) and (min-width:440px){.dashboard .kpi .art-metric.kpi-icon{width:42px;height:42px;right:15px}}
@media(max-width:365px){.dashboard .kpi .art-metric.kpi-icon{width:28px;height:28px;right:8px;top:9px}}
</style>
