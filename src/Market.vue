<script setup lang="ts">
import { computed, ref } from 'vue'
import { Search, X, LayoutGrid, Sparkles, Blocks, Wrench, SquareTerminal, ChevronDown, ChevronRight, Check, List, Flame, ArrowDownWideNarrow, SearchX, Trophy, SlidersHorizontal, Grid2X2, Tags } from 'lucide-vue-next'
import { category, query, order, scoped, board, navigate, menu, toggle, ranking, showPerson, resetFilters, scope, limitedOnly, onlyHighScore, apiMode, apiCanRankings, library } from './store'
import { types, sorts, sorted, score, number, domains, businessArea } from './model'
import { area, areaTitle, areaInfo, grid } from './store'
import { team } from './data'
import ResourceCard from './ResourceCard.vue'
import RankNumber from './RankNumber.vue'
const icons = [LayoutGrid, Sparkles, Blocks, Wrench, SquareTerminal]
const categories = ['全部', ...types] as const
const scopeOptions = computed(() => apiMode
  ? [...new Set(library.value.map(item => item.domain))].sort((a, b) => a.localeCompare(b, 'zh-CN'))
  : domains)
const input = ref<HTMLInputElement>()
const popular = ['周报生成','Figma','JSON','Excel']
const tags = computed(() => {
  const seen = new Map<string, number>()
  for (const item of scoped.value) for (const tag of item.tags) seen.set(tag, (seen.get(tag) || 0) + 1)
  return [...seen.keys()].sort((a,b) => seen.get(b)! - seen.get(a)!).slice(0,10)
})
const hits = computed(() => {
  const terms = query.value.toLowerCase().trim().split(/\s+/)
  return sorted(scoped.value.filter(e => {
    if (category.value !== '全部' && e.kind !== category.value) return false
    if (limitedOnly.value && !e.limited || onlyHighScore.value && score(e)<4.8) return false
    const text = [e.name,e.desc,e.kind,...e.tags,team[e.author].name,e.domain,areaInfo(businessArea(e)).title].join(' ').toLowerCase()
    return terms.every(t => text.includes(t))
  }), order.value)
})
function search(term: string) {
  query.value = term; menu.value = ''
  input.value?.focus({preventScroll:true}); window.scrollTo({top:0, behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'})
}
function clear() { resetFilters(); scope.value = '全部领域' }
defineExpose({ focus: () => input.value?.focus() })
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
        <div class="hot row"><span class="row"><Flame :size="15"/>热门搜索</span><button v-for="t in popular" :key="t" @click="search(t)">{{ t }}</button></div>
      </div>
      <div class="art" aria-hidden="true"></div>
    </div>
  </section>
  <main class="frame market">
    <section class="collection">
      <div class="row switchbar">
        <div class="row categories">
          <button v-for="(c,i) in categories" :key="c" :aria-pressed="category===c" :class="{active:category===c}" @click="category=c"><component :is="icons[i]" :size="17"/>{{ c }}</button>
        </div>
        <div class="row controls">
          <div class="anchor" @click.stop>
            <button class="sort row" :aria-expanded="menu==='sort'" @click="toggle('sort')"><ArrowDownWideNarrow :size="17"/>{{ order }}<ChevronDown :size="14"/></button>
            <div v-if="menu==='sort'" class="popover">
              <button v-for="s in sorts" :key="s" :class="{accent:order===s}" @click="order=s;menu=''">{{ s }} <Check v-if="order===s" :size="15"/></button>
            </div>
          </div>
          <div class="anchor" @click.stop>
            <button class="icon-btn filters" :aria-expanded="menu==='filter'" :class="{accent:onlyHighScore||limitedOnly||scope!=='全部领域'}" title="筛选工具" aria-label="筛选工具" @click="toggle('filter')"><SlidersHorizontal :size="18"/></button>
            <div v-if="menu==='filter'" class="popover filter-form">
              <strong>筛选工具</strong>
              <label>所属团队<select v-model="scope"><option value="全部领域">不限</option><option v-for="d in scopeOptions" :key="d" :value="d">{{ d }}</option></select></label>
              <label><input type="checkbox" v-model="limitedOnly"/>限定范围共享</label>
              <label><input type="checkbox" v-model="onlyHighScore"/>评分 4.8 及以上</label>
              <div class="row"><button @click="limitedOnly=onlyHighScore=false;scope='全部领域'">重置</button><button class="accent" @click="menu=''">完成</button></div>
            </div>
          </div>
          <div class="row view-toggle">
            <button class="icon-btn" title="网格视图" aria-label="网格视图" :aria-pressed="grid" @click="grid=true"><Grid2X2 :size="18"/></button>
            <button class="icon-btn" title="列表视图" aria-label="列表视图" :aria-pressed="!grid" @click="grid=false"><List :size="19"/></button>
          </div>
        </div>
      </div>
      <div class="result-summary row" v-if="category!=='全部' || query.trim() || onlyHighScore || limitedOnly || area || scope!=='全部领域'">
        <span>{{ hits.length }} 个结果</span>
        <button v-if="category!=='全部'" @click="category='全部'">{{ category }} <X :size="13"/></button>
        <button v-if="query.trim()" @click="query=''">{{ query }} <X :size="13"/></button>
        <button v-if="scope!=='全部领域'" @click="scope='全部领域'">{{ scope }} <X :size="13"/></button>
        <button v-if="onlyHighScore" @click="onlyHighScore=false">评分 ≥ 4.8 <X :size="13"/></button>
        <button v-if="area" @click="area=''">{{ areaTitle }} <X :size="13"/></button>
        <button v-if="limitedOnly" @click="limitedOnly=false">限定范围共享 <X :size="13"/></button>
        <button class="accent" @click="clear">清除条件</button>
      </div>
      <div class="cards" :key="category+order+grid+area" :class="{list:!grid}" v-if="hits.length">
        <ResourceCard v-for="item in hits" :key="item.id" :item="item"/>
      </div>
      <div class="empty" v-else><SearchX/><h3>没有找到匹配的工具</h3><button class="secondary" @click="clear">查看全部工具</button></div>
    </section>
    <aside>
      <div v-if="!apiMode || apiCanRankings" class="rail">
        <div class="rail-title row"><h2><Trophy class="cup" :size="21"/>贡献者榜</h2><button class="row subtle" @click="ranking='贡献者榜';navigate('排行榜')">查看全部<ChevronRight :size="14"/></button></div>
        <button class="row leader" v-for="({uid,value},i) in board.slice(0,5)" :key="uid" @click="showPerson(uid)">
          <RankNumber :index="i"/><img :src="team[uid].face" alt=""/><span>{{ team[uid].name }}</span><b>{{ number(value) }}</b>
        </button>
        <p v-if="!board.length" class="minor">暂无上榜成员</p>
      </div>
      <div class="rail" v-if="tags.length">
        <div class="rail-title row"><h2><Tags :size="20" class="accent"/>热门标签</h2></div>
        <div class="row tag-list"><button v-for="t in tags" :key="t" @click="search(t)"><span>#</span> {{ t }}</button></div>
      </div>
    </aside>
  </main>
</template>
<style scoped>
.filter-form select{max-width:118px}.categories button svg{transition:transform .24s ease}.categories button:hover svg{transform:rotate(-10deg) scale(1.1)}.categories button.active svg{animation:pop .29s ease}.finder .search{transition:box-shadow .22s,border-color .22s}.result-summary{animation:arrive .2s}.hot button{transition:transform .2s}.hot button:hover{transform:translateY(-2px)}
.controls .filter-form{width:224px;gap:17px;padding:16px}.filter-form select{margin-left:auto;padding:6px;border:1px solid #dfe2e7;border-radius:6px;background:white}.filter-form .row{gap:8px}
@media(max-width:680px){.controls .filter-form{right:auto;left:-90px}.controls .sort+.popover{right:auto;left:0}}
.search-band{background:#fff2e7;position:relative;overflow:hidden;border-bottom:1px solid #ffead9}
.search-band:before{content:'';position:absolute;right:-5%;top:0;width:67%;height:100%;background:url('./assets/pattern.webp') center left/100% 100% no-repeat}
.banner{display:flex;align-items:center;position:relative;height:244px}
.finder{width:min(61%,700px);position:relative;z-index:1;padding-left:12px}
h1{font-size:35px;font-weight:760;line-height:1.32;margin:0 0 19px;color:#21232b}h1 span{color:var(--orange)}
.search{height:56px;border-radius:10px;background:white;box-shadow:0 4px 14px #ad562011,0 1px 3px #96461b0a;border:1px solid #ffd3b7;padding:5px 5px 5px 18px;gap:12px;color:#888e9b}
.search:focus-within{border-color:#ff945f;box-shadow:0 0 0 3px #ff651314}.search input{flex:1;min-width:0;color:var(--ink);font-size:15px;border:none;background:none;outline:none;padding:0;height:100%}
.search input::placeholder{color:#969aa4}.search .primary{font-size:15px;height:100%;width:84px;border-radius:7px}
kbd{font:14px 'Inter Variable',sans-serif;width:23px;height:23px;border:1px solid #e5e6e9;display:grid;place-content:center;border-radius:5px;color:#9b9da4}
.hot{margin-top:16px;gap:19px;color:#6b686a;font-size:13px}.hot span{gap:5px;color:#797171}.hot svg{fill:#ff7840;stroke:#ff7840}.hot button:hover,.subtle:hover,.leader:hover{color:var(--orange)}
.art{position:absolute;right:3%;width:39%;height:100%;background:url('./assets/toolbox-branded.webp') center/contain no-repeat;filter:drop-shadow(0 10px 7px #e9622718)}
.art:before{content:'';position:absolute;bottom:3%;left:29%;width:45%;height:8%;background-color:#cc531438;filter:blur(11px);border-radius:50%;z-index:-1}
.market{display:grid;grid-template-columns:minmax(0,1fr) 276px;gap:26px;align-items:start;padding-block:27px 64px}
.collection{min-width:0}.switchbar{justify-content:space-between;gap:10px;margin-bottom:19px}.categories{gap:6px}
.categories button{display:flex;gap:7px;align-items:center;height:37px;padding:0 14px;white-space:nowrap;font-weight:550;color:#535964;border-radius:7px;font-size:15px}.categories button.active{color:white;background:#24272e}.categories button:not(.active):hover,.icon-btn:hover{background:#edeef1}
.controls{gap:10px;color:#5c626e}.sort{gap:6px;font-weight:500;white-space:nowrap;height:32px}.sort:hover{color:var(--ink)}.filters{width:28px}
.filter-form{padding:13px;display:grid;gap:13px;min-width:173px;color:var(--ink)}.filter-form label{display:flex;align-items:center;gap:8px;cursor:pointer}.filter-form input{width:16px;height:16px;margin:0}.filter-form button{background:var(--bg);justify-content:center}
.view-toggle{gap:1px;padding-left:9px;border-left:1px solid #dedfe3;height:21px}.view-toggle button{width:31px;color:#959ba6}.view-toggle button[aria-pressed=true]{color:var(--orange)}
.cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:17px}.cards.list{grid-template-columns:minmax(0,1fr);gap:10px}
.result-summary{gap:10px;flex-wrap:wrap;margin-bottom:17px;color:var(--muted);font-size:13px}.result-summary button{display:flex;align-items:center;gap:5px;overflow-wrap:anywhere;text-align:left}.result-summary button:not(.accent){padding:5px 8px;background:#eeeff2;border-radius:5px}
aside{background:white;border:1px solid var(--line);border-radius:8px;padding:0 20px;min-width:0}
.rail{padding:20px 0}.rail+.rail{border-top:1px solid var(--line);padding-bottom:23px}.rail-title{justify-content:space-between;margin-bottom:14px}.rail-title h2{font-size:17px;display:flex;align-items:center;gap:8px}.cup{color:#ef8c03;fill:#ffcf4f}.subtle{color:var(--muted);font-size:12px;gap:2px}
.leader{gap:11px;width:100%;height:54px;font-weight:550}.leader img{width:33px;border-radius:50%}.leader b{margin-left:auto;color:#5d6571;font-size:14px;font-weight:580}.leader:nth-child(2) b{color:var(--orange)}
.tag-list{flex-wrap:wrap;gap:9px 7px;padding-top:3px}.tag-list button{background:#f5f6f8;color:#626874;border-radius:5px;font-size:13px;padding:6px 9px}.tag-list button span{color:#9da2ab}.tag-list button:hover{color:var(--orange);background:#fff1e9}
@media(max-width:1300px){.market{gap:20px;grid-template-columns:minmax(0,1fr) 252px}.cards{gap:14px}.categories button{padding:0 12px;font-size:14px}.finder{padding-left:4px}.banner{height:232px}aside{padding:0 16px}}
@media(max-width:1140px){.market{grid-template-columns:minmax(0,1fr) 222px;gap:16px}.categories button{padding:0 9px;gap:4px}.categories{gap:2px}.controls{gap:6px}.leader{gap:8px}.cards{grid-template-columns:repeat(2,minmax(0,1fr))}.art{right:0}}
@media(max-width:985px){.market{grid-template-columns:minmax(0,1fr)}.cards{grid-template-columns:repeat(3,minmax(0,1fr))}aside{display:grid;grid-template-columns:1fr 1fr;gap:36px}.rail+.rail{border:none}h1{font-size:30px}.banner{height:212px}.finder{padding:0}}
@media(max-width:815px){.cards{grid-template-columns:repeat(2,minmax(0,1fr))}.search{padding-left:12px;gap:8px;height:50px}kbd{display:none}.search input{font-size:14px}.search .primary{width:66px}.hot{gap:14px}}
@media(max-width:680px){.switchbar{flex-wrap:wrap;gap:12px;margin-bottom:12px}.controls,.categories{width:100%}.categories{justify-content:space-between}.categories button{height:34px;gap:4px;padding:0 8px;font-size:14px}.categories svg{display:none}.categories button:first-child svg{display:block}.view-toggle{margin-left:auto;border:none}.market{padding-top:18px}.banner{height:196px}.finder{width:100%}h1{font-size:25px;margin:8px 0 20px}.art{height:91px;top:-1px;right:-12px;width:138px}.hot{gap:13px;font-size:12px;margin-top:13px}.search{height:47px}.search input{font-size:13px}aside{display:block}.rail+.rail{border-top:1px solid var(--line)}}
@media(max-width:600px){.cards{grid-template-columns:minmax(0,1fr)}}
@media(max-width:380px){.art{width:109px;top:1px}h1{font-size:22px}.hot{gap:9px}.categories button{padding:0 6px}}
</style>
