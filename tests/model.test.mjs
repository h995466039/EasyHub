import test from 'node:test'
import assert from 'node:assert/strict'
import { isVisible, canReview, contributors, points, sorted, safeUrl, score, formatMetricValue } from '../src/model.ts'

const employee = { role: '员工', domain: '路由器维护部' }
const admin = { role: '部长', domain: '维护系统部' }
const make = (props = {}) => ({
  id: 'test', status: '已上架', domain: '路由器维护部', limited: true, author: 0,
  base: { rating: 0, votes: 0, uses: 0, saves: 0 }, users: [], savers: [], reviews: [], ...props,
})
test('统计均分展示一位，空值与普通整数保持可读', () => {
  assert.equal(formatMetricValue(3.6, 'rating_avg'), '3.6')
  assert.equal(formatMetricValue(3.666, 'rating_avg'), '3.7')
  assert.equal(formatMetricValue(null, 'rating_avg'), '—')
  assert.equal(formatMetricValue(1234, 'effective_runs'), '1,234')
  assert.equal(formatMetricValue(0.83333, 'coverage'), '0.8333')
})
test('可见性先于领域筛选，未通过的资源不进入集市', () => {
  const other = { ...employee, domain: '维护系统部' }
  assert.ok(isVisible(make(), employee))
  assert.ok(!isVisible(make(), admin))
  assert.ok(!isVisible(make(), other))
  assert.ok(isVisible(make({limited:false}), other))
  for (const status of ['已归档','待审核','已退回']) assert.ok(!isVisible(make({status}), admin))
})
test('审核员审批范围有限，作者无法自审', () => {
  const pending = make({status:'待审核'})
  assert.ok(canReview(pending, 5))
  assert.ok(!canReview({...pending,author:5}, 5))
  assert.ok(!canReview({...pending,domain:'维护系统部'}, 5))
  assert.ok(!canReview({...pending,limited:false}, 5))
  assert.ok(canReview({...pending,limited:false}, 6))
  assert.ok(!canReview(make(), 6))
  assert.ok(!canReview(pending, 1))
})
test('评价、撤销收藏和不同排序反映实际贡献变化', () => {
  const a=make({users:[2],savers:[2],reviews:[{score:5,uid:2}]})
  const b=make({author:1,users:[2,3,4]})
  assert.equal(points(a),25)
  assert.equal(score(a),5)
  assert.equal(sorted([a,b],'最多下载')[0],b)
  assert.equal(sorted([a,b],'综合排序')[0],a)
  a.savers.pop(); a.reviews[0].score=3
  assert.equal(points(a),20)
  assert.deepEqual(contributors([a,b,make()]),[{uid:0,value:40},{uid:1,value:20}])
})
test('下载和访问不产生有效使用积分，按独立有效复用计分', () => {
  const item=make()
  item.users.push(1,2)
  assert.equal(points(item),20)
  item.base.adopters=1
  assert.equal(points(item),21)
  item.reviews=[{uid:2,score:5}]
  assert.equal(points(item),24)
  item.reviews[0].score=3
  assert.equal(points(item),21)
})
test('资源链接限定为 HTTPS', () => {
  assert.equal(safeUrl('https://example.org'),'https://example.org/')
  assert.equal(safeUrl('file:///example.txt'),'')
  assert.equal(safeUrl('文档'),'')
})
