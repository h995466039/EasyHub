<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowRightLeft, ChevronRight, CircleHelp, Inbox, Star, Download, Compass } from 'lucide-vue-next'
import { team } from './data'
import { date, number, points, saves, sorted, sorts, stars, uses, visibility, type Entry, type Sort } from './model'
import { drafts, resumeDraft, deleteDraft, publish } from './store'
import { reviewer, roleName,areaTitle,area } from './store'
import { FilePenLine, Trash2, Plus } from 'lucide-vue-next'
import { bookmarks, library, mine, me, hub, board, scope, ranking, queue, modal, page, space, scoped, navigate, openDetail, showPerson, apiMode } from './store'
import AppIcon from './AppIcon.vue'
import RankNumber from './RankNumber.vue'
const rankOrder = ref<Sort>('综合排序')
const ranked = computed(() => sorted(scoped.value, rankOrder.value))
const evaluated = computed(() => library.value.filter(e => e.reviews.some(r => r.uid === hub.uid)))
const tabs = ['我的发布','草稿箱','我的收藏','我的评价'] as const
const lists = computed(() => ({我的发布: mine.value, 草稿箱: [], 我的收藏: bookmarks.value, 我的评价: evaluated.value}))
const removing = ref('')
const reviewing = computed(() => page.value === '审核中心')
const entries = computed(() => reviewing.value ? queue.value : lists.value[space.value])
function publishStatus(e: Entry) {
  if (apiMode && e.api?.returnedReason) return '已退回'
  if (apiMode && e.api?.pendingVersion) return '待审核'
  return e.status
}
</script>
<template>
  <main class="frame workspace" v-if="page==='排行榜'">
    <div class="row page-title"><h1>排行榜</h1><span>{{ areaTitle }}</span><button v-if="scope!=='全部领域'" @click="scope='全部领域'">{{ scope }} ×</button><button class="row" @click="modal='rules'"><CircleHelp :size="16"/>积分规则</button></div>
    <div class="tabs row">
      <button v-for="tab in (['贡献者榜','工具榜'] as const)" :key="tab" :class="{current:ranking===tab}" @click="ranking=tab">{{ tab }}</button>
      <select v-if="ranking==='工具榜'" v-model="rankOrder" aria-label="工具榜排序"><option v-for="s in sorts" :key="s" :value="s">{{ s }}</option></select>
    </div>
    <template v-if="ranking==='贡献者榜'">
      <button v-for="({uid,value},index) in board" :key="uid" class="row record" @click="showPerson(uid)">
        <RankNumber :index="index"/><img :src="team[uid].face" alt=""/>
        <span class="grow"><strong>{{ team[uid].name }}</strong><small>{{ team[uid].domain }}</small></span>
        <span class="hide-small">{{ scoped.filter(e=>e.author===uid).length }} 个工具</span>
        <b>{{ number(value) }} 积分</b><ChevronRight :size="17"/>
      </button>
    </template>
    <template v-else>
      <button v-for="(e,index) in ranked" :key="e.id" class="row record" @click="openDetail(e)">
        <RankNumber :index="index"/><AppIcon :name="e.icon"/>
        <span class="grow"><strong>{{ e.name }}</strong><small>{{ team[e.author].name }} · {{ e.kind }}</small></span>
        <span v-if="rankOrder!=='评分最高'" class="metric hide-small"><Star class="star" :size="15"/>{{ stars(e) }}</span>
        <span v-if="rankOrder!=='最多下载' && e.source.kind!=='url'" class="metric hide-small"><Download :size="15"/>{{ number(uses(e)) }}</span>
        <b>{{ ({综合排序:`${number(points(e))} 积分`,最多下载:e.source.kind==='url'?'外部链接':`${number(uses(e))} 人下载`,评分最高:`${stars(e)} 星`,最多收藏:`${number(saves(e))} 收藏`,最近更新:date(e.time)})[rankOrder] }}</b><ChevronRight :size="17"/>
      </button>
    </template>
    <div v-if="!ranked.length" class="empty"><Inbox/>暂无上榜工具</div>
  </main>
  <main class="frame workspace" v-else>
    <div class="row page-title"><h1>{{ page }}</h1><span>{{ me.domain }} · {{ me.name }}</span><button v-if="!apiMode" class="row" @click="modal='switch'"><ArrowRightLeft :size="16"/>切换演示身份</button></div>
    <div v-if="!reviewing" class="tabs row space-tabs"><button v-for="t in tabs" :key="t" :class="{current:t===space}" @click="space=t;removing=''">{{ t }}<span> ({{ t==='草稿箱'?drafts.length:lists[t].length }})</span></button></div>
    <div class="review-label" v-else-if="reviewer">待我审核 ({{ queue.length }}) · {{ roleName(reviewer.roleId) }} · {{ reviewer.scope }}</div>
    <template v-if="!reviewing && space==='草稿箱'">
      <div class="row record draft" v-for="d in drafts" :key="d.id">
        <button class="row" @click="resumeDraft(d)"><FilePenLine :size="20"/><span class="grow"><strong>{{ d.name || '未命名工具' }}</strong><small>{{ d.kind }} · 第 {{ d.step+1 }} 步 · {{ date(d.time) }}</small></span></button>
        <template v-if="removing===d.id"><button @click="removing=''">取消</button><button class="accent" @click="deleteDraft(d.id);removing=''">确认删除</button></template>
        <template v-else><button class="accent" @click="resumeDraft(d)">继续编辑</button><button class="icon-btn" aria-label="删除草稿" title="删除草稿" @click="removing=d.id"><Trash2 :size="16"/></button></template>
      </div>
      <div v-if="!drafts.length" class="empty"><Inbox/>暂无草稿<button class="secondary" @click="publish()"><Plus :size="16"/>发布工具</button></div>
    </template>
    <template v-else>
    <button class="row record" v-for="e in entries" :key="e.id" @click="openDetail(e,reviewing,!reviewing && space==='我的评价')">
      <AppIcon :name="e.icon"/>
      <span class="grow"><strong>{{ e.name }}</strong><small>{{ team[e.author].name }} · {{ visibility(e) }} · v{{ e.version }}</small></span>
      <span class="hide-small">{{ date(e.time) }}</span>
      <span v-if="reviewing" class="accent">去审核</span><span v-else-if="space==='我的发布'" :class="{accent:['待审核','已退回','已暂停'].includes(publishStatus(e))}">{{ publishStatus(e) }}</span>
      <span class="metric" v-else><Star class="star" :size="16"/>{{ space==='我的评价'?e.reviews.find(r=>r.uid===hub.uid)?.score:stars(e) }}</span>
      <ChevronRight :size="17"/>
    </button>
    <div v-if="!entries.length" class="empty">
      <Inbox/><h3>{{ reviewing?'没有待你审核的发布':'暂无相关工具' }}</h3>
      <button class="secondary" @click="navigate('工具集市')"><Compass :size="17"/>浏览工具集市</button>
    </div>
    </template>
  </main>
