import test from 'node:test'
import assert from 'node:assert/strict'
import {
  displayVersionChange,
  draftFromVersion,
  formatAudienceSummary,
  formatDiffValue,
  needsInheritedSourceConfirmation,
  payloadFromDraft,
  readerChangesView,
  transferAudienceView,
} from '../src/publishApi.ts'

const domains = [
  { id: 'domain_data', display_name: '数据处理' },
  { id: 'domain_ops', display_name: '监控调度' },
]
const departments = [
  { id: 'dep_dev', name: '路由器维护部' },
  { id: 'dep_ops', name: '维护系统部' },
  { id: 'dep_fin', name: 'DCN园区维护部' },
]
const context = {
  areaTitle: '数据处理',
  domains,
  departments,
  artifactId: 'art_v11',
}

function versionDetail(overrides = {}) {
  return {
    id: 'v_11',
    tool_id: 't_sheet',
    state: 'DRAFT',
    step: 'source',
    revision: 2,
    etag: '"2"',
    semver: '1.1.0',
    change_note: '',
    kind: 'UTILITY',
    source: {
      type: 'URL',
      artifact_id: null,
      https_url: 'https://example.org/tool',
    },
    manifest: {
      environment: 'Windows 11',
      data_access: '只读所选文件',
      platform: 'Windows',
      entrypoint: '打开工具',
    },
    audience: {
      mode: 'SELECTED',
      departments: [
        { id: 'dep_dev', name: '路由器维护部' },
        { id: 'dep_ops', name: '维护系统部' },
      ],
    },
    name: '表格合并助手',
    summary: '合并表格',
    instructions: '选择文件后合并',
    domain_id: 'domain_data',
    tags: ['表格'],
    icon_key: 'excel',
    source_confirmed: false,
    inherited_source: true,
    requires_source_confirmation: true,
    requires_change_note: true,
    returned_reason: '请补充本次更新说明',
    updated_at: '2026-12-20T08:00:00Z',
    ...overrides,
  }
}

test('草稿恢复保留实际步骤、更新说明、继承来源与退回原因', () => {
  const draft = draftFromVersion(
    versionDetail({ change_note: '调整表头识别' }),
    7,
    domains,
    '路由器维护部',
    'dep_dev',
  )
  assert.equal(draft.step, 1)
  assert.equal(draft.changeNote, '调整表头识别')
  assert.equal(draft.sourceConfirmed, false)
  assert.equal(draft.reason, '请补充本次更新说明')
  assert.deepEqual(draft.targets, ['dep_ops'])
  assert.deepEqual(draft.api?.initialSource, {
    type: 'URL',
    url: 'https://example.org/tool',
    artifactId: '',
  })
  assert.equal(draft.api?.inheritedSource, true)
  assert.equal(draft.api?.requiresSourceConfirmation, true)
  assert.equal(draft.api?.requiresChangeNote, true)
  assert.equal(draft.api?.returnedReason, '请补充本次更新说明')
  assert.equal(needsInheritedSourceConfirmation(draft), true)
})

test('后续版本未改继承来源时不发送 source，显式勾选后才确认沿用', () => {
  const draft = draftFromVersion(
    versionDetail(),
    7,
    domains,
    '路由器维护部',
    'dep_dev',
  )
  const pending = payloadFromDraft(draft, context)
  assert.equal(Object.hasOwn(pending, 'source'), false)
  assert.equal(Object.hasOwn(pending, 'confirm_inherited_source'), false)
  assert.equal(pending.change_note, '')
  assert.equal(pending.step, 'source')

  const confirmed = payloadFromDraft(
    { ...draft, changeNote: '  修改合并逻辑  ', sourceConfirmed: true },
    context,
  )
  assert.equal(Object.hasOwn(confirmed, 'source'), false)
  assert.equal(confirmed.confirm_inherited_source, true)
  assert.equal(confirmed.change_note, '修改合并逻辑')
  assert.equal(
    needsInheritedSourceConfirmation({ ...draft, sourceConfirmed: true }),
    false,
  )
})

