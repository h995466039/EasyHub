import { domains, parents, type Entry, type Member } from './model.ts'
import { appointments } from './access.ts'

export const root='全组织'
export type TeamNode={name:string;code:string;parent:string}
export type Organization={nodes:TeamNode[];memberships:string[];history:{at:number;actor:string;text:string}[]}
export type OrgChange={kind:'add'|'move'|'transfer';name:string;code:string;uid:number;target:string}
export function initialOrg(members:Member[]):Organization {
  return {nodes:domains.map((name,i)=>({name,code:['DEV','DES','DATA','OPS','TOOLS'][i],parent:parents[name] ?? root})),
    memberships:members.map(m=>m.domain),history:[]}
}

// Keep the existing tool/assignment lookup tables in sync with the saved local tree.
export function applyOrg(org:Organization,team:Member[]) {
  domains.splice(0,domains.length,...org.nodes.map(n=>n.name))
  for(const k of Object.keys(parents)) delete parents[k]
  for(const node of org.nodes) if(node.parent!==root) parents[node.name]=node.parent
  team.forEach((m,i)=>m.domain=org.memberships[i])
}
export function orderedTeams(org:Organization,parent=root,depth=0):Array<{name:string;depth:number}> {
  return org.nodes.filter(n=>n.parent===parent).flatMap(n=>[{name:n.name,depth},...orderedTeams(org,n.name,depth+1)])
}
export function planChange(org:Organization,change:OrgChange,team:Member[],tools:Entry[]){
  const {kind,uid,target}=change
  const name=change.name.trim(),code=change.code.trim().toUpperCase()
  const find=(value:string)=>org.nodes.find(n=>n.name===value)
  const next:Organization={...org,nodes:org.nodes.map(n=>({...n})),memberships:[...org.memberships]}
  let text=''
  const transfer=kind==='transfer'
  if(!find(target) && (transfer || target!==root)) throw Error('请选择有效的目标团队')
  const subtree=new Set<string>()
  if(kind==='add') {
    if(!name || [...name].length>20 || /\p{Cc}/u.test(name)) throw Error('请填写 1 至 20 个字符的团队名')
    if(!/^[A-Z][A-Z0-9_-]{1,19}$/.test(code)) throw Error('编码须以字母开头，可用大写字母、数字、下划线和短横线，长度 2 至 20')
    if([root,'全部领域','全部团队'].includes(name) || org.nodes.some(n=>n.name.normalize('NFKC')===name.normalize('NFKC'))) throw Error('本机演示要求团队名称唯一')
    if(org.nodes.some(n=>n.code===code)) throw Error('团队编码已被使用')
    next.nodes.push({name,code,parent:target})
    text=`新增团队：${target} / ${name}（${code}）`
  } else if(kind==='move') {
    const current=find(name)
    if(!current) throw Error('请选择需要移动的团队')
    subtree.add(name)
    for(const item of orderedTeams(org,name)) subtree.add(item.name)
    if(subtree.has(target)) throw Error('不能移动至本团队或它的下级')
    if(current.parent===target) throw Error('请选择不同的上级团队')
    next.nodes.find(n=>n.name===name)!.parent=target
    text=`移动团队：${name}，${current.parent} → ${target}`
  } else {
    if(!team[uid]) throw Error('请选择在职成员')
    if(org.memberships[uid]===target) throw Error('请选择不同的主属团队')
    next.memberships[uid]=target
    text=`成员调岗：${team[uid].name}，${org.memberships[uid]} → ${target}`
  }
  const affected=tools.filter(e=>transfer?e.author===uid:subtree.has(e.domain) || e.targets?.some(t=>subtree.has(t)))
  const linked=appointments.filter(a=>transfer?a.uid===uid:subtree.has(a.scope))
  return {next,text,people:transfer?1:org.memberships.filter(d=>subtree.has(d)).length,linked,
    assets:affected.filter(e=>e.status==='已上架').length,pending:affected.filter(e=>e.status==='待审核').length}
}
