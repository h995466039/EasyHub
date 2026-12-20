<script setup lang="ts">
import { Star, Download, Bookmark, LockKeyhole, ExternalLink } from 'lucide-vue-next'
import { type Entry, stars, compact, uses, visibility, businessArea } from './model'
import { hub, openDetail, bookmark, showPerson, areaInfo, area, apiMode } from './store'
import { team } from './data'
import AppIcon from './AppIcon.vue'
import { computed } from 'vue'
const props = defineProps<{item: Entry}>()
const saved = computed(() => props.item.savers.includes(hub.uid))
const author = computed(() => team[props.item.author])
const canFavorite = computed(() => apiMode
  ? Boolean(props.item.api?.actions?.includes('favorites.write'))
  : props.item.author !== hub.uid)
</script>
<template>
  <article class="resource surface" @click="openDetail(item)">
    <div class="card-head row">
      <AppIcon :name="item.icon" />
      <div class="card-info">
        <button class="card-name" :title="item.name" @click.stop="openDetail(item)">{{ item.name }}</button>
        <div class="row" style="gap:7px"><span class="kind" :class="'kind-'+item.kind">{{ item.kind }}</span><button class="area" :title="areaInfo(businessArea(item)).title" @click.stop="area=businessArea(item)">{{ areaInfo(businessArea(item)).title }}</button><span v-if="item.limited" class="private" :title="`可见范围：${visibility(item)}`" :aria-label="`可见范围：${visibility(item)}`"><LockKeyhole :size="13"/></span></div>
      </div>
    </div>
    <p class="card-desc">{{ item.desc }}</p>
    <div class="card-end row">
      <button class="author row" @click.stop="showPerson(item.author)"><img v-if="author?.face" :src="author.face" alt=""/><span v-else class="avatar-letter">{{ (author?.name || '同').slice(0,1) }}</span>{{ author?.name || '同事' }}</button>
      <span class="metric" title="平均评分"><Star class="star" :size="15"/>{{ stars(item) }}</span>
      <span class="metric" :title="item.source.kind==='url'?'访问次数':'下载次数'"><component :is="item.source.kind==='url'?ExternalLink:Download" :size="15"/>{{ compact(uses(item)) }}</span>
    </div>
    <button class="save-icon icon-btn" :class="{saved}" :aria-label="(saved?'取消收藏':'收藏')+item.name" :title="saved?'取消收藏':'收藏'" :aria-pressed="saved" @click.stop="bookmark(item)" v-if="canFavorite">
      <Bookmark :size="19" :fill="saved?'currentColor':'none'" />
    </button>
  </article>
</template>
<style scoped>
.area{overflow:hidden;text-overflow:ellipsis}.area:hover{color:var(--orange);text-decoration:underline}.resource :deep(.app-icon){transition:transform .25s ease-out}.resource:hover :deep(.app-icon){transform:scale(1.055) rotate(-4deg)}
.area{font-size:12px;color:#767e8c;white-space:nowrap}.private{flex:none}
@media(max-width:760px){.list .area{display:none}}
.resource{position:relative;cursor:pointer;min-width:0;display:flex;flex-direction:column;padding:20px 19px 15px;transition:box-shadow .18s,transform .18s,border-color .18s}
.resource:hover,.resource:focus-within{transform:translateY(-2px);border-color:#ffd3bd;box-shadow:0 6px 20px #50311c0e}
.card-head{gap:12px;padding-right:21px}.card-info{min-width:0}.card-name{display:block;font-size:16px;font-weight:670;color:var(--ink);line-height:1.4;max-width:100%;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin:0 0 5px}
.private{color:#959ba7;display:flex}.save-icon{position:absolute;right:12px;top:13px;color:#959daa}.save-icon.saved,.save-icon:hover{color:var(--orange)}
.card-desc{line-height:1.7;font-size:14px;color:#606570;word-break:break-word;display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden;margin:15px 0 16px;min-height:3.4em}
.card-end{gap:15px;border-top:1px solid #eff0f2;padding-top:13px;font-size:13px;color:#656c79;margin-top:auto}
.author{gap:7px;margin-right:auto}.author:hover{color:var(--orange)}.author img,.avatar-letter{width:23px;height:23px;border-radius:50%}.avatar-letter{background:#fff1e7;color:#b84307;display:grid;place-items:center;font-size:11px;font-weight:650}.metric{font-weight:500}.metric svg:not(.star){color:#9298a4}
@media (min-width:761px){.list .resource{display:grid;grid-template-columns: minmax(185px,1fr) 1.5fr 215px;align-items:center;padding:17px 52px 17px 18px;gap:14px}.list .card-end{border:0;margin:0;padding:0;gap:11px}.list .card-desc{margin:0;min-height:0}.list .save-icon{top:calc(50% - 16px)}.list .card-head{padding-right:0}}
@media(max-width:1250px){.resource{padding:17px 15px 14px;--icon:41px}.card-name{font-size:15px}.card-head{gap:10px}.card-end{gap:10px}.save-icon{right:7px;top:10px}.card-desc{font-size:13.5px}}
@media(max-width:760px){.list .resource{display:grid;grid-template-columns:1fr auto;gap:10px;align-items:center}.list .card-desc,.list .author{display:none}.list .card-end{border:0;margin:0 30px 0 0;padding:0}.list .card-head{padding-right:0}.list .save-icon{top:calc(50% - 16px)}}
</style>