test('更换外链或附件时直接提交新来源，不依赖继承确认', () => {
  const draft = draftFromVersion(
    versionDetail(),
    7,
    domains,
    '路由器维护部',
    'dep_dev',
  )
  const urlChanged = payloadFromDraft(
    { ...draft, url: 'https://example.org/tool-v2', changeNote: '换链接' },
    context,
  )
  assert.deepEqual(urlChanged.source, {
    type: 'URL',
    https_url: 'https://example.org/tool-v2',
  })
  assert.equal(Object.hasOwn(urlChanged, 'confirm_inherited_source'), false)
  assert.equal(
    needsInheritedSourceConfirmation({ ...draft, url: 'https://example.org/tool-v2' }),
    false,
  )

  const fileChanged = payloadFromDraft(
    {
      ...draft,
      mode: 'file',
      url: '',
      file: { kind: 'file', name: 'tool-v2.zip', data: 'uploaded' },
      changeNote: '替换附件',
    },
    context,
  )
  assert.deepEqual(fileChanged.source, {
    type: 'FILE',
    artifact_id: 'art_v11',
  })
  assert.equal(Object.hasOwn(fileChanged, 'confirm_inherited_source'), false)
})

test('版本差异优先使用后端业务标签，缺失时也不输出原始 JSON', () => {
  assert.deepEqual(
    displayVersionChange({
      field: 'source',
      before: { type: 'URL', https_url: 'https://example.org/old' },
      after: { type: 'URL', https_url: 'https://example.org/new' },
      before_label: '外链：https://example.org/old',
      after_label: '外链：https://example.org/new',
    }),
    {
      before: '外链：https://example.org/old',
      after: '外链：https://example.org/new',
    },
  )

  const source = displayVersionChange({
    field: 'source',
    before: {
      type: 'FILE',
      filename: '表格合并助手.zip',
      size_bytes: 1024,
      sha256: 'a'.repeat(64),
      check_level: 'BASIC',
      check_state: 'PASSED',
      check_summary: { level: 'BASIC', state: 'PASSED' },
    },
    after: { type: 'URL', https_url: 'https://example.org/tool' },
  })
  assert.match(source.before, /表格合并助手\.zip/)
  assert.match(source.before, /1\.0 KB/)
  assert.match(source.before, /基础格式检查通过，未做内容扫描/)
  assert.match(source.before, /SHA-256/)
  assert.match(source.after, /外链：https:\/\/example\.org\/tool/)
  assert.doesNotMatch(`${source.before}${source.after}`, /[{}]/)

  const audience = displayVersionChange({
    field: 'audience',
    before: {
      mode: 'SELECTED',
      direct_label: '路由器维护部、维护系统部',
      inherited_label: '',
      reader_count: 2,
    },
    after: {
      mode: 'OWNER_ONLY',
      direct_label: '本部门直接共享',
      inherited_label: '上级成员也可见：总部',
      reader_count: 2,
    },
  })
  assert.match(audience.before, /路由器维护部、维护系统部/)
  assert.match(audience.after, /本部门直接共享/)
  assert.match(audience.after, /上级成员也可见：总部/)
  assert.doesNotMatch(`${audience.before}${audience.after}`, /[{}]/)

  assert.deepEqual(
    displayVersionChange({
      field: 'owner_department',
      before: { id: 'dep_dev', name: '路由器维护部' },
      after: { id: 'dep_ops', name: '维护系统部' },
    }),
    { before: '路由器维护部', after: '维护系统部' },
  )
  assert.equal(formatDiffValue({ unknown_key: '内部值' }, 'other'), '内部值')
  assert.doesNotMatch(formatDiffValue({ a: { b: 1 }, c: '值' }), /[{}]/)
})

test('受限受众摘要即使收到部门数组也不泄露具体名称', () => {
  const label = formatAudienceSummary({
    mode: 'SELECTED',
    departments: [{ id: 'dep_fin', name: 'DCN园区维护部' }],
    summary: {
      mode: 'SELECTED',
      direct_label: 'DCN园区维护部',
      inherited_label: '',
      reader_count: 1,
      redacted: true,
    },
  })
  assert.equal(label, '指定部门（共 1 个可见部门）')
  assert.doesNotMatch(label, /DCN/)

  const forced = formatAudienceSummary(
    {
      mode: 'SELECTED',
      departments: [{ id: 'dep_fin', name: 'DCN园区维护部' }],
      summary: {
        mode: 'SELECTED',
        direct_label: 'DCN园区维护部',
        reader_count: 1,
      },
    },
    true,
  )
  assert.equal(forced, '指定部门（共 1 个可见部门）')
})

