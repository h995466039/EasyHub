import { apiBase, devPerson } from './config'
import type {
  ApiApproval,
  ApiApprovalDetail,
  ApiArtifact,
  ApiDashboardPayload,
  ApiContributionResponse,
  ApiDepartment,
  ApiDepartmentMember,
  ApiDomain,
  ApiDownloadGrant,
  ApiDraftItem,
  ApiFavoriteResult,
  ApiMe,
  ApiMyReview,
  ApiNotice,
  ApiPage,
  ApiPersonRef,
  ApiApplication,
  ApiApplicationGrant,
  ApiApplicationGrantApproval,
  ApiApplicationGrantRequest,
  ApiAppRequest,
  ApiAssignment,
  ApiAudit,
  ApiRankingResponse,
  ApiReview,
  ApiReviewListResult,
  ApiReviewMutationResult,
  ApiRole,
  ApiScoreRule,
  ApiStatisticsResponse,
  ApiTransfer,
  ApiTransferPreview,
  ApiUsageException,
  ApiUsageExceptionPage,
  ApiSubmitPreview,
  ApiToolCard,
  ApiToolDetail,
  ApiVersionDetail,
  ApiVersionCreateResult,
  ApiVersionListItem,
  ApiRelistResult,
  ApiRecentTool,
  ApiView,
} from './types'

export class ApiError extends Error {
  status: number
  code: string
  requestId?: string
  fields?: { path: string; message: string }[]

  constructor(status: number, code: string, message: string, requestId?: string, fields?: {path:string;message:string}[]) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.requestId = requestId
    this.fields = fields
  }
}

type RequestOptions = {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  body?: unknown
  headers?: Record<string, string>
  idempotencyKey?: string
  retryAuth?: boolean
  keepalive?: boolean
}

const allowDevLogin = import.meta.env.VITE_ALLOW_DEV_LOGIN !== 'false'
export const devLoginAvailable = allowDevLogin

let sessionReady = false
let sessionPromise: Promise<void> | null = null
let authVersion = 0
let authQueue: Promise<void> | null = null

function sessionChangedError(): ApiError {
  return new ApiError(401, 'SESSION_CHANGED', '登录状态已变更，请重新登录')
}

function assertAuthVersion(version: number): void {
  if (version !== authVersion) throw sessionChangedError()
}

function invalidateSession(): void {
  sessionReady = false
  sessionPromise = null
}

function enqueueAuth<T>(task: () => Promise<T>): Promise<T> {
  const previous = authQueue
  const run = previous ? previous.then(task, task) : task()
  const tail = run.then(() => undefined, () => undefined)
  authQueue = tail
  void tail.then(() => {
    if (authQueue === tail) authQueue = null
  })
  return run
}

async function waitForAuthIdle(): Promise<void> {
  while (authQueue) {
    const tail = authQueue
    await tail
    if (authQueue === tail) return
  }
}

function apiUrl(path: string): string {
  if (/^https?:\/\//.test(path)) return path
  if (path.startsWith('/api/')) {
    if (apiBase.startsWith('/api/')) return path
    return `${apiBase}${path.startsWith('/api/v1') ? path.slice('/api/v1'.length) : path}`
  }
  return `${apiBase}${path.startsWith('/') ? path : `/${path}`}`
}

function idempotencyKey(): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) return crypto.randomUUID()
  return `web-${Date.now()}-${Math.random().toString(36).slice(2)}`
}

function parseError(status: number, text: string): ApiError {
  try {
    const payload = JSON.parse(text) as {
      code?: string; message?: string; request_id?: string;
      fields?: {path:string;message:string}[]
    }
    return new ApiError(
      status,
      payload.code || `HTTP_${status}`,
      payload.message || '请求失败，请稍后重试。',
      payload.request_id,
      payload.fields,
    )
  } catch {
    return new ApiError(status, `HTTP_${status}`, text.slice(0, 300) || '请求失败，请稍后重试。')
  }
}

async function rawRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const method = options.method || 'GET'
  const headers: Record<string, string> = {
    Accept: 'application/json',
    ...(options.headers || {}),
  }
  const mutating = method !== 'GET'
  if (mutating) headers['Idempotency-Key'] = options.idempotencyKey || idempotencyKey()
  let body: BodyInit | undefined
  if (options.body !== undefined) {
    if (options.body instanceof FormData) body = options.body
    else {
      headers['Content-Type'] = 'application/json'
      body = JSON.stringify(options.body)
    }
  }
  const response = await fetch(apiUrl(path), {
    method,
    headers,
    body,
    keepalive: options.keepalive,
    credentials: 'include',
  })
  const text = await response.text()
  if (!response.ok) throw parseError(response.status, text)
  if (!text) return undefined as T
  return JSON.parse(text) as T
}

export async function loginUsername(username: string, password: string): Promise<void> {
  const name = username.trim()
  const version = ++authVersion
  invalidateSession()
  await enqueueAuth(async () => {
    assertAuthVersion(version)
    await rawRequest('/auth/login', {
      method: 'POST',
      body: { username: name, password },
    })
    assertAuthVersion(version)
    sessionReady = true
  })
}

