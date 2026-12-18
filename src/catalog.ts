import { areas, businessArea, type AreaItem, type Hub } from './model.ts'

export const defaultCatalog:AreaItem[]=areas.map((title,icon)=>({id:title,title,icon}))
export function areaError(items:AreaItem[],title:string,except='') {
  const key=(v:string)=>v.normalize('NFKC').trim().replace(/\s+/gu,' ').toLowerCase()
  if(!title.trim() || [...title.trim()].length>16 || /\p{Cc}/u.test(title)) return '领域名需为 1 至 16 个字符'
  if(key(title)==='全部领域'||items.some(i=>i.id!==except && key(i.title)===key(title))) return '该名称已被使用'
  return ''
}
export function resolveArea(data:Hub,id:string){
  const list=data.catalog ?? defaultCatalog
  const key=data.redirects?.[id] ?? id
  return list.find(item=>item.id===key) ?? list.find(item=>item.title===id) ?? list[0]
}
export function removeArea(data:Hub,id:string,target:string):Hub {
  const items=data.catalog ?? defaultCatalog
  if(!items.some(i=>i.id===id) || target===id || !items.some(i=>i.id===target)) throw Error('请选择其他接收领域')
  const redirects:Record<string,string>={...data.redirects,[id]:target}
  for(const key of Object.keys(redirects)) if(redirects[key]===id) redirects[key]=target
  return {...data,catalog:items.filter(i=>i.id!==id),redirects,
    entries:data.entries.map(e=>businessArea(e)===id?{...e,area:target}:e),
    drafts:data.drafts?.map(d=>d.area===id?{...d,area:target}:d)}
}
