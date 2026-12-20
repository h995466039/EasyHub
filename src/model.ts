import { assignmentsFor } from './access.ts'
import type { Organization } from './organization.ts'

export const types = ['SKILL', 'MCP', '小工具', '脚本'] as const
export type Kind = typeof types[number]
export type Domain = string
export const domains: Domain[] = ['路由器维护部', '维护系统部', 'DCN园区维护部']
export const parents: Partial<Record<Domain, Domain>> = Object.assign(Object.create(null), {})
export const areas = ['综合办公','网络运维','园区网络','数据处理','监控调度'] as const
export type Area = string
export type AreaItem = {id:Area; title:string; icon:number}
export const audiences = {OWNER_ONLY:'本部门直接共享', OWNER_TREE:'本部门及下级', SELECTED:'指定部门', ORG:'全组织'} as const
export type Audience = keyof typeof audiences
export type Manifest = { environment:string; access:string; fields:string[] }
export const extraFields: Record<Kind, string[]> = {
  SKILL:['适配客户端','输入示例','输出示例'], MCP:['连接方式','所需授权','数据范围'],
  小工具:['支持平台','使用入口'], 脚本:['运行环境','依赖项','变更范围'],
}
export type Member = { name: string; domain: Domain; face: string }
export type Status = '已上架' | '待审核' | '已退回' | '已归档' | '已暂停'
export type Review = { uid: number; score: number; text: string; time: number }
export type SampleRun = {id:string;uid:number;provider:Domain;consumer:Domain;version:string;time:number;rows:number}
export type FileSource = { kind: 'file'; name: string; data: string } | { kind: 'url'; url: string } | { kind: 'demo' }
export type ApiEntryMeta = {
  versionId?: string
  revision?: number
  etag?: string
  sourceUrl?: string
  actions?: string[]
  reviewCount?: number
  myReviewEtag?: string
  myReviewState?: string
  reviewsCursor?: string | null
  returnedReason?: string
  pendingVersion?: boolean
  pendingApprovalState?: string
  audienceSummary?: import('./api/types').ApiAudienceSummary
  downloads?: number
  downloaders?: number
  linkOpens?: number
  submissions?: import('./api/types').ApiToolCard['submissions']
  relations?: string[]
  authorDepartment?: string
  checkSummary?: import('./api/types').ApiCheckSummary
}
export type DraftSourceSnapshot = {
  type: 'URL' | 'FILE' | ''
  url: string
  artifactId: string
}
export type DraftApiMeta = {
  toolId: string
  versionId: string
  revision: number
  etag: string
  artifactId?: string
  artifactName?: string
  initialSource?: DraftSourceSnapshot
  inheritedSource?: boolean
  sourceConfirmed?: boolean
  requiresSourceConfirmation?: boolean
  requiresChangeNote?: boolean
  returnedReason?: string
}
export type Entry = {
  id: string; name: string; kind: Kind; desc: string; icon: string; tags: string[]; author: number;
  domain: Domain; limited: boolean; time: number; status: Status; version: string; instructions: string;
  source: FileSource; reason?: string;
  sampleRuns?:SampleRun[];
  audience?: Audience; targets?: Domain[]; area?: Area; manifest?: Manifest;
  base: { rating: number; votes: number; uses: number; saves: number; adopters?:number; positiveReviews?:number };
  reviews: Review[]; users: number[]; savers: number[];
  api?: ApiEntryMeta
}
export type Notice = {
  id?: string
  uid: number
  text: string
  read: boolean
  entry: string
  targetType?: string
  targetId?: string
  state?: string
  createdAt?: string
}
export type Draft = {
  id:string; uid:number; targetId?:string; time:number; step:number; kind:Kind; name:string; version:string;
  desc:string; instructions:string; tags:string; area:Area; manifest:Manifest;
  mode:'url'|'file'; url:string; file?:Extract<FileSource,{kind:'file'}>; audience:Audience; targets:Domain[];
  changeNote?:string; sourceConfirmed?:boolean; reason?: string;
  api?: DraftApiMeta
}
export type Hub = { uid: number; entries: Entry[]; notices: Notice[]; drafts?:Draft[]; org?:Organization; catalog?:AreaItem[]; redirects?:Record<string,string> }
export const sorts = ['综合排序', '最多下载', '评分最高', '最多收藏', '最近更新'] as const
export type Sort = typeof sorts[number]

