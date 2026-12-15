import test from 'node:test'
import assert from 'node:assert/strict'
import { appendRun, caseDraft, mergeExample } from '../src/showcase.ts'
import { submission } from '../src/submission.ts'
import { points } from '../src/model.ts'
import { initialOrg, planChange } from '../src/organization.ts'
import { usageReport, demoViews } from '../src/dashboard.ts'
const author={name:'作者',domain:'路由器维护部'}, user={name:'使用人',domain:'维护系统部'}
test('示例只按首次复用计分，重传幂等，按使用方与提供方分别统计',()=>{
  const e=submission(caseDraft(user),0,author,[])
  assert.throws(()=>appendRun(e,4,user,'a'))
  e.status='已上架'
  assert.equal(mergeExample().total,4140)
  assert.equal(mergeExample().orders.length,5)
  assert.throws(()=>appendRun(e,0,author,'a'))
  assert.throws(()=>appendRun(e,2,{domain:'DCN园区维护部'},'a'))
  assert.equal(points(e),20)
  e.sampleRuns=appendRun(e,4,user,'a')
  e.sampleRuns=appendRun(e,4,user,'a')
  assert.equal(e.sampleRuns.length,1)
  e.sampleRuns=appendRun(e,4,user,'b')
  assert.equal(points(e),21)
  e.reviews.push({uid:4,score:5});assert.equal(points(e),24)
  e.reviews[0].score=3;assert.equal(points(e),21)
  assert.equal(usageReport([e],4,demoViews(4,user.domain,false)[0],'consumer',7).active[0].count,2)
  assert.equal(usageReport([e],0,demoViews(0,author.domain,true)[2],'provider',7).active[0].count,2)
})
test('移动不可形成环，调岗保留历史资产，新编码唯一',()=>{
  const members=[author,user],org=initialOrg(members),tools=[{author:0,domain:author.domain,status:'已上架'}]
  const change={kind:'move',name:'路由器维护部',target:'路由器维护部',uid:0,code:'ROUTER'}
  assert.throws(()=>planChange(org,change,members,tools),/下级/)
  assert.throws(()=>planChange(org,{...change,kind:'add',name:'测试组'},members,tools),/编码/)
  const result=planChange(org,{...change,kind:'transfer',target:'维护系统部'},members,tools)
  assert.equal(result.assets,1);assert.equal(result.next.memberships[0],'维护系统部')
  assert.equal(org.memberships[0],author.domain);assert.equal(tools[0].domain,author.domain)
})
