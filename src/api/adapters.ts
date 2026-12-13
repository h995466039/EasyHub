import { team } from '../data'
import {
  audiences,
  type Area,
  type Audience,
  type Domain,
  type Entry,
  type Kind,
  type Manifest,
  type Review,
} from '../model'
import type { ApiMe, ApiMyReview, ApiNotice, ApiReview, ApiToolCard, ApiToolDetail } from './types'

const personIndex: Record<string, number> = {
  p_lin: 0,
  p_chen: 1,
  p_su: 2,
  p_zhou: 3,
  p_xu: 4,
  p_zhang: 5,
  p_shen: 6,
  p_xia: 7,
  p_wang: 8,
  p_liang: 9,
}

export function teamIndex(personId?: string | null): number {
  if (personId && personId in personIndex) return personIndex[personId]
  return 0
}

const domainAliases: Record<string, Domain> = {
  技术研发: '技术研发',
  研发部: '技术研发',
  研发工具组: '研发工具组',
  工具组: '研发工具组',
  产品设计: '产品设计',
  设计创意: '产品设计',
  数据分析: '数据分析',
  数据处理: '数据分析',
  业务运营: '业务运营',
  运营部: '业务运营',
  财务部: '业务运营',
}

export function domainFromApi(name?: string | null): Domain {
  return (name && domainAliases[name]) || '技术研发'
}

export function areaForDomain(domain: Domain): Area {
  if (domain === '产品设计') return '设计创意'
  if (domain === '数据分析') return '数据处理'
  if (domain === '业务运营') return '运营管理'
  if (domain === '研发工具组') return '研发效能'
  return '办公协作'
}

function kindFromApi(kind: string): Kind {
  if (kind === 'SKILL' || kind === 'MCP') return kind
  if (kind === 'SCRIPT') return '脚本'
  return '小工具'
}

function statusFromApi(status?: string): Entry['status'] {
  if (status === 'LISTED') return '已上架'
  if (status === 'RETURNED') return '已退回'
  if (status === 'ARCHIVED') return '已归档'
  if (status === 'DRAFT' || status === 'PENDING' || status === 'SUBMITTED' || status === 'APPROVED') return '待审核'
  if (status === 'SUSPENDED') return '已上架'
  return '待审核'
}

function audienceFromApi(mode?: string): Audience {
  return (mode && mode in audiences ? mode : 'ORG') as Audience
}

export function syncPerson(person: ApiMe): number {
  const index = teamIndex(person.id)
  const member = team[index]
  if (member && person.display_name) member.name = person.display_name
  if (member && person.department?.name) member.domain = domainFromApi(person.department.name)
  return index
}

export function reviewFromApi(review: ApiReview): Review {
  return {
    uid: teamIndex(review.author?.id),
    score: review.score,
    text: review.text,
    time: Date.parse(review.updated_at || '') || Date.now(),
  }
}

export function toEntry(card: ApiToolCard, uid: number): Entry {
  const domain = domainFromApi(card.domain?.display_name || card.owner_department?.name)
  const audience = audienceFromApi(card.audience_mode)
  const sourceType = card.current_version?.source_type
  return {
    id: card.id,
    name: card.name,
    kind: kindFromApi(card.kind),
    desc: card.summary || '',
    icon: card.icon_key || 'modules',
    tags: card.tags || [],
    author: teamIndex(card.creator?.id),
    domain,
    limited: audience !== 'ORG',
    time: Date.parse(card.updated_at || '') || Date.now(),
    status: statusFromApi(card.status || 'LISTED'),
    version: card.current_version?.semver || '1.0.0',
    instructions: '',
    source: sourceType === 'URL' ? { kind: 'url', url: '' } : { kind: 'file', name: '', data: '' },
    audience,
    targets: [],
    area: areaForDomain(domain),
    base: {
      rating: card.stats?.rating_avg || 0,
      votes: card.stats?.review_count || 0,
      uses: (card.stats?.downloads || 0) + (card.stats?.link_opens || 0),
      saves: card.stats?.favorites || 0,
      adopters: card.stats?.downloaders || 0,
      positiveReviews: Math.round((card.stats?.rating_avg || 0) * (card.stats?.review_count || 0)),
    },
    reviews: [],
    users: [],
    savers: card.my_favorite ? [uid] : [],
    api: {
      versionId: card.current_version?.id,
      actions: card.actions || [],
      reviewCount: card.stats?.review_count || 0,
      sourceUrl: undefined,
    },
  }
}