</template>
<style scoped>
.draft button:first-child{flex:1;min-width:0;gap:12px;text-align:left}.draft button:not(:first-child){white-space:nowrap}.draft button:hover strong,.draft svg{color:var(--orange)}
@media(max-width:560px){.space-tabs{justify-content:space-between;gap:0}.space-tabs button span{display:none}.draft button:first-child{gap:6px}.draft .grow small{font-size:11px}}
.workspace{max-width:1080px;margin-top:40px;padding-bottom:40px}.page-title{gap:16px;margin-bottom:24px}.page-title h1{font-size:26px}.page-title span,.page-title button{color:var(--muted)}.page-title button{margin-left:auto;gap:6px}.page-title button:hover{color:var(--orange)}
.record{padding:19px 16px;width:100%;gap:22px;--icon:43px;border-bottom:1px solid var(--line);text-align:left;color:#646b79}.record:hover{background:#fff}.record img{width:43px;border-radius:50%}.grow{flex:1;display:grid;gap:5px;overflow-wrap:anywhere;min-width:0}.grow strong{color:var(--ink);font-size:16px}.grow small{color:var(--muted);font-size:13px}.record b{font-weight:600;min-width:104px;text-align:right;color:var(--ink)}.record .metric{min-width:74px}.review-label{padding:18px 0;border-bottom:1px solid var(--line);font-weight:600}.tabs select{margin-left:auto;width:118px}
@media(max-width:680px){.workspace{margin-top:19px}.page-title h1{font-size:22px}.page-title span,.hide-small{display:none}.record{gap:10px;padding:15px 0;--icon:35px;font-size:13px}.record img{width:35px}.record b{min-width:auto}.grow strong{font-size:14px}.grow small{font-size:12px}.record .metric{min-width:0}}
</style>
