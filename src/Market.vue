<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { Search, X, LayoutGrid, Sparkles, Blocks, Wrench, SquareTerminal, ChevronDown, ChevronRight, Check, List, Flame, ArrowDownWideNarrow, SearchX, Trophy, Grid2X2, Tags, LoaderCircle, RefreshCw } from 'lucide-vue-next'
import { category, query, tag, limitedOnly, onlyHighScore, order, scoped, board, navigate, menu, toggle, ranking, rankingsEntity, rankingsMetric, rankingsDomainId, showPerson, resetFilters, scope, apiMode, apiCanRankings, apiRankingsView, area, areaTitle, areaInfo, grid, apiDomainList, apiViews, savePrefs, restoreMarketFilterPrefs, catalog, hub } from './store'
import { types, sorts, sorted, score, number, domains, businessArea, type Entry, type Domain } from './model'
import { team } from './data'
import ResourceCard from './ResourceCard.vue'
import RankNumber from './RankNumber.vue'
import { getRankings, listDepartmentOptions, listTools } from './api/client'
import { teamIndex, toEntry } from './api/adapters'
import type { ApiDepartment } from './api/types'

const icons = [LayoutGrid, Sparkles, Blocks, Wrench, SquareTerminal]
const categories = ['全部', ...types] as const
const RATING_THRESHOLD = 4.8
const input = ref<HTMLInputElement>()
const apiItems = ref<Entry[]>([])
const apiLoading = ref(false)
const apiError = ref('')
const apiNextCursor = ref<string | null>(null)
const apiTotal = ref<number | null>(null)
const apiFacets = ref<{ tags?: { name: string; count: number }[] }>({})
const apiDepartments = ref<ApiDepartment[]>([])
const apiBoard = ref<{ uid: number; name: string; face: string; value: number; department?: string }[]>([])
const apiBoardError = ref('')
const apiBoardLoading = ref(false)
let listSequence = 0
let boardSequence = 0
let debounceTimer: ReturnType<typeof setTimeout> | undefined
let restoringFilters = false

const scopeOptions = computed(() => apiMode
  ? apiDepartments.value.map(dept => ({
      value: dept.name,
      label: dept.name,
    }))
  : domains.map(name => ({ value: name, label: name })))

function normalizedTag(value: string) {
  return value.normalize('NFKC').replace(/\s+/g, ' ').trim().toLocaleLowerCase()
}

function demoMatches(entry: Entry, includeTag = true) {
  if (category.value !== '全部' && entry.kind !== category.value) return false
  if (limitedOnly.value && !entry.limited) return false
  if (onlyHighScore.value && score(entry) < RATING_THRESHOLD) return false
  const terms = query.value.toLocaleLowerCase().trim().split(/\s+/).filter(Boolean)
  if (terms.length) {
    const text = [entry.name, entry.desc, entry.kind, ...entry.tags, team[entry.author]?.name || '', entry.domain, areaInfo(businessArea(entry)).title].join(' ').toLocaleLowerCase()
    if (!terms.every(term => text.includes(term))) return false
  }
  if (includeTag && tag.value) {
    const selected = normalizedTag(tag.value)
    if (!entry.tags.some(item => normalizedTag(item) === selected)) return false
  }
  return true
}

const tagOptions = computed(() => {
  const names = apiMode
    ? (apiFacets.value.tags || []).slice(0, 20).map(item => item.name).filter(Boolean)
    : (() => {
        const seen = new Map<string, number>()
        for (const item of scoped.value) {
          if (!demoMatches(item, false)) continue
          for (const value of item.tags) seen.set(value, (seen.get(value) || 0) + 1)
        }
        return [...seen.keys()].sort((a, b) => seen.get(b)! - seen.get(a)!)
      })()
  if (tag.value && !names.includes(tag.value)) names.unshift(tag.value)
  return names
})
const tags = computed(() => tagOptions.value.slice(0, 10))
const hotTerms = computed(() => tags.value.slice(0, 4))

