<script setup lang="ts">
defineProps<{index: number}>()
</script>
<template>
  <span class="rank-num" :class="'rank'+index">
    <svg v-if="index<3" viewBox="0 0 24 27">
      <path d="M6 14h12l3 12-5-2-2 3-2-6-2 6-2-3-5 2z" fill="var(--ribbon)"/>
      <path d="M10 1Q12 0 14 1l6 3q2 1 2 3v7q0 2-2 3l-6 4q-2 1-4 0l-6-4q-2-1-2-3V7q0-2 2-3z" fill="var(--outer)"/>
      <circle cx="12" cy="11" r="8" fill="var(--inner)" stroke="white" stroke-opacity=".5"/>
    </svg>
    <span>{{ index+1 }}</span>
  </span>
</template>
<style scoped>
.rank-num{position:relative;width:23px;flex:none;display:grid;place-items:center;font-size:15px;color:#959aa5;font-weight:650;line-height:1}
svg{position:absolute;width:100%;top:calc(50% - 11px)}.rank-num span{position:relative}svg+span{color:white;font-size:12px;font-weight:800}
.rank0{--ribbon:#ff9126;--inner:#ffac10;--outer:#ffd45f}.rank1{--ribbon:#8da1bf;--inner:#a5b3ca;--outer:#c9d4e2}.rank2{--ribbon:#cb7842;--inner:#e69458;--outer:#ffbd89}
</style>
