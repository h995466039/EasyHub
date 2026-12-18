import { computed, reactive, ref, watch } from 'vue'
import { createHub, team } from './data'
import { demoViews } from './dashboard'
import { assignmentsFor, initialDirectory, renameRole, roleIds, type Directory, type RoleId } from './access'
import { makeDraft, submission } from './submission'
import { defaultCatalog,resolveArea } from './catalog'
import { businessArea } from './model'
import { applyOrg, initialOrg, planChange, type OrgChange } from './organization'
import type { Draft, Area } from './model'
import { canReview, contributors, isVisible, type Entry, type Hub, type Kind, type Sort } from './model'
import { apiMode, devPerson } from './api/config'
import { deleteVersion, ensureSession, getDrafts, getFavorites, getMe, getMyReviews, getMyTools, getNotifications, getReviews, getTool, getVersion, getViews, listDomains, listTools, loginUsername, logoutSession, readAllNotifications, readNotification, setFavorite } from './api/client'
import { applyDetail, applyReviews, syncPerson, toEntry, toEntryFromBrief, toNotice } from './api/adapters'
import { removeReview, upsertReview } from './api/client'
import { draftFromVersion, kindFromApi, stepFromApi } from './publishApi'
import type { ApiDraftItem } from './api/types'
import { domains } from './model'

export { apiMode } from './api/config'
export const isDemo = import.meta.env.MODE==='demo' && !apiMode
const prefix=isDemo?'easyhub:showcase:v1:':''
const key = isDemo?prefix+'state':'easy-hub-prototype-v1'
function load(): Hub {
  if (apiMode) return {uid:0,entries:[],notices:[]}
  try {
    const data = JSON.parse(localStorage.getItem(key) || 'null')
    if (data && team[data.uid] && Array.isArray(data.entries) && Array.isArray(data.notices)) return data
  } catch { /* The page can also be used with browser storage disabled. */ }
  return createHub()
}
export const hub = reactive(load())
export const apiReady = ref(!apiMode)
export const apiAuthenticated = ref(false)
export const loginPending = ref(false)
export const apiAuthError = ref('')
export const apiError = ref('')
export const apiRole = ref('')
export const apiPersonName = ref('')
let authGeneration = 0
let authMutation: Promise<void> = Promise.resolve()
let logoutInFlight = false

async function withAuthMutation<T>(task: () => Promise<T>): Promise<T> {
  const previous = authMutation
  let release!: () => void
  authMutation = new Promise<void>(resolve => { release = resolve })
  await previous.catch(() => {})
  try {
    return await task()
  } finally {
    release()
  }
}
const apiViewStorageKey = 'easyhub:api-view'
function savedApiViewKey() {
  try { return localStorage.getItem(apiViewStorageKey) || '' } catch { return '' }
}
export const apiViews = ref<import('./api/types').ApiView[]>([])
export const apiViewKey = ref(savedApiViewKey())
export const apiActiveView = computed(() => {
  const views = apiViews.value
  return views.find(item => `${item.assignment_id}:${item.template_key}` === apiViewKey.value)
    || views.find(item => item.template_key === 'personal')
    || views[0]
    || null
})
export function apiViewId(view: import('./api/types').ApiView) {
  return `${view.assignment_id}:${view.template_key}`
}
export function setApiView(view: import('./api/types').ApiView | string) {
  const key = typeof view === 'string' ? view : apiViewId(view)
  if (!apiViews.value.some(item => apiViewId(item) === key)) return
  apiViewKey.value = key
  try { localStorage.setItem(apiViewStorageKey, key) } catch { /* Session-only preference. */ }
}
export const apiTemplateLabels: Record<string, string> = {
  personal: '个人驾驶舱',
  creator: '个人运营驾驶舱',
  department: '部门驾驶舱',
  organization: '组织驾驶舱',
  operations: '运营驾驶舱',
  platform: '平台驾驶舱',
  application: '应用驾驶舱',
}
export function apiViewLabel(view: import('./api/types').ApiView) {
  return apiTemplateLabels[view.template_key] || view.display_name
}
export const apiDraftItems = ref<ApiDraftItem[]>([])
export const apiMe = ref<import('./api/types').ApiMe | null>(null)
export const apiCanCreate = computed(() =>
  apiViews.value.some(view => view.actions?.includes('tools.create')),
)
export const apiReviewerView = computed(() =>
  apiViews.value.find(view => view.actions?.includes('release.review')) || null,
)
export const apiRankingsView = computed(() =>
  apiViews.value.find(view => view.actions?.includes('rankings.read')) || null,
)
export const apiCanRankings = computed(() => Boolean(apiRankingsView.value))
export const apiOrgManagementView = computed(() =>
  apiViews.value.find(
    view => view.template_key !== 'personal' && view.actions?.includes('departments.manage'),
  ) || null,
)
export const apiOrgView = computed(() =>
  apiOrgManagementView.value
    || apiViews.value.find(
      view => view.template_key !== 'personal' && view.actions?.includes('directory.read'),
    )
    || null,
)
export const apiOrgCanManage = computed(() =>
  Boolean(apiOrgManagementView.value),
)
export const apiOrgLabel = computed(() =>
  apiOrgCanManage.value ? '系统管理' : '组织目录',
)
const detailCache = new Map<string, Promise<void>>()

