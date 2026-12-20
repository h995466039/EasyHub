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
import type {
  ApiMe,
  ApiMyReview,
  ApiNotice,
  ApiReview,
  ApiToolCard,
  ApiToolDetail,
} from './types'

// API-mode people live in a dedicated region of the shared display array so
// they never collide with or borrow the built-in demo cast (name, avatar,
// department). Unknown department is shown as absent, never guessed.
const apiPeople = new Map<string, number>()
const unknownPeople = new Map<string, number>()

function initialsAvatar(name: string): string {
  const first = (name || '?').trim().slice(0, 1) || '?'
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><rect width="64" height="64" rx="32" fill="#fff1e7"/><text x="32" y="40" text-anchor="middle" font-family="sans-serif" font-size="26" fill="#c75a1f">${first}</text></svg>`
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`
}

export function teamIndex(
  personId?: string | null,
  displayName?: string | null,
  avatarUrl?: string | null,
  departmentName?: string | null,
): number {
  const key = personId || `unknown:${displayName || ''}`
  const existing = apiPeople.get(key)
  if (existing !== undefined) {
    const member = team[existing]
    if (member) {
      if (displayName) member.name = displayName
      if (departmentName !== undefined) member.domain = departmentName || ''
      if (avatarUrl !== undefined) member.face = avatarUrl || initialsAvatar(displayName || member.name)
    }
    return existing
  }
  const name = displayName || '同事'
  const index = team.length
  apiPeople.set(key, index)
  team.push({
    name,
    domain: departmentName || '',
    face: avatarUrl || initialsAvatar(name),
  })
  return index
}

export function unknownPersonIndex(label = '同事'): number {
  const existing = unknownPeople.get(label)
  if (existing !== undefined) return existing
  const index = team.length
  unknownPeople.set(label, index)
  team.push({ name: label, domain: '', face: initialsAvatar(label) })
  return index
}

export function domainFromApi(name?: string | null): Domain {
  const value = name?.trim()
  return value || '未归属'
}

export function areaFromApi(name?: string | null): Area {
  return name?.trim() || '未分类'
}

export function areaForDomain(domain: Domain): Area {
  if (domain === '数据处理') return '数据处理'
  return domain || '未分类'
}

export function kindFromApi(kind?: string | null): Kind {
  if (kind === 'SKILL' || kind === 'MCP') return kind
  if (kind === 'SCRIPT' || kind === '脚本') return '脚本'
  return '小工具'
}

export function kindToApiLabel(kind?: string | null): string {
  const labels: Record<string, string> = {
    UTILITY: '小工具',
    SCRIPT: '脚本',
    SKILL: 'SKILL',
    MCP: 'MCP',
  }
  return labels[kind || ''] || kind || '小工具'
}

export function statusFromApi(status?: string | null): Entry['status'] {
  if (status === 'LISTED') return '已上架'
  if (status === 'RETURNED') return '已退回'
  if (status === 'ARCHIVED') return '已归档'
  if (status === 'SUSPENDED') return '已暂停'
  if (status === 'DRAFT' || status === 'PENDING' || status === 'SUBMITTED' || status === 'APPROVED') return '待审核'
  return '待审核'
}

function audienceFromApi(mode?: string | null): Audience {
  return (mode && mode in audiences ? mode : 'OWNER_ONLY') as Audience
}

export function syncPerson(person: ApiMe): number {
  return teamIndex(
    person.id,
    person.display_name,
    person.avatar_url ?? undefined,
    person.department?.name || '',
  )
}

export function reviewFromApi(review: ApiReview, fallbackUid?: number): Review {
  const authorIndex = review.author?.id
    ? teamIndex(
        review.author.id,
        review.author.display_name,
        review.author.avatar_url ?? undefined,
        review.author.department?.name ?? '',
      )
    : fallbackUid ?? unknownPersonIndex()
  return {
    uid: authorIndex,
    score: review.score,
    text: review.text,
    time: Date.parse(review.updated_at || '') || Date.now(),
  }
}

