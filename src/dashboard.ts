import type { Entry } from './model.ts'
import { assignmentsFor, type RoleId } from './access.ts'

export type Template = 'personal' | 'creator' | 'department'
export type Direction = 'provider' | 'consumer'
export type Period = 7 | 14 | 30
export type View = { id: string; template: Template; label: string; scope: string; roleId:RoleId }

// Offline equivalents of /me/views. Names are display data, not capability keys.
export function demoViews(uid: number, domain: string, hasTools: boolean): View[] {
  const views: View[] = [{id: `${uid}:self`, template:'personal', label:'个人使用', scope:domain,roleId:'staff'}]
  if (hasTools) views.push({id:`${uid}:own`, template:'creator', label:'开发者驾驶舱', scope:'我的工具',roleId:'author'})
  for(const a of assignmentsFor(uid,'stats.department')) {
    views.push({id:a.id,template:'department',label:'运营驾驶舱',scope:a.scope,roleId:a.roleId})
  }
  return views
}

// Daily synthetic execution counts for the offline preview, independent of clicks/downloads.
const series: Record<string, number[]> = {
  magic:    [3,5,7,4,9,5,8,6,11,7,8,15,9,13],
  figma:    [2,4,5,3,1,0,2,3,6,3,0,5,4,7],
  json:     [3,0,2,4,3,4,4,2,0,2,5,3,6,2],
  excel:    [1,0,2,0,3,4,2,0,2,3,4,3,0,3],
  feishu:   [0,2,0,1,0,3,4,2,3,0,1,5,2,5],
  pdf:      [0,1,0,1,1,0,0,0,1,0,2,0,1,0],
  database: [1,2,1,0,1,1,0,1,1,0,1,1,2,0],
  image:    [0,0,2,0,1,0,0,0,1,0,0,1,0,0],
  terminal: [2,2,4,1,0,5,4,3,0,2,6,4,7,6],
  code:     [5,4,3,5,6,9,8,8,4,9,8,12,6,9],
  github:   [0,3,0,1,2,0,0,0,1,3,3,0,0,0],
  chart:    [2,1,0,4,3,1,1,3,2,6,0,3,0,4],
  pen:      [1,3,4,3,2,4,2,4,2,6,2,6,1,2],
}
export function sum(values: number[]) { return values.reduce((a,b) => a + b, 0) }

export function usageReport(visible: Entry[], uid: number, view: View, direction: Direction, days: Period) {
  const personal = view.template === 'personal'
  const provider = view.template === 'creator' || (view.template === 'department' && direction === 'provider')
  const tools = visible.filter(tool => {
    if (view.template === 'creator') return tool.author === uid
    if (provider) return tool.domain === view.scope
    return !personal || tool.author !== uid
  })
  const rows = tools.flatMap(tool => {
    if (tool.sampleRuns?.length) {
      const values=Array<number>(days*2).fill(0)
      const today=new Date()
      const ordinal=(d:Date)=>Date.UTC(d.getFullYear(),d.getMonth(),d.getDate())/86400000
      for(const run of tool.sampleRuns){
        if(personal?run.uid!==uid:view.template==='department' && (provider?run.provider:run.consumer)!==view.scope) continue
        const ago=ordinal(today)-ordinal(new Date(run.time))
        if(ago>=0 && ago<values.length) values[values.length-1-ago]++
      }
      const current=values.slice(days),previous=values.slice(0,days)
      return [{tool,current,previous,count:sum(current),last:current.map(n=>n>0).lastIndexOf(true)}]
    }
    const samples = series[tool.id]
    if (!samples) return []
    const values = Array.from({length:days*2}, (_,i) => {
      const ago = days*2 - i - 1
      const sample = samples[13 - ago % 14]
      const factor = personal ? 1 : provider ? 7 : 4
      return Math.round(sample * factor * (1 - Math.floor(ago/14) * .12))
    })
    const current = values.slice(days), previous = values.slice(0,days)
    return [{tool, current, previous, count:sum(current), last:current.map(n=>n>0).lastIndexOf(true)}]
  })
  const daily = (key:'current'|'previous') => Array.from({length:days}, (_,i) => sum(rows.map(r=>r[key][i])))
  const active = rows.filter(row => row.count > 0).sort((a,b) => b.last-a.last || b.count-a.count)
  return {active, current:daily('current'), previous:daily('previous'),
    previousTools:rows.filter(r=>sum(r.previous)>0).length, connected:rows.length>0,
    pending:tools.length-rows.length, provider}
}

export function change(current: number, previous: number) {
  if (!previous) return '上期无基数'
  const value = (current-previous) / previous * 100
  return value === 0 ? '与上期持平' : `较上期${value > 0 ? '上升' : '下降'} ${Math.abs(value).toFixed(1)}%`
}

export function dayLabel(end: Date, ago: number) {
  const date = new Date(end)
  date.setDate(end.getDate()-ago)
  return [date.getMonth()+1,date.getDate()].map(n=>String(n).padStart(2,'0')).join('/')
}
