<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ChartSpline, Table2, ChartColumn } from 'lucide-vue-next'
import { dayLabel, type Period } from './dashboard'

const props = defineProps<{ current:number[]; previous:number[]; end:Date; connected:boolean }>()
const days = defineModel<Period>('days', {required:true})
const table = ref(false)
const bars = ref(false)
const focus = ref<number>()
const periods = [7,14,30] as const
const count = computed(()=>props.current.length)
const step = computed(()=>{
  const peak = Math.max(...props.current,...props.previous,4)
  const unit = 10 ** Math.floor(Math.log10(peak/4))
  return Math.ceil(peak/4/(unit/2))*(unit/2)
})
const rows = computed(()=>props.current.map((value,i)=>({
  label:dayLabel(props.end,count.value-1-i), prior:dayLabel(props.end,2*count.value-1-i),
  value, compare:props.previous[i], x:i*100/(count.value-1), y:100-value*25/step.value,
})))
const point = computed(()=>focus.value == null ? null : rows.value[focus.value])
const labels = computed(()=> Array.from({length:7},(_,i)=>rows.value[Math.round((count.value-1)*i/6)]))
function curve(values:number[]) {
  const dx = 720/(count.value-1)
  const y = (i:number)=>180-values[i]*45/step.value
  let path = `M0 ${y(0)}`
  for (let i=1;i<values.length;i++) {
    const x = dx*i
    path += ` C${x-.58*dx} ${y(i-1)} ${x-.42*dx} ${y(i)} ${x} ${y(i)}`
  }
  return path
}
const line = computed(()=>curve(props.current))
const prior = computed(()=>curve(props.previous))
function inspect(event:PointerEvent) {
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
  focus.value = Math.round(Math.max(0,Math.min(1,(event.clientX-rect.left)/rect.width))*(count.value-1))
}
watch([days,table],()=>focus.value=undefined)
</script>

<template>
  <section class="trend surface">
    <div class="row graph-head">
      <h2>使用趋势</h2>
      <div class="row legend"><span>本期</span><span>上期</span></div>
      <div class="row period" aria-label="统计期间">
        <button v-for="d in periods" :key="d" :aria-pressed="days===d" @click="days=d">近{{ d }}天</button>
      </div>
      <button v-if="!table" class="icon-btn chart-switch" :title="bars?'切换折线图':'切换柱状图'" :aria-label="bars?'切换折线图':'切换柱状图'" @click="bars=!bars"><component :is="bars?ChartSpline:ChartColumn" :size="17"/></button>
      <button class="icon-btn" :aria-label="table?'查看趋势图':'查看数据表'" :title="table?'查看趋势图':'查看数据表'" @click="table=!table">
        <component :is="table?ChartSpline:Table2" :size="17"/>
      </button>
    </div>
    <slot v-if="!connected"/>
    <div v-else-if="table" class="table-box" tabindex="0">
      <table aria-label="每日有效使用次数"><thead><tr><th>本期日期</th><th>本期（次）</th><th>上期日期</th><th>上期（次）</th></tr></thead>
        <tbody><tr v-for="r in rows" :key="r.label"><td>{{ r.label }}</td><td>{{ r.value }}</td><td>{{ r.prior }}</td><td>{{ r.compare }}</td></tr></tbody>
      </table>
    </div>
    <div v-else class="plot" :class="{bars}" @pointermove="inspect" @pointerdown="inspect" @pointerleave="focus=undefined" tabindex="0" role="slider" aria-label="每日使用趋势" :aria-valuenow="(focus??0)+1" aria-valuemin="1" :aria-valuemax="count" :aria-valuetext="point?`${point.label} 本期 ${point.value} 次，上期 ${point.compare} 次`:'每日使用趋势'" @focus="focus??=0" @blur="focus=undefined" @keydown.right.prevent="focus=Math.min(count-1,(focus??0)+1)" @keydown.left.prevent="focus=Math.max(0,(focus??0)-1)">
      <div v-for="i in 5" :key="i" class="guide" :style="{top:(i-1)*25+'%'}"><span>{{ (5-i)*step }}</span></div>
      <div class="x-label" v-for="r in labels" :key="r.label" :style="{left:r.x+'%'}">{{ r.label }}</div>
      <div v-if="bars" class="barset" :key="'bars'+days" aria-hidden="true">
        <div v-for="(r,i) in rows" :key="r.label" :style="{left:r.x+'%',width:`min(42px,${72/count}%)`,'--delay':i*12+'ms'}"><i :style="{height:100-r.y+'%'}"/><i :style="{height:r.compare*25/step+'%'}"/></div>
      </div>
      <svg v-else :key="days" viewBox="0 0 720 180" preserveAspectRatio="none">
        <defs><linearGradient id="usage-fill" x2="0" y2="1"><stop stop-color="var(--orange)" stop-opacity=".32"/><stop offset="1" stop-color="var(--orange)" stop-opacity=".01"/></linearGradient></defs>
        <path class="fill" :d="line+' L720 180 L0 180 Z'" fill="url(#usage-fill)"/>
        <path :d="prior" class="line prior"/>
        <path :d="line" class="line current-line"/>
      </svg>
      <i v-for="r in rows" v-show="days===7&&!bars" :key="r.label" class="sample" :style="{left:r.x+'%',top:r.y+'%'}"/>
      <div v-if="point" class="cursor" :style="{left:point.x+'%'}">
        <i class="sample" :style="{top:point.y+'%'}"/>
        <div class="tip" :class="{flip:point.x>52}"><span>本期 {{ point.label }} <b>{{ point.value }} 次</b></span><span>上期 {{ point.prior }} <b>{{ point.compare }} 次</b></span></div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.trend{display:flex;flex-direction:column;min-width:0;min-height:323px;padding:19px 23px 22px}
