import { isVisible, type Entry, type Member, type SampleRun, type Draft } from './model.ts'
import { makeDraft } from './submission.ts'

export const caseId='sheet-merge-example'
export const caseToolId=`item-${caseId}`
export const creatorId=0, reviewerId=6, operatorId=4
export function caseDraft(consumer:Member):Draft {
  const instructions='选择两份示例月报，按订单编号去重，再汇总成交金额。源表不被修改。'
  return {...makeDraft(creatorId),id:caseId,name:'表格合并助手',kind:'小工具',step:2,area:'数据处理',
    desc:'合并两份门店月报，按订单编号去重，汇总销售金额。',tags:'表格合并 数据去重 月报',instructions,
    mode:'file',file:{kind:'file',name:'表格合并助手-使用说明.txt',data:btoa(Array.from(new TextEncoder().encode(instructions),b=>String.fromCharCode(b)).join(''))},
    audience:'SELECTED',targets:[consumer.domain],manifest:{environment:'现代浏览器',access:'仅处理内置示例记录，不读取本机文件',fields:['浏览器','工具详情 · 合并示例数据']}}
}

const batches = [
  [{id:'A101',amount:1280},{id:'A102',amount:960},{id:'A103',amount:420}],
  [{id:'A103',amount:420},{id:'A104',amount:830},{id:'A105',amount:650}],
]
export function mergeExample() {
  const source=batches.flat()
  const orders=[...new Map(source.map(order=>[order.id,order])).values()]
  return {inputs:batches.map(b=>b.length),orders,duplicates:source.length-orders.length,total:orders.reduce((t,o)=>t+o.amount,0)}
}
export function appendRun(tool:Entry,uid:number,user:Member,id:string,now=Date.now()):SampleRun[] {
  if(tool.id!==caseToolId || !isVisible(tool,user) || uid===tool.author) throw Error('当前身份不能执行此示例')
  const runs=tool.sampleRuns ?? []
  const previous=runs.find(r=>r.id===id)
  if(previous) {
    if (previous.uid!==uid || previous.version!==tool.version) throw Error('重复记录不一致')
    return runs
  }
  return [...runs,{id,uid,provider:tool.domain,consumer:user.domain,version:tool.version,time:now,rows:mergeExample().orders.length}]
}
