<script setup lang="ts">
import { computed, ref } from 'vue'
import { Bookmark, Check, Download, ExternalLink, Share2, Star, Archive, Send } from 'lucide-vue-next'
import { team } from './data'
import { businessArea, extraFields, visibility, reviewScope, canReview, date, number, safeUrl, saves, stars, uses, votes, type Entry } from './model'
import { hub, me, modal, toast, bookmark, notify, closeModal, publish, showRatings, apiMode, submitReview, deleteEntryReview } from './store'
import { downloadTool, openToolLink } from './api/client'
import AppIcon from './AppIcon.vue'
import SampleMerge from './SampleMerge.vue'
import { caseToolId } from './showcase'
import { isDemo,areaInfo } from './store'
const { item } = defineProps<{item:Entry}>()
const owner = computed(()=>item.author===hub.uid)
const live = computed(()=>item.status==='已上架')
const statusLabel = computed(()=>{
  if (apiMode) {
    if (live.value && item.api?.pendingVersion) return '已上架 · 新版本待审核'
    if (live.value && item.api?.returnedReason) return '已上架 · 新版本已退回'
    if (item.api?.returnedReason) return '已退回'
    if (item.api?.pendingVersion) return '待审核'
  }
  return item.status
})
const hiddenReviews = computed(()=>apiMode ? Math.max(0, item.base.votes - item.reviews.length) : item.base.votes)
const saved = computed(()=>item.savers.includes(hub.uid))
const previous = computed(()=>item.reviews.find(r=>r.uid===hub.uid))
const author = team[item.author]
const audit = computed(()=>modal.value==='review' && canReview(item,hub.uid))
const tab = ref(showRatings.value?'评价':'使用说明')
const rating = ref(previous.value?.score || 0)
const review = ref(previous.value?.text || '')
const reason = ref('')
const reject = ref(false)
const confirm = ref(false)
const share = ref(false)
const link = computed(()=>location.href.split('#')[0]+'#tool/'+item.id)
async function rate() {
  if (!rating.value || owner.value || !live.value) return
  try {
    if (apiMode) {
      await submitReview(item, rating.value, review.value)
      toast('评价已保存')
      return
    }
    item.reviews = [{uid:hub.uid, time:Date.now(), text:review.value, score:rating.value}, ...item.reviews.filter(r=>r.uid!==hub.uid)]
    notify(item,`${me.value.name}评价了你的「${item.name}」`);toast('评价已保存')
  } catch (error) {
    toast(error instanceof Error ? error.message : '评价保存失败')
  }
}
async function removeRating() {
  try {
    await deleteEntryReview(item)
    rating.value = 0
    review.value = ''
    toast('评价已撤销')
  } catch (error) {
    toast(error instanceof Error ? error.message : '撤销失败')
  }
}
function decide(approve:boolean) {
  if (!audit.value || (!approve && !reason.value)) return
  item.status = approve?'已上架':'已退回'; item.reason=approve?'':reason.value; item.time=Date.now()
  notify(item,`「${item.name}」${item.status}`);closeModal(); toast(item.status)
}
async function copy() {
  try { await navigator.clipboard.writeText(link.value);toast('链接已复制') }
  catch {toast('请手动复制下方链接')}
}
async function acquire() {
  if (!live.value) return
  if (apiMode) {
    if (item.source.kind === 'url') {
      const versionId = item.api?.versionId
      if (!versionId) { toast('版本信息尚未加载'); return }
      const popup = window.open('about:blank', '_blank')
      if (!popup) { toast('浏览器拦截了新窗口，请允许弹窗后重试'); return }
      popup.opener = null
      try {
        const opened = await openToolLink(item.id, versionId)
        const url = safeUrl(opened.https_url || item.api?.sourceUrl || item.source.url)
        if (!url) {
          popup.close()
          toast('链接无效')
          return
        }
        popup.location.replace(url)
      } catch (error) {
        popup.close()
        toast(error instanceof Error ? error.message : '外链打开失败')
        return
      }
    } else {
      const versionId = item.api?.versionId
      if (!versionId) { toast('版本信息尚未加载'); return }
      try {
        const { blob, filename } = await downloadTool(item.id, versionId)
        const a = document.createElement('a')
        a.download = filename
        a.href = URL.createObjectURL(blob)
        a.click()
        setTimeout(() => URL.revokeObjectURL(a.href), 3000)
      } catch (error) {
        toast(error instanceof Error ? error.message : '下载失败')
        return
      }
    }
    if (!owner.value && !item.users.includes(hub.uid)) item.users.push(hub.uid)
    return
  }
  if (item.source.kind==='url') {
    const url=safeUrl(item.source.url)
    if (!url) {toast('链接无效');return}
    window.open(url,'_blank','noopener,noreferrer')
  } else {
    const a=document.createElement('a')
    if (item.source.kind==='demo') {
      a.download=item.name+'-使用说明.txt'
      a.href=URL.createObjectURL(new Blob([item.name+' · Easy Hub 演示资源\n\n'+item.desc+'\n\n'+item.instructions],{type:'text/plain;charset=utf-8'}))
    } else {
      const binary=atob(item.source.data)
      a.download=item.source.name
      a.href=URL.createObjectURL(new Blob([Uint8Array.from(binary,ch=>ch.charCodeAt(0))],{type:'application/octet-stream'}))
    }
    a.click(); setTimeout(()=>URL.revokeObjectURL(a.href),3000)
  }
  if (!owner.value && !item.users.includes(hub.uid)) item.users.push(hub.uid)
}
</script>
<template>
  <section class="detail">
    <div class="row heading"><AppIcon :name="item.icon"/><div><h2 id="dialog-name">{{ item.name }}</h2>
      <div class="row minor"><span :class="'kind kind-'+item.kind">{{ item.kind }}</span> v{{ item.version }} · {{ statusLabel }}</div></div>
    </div>
    <p>{{ item.desc }}</p>
    <div class="row byline"><img :src="author.face" alt=""/>{{ author.name }} · {{ item.domain }} · {{ date(item.time) }}</div>
    <div v-if="live" class="row metrics"><span class="metric"><Star class="star" :size="17"/>{{ stars(item) }} ({{ votes(item) }} 人评分)</span><span>{{ number(uses(item)) }} 人{{ item.source.kind==='url'?'访问':'下载' }}</span><span>{{ number(saves(item)) }} 收藏</span></div>
    <div v-if="live" class="row tools">
      <button class="primary" @click="acquire"><component :is="item.source.kind==='url'?ExternalLink:Download" :size="17"/>{{ item.source.kind==='demo'?'下载示例说明':item.source.kind==='url'?'访问工具':'下载工具' }}</button>
      <button class="secondary" v-if="!owner" :class="{accent:saved}" @click="bookmark(item)"><Bookmark :size="16" :fill="saved?'currentColor':'none'"/>{{ saved?'已收藏':'收藏' }}</button>
      <button class="secondary" @click="share=!share"><Share2 :size="16"/>分享</button>
    </div>
    <div v-if="share" class="sharing"><div class="row"><input :value="link" readonly aria-label="分享链接" @focus="($event.target as HTMLInputElement).select()"/><button class="secondary" @click="copy">复制链接</button></div><small>仅限有访问权限的同事{{ apiMode ? ' · 打开链接后需登录并具备访问权限' : ' · 本地原型的发布数据不跨浏览器同步' }}</small></div>
    <div class="tabs row" v-if="live"><button v-for="t in ['使用说明','评价']" :key="t" :class="{current:tab===t}" @click="tab=t">{{ t }}{{ t==='评价'?` (${apiMode ? votes(item) : item.reviews.length})`:'' }}</button></div>
    <SampleMerge v-if="isDemo && live && !owner && item.id===caseToolId && tab==='使用说明'" :item="item" @rate="tab='评价'"/>
    <div v-if="tab==='使用说明'" class="manual">
      <dl class="properties">
        <dt>业务领域</dt><dd>{{ areaInfo(businessArea(item)).title }}</dd>
        <dt>可见团队</dt><dd>{{ visibility(item) }}</dd>
        <template v-if="!live"><dt>审核范围</dt><dd>{{ reviewScope(item) }} · 独立审核</dd></template>
        <dt>工具来源</dt><dd>{{ item.source.kind==='demo'?'演示说明（非可执行文件）':item.source.kind==='url'?item.source.url:item.source.name }}</dd>
        <template v-if="item.manifest">
          <dt>适用环境</dt><dd>{{ item.manifest.environment }}</dd>
          <dt>数据访问</dt><dd>{{ item.manifest.access }}</dd>
          <template v-for="(field,i) in extraFields[item.kind]" :key="field"><dt>{{ field }}</dt><dd>{{ item.manifest.fields[i] }}</dd></template>
        </template>
      </dl>
      <h3 v-if="!live">使用说明</h3>
      <p>{{ item.instructions }}</p>
      <div class="row tag-line"><span v-for="t in item.tags" :key="t"># {{ t }}</span></div>
    </div>
    <template v-else>
      <form v-if="!owner" @submit.prevent="rate">
        <div class="row rate">你的评分 <button v-for="i in 5" :key="i" type="button" :aria-label="`${i} 星`" @click="rating=i"><Star :size="22" :class="{star:i<=rating}"/></button></div>
        <textarea v-model.trim="review" placeholder="分享使用场景或改进建议（选填）" aria-label="评价内容" maxlength="500" rows="3"/>
        <div class="row form-actions">
          <button v-if="previous" class="secondary" type="button" @click="removeRating">撤销评价</button>
          <button class="primary" :disabled="!rating"><Send :size="15"/>{{ previous?'更新评价':'发表评价' }}</button>
        </div>
      </form>
      <div v-for="r in item.reviews" :key="r.uid" class="review">
        <div class="row"><img :src="team[r.uid].face" alt=""/>{{ team[r.uid].name }}<Star :size="14" class="star"/>{{ r.score }}<small>{{ date(r.time) }}</small></div>
        <p v-if="r.text">{{ r.text }}</p>
      </div>
      <p class="minor" v-if="hiddenReviews">另有 {{ hiddenReviews }} 条历史评分</p>
      <p class="minor" v-if="!votes(item)">暂无评价</p>
    </template>
    <template v-if="!apiMode && audit">
      <textarea v-if="reject" placeholder="请填写退回原因" v-model.trim="reason" rows="2" maxlength="200"/>
      <div class="form-actions row" v-if="reject"><button class="secondary" @click="reject=false">取消</button><button :disabled="!reason" class="primary" @click="decide(false)">确认退回</button></div>
      <div class="form-actions row" v-else><button class="secondary" @click="reject=true">退回修改</button><button class="primary" @click="decide(true)"><Check :size="16"/>通过并上架</button></div>
    </template>
    <div class="owner" v-else-if="!apiMode && owner && tab==='使用说明'">
      <p class="minor" v-if="item.status==='待审核'">等待{{ reviewScope(item) }}范围的独立审核人处理</p>
      <template v-else-if="!live"><p v-if="item.reason">退回原因：{{ item.reason }}</p><button class="secondary" @click="publish(item)">编辑后重新提交</button></template>
      <button v-else-if="!confirm" class="row" @click="confirm=true"><Archive :size="16"/>归档工具</button>
      <div class="row form-actions" v-else><span>归档后将从集市和榜单移除</span><button @click="confirm=false">取消</button><button class="secondary" @click="item.status='已归档';closeModal();toast('工具已归档')">确认归档</button></div>
    </div>
    <div class="owner" v-else-if="apiMode && owner && tab==='使用说明'">
      <p class="minor" v-if="live && item.api?.pendingVersion">新版本已提交，等待独立审核人处理；当前上架版本继续可用</p>
      <template v-else-if="live && item.api?.returnedReason">
        <p class="minor">新版本退回原因：{{ item.api.returnedReason }}</p>
        <button class="secondary" @click="publish(item)">编辑后重新提交</button>
      </template>
      <template v-else-if="item.api?.returnedReason || item.status==='已退回'">
        <p v-if="item.reason || item.api?.returnedReason">退回原因：{{ item.reason || item.api?.returnedReason }}</p>
        <button class="secondary" @click="publish(item)">编辑后重新提交</button>
      </template>
      <p class="minor" v-else-if="item.status==='待审核'">等待独立审核人处理</p>
      <template v-else-if="item.status==='已归档'">
        <button class="secondary" @click="publish(item)">重新提交审核</button>
      </template>
      <p v-else-if="item.status==='已暂停'" class="minor">工具已被暂停，当前不可下载或访问，请联系平台运营处理</p>
    </div>
  </section>
