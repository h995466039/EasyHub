import { audienceOf, businessArea, extraFields, recipients, safeUrl, type Draft, type Entry, type Member } from './model.ts'

export function makeDraft(uid:number, original?:Entry):Draft {
  const kind = original?.kind ?? 'SKILL'
  return {
    id:crypto.randomUUID(), uid, targetId:original?.id, time:Date.now(), step:0,
    kind, name:original?.name ?? '', version:original?.version ?? '1.0.0', desc:original?.desc ?? '',
    instructions:original?.instructions ?? '', tags:original?.tags.join(' ') ?? '',
    area:original?businessArea(original):'办公协作',
    manifest:{environment:original?.manifest?.environment ?? '',access:original?.manifest?.access ?? '',fields:[...(original?.manifest?.fields ?? [])]},
    mode:original?.source.kind==='file'?'file':'url', url:original?.source.kind==='url'?original.source.url:'',
    file:original?.source.kind==='file'?original.source:undefined,
    audience:original?audienceOf(original):'OWNER_ONLY', targets:[...(original?.targets ?? [])],
  }
}

export function validateDraft(d:Draft, viewer:Member, entries:Entry[], through=2) {
  if (!d.name.trim() || !d.desc.trim()) return {step:0,message:'请补充工具名称和用途简介'}
  if (!/^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/.test(d.version)) return {step:0,message:'版本号应为三段数字，例如 1.0.0'}
  if (entries.some(e=>e.author===d.uid && e.name===d.name.trim() && e.id!==d.targetId)) return {step:0,message:'你已投稿过同名工具'}
  if (through<1) return
  if (d.mode==='url' && !safeUrl(d.url)) return {step:1,message:'请填写不含账号或密码的 HTTPS 链接'}
  if (d.mode==='file' && !d.file?.data) return {step:1,message:'请选择本地演示文件'}
  if (!d.instructions.trim() || !d.manifest.environment.trim() || !d.manifest.access.trim()) return {step:1,message:'请补充使用说明、适用环境和数据访问声明'}
  const missing = extraFields[d.kind].find((_,i)=>!d.manifest.fields[i]?.trim())
  if (missing) return {step:1,message:`请填写${missing}`}
  if (through===2 && d.audience==='SELECTED' && recipients({...d,domain:viewer.domain,limited:true}).length<2) return {step:2,message:'请至少选择一个其他团队'}
}

export function submission(d:Draft, uid:number, viewer:Member, entries:Entry[]):Entry {
  const original = entries.find(e=>e.id===d.targetId)
  if (uid!==d.uid || (d.targetId && (!original || original.author!==uid || !['已退回','已归档'].includes(original.status)))) throw Error('此稿件已不可编辑')
  const issue = validateDraft(d,viewer,entries)
  if (issue) throw Error(issue.message)
  return {
    id:original?.id ?? `item-${d.id}`, icon:d.kind, kind:d.kind, name:d.name.trim(), desc:d.desc.trim(),
    author:uid, domain:original?.domain ?? viewer.domain, status:'待审核', time:Date.now(), instructions:d.instructions.trim(),
    version:d.version, area:d.area, tags:[...new Set(d.tags.split(/[\s,，、]+/).filter(Boolean))].slice(0,5),
    source:d.mode==='file'?d.file!:{kind:'url',url:safeUrl(d.url)}, manifest:d.manifest,
    audience:d.audience, limited:d.audience!=='ORG', targets:d.audience==='SELECTED'?[...new Set(d.targets.filter(t=>t!==viewer.domain))]:[],
    base:original?.base ?? {rating:0,votes:0,uses:0,saves:0},users:original?.users ?? [],savers:original?.savers ?? [],reviews:original?.reviews ?? [],sampleRuns:original?.sampleRuns,
  }
}