function applyAudience(entry: Entry, card: ApiToolCard): void {
  if (card.audience_summary) {
    entry.api = { ...(entry.api || {}), audienceSummary: card.audience_summary }
  }
  const summary = card.audience_summary
  if (summary) {
    entry.audience = audienceFromApi(summary.mode || card.audience_mode)
    entry.domain = summary.owner_department?.name || entry.domain
    entry.targets = (summary.direct_departments || [])
      .map(dept => dept.name)
      .filter(name => name && name !== summary.owner_department?.name)
    entry.limited = (summary.mode || card.audience_mode) !== 'ORG'
  }
}

export function toEntry(card: ApiToolCard, uid: number): Entry {
  const ownerName = card.owner_department?.name
  const domain = domainFromApi(ownerName || card.domain?.display_name)
  const area: Area = areaFromApi(card.domain?.display_name)
  const audience = audienceFromApi(card.audience_mode)
  const sourceType = card.current_version?.source_type
  const author = card.creator?.id
    ? teamIndex(
        card.creator.id,
        card.creator.display_name,
        card.creator.avatar_url ?? undefined,
        card.creator.department?.name || '',
      )
    : unknownPersonIndex()
  const status = statusFromApi(card.status || 'LISTED')
  const submissions = card.submissions || []
  const pending = submissions.find(item => item.state === 'PENDING')
  const returned = submissions.find(item => item.state === 'RETURNED')
  const latestSubmission = pending || returned || submissions.find(item => item.state === 'DRAFT') || submissions[0]
  const entry: Entry = {
    id: card.id,
    name: card.name || latestSubmission?.name || '未命名工具',
    kind: kindFromApi(card.kind || latestSubmission?.kind),
    desc: card.summary || '',
    icon: card.icon_key || 'modules',
    tags: card.tags || [],
    author,
    domain,
    limited: audience !== 'ORG',
    time: Date.parse(card.updated_at || '') || Date.now(),
    status,
    version: card.current_version?.semver || (returned?.semver || pending?.semver) || '',
    reason: returned?.returned_reason || card.returned_reason || undefined,
    instructions: '',
    source: sourceType === 'URL' ? { kind: 'url', url: '' } : { kind: 'file', name: '', data: '' },
    audience,
    targets: [],
    area,
    base: {
      rating: card.stats?.rating_avg ?? 0,
      votes: card.stats?.review_count || 0,
      uses: card.stats?.downloads || 0,
      saves: card.stats?.favorites || 0,
      adopters: card.stats?.downloaders || 0,
    },
    reviews: [],
    users: [],
    savers: card.my_favorite ? [uid] : [],
    api: {
      versionId: card.current_version?.id,
      actions: card.actions || [],
      reviewCount: card.stats?.review_count || 0,
      downloads: card.stats?.downloads || 0,
      downloaders: card.stats?.downloaders || 0,
      linkOpens: card.stats?.link_opens || 0,
      returnedReason: returned?.returned_reason || card.returned_reason || undefined,
      pendingVersion: Boolean(pending || card.pending_version),
      pendingApprovalState: pending?.approval_state || undefined,
      submissions,
      relations: card.relations || [],
      authorDepartment: card.creator?.department?.name || '',
    },
  }
  applyAudience(entry, card)
  return entry
}

function manifestFromApi(detail: ApiToolDetail): Manifest {
  const source = detail.manifest || {}
  const fields = detail.manifest_fields || Object.keys(source)
  return {
    environment: source.environment || '',
    access: source.data_access || source.access || '',
    fields: fields.map(key => source[key] || ''),
  }
}

