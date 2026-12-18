import { apiBase, devPerson } from './config'
import type {
  ApiApproval,
  ApiApprovalDetail,
  ApiArtifact,
  ApiDashboardPayload,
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
  ApiRankingResponse,
  ApiReview,
  ApiReviewMutationResult,
  ApiSubmitPreview,
  ApiToolCard,
  ApiToolDetail,
  ApiVersionDetail,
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
export const getMyTools = () => request<ApiPage<ApiToolCard>>('/me/tools?limit=100')
export const getFavorites = () => request<ApiPage<ApiToolCard>>('/me/favorites?limit=100')
export const getMyReviews = () => request<ApiPage<ApiMyReview>>('/me/reviews?limit=100')
export const getNotifications = () =>
  request<ApiPage<ApiNotice> & { unread_count?: number }>('/me/notifications?limit=100')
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

export const getReviews = (toolId: string) =>
  request<ApiPage<ApiReview> & { rating_avg?: number | null; my_review?: ApiReview | null }>(
    `/tools/${encodeURIComponent(toolId)}/reviews`,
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
  options: { direction?: 'provider' | 'consumer'; days?: number; timeZone?: string } = {},
) => {
  const params = new URLSearchParams()
  if (options.direction) params.set('direction', options.direction)
  if (options.days) {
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

export const listDomains = () => request<ApiPage<ApiDomain>>('/domains')
export const getDrafts = () => request<ApiPage<ApiDraftItem>>('/me/drafts?limit=100')
export const getVersion = (versionId: string) =>
  request<ApiVersionDetail>(`/versions/${encodeURIComponent(versionId)}`)

export const createTool = (body: Record<string, unknown>) =>
  request<{ tool_id: string; version_id: string; state: string; revision: number }>('/tools', {
    method: 'POST',
    body,
  })

export const createVersion = (toolId: string, body: Record<string, unknown>) =>
  request<{ tool_id: string; version_id: string; state: string; revision: number }>(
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

export type RankingQuery = {
  entity?: 'tool' | 'person' | 'department'
  metric?: string
  period_mode?: 'current' | 'period'
  domain_id?: string
  department_id?: string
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

export const listApprovals = (assignmentId: string, state = 'OPEN') =>
  request<ApiPage<ApiApproval> & { total?: number }>(`/approvals?state=${encodeURIComponent(state)}&limit=100`, {
    headers: { 'X-Assignment-Id': assignmentId },
  })

export const getApproval = (approvalId: string, assignmentId: string) =>
  request<ApiApprovalDetail>(`/approvals/${encodeURIComponent(approvalId)}`, {
    headers: { 'X-Assignment-Id': assignmentId },
  })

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

export type DownloadResult = { blob: Blob; filename: string }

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
  return { blob, filename }
}