export async function loginDev(person = devPerson, accessCode = ''): Promise<void> {
  if (!allowDevLogin) {
    throw new ApiError(401, 'SSO_REQUIRED', '当前环境需要通过公司 SSO 登录。')
  }
  const version = ++authVersion
  invalidateSession()
  await enqueueAuth(async () => {
    assertAuthVersion(version)
    await rawRequest('/auth/dev-login', {
      method: 'POST',
      body: { person_id: person, access_code: accessCode || undefined },
    })
    assertAuthVersion(version)
    sessionReady = true
  })
}

export async function logoutSession(): Promise<void> {
  const version = ++authVersion
  invalidateSession()
  try {
    await enqueueAuth(async () => {
      await rawRequest('/auth/logout', { method: 'POST', keepalive: true })
    })
  } finally {
    if (version === authVersion) invalidateSession()
  }
}

async function ensureSessionFor(expectedVersion?: number): Promise<void> {
  if (expectedVersion !== undefined) assertAuthVersion(expectedVersion)
  if (sessionReady) return
  await waitForAuthIdle()
  if (expectedVersion !== undefined) assertAuthVersion(expectedVersion)
  if (sessionReady) return
  let pending = sessionPromise
  if (!pending) {
    const version = authVersion
    pending = (async () => {
      await rawRequest<ApiMe>('/me', { retryAuth: false })
      assertAuthVersion(version)
      sessionReady = true
    })()
    sessionPromise = pending
  }
  try {
    await pending
  } finally {
    if (sessionPromise === pending) sessionPromise = null
  }
}

export function ensureSession(): Promise<void> {
  return ensureSessionFor()
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const version = authVersion
  for (let attempt = 0; ; attempt += 1) {
    if (sessionReady) assertAuthVersion(version)
    else await ensureSessionFor(version)
    try {
      const result = await rawRequest<T>(path, options)
      assertAuthVersion(version)
      return result
    } catch (error) {
      assertAuthVersion(version)
      if (attempt === 0 && error instanceof ApiError && error.status === 401 && options.retryAuth !== false) {
        sessionReady = false
        continue
      }
      throw error
    }
  }
}

export const getMe = () => request<ApiMe>('/me')
export const getViews = () => request<ApiPage<ApiView>>('/me/views')
export const getMyTools = (relation: 'creator' | 'maintainer' = 'creator', cursor?: string) => {
  const params = new URLSearchParams({ relation, limit: '100' })
  if (cursor) params.set('cursor', cursor)
  return request<ApiPage<ApiToolCard>>(`/me/tools?${params.toString()}`)
}
export const getFavorites = (cursor?: string) =>
  request<ApiPage<ApiToolCard>>(`/me/favorites?limit=100${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`)
export const getMyReviews = (cursor?: string) =>
  request<ApiPage<ApiMyReview>>(`/me/reviews?limit=100${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`)
export const getRecentTools = (cursor?: string) =>
  request<ApiPage<ApiRecentTool>>(
    `/me/recent-tools?limit=100${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`,
  )
export const getContributions = (options: {
  from?: string
  to?: string
  toolId?: string
  cursor?: string
  limit?: number
} = {}) => {
  const params = new URLSearchParams()
  if (options.from) params.set('from', options.from)
  if (options.to) params.set('to', options.to)
  if (options.toolId) params.set('tool_id', options.toolId)
  if (options.cursor) params.set('cursor', options.cursor)
  if (options.limit) params.set('limit', String(options.limit))
  const suffix = params.toString()
  return request<ApiContributionResponse>(`/me/contributions${suffix ? `?${suffix}` : ''}`)
}
export const getScoreRule = (version: string) =>
  request<ApiScoreRule>(`/score-rules/${encodeURIComponent(version)}`)
export const getNotifications = (cursor?: string) =>
  request<ApiPage<ApiNotice> & { unread_count?: number }>(
    `/me/notifications?limit=100${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`,
  )
export const readNotification = (id: string) =>
  request<void>(`/me/notifications/${encodeURIComponent(id)}/read`, { method: 'PUT' })
export const readAllNotifications = () =>
  request<void>('/me/notifications/read-all', { method: 'POST', body: {} })

export type ToolQuery = {
  q?: string
  kind?: string
  domain_id?: string
  owner_dept_id?: string
  sort?: string
  author_id?: string
  tag?: string
  min_rating?: number
  limited_only?: boolean
  include_facets?: boolean
  cursor?: string
  limit?: number
}

export const listTools = (query: ToolQuery = {}) => {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null && value !== '') params.set(key, String(value))
  }
  const suffix = params.toString()
  return request<ApiPage<ApiToolCard> & { facets?: unknown }>(`/tools${suffix ? `?${suffix}` : ''}`)
}

export const getTool = (toolId: string) => request<ApiToolDetail>(`/tools/${encodeURIComponent(toolId)}`)

