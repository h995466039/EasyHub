import type { Draft, DraftSourceSnapshot, Kind, Manifest } from './model'
import type {
  ApiAudiencePayload,
  ApiDepartment,
  ApiDomain,
  ApiReaderChanges,
  ApiVersionChange,
  ApiVersionDetail,
} from './api/types'

const API_KINDS: Record<Kind, string> = {
  SKILL: 'SKILL',
  MCP: 'MCP',
  小工具: 'UTILITY',
  脚本: 'SCRIPT',
}

const FRONT_KINDS: Record<string, Kind> = {
  SKILL: 'SKILL',
  MCP: 'MCP',
  UTILITY: '小工具',
  SCRIPT: '脚本',
}

export const MANIFEST_KEYS: Record<Kind, string[]> = {
  SKILL: ['client', 'input_example', 'output_example'],
  MCP: ['transport', 'authorization', 'data_scope'],
  小工具: ['platform', 'entrypoint'],
  脚本: ['runtime', 'dependencies', 'change_scope'],
}

export const STEP_NAMES = ['basic', 'source', 'audience'] as const

const KIND_LABELS: Record<string, string> = {
  SKILL: '技能（SKILL）',
  MCP: 'MCP 服务',
  UTILITY: '小工具',
  SCRIPT: '脚本',
}

const AUDIENCE_MODE_LABELS: Record<string, string> = {
  OWNER_ONLY: '本部门直接共享',
  OWNER_TREE: '本部门及下级',
  SELECTED: '指定部门',
  ORG: '全组织',
}

export function kindToApi(kind: Kind): string {
  return API_KINDS[kind] || 'SKILL'
}

export function kindFromApi(kind?: string | null): Kind {
  return FRONT_KINDS[kind || ''] || '小工具'
}

export function stepToApi(step: number): string {
  return STEP_NAMES[Math.max(0, Math.min(2, step))]
}

export function stepFromApi(step?: string | null): number {
  const index = STEP_NAMES.indexOf((step || '') as typeof STEP_NAMES[number])
  return index < 0 ? 0 : index
}

export function manifestToApi(kind: Kind, manifest: Manifest): Record<string, string> {
  const result: Record<string, string> = {
    environment: manifest.environment || '',
    data_access: manifest.access || '',
  }
  MANIFEST_KEYS[kind].forEach((key, index) => {
    result[key] = manifest.fields?.[index] || ''
  })
  return result
}

export function manifestFromApi(kind: Kind, source: Record<string, string> | undefined): Manifest {
  const manifest = source || {}
  return {
    environment: manifest.environment || '',
    access: manifest.data_access || manifest.access || '',
    fields: MANIFEST_KEYS[kind].map(key => manifest[key] || ''),
  }
}

export function versionSourceSnapshot(version: ApiVersionDetail): DraftSourceSnapshot {
  const sourceType = String(version.source?.type || '').toUpperCase()
  if (sourceType === 'URL') {
    return { type: 'URL', url: version.source?.https_url || '', artifactId: '' }
  }
  if (sourceType === 'FILE') {
    return {
      type: 'FILE',
      url: '',
      artifactId: version.source?.artifact_id || version.artifact?.id || '',
    }
  }
  return { type: '', url: '', artifactId: '' }
}

export function draftSourceSnapshot(
  draft: Draft,
  artifactId = draft.api?.artifactId,
): DraftSourceSnapshot {
  if (draft.mode === 'url') {
    const url = (draft.url || '').trim()
    return url
      ? { type: 'URL', url, artifactId: '' }
      : { type: '', url: '', artifactId: '' }
  }
  const uploaded = draft.file?.data === 'pending' ? '' : (artifactId || '')
  return uploaded
    ? { type: 'FILE', url: '', artifactId: uploaded }
    : { type: '', url: '', artifactId: '' }
}

export function sameSourceSnapshot(
  left: DraftSourceSnapshot,
  right: DraftSourceSnapshot,
): boolean {
  return left.type === right.type
    && left.url === right.url
    && left.artifactId === right.artifactId
}

