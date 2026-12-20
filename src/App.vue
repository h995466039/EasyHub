<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch, nextTick, type Component } from 'vue'
import { ChevronDown, Bell, Plus, Layers, Check, X, Users, Bookmark, ShieldCheck, UserRound, Medal, Building2, LogOut, ArrowRightLeft } from 'lucide-vue-next'
import { view, views, selectView } from './store'
import Dashboard from './Dashboard.vue'
import Administration from './Administration.vue'
import AreaPicker from './AreaPicker.vue'
import { Gauge, Store, Trophy } from 'lucide-vue-next'
import DemoBar from './DemoBar.vue'
import { isDemo } from './store'
import { accountRole, canAdmin, reviewer, roleName } from './store'
import { Settings2 } from 'lucide-vue-next'
import { domains, number } from './model'
import { accounts, team } from './data'
import { hub, menu, modal, notices, navigate, page, me, scope, openDetail, openHash, closeModal, switchUser, toggle, toSpace, selected, publish, message, profile, library, queue, apiMode, apiError, apiReady, apiAuthenticated, logoutApi, openNotice, markAllNotices, retryNotifications, apiReviewerView, apiOrgView, apiOrgLabel, apiCanCreate, apiCanRankings, apiMe, apiUnreadCount, apiModuleErrors, loadApi, apiHasReview, restoreApi, publishDirty, apiCapabilities, apiCursors, loadMoreNotices, transferTargetId, apiProfileRole, apiProfileDepartment } from './store'
import Approvals from './Approvals.vue'
import OrgAdmin from './OrgAdmin.vue'
import Rankings from './Rankings.vue'
import ApiDashboard from './ApiDashboard.vue'
import ApiLogin from './ApiLogin.vue'
import TransferSheet from './TransferSheet.vue'
import StatisticsPanel from './StatisticsPanel.vue'
import AuditPanel from './AuditPanel.vue'
import ApplicationsPanel from './ApplicationsPanel.vue'
import Market from './Market.vue'
import Workspace from './Workspace.vue'
import Detail from './Detail.vue'
import Publish from './Publish.vue'
import AppIcon from './AppIcon.vue'
import CommandDeck from './CommandDeck.vue'
import { buildLabel } from './buildInfo'
import { Moon, Sun } from 'lucide-vue-next'
import './night.css'
import './daylight.css'
import daylightMark from './assets/easyhub-logo.png'
import nightMark from './assets/easyhub-logo-inverse.png'
const deck=ref<InstanceType<typeof CommandDeck>>()
const menuTrigger=ref<HTMLElement | null>(null)
const themeKey=isDemo?'easyhub:showcase:v1:skin':'easyhub:skin'
const dark=ref(false)
try {dark.value=localStorage.getItem(themeKey)==='night-v2'} catch { /* Browser storage is optional. */ }
watch(dark,(enabled,old)=>{
  document.documentElement.classList.toggle('night',enabled)
  if(old!==undefined) {
    try {localStorage.setItem(themeKey,enabled?'night-v2':'light')}catch { /* Keep the session theme. */ }
  }
},{immediate:true,flush:'sync'})
function glow(e:PointerEvent){
  if(e.pointerType==='touch'||!dark.value||matchMedia('(prefers-reduced-motion: reduce)').matches) return
  const el=(e.target as Element).closest<HTMLElement>('.mast,.kpi,.resource,.leader')
  if(!el) return
  const bounds=el.getBoundingClientRect()
  const x=(e.clientX-bounds.left)/bounds.width, y=(e.clientY-bounds.top)/bounds.height
  el.style.setProperty('--spot-x',`${x*100}%`);el.style.setProperty('--spot-y',`${y*100}%`)
  if(el.classList.contains('mast')) el.style.setProperty('--drift',`${(x-.5)*18}px`)
}
const market = ref<InstanceType<typeof Market>>()
const dialog = ref<HTMLDialogElement>()
const apiPagesWithRankings = ['驾驶舱', '工具集市', '排行榜', '我的空间'] as const
const apiPagesWithoutRankings = ['驾驶舱', '工具集市', '我的空间'] as const
const pages = computed<ReadonlyArray<'驾驶舱' | '工具集市' | '排行榜' | '我的空间'>>(() => apiMode
  ? (apiCanRankings.value ? apiPagesWithRankings : apiPagesWithoutRankings)
  : apiPagesWithRankings)
