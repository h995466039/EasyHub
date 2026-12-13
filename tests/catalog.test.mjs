import assert from 'node:assert/strict'
import test from 'node:test'
import { defaultCatalog,areaError,removeArea,resolveArea } from '../src/catalog.ts'
import { businessArea } from '../src/model.ts'

test('领域名称校验，改名不改变资源分类键',()=>{
  const renamed=defaultCatalog.map((a,i)=>i?a:{...a,title:'QA Tools'})
  assert.equal(resolveArea({catalog:renamed},businessArea({id:'magic'})).title,'QA Tools')
  for(const title of ['  ','全部领域','ＱＡ  tools','x'.repeat(17)]) assert.ok(areaError(renamed,title))
  assert.equal(areaError(renamed,'QA Tools','办公协作'),'')
})
test('删除领域同时迁移示例、投稿、草稿，保留团队和受众',()=>{
  const source={entries:[{id:'magic',domain:'技术研发',audience:'OWNER_ONLY'},{id:'posted',area:'办公协作'}],drafts:[{area:'办公协作'}]}
  assert.throws(()=>removeArea(source,'办公协作','办公协作'))
  const next=removeArea(source,'办公协作','设计创意')
  assert.equal(next.entries[0].domain,'技术研发')
  assert.equal(next.entries[0].audience,'OWNER_ONLY')
  assert.ok(next.entries.every(e=>businessArea(e)==='设计创意'))
  assert.equal(next.drafts[0].area,'设计创意')
  assert.equal(source.drafts[0].area,'办公协作')
  assert.equal(resolveArea(removeArea(next,'设计创意','数据处理'),'办公协作').id,'数据处理')
})