export function usesInheritedSource(draft: Draft, artifactId?: string): boolean {
  const baseline = draft.api?.initialSource
  if (!baseline) return false
  const inherited = Boolean(
    draft.api?.inheritedSource || draft.api?.requiresSourceConfirmation,
  )
  return inherited
    && sameSourceSnapshot(draftSourceSnapshot(draft, artifactId), baseline)
}

export function needsInheritedSourceConfirmation(
  draft: Draft,
  artifactId?: string,
): boolean {
  return usesInheritedSource(draft, artifactId)
    && !draft.sourceConfirmed
    && !draft.api?.sourceConfirmed
}

export function payloadFromDraft(
  draft: Draft,
  context: {
    areaTitle: string
    domains: ApiDomain[]
    departments: ApiDepartment[]
    artifactId?: string
  },
) {
  const kind = kindToApi(draft.kind)
  const domain = context.domains.find(
    item => item.id === draft.area || item.display_name === context.areaTitle,
  )
  const currentSource = draftSourceSnapshot(draft, context.artifactId)
  const baseline = draft.api?.initialSource
  const sourceUnchanged = Boolean(
    baseline && sameSourceSnapshot(currentSource, baseline),
  )
  const inheritedUnchanged = sourceUnchanged && Boolean(
    draft.api?.inheritedSource || draft.api?.requiresSourceConfirmation,
  )
  const targetIds = draft.audience === 'SELECTED'
    ? draft.targets
      .map(target => context.departments.find(dept => dept.id === target || dept.name === target)?.id)
      .filter((id): id is string => Boolean(id))
    : []
  const body: Record<string, unknown> = {
    kind,
    name: draft.name.trim(),
    summary: draft.desc.trim(),
    instructions: draft.instructions.trim(),
    semver: draft.version.trim() || null,
    change_note: (draft.changeNote || '').trim(),
    tags: Array.from(new Set(draft.tags.split(/[\s,，、]+/).filter(Boolean))).slice(0, 5),
    manifest: manifestToApi(draft.kind, draft.manifest),
    step: stepToApi(draft.step),
    domain_id: domain?.id ?? null,
    audience: { mode: draft.audience, department_ids: targetIds },
  }
  if (!baseline || !sourceUnchanged) {
    if (currentSource.type === 'URL') {
      body.source = { type: 'URL', https_url: currentSource.url }
    } else if (currentSource.type === 'FILE' && currentSource.artifactId) {
      body.source = { type: 'FILE', artifact_id: currentSource.artifactId }
    } else {
      body.source = null
    }
  }
  if (
    inheritedUnchanged
    && !draft.api?.sourceConfirmed
    && draft.sourceConfirmed
  ) {
    body.confirm_inherited_source = true
  }
  return body
}

export function draftFromVersion(
  version: ApiVersionDetail,
  uid: number,
  domains: ApiDomain[],
  ownDepartmentName?: string,
  ownDepartmentId?: string,
): Draft {
  const kind = kindFromApi(version.kind || version.tool?.kind)
  const domainName = domains.find(item => item.id === version.domain_id)?.display_name
  const audienceMode = (version.audience?.mode || 'OWNER_ONLY') as Draft['audience']
  const targets = (version.audience?.departments || [])
    .map(dept => dept.id)
    .filter(id => id && id !== ownDepartmentId && (ownDepartmentId ? true : id !== ownDepartmentName))
  const sourceType = version.source?.type || ''
  const mode: Draft['mode'] = sourceType === 'FILE' ? 'file' : 'url'
  const sourceSnapshot = versionSourceSnapshot(version)
  const sourceConfirmed = Boolean(version.source_confirmed)
  const returnedReason = version.returned_reason || undefined
  return {
    id: `api-${version.id}`,
    uid,
    targetId: version.tool_id,
    time: Date.parse(version.updated_at || '') || Date.now(),
    step: stepFromApi(version.step),
    kind,
    name: version.name ?? '',
    version: version.semver || '',
    desc: version.summary ?? '',
    instructions: version.instructions ?? '',
    tags: (version.tags || []).join(' '),
    changeNote: version.change_note ?? '',
    sourceConfirmed,
    area: domainName || '',
    manifest: manifestFromApi(kind, version.manifest),
    mode,
    url: sourceSnapshot.type === 'URL' ? sourceSnapshot.url : '',
    file: sourceSnapshot.type === 'FILE'
      ? {
          kind: 'file',
          name: version.artifact?.filename || (sourceSnapshot.artifactId ? '已上传附件' : ''),
          data: 'uploaded',
        }
      : undefined,
    audience: audienceMode,
    targets,
    reason: returnedReason,
    api: {
      toolId: version.tool_id,
      versionId: version.id,
      revision: version.revision,
      etag: version.etag || `"${version.revision}"`,
      artifactId: sourceSnapshot.artifactId || undefined,
      artifactName: version.artifact?.filename || undefined,
      initialSource: sourceSnapshot,
      inheritedSource: Boolean(version.inherited_source),
      sourceConfirmed,
      requiresSourceConfirmation: Boolean(version.requires_source_confirmation),
      requiresChangeNote: Boolean(version.requires_change_note),
      returnedReason,
    },
  }
}