const navIcons: Record<string, Component> = { '驾驶舱': Gauge, '工具集市': Store, '排行榜': Trophy, '我的空间': UserRound }
const works = computed(() => library.value.filter(e=>e.author===profile.value))
const unread = computed(() => apiMode ? apiUnreadCount.value > 0 : notices.value.some(n=>!n.read))
function isEditingTarget(target: EventTarget | null) {
  return target instanceof HTMLInputElement
    || target instanceof HTMLTextAreaElement
    || target instanceof HTMLSelectElement
    || (target instanceof HTMLElement && target.isContentEditable)
}
function toggleMenu(name: string, event: MouseEvent) {
  const trigger = event.currentTarget instanceof HTMLElement ? event.currentTarget : null
  if (menu.value === name) {
    menu.value = ''
    return
  }
  menuTrigger.value = trigger
  toggle(name)
}
function handleKey(e: KeyboardEvent) {
  if (e.key === 'Escape') {
    const hadMenu = Boolean(menu.value)
    menu.value = ''
    if (hadMenu && menuTrigger.value) {
      const trigger = menuTrigger.value
      void nextTick(() => trigger.focus())
    }
    return
  }
  if (e.key==='/' && !e.ctrlKey && !e.metaKey && !e.altKey && !document.querySelector('dialog[open]') && !isEditingTarget(e.target)) {
    e.preventDefault(); menu.value = ''; if (market.value) market.value.focus();else deck.value?.open()
  }
}
function requestClose() {
  if (modal.value === 'publish' && apiMode && publishDirty.value) {
    if (!window.confirm('有尚未保存的修改，确定放弃并关闭吗？')) return
  }
  closeModal()
}
watch(modal, async value => {
  if (!value) return dialog.value?.close()
  await nextTick(); dialog.value?.showModal(); dialog.value?.scrollTo(0,0)
})
watch(apiAuthenticated, authenticated => {
  if (apiMode && authenticated && location.hash) openHash()
}, { flush: 'post' })
onMounted(() => {
  window.addEventListener('hashchange',openHash); window.addEventListener('keydown',handleKey)
  if (location.hash) openHash()
})
onUnmounted(() => {
  window.removeEventListener('hashchange',openHash); window.removeEventListener('keydown',handleKey)
})
</script>
<template>
  <ApiLogin v-if="apiMode && !apiAuthenticated" />
  <main v-else-if="apiMode && apiMe && apiMe.status !== 'ACTIVE'" class="frame pending-page">
    <section class="panel pending-card">
      <h1>{{ apiMe.status === 'UNASSIGNED' ? '主属部门尚未分配' : '账号暂不可用' }}</h1>
      <p class="minor" v-if="apiMe.status === 'UNASSIGNED'">
        你的账号已登录，但当前没有生效的主属部门，暂时不能浏览集市、投稿或下载。请联系组织管理员完成分配后重新检查。
      </p>
      <p class="minor" v-else>当前账号已停用，请联系数据通信维护部管理员。</p>
      <div class="row">
        <button class="primary" type="button" @click="restoreApi()">重新检查</button>
        <button class="secondary" type="button" @click="logoutApi()"><LogOut :size="16"/>退出登录</button>
      </div>
    </section>
  </main>
  <div v-else class="app" @click="menu=''" @pointermove.passive="glow">
    <DemoBar v-if="isDemo"/>
    <header>
      <div class="frame row topbar">
        <button class="brand row" @click="navigate('驾驶舱')" aria-label="Easy Hub 首页">
          <img class="brand-mark" :src="dark?nightMark:daylightMark" width="38" height="38" alt="" draggable="false"/>
          <img class="brand-type" src="./assets/hub-wordmark.svg" alt="Easy Hub" width="118" height="17" draggable="false"/>
        </button>
        <nav class="row">
          <button v-for="p in pages" :key="p" :aria-current="page===p?'page':undefined" :class="{current:page===p}" @click="navigate(p)"><component :is="navIcons[p]" :size="17"/>{{ p }}</button>
          <button v-if="!apiMode && reviewer" class="audit-link" :class="{current:page==='审核中心'}" @click="navigate('审核中心')">审核中心<sup v-if="queue.length">{{ queue.length }}</sup></button>
          <button v-if="!apiMode && canAdmin" class="admin-link" :class="{current:page==='系统管理'}" @click="navigate('系统管理')">系统管理</button>
        </nav>
        <div class="row actions">
          <CommandDeck ref="deck" v-model="dark"/>
          <AreaPicker v-if="!apiMode && (page==='工具集市'||page==='排行榜')"/>
          <div class="anchor view-anchor" v-else-if="!apiMode" @click.stop>
            <button class="row view-picker" :title="`${roleName(view.roleId)} · ${view.scope}`" :aria-expanded="menu==='views'" aria-label="切换驾驶舱视角" @click="toggleMenu('views', $event)">
              <Building2 :size="17"/>
              <span>{{ view.scope }}</span><span>{{ view.label }}</span>
              <ChevronDown :size="14"/>
            </button>
            <div v-if="menu==='views'" class="popover view-options">
              <small>驾驶舱视角</small>
              <button v-for="v in views" :key="v.id" :class="{accent:v.id===view.id}" @click="selectView(v.id)">
                <span>{{ v.label }} · {{ v.scope }}<small class="role-caption">{{ roleName(v.roleId) }}</small></span><Check v-if="v.id===view.id" :size="16"/>
              </button>
            </div>
          </div>
          <button v-if="!apiMode || apiCanCreate" class="primary launch" aria-label="发布工具" title="发布工具" @click="publish()"><Plus :size="19"/><span>发布工具</span></button>
          <button v-if="!apiMode" class="icon-btn theme-switch" :title="dark?'切换浅色主题':'切换夜航主题'" :aria-label="dark?'切换浅色主题':'切换夜航主题'" @click="dark=!dark"><component :is="dark?Sun:Moon" :key="String(dark)" :size="19"/></button>
          <div class="anchor" @click.stop>
            <button class="icon-btn bell" :class="{dot:unread}" :aria-expanded="menu==='notices'" aria-label="通知" title="通知" @click="toggleMenu('notices', $event)"><Bell :size="21"/></button>
            <div class="popover notes" v-if="menu==='notices'">
              <div class="row"><strong>消息通知</strong><button v-if="unread" class="accent" @click="markAllNotices">全部已读</button></div>
              <div v-if="apiMode && apiModuleErrors.notifications" class="notes-error">
                消息加载失败：{{ apiModuleErrors.notifications }}
                <button type="button" @click="retryNotifications">重试</button>
              </div>
              <p class="minor" v-if="!notices.length && !(apiMode && apiModuleErrors.notifications)">暂无新消息</p>
              <button v-for="(n,i) in notices" :key="n.id || i" @click="openNotice(n)" :class="{unread:!n.read}">{{ n.text }}</button>
              <button v-if="apiMode && apiCursors.notices" type="button" class="load-more-link" @click="loadMoreNotices">加载更多消息</button>
            </div>
          </div>
          <div class="anchor" @click.stop>
            <button class="user row" :aria-expanded="menu==='user'" aria-label="个人菜单" @click="toggleMenu('user', $event)" :title="`${me.name} · ${apiMode ? apiProfileRole : accountRole(hub.uid)}`"><img :src="me.face" alt=""/><ChevronDown :size="14"/></button>
            <div class="popover usermenu" v-if="menu==='user'">
              <div><strong>{{ me.name }}</strong><p class="minor">{{ apiMode ? (apiProfileDepartment || me.domain) : me.domain }} · {{ apiMode ? apiProfileRole : accountRole(hub.uid) }}</p></div>
              <small v-if="apiMode" class="menu-section">我的内容</small>
              <button @click="toSpace('我的发布')"><UserRound/>我的发布</button>
              <button @click="toSpace('我维护')"><ShieldCheck/>我维护</button>
              <button v-if="!apiMode" @click="toSpace('交接')"><ArrowRightLeft/>交接确认</button>
              <button @click="toSpace('草稿箱')"><Layers/>草稿箱</button>
              <button @click="toSpace('我的收藏')"><Bookmark/>我的收藏</button>
              <template v-if="apiMode">
                <small v-if="apiHasReview || apiOrgView || apiCapabilities.has('app.metrics') || apiCapabilities.has('app.manage') || apiCapabilities.has('statistics.read') || apiCapabilities.has('audit.read')" class="menu-section">管理与查询</small>
                <button v-if="apiHasReview" @click="navigate('审核中心')"><ShieldCheck/>审核中心</button>
                <button v-if="apiOrgView" @click="navigate('系统管理')"><Settings2/>{{ apiOrgLabel }}</button>
                <button v-if="apiCapabilities.has('app.metrics') || apiCapabilities.has('app.manage')" @click="menu=''; modal='applications'"><Layers/>应用管理</button>
                <button v-if="apiCapabilities.has('statistics.read')" @click="menu=''; modal='statistics'"><Gauge/>统计口径查询</button>
                <button v-if="apiCapabilities.has('audit.read')" @click="menu=''; modal='audit'"><ShieldCheck/>操作审计</button>
                <small class="menu-section">通用</small>
              </template>
              <template v-else>
                <button v-if="reviewer" @click="navigate('审核中心')"><ShieldCheck/>审核中心</button>
                <button class="admin-menu" v-if="canAdmin" @click="navigate('系统管理')"><Settings2/>系统管理</button>
              </template>
              <button @click="modal='rules'"><Medal/>积分规则</button>
              <button class="menu-find" @click="deck?.open()"><Gauge/>快速搜索</button>
              <button v-if="apiMode" @click="dark=!dark;menu=''"><component :is="dark?Sun:Moon"/>{{ dark ? '切换浅色主题' : '切换夜间主题' }}</button>
              <button v-if="!apiMode" @click="modal='switch'"><Users/>切换演示身份</button>
              <button v-else @click="logoutApi()"><LogOut/>退出登录</button>
              <small class="build-stamp-menu">构建：{{ buildLabel() }}</small>
            </div>
          </div>
        </div>
      </div>
    </header>
    <div v-if="apiMode && apiError" class="api-banner error" role="alert">后端连接失败：{{ apiError }}。请确认 API 已启动并配置了 VITE_API_BASE_URL。</div>
    <div v-else-if="apiMode && apiModuleErrors.views" class="api-banner error" role="alert">
      工作权限加载失败：{{ apiModuleErrors.views }} <button type="button" @click="loadApi()">重试</button>
    </div>
    <div v-else-if="apiMode && !apiReady" class="api-banner">正在从 Easy Hub 后端加载真实数据…</div>
    <ApiDashboard v-if="page==='驾驶舱' && apiMode"/>
    <Dashboard v-else-if="page==='驾驶舱' && !apiMode" :key="view.id"/>
    <OrgAdmin v-else-if="page==='系统管理' && apiMode && apiOrgView"/>
    <Administration v-else-if="page==='系统管理' && !apiMode && canAdmin"/>
    <Approvals v-else-if="page==='审核中心' && apiMode && apiHasReview"/>
    <Market v-else-if="page==='工具集市'" ref="market"/>
    <Rankings v-else-if="page==='排行榜' && apiMode"/>
    <Workspace v-else :key="page"/>
    <dialog ref="dialog" :class="{wide:['publish','detail','review','transfer'].includes(modal), xwide:['applications','statistics','audit'].includes(modal)}" @cancel.prevent="requestClose" @click.self="modal!=='publish' && requestClose()" aria-labelledby="dialog-name">
      <div class="dialog-wrap" v-if="modal" :key="modal">
        <button class="icon-btn close" aria-label="关闭窗口" @click="requestClose"><X :size="21"/></button>
        <Publish v-if="modal==='publish'"/>
        <Detail v-else-if="(modal==='detail'||modal==='review') && selected" :item="selected" :key="selected.id"/>
        <section v-else-if="modal==='switch'">
          <h2 id="dialog-name">切换演示身份</h2>
          <p class="minor">本机演示数据 · 身份与操作仅保存在当前浏览器</p>
          <button class="account row" v-for="i in accounts" :key="i" @click="switchUser(i)">
            <img :src="team[i].face" alt=""/><div><strong>{{ team[i].name }}</strong><span class="minor">{{ team[i].domain }}</span></div><span class="account-role">{{ accountRole(i) }}</span><Check :size="17" class="accent" v-if="i===hub.uid"/>
          </button>
        </section>
        <section v-else-if="modal==='person'">
          <h2 id="dialog-name" class="row person-name"><img :src="team[profile].face" alt=""/>{{ team[profile].name }}<small>{{ team[profile].domain }}</small></h2>
          <h3>已分享 {{ number(works.length) }} 个工具</h3>
          <button class="account row" v-for="e in works" :key="e.id" @click="openDetail(e)"><AppIcon :name="e.icon"/><strong>{{ e.name }}</strong><span class="minor">{{ e.kind }}</span></button>
        </section>
        <TransferSheet v-else-if="modal==='transfer' && transferTargetId" :transfer-id="transferTargetId"/>
        <StatisticsPanel v-else-if="modal==='statistics'"/>
        <AuditPanel v-else-if="modal==='audit'"/>
        <ApplicationsPanel v-else-if="modal==='applications'"/>
        <section class="rules" v-else>
          <h2 id="dialog-name">贡献积分规则</h2>
          <p>以当前领域内有权查看的上架工具为准。贡献者积分为其工具积分之和。</p>
          <div v-for="[k,v] in [['首次上架','20 分 / 工具'],['首次有效使用','1 分 / 人'],['有效收藏','2 分 / 人'],['4 星及以上好评','3 分 / 人']]" :key="k" class="row"><span>{{ k }}</span><strong>{{ v }}</strong></div>
          <p class="minor">试点 v1 · {{ apiMode ? '当前组织数据' : '演示数据' }}。下载、访问和作者本人互动不加分。同一人对同一工具的每项行为只计一次，取消收藏、修改评价或归档后重新计算。</p>
        </section>
      </div>
      <div v-if="message && modal" class="toast" role="status">{{ message }}</div>
    </dialog>
    <div class="toast" v-if="message&&!modal" role="status">{{ message }}</div>
  </div>