export function applyDetail(entry: Entry, detail: ApiToolDetail, myUid?: number): Entry {
  entry.name = detail.name || entry.name
  entry.desc = detail.summary ?? entry.desc
  entry.icon = detail.icon_key || entry.icon
  entry.tags = detail.tags?.length ? detail.tags : entry.tags
  if (detail.status) entry.status = statusFromApi(detail.status)
  if (detail.creator?.id) {
    entry.author = teamIndex(
      detail.creator.id,
      detail.creator.display_name,
      detail.creator.avatar_url ?? undefined,
      detail.creator.department?.name ?? '',
    )
  }
  const ownerName = detail.owner_department?.name
  if (ownerName) entry.domain = ownerName
  if (detail.domain?.display_name) entry.area = areaFromApi(detail.domain.display_name)
  entry.instructions = detail.instructions || ''
  entry.manifest = manifestFromApi(detail)
  entry.version = detail.current_version?.semver || entry.version
  entry.audience = audienceFromApi(detail.audience_mode || detail.audience?.mode)
  entry.targets = (detail.audience?.departments || [])
    .map(department => department.name)
    .filter((name): name is string => Boolean(name))
  entry.base = {
    ...entry.base,
    rating: detail.stats?.rating_avg ?? 0,
    votes: detail.stats?.review_count || 0,
    uses: detail.stats?.downloads || 0,
    saves: detail.stats?.favorites || 0,
    adopters: detail.stats?.downloaders || 0,
  }
  const sourceType = detail.source_type || detail.current_version?.source_type
  if (sourceType === 'URL') {
    entry.source = { kind: 'url', url: detail.source_url || '' }
  } else if (sourceType === 'FILE') {
    entry.source = {
      kind: 'file',
      name: detail.artifact?.filename || '已上传附件',
      data: '',
    }
  }
  const hasMyReview = Object.prototype.hasOwnProperty.call(detail, 'my_review')
  const myReview = detail.my_review ? reviewFromApi(detail.my_review, myUid) : null
  const myReviewEtag = Object.prototype.hasOwnProperty.call(detail, 'my_review_etag')
    ? detail.my_review_etag ?? undefined
    : hasMyReview
      ? detail.my_review?.etag
      : entry.api?.myReviewEtag
  const myReviewState = detail.my_review_state || (myReview ? 'ACTIVE' : hasMyReview ? 'NONE' : entry.api?.myReviewState)
  entry.api = {
    ...(entry.api || {}),
    versionId: detail.current_version?.id || entry.api?.versionId,
    relations: detail.relations || entry.api?.relations,
    revision: detail.revision,
    etag: detail.etag,
    sourceUrl: detail.source_url || undefined,
    actions: detail.actions || entry.api?.actions || [],
    reviewCount: detail.stats?.review_count ?? entry.api?.reviewCount,
    downloads: detail.stats?.downloads,
    downloaders: detail.stats?.downloaders,
    linkOpens: detail.stats?.link_opens,
    myReviewEtag,
    myReviewState,
    audienceSummary: detail.audience_summary || detail.audience?.summary || entry.api?.audienceSummary,
    authorDepartment: detail.creator?.department?.name || '',
  }
  if (detail.check_summary) {
    entry.api = { ...(entry.api || {}), checkSummary: detail.check_summary }
  }
  if (myReview) {
    entry.reviews = [
      myReview,
      ...entry.reviews.filter(review => review.uid !== myReview.uid),
    ]
  } else if (myUid !== undefined) {
    entry.reviews = entry.reviews.filter(review => review.uid !== myUid)
  }
  applyAudience(entry, detail)
  return entry
}