export const getReviews = (toolId: string, cursor?: string, versionId?: string) =>
  request<ApiReviewListResult>(
    `/tools/${encodeURIComponent(toolId)}/reviews?limit=20${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}${versionId ? `&version_id=${encodeURIComponent(versionId)}` : ''}`,
  )

export const setFavorite = (toolId: string, active: boolean) =>
  request<ApiFavoriteResult>(`/tools/${encodeURIComponent(toolId)}/favorite`, {
    method: active ? 'PUT' : 'DELETE',
  })

export const upsertReview = (
  toolId: string,
  versionId: string,
  score: number,
  text: string,
  etag?: string,
) =>
  request<ApiReviewMutationResult>(`/tools/${encodeURIComponent(toolId)}/reviews/me`, {
    method: 'PUT',
    body: { version_id: versionId, score, text },
    headers: etag ? { 'If-Match': etag } : undefined,
  })

export const removeReview = (toolId: string, etag: string) =>
  request<ApiReviewMutationResult>(`/tools/${encodeURIComponent(toolId)}/reviews/me`, {
    method: 'DELETE',
    headers: { 'If-Match': etag },
  })

export const getDashboard = (
  templateKey: string,
  assignmentId: string,
  options: {
    direction?: 'provider' | 'consumer'
    days?: number
    timeZone?: string
    appId?: string
    applicationStatus?: string
    expiry?: string
    channel?: string
    result?: string
    toolId?: string
    versionId?: string
    from?: string
    to?: string
    trendMetric?: string
    periodMode?: string
    opsStatus?: string
    deadline?: string
  } = {},
) => {
  const params = new URLSearchParams()
  if (options.direction) params.set('direction', options.direction)
  if (options.appId) params.set('app_id', options.appId)
  if (options.applicationStatus) params.set('application_status', options.applicationStatus)
  if (options.expiry) params.set('expiry', options.expiry)
  if (options.channel) params.set('channel', options.channel)
  if (options.result) params.set('result', options.result)
  if (options.toolId) params.set('tool_id', options.toolId)
  if (options.versionId) params.set('version_id', options.versionId)
  if (options.trendMetric) params.set('trend_metric', options.trendMetric)
  if (options.periodMode) params.set('period_mode', options.periodMode)
  if (options.opsStatus) params.set('ops_status', options.opsStatus)
  if (options.deadline) params.set('deadline', options.deadline)
  if (options.from) params.set('from', options.from)
  if (options.to) params.set('to', options.to)
  if (options.days && !options.from && !options.to) {
    const today = dateParts(new Date(), options.timeZone)
    params.set('from', shiftDate(today, -(options.days - 1)))
    params.set('to', shiftDate(today, 1))
  }
  const suffix = params.toString()
  return request<ApiDashboardPayload>(
    `/dashboards/${encodeURIComponent(templateKey)}${suffix ? `?${suffix}` : ''}`,
    { headers: { 'X-Assignment-Id': assignmentId } },
  )
}

function dateParts(value: Date, timeZone?: string) {
  let formatter: Intl.DateTimeFormat
  try {
    formatter = new Intl.DateTimeFormat('en-CA', { timeZone, year: 'numeric', month: '2-digit', day: '2-digit' })
  } catch {
    formatter = new Intl.DateTimeFormat('en-CA', { year: 'numeric', month: '2-digit', day: '2-digit' })
  }
  const parts = formatter.formatToParts(value)
  const pick = (type: 'year' | 'month' | 'day') => Number(parts.find(part => part.type === type)?.value || 0)
  return { year: pick('year'), month: pick('month'), day: pick('day') }
}

function shiftDate(parts: { year: number; month: number; day: number }, offset: number) {
  const value = new Date(Date.UTC(parts.year, parts.month - 1, parts.day + offset))
  return [
    value.getUTCFullYear(),
    String(value.getUTCMonth() + 1).padStart(2, '0'),
    String(value.getUTCDate()).padStart(2, '0'),
  ].join('-')
}

export function calendarDateInZone(value = new Date(), timeZone?: string) {
  return shiftCalendarDateParts(dateParts(value, timeZone), 0)
}

function shiftCalendarDateParts(parts: { year: number; month: number; day: number }, offset: number) {
  const value = new Date(Date.UTC(parts.year, parts.month - 1, parts.day + offset))
  return [
    value.getUTCFullYear(),
    String(value.getUTCMonth() + 1).padStart(2, '0'),
    String(value.getUTCDate()).padStart(2, '0'),
  ].join('-')
}

export function addCalendarDays(dateText: string, offset: number) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dateText.trim())
  if (!match) return dateText
  return shiftCalendarDateParts(
    { year: Number(match[1]), month: Number(match[2]), day: Number(match[3]) },
    offset,
  )
}

export type ReportPeriodPreset =
  | '7'
  | '14'
  | '30'
  | 'natural_week'
  | 'natural_month'
  | 'natural_quarter'
  | 'natural_year'
  | 'custom'

