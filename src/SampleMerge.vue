<script setup lang="ts">
import { computed, ref } from 'vue'
import { Sheet, Star } from 'lucide-vue-next'
import { appendRun, mergeExample } from './showcase'
import { hub, me, persist, toast } from './store'
import type { Entry } from './model'
const {item}=defineProps<{item:Entry}>()
const emit=defineEmits<{rate:[]}>()
const result=mergeExample()
const count=computed(()=>item.sampleRuns?.filter(r=>r.uid===hub.uid).length ?? 0)
const busy=ref(false)
function run(){
  if (busy.value) return
  busy.value=true
  const before=item.sampleRuns
  try {
    item.sampleRuns=appendRun(item,hub.uid,me.value,crypto.randomUUID())
    if (!persist()) {item.sampleRuns=before;throw Error('本机存储不足，记录未保存')}
    toast(`已合并 ${result.orders.length} 行，去除 ${result.duplicates} 条重复记录`)
  } catch(e) {toast(e instanceof Error?e.message:'合并失败')}
  finally {busy.value=false}
}
</script>
<template>
  <section class="merge">
    <h3 class="row"><Sheet :size="19"/>月报合并 · 内置示例</h3>
    <small>月报 A（{{ result.inputs[0] }} 行） + 月报 B（{{ result.inputs[1] }} 行） · 按订单编号去重</small>
    <div v-if="count" class="outcome" aria-live="polite" :key="count">
      <strong>合并后 {{ result.orders.length }} 行 · 合计 ¥{{ result.total.toLocaleString('zh-CN') }}</strong>
      <small>已去重 {{ result.duplicates }} 行 · 本人累计使用 {{ count }} 次</small>
      <details><summary>核对订单</summary><div class="row" v-for="o in result.orders" :key="o.id"><span>{{ o.id }}</span><span>¥{{ o.amount }}</span></div></details>
    </div>
    <div class="row actions-sample"><button :class="count?'secondary':'primary'" @click="run" :disabled="busy">{{ count?'再次合并':'合并示例数据' }}</button><button v-if="count" class="primary" @click="emit('rate')"><Star :size="15"/>评价工具</button></div>
  </section>
</template>
<style scoped>
.merge{margin:18px 0;padding:16px;background:#f4f9f7;border-left:3px solid #25a580}.merge h3{gap:7px;color:#166951;font-size:15px}.merge small{display:block;margin:6px 0 10px;color:#546a65}.outcome{animation:arrive .25s ease-out;border-top:1px solid #dbe9e4;padding:12px 0}.outcome summary{color:#14775e;font-size:13px;cursor:pointer}.outcome .row{justify-content:space-between;padding:5px 0}.actions-sample{flex-wrap:wrap;gap:9px}.actions-sample button{padding-inline:11px;font-size:13px}
</style>