export function applyReviews(
  entry: Entry,
  reviews: ApiReview[],
  summary?: {
    total?: number
    rating_avg?: number | null
    my_review?: ApiReview | null
    my_review_state?: string
    my_review_etag?: string | null
    my_review_any_version?: ApiReview | null
    my_review_tool_state?: string
    my_review_tool_etag?: string | null
    my_review_tool_version_id?: string | null
  },
  myUid?: number,
): Entry {
  const mapped = reviews.map(review => reviewFromApi(review))
  if (summary?.total !== undefined) {
    entry.base.votes = summary.total
    if (entry.api) entry.api.reviewCount = summary.total
  }
  if (summary && summary.rating_avg !== undefined) entry.base.rating = summary.rating_avg ?? 0
  const hasToolReviewFields = Boolean(
    summary
    && (
      Object.prototype.hasOwnProperty.call(summary, 'my_review_tool_etag')
      || Object.prototype.hasOwnProperty.call(summary, 'my_review_tool_state')
      || Object.prototype.hasOwnProperty.call(summary, 'my_review_any_version')
    ),
  )
  if (summary && hasToolReviewFields) {
    const anyVersion = summary.my_review_any_version
    entry.api = {
      ...(entry.api || {}),
      myReviewEtag: (
        Object.prototype.hasOwnProperty.call(summary, 'my_review_tool_etag')
          ? summary.my_review_tool_etag
          : summary.my_review_etag
      ) ?? anyVersion?.etag ?? undefined,
      myReviewState: (
        summary.my_review_tool_state
        || (anyVersion ? 'ACTIVE' : 'NONE')
      ),
    }
  } else if (summary && Object.prototype.hasOwnProperty.call(summary, 'my_review_etag')) {
    entry.api = {
      ...(entry.api || {}),
      myReviewEtag: summary.my_review_etag ?? undefined,
      myReviewState: summary.my_review_state || (summary.my_review ? 'ACTIVE' : 'RETRACTED'),
    }
  } else if (summary && Object.prototype.hasOwnProperty.call(summary, 'my_review')) {
    entry.api = {
      ...(entry.api || {}),
      myReviewEtag: summary.my_review?.etag,
      myReviewState: summary.my_review ? 'ACTIVE' : entry.api?.myReviewState,
    }
  }
  if (summary && Object.prototype.hasOwnProperty.call(summary, 'my_review')) {
    if (summary.my_review) {
      const mine = reviewFromApi(summary.my_review, myUid)
      const existing = mapped.findIndex(review => review.uid === mine.uid)
      if (existing >= 0) mapped[existing] = mine
      else mapped.unshift(mine)
    } else if (myUid !== undefined) {
      for (let index = mapped.length - 1; index >= 0; index -= 1) {
        if (mapped[index].uid === myUid) mapped.splice(index, 1)
      }
    }
  }
  entry.reviews = mapped
  return entry
}

export function toEntryFromBrief(
  brief: ApiMyReview['tool'],
  uid: number,
  review: ApiMyReview,
): Entry {
  const domain = domainFromApi(brief.owner_department?.name || brief.domain?.display_name)
  const author = brief.creator?.id
    ? teamIndex(
        brief.creator.id,
        brief.creator.display_name,
        brief.creator.avatar_url ?? undefined,
        brief.creator.department?.name ?? '',
      )
    : unknownPersonIndex()
  const entry: Entry = {
    id: brief.id,
    name: brief.name,
    kind: kindFromApi(brief.kind),
    desc: brief.summary || '',
    icon: brief.icon_key || 'modules',
    tags: [],
    author,
    domain,
    limited: brief.audience_mode ? brief.audience_mode !== 'ORG' : true,
    time: Date.parse(review.updated_at || '') || Date.now(),
    status: '已上架',
    version: '',
    instructions: '',
    source: { kind: 'demo' },
    audience: audienceFromApi(brief.audience_mode),
    targets: [],
    area: areaFromApi(brief.domain?.display_name),
    base: { rating: review.score, votes: 1, uses: 0, saves: 0 },
    reviews: [{ uid, score: review.score, text: review.text, time: Date.parse(review.updated_at || '') || Date.now() }],
    users: [],
    savers: [],
    api: {
      reviewCount: 1,
      myReviewEtag: review.etag,
      myReviewState: 'ACTIVE',
      authorDepartment: brief.creator?.department?.name || '',
    },
  }
  return entry
}

export function toNotice(notice: ApiNotice, uid: number) {
  const targetType = notice.target?.type || ''
  const targetId = notice.target?.id || ''
  return {
    id: notice.id,
    uid,
    text: notice.text,
    read: Boolean(notice.read_at),
    entry: targetType === 'tool' ? targetId : '',
    targetType,
    targetId,
    state: notice.read_at ? 'read' : 'unread',
    createdAt: notice.created_at,
  }
}
