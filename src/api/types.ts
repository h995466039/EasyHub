export type ApiPersonRef = {
  id: string
  display_name?: string
  name?: string
  avatar_url?: string | null
  department?: ApiDepartment | null
}

export type ApiContext = {
  assignment_id: string
  role_id: string
  display_name: string
  management_name?: string
  scope_kind: string
  scope_id: string
  scope_label: string
  include_descendants?: boolean
  capabilities: string[]
  templates?: string[]
  revision?: number
}

export type ApiAudienceDepartment = {
  id: string
  name: string
  path_label?: string
}

export type ApiAudienceSummary = {
  policy_version: string
  mode: string
  owner_department?: ApiAudienceDepartment | null
  direct_label: string
  inherited_label?: string
  has_inherited_readers?: boolean
  selection_revision?: number
  selected_ids?: string[]
  direct_departments?: ApiAudienceDepartment[]
  inherited_departments?: ApiAudienceDepartment[]
  approval_scope?: { kind: string; id: string; label: string }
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
  audience_summary?: ApiAudienceSummary
  updated_at?: string
  stats?: ApiToolStats
  my_favorite?: boolean
  actions?: string[]
  status?: string
  pending_version?: ApiVersionRef | null
  returned_reason?: string | null
  relations?: string[]
  submissions?: Array<{
    id: string
    semver?: string | null
    name?: string | null
    kind?: string
    state: string
    returned_reason?: string | null
    approval_id?: string | null
    approval_state?: string | null
    submitted_at?: string | null
    updated_at?: string | null
    actions?: string[]
  }>
}

export type ApiMyReview = {
  tool: {
    id: string
    name: string
    kind: string
    icon_key: string
    summary: string
    owner_department?: ApiDepartment | null
    creator?: ApiPersonRef | null
    domain?: { id: string; display_name: string } | null
    audience_mode?: string
  }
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
  my_review_state?: string
  my_review_etag?: string
  review_count: number
  rating_avg?: number | null
}

export type ApiCheckSummary = {
  level: string
  state: string
  checked_at?: string | null
  policy_revision: number
  reason?: string | null
}

