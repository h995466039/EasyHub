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
  inheritance_policy?: string
  mode: string
  owner_department?: ApiAudienceDepartment | null
  direct_label: string
  inherited_label?: string
  has_inherited_readers?: boolean
  selection_revision?: number
  selected_ids?: string[]
  reader_count?: number
  redacted?: boolean
  direct_departments?: ApiAudienceDepartment[]
  inherited_departments?: ApiAudienceDepartment[]
  approval_scope?: { kind: string; id: string; label: string }
}

export type ApiAudiencePayload = {
  mode?: string
  departments?: ApiDepartment[]
  summary?: ApiAudienceSummary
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

export type ApiReviewListResult = ApiPage<ApiReview> & {
  rating_avg?: number | null
  my_review?: ApiReview | null
  my_review_state?: string
  my_review_etag?: string | null
  my_review_any_version?: ApiReview | null
  my_review_tool_state?: string
  my_review_tool_etag?: string | null
  my_review_tool_version_id?: string | null
  version_id?: string | null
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
  organization?: { id: string; display_name: string; time_zone: string; score_rule_version?: string }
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
  source_confirmed?: boolean
  inherited_source?: boolean
  requires_source_confirmation?: boolean
  requires_change_note?: boolean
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
  available?: boolean
  unavailable_reason?: string | null
  actions?: string[]
}

export type ApiVersionListItem = ApiVersionDetail & {
  change_note?: string
  source_type?: string | null
  source_url?: string | null
  compatibility?: string | null
  size_bytes?: number | null
  sha256?: string | null
  distributable?: boolean
  domain_id?: string | null
  tags?: string[]
  icon_key?: string | null
  actions?: string[]
}

export type ApiVersionCreateResult = {
  tool_id: string
  version_id: string
  state: string
  revision: number
  draft_step?: string
  source_inherited?: boolean
  requires_source_confirmation?: boolean
  inherited_fields?: string[]
}

export type ApiRelistResult = {
  approval_id: string
  state: string
  tool_id: string
  tool_status?: string
  approval_scope?: { kind: string; id: string; label: string }
  reason?: string
  etag?: string
}

export type ApiTransferPreview = {
  preview_id: string
  tool_id: string
  revision?: number
  expires_at?: string
  from_department?: ApiDepartment | null
  to_department?: ApiDepartment | null
  from_maintainer?: ApiPersonRef | null
  to_maintainer?: ApiPersonRef | null
  current_audience?: { mode?: string; departments?: ApiDepartment[]; summary?: ApiAudienceSummary } | null
  proposed_audience?: { mode?: string; departments?: ApiDepartment[]; summary?: ApiAudienceSummary } | null
  reader_changes?: ApiReaderChanges | null
  approval_scope?: { kind: string; id: string; label: string } | null
  blockers?: Array<{ code?: string; message?: string; path?: string } | string>
  can_submit?: boolean
  policy_version?: string
}

export type ApiReaderChange = {
  id: string
  name: string
  path_label?: string
  visibility?: string
}

export type ApiReaderChanges = {
  redacted?: boolean
  added?: ApiReaderChange[]
  removed?: ApiReaderChange[]
  retained?: ApiReaderChange[]
  counts?: { added?: number; removed?: number; retained?: number }
  policy_version?: string
  summary?: string
}

export type ApiVersionChange = {
  field: string
  label?: string
  before?: unknown
  after?: unknown
  before_label?: string
  after_label?: string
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
  changes?: ApiVersionChange[]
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
  drill_target?: ApiMetricDrillTarget
}

export type ApiMetricDrillTarget = {
  view: 'statistics' | 'me_contributions' | string
  metric?: string
  group_by?: string
  direction?: string
  section?: string
  filters?: Record<string, string | number | boolean | null | undefined>
  from?: string
  to?: string
  time_zone?: string
  period_mode?: string
}

export type ApiPopulation = {
  key?: string
  label?: string
  value?: number | null
  sample_size?: number | null
  denominator?: number | null
  data_status?: string
  reason?: string | null
}

export type ApiTrendMeta = {
  key: string
  label: string
  unit: string
  basis: string
  definition?: string | null
  source?: string | null
  deduplication?: string | null
}

export type ApiDashboardAdoptionRow = {
  version_id: string
  tool_id: string
  tool_name: string
  semver?: string | null
  state: string
  published_at?: string | null
  is_current?: boolean
  source_type?: string | null
  effective_runs?: number | null
  active_users?: number | null
  downloads?: number | null
  downloaders?: number | null
  link_opens?: number | null
  review_count?: number | null
  rating_avg?: number | null
  usage_connected?: boolean
  data_status?: string
  reason?: string | null
}

export type ApiDashboardAdoption = {
  scope?: string
  rows?: ApiDashboardAdoptionRow[]
  data_status?: string
  reason?: string | null
  summary?: {
    total_versions?: number
    connected_versions?: number
    not_connected_versions?: number
  }
}

export type ApiDashboardOutcome = {
  performance?: {
    scope?: string
    downloads?: number | null
    downloaders?: number | null
    link_opens?: number | null
    effective_runs?: number | null
    active_users?: number | null
    value?: number | null
    review_count?: number | null
    rating_avg?: number | null
    current_value?: number | null
    usage_connected?: boolean
    data_status?: string
    reason?: string | null
  }
  tool_contribution?: {
    scope?: string
    basis?: string
    value?: number | null
    current_value?: number | null
    current_basis?: string
    current_scope?: string
    current_metric?: string
    current_data_status?: string
    current_reason?: string | null
    listed_tool_count?: number
    data_status?: string
    reason?: string | null
  }
  personal_contribution?: {
    scope?: string
    basis?: string
    value?: number | null
    current_value?: number | null
    data_status?: string
    reason?: string | null
  }
  adoption?: ApiDashboardAdoption
  current_value?: number | null
  data_status?: string
  reason?: string | null
}

export type ApiDashboardFeedback = {
  id?: string
  tool_id?: string
  tool_name?: string
  version_id?: string | null
  version_semver?: string | null
  score?: number | null
  text?: string | null
  reason?: string | null
  created_at?: string | null
  updated_at?: string | null
  author?: ApiPersonRef | null
  maintainer?: ApiPersonRef | null
  can_manage?: boolean
  read_only?: boolean
  history?: ApiDashboardFeedbackHistory[]
  data_status?: string
}

export type ApiDashboardFeedbackHistory = {
  id?: string
  review_id?: string
  tool_id?: string
  tool_name?: string
  version_id?: string | null
  score?: number | null
  text?: string | null
  state?: string
  created_at?: string | null
}

export type ApiDashboardFlowRow = {
  provider_department?: { id: string; name: string } | null
  consumer_department?: { id: string; name: string } | null
  value?: number | null
  active_users?: number | null
  data_status?: string
  reason?: string | null
  cross_department?: boolean
  cross_label?: string
  sample_size?: number | null
}

export type ApiDashboardMaintenanceRow = {
  tool_id?: string
  name?: string | null
  owner_id?: string | null
  owner_department?: { id: string; name: string } | null
  status?: string
  maintainer?: ApiPersonRef | null
  pending_transfer?: boolean
  actions?: string[]
  data_status?: string
  reason?: string | null
}

export type ApiDashboardTransferRow = {
  id: string
  tool_id?: string | null
  tool_name?: string | null
  state: string
  from_department?: { id: string; name: string } | null
  to_department?: { id: string; name: string } | null
  from_maintainer?: ApiPersonRef | null
  to_maintainer?: ApiPersonRef | null
  created_at?: string | null
  actions?: string[]
}

export type ApiRecentTool = {
  tool: ApiToolCard
  kind?: 'used' | 'acquired' | string
  last_used_at?: string | null
  acquired_at?: string | null
  last_acquired_at?: string | null
  effective_runs?: number | null
  acquired_count?: number
  recent_source?: string
}

export type ApiContributionItem = {
  id: string
  tool_id?: string | null
  tool?: { id: string; name: string } | null
  reason?: string | null
  label?: string | null
  delta?: number | null
  value?: number | null
  net?: number | null
  occurred_at?: string | null
  rule_version?: string | null
  reversal_of?: string | null
  breakdown?: Array<{ reason?: string; delta?: number | null; value?: number | null }>
}

export type ApiContributionResponse = ApiPage<ApiContributionItem> & {
  value?: number | null
  net?: number | null
  breakdown?:
    | Array<{ reason?: string; label?: string; delta?: number | null; value?: number | null }>
    | Record<string, number>
  from?: string | null
  to?: string | null
  data_status?: string
  reason?: string | null
  scope?: string
  rule_version?: string
}

export type ApiScoreRuleItem = {
  reason: string
  label: string
  delta: number
  dedupe?: string
  reversal?: string
}

export type ApiScoreRule = {
  version: string
  effective_from?: string | null
  items: ApiScoreRuleItem[]
  text?: string | null
  time_zone?: string
}

export type ApiDashboardTask = {
  id: string
  type: string
  title: string
  summary?: string
  target_type?: string
  target_id?: string
  tool_id?: string | null
  actions?: string[]
  reviewer_status?: string
  responsible_scope?: string
  responsible_group?: string
  responsible_department?: { id: string; name: string } | null
  owner_department?: { id: string; name: string } | null
  reason?: string | null
  read_only?: boolean
  state?: string
  approval_id?: string | null
  approval_state?: string | null
  due_at?: string | null
  overdue?: boolean | null
  deadline_status?: 'OVERDUE' | 'OPEN' | 'NO_DEADLINE' | string
  status_groups?: string[]
  status_group?: string
  missing_maintainer?: boolean
  pending_transfer?: boolean
  transfer_id?: string | null
}

export type ApiDashboardPayload = {
  from?: string
  to?: string
  time_zone?: string
  as_of?: string
  scope?: { kind: string; id: string; label: string; include_descendants?: boolean }
  direction?: string
  period_mode?: 'current' | 'period' | 'natural_week' | 'natural_month' | 'natural_quarter' | 'natural_year' | 'custom' | string
  trend_metric?: string
  trend_meta?: ApiTrendMeta | null
  trend_metric_options?: ApiTrendMeta[]
  population?: ApiPopulation | string | null
  breakdown_status?: 'complete' | 'partial' | 'suppressed' | string
  primary_metric_keys?: string[]
  role?: { id: string; display_name: string }
  data_status?: string
  metrics: ApiDashboardMetric[]
  trend: { date: string; value: number | null; previous_date?: string; previous?: number | null; data_status?: string; reason?: string | null }[]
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
    purpose?: string
    department?: { id: string; name: string } | null
    department_id?: string
    status: string
    connected?: boolean
    connected_reason?: string | null
    has_active_grant?: boolean
    grant_count?: number
    scopes?: string[]
    valid_to?: string | null
    grant_valid_to?: string | null
    effective_valid_to?: string | null
    expired?: boolean
    expiring_soon?: boolean
    expiry_status?: string
    request_count: number | null
    success_rate?: number | null
    p95_ms?: number | null
    channels?: ApiDashboardChannel[]
    data_status?: string
    failure_count?: number | null
    failure_summary?: { reason: string; count: number }[]
    recent_failures?: ApiDashboardFailure[]
    renewal_hint?: string | null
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
  channels?: ApiDashboardChannel[]
  applications_total?: number
  application_filters?: {
    app_id?: string | null
    application_status?: string | null
    expiry?: string
    channel?: string | null
    result?: string | null
  }
  compare_status?: { data_status: string; reason?: string }
  monitoring?: {
    status: string
    source?: string | null
    sampled_at?: string | null
    sources?: ApiDashboardPlatformSource[]
  }
  platform?: {
    audit_access?: boolean
    can_resolve_exceptions?: boolean
    pending_exceptions?: number
    pending_conflicts?: number
    sampled_at?: string | null
    sources?: ApiDashboardPlatformSource[]
    distribution_anomalies?: {
      count?: number | null
      data_status?: string
      reason?: string | null
      sampled_at?: string | null
      source?: string
      covered_channels?: string[]
      uncovered_channels?: string[]
      window_from?: string
      window_to?: string
    }
  }
  operations?: {
    pending_approvals?: number
    unassigned_approvals?: number
    pending_transfers?: number
    returned_versions?: number
    missing_maintainers?: number
    overdue_known?: boolean
    overdue_count?: number | null
    deadline_tracking?: {
      total?: number
      with_deadline?: number
      without_deadline?: number
      overdue?: number | null
      data_status?: string
      reason?: string | null
    }
    missing_maintainer_data?: {
      count?: number
      has_directory_read?: boolean
      data_status?: string
      detail_status?: string
      breakdown_status?: string
      reason?: string | null
      source?: string
    }
    filters?: {
      status?: string
      ops_status?: string
      deadline?: string
      applied_to_tasks?: boolean
    }
    filters_applied_to_tasks?: boolean
    total_tasks?: number
    filtered_tasks?: number
  }
  employees?: number
  versions?: { id: string; tool_id: string; tool_name: string; version_name?: string; semver?: string | null; state: string }[]
  selected_version_id?: string | null
  selected_tool_id?: string | null
  outcome?: ApiDashboardOutcome
  feedback?: {
    items: ApiDashboardFeedback[]
    received?: ApiDashboardFeedback[]
    sent?: ApiDashboardFeedback[]
    history?: ApiDashboardFeedbackHistory[]
    total?: number
    received_total?: number
    sent_total?: number
  }
  flow?: {
    rows?: ApiDashboardFlowRow[]
    value?: number | null
    active_users?: number | null
    data_status?: string
    reason?: string | null
    breakdown_status?: 'complete' | 'partial' | 'suppressed' | string
    direction?: string
    label?: string
    cross_department_only?: boolean
  }
  maintenance?: {
    count?: number
    items?: ApiDashboardMaintenanceRow[]
    pending_transfers?: number
    pending_transfer_items?: ApiDashboardTransferRow[]
    has_directory_read?: boolean
    data_status?: string
    reason?: string | null
    breakdown_status?: 'complete' | 'partial' | 'suppressed' | string
  }
  recent_tools?: ApiRecentTool[]
}

export type ApiDashboardChannel = {
  channel: string
  request_count: number
  success_rate?: number | null
  p95_ms?: number | null
  failure_count?: number
  data_status?: string
}

export type ApiDashboardFailure = {
  id: string
  method: string
  path: string
  channel: string
  status_code: number
  reason: string
  duration_ms?: number
  created_at?: string | null
}

export type ApiDashboardPlatformSource = {
  key: string
  label: string
  status: string
  value?: number | null
  reason?: string | null
  sampled_at?: string | null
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
  population?: ApiPopulation | string | null
  period_mode?: string
  trend_metric?: string
  trend_meta?: ApiTrendMeta | null
  breakdown_status?: 'complete' | 'partial' | 'suppressed' | string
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
  audience?: ApiAudiencePayload
  audience_summary?: ApiAudienceSummary
  current_audience?: ApiAudiencePayload | null
  proposed_audience?: ApiAudiencePayload | null
  reader_changes?: ApiReaderChanges | null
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
  delegation_mode?: string
  valid_to?: string | null
  status: string
  revision: number
  etag: string
  created_at?: string | null
}

export type ApiApplicationGrantRequest = {
  id: string
  app_id: string
  requester_id: string
  scopes: string[]
  audience_mode: string
  audience_department_ids: string[]
  delegation_mode: string
  valid_to?: string | null
  purpose?: string
  state: 'PENDING' | 'APPROVED' | 'RETURNED' | string
  revision: number
  etag: string
  supersedes_id?: string | null
  grant_id?: string | null
  recipient?: {
    kind: string
    label: string
    available: boolean
    candidate_count: number
  }
  decided_by?: string | null
  decided_assignment_id?: string | null
  decided_at?: string | null
  decision_reason?: string | null
  created_at?: string | null
}

export type ApiApplicationGrantApproval = ApiApplicationGrant & {
  application_status: string
  application_revision: number
  application_etag: string
  credential_delivery?: string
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

export type ApiUsageConflict = {
  id: string
  event_id?: string | null
  execution_id?: string | null
  tool_id: string
  version_id?: string | null
  person_id?: string | null
  app_id?: string | null
  channel?: string | null
  type: string
  occurred_at: string
  existing_fact_id?: string | null
  status: string
  reason?: string
  resolved_at?: string | null
  resolved_by?: string | null
  resolution_reason?: string | null
}

export type ApiUsageExceptionPage = ApiPage<ApiUsageException> & {
  total?: number
  conflicts?: ApiUsageConflict[]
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
  provider_department?: { id: string; name: string } | null
  consumer_department?: { id: string; name: string } | null
  cross_department?: boolean
  cross_label?: string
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
  population?: ApiPopulation | string | null
  period_mode?: string
  trend_metric?: string
  trend_meta?: ApiTrendMeta | null
  breakdown_status?: string
  flow_only?: boolean
  flow_note?: string | null
  data_status?: string
  value?: number | null
  numerator?: number | null
  denominator?: number | null
  sample_size?: number | null
  reason?: string | null
  rows?: ApiStatisticsRow[]
}

export type ApiStatisticsPreset = {
  assignmentId?: string
  metric?: string
  direction?: string
  time_zone?: string
  periodPreset?: string
  from?: string
  to?: string
  groupBy?: string
  departmentId?: string
  toolId?: string
  versionId?: string
  domainId?: string
  flowOnly?: boolean
  nonce: number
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
  changes?: ApiVersionChange[]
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
    audience?: ApiAudiencePayload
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
    audience?: ApiAudiencePayload
    audience_summary?: ApiAudienceSummary
    current_audience?: ApiAudiencePayload | null
    proposed_audience?: ApiAudiencePayload | null
    reader_changes?: ApiReaderChanges | null
    reason?: string
    state?: string
    returned_reason?: string | null
  }
}