export async function restoreApi(): Promise<void> {
  if (!apiMode) return
  const generation = ++authGeneration
  apiReady.value = false
  try {
    const ok = await withAuthMutation(async () => {
      if (generation !== authGeneration) return false
      await ensureSession()
      return loadApi(generation)
    })
    if (generation !== authGeneration) return
    apiAuthenticated.value = ok
    if (!ok) apiError.value = apiError.value || '数据加载失败'
  } catch (error) {
    if (generation !== authGeneration) return
    apiAuthenticated.value = false
    apiError.value = error instanceof Error ? error.message : ''
  } finally {
    if (generation === authGeneration) apiReady.value = true
  }
}

export async function loginApi(username: string, password: string): Promise<boolean> {
  if (!apiMode) return true
  const generation = ++authGeneration
  loginPending.value = true
  apiAuthError.value = ''
  apiError.value = ''
  try {
    const ok = await withAuthMutation(async () => {
      if (generation !== authGeneration) return false
      await loginUsername(username, password)
      return loadApi(generation)
    })
    if (generation !== authGeneration) return false
    if (!ok) {
      apiAuthenticated.value = false
      apiAuthError.value = apiError.value || '登录后数据加载失败'
      return false
    }
    apiAuthenticated.value = true
    return true
  } catch (error) {
    if (generation !== authGeneration) return false
    apiAuthenticated.value = false
    apiAuthError.value = error instanceof Error ? error.message : '登录失败，请稍后重试'
    return false
  } finally {
    if (generation === authGeneration) {
      loginPending.value = false
      apiReady.value = true
    }
  }
}

export async function logoutApi(): Promise<void> {
  if (!apiMode || logoutInFlight) return
  logoutInFlight = true
  const generation = ++authGeneration
  const logoutRequest = logoutSession().catch(() => undefined)
  try {
    await withAuthMutation(() => logoutRequest)
  } finally {
    logoutInFlight = false
    if (generation !== authGeneration) return
    loginPending.value = false
    apiAuthenticated.value = false
    apiReady.value = false
    apiError.value = ''
    apiAuthError.value = ''
    hub.entries = []
    hub.notices = []
    apiViews.value = []
    apiDraftItems.value = []
    apiMe.value = null
    apiRole.value = ''
    apiPersonName.value = ''
    detailCache.clear()
    hub.catalog = undefined
    closeModal()
    profile.value = 0
    showRatings.value = false
    page.value = '工具集市'
    space.value = '我的发布'
    ranking.value = '贡献者榜'
    resetFilters()
    scope.value = '全部领域'
  }
}

