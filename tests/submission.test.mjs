import test from 'node:test'
import assert from 'node:assert/strict'
import { makeDraft, submission, validateDraft } from '../src/submission.ts'
import { types, extraFields, recipients, reviewScope, canReview, isVisible } from '../src/model.ts'

const member = {domain:'路由器维护部',role:'员工'}
const rootReviewer = {domain:'DCN园区维护部',role:'部长'}
function valid(kind='SKILL') {
  return {...makeDraft(0),name:'表格合并',desc:'合并多个表格',instructions:'选择文件',kind,url:'https://example.org',
    manifest:{environment:'Windows',access:'本地',fields:extraFields[kind].map(k=>k+'示例')}}
}
for(const kind of types) test(`${kind} 限定必填项和来源`,()=>{
  const d=valid(kind)
  assert.equal(validateDraft(d,member,[]),undefined)
  for (const i of d.manifest.fields.keys()) {
    const copy=structuredClone(d)
    copy.manifest.fields[i]=' '
    assert.equal(validateDraft(copy,member,[]).step,1)
  }
  assert.equal(validateDraft({...d,mode:'file'},member,[]).step,1)
  assert.equal(validateDraft({...d,url:'https://name:pw@example.org'},member,[]).step,1)
  assert.equal(validateDraft({...d,version:'01.0.0'},member,[]).step,0)
  const entry=submission({...d,mode:'file',file:{kind:'file',name:'说明.txt',data:'YQ=='}},0,member,[])
  assert.equal(entry.source.kind,'file')
  assert.ok(!('url' in entry.source))
})
test('只允许本人提交，自动绑定当前团队，退回后修改不生成重复工具',()=>{
  const d=valid()
  assert.throws(()=>submission(d,1,member,[]))
  const e=submission({...d,domain:'维护系统部'},0,member,[])
  assert.equal(e.domain,member.domain)
  assert.equal(e.status,'待审核')
  assert.deepEqual(recipients(e),['路由器维护部'])
  assert.throws(()=>submission(makeDraft(0,e),0,member,[e]))
  e.status='已退回';e.reason='请补充说明'
  const revised=submission(makeDraft(0,e),0,member,[e])
  assert.equal(revised.id,e.id)
  assert.equal(revised.reason,undefined)
})
test('团队、下级、指定团队和全组织四种范围及审核路由',()=>{
  const d=valid()
  const tree=submission({...d,audience:'OWNER_TREE'},0,member,[])
  assert.deepEqual(recipients(tree),['路由器维护部'])
  assert.equal(canReview(tree,5),true)
  assert.equal(canReview({...tree,author:6},6),false)
  assert.throws(()=>submission({...d,audience:'SELECTED'},0,member,[]))
  const e=submission({...d,audience:'SELECTED',targets:['维护系统部']},0,member,[])
  assert.deepEqual(recipients(e),['路由器维护部','维护系统部'])
  assert.equal(reviewScope(e),'全组织')
  assert.equal(canReview(e,5),false)
  assert.equal(canReview(e,6),true)
  e.status='已上架'
  assert.equal(isVisible(e,rootReviewer),false)
  assert.equal(isVisible(e,{...member,domain:'DCN园区维护部'}),false)
  assert.equal(isVisible(e,{...member,domain:'维护系统部'}),true)
  assert.equal(isVisible({...e,audience:'ORG'},rootReviewer),true)
})
