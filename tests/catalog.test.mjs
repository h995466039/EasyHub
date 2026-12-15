import assert from 'node:assert/strict'
import test from 'node:test'
import { defaultCatalog,areaError,removeArea,resolveArea } from '../src/catalog.ts'
import { businessArea } from '../src/model.ts'

test('领域名称校验，改名不改变资源分类键',()=>{
  const renamed=defaultCatalog.map((a,i)=>i?a:{...a,title:'QA Tools'})
  assert.equal(resolveArea({catalog:renamed},businessArea({id:'magic'})).title,'QA Tools')
  for(const title of ['  ','全部领域','ＱＡ  tools','x'.repeat(17)]) assert.ok(areaError(renamed,title))
  assert.equal(areaError(renamed,'QA Tools','综合办公'),'')
})
test('删除领域同时迁移示例、投稿、草稿，保留团队和受众',()=>{
  const source={entries:[{id:'magic',domain:'路由器维护部',audience:'OWNER_ONLY'},{id:'posted',area:'综合办公'}],drafts:[{area:'综合办公'}]}
  assert.throws(()=>removeArea(source,'综合办公','综合办公'))
  const next=removeArea(source,'综合办公','园区网络')
  assert.equal(next.entries[0].domain,'路由器维护部')
  assert.equal(next.entries[0].audience,'OWNER_ONLY')
  assert.ok(next.entries.every(e=>businessArea(e)==='园区网络'))
  assert.equal(next.drafts[0].area,'园区网络')
  assert.equal(source.drafts[0].area,'综合办公')
  assert.equal(resolveArea(removeArea(next,'园区网络','数据处理'),'综合办公').id,'数据处理')
})