export type ReportPeriodMode =
  | 'period'
  | 'natural_week'
  | 'natural_month'
  | 'natural_quarter'
  | 'natural_year'
  | 'custom'

export function reportPeriodQuery(
  preset: ReportPeriodPreset | string,
  from?: string,
  to?: string,
  timeZone?: string,
): { periodMode: ReportPeriodMode; from?: string; to?: string } {
  const trimmed = String(preset || '7').trim()
  if (/^\d+$/.test(trimmed)) {
    const days = Math.max(1, Math.min(366, Number(trimmed)))
    const today = calendarDateInZone(new Date(), timeZone)
    return {
      periodMode: 'period',
      from: addCalendarDays(today, -(days - 1)),
      to: addCalendarDays(today, 1),
    }
  }
  if (trimmed === 'custom') {
    if (!from || !to || to < from) return { periodMode: 'custom' }
    return { periodMode: 'custom', from, to: addCalendarDays(to, 1) }
  }
  return { periodMode: trimmed as ReportPeriodMode }
}

export const listDomains = () => request<ApiPage<ApiDomain>>('/domains')
export const getDrafts = (cursor?: string) =>
  request<ApiPage<ApiDraftItem>>(`/me/drafts?limit=100${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`)
export const getVersion = (versionId: string) =>
  request<ApiVersionDetail>(`/versions/${encodeURIComponent(versionId)}`)

export const listToolVersions = (toolId: string) =>
  request<ApiPage<ApiVersionListItem>>(`/tools/${encodeURIComponent(toolId)}/versions`)

export const createTool = (body: Record<string, unknown>) =>
  request<{ tool_id: string; version_id: string; state: string; revision: number }>('/tools', {
    method: 'POST',
    body,
  })

export const createVersion = (toolId: string, body: Record<string, unknown>) =>
  request<ApiVersionCreateResult>(
    `/tools/${encodeURIComponent(toolId)}/versions`,
    { method: 'POST', body },
  )

export const patchVersion = (
  versionId: string,
  etag: string,
  body: Record<string, unknown>,
) =>
  request<ApiVersionDetail>(`/versions/${encodeURIComponent(versionId)}`, {
    method: 'PATCH',
    body,
    headers: { 'If-Match': etag },
  })

export const deleteVersion = (versionId: string, etag: string) =>
  request<void>(`/versions/${encodeURIComponent(versionId)}`, {
    method: 'DELETE',
    headers: { 'If-Match': etag },
  })

export async function uploadArtifact(file: File): Promise<ApiArtifact> {
  const form = new FormData()
  form.append('file', file, file.name)
  return request<ApiArtifact>('/artifacts', { method: 'POST', body: form })
}

export const submitPreview = (versionId: string) =>
  request<ApiSubmitPreview>(`/versions/${encodeURIComponent(versionId)}/submit-preview`, {
    method: 'POST',
    body: {},
  })

export const submitVersion = (
  versionId: string,
  etag: string,
  previewId: string,
  confirmOwnership = false,
) =>
  request<{
    tool_id: string
    version_id: string
    state: string
    revision: number
    semver?: string | null
    submitted_at?: string
    approval_scope?: { kind: string; id: string; label: string }
    approval?: { id: string; state: string }
  }>(`/versions/${encodeURIComponent(versionId)}/submit`, {
    method: 'POST',
    body: { preview_id: previewId, confirm_ownership: confirmOwnership },
    headers: { 'If-Match': etag },
  })

export const archiveTool = (
  toolId: string,
  assignmentId: string,
  etag: string,
  reason: string,
) =>
  request<{ id: string; status: string; revision?: number }>(
    `/tools/${encodeURIComponent(toolId)}/archive`,
    {
      method: 'POST',
      body: { reason },
      headers: { 'X-Assignment-Id': assignmentId, 'If-Match': etag },
    },
  )

export const relistTool = (
  toolId: string,
  assignmentId: string,
  etag: string,
  reason: string,
) =>
  request<ApiRelistResult>(`/tools/${encodeURIComponent(toolId)}/relist`, {
    method: 'POST',
    body: { reason },
    headers: { 'X-Assignment-Id': assignmentId, 'If-Match': etag },
  })

export type RankingQuery = {
  entity?: 'tool' | 'person' | 'department'
  metric?: string
  period_mode?: 'current' | ReportPeriodMode
  direction?: 'provider' | 'consumer'
  from?: string
  to?: string
  domain_id?: string
  department_id?: string
  cursor?: string
  limit?: number
}

export const getRankings = (query: RankingQuery = {}, assignmentId?: string) => {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null && value !== '') params.set(key, String(value))
  }
  const suffix = params.toString()
  return request<ApiRankingResponse>(`/rankings${suffix ? `?${suffix}` : ''}`, {
    headers: assignmentId ? { 'X-Assignment-Id': assignmentId } : undefined,
  })
}

export const listDepartments = (assignmentId?: string) =>
  request<ApiPage<ApiDepartment>>('/departments', {
    headers: assignmentId ? { 'X-Assignment-Id': assignmentId } : undefined,
  })