export async function loadApi(requestGeneration = authGeneration): Promise<boolean> {
  if (!apiMode) return true
  if (requestGeneration !== authGeneration) return false
  apiReady.value = false
  apiError.value = ''
  try {
    const person = await getMe()
    if (requestGeneration !== authGeneration) return false
    apiMe.value = person
    apiPersonName.value = person.display_name
    hub.uid = syncPerson(person)
    const views = await getViews()
    if (requestGeneration !== authGeneration) return false
    apiViews.value = views.items
    if ((page.value === '审核中心' && !apiReviewerView.value)
      || (page.value === '系统管理' && !apiOrgView.value)
      || (page.value === '排行榜' && !apiRankingsView.value)) {
      page.value = '工具集市'
      closeModal()
    }
    if (!views.items.some(item => apiViewId(item) === apiViewKey.value)) {
      const order = ['organization', 'department', 'operations', 'platform', 'application', 'creator', 'personal']
      const preferred = [...views.items].sort(
        (a, b) => order.indexOf(a.template_key) - order.indexOf(b.template_key),
      )[0] || views.items[0]
      if (preferred) setApiView(preferred)
    }
    const rolePriority: Record<string, number> = {
      organization: 0, department: 0, platform: 1, application: 2, operations: 3, creator: 4, personal: 5,
    }
    const primaryView = [...views.items].sort(
      (a, b) => (rolePriority[a.template_key] ?? 9) - (rolePriority[b.template_key] ?? 9),
    )[0]
    apiRole.value = primaryView?.display_name || '员工'
    const [result, myTools, favorites, myReviews, notifications, draftPage, domainPage] = await Promise.all([
      listTools({ limit: 100 }),
      getMyTools(),
      getFavorites(),
      getMyReviews(),
      getNotifications(),
      getDrafts(),
      listDomains(),
    ])
    if (requestGeneration !== authGeneration) return false
    hub.catalog = (domainPage.items || []).map(domain => ({
      id: domain.display_name,
      title: domain.display_name,
      icon: 0,
    }))
    apiDraftItems.value = draftPage.items || []
    const byId = new Map<string, Entry>()
    for (const card of result.items) byId.set(card.id, toEntry(card, hub.uid))
    for (const card of myTools.items) {
      // Unsubmitted drafts live in 草稿箱; returned/pending tools stay in 我的发布.
      if (card.status === 'DRAFT' && !card.pending_version && !card.returned_reason) continue
      byId.set(card.id, toEntry(card, hub.uid))
    }
    for (const card of favorites.items) {
      const entry = toEntry(card, hub.uid)
      entry.savers = [hub.uid]
      const existing = byId.get(card.id)
      if (existing && existing.author === hub.uid && existing.api) {
        entry.status = existing.status
        entry.reason = existing.reason
        entry.api = {
          ...entry.api,
          pendingVersion: existing.api.pendingVersion,
          returnedReason: existing.api.returnedReason,
        }
      }
      byId.set(card.id, entry)
    }
    const reviewOnly = new Map<string, Entry>()
    for (const review of myReviews.items) {
      const existing = byId.get(review.tool.id)
      if (existing) {
        existing.reviews = [{ uid: hub.uid, score: review.score, text: review.text, time: Date.parse(review.updated_at || '') || Date.now() }]
        if (existing.api) existing.api.myReviewEtag = review.etag
      } else {
        const entry = toEntryFromBrief(review.tool, hub.uid, review)
        reviewOnly.set(review.tool.id, entry)
      }
    }
    await Promise.all([...reviewOnly.values()].map(async entry => {
      try {
        applyDetail(entry, await getTool(entry.id), hub.uid)
        byId.set(entry.id, entry)
      } catch { /* Omit tools that are no longer readable by this user. */ }
    }))
    if (requestGeneration !== authGeneration) return false
    hub.entries = [...byId.values()]
    detailCache.clear()
    hub.notices = notifications.items.map(notice => toNotice(notice, hub.uid))
    apiReady.value = true
    return true
  } catch (error) {
    if (requestGeneration !== authGeneration) return false
    apiError.value = error instanceof Error ? error.message : '后端连接失败'
    apiReady.value = true
    return false
  }
}

