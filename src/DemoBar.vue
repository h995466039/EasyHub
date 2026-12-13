<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowRight, Check, Compass, RotateCcw, Settings2, X } from 'lucide-vue-next'
import { team } from './data'
import { caseDraft, caseId, caseToolId, creatorId, operatorId, reviewerId } from './showcase'
import { hub, me, navigate, openDetail, publish, resetDemo, resumeDraft, switchUser, toSpace } from './store'
import { canReview, isVisible, points } from './model'

const reset=ref<HTMLDialogElement>()
const report=ref<HTMLDialogElement>()
const example=computed(()=>hub.entries.find(e=>e.id===caseToolId))
const draft=computed(()=>hub.drafts?.find(d=>d.id===caseId))
const operator=computed(()=>team[operatorId])
const runs=computed(()=>example.value?.sampleRuns ?? [])
const sampleReview=computed(()=>example.value?.reviews.find(r=>r.uid===operatorId))
const labels=['发起投稿','审核发布','合并月报','提交评价','核对成果']
const stage=computed(()=>{
  const e=example.value
  if (!e || e.status==='已退回' || e.status==='已归档') return 0
  if (e.status==='待审核') return 1
  if (!runs.value.some(r=>r.uid===operatorId)) return 2
  return sampleReview.value?4:3
})
const action=computed(()=>{
  if (stage.value===0) return draft.value?'继续投稿':example.value?'修改重提':'开始演示'
  return ['','切换审核人','切换使用人','去评价','查看成果'][stage.value]
})
function manage(){ switchUser(reviewerId);navigate('系统管理') }
function proceed(){
  const item=example.value
  if(stage.value===0){
    switchUser(creatorId)
    if (item) publish(item)
    else resumeDraft(draft.value ?? caseDraft(operator.value))
  } else if(item && stage.value===1){
    switchUser(reviewerId);navigate('审核中心')
    if(canReview(item,hub.uid)) openDetail(item,true)
  } else if(item && stage.value<4){
    switchUser(operatorId);navigate('工具集市')
    openDetail(item,false,stage.value===3)
  } else if(item){
    switchUser(creatorId);toSpace('我的发布')
    if(isVisible(item,me.value)) report.value?.showModal()
  }
}
</script>

<template>
  <div class="demo-strip">
    <div class="frame row tour">
      <strong class="row"><Compass :size="16"/>离线演示</strong>
      <span class="actor">{{ me.name }} · {{ me.domain }}</span>
      <ol class="row"><li v-for="(name,i) in labels" :key="name" :class="{done:i<stage}" :aria-current="i===stage?'step':undefined"><Check v-if="i<stage" :size="14"/><span v-else>{{ i+1 }}</span>{{ name }}</li></ol>
      <button class="next row" @click="proceed">{{ action }}<ArrowRight :size="15"/></button>
      <button class="icon-btn manage-demo" aria-label="以管理员身份查看组织" title="以管理员身份查看组织" @click="manage"><Settings2 :size="17"/></button>
      <button class="icon-btn reset-demo" aria-label="重置演示" title="重置演示" @click="reset?.showModal()"><RotateCcw :size="16"/></button>
    </div>
    <dialog ref="reset" aria-labelledby="reset-name"><section class="dialog-wrap">
      <h2 id="reset-name">重新开始演示？</h2><p>清除这份 Demo 中的投稿、草稿、互动、组织变更和角色改名，恢复初始数据。不会影响普通预览中的记录。</p>
      <div class="row form-actions"><button class="secondary" @click="reset?.close()">取消</button><button class="primary" @click="resetDemo"><RotateCcw :size="16"/>确认重置</button></div>
    </section></dialog>
    <dialog ref="report" aria-labelledby="report-name"><section v-if="example && hub.uid===creatorId" class="dialog-wrap report">
      <button class="icon-btn close" aria-label="关闭成果" @click="report?.close()"><X :size="19"/></button>
      <h2 id="report-name">复用成果</h2><p>{{ example.name }} · v{{ example.version }} · 本机演示</p>
      <div class="row result"><span>当前贡献积分</span><b>{{ points(example) }}</b></div>
      <dl><dt>首次上架</dt><dd>+20 分</dd>
        <dt>有效使用 {{ runs.length }} 次 · {{ new Set(runs.map(r=>r.uid)).size }} 人</dt><dd>+{{ new Set(runs.map(r=>r.uid)).size }} 分</dd>
        <dt>有效收藏 {{ example.savers.length }} 人</dt><dd>+{{ example.savers.length*2 }} 分</dd>
        <dt>4 星及以上好评</dt><dd>+{{ example.reviews.filter(r=>r.score>=4).length*3 }} 分</dd>
      </dl>
      <p v-if="runs.length">{{ runs[0].provider }} 提供 · {{ runs[0].consumer }} 使用<br/>首次合并得到 {{ runs[0].rows }} 行订单。下载说明和重复运行不重复加分。</p>
      <div class="row form-actions"><button class="secondary" @click="report?.close();openDetail(example,false,true)">查看评价</button><button class="primary" @click="report?.close();navigate('驾驶舱')">回到驾驶舱</button></div>
    </section></dialog>
  </div>
</template>

<style scoped>
.demo-strip{background:#28313f;color:#f5f6fa}.tour{gap:13px;min-height:45px;font-size:13px}.tour strong,.next,li{display:flex;align-items:center;gap:6px;white-space:nowrap}.actor{font-size:12px;color:#c3cbd6}.tour strong svg{color:#ffac72}ol{padding:0;margin:0 auto;gap:20px;list-style:none;color:#b9c3d1;font-size:12px}li span{width:17px;height:17px;border:1px solid #687486;display:grid;place-items:center;font-size:10px;border-radius:50%}li[aria-current]{color:white;font-weight:600}li[aria-current] span{background:#f96324;border-color:#f96324}li.done svg{color:#62d7b5}.tour button:hover{color:#ffb286;background:#3b4657}.next{color:#ffbc8e;font-weight:600;padding:6px;border-radius:5px}.tour .icon-btn{width:27px}.tour .icon-btn+.icon-btn{margin-left:-6px}
dialog p{color:#606978;line-height:1.8;margin:14px 0 20px}.result{background:#fff4eb;color:#b93d0a;padding:15px 18px;justify-content:space-between;border-radius:7px}.result b{font-size:27px}dl{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:15px;margin:22px 0}dd{margin:0;font-weight:600;text-align:right}
@media(max-width:1020px){.tour{gap:8px}ol{gap:12px}.actor{display:none}}
@media(max-width:815px){.actor{display:inline}li:not([aria-current]){display:none}.tour{font-size:12px}.tour .icon-btn{width:25px}}
@media(max-width:540px){.actor{display:none}.tour{gap:4px}.next{padding:4px;gap:3px}.tour .icon-btn+.icon-btn{margin:0}.tour strong svg{display:none}}
@media(max-width:365px){.tour{font-size:11px}.tour li{font-size:11px;gap:3px}.tour .next svg{display:none}.tour .icon-btn{width:22px}}
</style>