export const listDepartmentOptions = () =>
  request<ApiPage<ApiDepartment>>('/departments/options')

export const listDepartmentMembers = (
  departmentId: string,
  assignmentId: string,
  includeDescendants = false,
) =>
  request<ApiPage<ApiDepartmentMember>>(
    `/departments/${encodeURIComponent(departmentId)}/members?limit=100&include_descendants=${includeDescendants ? 'true' : 'false'}`,
    { headers: { 'X-Assignment-Id': assignmentId } },
  )

export const createDepartment = (
  parentId: string,
  name: string,
  code: string,
  assignmentId: string,
) =>
  request<ApiDepartment>('/departments', {
    method: 'POST',
    body: { parent_id: parentId, name, code },
    headers: { 'X-Assignment-Id': assignmentId },
  })

export const renameDepartment = (departmentId: string, assignmentId: string, etag: string, name: string) =>
  request<ApiDepartment>(`/departments/${encodeURIComponent(departmentId)}`, {
    method: 'PATCH',
    body: { name },
    headers: { 'X-Assignment-Id': assignmentId, 'If-Match': etag },
  })

export const previewDepartmentMove = (departmentId: string, assignmentId: string, newParentId: string) =>
  request<{
    preview_id: string
    department_id: string
    new_parent_id: string
    revision: number
    expires_at: string
    impact: Record<string, number>
    blockers: string[]
    can_execute: boolean
  }>(`/departments/${encodeURIComponent(departmentId)}/move-preview`, {
    method: 'POST',
    body: { new_parent_id: newParentId },
    headers: { 'X-Assignment-Id': assignmentId },
  })

export const moveDepartment = (
  departmentId: string,
  assignmentId: string,
  etag: string,
  body: { new_parent_id: string; preview_id: string; reason: string },
) =>
  request<ApiDepartment>(`/departments/${encodeURIComponent(departmentId)}/move`, {
    method: 'POST',
    body,
    headers: { 'X-Assignment-Id': assignmentId, 'If-Match': etag },
  })

export const deactivateDepartment = (
  departmentId: string,
  assignmentId: string,
  etag: string,
  reason: string,
) =>
  request<{ id: string; status: string; revision: number }>(
    `/departments/${encodeURIComponent(departmentId)}/deactivate`,
    {
      method: 'POST',
      body: { reason },
      headers: { 'X-Assignment-Id': assignmentId, 'If-Match': etag },
    },
  )

export type ApiMembershipTransferPreview = {
  preview_id: string
  membership_id: string
  person?: ApiPersonRef | null
  from_department?: ApiDepartment | null
  to_department?: ApiDepartment | null
  effective_at: string
  revision: number
  expires_at: string
  items: { kind: 'ASSIGNMENT' | 'APPLICATION' | 'MAINTENANCE'; id: string; label: string }[]
  pending_approvals: number
  blockers: string[]
  can_execute: boolean
}

export const previewMembershipTransfer = (
  membershipId: string,
  assignmentId: string,
  body: { new_department_id: string; effective_at: string },
) =>
  request<ApiMembershipTransferPreview>(
    `/memberships/${encodeURIComponent(membershipId)}/transfer-preview`,
    {
      method: 'POST',
      body,
      headers: { 'X-Assignment-Id': assignmentId },
    },
  )

export const transferMembership = (
  membershipId: string,
  assignmentId: string,
  etag: string,
  body: {
    preview_id: string
    new_department_id: string
    effective_at: string
    decisions: { kind: string; id: string; action: string; recipient_id?: string }[]
    reason: string
  },
) =>
  request<{ membership?: { id: string; department?: ApiDepartment | null } }>(
    `/memberships/${encodeURIComponent(membershipId)}/transfer`,
    {
      method: 'POST',
      body,
      headers: { 'X-Assignment-Id': assignmentId, 'If-Match': etag },
    },
  )

export const listApprovals = (assignmentId: string, state = 'OPEN', cursor?: string) =>
  request<ApiPage<ApiApproval> & { total?: number; assignment_id?: string; scope_label?: string }>(
    `/approvals?state=${encodeURIComponent(state)}&limit=20${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`,
    { headers: { 'X-Assignment-Id': assignmentId } },
  )

export const suspendTool = (
  toolId: string,
  assignmentId: string,
  etag: string,
  reason: string,
) =>
  request<{ id: string; status: string; revision?: number }>(
    `/tools/${encodeURIComponent(toolId)}/suspend`,
    {
      method: 'POST',
      body: { reason },
      headers: { 'X-Assignment-Id': assignmentId, 'If-Match': etag },
    },
  )

export const listTransfers = (params: { state?: string; cursor?: string; limit?: number } = {}, assignmentId?: string) => {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') search.set(key, String(value))
  }
  const suffix = search.toString()
  return request<ApiPage<ApiTransfer>>(`/transfers${suffix ? `?${suffix}` : ''}`, {
    headers: assignmentId ? { 'X-Assignment-Id': assignmentId } : undefined,
  })
}

