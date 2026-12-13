import type { Domain, Member } from './model.ts'

export const permissionNames = {
  'self.read':'个人驾驶舱', 'tool.stats.own':'作品统计', 'stats.department':'部门统计',
  'release.review':'发布审核', 'directory.read':'组织目录', 'role.rename':'角色改名', 'audit.read':'变动记录',
} as const
export type Permission = keyof typeof permissionNames
export const policies = {
  staff: { name:'员工', permissions:['self.read'] },
  author: { name:'创作者', permissions:['tool.stats.own'] },
  lead: { name:'团队负责人', permissions:['stats.department'] },
  reviewer: { name:'域管理员', permissions:['release.review'] },
  root: { name:'部门管理员', permissions:['release.review','directory.read','role.rename','audit.read'] },
} as const satisfies Record<string,{name:string;permissions:Permission[]}>
export type RoleId = keyof typeof policies
export const roleIds = Object.keys(policies) as RoleId[]
export type Scope = Domain|'全组织'
export type Assignment = { id:string; uid:number; roleId:RoleId; scope:Scope }

// Offline fixture: management assignments are independent of a member's home team.
export const appointments: readonly Assignment[] = [
  {id:'a01',uid:0,roleId:'lead',scope:'技术研发'},
  {id:'a02',uid:0,roleId:'lead',scope:'研发工具组'},
  {id:'a03',uid:5,roleId:'lead',scope:'技术研发'},
  {id:'a04',uid:6,roleId:'lead',scope:'业务运营'},
  {id:'a05',uid:8,roleId:'lead',scope:'数据分析'},
  {id:'a06',uid:5,roleId:'reviewer',scope:'技术研发'},
  {id:'a07',uid:6,roleId:'root',scope:'全组织'},
  {id:'a08',uid:8,roleId:'root',scope:'全组织'},
]
export function assignmentsFor(uid:number, permission:Permission) {
  return appointments.filter(a=>a.uid===uid && policies[a.roleId].permissions.some(p=>p===permission))
}
export function directoryAssignments(members:Member[], creators:Set<number>):Assignment[] {
  const rows=[...appointments]
  members.forEach(({domain},uid)=>{
    rows.push({id:`${uid}:self`,uid,scope:domain,roleId:'staff'})
    if(creators.has(uid)) rows.push({id:`${uid}:own`,uid,scope:domain,roleId:'author'})
  })
  return rows
}
export function impactFor(rows:Assignment[], id:RoleId) {
  const assignments=rows.filter(a=>a.roleId===id)
  return {assignments, departments:new Set(assignments.map(a=>a.scope)).size}
}

type NameRecord = {name:string;revision:number}
export type RenameLog = {roleId:RoleId;before:string;after:string;actor:string;time:number;revision:number}
export type Directory = {names:Record<RoleId,NameRecord>;log:RenameLog[]}
export function initialDirectory():Directory {
  const names = Object.fromEntries(roleIds.map(id=>[id,{name:policies[id].name,revision:1}])) as Directory['names']
  return {names,log:[]}
}
function nameKey(name:string) {
  return name.normalize('NFKC').trim().replace(/\s+/gu,' ').toUpperCase().toLowerCase()
}
export function nameIssue(data:Directory,id:RoleId,input:string) {
  const name=input.trim()
  if(!name || /\p{Cc}/u.test(input) || [...name].length>40) return '请输入 1 至 40 个字符，不能包含控制字符'
  if(roleIds.some(other=>other!==id && nameKey(data.names[other].name)===nameKey(name))) return '该角色名称已被使用'
  if(data.names[id].name===name) return '请输入不同于当前名称的新名称'
  return ''
}
export function renameRole(data:Directory, uid:number, actor:string, id:RoleId, revision:number, input:string):Directory {
  if(!assignmentsFor(uid,'role.rename').some(a=>a.scope==='全组织')) throw Error('当前任职无权改名')
  const current=data.names[id]
  if(current.revision!==revision) throw Error('名称已被其他人修改，请关闭窗口后重新预览')
  const issue=nameIssue(data,id,input)
  if(issue) throw Error(issue)
  const name=input.trim()
  const record={roleId:id,before:current.name,after:name,actor,time:Date.now(),revision:revision+1}
  return {names:{...data.names,[id]:{name,revision:revision+1}},log:[record,...data.log]}
}