</template>
<style scoped>
.api-banner{padding:10px 24px;background:#eef7ff;color:#285b82;border-bottom:1px solid #cfe6f7;font-size:13px}
.api-banner.error{background:#fff1ef;color:#9c3424;border-color:#f3cec7}
.notes > button.load-more-link{justify-content:center;color:var(--orange);border-top:1px solid var(--line);border-radius:0 0 6px 6px;margin-top:4px}
.notes-error{padding:10px 12px;margin:6px 0;border-radius:8px;background:#fff1ef;color:#9c3424;font-size:12px;line-height:1.6;display:flex;justify-content:space-between;gap:8px}
.build-stamp-menu{display:block;padding:8px 12px 4px;color:#8a919e;font-size:10px;line-height:1.5;white-space:normal}
.usermenu{width:min(252px,90vw)}
.menu-section{display:block;padding:10px 12px 4px;margin-top:4px;border-top:1px solid var(--line);color:var(--muted);font-size:11px;font-weight:650;letter-spacing:.02em}
.usermenu > .menu-section + button{padding-top:7px}
:global(.night) .usermenu{background:var(--panel);border-color:var(--line)}
.pending-page{max-width:720px;margin:56px auto;padding:0 18px}
.pending-card{border:1px solid var(--line);border-radius:16px;background:#fff;padding:28px;display:grid;gap:16px}
.pending-card h1{font-size:24px;margin:0}
.pending-card .row{gap:10px}
</style>