function asRecord(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {}
}

function textOf(value: unknown): string {
  if (typeof value === 'string') return value.trim()
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  return ''
}

function humanSizeText(value: unknown): string {
  const numeric = typeof value === 'number' ? value : Number(value)
  if (!Number.isFinite(numeric) || numeric < 0) return ''
  const bytes = Math.trunc(numeric)
  let human = `${bytes} 字节`
  if (bytes >= 1024 * 1024) {
    human = `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  } else if (bytes >= 1024) {
    human = `${(bytes / 1024).toFixed(1)} KB`
  }
  return human === `${bytes} 字节` ? human : `${bytes} 字节（${human}）`
}

function checkSummaryText(primary: Record<string, unknown>, artifact: Record<string, unknown>): string {
  const nested = asRecord(primary.check_summary)
  const artifactNested = asRecord(artifact.check_summary)
  const state = textOf(nested.state)
    || textOf(primary.check_state)
    || textOf(artifactNested.state)
    || textOf(artifact.check_state)
  const level = textOf(nested.level)
    || textOf(primary.check_level)
    || textOf(artifactNested.level)
    || textOf(artifact.check_level)
    || 'BASIC'
  if (state === 'PASSED') {
    return level === 'CONTENT' ? '内容检查通过' : '基础格式检查通过，未做内容扫描'
  }
  if (state === 'PENDING') return '检查中'
  if (state === 'FAILED') return '检查未通过'
  if (state === 'TIMEOUT') return '检查超时'
  if (state === 'NOT_CONNECTED') return '尚未接入内容检查'
  return '待检查'
}

export function formatSourceSummary(value: unknown): string {
  if (value === null || value === undefined || value === '') return '未设置来源'
  if (typeof value !== 'object' || Array.isArray(value)) return String(value)
  const source = value as Record<string, unknown>
  const artifact = asRecord(source.artifact)
  const sourceType = textOf(source.type).toUpperCase()
  const url = textOf(source.https_url) || textOf(source.url)
  const filename = textOf(source.filename) || textOf(artifact.filename)
  const artifactId = textOf(source.artifact_id) || textOf(artifact.id)
  if (sourceType === 'URL' || (!sourceType && url)) {
    return url ? `外链：${url}` : '外链：未填写链接'
  }
  if (sourceType === 'FILE' || (!sourceType && (filename || artifactId))) {
    if (!filename) {
      return artifactId ? '文件：未命名附件' : '文件：附件缺失或待上传（待检查）'
    }
    const details: string[] = []
    const sizeBytes = source.size_bytes ?? artifact.size_bytes
    const size = humanSizeText(sizeBytes)
    if (size) details.push(size)
    details.push(checkSummaryText(source, artifact))
    const sha256 = textOf(source.sha256) || textOf(artifact.sha256)
    if (sha256) {
      details.push(
        sha256.length > 12 ? `SHA-256 ${sha256.slice(0, 12)}…` : `SHA-256 ${sha256}`,
      )
    }
    return `文件：${filename}（${details.join('；')}）`
  }
  return '未设置来源'
}

function audienceCount(raw: Record<string, unknown>, outer: Record<string, unknown>): number | undefined {
  for (const candidate of [raw.reader_count, outer.reader_count]) {
    if (typeof candidate === 'number' && Number.isFinite(candidate) && candidate >= 0) {
      return Math.trunc(candidate)
    }
  }
  const direct = Array.isArray(raw.direct_departments)
    ? raw.direct_departments
    : Array.isArray(outer.departments) ? outer.departments : []
  const inherited = Array.isArray(raw.inherited_departments) ? raw.inherited_departments : []
  if (direct.length || inherited.length) return direct.length + inherited.length
  return undefined
}

export function formatAudienceSummary(value: unknown, forceRedacted = false): string {
  if (value === null || value === undefined || value === '') return '未设置共享范围'
  if (typeof value !== 'object' || Array.isArray(value)) return String(value)
  const outer = value as Record<string, unknown>
  const nested = asRecord(outer.summary)
  const raw = Object.keys(nested).length ? nested : outer
  const mode = textOf(raw.mode) || textOf(outer.mode)
  const redacted = forceRedacted || raw.redacted === true || outer.redacted === true
  const genericLabel = AUDIENCE_MODE_LABELS[mode] || mode || '共享范围'
  const count = audienceCount(raw, outer)
  if (redacted) {
    const hasInherited = raw.has_inherited_readers === true
      || Boolean(textOf(raw.inherited_label) || textOf(outer.inherited_label))
      || (Array.isArray(raw.inherited_departments) && raw.inherited_departments.length > 0)
    let label = genericLabel
    if (hasInherited && mode !== 'ORG') label += '；另有上级继承读者'
    if (count !== undefined && count > 0 && mode !== 'ORG' && !label.includes('共 ')) {
      label += `（共 ${count} 个可见部门）`
    }
    return label
  }
  const directItems = Array.isArray(raw.direct_departments)
    ? raw.direct_departments
    : Array.isArray(outer.departments) ? outer.departments : []
  const names = directItems
    .map(item => textOf(asRecord(item).name))
    .filter(Boolean)
  let directLabel = textOf(raw.direct_label) || textOf(outer.direct_label)
  if (!directLabel) {
    directLabel = names.length && mode !== 'ORG' ? names.join('、') : genericLabel
  }
  let label = directLabel
  const inheritedLabel = textOf(raw.inherited_label) || textOf(outer.inherited_label)
  if (inheritedLabel) label += `；${inheritedLabel}`
  if (count !== undefined && count > 0 && mode !== 'ORG' && !label.includes('共 ')) {
    label += `（共 ${count} 个可见部门）`
  }
  return label
}

export function formatDiffValue(value: unknown, field = ''): string {
  if (field === 'source') return formatSourceSummary(value)
  if (field === 'audience') return formatAudienceSummary(value)
  if (field === 'tags') {
    if (!Array.isArray(value)) return textOf(value) || '无'
    const tags = value.map(textOf).filter(Boolean)
    return tags.length ? tags.join('、') : '无'
  }
  if (value === null || value === undefined || value === '') {
    if (field === 'icon_key') return '未设置'
    if (field === 'domain_id') return '未分类'
    return '未填写'
  }
  if (field === 'kind') {
    const kind = String(value)
    return KIND_LABELS[kind] || kind
  }
  if (Array.isArray(value)) {
    const items = value.map(item => formatDiffValue(item)).filter(item => item && item !== '未填写')
    return items.length ? items.join('、') : '无'
  }
  if (typeof value === 'object') {
    const object = value as Record<string, unknown>
    const looksLikeAudience = ['mode', 'direct_label', 'inherited_label', 'direct_departments', 'reader_count']
      .some(key => key in object)
    if (looksLikeAudience) return formatAudienceSummary(value)
    const looksLikeSource = ['type', 'https_url', 'filename', 'artifact_id', 'sha256', 'artifact']
      .some(key => key in object)
    if (looksLikeSource) return formatSourceSummary(value)
    for (const key of ['name', 'display_name', 'label', 'message']) {
      if (textOf(object[key])) return textOf(object[key])
    }
    const values = Object.values(object)
      .map(item => formatDiffValue(item))
      .filter(item => item && item !== '未填写')
    return values.length ? values.join('；') : '业务信息已更新'
  }
  if (typeof value === 'boolean') return value ? '是' : '否'
  return String(value)
}

export function displayVersionChange(
  change: ApiVersionChange,
): { before: string; after: string } {
  const beforeLabel = typeof change.before_label === 'string'
    ? change.before_label.trim()
    : ''
  const afterLabel = typeof change.after_label === 'string'
    ? change.after_label.trim()
    : ''
  return {
    before: beforeLabel || formatDiffValue(change.before, change.field),
    after: afterLabel || formatDiffValue(change.after, change.field),
  }
}

export type ReaderChangesView = {
  redacted: boolean
  listsAvailable: boolean
  added: string[]
  removed: string[]
  retained: string[]
  counts: { added: number; removed: number; retained: number }
  summary: string
}

function countValue(value: unknown, fallback: number): number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0
    ? Math.trunc(value)
    : fallback
}

function readerDisplayName(item: unknown): string {
  const row = asRecord(item)
  return textOf(row.path_label) || textOf(row.name) || '未命名部门'
}

export function readerChangesView(raw?: ApiReaderChanges | null): ReaderChangesView {
  const redacted = raw?.redacted === true
  const complete = Boolean(
    raw
    && Array.isArray(raw.added)
    && Array.isArray(raw.removed)
    && Array.isArray(raw.retained),
  )
  const rawAdded = Array.isArray(raw?.added) ? raw.added : []
  const rawRemoved = Array.isArray(raw?.removed) ? raw.removed : []
  const rawRetained = Array.isArray(raw?.retained) ? raw.retained : []
  const counts = {
    added: countValue(raw?.counts?.added, rawAdded.length),
    removed: countValue(raw?.counts?.removed, rawRemoved.length),
    retained: countValue(raw?.counts?.retained, rawRetained.length),
  }
  const rawSummary = typeof raw?.summary === 'string' ? raw.summary.trim() : ''
  if (redacted) {
    return {
      redacted: true,
      listsAvailable: false,
      added: [],
      removed: [],
      retained: [],
      counts,
      summary: rawSummary || (
        `新增读者 ${counts.added} 个；失去读者 ${counts.removed} 个；`
        + `保留读者 ${counts.retained} 个。受限摘要，具体名单已隐藏。`
      ),
    }
  }
  const listsAvailable = complete
  const added = listsAvailable ? rawAdded.map(readerDisplayName) : []
  const removed = listsAvailable ? rawRemoved.map(readerDisplayName) : []
  const retained = listsAvailable ? rawRetained.map(readerDisplayName) : []
  let summary = rawSummary
  if (!summary && listsAvailable) {
    summary = `新增读者：${added.join('、') || '无'}；失去读者：${removed.join('、') || '无'}；保留读者：${retained.join('、') || '无'}`
  }
  return {
    redacted: false,
    listsAvailable,
    added,
    removed,
    retained,
    counts,
    summary: summary || '暂未提供读者变化明细，请查看共享范围摘要。',
  }
}

export type TransferAudienceSource = {
  audience?: ApiAudiencePayload | null
  current_audience?: ApiAudiencePayload | null
  proposed_audience?: ApiAudiencePayload | null
  reader_changes?: ApiReaderChanges | null
}

export function transferAudienceView(source: TransferAudienceSource): {
  current: string
  proposed: string
  redacted: boolean
  readerChanges: ReaderChangesView
} {
  const readerChanges = readerChangesView(source.reader_changes)
  const redacted = readerChanges.redacted
  const join = (names: string[]) => {
    const unique = Array.from(new Set(names.filter(Boolean)))
    return unique.length ? unique.join('、') : '无可见读者'
  }
  let current = ''
  if (source.current_audience) {
    current = formatAudienceSummary(source.current_audience, redacted)
  } else if (readerChanges.listsAvailable) {
    current = join([...readerChanges.removed, ...readerChanges.retained])
  } else if (redacted) {
    current = '受限摘要，未披露具体共享范围'
  } else {
    current = '未提供当前共享范围'
  }
  let proposed = ''
  if (source.proposed_audience) {
    proposed = formatAudienceSummary(source.proposed_audience, redacted)
  } else if (readerChanges.listsAvailable) {
    proposed = join([...readerChanges.added, ...readerChanges.retained])
  } else if (redacted) {
    proposed = '受限摘要，未披露具体共享范围'
  } else if (source.audience) {
    proposed = formatAudienceSummary(source.audience)
  } else {
    proposed = '未提供拟共享范围'
  }
  return { current, proposed, redacted, readerChanges }
}
