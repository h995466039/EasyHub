import { computed, reactive, ref, watch } from 'vue'
import { createHub, team } from './data'
import { demoViews } from './dashboard'
import { assignmentsFor, initialDirectory, renameRole, roleIds, type Directory, type RoleId } from './access'
import { makeDraft, submission } from './submission'
import { defaultCatalog,resolveArea } from './catalog'
import { businessArea, sorts, types } from './model'
import { applyOrg, initialOrg, planChange, type OrgChange } from './organization'
import type { Draft, Area } from './model'
import { canReview, contributors, isVisible, type Entry, type Hub, type Kind, type Sort } from './model'
import { apiMode, devPerson } from './api/config'
import { deleteVersion, createVersion, ensureSession, getDrafts, getFavorites, getMe, getMyReviews, getMyTools, getNotifications, getReviews, getTool, getVersion, getViews, listDomains, listTools, loginUsername, logoutSession, readAllNotifications, readNotification, setFavorite } from './api/client'
import { applyDetail, applyReviews, syncPerson, toEntry, toEntryFromBrief, toNotice } from './api/adapters'
import { removeReview, upsertReview } from './api/client'
import { draftFromVersion, kindFromApi, stepFromApi } from './publishApi'
import type { ApiDraftItem, ApiStatisticsPreset } from './api/types'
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
export const apiViewKey = ref('')
export const apiModuleErrors = reactive<Record<string, string>>({})
export const apiUnreadCount = ref(0)
export const pendingApprovalId = ref('')
export const pendingVersionId = ref('')
export const statisticsPreset = ref<ApiStatisticsPreset | null>(null)
export const apiCursors = reactive<Record<string, string | null>>({
  mine: null,
  maintained: null,
  favorites: null,
  reviews: null,
  drafts: null,
  notices: null,
})
export const apiPrefsKey = (personId: string) =>
  `easyhub:api-pref:v1:${import.meta.env.MODE}:${personId}`
