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
const dynamicPersonIndex = new Map<string, number>()

export function teamIndex(personId?: string | null, displayName?: string | null): number {
  if (!personId) return 0
  if (personId in personIndex) {
    const index = personIndex[personId]
    if (displayName && team[index]) team[index].name = displayName
    return index
  }
  let index = dynamicPersonIndex.get(personId)
  if (index === undefined) {
    index = team.length
    dynamicPersonIndex.set(personId, index)
    const face = team[0]?.face || ''
    team.push({
      name: displayName || personId,
      domain: team[0]?.domain || '路由器维护部',
      face,
    })
  } else if (displayName) {
    team[index].name = displayName
  }
  return index
}

const domainAliases: Record<string, Domain> = {
  路由器维护部: '路由器维护部',
  数据通信维护部: '数据通信维护部',
  维护系统部: '维护系统部',
  DCN园区维护部: 'DCN园区维护部',
}

export function domainFromApi(name?: string | null): Domain {
  return (name && domainAliases[name]) || '路由器维护部'
}

export function areaForDomain(domain: Domain): Area {
  if (domain === 'DCN园区维护部') return '园区网络'
  if (domain === '维护系统部') return '数据处理'
  return '网络运维'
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
  const index = teamIndex(person.id, person.display_name)
  const member = team[index]
  if (member && person.display_name) member.name = person.display_name
  if (member && person.department?.name) member.domain = domainFromApi(person.department.name)
  return index
}

export function reviewFromApi(review: ApiReview): Review {
  return {
    uid: teamIndex(review.author?.id, review.author?.display_name),
    score: review.score,
    text: review.text,
    time: Date.parse(review.updated_at || '') || Date.now(),
  }
}

export function toEntry(card: ApiToolCard, uid: number): Entry {
  const domain = domainFromApi(card.owner_department?.name || card.domain?.display_name)
  const audience = audienceFromApi(card.audience_mode)
  const sourceType = card.current_version?.source_type
  const status = card.returned_reason
    ? '已退回'
    : card.pending_version
      ? '待审核'
      : statusFromApi(card.status || 'LISTED')
  return {
    id: card.id,
    name: card.name,
    kind: kindFromApi(card.kind),
    desc: card.summary || '',
    icon: card.icon_key || 'modules',
    tags: card.tags || [],
    author: teamIndex(card.creator?.id, card.creator?.display_name),
    domain,
    limited: audience !== 'ORG',
    time: Date.parse(card.updated_at || '') || Date.now(),
    status,
    version: card.current_version?.semver || '1.0.0',
    reason: card.returned_reason || undefined,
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
      returnedReason: card.returned_reason || undefined,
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
    const myIndex = teamIndex(detail.my_review?.author?.id, detail.my_review?.author?.display_name)
    entry.reviews = [
      reviewFromApi(detail.my_review),
      ...entry.reviews.filter((review) => review.uid !== myIndex),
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
  const domain: Domain = '路由器维护部'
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