.graph-head{gap:14px;flex-wrap:wrap}h2{font-size:17px}.legend{font-size:12px;color:#626b79;gap:15px;margin-left:8px}
.legend span{display:flex;align-items:center;gap:6px}.legend span:before{content:'';width:16px;border-top:3px solid var(--orange)}.legend span+span:before{border-top:2px dashed #8595b9}
.period{margin-left:auto;background:#f3f4f7;padding:3px;border-radius:7px;gap:2px}
.period button{padding:5px 11px;border-radius:5px;color:#626978;font-size:13px}
.period button[aria-pressed=true]{background:white;box-shadow:0 1px 4px #1b293516;font-weight:600;color:var(--orange)}
.icon-btn{color:#687182;border:1px solid var(--line)}.plot{flex:1;position:relative;margin:30px 20px 30px 33px;color:#737c8d;font-size:12px;cursor:crosshair;font-variant-numeric:tabular-nums;min-height:162px}
.plot svg,.guide,.cursor{position:absolute;width:100%}.plot svg{height:100%;overflow:visible}.line{fill:none;vector-effect:non-scaling-stroke;stroke-linecap:round}
.current-line{stroke:var(--orange);stroke-width:2.8;animation:draw .75s ease-out backwards}
.prior{stroke:#95a5c4;stroke-width:2;stroke-dasharray:5 6}.fill{animation:ink .45s ease-out .3s both}
.guide{border-top:1px dashed #e5e9ef}.guide span{position:absolute;right:calc(100% + 12px);transform:translateY(-54%)}
.x-label{position:absolute;top:calc(100% + 14px);transform:translateX(-50%)}.sample{position:absolute;border:2px solid var(--orange);width:8px;height:8px;border-radius:50%;background:white;transform:translate(-50%,-50%);animation:ink .3s .55s both}
.cursor{border-left:1px dashed #f79763;width:0;height:100%;pointer-events:none}.cursor .sample{width:10px;height:10px;box-shadow:0 0 0 5px #ff73272b;animation:none}
.tip{position:absolute;top:6%;left:11px;display:grid;gap:8px;width:146px;padding:11px;border-radius:6px;background:#282b36;color:white;box-shadow:0 3px 12px #161b2921}.tip span{display:flex;justify-content:space-between}.flip{left:auto;right:11px}
.table-box{overflow:auto;height:225px;margin-top:14px}table{width:100%;font-size:13px;border-collapse:collapse;text-align:left;white-space:nowrap}td,th{padding:7px 12px;border-bottom:1px solid var(--line)}th{position:sticky;top:0;background:#f6f7f9}
@keyframes draw{from{clip-path:inset(-4px 100% -4px -4px)}to{clip-path:inset(-4px)}}@keyframes ink{from{opacity:0}to{opacity:1}}
@media(max-width:680px){.trend{padding:16px;min-height:294px}.graph-head{gap:9px}.legend{width:100%;order:4;margin:4px 0 0}.period button{padding:4px 6px;font-size:12px}.plot{margin:21px 16px 24px 24px;font-size:11px}.x-label:nth-child(odd){display:none}.tip{width:114px;padding:6px}.guide span{right:calc(100% + 6px)}}
@media(max-width:365px){.trend{padding:13px}.period button{padding:5px 3px}.graph-head{gap:5px}.tip{width:104px;left:3px}.tip.flip{right:3px;left:auto}}
.barset,.barset div{position:absolute;inset:0;display:flex;align-items:flex-end}.barset div{transform:translateX(-50%);justify-content:center;gap:5%}.barset i{background:var(--orange);width:42%;border-radius:3px 3px 0 0;transform-origin:bottom;animation:grow .45s var(--delay) backwards}.barset i+i{background:#899bb9;opacity:.72}.barset div:hover i{filter:brightness(1.3)}.bars{margin-left:46px;margin-right:28px}.bars .guide span{right:calc(100% + 23px)}.plot:focus-visible{outline:1px dashed var(--orange);outline-offset:6px}
@keyframes grow{from{transform:scaleY(0)}}
@media(max-width:780px){.graph-head{gap:6px}.legend{order:5;width:100%;margin-left:0}.graph-head .icon-btn{width:28px;height:29px}.period button{padding:5px}.plot.bars{margin-left:31px;margin-right:16px}.bars .guide span{right:calc(100% + 13px)}}
@media(max-width:410px){.graph-head h2{font-size:15px}.period{padding:1px;gap:0}.period button{padding:4px 3px;font-size:11px}.graph-head .icon-btn{width:24px;height:26px}.graph-head{gap:3px}}
</style>
