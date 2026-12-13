<script setup lang="ts">
import { ref, watch, onUnmounted } from 'vue'
import { number } from './model'
const props=defineProps<{value:number|null}>()
const displayed=ref(0)
let frame=0
watch(()=>props.value,value=>{
  cancelAnimationFrame(frame)
  const from=displayed.value
  if(!value || matchMedia('(prefers-reduced-motion: reduce)').matches){displayed.value=value??0;return}
  const start=performance.now()
  function tick(time:number){
    const t=Math.max(0,Math.min((time-start)/590,1))
    displayed.value=Math.round(from+(value!-from)*(1-(1-t)**3))
    if(t<1) frame=requestAnimationFrame(tick)
  }
  frame=requestAnimationFrame(tick)
},{immediate:true})
onUnmounted(()=>cancelAnimationFrame(frame))
</script>
<template><span aria-hidden="true">{{ value===null?'—':number(displayed) }}</span><span class="screen-value">{{ value===null?'暂无可验证数据':number(value) }}</span></template>
<style scoped>.screen-value{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}</style>