export const getTransfer = (transferId: string, assignmentId?: string) =>
  request<ApiTransfer>(`/transfers/${encodeURIComponent(transferId)}`, {
    headers: assignmentId ? { 'X-Assignment-Id': assignmentId } : undefined,
  })

export const confirmTransfer = (transferId: string, etag: string, assignmentId?: string) =>
  request<{
    id: string
    state: string
    sender_confirmed: boolean
    receiver_confirmed: boolean
    approval?: { approval_id: string; state: string } | null
    etag?: string
  }>(`/transfers/${encodeURIComponent(transferId)}/confirm`, {
    method: 'POST',
    body: {},
    headers: { 'If-Match': etag, ...(assignmentId ? { 'X-Assignment-Id': assignmentId } : {}) },
  })

export const createTransfer = (
  toolId: string,
  assignmentId: string,
  body: {
    new_department_id: string
    new_maintainer_id: string
    audience?: { mode: string; department_ids?: string[] }
    reason: string
    preview_id?: string
  },
) =>
  request<ApiTransfer>(`/tools/${encodeURIComponent(toolId)}/transfers`, {
    method: 'POST',
    body,
    headers: { 'X-Assignment-Id': assignmentId },
  })

export const previewToolTransfer = (
  toolId: string,
  assignmentId: string,
  body: {
    new_department_id: string
    new_maintainer_id: string
    audience?: { mode: string; department_ids?: string[] }
    reason: string
  },
) =>
  request<ApiTransferPreview>(`/tools/${encodeURIComponent(toolId)}/transfer-preview`, {
    method: 'POST',
    body,
    headers: { 'X-Assignment-Id': assignmentId },
  })

export const listAudits = (
  assignmentId: string,
  filters: {
    object_type?: string
    object_id?: string
    action?: string
    from?: string
    to?: string
    cursor?: string
    limit?: number
  } = {},
) => {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(filters)) {
    if (value !== undefined && value !== null && value !== '') params.set(key, String(value))
  }
  const suffix = params.toString()
  return request<ApiPage<ApiAudit> & { total?: number }>(`/audits${suffix ? `?${suffix}` : ''}`, {
    headers: { 'X-Assignment-Id': assignmentId },
  })
}

export const listUsageExceptions = (
  assignmentId: string,
  state = 'pending_review',
  cursor?: string,
) =>
  request<ApiUsageExceptionPage>(
    `/usage-exceptions?state=${encodeURIComponent(state)}&limit=20${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`,
    { headers: { 'X-Assignment-Id': assignmentId } },
  )

export const resolveUsageException = (
  factId: string,
  assignmentId: string,
  body: { action: 'accept' | 'reject'; reason?: string },
) =>
  request<ApiUsageException>(`/usage-exceptions/${encodeURIComponent(factId)}/resolve`, {
    method: 'POST',
    body,
    headers: { 'X-Assignment-Id': assignmentId },
  })

export const getStatistics = (
  assignmentId: string,
  query: {
    metric: string
    direction?: string
    from?: string
    to?: string
    group_by?: string
    department_id?: string
    tool_id?: string
    version_id?: string
    domain_id?: string
    period_mode?: string
    flow_only?: boolean
  },
) => {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null && value !== '') params.set(key, String(value))
  }
  return request<ApiStatisticsResponse>(`/statistics?${params.toString()}`, {
    headers: { 'X-Assignment-Id': assignmentId },
  })
}

function appHeaders(assignmentId?: string): Record<string, string> | undefined {
  return assignmentId ? { 'X-Assignment-Id': assignmentId } : undefined
}

function appPageQuery(cursor?: string, limit = 20) {
  const params = new URLSearchParams({ limit: String(limit) })
  if (cursor) params.set('cursor', cursor)
  return params.toString()
}

export const listApplications = (
  assignmentId?: string,
  cursor?: string,
  limit = 20,
) =>
  request<ApiPage<ApiApplication>>(`/applications?${appPageQuery(cursor, limit)}`, {
    headers: appHeaders(assignmentId),
  })
export const createApplication = (
  body: { name: string; purpose: string; department_id?: string },
  assignmentId?: string,
) =>
  request<ApiApplication>('/applications', {
    method: 'POST',
    body,
    headers: appHeaders(assignmentId),
  })
export const rotateApplicationKey = (appId: string, etag: string, assignmentId?: string) =>
  request<{ id: string; api_key: string; revision: number; etag: string }>(
    `/applications/${encodeURIComponent(appId)}/rotate-key`,
    {
      method: 'POST',
      body: {},
      headers: { 'If-Match': etag, ...(appHeaders(assignmentId) || {}) },
    },
  )
export const pauseApplication = (appId: string, etag: string, assignmentId?: string) =>
  request<ApiApplication>(`/applications/${encodeURIComponent(appId)}/pause`, {
    method: 'POST',
    body: {},
    headers: { 'If-Match': etag, ...(appHeaders(assignmentId) || {}) },
  })