async function hydrateEntry(entry: Entry): Promise<void> {
  if (!apiMode) return
  const existing = detailCache.get(entry.id)
  if (existing) return existing
  const generation = authGeneration
  const task = (async () => {
    const detail = await getTool(entry.id)
    applyDetail(entry, detail, hub.uid)
    const reviews = await getReviews(entry.id)
    applyReviews(entry, reviews.items, reviews, hub.uid)
  })()
  detailCache.set(entry.id, task)
  try {
    await task
  } catch (error) {
    if (detailCache.get(entry.id) !== task) return
    detailCache.delete(entry.id)
    if (generation === authGeneration) {
      toast(error instanceof Error ? error.message : '详情加载失败')
    }
  }
}
const baseline=initialOrg(team)
export const organization=computed(()=>hub.org ?? baseline)
if(hub.org) applyOrg(hub.org,team)
export function changeOrg(change:OrgChange,revision:number) {
  if(!canAdmin.value || !isDemo) throw Error('当前身份无权调整组织')
  const org=organization.value
  if(org.history.length!==revision) throw Error('组织已更新，请重新预览')
  const {next,text}=planChange(org,change,team,hub.entries)
  next.history=[{at:Date.now(),actor:me.value.name,text},...org.history]
  commitPreview({...hub,org:next})
  applyOrg(next,team)
  if(change.kind==='transfer') resetFilters()
  toast('组织变更已保存')
}
export const me = computed(() => team[hub.uid])
export const library = computed(() => {
  void organization.value
  if (apiMode) return hub.entries.filter(e => e.status === '已上架')
  return hub.entries.filter(e => isVisible(e, me.value))
})
export const reviewer = computed(()=>apiMode ? undefined : assignmentsFor(hub.uid,'release.review')[0])
export const canAdmin = computed(()=>!apiMode && assignmentsFor(hub.uid,'directory.read').some(a=>a.scope==='全组织'))
export const queue = computed(() => {
  if (apiMode || !reviewer.value) return []
  void organization.value
  return hub.entries.filter(e => canReview(e, hub.uid))
})
const roleKey=prefix+'easyhub:directory:v1'
function readDirectory():Directory {
  const stored=localStorage.getItem(roleKey)
  if (!stored) return initialDirectory()
  const data:Directory=JSON.parse(stored)
  if (!Array.isArray(data.log) || !roleIds.every(id=>typeof data.names[id]?.name==='string' && Number.isInteger(data.names[id].revision))) throw Error('角色目录异常，未覆盖本机数据')
  return data
}
export const directory=ref(initialDirectory())
function refreshDirectory() {
  try { directory.value=readDirectory() } catch { /* Keep the last readable preview. */ }
}
refreshDirectory()
window.addEventListener('storage',event=>{if(event.key===roleKey) refreshDirectory()})
export function roleName(id:RoleId) { return directory.value.names[id].name }
export function accountRole(uid:number) {
  if (apiMode) return apiRole.value || '员工'
  return roleName(assignmentsFor(uid,'release.review')[0]?.roleId ?? 'staff')
}
export async function rename(id:RoleId,revision:number,input:string) {
  if (apiMode) throw Error('API 模式的角色改名将在下一阶段接入')
  const actor=hub.uid
  const commit=()=>{
    if(actor!==hub.uid || !canAdmin.value) throw Error('当前身份已变更，请重新登录')
    const latest=readDirectory()
    directory.value=latest
    const next=renameRole(latest,actor,team[actor].name,id,revision,input)
    try { localStorage.setItem(roleKey,JSON.stringify(next)) }
    catch { throw Error('本机存储不可用，改名未保存') }
    directory.value=next
  }
  if (navigator.locks) await navigator.locks.request(roleKey,commit)
  else commit()
}
export const mine = computed(() => hub.entries.filter(e => e.author === hub.uid))
export const views = computed(() => demoViews(hub.uid, me.value.domain, mine.value.length > 0))
const preference = (uid=hub.uid) => `${prefix}easyhub:view:${uid}`
export function resetDemo() {
  if (!isDemo) return
  try {
    for (const storageKey of [key,roleKey,prefix+'skin',...team.map((_,i)=>preference(i))]) localStorage.removeItem(storageKey)
    location.reload()
  } catch { toast('本机存储不可用，请检查浏览器设置') }
}
function savedView() {
  try { return localStorage.getItem(preference()) } catch { return null }
}
const viewId = ref(savedView())
export const view = computed(() => views.value.find(v=>v.id===viewId.value) ?? views.value.find(v=>v.template==='creator') ?? views.value[0])
export function selectView(id: string) {
  if (!views.value.some(v=>v.id===id)) return
  viewId.value = id
  try { localStorage.setItem(preference(), id) } catch { toast('当前视角仅在本页有效') }
  navigate('驾驶舱')
}
export const bookmarks = computed(() => library.value.filter(e => e.savers.includes(hub.uid)))
export const notices = computed(() => hub.notices.filter(n => n.uid === hub.uid))
export const page = ref<'驾驶舱' | '工具集市' | '排行榜' | '我的空间' | '审核中心' | '系统管理'>(apiMode?'工具集市':'驾驶舱')
export const space = ref<'我的发布' | '草稿箱' | '我的收藏' | '我的评价'>('我的发布')
export const drafts = computed<Draft[]>(() => {
  if (!apiMode) return (hub.drafts ?? []).filter(d => d.uid === hub.uid)
  return apiDraftItems.value.map(item => ({
    id: item.version_id,
    uid: hub.uid,
    targetId: item.tool_id,
    time: Date.parse(item.updated_at || '') || Date.now(),
    step: stepFromApi(item.step),
    kind: kindFromApi(item.kind),
    name: item.name || '未命名工具',
    version: '',
    desc: '',
    instructions: '',
    tags: '',
    area: '综合办公',
    manifest: { environment: '', access: '', fields: [] },
    mode: 'url',
    url: '',
    audience: 'OWNER_ONLY',
    targets: [],
    api: {
      toolId: item.tool_id,
      versionId: item.version_id,
      revision: item.revision,
      etag: item.etag || `"${item.revision}"`,
    },
  }))
})
export const activeDraft = ref<Draft>()
export const area = ref<Area | ''>('')
export const catalog=computed(()=>hub.catalog ?? defaultCatalog)
export const areaInfo=(id:string)=>resolveArea(hub,id)
export const areaTitle=computed(()=>area.value?areaInfo(area.value).title:'全部领域')
export const grid = ref(true)
export const scope = ref('全部领域')
export const scoped = computed(() => library.value.filter(e => (scope.value === '全部领域' || scope.value === e.domain) && (!area.value || businessArea(e)===area.value)))
export const board = computed(() => contributors(scoped.value))
export const query = ref('')
export const category = ref<'全部' | Kind>('全部')
export const order = ref<Sort>('综合排序')
export const limitedOnly = ref(false)
export const onlyHighScore = ref(false)
export const menu = ref('')
export const modal = ref<'detail' | 'publish' | 'rules' | 'person' | 'switch' | 'review' | ''>('')
export const selected = ref<Entry>()
export const profile = ref(0)
export const ranking = ref<'贡献者榜' | '工具榜'>('贡献者榜')
export const message = ref('')
let timer: ReturnType<typeof setTimeout>
export function toast(text: string) {
  clearTimeout(timer)
  message.value = text
  timer = setTimeout(() => message.value = '', 2800)
}
export function persist() {
  if (apiMode) return true
  try { localStorage.setItem(key, JSON.stringify(hub)); return true }
  catch { return false }
}
watch(hub, () => { if (!apiMode && !persist()) toast('本地存储不可用，当前更改仅在本页有效') })
watch(modal, (name) => {
  menu.value = ''
  document.body.style.overflow = name ? 'hidden' : ''
})
export function toggle(name: string) { menu.value = menu.value === name ? '' : name }
export function resetFilters() {
  category.value = '全部'; order.value = '综合排序'; query.value = ''
  limitedOnly.value = false; onlyHighScore.value = false; area.value=''
}
export function navigate(to: typeof page.value) {
  if (apiMode) {
    const allowed = to === '驾驶舱' || to === '工具集市' || to === '我的空间'
      || (to === '排行榜' && apiRankingsView.value)
      || (to === '审核中心' && apiReviewerView.value)
      || (to === '系统管理' && apiOrgView.value)
    if (!allowed) {
      toast('该页面将在下一阶段接入真实接口')
      return
    }
  }
  if (!apiMode && ((to==='审核中心' && !reviewer.value) || (to==='系统管理' && !canAdmin.value))) return
  closeModal(); menu.value = ''
  page.value = to
  window.scrollTo({ top: 0 })
}
export function toSpace(which: typeof space.value) { space.value = which; navigate('我的空间') }
export function switchUser(id: number) {
  if (apiMode) { toast('API 模式使用 VITE_DEV_PERSON 或公司 SSO 切换身份'); return }
  if (!team[id]) return
  hub.uid = id; scope.value = '全部领域'; ranking.value = '贡献者榜'; space.value = '我的发布'
  viewId.value = savedView()
  resetFilters(); navigate('驾驶舱'); toast(`已切换为${me.value.name} · ${accountRole(id)}`)
}
export function showPerson(id: number) { profile.value = id; modal.value = 'person' }
export const showRatings = ref(false)
export function openDetail(e: Entry, review = false, ratings = false) {
  if (review && canReview(e, hub.uid)) modal.value = 'review'
  else if (apiMode || isVisible(e, me.value) || (hub.uid === e.author && e.status!=='已上架')) modal.value = 'detail'
  else { toast('此工具不可用或不在你的访问范围内'); return }
  showRatings.value = ratings && !review && (apiMode || isVisible(e, me.value))
  selected.value = e
  if (!review && (apiMode || isVisible(e, me.value))) {
    replaceHash('#tool/' + e.id)
    void hydrateEntry(e)
  }
}
export function openHash() {
  if (!location.hash.startsWith('#tool/')) { closeModal(); return }
  if (apiMode && !apiAuthenticated.value) return
  const e = library.value.find(e => '#tool/' + e.id === location.hash)
  if (e) openDetail(e)
  else { closeModal(); toast('此工具不可用或不在你的访问范围内') }
}
function replaceHash(hash: string) {
  if (location.hash !== hash) history.replaceState(null, '', location.href.split('#')[0] + hash)
}
export function closeModal() {
  modal.value = ''; selected.value = undefined; activeDraft.value=undefined
  if (location.hash.startsWith('#tool/')) replaceHash('')
}
export async function refreshDrafts() {
  if (!apiMode) return
  try {
    const page = await getDrafts()
    apiDraftItems.value = page.items || []
  } catch { /* Keep the last readable list. */ }
}
export async function publish(e?: Entry) {
  if (apiMode) {
    const fit = areaInfo(!e && area.value ? area.value : (e ? businessArea(e) : '综合办公')).id
    if (e) {
      const target = apiDraftItems.value.find(item => item.tool_id === e.id)
      const draft = target && drafts.value.find(d => d.api?.versionId === target.version_id)
      if (!draft) { toast('未找到可编辑草稿，请刷新后重试'); return }
      await resumeDraft(draft)
      return
    }
    const draft = makeDraft(hub.uid)
    draft.area = fit
    activeDraft.value = draft
    selected.value = undefined
    modal.value = 'publish'
    return
  }
  if (e && (e.author!==hub.uid || !['已退回','已归档'].includes(e.status))) return
  const saved = e && drafts.value.find(d=>d.targetId===e.id)
  if (saved) return resumeDraft(saved)
  activeDraft.value=makeDraft(hub.uid,e)
  activeDraft.value.area=areaInfo(!e && area.value?area.value:activeDraft.value.area).id
  selected.value = e; modal.value = 'publish'
}
export async function resumeDraft(d:Draft) {
  if (apiMode) {
    const meta = d.api
    if (!meta) return
    try {
      const [version, domainPage] = await Promise.all([
        getVersion(meta.versionId),
        listDomains(),
      ])
      selected.value = mine.value.find(e => e.id === meta.toolId)
      const ownDeptName = apiMe.value?.department?.name || me.value.domain
      activeDraft.value = draftFromVersion(version, hub.uid, domainPage.items || [], ownDeptName)
      modal.value = 'publish'
    } catch (error) {
      toast(error instanceof Error ? error.message : '草稿加载失败')
    }
    return
  }
  if (d.uid!==hub.uid) return
  selected.value=mine.value.find(e=>e.id===d.targetId)
  activeDraft.value={...JSON.parse(JSON.stringify(d)), area:areaInfo(d.area).id}
  modal.value='publish'
}
export function commitPreview(next:Hub) {
  try { localStorage.setItem(key,JSON.stringify(next)) }
  catch { throw Error('未能保存：请检查本地存储空间，或减小附件后重试') }
  Object.assign(hub,next)
}
export async function deleteDraft(id:string) {
  if (apiMode) {
    const target = apiDraftItems.value.find(item => item.version_id === id)
    if (!target) return
    try {
      await deleteVersion(id, target.etag || `"${target.revision}"`)
      toast('已删除草稿')
      await refreshDrafts()
    } catch (error) {
      toast(error instanceof Error ? error.message : '草稿删除失败')
    }
    return
  }
  if (!drafts.value.some(d=>d.id===id)) return
  try { commitPreview({...hub,drafts:hub.drafts?.filter(d=>d.id!==id)}); toast('已删除草稿') }
  catch { toast('草稿删除失败，请检查本地存储') }
}
export function storeDraft(d:Draft, submit:boolean) {
  if (d.uid!==hub.uid || activeDraft.value?.id!==d.id) throw Error('此稿件已不可编辑')
  const remaining=(hub.drafts ?? []).filter(item=>item.id!==d.id)
  if (!submit) {
    commitPreview({...hub,drafts:[{...d,time:Date.now()},...remaining]})
    toSpace('草稿箱'); toast('草稿已保存至本机'); return
  }
  const item=submission(d,hub.uid,me.value,hub.entries)
  const notice={uid:hub.uid,text:`「${item.name}」已提交审核`,entry:item.id,read:false}
  commitPreview({...hub,drafts:remaining,entries:[item,...hub.entries.filter(e=>e.id!==item.id)],notices:[notice,...hub.notices]})
  toSpace('我的发布');toast('已提交审核')
}
export async function bookmark(e: Entry) {
  if (!apiMode && !isVisible(e, me.value)) return
  if (apiMode && hub.uid === e.author) return
  const wanted = !e.savers.includes(hub.uid)
  if (apiMode) {
    try {
      const result = await setFavorite(e.id, wanted)
      e.base.saves = result.favorites
      e.savers = wanted
        ? [...e.savers.filter(uid => uid !== hub.uid), hub.uid]
        : e.savers.filter(uid => uid !== hub.uid)
      toast(result.my_favorite ? '已加入我的收藏' : '已取消收藏')
    } catch (error) {
      toast(error instanceof Error ? error.message : '收藏失败')
    }
    return
  }
  const i = e.savers.indexOf(hub.uid)
  if (i < 0) e.savers.push(hub.uid)
  else e.savers.splice(i, 1)
  toast(i < 0 ? '已加入我的收藏' : '已取消收藏')
}
export async function submitReview(e: Entry, score: number, text: string) {
  if (!apiMode) {
    e.reviews = [{uid:hub.uid, time:Date.now(), text, score}, ...e.reviews.filter(r=>r.uid!==hub.uid)]
    return
  }
  const versionId = e.api?.versionId
  if (!versionId) throw Error('版本信息尚未加载，请稍后重试')
  const result = await upsertReview(e.id, versionId, score, text, e.api?.myReviewEtag)
  const saved = result.my_review
  e.base.votes = result.review_count
  e.base.rating = result.rating_avg ?? 0
  e.reviews = [{
    uid: hub.uid,
    score: saved?.score ?? score,
    text: saved?.text ?? text.trim(),
    time: Date.parse(saved?.updated_at || '') || Date.now(),
  }, ...e.reviews.filter(r => r.uid !== hub.uid)]
  if (e.api) {
    e.api.reviewCount = result.review_count
    e.api.myReviewEtag = saved?.etag
  }
}
export async function deleteEntryReview(e: Entry) {
  if (!apiMode) {
    e.reviews = e.reviews.filter(r=>r.uid!==hub.uid)
    return
  }
  const etag = e.api?.myReviewEtag
  if (!etag) throw Error('评价版本信息缺失，请刷新后重试')
  const result = await removeReview(e.id, etag)
  e.base.votes = result.review_count
  e.base.rating = result.rating_avg ?? 0
  e.reviews = e.reviews.filter(r=>r.uid!==hub.uid)
  if (e.api) {
    e.api.reviewCount = result.review_count
    e.api.myReviewEtag = undefined
  }
}
export function notify(e: Entry, text: string) {
  if (apiMode) return
  hub.notices.unshift({entry:e.id, text, read:false, uid:e.author})
}
export function openNotice(notice: { id?: string; entry: string; read: boolean }) {
  notice.read = true
  if (apiMode && notice.id) {
    void readNotification(notice.id).catch(() => {})
  }
  const entry = hub.entries.find(e => e.id === notice.entry)
  if (entry) openDetail(entry)
  else toast('关联工具已不可见')
}
export async function markAllNotices() {
  notices.value.forEach(notice => { notice.read = true })
  if (apiMode) {
    try { await readAllNotifications() } catch { /* keep local read state */ }
  }
}