const hits = computed(() => {
  return sorted(scoped.value.filter(entry => demoMatches(entry)), order.value)
})

const displayItems = computed(() => apiMode ? apiItems.value : hits.value)
const hasActiveFilters = computed(() =>
  category.value !== '全部' || Boolean(query.value.trim())
  || Boolean(area.value) || Boolean(tag.value)
  || limitedOnly.value || onlyHighScore.value
  || scope.value !== '全部领域',
)

function kindQuery() {
  if (category.value === '全部') return undefined
  if (category.value === '小工具') return 'UTILITY'
  if (category.value === '脚本') return 'SCRIPT'
  return category.value
}

function sortQuery() {
  const map: Record<string, string> = {
    综合排序: 'score',
    最多下载: 'downloads',
    评分最高: 'rating',
    最多收藏: 'favorites',
    最近更新: 'updated_at',
  }
  return map[order.value] || 'score'
}

function domainIdForFilter() {
  if (!area.value) return undefined
  return apiDomainList.value.find(item => item.display_name === area.value || item.id === area.value)?.id || areaIdFallback()
}

function areaIdFallback() {
  return apiDomainList.value.find(item => item.display_name === area.value)?.id
}

async function loadApiTools(reset: boolean) {
  if (!apiMode) return
  const sequence = ++listSequence
  if (reset) {
    apiNextCursor.value = null
  }
  apiLoading.value = true
  apiError.value = ''
  try {
    const ownerDept = scope.value !== '全部领域'
      ? apiDepartments.value.find(dept => dept.name === scope.value)?.id
      : undefined
    const page = await listTools({
      q: query.value.trim() || undefined,
      kind: kindQuery(),
      domain_id: domainIdForFilter(),
      owner_dept_id: ownerDept,
      tag: tag.value.trim() || undefined,
      min_rating: onlyHighScore.value ? RATING_THRESHOLD : undefined,
      limited_only: limitedOnly.value || undefined,
      sort: sortQuery(),
      include_facets: true,
      cursor: reset ? undefined : apiNextCursor.value || undefined,
      limit: 20,
    })
    if (sequence !== listSequence) return
    const cards = page.items || []
    const mapped = cards.map(card => toEntry(card, hub.uid))
    for (const entry of mapped) {
      if (entry.api?.audienceSummary) {
        entry.targets = (entry.api.audienceSummary.direct_departments || [])
          .map(dept => dept.name)
          .filter(name => name && name !== entry.domain)
      }
    }
    apiItems.value = reset ? mapped : [...apiItems.value, ...mapped]
    apiNextCursor.value = page.next_cursor || null
    apiTotal.value = typeof page.total === 'number' ? page.total : null
    apiFacets.value = (page.facets as { tags?: { name: string; count: number }[] } | undefined) || {}
  } catch (err) {
    if (sequence !== listSequence) return
    apiError.value = err instanceof Error ? err.message : '工具列表加载失败'
    if (reset) {
      apiItems.value = []
      apiTotal.value = null
    }
  } finally {
    if (sequence === listSequence) apiLoading.value = false
  }
}

async function loadBoard() {
  if (!apiMode || !apiCanRankings.value) {
    apiBoard.value = []
    return
  }
  const view = apiRankingsView.value
  if (!view?.assignment_id) return
  const sequence = ++boardSequence
  apiBoardLoading.value = true
  apiBoardError.value = ''
  try {
    const page = await getRankings({
      entity: 'person',
      metric: 'contribution',
      period_mode: 'current',
      limit: 5,
      domain_id: domainIdForFilter(),
    }, view.assignment_id)
    if (sequence !== boardSequence) return
    apiBoard.value = (page.items || []).map(item => {
      const ref = item.person
      const uid = ref?.id
        ? teamIndex(ref.id, ref.display_name, ref.avatar_url ?? undefined, ref.department?.name ?? '')
        : 0
      return {
        uid,
        name: ref?.display_name || ref?.name || '同事',
        face: team[uid]?.face || '',
        value: Number(item.value || 0),
      }
    })
  } catch (err) {
    if (sequence !== boardSequence) return
    apiBoardError.value = err instanceof Error ? err.message : '贡献者榜加载失败'
    apiBoard.value = []
  } finally {
    if (sequence === boardSequence) apiBoardLoading.value = false
  }
}