export const resumeApplication = (appId: string, etag: string, assignmentId?: string) =>
  request<ApiApplication>(`/applications/${encodeURIComponent(appId)}/resume`, {
    method: 'POST',
    body: {},
    headers: { 'If-Match': etag, ...(appHeaders(assignmentId) || {}) },
  })
export const revokeApplication = (appId: string, etag: string, assignmentId?: string) =>
  request<ApiApplication>(`/applications/${encodeURIComponent(appId)}/revoke`, {
    method: 'POST',
    body: {},
    headers: { 'If-Match': etag, ...(appHeaders(assignmentId) || {}) },
  })
export const listApplicationGrants = (
  appId: string,
  assignmentId?: string,
  cursor?: string,
  limit = 20,
) =>
  request<ApiPage<ApiApplicationGrant>>(
    `/applications/${encodeURIComponent(appId)}/grants?${appPageQuery(cursor, limit)}`,
    { headers: appHeaders(assignmentId) },
  )
export const listApplicationGrantRequests = (
  appId: string,
  assignmentId?: string,
  cursor?: string,
  limit = 20,
) =>
  request<ApiPage<ApiApplicationGrantRequest> & { total?: number }>(
    `/applications/${encodeURIComponent(appId)}/grant-requests?${appPageQuery(cursor, limit)}`,
    { headers: appHeaders(assignmentId) },
  )
export const createApplicationGrantRequest = (
  appId: string,
  body: {
    scopes: string[]
    audience?: { mode: string; department_ids?: string[] }
    delegation_mode?: 'NONE' | 'USER'
    valid_to?: string
    purpose: string
    request_id?: string
    supersedes_id?: string
    renew_grant_id?: string
  },
  assignmentId?: string,
) =>
  request<ApiApplicationGrantRequest>(
    `/applications/${encodeURIComponent(appId)}/grant-requests`,
    {
      method: 'POST',
      body,
      headers: appHeaders(assignmentId),
    },
  )
export const createApplicationGrant = (
  appId: string,
  requestId: string,
  requestEtag: string,
  assignmentId?: string,
) =>
  request<ApiApplicationGrantApproval>(`/applications/${encodeURIComponent(appId)}/grants`, {
    method: 'POST',
    body: { request_id: requestId },
    headers: { 'If-Match': requestEtag, ...(appHeaders(assignmentId) || {}) },
  })
export const returnApplicationGrantRequest = (
  requestId: string,
  requestEtag: string,
  assignmentId: string | undefined,
  reason: string,
) =>
  request<ApiApplicationGrantRequest>(
    `/grant-requests/${encodeURIComponent(requestId)}/return`,
    {
      method: 'POST',
      body: { reason },
      headers: { 'If-Match': requestEtag, ...(appHeaders(assignmentId) || {}) },
    },
  )
export const revokeApplicationGrant = (grantId: string, etag: string, assignmentId?: string) =>
  request<ApiApplicationGrant>(`/grants/${encodeURIComponent(grantId)}/revoke`, {
    method: 'POST',
    body: {},
    headers: { 'If-Match': etag, ...(appHeaders(assignmentId) || {}) },
  })
export const listApplicationRequests = (
  appId: string,
  cursor?: string,
  assignmentId?: string,
  limit = 20,
) =>
  request<ApiPage<ApiAppRequest>>(
    `/applications/${encodeURIComponent(appId)}/requests?${appPageQuery(cursor, limit)}`,
    { headers: appHeaders(assignmentId) },
  )

export const getApproval = (approvalId: string, assignmentId: string) =>
  request<ApiApprovalDetail>(`/approvals/${encodeURIComponent(approvalId)}`, {
    headers: { 'X-Assignment-Id': assignmentId },
  })

export const listRoles = (assignmentId: string) =>
  request<ApiPage<ApiRole>>('/roles', {
    headers: { 'X-Assignment-Id': assignmentId },
  })

export const getRoleRenameImpact = (roleId: string, assignmentId: string) =>
  request<{
    id: string
    display_name: string
    management_name?: string
    revision: number
    affected_assignments: number
    affected_departments: number
    etag: string
  }>(`/roles/${encodeURIComponent(roleId)}/rename-impact`, {
    headers: { 'X-Assignment-Id': assignmentId },
  })

export const renameRole = (
  roleId: string,
  assignmentId: string,
  etag: string,
  displayName: string,
) =>
  request<{
    id: string
    display_name: string
    management_name?: string
    revision: number
    affected_assignments: number
    affected_departments: number
  }>(`/roles/${encodeURIComponent(roleId)}/display-name`, {
    method: 'PATCH',
    body: { display_name: displayName },
    headers: { 'X-Assignment-Id': assignmentId, 'If-Match': etag },
  })

export const createRole = (
  assignmentId: string,
  body: { code: string; display_name: string; management_name?: string; permission_keys?: string[]; template_keys?: string[] },
) =>
  request<ApiRole>('/roles', {
    method: 'POST',
    body,
    headers: { 'X-Assignment-Id': assignmentId },
  })

