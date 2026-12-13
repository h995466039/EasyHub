export type ApiPersonRef = {
  id: string
  display_name?: string
  name?: string
  avatar_url?: string | null
}

export type ApiDepartment = {
  id: string
  name: string
}

export type ApiToolStats = {
  rating_avg?: number | null
  review_count?: number
  downloads?: number
  downloaders?: number
  link_opens?: number
  favorites?: number
}

export type ApiVersionRef = {
  id: string
  semver: string
  source_type: 'FILE' | 'URL' | string
}

export type ApiToolCard = {
  id: string
  name: string
  kind: string
  icon_key: string
  summary: string
  tags: string[]
  domain?: { id: string; display_name: string } | null
  owner_department?: ApiDepartment | null
  creator?: ApiPersonRef | null
  current_version?: ApiVersionRef | null
  audience_mode?: string
  updated_at?: string
  stats?: ApiToolStats
  my_favorite?: boolean
  actions?: string[]
  status?: string
  pending_version?: ApiVersionRef | null
  returned_reason?: string | null
}

export type ApiMyReview = {
  tool: { id: string; name: string; kind: string; icon_key: string; summary: string }
  score: number
  text: string
  version_id?: string
  updated_at?: string
  etag?: string
}

export type ApiNotice = {
  id: string
  type: string
  text: string
  created_at?: string
  read_at?: string | null
  target?: { type: string; id: string }
}

export type ApiReview = {
  id: string
  author?: ApiPersonRef | null
  version_id?: string
  score: number
  text: string
  updated_at?: string
  etag?: string
}

export type ApiToolDetail = ApiToolCard & {
  maintainer?: ApiPersonRef | null
  instructions?: string
  manifest?: Record<string, string>
  manifest_fields?: string[]
  source_type?: string
  source_url?: string | null
  my_review?: ApiReview | null
  revision?: number
  etag?: string
  audience?: { mode?: string; departments?: ApiDepartment[] }
}

export type ApiPage<T> = {
  items: T[]
  next_cursor?: string | null
  total?: number
}

export type ApiMe = {
  id: string
  display_name: string
  avatar_url?: string | null
  status: string
  job_title?: string
  department?: ApiDepartment | null
  organization?: { id: string; display_name: string; time_zone: string }
  actions?: string[]
}

export type ApiView = {
  assignment_id: string
  role_id: string
  display_name: string
  template_key: string
  scope_kind: string
  scope_id: string
  scope_label: string
  components?: string[]
  actions?: string[]
  etag?: string
}

export type ApiFavoriteResult = { my_favorite: boolean; favorites: number }
export type ApiDownloadGrant = {
  download_id: string
  version_id: string
  content_path: string
  expires_at: string
  size_bytes?: number
  sha256?: string
}