function scheduleApiLoad() {
  if (!apiMode) return
  if (debounceTimer) clearTimeout(debounceTimer)
  debounceTimer = setTimeout(() => { void loadApiTools(true) }, 250)
}

function search(term: string) {
  query.value = term
  menu.value = ''
  input.value?.focus({ preventScroll: true })
  window.scrollTo({ top: 0, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
}

function selectTag(value: string) {
  tag.value = value
  menu.value = ''
  window.scrollTo({ top: 0, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
}

function clear() {
  resetFilters()
  scope.value = '全部领域'
  savePrefs()
}

function selectTapFilter(key: string) {
  if (apiMode) {
    void loadApiTools(true)
  }
  void key
}

onMounted(async () => {
  if (!apiMode) return
  try {
    const page = await listDepartmentOptions()
    apiDepartments.value = page.items || []
  } catch {
    apiDepartments.value = []
  }
  restoringFilters = true
  restoreMarketFilterPrefs({
    scopes: apiDepartments.value.map(dept => dept.name),
    areas: apiDomainList.value.map(domain => domain.display_name),
  })
  savePrefs()
  await nextTick()
  restoringFilters = false
  await loadApiTools(true)
  await loadBoard()
})
onUnmounted(() => { if (debounceTimer) clearTimeout(debounceTimer) })
defineExpose({ focus: () => input.value?.focus() })

watch(
  [
    query,
    category,
    order,
    scope,
    area,
    tag,
    limitedOnly,
    onlyHighScore,
    () => apiViews.value.length,
  ],
  () => {
    if (!apiMode || restoringFilters) return
    savePrefs()
    scheduleApiLoad()
  },
)
watch(
  [() => area.value, () => apiRankingsView.value?.assignment_id],
  () => { if (apiMode) void loadBoard() },
)
</script>
<template>
  <section class="search-band">
    <div class="frame banner">
      <div class="finder">
        <h1>发现与分享<span>效率工具</span></h1>
        <form class="search row" role="search" @submit.prevent="input?.blur()">
          <Search :size="21" aria-hidden="true"/>
          <input ref="input" v-model="query" aria-label="搜索工具" placeholder="搜索 SKILL、MCP、小工具、脚本或作者..." autocomplete="off" @keydown.esc="query=''"/>
          <button v-if="query" type="button" class="icon-btn" title="清空搜索" @click="search('')"><X :size="17"/></button>
          <kbd v-else>/</kbd>
          <button class="primary" type="submit">搜索</button>
        </form>
        <div v-if="hotTerms.length" class="hot row"><span class="row"><Flame :size="15"/>热门标签</span><button v-for="t in hotTerms" :key="t" :aria-pressed="tag === t" @click="selectTag(t)">{{ t }}</button></div>
      </div>
      <div class="art" aria-hidden="true"></div>
    </div>
  </section>
  <main class="frame market">
    <section class="collection">
      <div class="row switchbar">
        <div class="row categories">
          <button v-for="(c, i) in categories" :key="c" :aria-pressed="category === c" :class="{ active: category === c }" @click="category = c"><component :is="icons[i]" :size="17"/>{{ c }}</button>
        </div>
        <div class="row controls">
          <div class="anchor" @click.stop>
            <button class="sort row" :aria-expanded="menu === 'sort'" @click="toggle('sort')"><ArrowDownWideNarrow :size="17"/>{{ order }}<ChevronDown :size="14"/></button>
            <div v-if="menu === 'sort'" class="popover">
              <button v-for="s in sorts" :key="s" :class="{ accent: order === s }" @click="order = s; menu = ''">{{ s }} <Check v-if="order === s" :size="15"/></button>
            </div>
          </div>
          <label class="filter-select">所属团队
            <select v-model="scope" aria-label="按所属团队筛选"><option value="全部领域">不限</option><option v-for="d in scopeOptions" :key="d.value" :value="d.value">{{ d.label }}</option></select>
          </label>
          <label class="filter-select">业务领域
            <select v-model="area" aria-label="按业务领域筛选"><option value="">全部领域</option><option v-for="d in apiMode ? apiDomainList : []" :key="d.id" :value="d.display_name">{{ d.display_name }}</option><option v-for="a in apiMode ? [] : catalog" :key="a.id" :value="a.title">{{ a.title }}</option></select>
          </label>
          <label class="filter-select">标签
            <select v-model="tag" aria-label="按标签筛选"><option value="">全部标签</option><option v-for="t in tagOptions" :key="t" :value="t">{{ t }}</option></select>
          </label>
          <label class="filter-check" :class="{ active: onlyHighScore }"><input v-model="onlyHighScore" type="checkbox" aria-label="仅看评分 4.8 及以上"><span>评分 ≥ 4.8</span></label>
          <label class="filter-check" :class="{ active: limitedOnly }"><input v-model="limitedOnly" type="checkbox" aria-label="仅看限定范围共享"><span>限定范围</span></label>
          <div class="row view-toggle">
            <button class="icon-btn" title="网格视图" aria-label="网格视图" :aria-pressed="grid" @click="grid = true"><Grid2X2 :size="18"/></button>
            <button class="icon-btn" title="列表视图" aria-label="列表视图" :aria-pressed="!grid" @click="grid = false"><List :size="19"/></button>
          </div>
        </div>
      </div>
      <div class="result-summary row" v-if="hasActiveFilters || apiMode">
        <span v-if="apiMode">
          共 {{ apiTotal ?? apiItems.length }} 项，已展示 {{ apiItems.length }} 项
        </span>
        <span v-else>{{ hits.length }} 个结果</span>
        <button v-if="category !== '全部'" @click="category = '全部'">{{ category }} <X :size="13"/></button>
        <button v-if="query.trim()" @click="query = ''">{{ query }} <X :size="13"/></button>
        <button v-if="scope !== '全部领域'" @click="scope = '全部领域'">{{ scope }} <X :size="13"/></button>
        <button v-if="area" @click="area = ''">{{ areaTitle }} <X :size="13"/></button>
        <button v-if="tag" @click="tag = ''">标签：{{ tag }} <X :size="13"/></button>
        <button v-if="onlyHighScore" @click="onlyHighScore = false">评分 ≥ 4.8 <X :size="13"/></button>
        <button v-if="limitedOnly" @click="limitedOnly = false">限定范围共享 <X :size="13"/></button>
        <button class="accent" @click="clear">清除条件</button>
      </div>

      <div v-if="apiMode && apiError && apiItems.length" class="api-inline-error" role="alert">
        {{ apiError }} <button type="button" class="secondary" @click="loadApiTools(false)">重试加载更多</button>
      </div>

      <div class="cards" :key="(!apiMode ? category + order + grid + area : grid ? 'grid' : 'list')" :class="{ list: !grid }" v-if="displayItems.length">
        <ResourceCard v-for="item in displayItems" :key="item.id" :item="item"/>
      </div>
      <div v-else-if="apiMode && apiLoading" class="empty"><LoaderCircle class="spin" :size="22"/>正在加载工具…</div>
      <div v-else-if="apiMode && apiError" class="empty" role="alert">
        <SearchX/><h3>工具列表加载失败</h3><p class="minor">{{ apiError }}</p>
        <button class="secondary" type="button" @click="loadApiTools(true)"><RefreshCw :size="15"/>重试</button>
      </div>
      <div v-else class="empty"><SearchX/><h3>没有找到匹配的工具</h3><button class="secondary" @click="clear">查看全部工具</button></div>

      <div v-if="apiMode && apiNextCursor" class="load-more-wrap">
        <button type="button" class="secondary" :disabled="apiLoading" @click="loadApiTools(false)">
          <LoaderCircle v-if="apiLoading" class="spin" :size="15"/>{{ apiLoading ? '正在加载…' : '加载更多' }}
        </button>
      </div>
    </section>
    <aside>
      <div v-if="!apiMode || apiCanRankings" class="rail">
        <div class="rail-title row">
          <h2><Trophy class="cup" :size="21"/>贡献者榜</h2>
          <button class="row subtle" @click="rankingsEntity = 'person'; rankingsMetric = 'contribution'; rankingsDomainId = domainIdForFilter() || ''; ranking = '贡献者榜'; navigate('排行榜')">查看全部<ChevronRight :size="14"/></button>
        </div>
        <template v-if="apiMode">
          <p class="minor rail-note">{{ area ? `${area} · 当前累计积分` : '全部可见工具 · 当前累计积分' }}</p>
          <div v-if="apiBoardLoading && !apiBoard.length" class="minor rail-note">正在加载榜单…</div>
          <div v-else-if="apiBoardError" class="minor rail-note">{{ apiBoardError }} <button type="button" class="accent" @click="loadBoard">重试</button></div>
          <button class="row leader" v-for="(item, i) in apiBoard" :key="item.uid" type="button" @click="showPerson(item.uid)">
            <RankNumber :index="i"/><img v-if="item.face" :src="item.face" alt=""/><span v-else class="avatar-letter">{{ item.name.slice(0, 1) }}</span>
            <span>{{ item.name }}</span><b>{{ number(item.value) }}</b>
          </button>
          <p v-if="!apiBoard.length && !apiBoardLoading && !apiBoardError" class="minor">暂无可上榜成员</p>
        </template>
        <template v-else>
          <button class="row leader" v-for="({ uid, value }, i) in board.slice(0, 5)" :key="uid" @click="showPerson(uid)">
            <RankNumber :index="i"/><img :src="team[uid].face" alt=""/><span>{{ team[uid].name }}</span><b>{{ number(value) }}</b>
          </button>
          <p v-if="!board.length" class="minor">暂无上榜成员</p>
        </template>
      </div>
      <div class="rail" v-if="tags.length">
        <div class="rail-title row"><h2><Tags :size="20" class="accent"/>热门标签</h2></div>
        <div class="row tag-list"><button v-for="t in tags" :key="t" :class="{ active: tag === t }" :aria-pressed="tag === t" @click="selectTag(t)"><span>#</span> {{ t }}</button></div>
      </div>
    </aside>
  </main>
</template>
<style scoped>
.categories button svg{transition:transform .24s ease}.categories button:hover svg{transform:rotate(-10deg) scale(1.1)}.categories button.active svg{animation:pop .29s ease}.finder .search{transition:box-shadow .22s,border-color .22s}.result-summary{animation:arrive .2s}.hot button{transition:transform .2s}.hot button:hover{transform:translateY(-2px)}
.rail-note{margin:0 0 8px;color:var(--muted);font-size:12px}.load-more-wrap{display:flex;justify-content:center;padding:18px 0 4px}.api-inline-error{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:9px 12px;border-radius:8px;background:#fff1ef;color:#9c3424;font-size:13px;margin-bottom:12px}.avatar-letter{width:33px;height:33px;border-radius:50%;background:#fff1e7;color:#b84307;display:grid;place-items:center;font-size:13px;font-weight:650}.spin{animation:spin 1s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
@media(max-width:680px){.controls .sort+.popover{right:auto;left:0}}
.search-band{background:#fff2e7;position:relative;overflow:hidden;border-bottom:1px solid #ffead9}
.search-band:before{content:'';position:absolute;right:-5%;top:0;width:67%;height:100%;background:url('./assets/pattern.webp') center left/100% 100% no-repeat}
.banner{display:flex;align-items:center;position:relative;height:244px}
.finder{width:min(61%,700px);position:relative;z-index:1;padding-left:12px}
h1{font-size:35px;font-weight:760;line-height:1.32;margin:0 0 19px;color:#21232b}h1 span{color:var(--orange)}
.search{height:56px;border-radius:10px;background:white;box-shadow:0 4px 14px #ad562011,0 1px 3px #96461b0a;border:1px solid #ffd3b7;padding:5px 5px 5px 18px;gap:12px;color:#888e9b}
.search:focus-within{border-color:#ff945f;box-shadow:0 0 0 3px #ff651314}.search input{flex:1;min-width:0;color:var(--ink);font-size:15px;border:none;background:none;outline:none;padding:0;height:100%}
.search input::placeholder{color:#969aa4}.search .primary{font-size:15px;height:100%;width:84px;border-radius:7px}
kbd{font:14px 'Inter Variable',sans-serif;width:23px;height:23px;border:1px solid #e5e6e9;display:grid;place-content:center;border-radius:5px;color:#9b9da4}
.hot{margin-top:16px;gap:6px 19px;flex-wrap:wrap;color:#6b686a;font-size:13px}.hot span{gap:5px;color:#797171}.hot svg{fill:#ff7840;stroke:#ff7840}.hot button:hover,.hot button[aria-pressed=true],.subtle:hover,.leader:hover{color:var(--orange)}
.art{position:absolute;right:3%;width:39%;height:100%;background:url('./assets/toolbox-branded.webp') center/contain no-repeat;filter:drop-shadow(0 10px 7px #e9622718)}
.art:before{content:'';position:absolute;bottom:3%;left:29%;width:45%;height:8%;background-color:#cc531438;filter:blur(11px);border-radius:50%;z-index:-1}
.market{display:grid;grid-template-columns:minmax(0,1fr) 276px;gap:26px;align-items:start;padding-block:27px 64px}
.collection{min-width:0}.switchbar{justify-content:space-between;gap:10px;flex-wrap:wrap;row-gap:10px;margin-bottom:19px}.categories{gap:6px}
.categories button{display:flex;gap:7px;align-items:center;height:37px;padding:0 14px;white-space:nowrap;font-weight:550;color:#535964;border-radius:7px;font-size:15px}.categories button.active{color:white;background:#24272e}.categories button:not(.active):hover,.icon-btn:hover{background:#edeef1}
.controls{gap:7px;color:#5c626e;flex-wrap:wrap;justify-content:flex-start}.sort{gap:5px;font-weight:500;white-space:nowrap;height:32px;font-size:13px}.sort:hover{color:var(--ink)}.filter-select,.filter-check{display:flex;align-items:center;gap:4px;font-size:11px;color:var(--muted);white-space:nowrap}.filter-select select{height:32px;border:1px solid #dfe2e7;border-radius:7px;background:white;padding:0 6px;color:#3f4a5a;font-size:12px;max-width:96px}.filter-check{height:32px;padding:0 8px;border:1px solid #dfe2e7;border-radius:7px;background:white;color:#3f4a5a;font-size:12px;cursor:pointer}.filter-check input{width:14px;height:14px;margin:0;accent-color:var(--orange)}.filter-check.active{background:#fff3ea;border-color:#f3c7ac;color:var(--orange)}
.view-toggle{gap:1px;padding-left:9px;border-left:1px solid #dedfe3;height:21px}.view-toggle button{width:31px;color:#959ba6}.view-toggle button[aria-pressed=true]{color:var(--orange)}
.cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:17px}.cards.list{grid-template-columns:minmax(0,1fr);gap:10px}
.result-summary{gap:10px;flex-wrap:wrap;margin-bottom:17px;color:var(--muted);font-size:13px}.result-summary button{display:flex;align-items:center;gap:5px;overflow-wrap:anywhere;text-align:left}.result-summary button:not(.accent){padding:5px 8px;background:#eeeff2;border-radius:5px}
aside{background:white;border:1px solid var(--line);border-radius:8px;padding:0 20px;min-width:0}
.rail{padding:20px 0}.rail+.rail{border-top:1px solid var(--line);padding-bottom:23px}.rail-title{justify-content:space-between;margin-bottom:14px}.rail-title h2{font-size:17px;display:flex;align-items:center;gap:8px}.cup{color:#ef8c03;fill:#ffcf4f}.subtle{color:var(--muted);font-size:12px;gap:2px}
.leader{gap:11px;width:100%;height:54px;font-weight:550}.leader img{width:33px;height:33px;border-radius:50%}.leader b{margin-left:auto;color:#5d6571;font-size:14px;font-weight:580}.leader:nth-child(2) b{color:var(--orange)}
.tag-list{flex-wrap:wrap;gap:9px 7px;padding-top:3px}.tag-list button{background:#f5f6f8;color:#626874;border-radius:5px;font-size:13px;padding:6px 9px}.tag-list button span{color:#9da2ab}.tag-list button:hover,.tag-list button.active{color:var(--orange);background:#fff1e9}
@media(max-width:1300px){.market{gap:20px;grid-template-columns:minmax(0,1fr) 252px}.cards{gap:14px}.categories button{padding:0 12px;font-size:14px}.finder{padding-left:4px}.banner{height:232px}aside{padding:0 16px}}
@media(max-width:1140px){.market{grid-template-columns:minmax(0,1fr) 222px;gap:16px}.categories button{padding:0 9px;gap:4px}.categories{gap:2px}.controls{gap:6px}.leader{gap:8px}.cards{grid-template-columns:repeat(2,minmax(0,1fr))}.art{right:0}}
@media(max-width:1200px){.switchbar{flex-wrap:wrap;row-gap:10px}.controls{width:100%;justify-content:flex-start;flex-wrap:wrap}}
@media(max-width:985px){.market{grid-template-columns:minmax(0,1fr)}.cards{grid-template-columns:repeat(3,minmax(0,1fr))}aside{display:grid;grid-template-columns:1fr 1fr;gap:36px}.rail+.rail{border:none}h1{font-size:30px}.banner{height:212px}.finder{padding:0}}
@media(max-width:815px){.cards{grid-template-columns:repeat(2,minmax(0,1fr))}.search{padding-left:12px;gap:8px;height:50px}kbd{display:none}.search input{font-size:14px}.search .primary{width:66px}.hot{gap:14px}}
@media(max-width:680px){.switchbar{flex-wrap:wrap;gap:12px;margin-bottom:12px}.controls,.categories{width:100%}.categories{justify-content:space-between}.categories button{height:34px;gap:4px;padding:0 8px;font-size:14px}.categories svg{display:none}.categories button:first-child svg{display:block}.view-toggle{margin-left:auto;border:none}.market{padding-top:18px}.banner{height:196px}.finder{width:100%}h1{font-size:25px;margin:8px 0 20px}.art{height:91px;top:-1px;right:-12px;width:138px}.hot{gap:13px;font-size:12px;margin-top:13px}.search{height:47px}.search input{font-size:13px}aside{display:block}.rail+.rail{border-top:1px solid var(--line)}}
@media(max-width:600px){.cards{grid-template-columns:minmax(0,1fr)}}
@media(max-width:380px){.art{width:109px;top:1px}h1{font-size:22px}.hot{gap:9px}.categories button{padding:0 6px}}
</style>