type MarketFilterPrefs = {
  query?: string
  category?: '全部' | Kind
  order?: Sort
  scope?: string
  area?: string
  tag?: string
  limitedOnly?: boolean
  onlyHighScore?: boolean
}
type ApiPlanPrefs = {
  viewId?: string
  page?: string
  space?: string
  ranking?: string
  market?: MarketFilterPrefs
}
function cleanMarketFilterPrefs(raw: unknown): MarketFilterPrefs {
  if (!raw || typeof raw !== 'object') return {}
  const value = raw as Record<string, unknown>
  const result: MarketFilterPrefs = {}
  if (typeof value.query === 'string') result.query = value.query
  if (
    typeof value.category === 'string'
    && (value.category === '全部' || (types as readonly string[]).includes(value.category))
  ) {
    result.category = value.category as MarketFilterPrefs['category']
  }
  if (
    typeof value.order === 'string'
    && (sorts as readonly string[]).includes(value.order)
  ) {
    result.order = value.order as Sort
  }
  if (typeof value.scope === 'string') result.scope = value.scope
  if (typeof value.area === 'string') result.area = value.area
  if (typeof value.tag === 'string') result.tag = value.tag
  if (typeof value.limitedOnly === 'boolean') result.limitedOnly = value.limitedOnly
  if (typeof value.onlyHighScore === 'boolean') result.onlyHighScore = value.onlyHighScore
  return result
}
function readPlan() {
  const personId = apiMe.value?.id
  if (!personId) return null
  try {
    const raw = localStorage.getItem(apiPrefsKey(personId))
    if (!raw) return null
    const parsed = JSON.parse(raw) as ApiPlanPrefs
    return parsed && typeof parsed === 'object' ? parsed : null
  } catch {
    return null
  }
}
export function savePrefs() {
  if (!apiMode) return
  const personId = apiMe.value?.id
  if (!personId) return
  try {
    localStorage.setItem(
      apiPrefsKey(personId),
      JSON.stringify({
        viewId: apiViewKey.value,
        page: page.value,
        space: space.value,
        ranking: ranking.value,
        market: {
          query: query.value,
          category: category.value,
          order: order.value,
          scope: scope.value,
          area: area.value,
          tag: tag.value,
          limitedOnly: limitedOnly.value,
          onlyHighScore: onlyHighScore.value,
        },
      }),
    )
  } catch {
    /* Session-only preference. */
  }
}
export function restoreMarketFilterPrefs(
  options?: {
    scopes?: readonly string[]
    areas?: readonly string[]
  },
) {
  const prefs = cleanMarketFilterPrefs(readPlan()?.market)
  query.value = prefs.query ?? ''
  category.value = prefs.category ?? '全部'
  order.value = prefs.order ?? '综合排序'
  scope.value = (
    options?.scopes
    && prefs.scope
    && prefs.scope !== '全部领域'
    && !options.scopes.includes(prefs.scope)
  )
    ? '全部领域'
    : prefs.scope || '全部领域'
  area.value = (
    options?.areas
    && prefs.area
    && !options.areas.includes(prefs.area)
  )
    ? ''
    : prefs.area || ''
  tag.value = prefs.tag ?? ''
  limitedOnly.value = prefs.limitedOnly ?? false
  onlyHighScore.value = prefs.onlyHighScore ?? false
}
export const apiActiveView = computed(() => {
  const views = apiViews.value
  const saved = apiViewKey.value
  return (
    views.find(item => `${item.assignment_id}:${item.template_key}` === saved)
    || views.find(item => item.template_key === 'personal')
    || views[0]
    || null
  )
})
export function apiViewId(view: import('./api/types').ApiView) {
  return `${view.assignment_id}:${view.template_key}`
}
export function setApiView(view: import('./api/types').ApiView | string) {
  const key = typeof view === 'string' ? view : apiViewId(view)
  if (!apiViews.value.some(item => apiViewId(item) === key)) return
  apiViewKey.value = key
  savePrefs()
}
export const apiCapabilities = computed(() => {
  const caps = new Set<string>()
  for (const context of apiMe.value?.contexts || []) {
    for (const key of context.capabilities || []) caps.add(key)
  }
  for (const view of apiViews.value) {
    for (const key of view.actions || []) caps.add(key)
  }
  return caps
})
export const apiReviewContexts = computed(() =>
  (apiMe.value?.contexts || []).filter(context =>
    (context.capabilities || []).includes('release.review'),
  ),
)
export const apiHasReview = computed(
  () => apiReviewContexts.value.length > 0
    || apiViews.value.some(view => view.actions?.includes('release.review')),
)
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
export const apiDomainList = ref<import('./api/types').ApiDomain[]>([])
export const apiMe = ref<import('./api/types').ApiMe | null>(null)
export const apiCanCreate = computed(() =>
  apiCapabilities.value.has('tools.create'),
)
export const apiReviewerView = computed(() =>
  apiViews.value.find(view => view.actions?.includes('release.review'))
    || (apiReviewContexts.value[0]
      ? {
          assignment_id: apiReviewContexts.value[0].assignment_id,
          role_id: apiReviewContexts.value[0].role_id,
          display_name: apiReviewContexts.value[0].display_name,
          template_key: '',
          scope_kind: apiReviewContexts.value[0].scope_kind,
          scope_id: apiReviewContexts.value[0].scope_id,
          scope_label: apiReviewContexts.value[0].scope_label,
          actions: apiReviewContexts.value[0].capabilities,
        }
      : null),
)
export const apiRankingsView = computed(() => {
  const active = apiActiveView.value
  if (active?.actions?.includes('rankings.read')) return active
  const view = apiViews.value.find(item => item.actions?.includes('rankings.read'))
  if (view) return view
  const context = apiMe.value?.contexts?.find(item => item.capabilities.includes('rankings.read'))
  return context
    ? {
        assignment_id: context.assignment_id,
        role_id: context.role_id,
        display_name: context.display_name,
        template_key: '',
        scope_kind: context.scope_kind,
        scope_id: context.scope_id,
        scope_label: context.scope_label,
        actions: context.capabilities,
      }
    : null
})
export const apiProfileDepartment = computed(() =>
  apiMe.value?.department?.name || '',
)
export const apiProfileRole = computed(() => {
  const person = apiMe.value
  const title = person?.job_title?.trim()
  if (title) return title
  const contexts = person?.contexts || []
  const primary = contexts.find(context => context.scope_kind !== 'SELF') || contexts[0]
  return primary?.management_name || primary?.display_name || apiRole.value || '员工'
})
export const apiCanRankings = computed(() => Boolean(apiRankingsView.value))
export const apiOrgManagementView = computed(() => {
  const active = apiActiveView.value
  if (active?.actions?.includes('departments.manage')) {
    return active
  }
  return apiViews.value.find(
    view => view.template_key !== 'personal' && view.actions?.includes('departments.manage'),
  ) || (apiMe.value?.contexts || [])
    .filter(ctx => ctx.capabilities.includes('departments.manage'))
    .map(ctx => ({
      assignment_id: ctx.assignment_id,
      role_id: ctx.role_id,
      display_name: ctx.display_name,
      template_key: '',
      scope_kind: ctx.scope_kind,
      scope_id: ctx.scope_id,
      scope_label: ctx.scope_label,
      include_descendants: ctx.include_descendants,
      actions: ctx.capabilities,
    }))[0]
    || null
})
export const apiOrgView = computed(() => {
  const active = apiActiveView.value
  if (active && (active.actions?.includes('directory.read') || active.actions?.includes('departments.read'))) {
    return active
  }
  return apiOrgManagementView.value
    || apiViews.value.find(
      view => view.template_key !== 'personal' && (view.actions?.includes('directory.read') || view.actions?.includes('departments.read')),
    )
    || (apiMe.value?.contexts || [])
      .filter(ctx => ctx.capabilities.includes('directory.read') || ctx.capabilities.includes('departments.read'))
      .map(ctx => ({
        assignment_id: ctx.assignment_id,
        role_id: ctx.role_id,
        display_name: ctx.display_name,
        template_key: '',
        scope_kind: ctx.scope_kind,
        scope_id: ctx.scope_id,
        scope_label: ctx.scope_label,
        include_descendants: ctx.include_descendants,
        actions: ctx.capabilities,
      }))[0]
    || null
})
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
    apiDomainList.value = []
    apiMe.value = null
    apiRole.value = ''
    apiPersonName.value = ''
    apiUnreadCount.value = 0
    pendingApprovalId.value = ''
    pendingVersionId.value = ''
    transferTargetId.value = ''
    publishDirty.value = false
    for (const key of Object.keys(apiCursors)) apiCursors[key] = null
    detailCache.clear()
    hub.catalog = undefined
    closeModal()
    profile.value = 0
    showRatings.value = false
    page.value = '驾驶舱'
    space.value = '我的发布'
    ranking.value = '贡献者榜'
    resetFilters()
    scope.value = '全部领域'
  }
}

