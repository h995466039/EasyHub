<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ArrowRightLeft, ChevronRight, CircleHelp, Inbox, Star, Download, Compass, FilePlus2, FilePenLine, Trash2, Plus, LoaderCircle } from 'lucide-vue-next'
import { team } from './data'
import { date, number, points, saves, sorted, sorts, stars, uses, visibility, type Entry, type Sort } from './model'
import { drafts, resumeDraft, deleteDraft, publish, startNewVersion, loadMoreSpace, apiCursors, openTransfer, toast } from './store'
import { listTransfers, confirmTransfer } from './api/client'
import type { ApiTransfer } from './api/types'
import { reviewer, roleName, areaTitle, area, hub, library, bookmarks, mine, maintained, me, board, scope, ranking, queue, modal, page, space, scoped, navigate, openDetail, showPerson, apiMode, apiReviewerView, apiModuleErrors, loadApi } from './store'
import AppIcon from './AppIcon.vue'
import RankNumber from './RankNumber.vue'
const rankOrder = ref<Sort>('综合排序')
const ranked = computed(() => sorted(scoped.value, rankOrder.value))
const evaluated = computed(() => library.value.filter(e => e.reviews.some(r => r.uid === hub.uid) || e.api?.myReviewState === 'ACTIVE'))
const transfers = ref<ApiTransfer[]>([])
const transfersLoading = ref(false)
const transfersError = ref('')
let transfersLoaded = false
type SpaceTab = '我的发布' | '我维护' | '交接' | '草稿箱' | '我的收藏' | '我的评价'
const tabs = computed<SpaceTab[]>(() => {
  const items: SpaceTab[] = ['我的发布', '我维护', '草稿箱', '我的收藏', '我的评价']
  if (!apiMode || transfers.value.length || space.value === '交接') items.splice(2, 0, '交接')
  return items
})
async function loadTransfers() {
  if (!apiMode) return
  transfersLoading.value = true
  transfersError.value = ''
  try {
    const page = await listTransfers({ limit: 50 })
    transfers.value = page.items || []
    transfersLoaded = true
  } catch (error) {
    transfersError.value = error instanceof Error ? error.message : '交接列表加载失败'
  } finally {
    transfersLoading.value = false
  }
}
async function preloadTransfers() {
  if (!apiMode || transfersLoaded) return
  try {
    const page = await listTransfers({ limit: 50 })
    transfers.value = page.items || []
    transfersLoaded = true
  } catch {
    /* Keep the transfer tab hidden unless the user opens it explicitly. */
  }
}
onMounted(() => { void preloadTransfers() })
watch(() => space.value, value => {
  if (value === '交接' && apiMode) void loadTransfers()
}, { immediate: true })
const lists = computed(() => ({我的发布: mine.value, 我维护: maintained.value, 交接: [], 草稿箱: [], 我的收藏: bookmarks.value, 我的评价: evaluated.value}))
const removing = ref('')
const reviewing = computed(() => page.value === '审核中心')
const entries = computed(() => reviewing.value ? queue.value : lists.value[space.value])
const cursorKind = computed<'mine' | 'maintained' | 'favorites' | 'reviews' | 'drafts' | null>(() => {
  if (!apiMode) return null
  if (space.value === '我的发布') return 'mine'
  if (space.value === '我维护') return 'maintained'
  if (space.value === '我的收藏') return 'favorites'
  if (space.value === '我的评价') return 'reviews'
  if (space.value === '草稿箱') return 'drafts'
  return null
})
const spaceError = computed(() => {
  if (!apiMode) return ''
  const key = {
    我的发布: 'myToolsCreator',
    我维护: 'myToolsMaintainer',
    我的收藏: 'favorites',
    我的评价: 'myReviews',
    草稿箱: 'drafts',
  }[space.value as string]
  return key ? apiModuleErrors[key] || '' : ''
})
const hasMore = computed(() => Boolean(cursorKind.value && apiCursors[cursorKind.value!]))
const loadingMore = ref(false)
async function loadMore() {
  if (!cursorKind.value || loadingMore.value) return
  loadingMore.value = true
  try { await loadMoreSpace(cursorKind.value) }
  finally { loadingMore.value = false }
}
function transferStateLabel(state: string) {
  return {
    PENDING_CONFIRM: '待双方确认',
    PENDING_APPROVAL: '待审核',
    EFFECTIVE: '已生效',
    RETURNED: '已退回',
  }[state] || state
}
function transferActionText(transfer: ApiTransfer) {
  const action = transfer.actions?.[0]
  if (action === 'transfer.confirm_sender') return '确认交出'
  if (action === 'transfer.confirm_receiver') return '确认接收'
  return ''
}
async function confirmFromList(transfer: ApiTransfer) {
  const action = transfer.actions?.[0]
  if (!action) return
  if (!transfer.etag) {
    toast('移交单版本缺失，请刷新后重试')
    return
  }
  try {
    await confirmTransfer(transfer.id, transfer.etag)
    toast(action === 'transfer.confirm_sender' ? '已确认交出，等待接收方与审核' : '已确认接收，等待审核')
    await loadTransfers()
  } catch (error) {
    toast(error instanceof Error ? error.message : '确认移交失败')
  }
}
const authorName = (e: Entry) => team[e.author]?.name || '同事'
function latestSubmission(e: Entry) {
  const submissions = [...(e.api?.submissions || [])]
    .filter(item => ['PENDING', 'RETURNED', 'DRAFT'].includes(item.state))
    .sort((a, b) => (Date.parse(b.updated_at || '') || 0) - (Date.parse(a.updated_at || '') || 0))
  return submissions.find(item => item.state === 'PENDING') || submissions[0] || null
}
function submissionLine(e: Entry) {
  const item = latestSubmission(e)
  if (item) {
    const stateLabel = item.state === 'PENDING'
      ? (item.approval_state === 'UNASSIGNED' ? '待分派审核人' : '待审核')
      : item.state === 'RETURNED' ? '已退回' : '草稿'
    return `申报 v${item.semver || '—'} · ${stateLabel}`
  }
  return ''
}
function submissionReason(e: Entry) {
  const item = latestSubmission(e)
  return item?.state === 'RETURNED' ? item.returned_reason : e.reason || e.api?.returnedReason
}
function canMaintain(e: Entry) {
  if (!apiMode) return e.author === hub.uid
  if (e.api?.relations?.includes('maintainer')) return true
  return false
}
function publishStatus(e: Entry) {
  if (e.status === '已暂停') return '已暂停'
  if (e.status === '已归档') return '已归档'
  const item = latestSubmission(e)
  if (item?.state === 'RETURNED') return '已退回'
  if (item?.state === 'PENDING') return '待审核'
  if (e.status === '已上架') return e.status
  return e.status || '草稿'
}
function givenScore(e: Entry) {
  return e.reviews.find(review => review.uid === hub.uid)?.score ?? '—'
}
function continueEditing(e: Entry) {
  const item = latestSubmission(e)
  if (item && ['DRAFT', 'RETURNED'].includes(item.state)) {
    void publish(e)
  } else {
    void startNewVersion(e)
  }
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
    <div v-if="!reviewing" class="tabs row space-tabs"><button v-for="t in tabs" :key="t" :class="{current:t===space}" @click="space=t;removing=''">{{ t }}<span> ({{ t==='草稿箱'?drafts.length:t==='交接'?transfers.length:lists[t].length }})</span></button></div>
    <div class="review-label" v-else-if="reviewer">待我审核 ({{ queue.length }}) · {{ roleName(reviewer.roleId) }} · {{ reviewer.scope }}</div>
    <template v-if="!reviewing && space==='交接'">
      <div v-if="transfersError" class="error-banner" role="alert">{{ transfersError }} <button type="button" @click="loadTransfers">重试</button></div>
      <div v-if="transfersLoading && !transfers.length" class="empty"><Compass :size="20"/>正在加载交接申请…</div>
      <div v-for="transfer in transfers" :key="transfer.id" class="record entry-row">
        <button type="button" class="entry-main row" @click="openTransfer(transfer.id)">
          <AppIcon name="modules"/>
          <span class="grow">
            <strong>{{ transfer.tool?.name || '工具移交' }}</strong>
            <small>{{ transfer.from_department?.name || '—' }} → {{ transfer.to_department?.name || '—' }} · 接收维护人 {{ transfer.to_maintainer?.display_name || '—' }}</small>
            <small class="submission-line">{{ transferStateLabel(transfer.state) }} · 交出方{{ transfer.sender_confirmed ? '已确认' : '待确认' }} · 接收方{{ transfer.receiver_confirmed ? '已确认' : '待确认' }}</small>
            <small v-if="transfer.returned_reason" class="reason">退回原因：{{ transfer.returned_reason }}</small>
          </span>
          <ChevronRight :size="17"/>
        </button>
        <div v-if="transfer.actions?.length" class="row entry-actions">
          <button type="button" class="secondary small-btn" @click="confirmFromList(transfer)">{{ transferActionText(transfer) }}</button>
        </div>
      </div>
      <div v-if="!transfers.length && !transfersLoading && !transfersError" class="empty"><Inbox/><h3>暂无交接申请</h3></div>
    </template>
    <template v-else-if="!reviewing && space==='草稿箱'">
      <div v-if="spaceError" class="error-banner" role="alert">{{ spaceError }} <button type="button" @click="loadApi()">重试</button></div>
      <div class="row record draft" v-for="d in drafts" :key="d.id">
        <button class="row" @click="resumeDraft(d)"><FilePenLine :size="20"/><span class="grow"><strong>{{ d.name || '未命名工具' }}</strong><small>{{ d.kind }} · 第 {{ d.step+1 }} 步 · {{ date(d.time) }}</small><small v-if="d.reason" class="reason">退回意见：{{ d.reason }}</small></span></button>
        <template v-if="removing===d.id"><button @click="removing=''">取消</button><button class="accent" @click="deleteDraft(d.id);removing=''">确认删除</button></template>
        <template v-else><button class="accent" @click="resumeDraft(d)">继续编辑</button><button class="icon-btn" aria-label="删除草稿" title="删除草稿" @click="removing=d.id"><Trash2 :size="16"/></button></template>
      </div>
      <div v-if="!drafts.length && !spaceError" class="empty"><Inbox/>暂无草稿<button class="secondary" @click="publish()"><Plus :size="16"/>发布工具</button></div>
    </template>
    <template v-else>
    <div v-if="spaceError" class="error-banner" role="alert">{{ spaceError }} <button type="button" @click="loadApi()">重试</button></div>
    <div class="record entry-row" v-for="e in entries" :key="e.id">
      <button class="entry-main row" @click="openDetail(e,reviewing,!reviewing && space==='我的评价')">
        <AppIcon :name="e.icon"/>
        <span class="grow">
          <strong>{{ e.name }}</strong>
          <small>{{ authorName(e) }} · {{ visibility(e) }} · 当前 v{{ e.version || (e.status === '已上架' ? '—' : '—') }}</small>
          <small v-if="submissionLine(e)" class="submission-line">{{ submissionLine(e) }}</small>
          <small v-if="space==='我的发布' || space==='我维护'" class="submission-line">{{ publishStatus(e) }}</small>
          <small v-if="submissionReason(e) && (space==='我的发布' || space==='我维护')" class="reason">上一轮意见：{{ submissionReason(e) }}</small>
        </span>
        <span class="hide-small">{{ date(e.time) }}</span>
        <span v-if="reviewing" class="accent">去审核</span>
        <span v-else-if="space==='我的评价'" class="metric"><Star class="star" :size="16"/>{{ givenScore(e) }}</span>
        <ChevronRight :size="17"/>
      </button>
      <div v-if="apiMode && (space==='我的发布' || space==='我维护') && canMaintain(e)" class="row entry-actions">
        <button v-if="latestSubmission(e)?.state === 'RETURNED' || latestSubmission(e)?.state === 'DRAFT'" type="button" class="secondary small-btn" @click="continueEditing(e)"><FilePenLine :size="14"/>继续修改</button>
        <button v-else-if="e.status === '已上架' || e.status === '已归档'" type="button" class="secondary small-btn" @click="continueEditing(e)"><FilePlus2 :size="14"/>发新版</button>
      </div>
    </div>
    <div v-if="!entries.length && !spaceError" class="empty">
      <Inbox/><h3>{{ reviewing?'没有待你审核的发布':'暂无相关工具' }}</h3>
      <button class="secondary" @click="navigate('工具集市')"><Compass :size="17"/>浏览工具集市</button>
    </div>
    <div v-if="hasMore" class="load-more-wrap">
      <button type="button" class="secondary" :disabled="loadingMore" @click="loadMore">
        <LoaderCircle v-if="loadingMore" class="spin" :size="15"/>{{ loadingMore ? '正在加载…' : '加载更多' }}
      </button>
    </div>
    </template>
  </main>
</template>
<style scoped>
.draft button:first-child{flex:1;min-width:0;gap:12px;text-align:left}.draft button:not(:first-child){white-space:nowrap}.draft button:hover strong,.draft svg{color:var(--orange)}
@media(max-width:560px){.space-tabs{justify-content:space-between;gap:0}.space-tabs button span{display:none}.draft button:first-child{gap:6px}.draft .grow small{font-size:11px}}
.workspace{max-width:1080px;margin-top:40px;padding-bottom:40px}.page-title{gap:16px;margin-bottom:24px}.page-title h1{font-size:26px}.page-title span,.page-title button{color:var(--muted)}.page-title button{margin-left:auto;gap:6px}.page-title button:hover{color:var(--orange)}
.record{padding:19px 16px;width:100%;gap:22px;--icon:43px;border-bottom:1px solid var(--line);text-align:left;color:#646b79}.record:hover{background:#fff}.record img{width:43px;border-radius:50%}.grow{flex:1;display:grid;gap:5px;overflow-wrap:anywhere;min-width:0}.grow strong{color:var(--ink);font-size:16px}.grow small{color:var(--muted);font-size:13px}.reason{color:#9a3412 !important}.submission-line{color:#475569 !important}.record b{font-weight:600;min-width:104px;text-align:right;color:var(--ink)}.record .metric{min-width:74px}.review-label{padding:18px 0;border-bottom:1px solid var(--line);font-weight:600}.tabs select{margin-left:auto;width:118px}
.entry-row{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px 12px;align-items:center}.entry-main{flex:1;min-width:0;text-align:left;gap:12px;align-items:center;display:flex}.entry-actions{gap:6px}.small-btn{height:30px;padding:0 9px;font-size:12px;border-radius:7px;gap:4px}.load-more-wrap{display:flex;justify-content:center;padding:18px 0 4px}.error-banner{padding:10px 12px;border-radius:8px;background:#fff1ef;color:#9c3424;margin-bottom:12px;display:flex;justify-content:space-between;gap:10px}.spin{animation:spin 1s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
@media(max-width:680px){.workspace{margin-top:19px}.page-title h1{font-size:22px}.page-title span,.hide-small{display:none}.record{gap:10px;padding:15px 0;--icon:35px;font-size:13px}.record img{width:35px}.record b{min-width:auto}.grow strong{font-size:14px}.grow small{font-size:12px}.record .metric{min-width:0}}
</style>