function manifestFromApi(detail: ApiToolDetail): Manifest {
  const source = detail.manifest || {}
  const fields = detail.manifest_fields || Object.keys(source)
  return {
    environment: source.environment || '任意支持环境',
    access: source.access || source.data_access || '只读',
    fields: fields.map((key) => source[key] || '—'),
  }
}

export function applyDetail(entry: Entry, detail: ApiToolDetail): Entry {
  entry.instructions = detail.instructions || ''
  entry.manifest = manifestFromApi(detail)
  entry.version = detail.current_version?.semver || entry.version
  entry.audience = audienceFromApi(detail.audience_mode || detail.audience?.mode)
  entry.base = {
    ...entry.base,
    rating: detail.stats?.rating_avg || 0,
    votes: detail.stats?.review_count || 0,
    uses: (detail.stats?.downloads || 0) + (detail.stats?.link_opens || 0),
    saves: detail.stats?.favorites || 0,
    adopters: detail.stats?.downloaders || 0,
  }
  const sourceType = detail.source_type || detail.current_version?.source_type
  if (sourceType === 'URL') {
    entry.source = { kind: 'url', url: detail.source_url || '' }
  } else if (sourceType === 'FILE') {
    entry.source = { kind: 'file', name: `${entry.name}-${entry.version}`, data: '' }
  }
  entry.api = {
    ...(entry.api || {}),
    versionId: detail.current_version?.id || entry.api?.versionId,
    revision: detail.revision,
    etag: detail.etag,
    sourceUrl: detail.source_url || undefined,
    actions: detail.actions || entry.api?.actions || [],
    reviewCount: detail.stats?.review_count || entry.api?.reviewCount,
    myReviewEtag: detail.my_review?.etag || entry.api?.myReviewEtag,
  }
  if (detail.my_review) {
    entry.reviews = [
      reviewFromApi(detail.my_review),
      ...entry.reviews.filter((review) => review.uid !== teamIndex(detail.my_review?.author?.id)),
    ]
  }
  return entry
}

export function applyReviews(entry: Entry, reviews: ApiReview[]): Entry {
  entry.reviews = reviews.map(reviewFromApi)
  return entry
}

export function toEntryFromBrief(
  brief: ApiMyReview['tool'],
  uid: number,
  review: ApiMyReview,
): Entry {
  const domain: Domain = '技术研发'
  const entry: Entry = {
    id: brief.id,
    name: brief.name,
    kind: kindFromApi(brief.kind),
    desc: brief.summary || '',
    icon: brief.icon_key || 'modules',
    tags: [],
    author: 0,
    domain,
    limited: false,
    time: Date.parse(review.updated_at || '') || Date.now(),
    status: '已上架',
    version: '1.0.0',
    instructions: '',
    source: { kind: 'demo' },
    audience: 'ORG',
    targets: [],
    area: areaForDomain(domain),
    base: { rating: 0, votes: 0, uses: 0, saves: 0 },
    reviews: [{ uid, score: review.score, text: review.text, time: Date.parse(review.updated_at || '') || Date.now() }],
    users: [],
    savers: [],
    api: { reviewCount: 1, myReviewEtag: review.etag },
  }
  return entry
}

export function toNotice(notice: ApiNotice, uid: number) {
  return {
    id: notice.id,
    uid,
    text: notice.text,
    read: Boolean(notice.read_at),
    entry: notice.target?.id || '',
    createdAt: notice.created_at,
  }
}
