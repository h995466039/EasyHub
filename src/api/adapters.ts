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
  const value = name?.trim()
  return (value && (domainAliases[value] || value)) || '路由器维护部'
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
  if (status === 'SUSPENDED') return '已暂停'
  if (status === 'DRAFT' || status === 'PENDING' || status === 'SUBMITTED' || status === 'APPROVED') return '待审核'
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

export function reviewFromApi(review: ApiReview, fallbackUid?: number): Review {
  return {
    uid: review.author?.id
      ? teamIndex(review.author.id, review.author.display_name)
      : fallbackUid ?? teamIndex(undefined, undefined),
    score: review.score,
    text: review.text,
    time: Date.parse(review.updated_at || '') || Date.now(),
  }
}

export function toEntry(card: ApiToolCard, uid: number): Entry {
  const ownerName = card.owner_department?.name
  const domain = domainFromApi(ownerName || card.domain?.display_name)
  const area: Area = card.domain?.display_name || areaForDomain(domain)
  const audience = audienceFromApi(card.audience_mode)
  const sourceType = card.current_version?.source_type
  const author = teamIndex(card.creator?.id, card.creator?.display_name)
  const status = statusFromApi(card.status || 'LISTED')
  return {
    id: card.id,
    name: card.name,
    kind: kindFromApi(card.kind),
    desc: card.summary || '',
    icon: card.icon_key || 'modules',
    tags: card.tags || [],
    author,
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
    area,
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
      pendingVersion: Boolean(card.pending_version),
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

export function applyDetail(entry: Entry, detail: ApiToolDetail, myUid?: number): Entry {
  entry.name = detail.name || entry.name
  entry.desc = detail.summary ?? entry.desc
  entry.icon = detail.icon_key || entry.icon
  entry.tags = detail.tags?.length ? detail.tags : entry.tags
  if (detail.status) entry.status = statusFromApi(detail.status)
  if (detail.creator?.id) entry.author = teamIndex(detail.creator.id, detail.creator.display_name)
  const ownerName = detail.owner_department?.name
  const domainName = ownerName || detail.domain?.display_name
  if (domainName) {
    entry.domain = domainFromApi(domainName)
  }
  entry.area = detail.domain?.display_name || areaForDomain(entry.domain)
  entry.instructions = detail.instructions || ''
  entry.manifest = manifestFromApi(detail)
  entry.version = detail.current_version?.semver || entry.version
  entry.audience = audienceFromApi(detail.audience_mode || detail.audience?.mode)
  entry.targets = (detail.audience?.departments || [])
    .map(department => department.name)
    .filter((name): name is string => Boolean(name))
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
    entry.source = { kind: 'file', name: '已上传附件', data: '' }
  }
  const hasMyReview = Object.prototype.hasOwnProperty.call(detail, 'my_review')
  const myReview = detail.my_review ? reviewFromApi(detail.my_review, myUid) : null
  const myReviewEtag = hasMyReview ? detail.my_review?.etag : entry.api?.myReviewEtag
  entry.api = {
    ...(entry.api || {}),
    versionId: detail.current_version?.id || entry.api?.versionId,
    revision: detail.revision,
    etag: detail.etag,
    sourceUrl: detail.source_url || undefined,
    actions: detail.actions || entry.api?.actions || [],
    reviewCount: detail.stats?.review_count ?? entry.api?.reviewCount,
    myReviewEtag,
  }
  if (myReview) {
    entry.reviews = [
      myReview,
      ...entry.reviews.filter((review) => review.uid !== myReview.uid),
    ]
  } else if (hasMyReview && myUid !== undefined) {
    entry.reviews = entry.reviews.filter((review) => review.uid !== myUid)
  }
  return entry
}

export function applyReviews(
  entry: Entry,
  reviews: ApiReview[],
  summary?: { total?: number; rating_avg?: number | null; my_review?: ApiReview | null },
  myUid?: number,
): Entry {
  const mapped = reviews.map((review) => reviewFromApi(review))
  if (summary?.total !== undefined) entry.base.votes = summary.total
  if (summary && summary.rating_avg !== undefined) entry.base.rating = summary.rating_avg ?? 0
  if (summary && Object.prototype.hasOwnProperty.call(summary, 'my_review')) {
    if (summary.my_review) {
      const mine = reviewFromApi(summary.my_review, myUid)
      const existing = mapped.findIndex((review) => review.uid === mine.uid)
      if (existing >= 0) mapped[existing] = mine
      else mapped.unshift(mine)
    } else if (myUid !== undefined) {
      for (let index = mapped.length - 1; index >= 0; index -= 1) {
        if (mapped[index].uid === myUid) mapped.splice(index, 1)
      }
    }
    entry.api = { ...(entry.api || {}), myReviewEtag: summary.my_review?.etag }
  }
  entry.reviews = mapped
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
    base: { rating: review.score, votes: 1, uses: 0, saves: 0 },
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