export const cloneRole = (
  roleId: string,
  assignmentId: string,
  body: { code: string; display_name: string; management_name?: string },
) =>
  request<ApiRole>(`/roles/${encodeURIComponent(roleId)}/clone`, {
    method: 'POST',
    body,
    headers: { 'X-Assignment-Id': assignmentId },
  })

export const disableRole = (roleId: string, assignmentId: string, etag: string) =>
  request<{ id: string; status: string; revision: number; etag?: string }>(
    `/roles/${encodeURIComponent(roleId)}/disable`,
    {
      method: 'POST',
      body: {},
      headers: { 'X-Assignment-Id': assignmentId, 'If-Match': etag },
    },
  )

export const updateRolePolicy = (
  roleId: string,
  assignmentId: string,
  etag: string,
  body: { permission_keys: string[]; template_keys: string[] },
) =>
  request<ApiRole>(`/roles/${encodeURIComponent(roleId)}/policy`, {
    method: 'PUT',
    body,
    headers: { 'X-Assignment-Id': assignmentId, 'If-Match': etag },
  })

export const listAssignments = (
  assignmentId: string,
  filters: { person_id?: string; role_id?: string; department_id?: string; status?: string } = {},
) => {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(filters)) {
    if (value) params.set(key, value)
  }
  const suffix = params.toString()
  return request<ApiPage<ApiAssignment>>(`/assignments${suffix ? `?${suffix}` : ''}`, {
    headers: { 'X-Assignment-Id': assignmentId },
  })
}

export const createAssignment = (
  assignmentId: string,
  body: {
    person_id: string
    role_id: string
    scope_kind: 'SELF' | 'DEPARTMENT' | 'ROOT'
    scope_id: string
    include_descendants?: boolean
    valid_from?: string
    valid_to?: string
  },
) =>
  request<ApiAssignment>('/assignments', {
    method: 'POST',
    body,
    headers: { 'X-Assignment-Id': assignmentId },
  })

export const revokeAssignment = (targetId: string, assignmentId: string, etag: string) =>
  request<{ id: string; status: string; etag?: string }>(
    `/assignments/${encodeURIComponent(targetId)}/revoke`,
    {
      method: 'POST',
      body: {},
      headers: { 'X-Assignment-Id': assignmentId, 'If-Match': etag },
    },
  )

export const decideApproval = (
  approvalId: string,
  assignmentId: string,
  etag: string,
  decision: 'approve' | 'return',
  reason: string,
) =>
  request<{ id: string; state: string; tool_id: string }>(
    `/approvals/${encodeURIComponent(approvalId)}/decision`,
    {
      method: 'POST',
      body: { decision, reason: reason.trim() || undefined },
      headers: { 'X-Assignment-Id': assignmentId, 'If-Match': etag },
    },
  )

export type DownloadResult = { blob: Blob; filename: string; sizeBytes: number; sha256: string }

export const openToolLink = (toolId: string, versionId: string) =>
  request<{ https_url: string; opened_at: string; link_open_id: string }>(
    `/tools/${encodeURIComponent(toolId)}/link-opens`,
    {
      method: 'POST',
      body: { version_id: versionId },
    },
  )

export async function downloadTool(toolId: string, versionId: string): Promise<DownloadResult> {
  const version = authVersion
  const grant = await request<ApiDownloadGrant>(`/tools/${encodeURIComponent(toolId)}/downloads`, {
    method: 'POST',
    body: { version_id: versionId },
  })
  assertAuthVersion(version)
  const response = await fetch(apiUrl(grant.content_path), { credentials: 'include' })
  assertAuthVersion(version)
  if (!response.ok) throw parseError(response.status, await response.text())
  const disposition = response.headers.get('content-disposition') || ''
  const match = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(disposition)
  let filename = match ? decodeURIComponent(match[1]) : `${toolId}-${versionId}`
  const blob = await response.blob()
  assertAuthVersion(version)
  const expectedSize = Number(grant.size_bytes)
  if (Number.isFinite(expectedSize) && blob.size !== expectedSize) {
    throw new Error(`文件长度校验失败（期望 ${expectedSize} 字节，实际 ${blob.size} 字节），未交付文件`)
  }
  const expectedSha = String(grant.sha256 || response.headers.get('x-content-sha256') || '').toLowerCase()
  if (!expectedSha) throw new Error('下载响应缺少 SHA-256 摘要，未交付文件')
  if (!globalThis.crypto?.subtle) throw new Error('当前浏览器不支持 SHA-256 校验，未交付文件')
  const digest = await globalThis.crypto.subtle.digest('SHA-256', await blob.arrayBuffer())
  const actualSha = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('')
  if (actualSha !== expectedSha) {
    throw new Error('文件完整性校验失败：SHA-256 不匹配，未交付文件')
  }
  return { blob, filename, sizeBytes: blob.size, sha256: actualSha }
}
