<script setup lang="ts">
import { Braces, CodeXml, FileText, Database, Github, Image, ChartNoAxesCombined, SquareTerminal, PenTool, Blocks, Wrench, Sparkles } from 'lucide-vue-next'
const symbols: Record<string, typeof CodeXml> = { json:Braces, code:CodeXml, pdf:FileText, database:Database, github:Github, image:Image, chart:ChartNoAxesCombined, terminal:SquareTerminal, pen:PenTool, MCP:Blocks, SKILL:Sparkles, 小工具:Wrench, 脚本:SquareTerminal }
const illustrations=import.meta.glob<string>('./assets/icons/*.png',{query:'?url',import:'default',eager:true})
defineProps<{ name: string }>()
</script>
<template>
  <img v-if="illustrations[`./assets/icons/${name}.png`]" class="app-icon illustrated" :src="illustrations[`./assets/icons/${name}.png`]" alt="" draggable="false"/>
  <span v-else class="app-icon" :class="'icon-'+name" aria-hidden="true">
    <svg v-if="name === 'magic'" viewBox="0 0 48 48" fill="white">
      <path d="M21 9c1.1 8.8 5.1 13.1 14 14.6 1 .2 1 1.4 0 1.6C26 27 22.2 31 21 40c-.2 1.1-1.6 1.1-1.8 0C18 31.2 14 27 5.4 25.2c-1.1-.2-1.1-1.4 0-1.6C14 22 18.1 17.9 19.2 9c.2-1 1.6-1 1.8 0Z"/>
      <path d="M35 5q.9 7 7.5 8.1-6.6 1.3-7.5 8.1Q34 14.4 27.2 13 34 12 35 5Z"/>
    </svg>
    <svg v-else-if="name === 'figma'" viewBox="0 0 48 48">
      <path fill="#F24E1E" d="M24 7h-5.7a5.7 5.7 0 0 0 0 11.4H24Z"/><path fill="#FF7262" d="M24 7h5.7a5.7 5.7 0 0 1 0 11.4H24Z"/>
      <path fill="#A259FF" d="M24 18.33h-5.7a5.7 5.7 0 0 0 0 11.4H24Z"/><circle cx="29.64" cy="24" r="5.7" fill="#1ABCFE"/>
      <path fill="#0ACF83" d="M24 29.65h-5.7a5.7 5.7 0 1 0 5.7 5.7Z"/>
    </svg>
    <svg v-else-if="name==='excel'" viewBox="0 0 48 48">
      <rect width="30" height="39" x="14" y="4.5" rx="3.5" fill="#185C37"/><path d="M14 8a3.5 3.5 0 0 1 3.5-3.5h23A3.5 3.5 0 0 1 44 8v6H14z" fill="#34C481"/><path d="M14 14h30v10H14z" fill="#21A366"/><path d="M14 24h30v10H14z" fill="#107C41"/><path d="M14 8a3.5 3.5 0 0 1 3.5-3.5H29V34H14Z" fill="#004d25" opacity=".35"/><rect x="3" y="12" width="26" height="25" rx="3" fill="#107c41"/><path d="M10 17h4l2.5 5 2.6-5h3.7l-4.5 7 4.5 7h-4l-2.6-5-2.7 5H9.7l4.6-7Z" fill="white"/>
    </svg>
    <svg v-else-if="name==='feishu'" viewBox="0 0 48 48">
      <path d="M4 8c7 11 26 13 41 9C41 27 26 31 17 29 7 25 3 16 4 8Z" fill="#14cda5"/><path d="M45 17C29 34 15 25 8 38c15 8 35-1 37-21" fill="#146cfa"/><path d="M14 29c0-8 11-19 23-22L33 4l9 2c-10 6-12 19-28 23" fill="#13b6ff"/>
    </svg>
    <component v-else :is="symbols[name] || Wrench" :stroke-width="2.25"/>
  </span>
</template>
<style scoped>
.app-icon{width:var(--icon,46px);height:var(--icon,46px);flex:none;border-radius:24%;display:inline-grid;place-items:center;color:#fff;background:linear-gradient(145deg,#ff9841,#ff561e);box-shadow:inset 0 0 0 1px #00000005}
.app-icon>svg{width:100%;height:100%}.app-icon>.lucide{width:63%;height:63%}
.icon-magic,.icon-SKILL{background:linear-gradient(140deg,#ad83ff 1%,#8051ff 46%,#6133ea)}.icon-figma,.icon-github,.icon-terminal{background:#1b1b21}
.icon-json{background:linear-gradient(150deg,#ffae29,#ff7c0d)}.icon-json>.lucide{width:71%;height:71%}
.icon-excel{background:#e4f7ed}.icon-excel>svg{width:93%}.icon-code,.icon-MCP{background:linear-gradient(150deg,#54a4ff,#1962ef)}.icon-feishu{background:#eaf6ff}.icon-feishu>svg{width:92%}.icon-pdf{background:#ef434a}.icon-database,.icon-image{background:linear-gradient(135deg,#434bfe,#7f55ec)}.icon-小工具,.icon-chart{background:#11ad8a}
img.illustrated{display:block;object-fit:contain;background:none;box-shadow:none;border-radius:0;user-select:none}
</style>
