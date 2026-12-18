export type ApiPersonRef = {
  id: string
  display_name?: string
  name?: string
  avatar_url?: string | null
}

export type ApiDepartment = {
  id: string
  name: string
  code?: string
  parent_id?: string | null
  path_ids?: string[]
  status?: string
  has_children?: boolean
  revision?: number
  etag?: string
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

export type ApiReviewMutationResult = {
  my_review: ApiReview | null
  review_count: number
  rating_avg?: number | null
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

export type ApiFavoriteResult = { my_favorite: boolean; favorites: number }
export type ApiDownloadGrant = {
  download_id: string
  version_id: string
  content_path: string
  expires_at: string
  size_bytes?: number
  sha256?: string
}

export type ApiView = {
  assignment_id: string
  role_id: string
  display_name: string
  template_key: string
  scope_kind: string
  scope_id: string
  scope_label: string
  include_descendants?: boolean
  components?: string[]
  actions?: string[]
  etag?: string
}

export type ApiDepartmentMember = {
  person: ApiPersonRef
  job_title?: string | null
  membership_id: string
  department?: ApiDepartment | null
  roles?: {
    assignment_id: string
    role_id: string
    display_name: string
    scope_label: string
    scope_kind?: string
  }[]
  valid_from?: string
  valid_to?: string | null
}

export type ApiDomain = {
  id: string
  display_name: string
  normalized_name?: string
  icon_key?: string
  sort_order?: number
  status?: string
}

export type ApiDraftItem = {
  tool_id: string
  version_id: string
  name?: string | null
  kind: string
  step?: string | null
  state: string
  updated_at?: string
  revision: number
  etag?: string
}

export type ApiArtifact = {
  id: string
  filename: string
  size_bytes: number
  sha256: string
  check_state: string
  check_reason?: string | null
}

export type ApiVersionDetail = {
  id: string
  tool_id: string
  state: string
  step?: string | null
  revision: number
  etag: string
  semver?: string | null
  change_note?: string
  source: { type?: string | null; artifact_id?: string | null; https_url?: string | null }
  manifest?: Record<string, string>
  audience?: { mode?: string; departments?: ApiDepartment[] }
  artifact?: ApiArtifact | null
  tool?: { id: string; name: string; kind: string }
  name?: string | null
  summary?: string | null
  instructions?: string | null
  domain_id?: string | null
  tags?: string[]
  icon_key?: string
  returned_reason?: string | null
  updated_at?: string
  submitted_at?: string | null
  published_at?: string | null
}

export type ApiSubmitPreview = {
  preview_id: string
  version_id: string
  revision: number
  expires_at: string
  owner_department?: ApiDepartment | null
  ownership_changed?: boolean
  audience?: { mode?: string; departments?: ApiDepartment[] }
  approval_scope?: { kind: string; id: string; label: string }
  reviewer_status?: string
  can_submit: boolean
  blockers: { code: string; message: string; path: string }[]
}

export type ApiDashboardMetric = {
  key: string
  label: string
  value: number | null
  previous?: number | null
  unit: string
  basis: string
  data_status: string
  reason?: string
}

export type ApiDashboardTask = {
  id: string
  type: string
  title: string
  summary?: string
  target_type?: string
  target_id?: string
  actions?: string[]
}

export type ApiDashboardPayload = {
  from?: string
  to?: string
  time_zone?: string
  as_of?: string
  scope?: { kind: string; id: string; label: string; include_descendants?: boolean }
  direction?: string
  role?: { id: string; display_name: string }
  data_status?: string
  metrics: ApiDashboardMetric[]
  trend: { date: string; value: number; previous_date?: string; previous?: number }[]
  domain_mix: { domain_id?: string; display_name: string; tool_count: number; ratio: number }[]
  tools?: {
    items: {
      tool_id: string
      name: string
      kind: string
      effective_runs: number
      last_used_at?: string
      owner_department?: { id: string; name: string } | null
    }[]
  }
  tasks?: ApiDashboardTask[]
  components?: string[]
  applications?: {
    id: string
    name: string
    status: string
    valid_to?: string | null
    request_count: number
    success_rate?: number | null
  }[]
  department_compare?: {
    department: { id: string; name: string }
    effective_runs: number | null
    active_users: number | null
    contribution: number | null
    per_capita: number | null
    sample_size: number | null
    denominator: number | null
    data_status: string
  }[]
}

export type ApiRankingTool = {
  id: string
  name: string
  kind: string
  icon_key?: string
  summary?: string
  domain?: { id: string; display_name: string } | null
  owner_department?: { id: string; name: string } | null
  review_count?: number
  active_users?: number
}

export type ApiRankingEntry = {
  rank?: number | null
  value?: number | string | null
  metric?: string
  tool?: ApiRankingTool
  person?: ApiPersonRef
  department?: { id: string; name: string }
  tool_count?: number
  review_count?: number
  active_users?: number
  sample_size?: number | null
  denominator?: number | null
  data_status?: string
}

export type ApiRankingResponse = ApiPage<ApiRankingEntry> & {
  entity: 'tool' | 'person' | 'department'
  metric: string
  from?: string | null
  to?: string | null
  time_zone?: string
  as_of?: string
  data_status?: string
  definition?: string | { label?: string; definition?: string; text?: string } | null
}

export type ApiApproval = {
  id: string
  subject_type: string
  tool_id: string
  tool?: { id: string; name: string; kind: string } | null
  version_id?: string | null
  version?: { id: string; semver: string; state: string } | null
  submitted_by?: ApiPersonRef | null
  submitted_at?: string
  scope?: { kind: string; id: string; label: string }
  state: string
  reason?: string | null
  actions?: string[]
  etag?: string
}

export type ApiApprovalDetail = ApiApproval & {
  declaration?: {
    name: string
    summary: string
    instructions: string
    change_note: string
    semver?: string | null
    manifest?: Record<string, string>
    source?: {
      type: string
      https_url?: string | null
      artifact?: { id: string; filename: string; size_bytes: number; check_state: string } | null
    }
    audience?: { mode?: string; departments?: ApiDepartment[] }
  }
  reviewer?: ApiPersonRef
  review_assignment?: { id: string; scope_label: string }
  transfer?: {
    id: string
    from_department_id?: string
    to_department_id?: string
    to_maintainer?: ApiPersonRef | null
    audience?: { mode?: string; departments?: ApiDepartment[] }
    reason?: string
  }
}
