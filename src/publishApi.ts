import type { Draft, Kind, Manifest } from './model'
import type { ApiDepartment, ApiDomain, ApiVersionDetail } from './api/types'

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
    item => item.display_name === context.areaTitle || item.id === draft.area,
  )
  let source: Record<string, unknown> | undefined
  if (draft.mode === 'url') {
    if (draft.url.trim()) source = { type: 'URL', https_url: draft.url.trim() }
  } else if (context.artifactId) {
    source = { type: 'FILE', artifact_id: context.artifactId }
  }
  const targetIds = draft.audience === 'SELECTED'
    ? draft.targets
      .map(name => context.departments.find(dept => dept.name === name)?.id)
      .filter((id): id is string => Boolean(id))
    : []
  const body: Record<string, unknown> = {
    kind,
    tags: Array.from(new Set(draft.tags.split(/[\s,，、]+/).filter(Boolean))).slice(0, 5),
    manifest: manifestToApi(draft.kind, draft.manifest),
    step: stepToApi(draft.step),
  }
  if (draft.name.trim()) body.name = draft.name.trim()
  if (draft.desc.trim()) body.summary = draft.desc.trim()
  if (draft.instructions.trim()) body.instructions = draft.instructions.trim()
  if (draft.version.trim()) body.semver = draft.version.trim()
  if (domain) body.domain_id = domain.id
  if (source) body.source = source
  if (draft.audience !== 'SELECTED' || targetIds.length) {
    body.audience = { mode: draft.audience, department_ids: targetIds }
  }
  return body
}

export function draftFromVersion(
  version: ApiVersionDetail,
  uid: number,
  domains: ApiDomain[],
  ownDepartmentName?: string,
): Draft {
  const kind = kindFromApi(version.tool?.kind)
  const domainName = domains.find(item => item.id === version.domain_id)?.display_name
  const audienceMode = (version.audience?.mode || 'OWNER_ONLY') as Draft['audience']
  const targets = (version.audience?.departments || [])
    .map(dept => dept.name)
    .filter(name => name && name !== ownDepartmentName)
  const sourceType = version.source?.type || ''
  const mode: Draft['mode'] = sourceType === 'FILE' ? 'file' : 'url'
  return {
    id: `api-${version.id}`,
    uid,
    targetId: version.tool_id,
    time: Date.parse(version.updated_at || '') || Date.now(),
    step: stepFromApi(version.step),
    kind,
    name: version.name || version.tool?.name || '',
    version: version.semver || '',
    desc: version.summary || '',
    instructions: version.instructions || '',
    tags: (version.tags || []).join(' '),
    area: domainName || '综合办公',
    manifest: manifestFromApi(kind, version.manifest),
    mode,
    url: sourceType === 'URL' ? (version.source?.https_url || '') : '',
    file: sourceType === 'FILE'
      ? {
          kind: 'file',
          name: version.artifact?.filename || '已上传附件',
          data: 'uploaded',
        }
      : undefined,
    audience: audienceMode,
    targets,
    api: {
      toolId: version.tool_id,
      versionId: version.id,
      revision: version.revision,
      etag: version.etag || `"${version.revision}"`,
      artifactId: version.source?.artifact_id || version.artifact?.id || undefined,
      artifactName: version.artifact?.filename || undefined,
    },
  }
}