export async function loadApi(requestGeneration = authGeneration): Promise<boolean> {
  if (!apiMode) return true
  if (requestGeneration !== authGeneration) return false
  const firstLoad = !apiAuthenticated.value
  apiReady.value = false
  apiError.value = ''
  for (const key of Object.keys(apiModuleErrors)) delete apiModuleErrors[key]
  try {
    // Identity is the only blocking dependency; all business modules load
    // independently so a notification/approval outage never ejects the user.
    const person = await getMe()
    if (requestGeneration !== authGeneration) return false
    apiMe.value = person
    apiPersonName.value = person.display_name
    hub.uid = syncPerson(person)
    restoreMarketFilterPrefs()

    const safe = async <T,>(name: string, task: () => Promise<T>, fallback: T): Promise<T> => {
      try {
        const value = await task()
        if (requestGeneration !== authGeneration) return fallback
        delete apiModuleErrors[name]
        return value
      } catch (error) {
        if (requestGeneration === authGeneration) {
          apiModuleErrors[name] = error instanceof Error ? error.message : '加载失败'
        }
        return fallback
      }
    }

    let views = { items: [] as import('./api/types').ApiView[] }
    try {
      views = await getViews()
    } catch (error) {
      apiModuleErrors.views = error instanceof Error ? error.message : '工作权限加载失败'
    }
    if (requestGeneration !== authGeneration) return false
    apiViews.value = views.items || []

    const plan = readPlan()
    const savedKey = plan?.viewId || apiViewKey.value
    const savedView = apiViews.value.find(item => apiViewId(item) === savedKey)
    const preferredView =
      savedView
      || apiViews.value.find(item => item.template_key === 'personal')
      || apiViews.value[0]
    if (preferredView) setApiView(preferredView)
    apiRole.value = preferredView?.display_name || '员工'

    const allowedPages = new Set(['驾驶舱', '工具集市', '我的空间'])
    if (apiViews.value.some(view => view.actions?.includes('rankings.read')) || (person.contexts || []).some(ctx => ctx.capabilities.includes('rankings.read'))) {
      allowedPages.add('排行榜')
    }
    if ((person.contexts || []).some(ctx => ctx.capabilities.includes('release.review'))) {
      allowedPages.add('审核中心')
    }
    if ((person.contexts || []).some(ctx => ctx.capabilities.includes('directory.read') || ctx.capabilities.includes('departments.read'))) {
      allowedPages.add('系统管理')
    }
    if (firstLoad) {
      if (plan?.page && allowedPages.has(plan.page)) {
        page.value = plan.page as typeof page.value
        if (plan.space === '我的发布' || plan.space === '草稿箱' || plan.space === '我的收藏' || plan.space === '我的评价') {
          space.value = plan.space
        }
        if (plan.ranking === '贡献者榜' || plan.ranking === '工具榜') {
          ranking.value = plan.ranking
        }
      } else if (!location.hash.startsWith('#tool/')) {
        page.value = '驾驶舱'
      }
    }
    if (!allowedPages.has(page.value)) {
      page.value = '驾驶舱'
      closeModal()
    }

    const [result, myToolsCreator, myToolsMaintainer, favorites, myReviews, notifications, draftPage, domainPage] = await Promise.all([
      safe('tools', () => listTools({ limit: 100 }), { items: [], next_cursor: null }),
      safe('myToolsCreator', () => getMyTools('creator'), { items: [], next_cursor: null }),
      safe('myToolsMaintainer', () => getMyTools('maintainer'), { items: [], next_cursor: null }),
      safe('favorites', () => getFavorites(), { items: [], next_cursor: null }),
      safe('myReviews', () => getMyReviews(), { items: [], next_cursor: null }),
      safe('notifications', () => getNotifications(), { items: [], next_cursor: null, unread_count: 0 }),
      safe('drafts', () => getDrafts(), { items: [], next_cursor: null }),
      safe('domains', () => listDomains(), { items: [], next_cursor: null }),
    ])
    if (requestGeneration !== authGeneration) return false
    apiDomainList.value = domainPage.items || []
    hub.catalog = (domainPage.items || []).map(domain => ({
      id: domain.display_name,
      title: domain.display_name,
      icon: 0,
    }))
    apiDraftItems.value = draftPage.items || []
    apiCursors.mine = myToolsCreator.next_cursor || null
    apiCursors.maintained = myToolsMaintainer.next_cursor || null
    apiCursors.favorites = favorites.next_cursor || null
    apiCursors.reviews = myReviews.next_cursor || null
    apiCursors.drafts = draftPage.next_cursor || null
    apiCursors.notices = notifications.next_cursor || null
    const byId = new Map<string, Entry>()
    for (const card of result.items) byId.set(card.id, toEntry(card, hub.uid))
    const myMerged = new Map<string, typeof myToolsCreator.items[number]>()
    for (const card of [...myToolsCreator.items, ...myToolsMaintainer.items]) {
      const existing = myMerged.get(card.id)
      if (!existing) {
        myMerged.set(card.id, card)
      } else {
        const relations = Array.from(new Set([...(existing.relations || []), ...(card.relations || [])]))
        myMerged.set(card.id, {
          ...card,
          relations,
          submissions: card.submissions?.length ? card.submissions : existing.submissions,
          returned_reason: card.returned_reason ?? existing.returned_reason,
          pending_version: card.pending_version ?? existing.pending_version,
        })
      }
    }
    for (const card of myMerged.values()) {
      const hasSubmissions = Boolean(card.submissions?.length || card.pending_version || card.returned_reason)
      if (card.status === 'DRAFT' && !hasSubmissions) continue
      const existing = byId.get(card.id)
      const entry = toEntry(card, hub.uid)
      if (existing?.api?.actions?.includes('tools.read')) {
        entry.api = { ...entry.api, actions: existing.api.actions }
      }
      byId.set(card.id, entry)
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
          submissions: existing.api.submissions,
          relations: existing.api.relations,
        }
      }
      byId.set(card.id, entry)
    }
    const reviewOnly = new Map<string, Entry>()
    for (const review of myReviews.items) {
      const existing = byId.get(review.tool.id)
      if (existing) {
        existing.reviews = [{ uid: hub.uid, score: review.score, text: review.text, time: Date.parse(review.updated_at || '') || Date.now() }]
        if (existing.api) {
          existing.api.myReviewEtag = review.etag
          existing.api.myReviewState = 'ACTIVE'
        }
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
    if (!apiModuleErrors.notifications) {
      hub.notices = notifications.items.map(notice => toNotice(notice, hub.uid))
      apiUnreadCount.value = notifications.unread_count ?? hub.notices.filter(n => !n.read).length
    }
    apiAuthenticated.value = true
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
    if (entry.api) entry.api.reviewsCursor = reviews.next_cursor || null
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
  if (apiMode) return apiActiveView.value?.display_name || apiRole.value || '员工'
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
export const mine = computed(() => hub.entries.filter(e =>
  e.author === hub.uid || e.api?.relations?.includes('creator'),
))
export const maintained = computed(() => hub.entries.filter(e =>
  e.api?.relations?.includes('maintainer'),
))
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
export const space = ref<'我的发布' | '我维护' | '交接' | '草稿箱' | '我的收藏' | '我的评价'>('我的发布')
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
    reason: item.returned_reason || undefined,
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
export const tag = ref('')
export const category = ref<'全部' | Kind>('全部')
export const order = ref<Sort>('综合排序')
export const limitedOnly = ref(false)
export const onlyHighScore = ref(false)
export const menu = ref('')
export const modal = ref<'detail' | 'publish' | 'rules' | 'person' | 'switch' | 'review' | 'transfer' | 'statistics' | 'audit' | 'applications' | ''>('')
export const transferTargetId = ref('')
export const publishDirty = ref(false)
export const selected = ref<Entry>()
export function openTransfer(id: string) {
  if (!id) return
  transferTargetId.value = id
  menu.value = ''
  modal.value = 'transfer'
  if (apiMode || isDemo) replaceHash(`#transfer/${encodeURIComponent(id)}`)
}
export const profile = ref(0)
export const ranking = ref<'贡献者榜' | '工具榜'>('贡献者榜')
export const rankingsEntity = ref<'tool' | 'person' | 'department'>('tool')
export const rankingsMetric = ref('contribution')
export const rankingsDomainId = ref('')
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
  tag.value = ''; limitedOnly.value = false; onlyHighScore.value = false; area.value=''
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
  if (apiMode || isDemo) {
    const routeHash = to === '我的空间'
      ? `#workspace/${encodeURIComponent(space.value)}`
      : to === '排行榜'
        ? `#rankings/${encodeURIComponent(rankingsEntity.value)}`
        : ''
    replaceHash(routeHash)
  }
  savePrefs()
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
export async function refreshEntry(entry: Entry): Promise<void> {
  if (!apiMode) return
  try {
    const detail = await getTool(entry.id)
    applyDetail(entry, detail, hub.uid)
    const reviews = await getReviews(entry.id)
    if (reviews.next_cursor) {
      // Keep first page summary; more can be loaded by the detail view.
    }
    applyReviews(entry, reviews.items, reviews, hub.uid)
  } catch {
    /* Callers already completed the primary action; retry sync separately. */
  }
}

export async function openHash(): Promise<void> {
  const hash = location.hash
  if (!hash || hash === '#') { closeModal(); return }
  if (hash.startsWith('#workspace/')) {
    if (apiMode && !apiAuthenticated.value) return
    let tab = ''
    try { tab = decodeURIComponent(hash.slice('#workspace/'.length)) } catch { tab = '' }
    const allowed = ['我的发布', '我维护', '交接', '草稿箱', '我的收藏', '我的评价']
    if (!allowed.includes(tab)) { toast('该页面目标不可用，已返回个人页'); page.value = '驾驶舱'; return }
    space.value = tab as typeof space.value
    page.value = '我的空间'
    return
  }
  if (hash.startsWith('#approval/')) {
    if (apiMode && !apiAuthenticated.value) return
    const id = decodeURIComponent(hash.slice('#approval/'.length))
    if (!id) { toast('审批目标不可用'); return }
    if (apiMode && !apiHasReview.value) { toast('当前账号没有可用的审核任职，此目标不可用'); return }
    pendingApprovalId.value = id
    page.value = '审核中心'
    return
  }
  if (hash.startsWith('#transfer/')) {
    if (apiMode && !apiAuthenticated.value) return
    const id = decodeURIComponent(hash.slice('#transfer/'.length))
    if (!id) { toast('交接目标不可用'); return }
    transferTargetId.value = id
    modal.value = 'transfer'
    return
  }
  if (hash.startsWith('#rankings/')) {
    if (apiMode && !apiAuthenticated.value) return
    const entity = decodeURIComponent(hash.slice('#rankings/'.length))
    if (!['tool', 'person', 'department'].includes(entity)) { toast('榜单目标不可用'); return }
    if (apiMode && !apiCanRankings.value) { toast('当前账号没有排行榜查看资格，此目标不可用'); return }
    rankingsEntity.value = entity as typeof rankingsEntity.value
    page.value = '排行榜'
    return
  }
  if (!hash.startsWith('#tool/')) { closeModal(); return }
  if (apiMode && !apiAuthenticated.value) return
  const toolId = hash.slice('#tool/'.length)
  if (!toolId || toolId.includes('/') || toolId.includes('?') || toolId.includes('#')) {
    closeModal(); toast('此工具不可用或不在你的访问范围内'); return
  }
  const known = library.value.find(e => e.id === toolId)
  if (known) {
    openDetail(known)
    return
  }
  if (!apiMode) {
    closeModal(); toast('此工具不可用或不在你的访问范围内'); return
  }
  const generation = authGeneration
  try {
    const detail = await getTool(toolId)
    if (generation !== authGeneration) return
    const entry = toEntry(detail as unknown as import('./api/types').ApiToolCard, hub.uid)
    applyDetail(entry, detail, hub.uid)
    const existing = hub.entries.find(e => e.id === entry.id)
    const target = existing || entry
    if (!existing) hub.entries = [entry, ...hub.entries]
    openDetail(target)
    try {
      const reviews = await getReviews(target.id)
      if (generation !== authGeneration) return
      applyReviews(target, reviews.items, reviews, hub.uid)
      if (target.api) target.api.reviewsCursor = reviews.next_cursor || null
    } catch {
      /* Detail remains readable; review list fails locally. */
    }
  } catch {
    if (generation !== authGeneration) return
    closeModal(); toast('此工具不可用或不在你的访问范围内')
  }
}
export function replaceHash(hash: string) {
  if (location.hash !== hash) history.replaceState(null, '', location.href.split('#')[0] + hash)
}
export function closeModal() {
  modal.value = ''; selected.value = undefined; activeDraft.value=undefined; publishDirty.value=false; transferTargetId.value=''
  if (/^#(tool|transfer|approval|workspace|rankings)\//.test(location.hash)) replaceHash('')
}
export async function refreshDrafts() {
  if (!apiMode) return
  try {
    const page = await getDrafts()
    apiDraftItems.value = page.items || []
    apiCursors.drafts = page.next_cursor || null
  } catch { /* Keep the last readable list. */ }
}

function mergeEntryInHub(entry: Entry) {
  const existing = hub.entries.find(item => item.id === entry.id)
  if (!existing) {
    hub.entries = [...hub.entries, entry]
    return entry
  }
  if (existing.api?.relations && entry.api) {
    entry.api.relations = Array.from(new Set([...(existing.api.relations || []), ...(entry.api.relations || [])]))
  }
  Object.assign(existing, entry)
  return existing
}

export async function loadMoreSpace(kind: 'mine' | 'maintained' | 'favorites' | 'reviews' | 'drafts') {
  if (!apiMode) return
  const cursor = apiCursors[kind]
  if (!cursor) return
  try {
    if (kind === 'mine' || kind === 'maintained') {
      const page = await getMyTools(kind === 'mine' ? 'creator' : 'maintainer', cursor)
      apiCursors[kind] = page.next_cursor || null
      for (const card of page.items || []) {
        const hasSubmissions = Boolean(card.submissions?.length || card.pending_version || card.returned_reason)
        if (card.status === 'DRAFT' && !hasSubmissions) continue
        mergeEntryInHub(toEntry(card, hub.uid))
      }
      return
    }
    if (kind === 'favorites') {
      const page = await getFavorites(cursor)
      apiCursors.favorites = page.next_cursor || null
      for (const card of page.items || []) {
        const entry = toEntry(card, hub.uid)
        entry.savers = Array.from(new Set([...entry.savers, hub.uid]))
        mergeEntryInHub(entry)
      }
      return
    }
    if (kind === 'drafts') {
      const page = await getDrafts(cursor)
      apiCursors.drafts = page.next_cursor || null
      const known = new Set(apiDraftItems.value.map(item => item.version_id))
      apiDraftItems.value = [
        ...apiDraftItems.value,
        ...(page.items || []).filter(item => !known.has(item.version_id)),
      ]
      return
    }
    if (kind === 'reviews') {
      const page = await getMyReviews(cursor)
      apiCursors.reviews = page.next_cursor || null
      for (const review of page.items || []) {
        let entry = hub.entries.find(item => item.id === review.tool.id)
        if (!entry) {
          entry = toEntryFromBrief(review.tool, hub.uid, review)
          hub.entries = [...hub.entries, entry]
        } else {
          const mappedReview = { uid: hub.uid, score: review.score, text: review.text, time: Date.parse(review.updated_at || '') || Date.now() }
          if (!entry.reviews.some(item => item.uid === hub.uid)) entry.reviews = [mappedReview, ...entry.reviews]
          if (entry.api) {
            entry.api.myReviewEtag = review.etag
            entry.api.myReviewState = 'ACTIVE'
          }
        }
      }
    }
  } catch (error) {
    toast(error instanceof Error ? error.message : '加载更多失败，请重试')
  }
}

export async function retryNotifications() {
  if (!apiMode) return
  try {
    const page = await getNotifications()
    hub.notices = (page.items || []).map(notice => toNotice(notice, hub.uid))
    apiCursors.notices = page.next_cursor || null
    apiUnreadCount.value = page.unread_count ?? hub.notices.filter(n => !n.read).length
    delete apiModuleErrors.notifications
  } catch (error) {
    apiModuleErrors.notifications = error instanceof Error ? error.message : '消息加载失败'
  }
}

export async function loadMoreNotices() {
  if (!apiMode || !apiCursors.notices) return
  try {
    const page = await getNotifications(apiCursors.notices)
    apiCursors.notices = page.next_cursor || null
    const known = new Set(hub.notices.map(notice => notice.id))
    const more = (page.items || []).map(notice => toNotice(notice, hub.uid)).filter(notice => !known.has(notice.id))
    hub.notices = [...hub.notices, ...more]
    if (typeof page.unread_count === 'number') apiUnreadCount.value = page.unread_count
  } catch (error) {
    toast(error instanceof Error ? error.message : '消息加载失败，请重试')
  }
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
      selected.value = hub.entries.find(e => e.id === meta.toolId) || mine.value.find(e => e.id === meta.toolId)
      const ownDeptName = apiMe.value?.department?.name || me.value.domain
      const ownDeptId = apiMe.value?.department?.id
      activeDraft.value = draftFromVersion(version, hub.uid, domainPage.items || [], ownDeptName, ownDeptId)
      modal.value = 'publish'
      publishDirty.value = false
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
    e.api.myReviewEtag = result.my_review_etag || saved?.etag
    e.api.myReviewState = result.my_review_state || 'ACTIVE'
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
    e.api.myReviewEtag = result.my_review_etag || etag
    e.api.myReviewState = result.my_review_state || 'RETRACTED'
  }
}
export async function startNewVersion(e: Entry) {
  if (!apiMode) return
  const existing = apiDraftItems.value.find(item => item.tool_id === e.id && (item.state === 'DRAFT' || item.state === 'RETURNED'))
  if (existing) {
    const draft = drafts.value.find(d => d.api?.versionId === existing.version_id)
    if (draft) {
      await resumeDraft(draft)
      return
    }
  }
  const current = e.version || '1.0.0'
  const parts = current.split('.').map(Number)
  const suggestion = parts.length === 3 && parts.every(Number.isInteger)
    ? `${parts[0]}.${parts[1]}.${parts[2] + 1}`
    : '1.0.0'
  const next = window.prompt('请输入新版本号（须高于当前版本，格式 主.次.修订）', suggestion)?.trim()
  if (!next) return
  try {
    const created = await createVersion(e.id, { semver: next, change_note: '' })
    await refreshDrafts()
    const draft = drafts.value.find(d => d.api?.versionId === created.version_id)
    if (draft) {
      await resumeDraft(draft)
    } else {
      toast('新版本草稿已创建，请在草稿箱继续编辑')
    }
  } catch (error) {
    toast(error instanceof Error ? error.message : '无法创建新版本')
  }
}

export function notify(e: Entry, text: string) {
  if (apiMode) return
  hub.notices.unshift({entry:e.id, text, read:false, uid:e.author})
}
async function markNoticeRead(notice: { id?: string; read: boolean }) {
  if (notice.read) return
  notice.read = true
  const previousUnread = apiUnreadCount.value
  if (apiMode) apiUnreadCount.value = Math.max(0, apiUnreadCount.value - 1)
  if (apiMode && notice.id) {
    try {
      await readNotification(notice.id)
    } catch (error) {
      notice.read = false
      apiUnreadCount.value = previousUnread
      toast(error instanceof Error ? `已读同步失败：${error.message}` : '已读同步失败，可重试')
    }
  }
}

export async function openNotice(notice: {
  id?: string
  entry: string
  read: boolean
  targetType?: string
  targetId?: string
}) {
  const targetType = notice.targetType || (notice.entry ? 'tool' : '')
  const targetId = notice.targetId || notice.entry
  void markNoticeRead(notice)
  if (targetType === 'approval' && targetId) {
    pendingApprovalId.value = targetId
    if (apiMode) navigate('审核中心')
    return
  }
  if (targetType === 'version' && targetId) {
    pendingVersionId.value = targetId
    if (apiMode) {
      await refreshDrafts()
      const draft = drafts.value.find(item => item.api?.versionId === targetId)
      if (draft) {
        await resumeDraft(draft)
        return
      }
      const ownerTool = hub.entries.find(entry =>
        entry.api?.submissions?.some(item => item.id === targetId),
      )
      if (ownerTool) {
        try {
          sessionStorage.setItem(`easyhub:focusVersion:${ownerTool.id}`, targetId)
        } catch { /* The detail view can still open without a saved focus hint. */ }
        openDetail(ownerTool)
        return
      }
      try {
        const version = await getVersion(targetId)
        try {
          sessionStorage.setItem(`easyhub:focusVersion:${version.tool_id}`, targetId)
        } catch { /* The detail view can still open without a saved focus hint. */ }
        const tool = hub.entries.find(entry => entry.id === version.tool_id)
        if (tool) {
          openDetail(tool)
        } else {
          replaceHash(`#tool/${encodeURIComponent(version.tool_id)}`)
          await openHash()
        }
      } catch {
        navigate('驾驶舱')
        toast('该版本已不可处理或已更新')
      }
      return
    }
  }
  if (targetType === 'transfer' && targetId) {
    openTransfer(targetId)
    return
  }
  if (targetType === 'tool' && targetId) {
    const entry = hub.entries.find(e => e.id === targetId)
    if (entry) {
      openDetail(entry)
    } else if (apiMode) {
      location.hash = `#tool/${encodeURIComponent(targetId)}`
      await openHash()
    } else {
      toast('关联工具已不可见')
    }
    return
  }
  if (apiMode) navigate('我的空间')
  else toast('消息目标不可用')
}
export async function markAllNotices() {
  if (!apiMode) {
    notices.value.forEach(notice => { notice.read = true })
    return
  }
  const previous = notices.value.map(notice => notice.read)
  const previousCount = apiUnreadCount.value
  notices.value.forEach(notice => { notice.read = true })
  apiUnreadCount.value = 0
  try {
    await readAllNotifications()
  } catch (error) {
    notices.value.forEach((notice, index) => { notice.read = previous[index] ?? notice.read })
    apiUnreadCount.value = previousCount
    toast(error instanceof Error ? `已读同步失败：${error.message}` : '已读同步失败，可重试')
  }
}