export type ApiToolDetail = ApiToolCard & {
  maintainer?: ApiPersonRef | null
  relations?: string[]
  instructions?: string
  manifest?: Record<string, string>
  manifest_fields?: string[]
  source_type?: string
  source_url?: string | null
  artifact?: ApiArtifact | null
  my_review?: ApiReview | null
  my_review_state?: string
  my_review_etag?: string | null
  check_summary?: ApiCheckSummary
  revision?: number
  etag?: string
  audience?: { mode?: string; departments?: ApiDepartment[]; summary?: ApiAudienceSummary }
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
  contexts?: ApiContext[]
  upload_policy?: {
    max_bytes: number
    extensions: string[]
    policy_revision: number
    check_level?: string
    file_policy_revision?: number
  }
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

export type ApiRole = {
  id: string
  code: string
  display_name: string
  management_name?: string
  status: string
  revision: number
  permission_keys?: string[]
  template_keys?: string[]
  affected_assignments?: number
  affected_departments?: number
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
  etag?: string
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
  returned_reason?: string | null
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
  check_level?: string
  policy_revision?: number
  check_reason?: string | null
  check_summary?: ApiCheckSummary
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
  kind?: string | null
  source: { type?: string | null; artifact_id?: string | null; https_url?: string | null }
  manifest?: Record<string, string>
  audience?: { mode?: string; departments?: ApiDepartment[]; summary?: ApiAudienceSummary }
  audience_revision?: number
  artifact?: ApiArtifact | null
  check_summary?: ApiCheckSummary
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
  previous_owner_department?: ApiDepartment | null
  maintainer?: ApiPersonRef | null
  ownership_changed?: boolean
  audience?: { mode?: string; departments?: ApiDepartment[] }
  audience_summary?: ApiAudienceSummary
  approval_scope?: { kind: string; id: string; label: string }
  reviewer_status?: string
  reviewer_candidates?: ApiPersonRef[]
  changes?: Array<{ field: string; label?: string; before?: unknown; after?: unknown }>
  policy_revision?: number
  file_policy_revision?: number
  check_summary?: ApiCheckSummary
  can_submit: boolean
  confirm_required?: boolean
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
  source?: string | null
  sampled_at?: string | null
  definition?: string | null
  deduplication?: string | null
  numerator?: number | null
  denominator?: number | null
  sample_size?: number | null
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
    connected?: boolean
    valid_to?: string | null
    grant_valid_to?: string | null
    expiring_soon?: boolean
    request_count: number | null
    success_rate?: number | null
    p95_ms?: number | null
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
  channels?: {
    channel: string
    request_count: number
    success_rate?: number | null
    p95_ms?: number | null
  }[]
  compare_status?: { data_status: string; reason?: string }
  monitoring?: { status: string; source?: string | null; sampled_at?: string | null }
  employees?: number
  versions?: { id: string; tool_id: string; tool_name: string; semver?: string | null; state: string }[]
  selected_version_id?: string | null
  selected_tool_id?: string | null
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
  direction?: string | null
  rule_version?: string
  scope?: { kind: string; id: string; label: string }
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
  assignment_id?: string
}

export type ApiTransfer = {
  id: string
  tool?: { id: string; name: string; kind: string; status?: string } | null
  from_department?: ApiDepartment | null
  to_department?: ApiDepartment | null
  from_maintainer?: ApiPersonRef | null
  to_maintainer?: ApiPersonRef | null
  created_by?: ApiPersonRef | null
  audience?: { mode?: string; departments?: ApiDepartment[]; summary?: ApiAudienceSummary }
  reason?: string
  state: string
  sender_confirmed?: boolean
  receiver_confirmed?: boolean
  sender_confirmed_at?: string | null
  receiver_confirmed_at?: string | null
  effective_at?: string | null
  returned_reason?: string | null
  returned_at?: string | null
  approval_id?: string | null
  approval_state?: string | null
  actions?: string[]
  revision?: number
  etag?: string
  created_at?: string
}

export type ApiApplication = {
  id: string
  name: string
  purpose?: string
  owner_id: string
  department_id: string
  status: string
  scopes: string[]
  valid_to?: string | null
  revision: number
  etag: string
  created_at?: string | null
  api_key?: string
}

export type ApiApplicationGrant = {
  id: string
  app_id: string
  scopes: string[]
  audience_mode: string
  audience_department_ids: string[]
  valid_to?: string | null
  status: string
  revision: number
  etag: string
  created_at?: string | null
}

export type ApiAppRequest = {
  id: string
  method: string
  path: string
  channel?: string
  status_code: number
  success: boolean
  duration_ms: number
  created_at?: string
}

export type ApiUsageException = {
  id: string
  event_id?: string | null
  execution_id?: string | null
  tool_id: string
  version_id?: string | null
  person_id?: string | null
  app_id?: string | null
  channel?: string
  type: string
  occurred_at: string
  received_at: string
  provider_dept_id?: string | null
  consumer_dept_id?: string | null
  status: string
  source_ref?: string | null
  reason?: string
  scored?: boolean
  resolved_at?: string
  resolved_by?: string
}

export type ApiAudit = {
  id: string
  action: string
  actor_id?: string
  actor_snapshot?: Record<string, unknown>
  assignment_id?: string | null
  scope_kind?: string
  scope_id?: string | null
  object_type: string
  object_id: string
  object_snapshot?: Record<string, unknown>
  before?: Record<string, unknown>
  after?: Record<string, unknown>
  reason?: string | null
  occurred_at: string
  request_id?: string | null
}

export type ApiStatisticsRow = {
  value?: number | null
  numerator?: number | null
  denominator?: number | null
  sample_size?: number | null
  data_status?: string
  reason?: string | null
  department?: { id: string; name: string }
  domain?: { id: string | null; display_name: string }
  tool?: { id: string; name: string; kind: string }
  date?: string
}

export type ApiStatisticsResponse = {
  metric: string
  label: string
  definition: string
  source: string
  deduplication: string
  from?: string
  to?: string
  time_zone?: string
  as_of?: string
  scope?: { kind: string; id: string; label: string }
  direction?: string
  rule_version?: string
  data_status?: string
  value?: number | null
  numerator?: number | null
  denominator?: number | null
  sample_size?: number | null
  reason?: string | null
  rows?: ApiStatisticsRow[]
}

export type ApiAssignment = {
  id: string
  person: ApiPersonRef | null
  role_id: string
  display_name?: string | null
  scope_kind: string
  scope_id: string
  scope_label: string
  include_descendants?: boolean
  valid_from?: string
  valid_to?: string | null
  revoked_at?: string | null
  status?: string
  etag?: string
}

export type ApiApprovalDetail = ApiApproval & {
  assignment_id?: string
  current_version_id?: string | null
  current_version?: {
    id: string
    semver?: string | null
    name?: string
    summary?: string
    published_at?: string | null
  } | null
  changes?: Array<{ field: string; label?: string; before?: unknown; after?: unknown }>
  declaration?: {
    name: string
    kind?: string
    summary: string
    instructions: string
    change_note: string
    semver?: string | null
    manifest?: Record<string, string>
    check_summary?: ApiCheckSummary
    source?: {
      type: string
      https_url?: string | null
      artifact?: {
        id: string
        filename: string
        size_bytes: number
        sha256?: string
        check_state: string
        check_level?: string
        check_summary?: ApiCheckSummary
        policy_revision?: number
        check_reason?: string | null
      } | null
    }
    audience?: { mode?: string; departments?: ApiDepartment[]; summary?: ApiAudienceSummary }
  }
  reviewer?: ApiPersonRef
  review_assignment?: { id: string; role_id?: string; display_name?: string; scope_label: string; scope_kind?: string; scope_id?: string }
  transfer?: {
    id: string
    from_department?: ApiDepartment | null
    to_department?: ApiDepartment | null
    from_department_id?: string
    to_department_id?: string
    from_maintainer?: ApiPersonRef | null
    to_maintainer?: ApiPersonRef | null
    audience?: { mode?: string; departments?: ApiDepartment[]; summary?: ApiAudienceSummary }
    reason?: string
    state?: string
    returned_reason?: string | null
  }
}