test('读者变化在脱敏时只返回摘要与计数，完整时展示名单', () => {
  const redacted = readerChangesView({
    redacted: true,
    added: [{ id: 'dep_fin', name: 'DCN园区维护部' }],
    removed: [],
    retained: [
      { id: 'dep_dev', name: '路由器维护部' },
      { id: 'dep_ops', name: '维护系统部' },
    ],
    counts: { added: 1, removed: 0, retained: 2 },
    summary: '新增读者 1 个；失去读者 0 个；保留读者 2 个。具体名单已隐藏。',
  })
  assert.equal(redacted.redacted, true)
  assert.equal(redacted.listsAvailable, false)
  assert.deepEqual(redacted.added, [])
  assert.deepEqual(redacted.removed, [])
  assert.deepEqual(redacted.retained, [])
  assert.deepEqual(redacted.counts, { added: 1, removed: 0, retained: 2 })
  assert.doesNotMatch(JSON.stringify(redacted), /DCN|园区/)

  const fallback = readerChangesView({
    redacted: true,
    added: [{ id: 'dep_fin', name: 'DCN园区维护部' }],
    removed: [],
    retained: [],
  })
  assert.match(fallback.summary, /新增读者 1 个/)
  assert.doesNotMatch(fallback.summary, /DCN/)

  const full = readerChangesView({
    added: [{ id: 'dep_fin', name: 'DCN园区维护部', path_label: '总部 / DCN园区维护部' }],
    removed: [{ id: 'dep_dev', name: '路由器维护部' }],
    retained: [{ id: 'dep_ops', name: '维护系统部' }],
    summary: '新增读者：DCN园区维护部；失去读者：路由器维护部；保留读者：维护系统部',
  })
  assert.equal(full.redacted, false)
  assert.equal(full.listsAvailable, true)
  assert.deepEqual(full.added, ['总部 / DCN园区维护部'])
  assert.deepEqual(full.removed, ['路由器维护部'])
  assert.deepEqual(full.retained, ['维护系统部'])
  assert.deepEqual(full.counts, { added: 1, removed: 1, retained: 1 })
})

test('移交单还原当前与拟共享范围，脱敏时不从名单推断', () => {
  const redactedSource = {
    audience: {
      mode: 'SELECTED',
      departments: [{ id: 'dep_fin', name: 'DCN园区维护部' }],
      summary: {
        mode: 'SELECTED',
        direct_label: 'DCN园区维护部',
        reader_count: 2,
        redacted: true,
      },
    },
    reader_changes: {
      redacted: true,
      added: [{ id: 'dep_fin', name: 'DCN园区维护部' }],
      removed: [],
      retained: [{ id: 'dep_ops', name: '维护系统部' }],
      counts: { added: 1, removed: 0, retained: 1 },
      summary: '新增读者 1 个；失去读者 0 个；保留读者 1 个。具体名单已隐藏。',
    },
  }
  const hidden = transferAudienceView(redactedSource)
  assert.equal(hidden.redacted, true)
  assert.equal(hidden.readerChanges.listsAvailable, false)
  assert.doesNotMatch(`${hidden.current}${hidden.proposed}${hidden.readerChanges.summary}`, /DCN|园区/)

  const full = transferAudienceView({
    reader_changes: {
      added: [{ id: 'dep_fin', name: 'DCN园区维护部' }],
      removed: [{ id: 'dep_dev', name: '路由器维护部' }],
      retained: [{ id: 'dep_ops', name: '维护系统部' }],
      summary: '新增读者：DCN园区维护部；失去读者：路由器维护部；保留读者：维护系统部',
    },
  })
  assert.equal(full.current, '路由器维护部、维护系统部')
  assert.equal(full.proposed, 'DCN园区维护部、维护系统部')
  assert.equal(full.readerChanges.listsAvailable, true)

  const explicit = transferAudienceView({
    current_audience: {
      mode: 'OWNER_ONLY',
      summary: { mode: 'OWNER_ONLY', direct_label: '本部门直接共享', reader_count: 1 },
    },
    proposed_audience: {
      mode: 'OWNER_TREE',
      summary: { mode: 'OWNER_TREE', direct_label: '本部门及下级', reader_count: 3 },
    },
    reader_changes: null,
  })
  assert.match(explicit.current, /本部门直接共享/)
  assert.match(explicit.proposed, /本部门及下级/)
})
