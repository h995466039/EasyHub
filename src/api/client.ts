import { apiBase, devPerson } from './config'
import type {
  ApiDownloadGrant,
  ApiFavoriteResult,
  ApiMe,
  ApiMyReview,
  ApiNotice,
  ApiPage,
  ApiReview,
  ApiToolCard,
  ApiToolDetail,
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
}

const allowDevLogin = import.meta.env.VITE_ALLOW_DEV_LOGIN !== 'false'
export const devLoginAvailable = allowDevLogin

let sessionReady = false
let sessionPromise: Promise<void> | null = null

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
    credentials: 'include',
  })
  const text = await response.text()
  if (!response.ok) throw parseError(response.status, text)
  if (!text) return undefined as T
  return JSON.parse(text) as T
}

export async function loginDev(person = devPerson, accessCode = ''): Promise<void> {
  if (!allowDevLogin) {
    throw new ApiError(401, 'SSO_REQUIRED', '当前环境需要通过公司 SSO 登录。')
  }
  await rawRequest('/auth/dev-login', {
    method: 'POST',
    body: { person_id: person, access_code: accessCode || undefined },
  })
  sessionReady = true
}

export async function logoutSession(): Promise<void> {
  await rawRequest('/auth/logout', { method: 'POST' })
  sessionReady = false
}

export async function ensureSession(): Promise<void> {
  if (sessionReady) return
  if (!sessionPromise) {
    sessionPromise = (async () => {
      await rawRequest<ApiMe>('/me', { retryAuth: false })
      sessionReady = true
    })().finally(() => { sessionPromise = null })
  }
  return sessionPromise
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  await ensureSession()
  try {
    return await rawRequest<T>(path, options)
  } catch (error) {
    if (error instanceof ApiError && error.status === 401 && options.retryAuth !== false) {
      sessionReady = false
      await ensureSession()
      return rawRequest<T>(path, options)
    }
    throw error
  }
}

export const getMe = () => request<ApiMe>('/me')
export const getViews = () => request<ApiPage<ApiView>>('/me/views')
export const getMyTools = () => request<ApiPage<ApiToolCard>>('/me/tools')
export const getFavorites = () => request<ApiPage<ApiToolCard>>('/me/favorites')
export const getMyReviews = () => request<ApiPage<ApiMyReview>>('/me/reviews')
export const getNotifications = () =>
  request<ApiPage<ApiNotice> & { unread_count?: number }>('/me/notifications')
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
  request<ApiReview>(`/tools/${encodeURIComponent(toolId)}/reviews/me`, {
    method: 'PUT',
    body: { version_id: versionId, score, text },
    headers: etag ? { 'If-Match': etag } : undefined,
  })

export const removeReview = (toolId: string, etag: string) =>
  request<void>(`/tools/${encodeURIComponent(toolId)}/reviews/me`, {
    method: 'DELETE',
    headers: { 'If-Match': etag },
  })

export type DownloadResult = { blob: Blob; filename: string }

export async function downloadTool(toolId: string, versionId: string): Promise<DownloadResult> {
  const grant = await request<ApiDownloadGrant>(`/tools/${encodeURIComponent(toolId)}/downloads`, {
    method: 'POST',
    body: { version_id: versionId },
  })
  const response = await fetch(apiUrl(grant.content_path), { credentials: 'include' })
  if (!response.ok) throw parseError(response.status, await response.text())
  const disposition = response.headers.get('content-disposition') || ''
  const match = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(disposition)
  let filename = match ? decodeURIComponent(match[1]) : `${toolId}-${versionId}`
  return { blob: await response.blob(), filename }
}
