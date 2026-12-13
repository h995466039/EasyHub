import test from 'node:test'
import assert from 'node:assert/strict'
import { change, dayLabel, demoViews, sum, usageReport } from '../src/dashboard.ts'

const tools = [
  {id:'magic',author:1,domain:'技术研发'}, {id:'json',author:0,domain:'技术研发'},
  {id:'figma',author:2,domain:'产品设计'}, {id:'offline',author:0,domain:'技术研发'}
]
const [person,creator,dept,child] = demoViews(0,'技术研发',true)
test('视角范围不依赖显示名，个人记录与作品分开',()=>{
  assert.equal(demoViews(2,'设计',false).length,1)
  const personal = usageReport(tools,0,person,'provider',7)
  assert.deepEqual(personal.active.map(r=>r.tool.id).sort(),['figma','magic'])
  const own = usageReport(tools,0,{...creator,label:'研发负责人'},'consumer',7)
  assert.deepEqual(own.active.map(r=>r.tool.id),['json'])
  assert.equal(own.pending,1)
  assert.equal(usageReport(tools,0,dept,'provider',7).active.length,2)
  assert.equal(usageReport(tools,0,child,'provider',7).active.length,0)
  assert.equal(usageReport(tools,0,dept,'consumer',7).active.length,3)
})
test('图表、明细与期间合计一致，切换期间不改变同日记录',()=>{
  const reports = [7,14,30].map(days=>usageReport(tools,0,person,'consumer',days))
  for (const r of reports) {
    assert.equal(sum(r.current),sum(r.active.map(x=>x.count)))
    assert.equal(r.current.length,r.previous.length)
    assert.deepEqual(r.current.slice(-7),reports[0].current)
  }
  assert.deepEqual(reports[1].current.slice(0,7),reports[0].previous)
})
test('未接入不是零，空分母不显示增幅，跨月使用自然日',()=>{
  assert.equal(usageReport([tools[3]],0,creator,'provider',7).connected,false)
  assert.equal(change(3,0),'上期无基数')
  assert.equal(dayLabel(new Date(2024,2,1),1),'02/29')
})