</template>
<style scoped>
.properties{margin:17px 0;display:grid;grid-template-columns:88px minmax(0,1fr);background:#f7f8fa;padding:15px 18px;border-radius:8px;gap:9px 14px;line-height:1.6;font-size:13px}.properties dt{color:#717986}.properties dd{margin:0;color:#343c4a;white-space:pre-line}
@media(max-width:500px){.properties{padding:13px;grid-template-columns:73px minmax(0,1fr);gap:8px}.detail .tools{gap:6px}.detail .tools button{font-size:13px;padding:0 7px}.detail .heading{--icon:42px;gap:10px}.detail .heading .minor{flex-wrap:wrap}.detail .metrics{font-size:12px}}
.detail{overflow-wrap:anywhere}.heading{gap:15px;--icon:56px;padding-right:30px}.heading .minor{gap:8px;margin-top:5px}.detail p{line-height:1.8;color:#545b68;margin:16px 0;white-space:pre-line}.byline,.metrics,.review>div{font-size:13px;gap:8px;color:#626975}.byline img,.review img{width:25px;border-radius:50%}.metrics{gap:16px;flex-wrap:wrap;margin:18px 0}.tools{gap:10px;flex-wrap:wrap;margin-bottom:8px}.sharing{margin-top:15px}.sharing .row{gap:8px}.sharing small{display:block;margin-top:7px}.tabs{margin-top:20px}.manual{margin-top:18px}.tag-line{font-size:13px;color:#838996;gap:12px;flex-wrap:wrap;margin:18px 0}.owner{border-top:1px solid var(--line);margin-top:22px;padding-top:16px;color:var(--muted)}.owner .row{gap:6px}.owner button:hover{color:var(--orange)}.form-actions{margin-top:14px}.rate{gap:6px;font-weight:550}.rate button{color:#c3c6cd;display:flex}form{display:grid;gap:12px;margin:20px 0}form .primary{justify-self:end}.review{padding-top:15px}.review small{margin-left:auto}.review p{margin:9px 0 0}.review+.review{margin-top:16px;border-top:1px solid var(--line)}
@media(max-width:490px){.tools{gap:7px}.tools button{padding:0 9px;font-size:13px}.metrics{gap:9px;font-size:12px}.heading{--icon:44px}.byline{font-size:12px}}
</style>