export function businessArea(e:Entry):Area {
  if (e.area) return e.area
  const examples:Record<string,Area> = { magic:'综合办公',feishu:'综合办公',pdf:'综合办公',pen:'综合办公',figma:'园区网络',image:'园区网络',excel:'数据处理',database:'数据处理',chart:'监控调度' }
  return examples[e.id] ?? '网络运维'
}
export type Distribution = Pick<Entry,'domain'|'audience'|'targets'|'limited'>
export function audienceOf(e:Distribution) { return e.audience ?? (e.limited?'OWNER_ONLY':'ORG') }
function under(node:Domain, ancestor:Domain):boolean {
  return node === ancestor || (!!parents[node] && under(parents[node]!,ancestor))
}
export function recipients(e:Distribution):Domain[] {
  switch (audienceOf(e)) {
    case 'ORG': return [...domains]
    case 'SELECTED': return domains.filter(d=>d===e.domain || e.targets?.includes(d))
    case 'OWNER_TREE': return domains.filter(d=>under(d,e.domain))
    default: return [e.domain]
  }
}
export function visibility(e:Distribution) {
  if (audienceOf(e)==='ORG') return '全组织'
  const apiEntry = 'api' in e ? (e as Entry).api : undefined
  const summary = apiEntry?.audienceSummary
  if (summary) {
    const direct = summary.direct_label || '限定共享'
    return summary.inherited_label ? `${direct}；${summary.inherited_label}` : direct
  }
  if (apiEntry && audienceOf(e)==='OWNER_TREE') return `${e.domain}及下级`
  if (apiEntry && Array.isArray(e.targets) && e.targets.length) return e.targets.join('、')
  return recipients(e).join('、')
}
export function reviewScope(e:Distribution):Domain|'全组织' {
  if (audienceOf(e)==='ORG') return '全组织'
  const targets = recipients(e)
  let node:Domain|undefined=e.domain
  while (node) {
    const candidate:Domain=node
    if (targets.every(t=>under(t,candidate))) return candidate
    node=parents[candidate]
  }
  return '全组织'
}
// 审核预览不授予跨团队日常阅读权。
export function isVisible(e: Entry, viewer: Member) {
  return e.status === '已上架' && recipients(e).includes(viewer.domain)
}
export function canReview(e: Entry, uid: number) {
  if (e.status !== '待审核' || uid === e.author) return false
  const required=reviewScope(e)
  return assignmentsFor(uid,'release.review').some(a=>a.scope==='全组织' || a.scope===required)
}
export function uses(e: Entry) { return e.api ? (e.api.downloads ?? e.base.uses) : e.base.uses + e.users.length }
export function saves(e: Entry) { return e.api ? e.base.saves : e.base.saves + e.savers.length }
export function votes(e: Entry) { return e.api ? e.base.votes : e.base.votes + e.reviews.length }
export function score(e: Entry) {
  if (e.api) {
    if (e.base.votes > 0) return e.base.rating
    return e.reviews.length ? e.reviews.reduce((v, r) => v + r.score, 0) / e.reviews.length : 0
  }
  return (e.base.rating * e.base.votes + e.reviews.reduce((v, r) => v + r.score, 0)) / (votes(e) || 1)
}
export function stars(e: Entry) { return votes(e) ? score(e).toFixed(1) : '暂无' }
export function points(e: Entry) {
  const likes = (e.base.positiveReviews ?? 0) + e.reviews.filter(r => r.uid !== e.author && r.score >= 4).length
  const adopters = new Set(e.sampleRuns?.filter(run=>run.uid!==e.author).map(run=>run.uid))
  return 20 + (e.base.adopters ?? 0) + adopters.size + saves(e) * 2 + likes * 3
}
export function sorted(entries: Entry[], sort: Sort) {
  const rate: Record<Sort, (e: Entry) => number> = {
    综合排序: points, 最多下载: e=>e.source?.kind==='url'?0:uses(e), 评分最高: score, 最多收藏: saves, 最近更新: e => e.time,
  }
  return [...entries].sort((a, b) => rate[sort](b) - rate[sort](a) || votes(b) - votes(a) || b.time - a.time)
}
export function contributors(visibleEntries: Entry[]) {
  const totals = new Map<number, number>()
  for (const e of visibleEntries) totals.set(e.author, (totals.get(e.author) || 0) + points(e))
  return Array.from(totals, ([uid, value]) => ({uid, value})).sort((a,b) => b.value - a.value)
}
export function safeUrl(input: string) {
  try {
    const url = new URL(input)
    if (url.protocol === 'https:' && !url.username && !url.password) return url.href
  } catch { /* A partial address is a normal form input. */ }
  return ''
}
export function number(n: number) { return n.toLocaleString('en-US') }
export function compact(n: number) { return n >= 1000 ? (n / 1000).toFixed(1) + 'k' : String(n) }
export function date(n: number) { return new Date(n).toLocaleDateString('zh-CN') }
export function formatMetricValue(value: unknown, metric?: string) {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'number') {
    if (metric === 'rating_avg') return value.toFixed(1)
    return Number.isInteger(value)
      ? value.toLocaleString('zh-CN')
      : value.toLocaleString('zh-CN', { maximumFractionDigits: 4 })
  }
  return String(value)
}
