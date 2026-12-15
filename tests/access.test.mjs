import test from 'node:test'
import assert from 'node:assert/strict'
import { appointments, impactFor, initialDirectory, nameIssue, renameRole } from '../src/access.ts'
import { canReview } from '../src/model.ts'
import { demoViews } from '../src/dashboard.ts'

test('改名保留范围、工作台与审核权限，历史不回填',()=>{
  const original=initialDirectory()
  const impact=impactFor(appointments,'lead')
  assert.equal(impact.departments,3)
  assert.equal(impact.assignments.length,4)
  const views=demoViews(0,'路由器维护部',true)
  assert.equal(new Set(views.map(v=>v.id)).size,3)
  const once=renameRole(original,6,'沈佳宁','lead',1,'  团队 Owner  ')
  const twice=renameRole(once,8,'王博文','lead',2,'业务负责人')
  assert.deepEqual(twice.log.map(r=>[r.before,r.after]),[['团队 Owner','业务负责人'],['部长','团队 Owner']])
  assert.equal(original.names.lead.revision,1)
  assert.deepEqual(demoViews(0,'路由器维护部',true),views)
  assert.deepEqual(impactFor(appointments,'lead'),impact)
  const pending={author:1,status:'待审核',limited:true,domain:'路由器维护部'}
  assert.equal(canReview(pending,0),false)
  assert.equal(canReview(pending,5),true)
  assert.equal(canReview({...pending,domain:'维护系统部'},5),false)
})
test('Unicode 长度、控制字符、大小写和全角归一化重名',()=>{
  const dir=renameRole(initialDirectory(),6,'沈佳宁','lead',1,'团队 Owner')
  for(const input of ['   ','\t测试','名'.repeat(41),'团队   ＯＷＮＥＲ','团队 owner']) assert.ok(nameIssue(dir,'staff',input))
  assert.equal(nameIssue(dir,'staff','𠀀'.repeat(40)),'')
})
test('旧修订及未授权修改不写入历史',()=>{
  const dir=renameRole(initialDirectory(),6,'沈佳宁','root',1,'平台运营')
  assert.throws(()=>renameRole(dir,8,'王博文','root',1,'运营专员'),/重新预览/)
  assert.throws(()=>renameRole(dir,5,'张宇','root',2,'域内审批'),/无权/)
  assert.equal(dir.names.root.name,'平台运营')
  assert.equal(dir.log.length,1)
})
